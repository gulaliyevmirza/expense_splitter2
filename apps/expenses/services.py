"""Money logic: equal split in integer cents, frozen FX, balances, simplified settlement plan."""

import calendar
import datetime
from collections import defaultdict
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from apps.core.models import audit
from apps.fx.services import get_rate, money
from apps.groups.models import Membership
from apps.notifications.models import Notification
from apps.notifications.services import notify, notify_many

from .models import Expense, ExpenseComment, ExpenseShare, RecurringExpense, Settlement

ZERO = Decimal("0.00")


class ServiceError(Exception):
    pass


# ---------- splitting ----------

def split_equally(total: Decimal, user_ids) -> dict:
    """Split `total` equally in minor units. Remainder cents go to the lowest user ids, one each,
    so shares always sum exactly to the total (EXP-2). 100.00 / 3 -> 33.34, 33.33, 33.33."""
    ids = sorted(set(user_ids))
    if not ids:
        raise ServiceError("At least one participant is required.")
    cents = int((Decimal(total) * 100).to_integral_value())
    base, rem = divmod(cents, len(ids))
    return {uid: Decimal(base + (1 if i < rem else 0)) / 100 for i, uid in enumerate(ids)}


def _allocate_weighted(total: Decimal, weights: dict) -> dict:
    """Largest-remainder allocation in integer cents; guarantees sum == total."""
    cleaned = {uid: Decimal(w) for uid, w in weights.items() if Decimal(w) > 0}
    if not cleaned:
        raise ServiceError("At least one participant must have a positive share.")
    weight_sum = sum(cleaned.values())
    total_cents = int((Decimal(total) * 100).to_integral_value())
    floors, remainders = {}, []
    for uid in sorted(cleaned):
        exact = Decimal(total_cents) * cleaned[uid] / weight_sum
        fl = int(exact)
        floors[uid] = fl
        remainders.append((exact - fl, -uid, uid))
    rem = total_cents - sum(floors.values())
    remainders.sort(reverse=True)
    for i in range(rem):
        floors[remainders[i][2]] += 1
    return {uid: Decimal(c) / 100 for uid, c in floors.items()}


def split_exact(total_base: Decimal, orig_total: Decimal, exact_orig: dict) -> dict:
    """Split by exact amounts in the expense's original currency; converts cleanly to base cents."""
    if not exact_orig:
        raise ServiceError("Enter exact amounts for participants.")
    cleaned = {}
    for uid, val in exact_orig.items():
        d = money(val)
        if d < 0:
            raise ServiceError("Share amounts cannot be negative.")
        if d > 0:
            cleaned[uid] = d
    if not cleaned:
        raise ServiceError("At least one participant must have a positive share.")
    if sum(cleaned.values()) != money(orig_total):
        raise ServiceError(f"Exact amounts must sum to {money(orig_total)}.")
    if money(total_base) == money(orig_total):
        return cleaned
    return _allocate_weighted(total_base, cleaned)


def split_percentage(total_base: Decimal, pcts: dict) -> dict:
    """Split by percentages summing to 100%."""
    if not pcts:
        raise ServiceError("Enter percentages for participants.")
    cleaned = {}
    for uid, val in pcts.items():
        d = Decimal(str(val))
        if d < 0:
            raise ServiceError("Percentages cannot be negative.")
        if d > 0:
            cleaned[uid] = d
    if not cleaned:
        raise ServiceError("At least one participant must have a positive percentage.")
    if sum(cleaned.values()).quantize(Decimal("0.01")) != Decimal("100.00"):
        raise ServiceError("Percentages must add up to exactly 100%.")
    return _allocate_weighted(total_base, cleaned)


# ---------- FX ----------

