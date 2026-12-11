"""Money logic: equal split in integer cents, frozen FX, balances, simplified settlement plan."""

from collections import defaultdict
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from apps.core.models import audit
from apps.fx.services import get_rate, money
from apps.groups.models import Membership
from apps.notifications.models import Notification
from apps.notifications.services import notify, notify_many

from .models import Expense, ExpenseShare, Settlement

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


def _write_shares(expense, participant_ids):
    expense.shares.all().delete()
    shares = split_equally(expense.amount_base, participant_ids)
    ExpenseShare.objects.bulk_create(
        [ExpenseShare(expense=expense, user_id=uid, share_base=amt) for uid, amt in shares.items()]
    )


@transaction.atomic
def create_expense(group, actor, *, title, amount, currency, date, payer, category, participants, note="",
                   receipt=None, manual_rate=None) -> Expense:
    _assert_writable(group)
    participant_ids = [u.pk for u in participants]
    _validate_members(group, participant_ids + [payer.pk])
    rate, source, ts, manual = resolve_rate(group.base_currency, currency, manual_rate)
    expense = Expense.objects.create(
        group=group, title=title, amount=money(amount), currency=currency, date=date, payer=payer,
        category=category, note=note, created_by=actor, fx_rate=rate, fx_source=source, fx_timestamp=ts,
        fx_manual=manual, amount_base=money(Decimal(money(amount)) * rate),
    )
    if receipt:
        expense.receipt.save("receipt.jpg", receipt, save=True)
    _write_shares(expense, participant_ids)
    audit(actor, "expense.create", expense.pk, {"title": title, "amount": str(amount), "currency": currency})
    notify_many(
        participants, Notification.EXPENSE_NEW, f"New expense in {group.name}",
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
                   receipt=None, manual_rate=None) -> Expense:
    _assert_writable(expense.group)
    if not can_edit_expense(actor, expense):
        raise ServiceError("You cannot edit this expense.")
    participant_ids = [u.pk for u in participants]
    _validate_members(expense.group, participant_ids + [payer.pk])
    old_ids = set(expense.shares.values_list("user_id", flat=True))
    before = {
        "title": expense.title, "amount": str(expense.amount), "currency": expense.currency,
        "date": str(expense.date), "payer": expense.payer.display_name, "category": expense.category.name,
        "note": expense.note, "participants": sorted(old_ids),
    }
    amount = money(amount)
    if currency == expense.currency and not manual_rate:
        rate, source, ts, manual = expense.fx_rate, expense.fx_source, expense.fx_timestamp, expense.fx_manual  # keep frozen
    else:
        rate, source, ts, manual = resolve_rate(expense.group.base_currency, currency, manual_rate)
    expense.title, expense.amount, expense.currency, expense.date = title, amount, currency, date
    expense.payer, expense.category, expense.note = payer, category, note
    expense.fx_rate, expense.fx_source, expense.fx_timestamp, expense.fx_manual = rate, source, ts, manual
    expense.amount_base = money(amount * rate)
    if receipt:
        if expense.receipt:
            expense.receipt.delete(save=False)
        expense.receipt.save("receipt.jpg", receipt, save=False)
    expense.save()
    _write_shares(expense, participant_ids)
    after = {
        "title": title, "amount": str(amount), "currency": currency, "date": str(date),
        "payer": payer.display_name, "category": category.name, "note": note, "participants": sorted(participant_ids),
    }
    changed = {k: {"from": before[k], "to": after[k]} for k in after if before[k] != after[k]}
    audit(actor, "expense.edit", expense.pk, {"changes": changed})
    from django.contrib.auth import get_user_model

    affected = get_user_model().objects.filter(pk__in=old_ids | set(participant_ids) | {payer.pk})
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
    s = Settlement.objects.create(
        group=group, from_user=actor, to_user=to_user, amount=amount, currency=currency, date=date, note=note,
        fx_rate=rate, fx_source=source, amount_base=money(amount * rate),
    )
    audit(actor, "settlement.request", s.pk, {"to": to_user.pk, "amount": str(amount), "currency": currency})
    notify(to_user, Notification.SETTLE_REQ, f"Settlement requested in {group.name}",
           f"{actor.display_name} says they paid you {amount} {currency}. Please confirm.", f"/groups/{group.pk}/")
    return s


@transaction.atomic
def confirm_settlement(settlement, actor):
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
    if settlement.to_user_id != actor.pk:
        raise ServiceError("Only the recipient can reject a settlement.")
    if settlement.status != Settlement.PENDING:
        raise ServiceError("This settlement was already processed.")
    settlement.status = Settlement.REJECTED
    settlement.save(update_fields=["status"])
    audit(actor, "settlement.reject", settlement.pk)
    notify(settlement.from_user, Notification.SETTLE_CONF, f"Settlement rejected in {settlement.group.name}",
           f"{actor.display_name} did not confirm your payment.", f"/groups/{settlement.group_id}/")
