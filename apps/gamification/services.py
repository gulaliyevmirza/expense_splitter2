"""Points, leaderboard and badges. Everything derives from CONFIRMED settlements only (GAM-1)."""

from collections import defaultdict
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.expenses.models import Expense, ExpenseShare, Settlement
from apps.expenses.services import compute_balances, group_is_settled
from apps.groups.models import Group, Membership
from apps.notifications.models import Notification
from apps.notifications.services import notify

from .models import UserBadge

BADGES = {
    "first_settle": (_("First Settle"), _("Confirm your first settlement"), "check-circle"),
    "quick_payer": (_("Quick Payer"), _("Settle 5 debts within 3 days"), "zap"),
    "debt_free": (_("Debt-Free"), _("Reach a zero balance in all groups"), "shield"),
    "streak_keeper": (_("Streak Keeper"), _("Settle on time for 3 consecutive months"), "flame"),
    "reliable_friend": (_("Reliable Friend"), _("20 confirmed settlements with no overdue debt"), "handshake"),
    "group_hero": (_("Group Hero"), _("Create a group that completes 50 settled expenses"), "crown"),
    "globetrotter": (_("Globetrotter"), _("Add expenses in 5 or more currencies"), "globe"),
}

OVERDUE_DAYS = 14


def _pair_expenses(group):
    """{(debtor, creditor): [(date, id, share_base)]} ordered oldest first (FIFO debt origin)."""
    pairs = defaultdict(list)
    shares = (
        ExpenseShare.objects.filter(expense__group=group)
        .select_related("expense")
        .order_by("expense__date", "expense_id")
    )
    for s in shares:
        if s.user_id != s.expense.payer_id:
            pairs[(s.user_id, s.expense.payer_id)].append((s.expense.date, s.expense_id, s.share_base))
    return pairs


def _origin_date(entries, already_settled):
    cum = Decimal(0)
    for d, _eid, amt in entries:
        cum += amt
        if cum > already_settled:
            return d
    return None


def group_events(group):
    """Returns (events, penalties). events: list of dicts for each confirmed settlement with debt age
    ('delay' in days, or None). penalties: {user_id: penalty units} for currently overdue debts."""
    pairs = _pair_expenses(group)
    settlements = list(
        Settlement.objects.filter(group=group, status=Settlement.CONFIRMED).order_by("date", "id")
    )
    paid_so_far = defaultdict(lambda: Decimal(0))
    events = []
    for s in settlements:
        key = (s.from_user_id, s.to_user_id)
        origin = _origin_date(pairs.get(key, []), paid_so_far[key])
        delay = max((s.date - origin).days, 0) if origin else None
        events.append({"settlement": s, "user_id": s.from_user_id, "delay": delay})
        paid_so_far[key] += s.amount_base
    penalties = defaultdict(int)
    balances = compute_balances(group)
    today = timezone.localdate()
    for (debtor, creditor), entries in pairs.items():
        total = sum(e[2] for e in entries)
        if total > paid_so_far[(debtor, creditor)] and balances.get(debtor, 0) < 0:
            origin = _origin_date(entries, paid_so_far[(debtor, creditor)])
            age = (today - origin).days if origin else 0
            if age > OVERDUE_DAYS:
                penalties[debtor] += age // OVERDUE_DAYS
    return events, dict(penalties)


def settlement_points(delay):
    pts = 10
    if delay is not None:
        if delay <= 3:
            pts += 5
        elif delay <= 7:
            pts += 2
    return pts


def _period_start(period):
    now = timezone.localtime()
    if period == "month":
        return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    if period == "year":
        return now.replace(month=1, day=1, hour=0, minute=0, second=0, microsecond=0)
    return None