def resolve_rate(base_currency, currency, manual_rate=None):
    """Returns (rate, source, timestamp, manual). Uses cached rate if API is down (FX-5)."""
    if currency == base_currency:
        return Decimal(1), "same-currency", timezone.now(), False
    if manual_rate:
        rate = Decimal(manual_rate)
        if rate <= 0:
            raise ServiceError("Manual rate must be positive.")
        return rate.quantize(Decimal("0.00000001")), "manual", timezone.now(), True
    result = get_rate(currency, base_currency)
    if result is None:
        raise ServiceError("No exchange rate available. Please enter a manual rate.")
    return result.rate.quantize(Decimal("0.00000001")), result.source, result.timestamp, False


# ---------- balances ----------

def compute_balances(group, until=None) -> dict:
    """Net balance per user in base currency. Positive = is owed, negative = owes."""
    bal = defaultdict(lambda: ZERO)
    exp_qs = Expense.objects.filter(group=group)
    set_qs = Settlement.objects.filter(group=group, status=Settlement.CONFIRMED)
    if until is not None:
        exp_qs = exp_qs.filter(date__lte=until)
        set_qs = set_qs.filter(date__lte=until)
    for e in exp_qs:
        bal[e.payer_id] += e.amount_base
    for s in ExpenseShare.objects.filter(expense__in=exp_qs):
        bal[s.user_id] -= s.share_base
    for s in set_qs:
        bal[s.from_user_id] += s.amount_base
        bal[s.to_user_id] -= s.amount_base
    return dict(bal)


def simplify_debts(balances: dict):
    """Greedy minimum-cash-flow: returns [(debtor_id, creditor_id, amount)] (EXP-6)."""
    debtors = sorted(((-b, u) for u, b in balances.items() if b < 0), reverse=True)
    creditors = sorted(((b, u) for u, b in balances.items() if b > 0), reverse=True)
    debtors = [[a, u] for a, u in debtors]
    creditors = [[a, u] for a, u in creditors]
    plan, i, j = [], 0, 0
    while i < len(debtors) and j < len(creditors):
        pay = min(debtors[i][0], creditors[j][0])
        if pay > 0:
            plan.append((debtors[i][1], creditors[j][1], pay))
        debtors[i][0] -= pay
        creditors[j][0] -= pay
        if debtors[i][0] == 0:
            i += 1
        if creditors[j][0] == 0:
            j += 1
    return plan


def user_has_open_balance(user) -> bool:
    for m in Membership.objects.filter(user=user).select_related("group"):
        if compute_balances(m.group).get(user.pk, ZERO) != 0:
            return True
    return False


def group_is_settled(group) -> bool:
    return all(b == 0 for b in compute_balances(group).values())


# ---------- expenses ----------

def _validate_members(group, user_ids):
    member_ids = set(Membership.objects.filter(group=group).values_list("user_id", flat=True))
    if not set(user_ids) <= member_ids:
        raise ServiceError("All participants and the payer must be group members.")


def _assert_writable(group):
    if group.archived:
        raise ServiceError("This group is archived and read-only.")


def _write_shares(expense, participant_ids, split_type=Expense.SPLIT_EQUAL, custom_shares=None):
    expense.shares.all().delete()
    if split_type == Expense.SPLIT_EXACT:
        shares = split_exact(expense.amount_base, expense.amount, custom_shares or {})
    elif split_type == Expense.SPLIT_PERCENT:
        shares = split_percentage(expense.amount_base, custom_shares or {})
    else:
        shares = split_equally(expense.amount_base, participant_ids)
    ExpenseShare.objects.bulk_create(
        [ExpenseShare(expense=expense, user_id=uid, share_base=amt) for uid, amt in shares.items()]
    )
    return list(shares.keys())


