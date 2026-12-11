from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from apps.core.models import AuditLog
from apps.groups.views import member_or_404

from . import services
from .forms import ExpenseForm, SettlementForm
from .models import Expense, Settlement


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
                receipt=d["receipt"], manual_rate=d["manual_rate"],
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
    initial = {
        "title": expense.title, "amount": expense.amount, "currency": expense.currency, "date": expense.date,
        "payer": expense.payer, "category": expense.category, "note": expense.note,
        "participants": [s.user for s in expense.shares.select_related("user")],
    }
    form = ExpenseForm(group, request.POST or None, request.FILES or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        try:
            services.update_expense(
                expense, request.user, title=d["title"], amount=d["amount"], currency=d["currency"], date=d["date"],
                payer=d["payer"], category=d["category"], participants=list(d["participants"]), note=d["note"],
                receipt=d["receipt"], manual_rate=d["manual_rate"],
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
    return render(request, "expenses/detail.html", {
        "expense": expense, "group": group, "shares": expense.shares.select_related("user"),
        "audit_trail": audit_trail, "can_edit": services.can_edit_expense(request.user, expense),
    })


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
    resp = FileResponse(expense.receipt.open("rb"), content_type="image/jpeg")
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
