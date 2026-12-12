from django.contrib.auth.decorators import login_required
from django.shortcuts import render
from django.utils.translation import gettext_lazy as _

from apps.groups.models import Membership

from .models import UserBadge
from .services import BADGES, leaderboard

PERIODS = [("month", _("This month")), ("year", _("This year")), ("all", _("All time"))]


@login_required
def leaderboard_view(request):
    period = request.GET.get("period", "month")
    if period not in dict(PERIODS):
        period = "month"
    memberships = Membership.objects.filter(user=request.user).select_related("group")
    scope = request.GET.get("group", "global")
    group = None
    if scope != "global":
        m = memberships.filter(group_id=scope if scope.isdigit() else 0).first()
        if m is None:
            scope = "global"
        else:
            group = m.group
    rows = leaderboard(group, period)
    return render(request, "gamification/leaderboard.html", {
        "rows": rows, "periods": PERIODS, "period": period, "scope": scope,
        "group": group, "memberships": memberships,
    })


@login_required
def badges_view(request):
    earned = {b.code: b for b in UserBadge.objects.filter(user=request.user)}
    items = [{"code": c, "name": n, "desc": d, "icon": i, "earned": earned.get(c)} for c, (n, d, i) in BADGES.items()]
    return render(request, "gamification/badges.html", {"items": items})
