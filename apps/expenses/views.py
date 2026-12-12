from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from apps.core.models import AuditLog
from apps.groups.views import member_or_404

from . import services
from .forms import CommentForm, ExpenseForm, RecurringExpenseForm, SettlementForm
from .models import Expense, ExpenseComment, RecurringExpense, Settlement


def _expense_or_404(request, pk):
    expense = get_object_or_404(Expense.objects.select_related("group", "payer", "category"), pk=pk)
    group, membership = member_or_404(request, expense.group_id)
    return expense, group, membership


@login_required
def expense_add(request, group_id):
    group, _m = member_or_404(request, group_id)
    form = ExpenseForm(group, request.POST or None, request.FILES or None, initial={"payer": request.user})
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        try:
            expense = services.create_expense(
                group, request.user, title=d["title"], amount=d["amount"], currency=d["currency"], date=d["date"],
                payer=d["payer"], category=d["category"], participants=list(d["participants"]), note=d["note"],
                receipt=d["receipt"], manual_rate=d["manual_rate"], split_type=d["split_type"],
                custom_shares=d["custom_shares"],
            )
        except services.ServiceError as exc:
            form.add_error(None, str(exc))
        else:
            messages.success(request, _("Expense added."))
            return redirect("groups:detail", pk=group.pk)
    return render(request, "expenses/form.html", {"form": form, "group": group, "title": _("Add expense")})


@login_required
def expense_edit(request, pk):
    expense, group, _m = _expense_or_404(request, pk)
    if not services.can_edit_expense(request.user, expense):
        raise Http404
    existing_shares = list(expense.shares.select_related("user"))
    custom_preset = {}
    if expense.split_type == Expense.SPLIT_EXACT:
        if expense.currency == group.base_currency:
            custom_preset = {s.user_id: s.share_base for s in existing_shares}
        else:
            weights = {s.user_id: s.share_base for s in existing_shares if s.share_base > 0}
            if weights:
                custom_preset = {
                    uid: services.money(v)
                    for uid, v in services._allocate_weighted(expense.amount, weights).items()
                }
    elif expense.split_type == Expense.SPLIT_PERCENT and expense.amount_base:
        custom_preset = {
            s.user_id: (s.share_base / expense.amount_base * 100).quantize(expense.amount_base.__class__("0.01"))
            for s in existing_shares
        }
    initial = {
        "title": expense.title, "amount": expense.amount, "currency": expense.currency, "date": expense.date,
        "payer": expense.payer, "category": expense.category, "note": expense.note, "split_type": expense.split_type,
        "participants": [s.user for s in existing_shares], "custom_shares": custom_preset,
    }
    form = ExpenseForm(group, request.POST or None, request.FILES or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        try:
            services.update_expense(
                expense, request.user, title=d["title"], amount=d["amount"], currency=d["currency"], date=d["date"],
                payer=d["payer"], category=d["category"], participants=list(d["participants"]), note=d["note"],
                receipt=d["receipt"], manual_rate=d["manual_rate"], split_type=d["split_type"],
                custom_shares=d["custom_shares"],
            )
        except services.ServiceError as exc:
            form.add_error(None, str(exc))
        else:
            messages.success(request, _("Expense updated."))
            return redirect("expenses:detail", pk=expense.pk)
    return render(request, "expenses/form.html", {"form": form, "group": group, "expense": expense, "title": _("Edit expense")})


@login_required
def expense_detail(request, pk):
    expense, group, membership = _expense_or_404(request, pk)
    audit_trail = AuditLog.objects.filter(target=str(expense.pk), action__startswith="expense.").select_related("actor")
    comments = list(expense.comments.select_related("author"))
    for c in comments:
        c.can_delete = services.can_delete_comment(request.user, c)
    return render(request, "expenses/detail.html", {
        "expense": expense, "group": group, "shares": expense.shares.select_related("user"),
        "audit_trail": audit_trail, "can_edit": services.can_edit_expense(request.user, expense),
        "comments": comments, "comment_form": CommentForm(),
    })


@login_required
@require_POST
def comment_add(request, pk):
    expense, _g, _m = _expense_or_404(request, pk)
    form = CommentForm(request.POST)
    if form.is_valid():
        try:
            services.add_comment(expense, request.user, form.cleaned_data["body"])
        except services.ServiceError as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, _("Comment added."))
    else:
        messages.error(request, _("Comment cannot be empty."))
    return redirect("expenses:detail", pk=expense.pk)


@login_required
@require_POST
def comment_delete(request, pk):
    comment = get_object_or_404(ExpenseComment.objects.select_related("expense__group"), pk=pk)
    member_or_404(request, comment.expense.group_id)
    expense_id = comment.expense_id
    try:
        services.delete_comment(comment, request.user)
    except services.ServiceError as exc:
        messages.error(request, str(exc))
    else:
        messages.info(request, _("Comment deleted."))
    return redirect("expenses:detail", pk=expense_id)