def compute_leaderboard(group=None, period="month"):
    User = get_user_model()
    start = _period_start(period)
    if group is not None:
        groups = [group]
        user_ids = set(Membership.objects.filter(group=group).values_list("user_id", flat=True))
    else:
        groups = Group.objects.all()
        user_ids = set(User.objects.filter(is_active=True, show_in_global_leaderboard=True).values_list("pk", flat=True))
    points = defaultdict(int)
    delays = defaultdict(list)
    penalties = defaultdict(int)
    for g in groups:
        events, pen = group_events(g)
        for ev in events:
            at = ev["settlement"].confirmed_at or ev["settlement"].created_at
            if start is None or at >= start:
                points[ev["user_id"]] += settlement_points(ev["delay"])
                if ev["delay"] is not None:
                    delays[ev["user_id"]].append(ev["delay"])
        for uid, p in pen.items():
            penalties[uid] += p
    users = {u.pk: u for u in User.objects.filter(pk__in=user_ids)}
    badges = defaultdict(list)
    for b in UserBadge.objects.filter(user_id__in=user_ids):
        if b.code in BADGES:
            name, desc, icon = BADGES[b.code]
            badges[b.user_id].append({"code": b.code, "name": name, "desc": desc, "icon": icon, "earned_at": b.earned_at})
    rows = []
    for uid, user in users.items():
        pts = max(points[uid] - penalties[uid], 0)
        d = delays[uid]
        rows.append({
            "user": user, "points": pts, "avg_delay": (sum(d) / len(d)) if d else None,
            "badges": badges[uid],
        })
    rows = [r for r in rows if r["points"] > 0 or group is not None]
    # Ties: faster average settlement time wins (None sorts last)
    rows.sort(key=lambda r: (-r["points"], r["avg_delay"] if r["avg_delay"] is not None else 1e9, r["user"].username_lower))
    for i, r in enumerate(rows, 1):
        r["rank"] = i
    return rows


def leaderboard(group=None, period="month"):
    key = f"lb:{group.pk if group else 'global'}:{period}"
    rows = cache.get(key)
    if rows is None:
        rows = compute_leaderboard(group, period)
        cache.set(key, rows, 60)
    return rows


# ---------- badges ----------

def _user_settlement_delays(user):
    delays = []
    for m in Membership.objects.filter(user=user):
        events, _ = group_events(m.group)
        delays += [(e["settlement"], e["delay"]) for e in events if e["user_id"] == user.pk]
    return delays


def _has_overdue(user):
    for m in Membership.objects.filter(user=user):
        _events, pen = group_events(m.group)
        if pen.get(user.pk):
            return True
    return False


def _qualifies(code, user, delays):
    confirmed = Settlement.objects.filter(status=Settlement.CONFIRMED)
    if code == "first_settle":
        return confirmed.filter(from_user=user).exists() or confirmed.filter(to_user=user).exists()
    if code == "quick_payer":
        return sum(1 for _s, d in delays if d is not None and d <= 3) >= 5
    if code == "debt_free":
        groups = [m.group for m in Membership.objects.filter(user=user)]
        if not groups or not (confirmed.filter(from_user=user).exists() or confirmed.filter(to_user=user).exists()):
            return False
        return all(compute_balances(g).get(user.pk, 0) == 0 for g in groups)
    if code == "streak_keeper":
        months = sorted({(s.date.year, s.date.month) for s, d in delays if d is None or d <= OVERDUE_DAYS})
        run = best = 0
        prev = None
        for y, m in months:
            idx = y * 12 + m
            run = run + 1 if prev is not None and idx == prev + 1 else 1
            best = max(best, run)
            prev = idx
        return best >= 3
    if code == "reliable_friend":
        return len(delays) >= 20 and not _has_overdue(user)
    if code == "group_hero":
        for g in Group.objects.filter(created_by=user):
            if g.expenses.count() >= 50 and group_is_settled(g):
                return True
        return False
    if code == "globetrotter":
        cur = set(Expense.objects.filter(created_by=user).values_list("currency", flat=True))
        cur |= set(Expense.objects.filter(payer=user).values_list("currency", flat=True))
        return len(cur) >= 5
    return False


def check_badges(user):
    """Award any newly earned badges (GAM-2). Called from signals-like hooks and `award_badges`."""
    if user is None or user.is_deleted:
        return []
    owned = set(UserBadge.objects.filter(user=user).values_list("code", flat=True))
    todo = [c for c in BADGES if c not in owned]
    if not todo:
        return []
    delays = _user_settlement_delays(user)
    earned = []
    for code in todo:
        if _qualifies(code, user, delays):
            _b, created = UserBadge.objects.get_or_create(user=user, code=code)
            if created:
                earned.append(code)
                name, desc, icon = BADGES[code]
                notify(user, Notification.BADGE, f"Badge earned: {name}", str(desc), "/gamification/badges/")
    return earned


def on_settlement_confirmed(settlement):
    cache.delete_many([f"lb:{settlement.group_id}:{p}" for p in ("month", "year", "all")]
                      + [f"lb:global:{p}" for p in ("month", "year", "all")])
    for m in Membership.objects.filter(group=settlement.group).select_related("user"):
        check_badges(m.user)


def pending_celebrations(user):
    qs = list(UserBadge.objects.filter(user=user, celebrated=False))
    if qs:
        UserBadge.objects.filter(pk__in=[b.pk for b in qs]).update(celebrated=True)
    return [(BADGES[b.code], b) for b in qs if b.code in BADGES]
