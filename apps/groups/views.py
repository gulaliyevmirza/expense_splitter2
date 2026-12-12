from decimal import Decimal

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Q, Sum
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from apps.core import ratelimit
from apps.core.models import AuditLog, audit
from apps.accounts.validators import normalize_gmail
from apps.expenses.models import Category, Expense, ExpenseComment, Settlement
from apps.expenses.services import compute_balances, group_is_settled, simplify_debts
from apps.notifications.models import Notification
from apps.notifications.services import notify

from .forms import CategoryForm, GroupForm, InviteForm
from .models import Group, Invitation, Membership
from .qr import make_qr_svg

User = get_user_model()


def member_or_404(request, pk):
    """Object-level authorization (SEC-5): non-members get 404, never a hint the group exists."""
    membership = Membership.objects.filter(group_id=pk, user=request.user).select_related("group").first()
    if membership is None:
        raise Http404
    return membership.group, membership


def admin_or_404(request, pk):
    group, membership = member_or_404(request, pk)
    if not membership.is_admin:
        raise Http404
    return group, membership


def categories_for(group):
    return Category.objects.filter(Q(group__isnull=True) | Q(group=group), hidden=False)


@login_required
def group_list(request):
    memberships = Membership.objects.filter(user=request.user).select_related("group")
    invitations = Invitation.objects.filter(invitee=request.user, status=Invitation.PENDING).select_related("group", "invited_by")
    return render(request, "groups/list.html", {"memberships": memberships, "invitations": invitations})


@login_required
def group_create(request):
    form = GroupForm(request.POST or None, initial={"base_currency": "AZN"})
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        group = Group.objects.create(
            name=d["name"], description=d["description"], base_currency=d["base_currency"], created_by=request.user
        )
        Membership.objects.create(group=group, user=request.user, role=Membership.ADMIN)
        audit(request.user, "group.create", group.pk, request=request)
        messages.success(request, _("Group created. Invite your friends!"))
        return redirect("groups:members", pk=group.pk)
    return render(request, "groups/form.html", {"form": form, "title": _("Create group")})


@login_required
def group_detail(request, pk):
    group, membership = member_or_404(request, pk)
    members = list(group.memberships.select_related("user"))
    balances = compute_balances(group)
    users = {m.user_id: m.user for m in members}
    for e in Expense.objects.filter(group=group).select_related("payer"):
        users.setdefault(e.payer_id, e.payer)
    rows = [{"user": m.user, "role": m.role, "balance": balances.get(m.user_id, Decimal("0.00"))} for m in members]
    plan = [
        {"debtor": users.get(d) or User.objects.get(pk=d), "creditor": users.get(c) or User.objects.get(pk=c), "amount": a}
        for d, c, a in simplify_debts(balances)
    ]
    total = Expense.objects.filter(group=group).aggregate(t=Sum("amount_base"))["t"] or Decimal("0.00")

    qs = Expense.objects.filter(group=group).select_related("payer", "category")
    f = request.GET
    if f.get("category", "").isdigit():
        qs = qs.filter(category_id=f["category"])
    if f.get("member", "").isdigit():
        qs = qs.filter(Q(payer_id=f["member"]) | Q(shares__user_id=f["member"])).distinct()
    if f.get("currency"):
        qs = qs.filter(currency=f["currency"].upper())
    if f.get("from"):
        qs = qs.filter(date__gte=f["from"]) if _is_date(f["from"]) else qs
    if f.get("to"):
        qs = qs.filter(date__lte=f["to"]) if _is_date(f["to"]) else qs
    page = Paginator(qs, 25).get_page(f.get("page"))

    pending_in = Settlement.objects.filter(group=group, to_user=request.user, status=Settlement.PENDING).select_related("from_user")
    pending_out = Settlement.objects.filter(group=group, from_user=request.user, status=Settlement.PENDING).select_related("to_user")
    recent_settlements = Settlement.objects.filter(group=group, status=Settlement.CONFIRMED).select_related("from_user", "to_user")[:10]
    params = f.copy()
    params.pop("page", None)
    return render(request, "groups/detail.html", {
        "group": group, "membership": membership, "rows": rows, "plan": plan, "total": total,
        "page": page, "categories": categories_for(group), "members": members,
        "currencies": settings.SUPPORTED_CURRENCIES, "filters": f, "filter_qs": params.urlencode(),
        "pending_in": pending_in, "pending_out": pending_out, "recent_settlements": recent_settlements,
        "my_balance": balances.get(request.user.pk, Decimal("0.00")),
        "can_archive": (not group.archived) and all(b == 0 for b in balances.values()),
    })


