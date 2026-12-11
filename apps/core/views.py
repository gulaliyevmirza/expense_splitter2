from decimal import Decimal

from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render

from apps.expenses.models import Settlement
from apps.expenses.services import compute_balances
from apps.groups.models import Invitation, Membership


def home(request):
    if request.user.is_authenticated:
        return redirect("core:dashboard")
    return render(request, "core/home.html")


@login_required
def dashboard(request):
    rows = []
    for m in Membership.objects.filter(user=request.user).select_related("group"):
        rows.append({"group": m.group, "balance": compute_balances(m.group).get(request.user.pk, Decimal("0.00"))})
    return render(request, "core/dashboard.html", {
        "rows": rows,
        "pending_in": Settlement.objects.filter(to_user=request.user, status=Settlement.PENDING).select_related("group", "from_user"),
        "invitations": Invitation.objects.filter(invitee=request.user, status=Invitation.PENDING).select_related("group"),
    })


def privacy(request):
    return render(request, "core/privacy.html")


def terms(request):
    return render(request, "core/terms.html")