@transaction.atomic
def create_expense(group, actor, *, title, amount, currency, date, payer, category, participants, note="",
                   receipt=None, manual_rate=None, split_type=Expense.SPLIT_EQUAL, custom_shares=None) -> Expense:
    _assert_writable(group)
    if split_type == Expense.SPLIT_EQUAL:
        participant_ids = [u.pk for u in participants]
    else:
        participant_ids = [uid for uid, v in (custom_shares or {}).items() if Decimal(str(v)) > 0]
        if not participant_ids:
            raise ServiceError("At least one participant must have a positive share.")
    _validate_members(group, participant_ids + [payer.pk])
    amount = money(amount)
    if amount <= 0:
        raise ServiceError("Amount must be positive.")
    rate, source, ts, manual = resolve_rate(group.base_currency, currency, manual_rate)
    amount_base = money(amount * rate)
    if amount_base <= 0:
        raise ServiceError("Converted amount is too small in the group's base currency.")
    expense = Expense.objects.create(
        group=group, title=title, amount=amount, currency=currency, split_type=split_type,
        date=date, payer=payer, category=category, note=note, created_by=actor, fx_rate=rate,
        fx_source=source, fx_timestamp=ts, fx_manual=manual, amount_base=amount_base,
    )
    if receipt:
        expense.receipt.save("receipt.jpg", receipt, save=True)
    share_uids = _write_shares(expense, participant_ids, split_type=split_type, custom_shares=custom_shares)
    audit(actor, "expense.create", expense.pk, {"title": title, "amount": str(amount), "currency": currency, "split_type": split_type})
    from django.contrib.auth import get_user_model

    notify_users = list(get_user_model().objects.filter(pk__in=share_uids))
    notify_many(
        notify_users, Notification.EXPENSE_NEW, f"New expense in {group.name}",
        f"{payer.display_name} paid {money(amount)} {currency} for {title}", f"/groups/{group.pk}/", exclude=actor,
    )
    from apps.gamification.services import check_badges

    check_badges(actor)
    return expense


def can_edit_expense(user, expense) -> bool:
    if expense.created_by_id == user.pk:
        return True
    return Membership.objects.filter(group=expense.group, user=user, role=Membership.ADMIN).exists()


@transaction.atomic
def update_expense(expense, actor, *, title, amount, currency, date, payer, category, participants, note="",
                   receipt=None, manual_rate=None, split_type=Expense.SPLIT_EQUAL, custom_shares=None) -> Expense:
    _assert_writable(expense.group)
    if not can_edit_expense(actor, expense):
        raise ServiceError("You cannot edit this expense.")
    if split_type == Expense.SPLIT_EQUAL:
        participant_ids = [u.pk for u in participants]
    else:
        participant_ids = [uid for uid, v in (custom_shares or {}).items() if Decimal(str(v)) > 0]
        if not participant_ids:
            raise ServiceError("At least one participant must have a positive share.")
    _validate_members(expense.group, participant_ids + [payer.pk])
    old_ids = set(expense.shares.values_list("user_id", flat=True))
    before = {
        "title": expense.title, "amount": str(expense.amount), "currency": expense.currency,
        "split_type": expense.split_type, "date": str(expense.date), "payer": expense.payer.display_name,
        "category": expense.category.name, "note": expense.note, "participants": sorted(old_ids),
    }
    amount = money(amount)
    if amount <= 0:
        raise ServiceError("Amount must be positive.")
    if currency == expense.currency and not manual_rate:
        rate, source, ts, manual = expense.fx_rate, expense.fx_source, expense.fx_timestamp, expense.fx_manual  # keep frozen
    else:
        rate, source, ts, manual = resolve_rate(expense.group.base_currency, currency, manual_rate)
    amount_base = money(amount * rate)
    if amount_base <= 0:
        raise ServiceError("Converted amount is too small in the group's base currency.")
    expense.title, expense.amount, expense.currency, expense.date = title, amount, currency, date
    expense.split_type = split_type
    expense.payer, expense.category, expense.note = payer, category, note
    expense.fx_rate, expense.fx_source, expense.fx_timestamp, expense.fx_manual = rate, source, ts, manual
    expense.amount_base = amount_base
    if receipt:
        if expense.receipt:
            expense.receipt.delete(save=False)
        expense.receipt.save("receipt.jpg", receipt, save=False)
    expense.save()
    share_uids = _write_shares(expense, participant_ids, split_type=split_type, custom_shares=custom_shares)
    after = {
        "title": title, "amount": str(amount), "currency": currency, "split_type": split_type,
        "date": str(date), "payer": payer.display_name, "category": category.name, "note": note,
        "participants": sorted(share_uids),
    }
    changed = {k: {"from": before[k], "to": after[k]} for k in after if before[k] != after[k]}
    audit(actor, "expense.edit", expense.pk, {"changes": changed})
    from django.contrib.auth import get_user_model

    affected = get_user_model().objects.filter(pk__in=old_ids | set(share_uids) | {payer.pk})
    notify_many(
        affected, Notification.EXPENSE_EDITED, f"Expense edited in {expense.group.name}",
        f"{actor.display_name} edited “{title}”", f"/groups/{expense.group.pk}/", exclude=actor,
    )
    return expense