def _is_date(value):
    import datetime

    try:
        datetime.date.fromisoformat(value)
        return True
    except ValueError:
        return False


@login_required
def group_settings(request, pk):
    group, membership = admin_or_404(request, pk)
    form = GroupForm(request.POST or None, initial={
        "name": group.name, "description": group.description, "base_currency": group.base_currency,
    })
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        if d["base_currency"] != group.base_currency:
            if group.has_expenses():
                form.add_error("base_currency", _("Base currency cannot change once the group has expenses."))
                return render(request, "groups/settings.html", _settings_ctx(group, form))
            group.base_currency = d["base_currency"]
        group.name, group.description = d["name"], d["description"]
        group.save()
        audit(request.user, "group.update", group.pk, request=request)
        messages.success(request, _("Group updated."))
        return redirect("groups:settings", pk=group.pk)
    return render(request, "groups/settings.html", _settings_ctx(group, form))


def _settings_ctx(group, form):
    return {
        "group": group, "form": form, "category_form": CategoryForm(),
        "custom_categories": Category.objects.filter(group=group),
        "default_categories": Category.objects.filter(group__isnull=True),
        "can_archive": (not group.archived) and group_is_settled(group),
    }


@login_required
@require_POST
def group_archive(request, pk):
    group, _m = admin_or_404(request, pk)
    if group.archived:
        group.archived = False
        messages.success(request, _("Group restored."))
    elif group_is_settled(group):
        group.archived = True
        messages.success(request, _("Group archived (read-only)."))
    else:
        messages.error(request, _("All balances must be settled before archiving."))
    group.save(update_fields=["archived"])
    audit(request.user, "group.archive_toggle", group.pk, {"archived": group.archived}, request)
    return redirect("groups:detail", pk=group.pk)


@login_required
def group_delete(request, pk):
    group, _m = admin_or_404(request, pk)
    if request.method == "POST":
        if request.POST.get("confirm") == group.name:
            audit(request.user, "group.delete", group.pk, {"name": group.name}, request)
            group.delete()
            messages.success(request, _("Group deleted."))
            return redirect("groups:list")
        messages.error(request, _("Group name did not match."))
    return render(request, "groups/delete.html", {"group": group})


@login_required
def members(request, pk):
    group, membership = member_or_404(request, pk)
    form = InviteForm(request.POST or None)
    if request.method == "POST" and membership.is_admin and form.is_valid():
        if group.archived:
            messages.error(request, _("This group is archived and read-only."))
            return redirect("groups:members", pk=group.pk)
        ident = request.user.pk
        if ratelimit.is_limited("invite", ident, settings.INVITE_RATE_LIMIT):
            messages.error(request, _("Too many invitations. Try again later."))
        else:
            ratelimit.hit("invite", ident, settings.INVITE_RATE_LIMIT)
            q = form.cleaned_data["query"].strip()
            target = User.objects.filter(is_active=True, email_verified=True).filter(
                Q(username_lower=q.lower()) | Q(email_normalized=normalize_gmail(q))
            ).first()
            # The same neutral message is shown whether or not the user exists (no account enumeration).
            if target and not Membership.objects.filter(group=group, user=target).exists():
                inv, created = Invitation.objects.get_or_create(
                    group=group, invitee=target, status=Invitation.PENDING, defaults={"invited_by": request.user}
                )
                if created:
                    notify(target, Notification.GROUP_ADDED, f"Invitation to {group.name}",
                           f"{request.user.display_name} invited you to join.", "/groups/")
            messages.success(request, _("If that user exists, an invitation was sent."))
        return redirect("groups:members", pk=group.pk)
    memberships = list(group.memberships.select_related("user"))
    balances = compute_balances(group)
    for m in memberships:
        m.balance = balances.get(m.user_id, Decimal("0.00"))
    return render(request, "groups/members.html", {
        "group": group, "membership": membership, "form": form, "memberships": memberships,
        "pending": group.invitations.filter(status=Invitation.PENDING).select_related("invitee"),
        "invite_url": _invite_url(request, group),
    })


