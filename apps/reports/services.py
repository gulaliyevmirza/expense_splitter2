"""Monthly report calculations (all amounts in the group's base currency, REP-5)."""

import calendar
from collections import defaultdict
from datetime import date
from decimal import Decimal

from django.db.models import Sum

from apps.expenses.models import Expense, ExpenseShare, Settlement
from apps.expenses.services import compute_balances

ZERO = Decimal("0.00")


def month_bounds(year, month):
    return date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1])


def prev_month(year, month):
    return (year - 1, 12) if month == 1 else (year, month - 1)


def next_month(year, month):
    return (year + 1, 1) if month == 12 else (year, month + 1)


def _by_category(group, year, month):
    start, end = month_bounds(year, month)
    rows = (
        Expense.objects.filter(group=group, date__range=(start, end))
        .values("category_id", "category__name", "category__icon", "category__color")
        .annotate(total=Sum("amount_base"))
        .order_by("-total")
    )
    return {r["category_id"]: r for r in rows}


def build_group_report(group, year, month, user=None):
    start, end = month_bounds(year, month)
    expenses = Expense.objects.filter(group=group, date__range=(start, end)).select_related("payer", "category")
    total = expenses.aggregate(t=Sum("amount_base"))["t"] or ZERO

    cats = _by_category(group, year, month)
    py, pm = prev_month(year, month)
    prev_cats = _by_category(group, py, pm)
    max_cat = max((c["total"] for c in cats.values()), default=ZERO) or Decimal(1)
    category_rows = []
    for cat_id, c in cats.items():
        prev_total = prev_cats.get(cat_id, {}).get("total")
        change = None
        if prev_total:
            change = ((c["total"] - prev_total) / prev_total * 100).quantize(Decimal("0.1"))
        category_rows.append({
            "id": cat_id, "name": c["category__name"], "icon": c["category__icon"], "color": c["category__color"],
            "total": c["total"],
            "share_pct": (c["total"] / total * 100).quantize(Decimal("0.1")) if total else ZERO,
            "bar_pct": int(c["total"] / max_cat * 100), "change": change,
        })
    prev_total_all = Expense.objects.filter(group=group, date__range=month_bounds(py, pm)).aggregate(t=Sum("amount_base"))["t"]
    total_change = ((total - prev_total_all) / prev_total_all * 100).quantize(Decimal("0.1")) if prev_total_all else None

    by_member = defaultdict(lambda: ZERO)
    for e in expenses:
        by_member[e.payer] += e.amount_base
    member_rows = sorted(by_member.items(), key=lambda kv: -kv[1])

    balances = compute_balances(group, until=end)
    from django.contrib.auth import get_user_model

    users = {u.pk: u for u in get_user_model().objects.filter(pk__in=balances.keys())}
    balance_rows = [(users[uid], bal) for uid, bal in balances.items() if uid in users]

    settlements = Settlement.objects.filter(
        group=group, status=Settlement.CONFIRMED, date__range=(start, end)
    ).select_related("from_user", "to_user")

    report = {
        "group": group, "year": year, "month": month, "start": start, "end": end,
        "total": total, "total_change": total_change, "categories": category_rows,
        "members": member_rows, "largest": list(expenses.order_by("-amount_base")[:5]),
        "settlements": list(settlements), "balances": balance_rows, "expenses": list(expenses.order_by("date", "id")),
        "prev": prev_month(year, month), "next": next_month(year, month),
    }
    if user is not None:
        paid = expenses.filter(payer=user).aggregate(t=Sum("amount_base"))["t"] or ZERO
        owed = ExpenseShare.objects.filter(expense__in=expenses, user=user).aggregate(t=Sum("share_base"))["t"] or ZERO
        report["me"] = {
            "paid": paid, "owed": owed, "net_month": paid - owed,
            "settled_out": settlements.filter(from_user=user).aggregate(t=Sum("amount_base"))["t"] or ZERO,
            "settled_in": settlements.filter(to_user=user).aggregate(t=Sum("amount_base"))["t"] or ZERO,
            "balance_end": balances.get(user.pk, ZERO),
        }
    return report


def build_user_report(user, year, month):
    """Cross-group personal monthly report (REP-1, REP-2, REP-5)."""
    from apps.groups.models import Membership

    start, end = month_bounds(year, month)
    memberships = Membership.objects.filter(user=user).select_related("group")
    group_summaries = []
    totals_by_currency = defaultdict(lambda: {"paid": ZERO, "owed": ZERO, "settled_out": ZERO, "settled_in": ZERO, "balance_end": ZERO})
    for m in memberships:
        g = m.group
        gr = build_group_report(g, year, month, user)
        me = gr["me"]
        group_summaries.append({
            "group": g, "total_group": gr["total"], "me": me,
            "categories": gr["categories"], "largest": gr["largest"][:3],
            "expenses": gr["expenses"],
        })
        cur = totals_by_currency[g.base_currency]
        for k in ("paid", "owed", "settled_out", "settled_in", "balance_end"):
            cur[k] += me[k]
    return {
        "user": user, "year": year, "month": month, "start": start, "end": end,
        "groups": group_summaries, "totals": sorted(totals_by_currency.items()),
        "prev": prev_month(year, month), "next": next_month(year, month),
    }