@login_required
def recurring_list(request, group_id):
    group, membership = member_or_404(request, group_id)
    form = RecurringExpenseForm(group, request.POST or None, initial={"payer": request.user})
    if request.method == "POST":
        if group.archived:
            messages.error(request, _("This group is archived and read-only."))
        elif form.is_valid():
            d = form.cleaned_data
            rec = RecurringExpense.objects.create(
                group=group, title=d["title"], amount=d["amount"], currency=d["currency"],
                payer=d["payer"], category=d["category"], note=d["note"],
                frequency=d["frequency"], next_run=d["next_run"], created_by=request.user,
            )
            rec.participants.set(d["participants"])
            messages.success(request, _("Recurring expense scheduled."))
            return redirect("expenses:recurring_list", group_id=group.pk)
    items = list(group.recurring_expenses.select_related("payer", "category").prefetch_related("participants"))
    for r in items:
        r.can_manage = membership.is_admin or r.created_by_id == request.user.pk
    return render(request, "expenses/recurring.html", {"group": group, "membership": membership, "form": form, "items": items})


@login_required
@require_POST
def recurring_action(request, pk):
    rec = get_object_or_404(RecurringExpense.objects.select_related("group"), pk=pk)
    group, membership = member_or_404(request, rec.group_id)
    if not (membership.is_admin or rec.created_by_id == request.user.pk):
        raise Http404
    if group.archived:
        messages.error(request, _("This group is archived and read-only."))
        return redirect("expenses:recurring_list", group_id=group.pk)
    action = request.POST.get("action")
    if action == "toggle":
        rec.active = not rec.active
        rec.save(update_fields=["active"])
        messages.info(request, _("Recurring expense resumed.") if rec.active else _("Recurring expense paused."))
    elif action == "run_now":
        try:
            services.execute_recurring(rec, actor=request.user)
        except services.ServiceError as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, _("Expense generated from schedule."))
    elif action == "delete":
        rec.delete()
        messages.info(request, _("Recurring schedule deleted."))
    return redirect("expenses:recurring_list", group_id=group.pk)


@login_required
def expense_delete(request, pk):
    expense, group, _m = _expense_or_404(request, pk)
    if not services.can_edit_expense(request.user, expense):
        raise Http404
    if request.method == "POST":
        try:
            services.delete_expense(expense, request.user)
        except services.ServiceError as exc:
            messages.error(request, str(exc))
            return redirect("expenses:detail", pk=pk)
        messages.success(request, _("Expense deleted."))
        return redirect("groups:detail", pk=group.pk)
    return render(request, "expenses/delete.html", {"expense": expense, "group": group})


@login_required
def receipt(request, pk):
    expense, _g, _m = _expense_or_404(request, pk)
    if not expense.receipt:
        raise Http404
    try:
        fh = expense.receipt.open("rb")
    except FileNotFoundError:
        raise Http404
    resp = FileResponse(fh, content_type="image/jpeg")
    resp["X-Content-Type-Options"] = "nosniff"
    resp["Cache-Control"] = "private, max-age=300"
    return resp


@login_required
def settlement_add(request, group_id):
    group, _m = member_or_404(request, group_id)
    initial = {}
    if request.GET.get("to", "").isdigit():
        initial["to_user"] = request.GET["to"]
    if request.GET.get("amount"):
        initial["amount"] = request.GET["amount"]
    form = SettlementForm(group, request.user, request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        try:
            services.request_settlement(
                group, request.user, to_user=d["to_user"], amount=d["amount"], currency=d["currency"],
                date=d["date"], note=d["note"], manual_rate=d["manual_rate"],
            )
        except services.ServiceError as exc:
            form.add_error(None, str(exc))
        else:
            messages.success(request, _("Settlement recorded. Waiting for the recipient to confirm."))
            return redirect("groups:detail", pk=group.pk)
    return render(request, "expenses/settlement_form.html", {"form": form, "group": group})


@login_required
@require_POST
def settlement_action(request, pk):
    settlement = get_object_or_404(Settlement.objects.select_related("group", "from_user", "to_user"), pk=pk)
    member_or_404(request, settlement.group_id)
    try:
        if request.POST.get("action") == "confirm":
            services.confirm_settlement(settlement, request.user)
            messages.success(request, _("Settlement confirmed. Balances updated."))
        else:
            services.reject_settlement(settlement, request.user)
            messages.info(request, _("Settlement rejected."))
    except services.ServiceError as exc:
        messages.error(request, str(exc))
    return redirect("groups:detail", pk=settlement.group_id)