def _invite_url(request, group):
    return request.build_absolute_uri(reverse("groups:join", args=[group.invite_token]))


@login_required
def invite_qr(request, pk):
    group, _m = admin_or_404(request, pk)
    svg = make_qr_svg(_invite_url(request, group))
    resp = HttpResponse(svg, content_type="image/svg+xml; charset=utf-8")
    resp["X-Content-Type-Options"] = "nosniff"
    resp["Cache-Control"] = "no-store"
    if request.GET.get("download") == "1":
        resp["Content-Disposition"] = f'attachment; filename="invite-group-{group.pk}.svg"'
    return resp


@login_required
@require_POST
def member_action(request, pk, user_id):
    group, membership = admin_or_404(request, pk)
    if group.archived:
        messages.error(request, _("This group is archived and read-only."))
        return redirect("groups:members", pk=group.pk)
    target = get_object_or_404(Membership, group=group, user_id=user_id)
    action = request.POST.get("action")
    if action == "promote":
        target.role = Membership.ADMIN
        target.save(update_fields=["role"])
        audit(request.user, "group.promote", group.pk, {"user": user_id}, request)
        messages.success(request, _("Member promoted to admin."))
    elif action == "remove":
        if target.user_id == request.user.pk:
            messages.error(request, _("Use “Leave group” to remove yourself."))
        elif compute_balances(group).get(target.user_id, 0) != 0:
            messages.error(request, _("That member has an unsettled balance. Settle first."))
        else:
            target.delete()
            audit(request.user, "group.remove_member", group.pk, {"user": user_id}, request)
            messages.success(request, _("Member removed."))
    return redirect("groups:members", pk=group.pk)


@login_required
@require_POST
def leave(request, pk):
    group, membership = member_or_404(request, pk)
    if compute_balances(group).get(request.user.pk, 0) != 0:
        messages.error(request, _("Your balance is not zero. Please settle up before leaving."))
        return redirect("groups:detail", pk=group.pk)
    if membership.is_admin and group.memberships.filter(role=Membership.ADMIN).count() == 1 and group.memberships.count() > 1:
        messages.error(request, _("Promote another admin before leaving."))
        return redirect("groups:members", pk=group.pk)
    membership.delete()
    audit(request.user, "group.leave", group.pk, request=request)
    messages.success(request, _("You left the group."))
    return redirect("groups:list")


@login_required
@require_POST
def invitation_respond(request, invitation_id):
    inv = get_object_or_404(
        Invitation.objects.select_related("group", "invited_by"),
        pk=invitation_id, invitee=request.user, status=Invitation.PENDING,
    )
    if request.POST.get("action") == "accept":
        if inv.group.archived:
            messages.error(request, _("This group is archived and read-only."))
            return redirect("groups:list")
        Membership.objects.get_or_create(group=inv.group, user=request.user)
        inv.status = Invitation.ACCEPTED
        if inv.invited_by:
            notify(inv.invited_by, Notification.GROUP_ADDED, f"{request.user.display_name} joined {inv.group.name}")
        messages.success(request, _("You joined %(g)s.") % {"g": inv.group.name})
    else:
        inv.status = Invitation.DECLINED
    inv.save(update_fields=["status"])
    return redirect("groups:list")