@transaction.atomic
def delete_expense(expense, actor):
    _assert_writable(expense.group)
    if not can_edit_expense(actor, expense):
        raise ServiceError("You cannot delete this expense.")
    group, title = expense.group, expense.title
    affected = [s.user for s in expense.shares.select_related("user")] + [expense.payer]
    audit(actor, "expense.delete", expense.pk, {"title": title, "amount": str(expense.amount), "currency": expense.currency})
    if expense.receipt:
        expense.receipt.delete(save=False)
    expense.delete()
    notify_many(
        set(affected), Notification.EXPENSE_DELETED, f"Expense deleted in {group.name}",
        f"{actor.display_name} deleted “{title}”", f"/groups/{group.pk}/", exclude=actor,
    )


# ---------- settlements ----------

@transaction.atomic
def request_settlement(group, actor, *, to_user, amount, currency, date, note="", manual_rate=None) -> Settlement:
    _assert_writable(group)
    _validate_members(group, [actor.pk, to_user.pk])
    if to_user.pk == actor.pk:
        raise ServiceError("You cannot settle with yourself.")
    amount = money(amount)
    if amount <= 0:
        raise ServiceError("Amount must be positive.")
    rate, source, _ts, _manual = resolve_rate(group.base_currency, currency, manual_rate)
    amount_base = money(amount * rate)
    if amount_base <= 0:
        raise ServiceError("Converted amount is too small in the group's base currency.")
    s = Settlement.objects.create(
        group=group, from_user=actor, to_user=to_user, amount=amount, currency=currency, date=date, note=note,
        fx_rate=rate, fx_source=source, amount_base=amount_base,
    )
    audit(actor, "settlement.request", s.pk, {"to": to_user.pk, "amount": str(amount), "currency": currency})
    notify(to_user, Notification.SETTLE_REQ, f"Settlement requested in {group.name}",
           f"{actor.display_name} says they paid you {amount} {currency}. Please confirm.", f"/groups/{group.pk}/")
    return s


@transaction.atomic
def confirm_settlement(settlement, actor):
    settlement = Settlement.objects.select_for_update().select_related("group", "from_user", "to_user").get(pk=settlement.pk)
    _assert_writable(settlement.group)
    if settlement.to_user_id != actor.pk:
        raise ServiceError("Only the recipient can confirm a settlement.")
    if settlement.status != Settlement.PENDING:
        raise ServiceError("This settlement was already processed.")
    settlement.status = Settlement.CONFIRMED
    settlement.confirmed_at = timezone.now()
    settlement.save(update_fields=["status", "confirmed_at"])
    audit(actor, "settlement.confirm", settlement.pk)
    notify(settlement.from_user, Notification.SETTLE_CONF, f"Settlement confirmed in {settlement.group.name}",
           f"{actor.display_name} confirmed your payment of {settlement.amount} {settlement.currency}.",
           f"/groups/{settlement.group_id}/")
    from apps.gamification.services import on_settlement_confirmed

    on_settlement_confirmed(settlement)


