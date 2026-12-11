from collections import defaultdict
from decimal import Decimal

from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render

from apps.expenses.models import Expense, Settlement
from apps.expenses.services import compute_balances
from apps.groups.models import Invitation, Membership


def home(request):
    if request.user.is_authenticated:
        return redirect("core:dashboard")
    return render(request, "core/home.html")


@login_required
def dashboard(request):
    rows = []
    group_ids = []
    quick_group = None
    totals = defaultdict(lambda: {"owed": Decimal("0.00"), "owe": Decimal("0.00"), "net": Decimal("0.00")})
    for m in Membership.objects.filter(user=request.user).select_related("group"):
        bal = compute_balances(m.group).get(request.user.pk, Decimal("0.00"))
        rows.append({"group": m.group, "balance": bal})
        group_ids.append(m.group_id)
        if quick_group is None and not m.group.archived:
            quick_group = m.group
        cur = totals[m.group.base_currency]
        if bal > 0:
            cur["owed"] += bal
        elif bal < 0:
            cur["owe"] += -bal
        cur["net"] += bal
    recent_expenses = (
        Expense.objects.filter(group_id__in=group_ids).select_related("group", "payer", "category")[:8]
        if group_ids
        else []
    )
    return render(request, "core/dashboard.html", {
        "rows": rows,
        "summary": sorted(totals.items()),
        "quick_group": quick_group,
        "recent_expenses": recent_expenses,
        "pending_in": Settlement.objects.filter(to_user=request.user, status=Settlement.PENDING).select_related("group", "from_user"),
        "invitations": Invitation.objects.filter(invitee=request.user, status=Invitation.PENDING).select_related("group"),
    })


def privacy(request):
    return render(request, "core/privacy.html")


def terms(request):
    return render(request, "core/terms.html")


def web_manifest(request):
    from django.http import JsonResponse

    data = {
        "name": "Expense Splitter",
        "short_name": "ExpenseSplit",
        "description": "Record shared expenses, convert currencies, and settle group debts.",
        "start_url": "/dashboard/",
        "scope": "/",
        "display": "standalone",
        "background_color": "#f6f8fc",
        "theme_color": "#2563eb",
        "icons": [
            {"src": "/static/img/icon.svg", "sizes": "any", "type": "image/svg+xml", "purpose": "any maskable"},
        ],
    }
    resp = JsonResponse(data, content_type="application/manifest+json")
    resp["Cache-Control"] = "public, max-age=3600"
    return resp