@login_required
def join_by_link(request, token):
    group = get_object_or_404(Group, invite_token=token)
    if Membership.objects.filter(group=group, user=request.user).exists():
        return redirect("groups:detail", pk=group.pk)
    if request.method == "POST":
        if group.archived:
            messages.error(request, _("This group is archived."))
            return redirect("groups:list")
        Membership.objects.create(group=group, user=request.user)
        notify_admins = group.admins()
        for a in notify_admins:
            notify(a, Notification.GROUP_ADDED, f"{request.user.display_name} joined {group.name}")
        audit(request.user, "group.join_link", group.pk, request=request)
        messages.success(request, _("You joined %(g)s.") % {"g": group.name})
        return redirect("groups:detail", pk=group.pk)
    return render(request, "groups/join.html", {"group": group})


@login_required
@require_POST
def regenerate_link(request, pk):
    import uuid

    group, _m = admin_or_404(request, pk)
    if group.archived:
        messages.error(request, _("This group is archived and read-only."))
        return redirect("groups:members", pk=group.pk)
    group.invite_token = uuid.uuid4()
    group.save(update_fields=["invite_token"])
    messages.success(request, _("Invite link regenerated. The old link no longer works."))
    return redirect("groups:members", pk=group.pk)


@login_required
@require_POST
def category_action(request, pk):
    group, _m = admin_or_404(request, pk)
    action = request.POST.get("action")
    if action == "add":
        form = CategoryForm(request.POST)
        if form.is_valid():
            Category.objects.create(group=group, **form.cleaned_data)
            messages.success(request, _("Category added."))
        else:
            messages.error(request, _("Invalid category."))
    else:
        raw_id = request.POST.get("category_id", "")
        if not raw_id.isdigit():
            raise Http404
        cat = get_object_or_404(Category, pk=int(raw_id), group=group)
        if action == "rename" and request.POST.get("name", "").strip():
            cat.name = request.POST["name"].strip()[:40]
        elif action == "toggle":
            cat.hidden = not cat.hidden
        cat.save()
        messages.success(request, _("Category updated."))
    return redirect("groups:settings", pk=group.pk)


@login_required
def group_activity(request, pk):
    group, membership = member_or_404(request, pk)
    events = []
    for e in Expense.objects.filter(group=group).select_related("payer", "category").order_by("-created_at")[:30]:
        events.append({
            "at": e.created_at, "icon": "receipt", "kind": _("Expense"),
            "text": _("%(payer)s added “%(title)s” (%(amt)s %(cur)s)") % {
                "payer": e.payer.display_name, "title": e.title, "amt": e.amount, "cur": e.currency,
            },
            "url": reverse("expenses:detail", args=[e.pk]),
        })
    for s in Settlement.objects.filter(group=group).select_related("from_user", "to_user").order_by("-created_at")[:20]:
        events.append({
            "at": s.confirmed_at or s.created_at, "icon": "repeat", "kind": s.get_status_display(),
            "text": _("%(from_u)s → %(to_u)s: %(amt)s %(cur)s (%(status)s)") % {
                "from_u": s.from_user.display_name, "to_u": s.to_user.display_name,
                "amt": s.amount, "cur": s.currency, "status": s.get_status_display(),
            },
            "url": reverse("groups:detail", args=[group.pk]),
        })
    for c in ExpenseComment.objects.filter(expense__group=group).select_related("author", "expense").order_by("-created_at")[:20]:
        events.append({
            "at": c.created_at, "icon": "message-square", "kind": _("Comment"),
            "text": _("%(author)s commented on “%(title)s”: %(snippet)s") % {
                "author": c.author.display_name, "title": c.expense.title, "snippet": c.body[:80],
            },
            "url": reverse("expenses:detail", args=[c.expense_id]),
        })
    for a in AuditLog.objects.filter(target=str(group.pk), action__startswith="group.").select_related("actor").order_by("-created_at")[:20]:
        events.append({
            "at": a.created_at, "icon": "activity", "kind": a.action,
            "text": f"{a.actor.display_name if a.actor else 'System'} · {a.action}",
            "url": "",
        })
    events.sort(key=lambda x: x["at"], reverse=True)
    return render(request, "groups/activity.html", {"group": group, "membership": membership, "events": events[:60]})