@transaction.atomic
def reject_settlement(settlement, actor):
    settlement = Settlement.objects.select_for_update().select_related("group", "from_user", "to_user").get(pk=settlement.pk)
    _assert_writable(settlement.group)
    if settlement.to_user_id != actor.pk:
        raise ServiceError("Only the recipient can reject a settlement.")
    if settlement.status != Settlement.PENDING:
        raise ServiceError("This settlement was already processed.")
    settlement.status = Settlement.REJECTED
    settlement.save(update_fields=["status"])
    audit(actor, "settlement.reject", settlement.pk)
    notify(settlement.from_user, Notification.SETTLE_CONF, f"Settlement rejected in {settlement.group.name}",
           f"{actor.display_name} did not confirm your payment.", f"/groups/{settlement.group_id}/")


# ---------- comments ----------

@transaction.atomic
def add_comment(expense, actor, body: str) -> ExpenseComment:
    _assert_writable(expense.group)
    _validate_members(expense.group, [actor.pk])
    body = (body or "").strip()
    if not body:
        raise ServiceError("Comment cannot be empty.")
    comment = ExpenseComment.objects.create(expense=expense, author=actor, body=body[:1000])
    involved = [s.user for s in expense.shares.select_related("user")] + [expense.payer]
    notify_many(
        set(involved), Notification.COMMENT, f"New comment on {expense.title}",
        f"{actor.display_name}: {body[:120]}", f"/expenses/{expense.pk}/", exclude=actor,
    )
    return comment


def can_delete_comment(user, comment) -> bool:
    if comment.author_id == user.pk:
        return True
    return Membership.objects.filter(group=comment.expense.group, user=user, role=Membership.ADMIN).exists()


@transaction.atomic
def delete_comment(comment, actor):
    _assert_writable(comment.expense.group)
    if not can_delete_comment(actor, comment):
        raise ServiceError("You cannot delete this comment.")
    audit(actor, "expense.comment_delete", comment.expense_id, {"comment_id": comment.pk})
    comment.delete()


# ---------- recurring expenses ----------

def advance_date(d: datetime.date, frequency: str) -> datetime.date:
    if frequency == RecurringExpense.WEEKLY:
        return d + datetime.timedelta(days=7)
    if frequency == RecurringExpense.MONTHLY:
        year, month = (d.year + 1, 1) if d.month == 12 else (d.year, d.month + 1)
        day = min(d.day, calendar.monthrange(year, month)[1])
        return datetime.date(year, month, day)
    if frequency == RecurringExpense.YEARLY:
        year = d.year + 1
        day = min(d.day, calendar.monthrange(year, d.month)[1])
        return datetime.date(year, d.month, day)
    raise ServiceError("Unknown frequency.")


@transaction.atomic
def execute_recurring(rec: RecurringExpense, actor=None, run_date=None) -> Expense:
    _assert_writable(rec.group)
    run_date = run_date or timezone.localdate()
    member_ids = set(Membership.objects.filter(group=rec.group).values_list("user_id", flat=True))
    participants = [u for u in rec.participants.all() if u.pk in member_ids]
    if not participants or rec.payer_id not in member_ids:
        raise ServiceError("Recurring expense members are no longer in the group.")
    exp = create_expense(
        rec.group, actor or rec.created_by or rec.payer, title=rec.title, amount=rec.amount, currency=rec.currency,
        date=run_date, payer=rec.payer, category=rec.category, participants=participants, note=rec.note,
    )
    rec.last_run = run_date
    next_d = advance_date(rec.next_run if rec.next_run >= run_date else run_date, rec.frequency)
    rec.next_run = next_d
    rec.save(update_fields=["last_run", "next_run"])
    return exp


def run_due_recurring(today=None) -> int:
    today = today or timezone.localdate()
    count = 0
    for rec in RecurringExpense.objects.filter(active=True, group__archived=False, next_run__lte=today).select_related("group", "payer", "category"):
        try:
            execute_recurring(rec, run_date=today)
            count += 1
        except ServiceError:
            continue
    return count
