import json
from pathlib import Path

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login, logout, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import PasswordChangeForm
from django.core import signing
from django.core.mail import send_mail
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_POST

from apps.core import ratelimit
from apps.core.models import audit

from . import forms as f
from .models import User

SALT = "accounts.email-verification"


def make_token(user):
    return signing.dumps({"uid": user.pk}, salt=SALT)


def send_verification_email(user):
    link = settings.SITE_URL + reverse("accounts:verify", args=[make_token(user)])
    body = render_to_string("accounts/email/verify.txt", {"user": user, "link": link})
    send_mail(_("Verify your Expense Splitter account"), body, settings.DEFAULT_FROM_EMAIL, [user.email])


@sensitive_post_parameters("fin", "password1", "password2")
def register(request):
    if request.user.is_authenticated:
        return redirect("core:dashboard")
    form = f.RegisterForm(request.POST or None)
    if request.method == "POST":
        ip = ratelimit.client_ip(request)
        if ratelimit.is_limited("register", ip, settings.REGISTER_RATE_LIMIT):
            messages.error(request, _("Too many registration attempts. Please try again later."))
        else:
            ratelimit.hit("register", ip, settings.REGISTER_RATE_LIMIT)
            if form.is_valid():
                d = form.cleaned_data
                user = User.objects.create_user(
                    d["email"], d["password1"], full_name=d["full_name"], fin=d["fin"],
                    terms_accepted_at=timezone.now(),
                )
                audit(user, "account.register", user.pk, request=request)
                send_verification_email(user)
                request.session["pending_verification_email"] = user.email
                return redirect("accounts:verify_sent")
    return render(request, "accounts/register.html", {"form": form})


def verify_sent(request):
    return render(request, "accounts/verify_sent.html", {"email": request.session.get("pending_verification_email")})


def verify_email(request, token):
    try:
        data = signing.loads(token, salt=SALT, max_age=settings.EMAIL_VERIFICATION_MAX_AGE)
        user = User.objects.get(pk=data["uid"])
    except (signing.BadSignature, User.DoesNotExist):
        return render(request, "accounts/verify_failed.html", status=400)
    if not user.email_verified:
        user.email_verified = True
        user.save(update_fields=["email_verified"])
        audit(user, "account.verified", user.pk, request=request)
    login(request, user, backend="apps.accounts.backends.EmailBackend")
    messages.success(request, _("Your email is verified. Welcome!"))
    return redirect("accounts:onboarding")


def resend_verification(request):
    form = f.ResendVerificationForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        ip = ratelimit.client_ip(request)
        if not ratelimit.is_limited("resend", ip, settings.PASSWORD_RESET_RATE_LIMIT):
            ratelimit.hit("resend", ip, settings.PASSWORD_RESET_RATE_LIMIT)
            user = User.objects.filter(email=form.cleaned_data["email"].strip().lower(), email_verified=False).first()
            if user:
                send_verification_email(user)
        messages.info(request, _("If that address needs verification, we sent a new link."))
        return redirect("accounts:login")
    return render(request, "accounts/resend_verification.html", {"form": form})


@sensitive_post_parameters("password")
def login_view(request):
    if request.user.is_authenticated:
        return redirect("core:dashboard")
    form = f.LoginForm(request, request.POST or None)
    if request.method == "POST" and form.is_valid():
        login(request, form.user)
        audit(form.user, "account.login", form.user.pk, request=request)
        nxt = request.GET.get("next", "")
        if nxt.startswith("/") and not nxt.startswith("//"):
            return redirect(nxt)
        return redirect("core:dashboard")
    return render(request, "accounts/login.html", {"form": form})


@require_POST
def logout_view(request):
    logout(request)
    return redirect("core:home")


@login_required
def onboarding(request):
    form = f.UsernameForm(request.POST or None, instance=request.user)
    avatar_form = f.AvatarForm()
    if request.method == "POST":
        if "avatar" in request.FILES:
            avatar_form = f.AvatarForm(request.POST, request.FILES)
            if avatar_form.is_valid():
                _set_avatar(request.user, avatar_form.cleaned_data["avatar"])
                messages.success(request, _("Profile picture saved."))
                return redirect("accounts:onboarding")
        elif form.is_valid():
            form.save()
            messages.success(request, _("Username saved."))
            return redirect("accounts:onboarding")
    return render(request, "accounts/onboarding.html", {"form": form, "avatar_form": avatar_form})


def _set_avatar(user, content):
    if user.avatar:
        user.avatar.delete(save=False)
    user.avatar.save("avatar.jpg", content, save=True)


@login_required
def profile(request):
    username_form = f.UsernameForm(instance=request.user)
    prefs_form = f.PreferencesForm(instance=request.user)
    avatar_form = f.AvatarForm()
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "username":
            username_form = f.UsernameForm(request.POST, instance=request.user)
            if username_form.is_valid():
                username_form.save()
                messages.success(request, _("Username updated."))
                return redirect("accounts:profile")
        elif action == "preferences":
            prefs_form = f.PreferencesForm(request.POST, instance=request.user)
            if prefs_form.is_valid():
                prefs_form.save()
                messages.success(request, _("Preferences saved."))
                return redirect("accounts:profile")
        elif action == "avatar":
            avatar_form = f.AvatarForm(request.POST, request.FILES)
            if avatar_form.is_valid():
                _set_avatar(request.user, avatar_form.cleaned_data["avatar"])
                messages.success(request, _("Profile picture updated."))
                return redirect("accounts:profile")
        elif action == "remove_avatar":
            if request.user.avatar:
                request.user.avatar.delete(save=True)
            messages.success(request, _("Profile picture removed."))
            return redirect("accounts:profile")
    from apps.gamification.models import UserBadge
    from apps.gamification.services import BADGES

    earned_badges = [
        {"name": BADGES[b.code][0], "desc": BADGES[b.code][1], "icon": BADGES[b.code][2], "earned_at": b.earned_at}
        for b in UserBadge.objects.filter(user=request.user) if b.code in BADGES
    ]
    return render(
        request,
        "accounts/profile.html",
        {
            "username_form": username_form, "prefs_form": prefs_form, "avatar_form": avatar_form,
            "earned_badges": earned_badges,
        },
    )


@login_required
@sensitive_post_parameters()
def password_change(request):
    form = PasswordChangeForm(request.user, request.POST or None)
    for field in form.fields.values():
        field.widget.attrs["class"] = "input"
    if request.method == "POST" and form.is_valid():
        user = form.save()
        update_session_auth_hash(request, user)
        audit(user, "account.password_change", user.pk, request=request)
        messages.success(request, _("Password changed."))
        return redirect("accounts:profile")
    return render(request, "accounts/password_change.html", {"form": form})


@login_required
@sensitive_post_parameters("password")
def delete_account(request):
    from apps.expenses.services import user_has_open_balance

    blocked = user_has_open_balance(request.user)
    form = f.DeleteAccountForm(request.user, request.POST or None)
    if request.method == "POST" and not blocked and form.is_valid():
        from apps.groups.models import Membership

        user = request.user
        audit(user, "account.delete", user.pk, request=request)
        Membership.objects.filter(user=user).delete()
        logout(request)
        user.anonymize()
        messages.info(request, _("Your account was deleted."))
        return redirect("core:home")
    return render(request, "accounts/delete_account.html", {"form": form, "blocked": blocked})


@login_required
def export_data(request):
    from apps.expenses.models import Expense, Settlement

    user = request.user
    data = {
        "account": {
            "email": user.email, "username": user.username, "full_name": user.full_name,
            "joined": user.date_joined.isoformat(),
            # FIN is deliberately excluded from exports (SEC-3).
        },
        "groups": [m.group.name for m in user.memberships.select_related("group")],
        "expenses_paid": list(
            Expense.objects.filter(payer=user).values("title", "amount", "currency", "date", "group__name")
        ),
        "settlements": list(
            Settlement.objects.filter(from_user=user).values("amount", "currency", "date", "status", "group__name")
            | Settlement.objects.filter(to_user=user).values("amount", "currency", "date", "status", "group__name")
        ),
    }
    resp = HttpResponse(json.dumps(data, indent=2, default=str), content_type="application/json")
    resp["Content-Disposition"] = 'attachment; filename="my-data.json"'
    return resp


@login_required
@require_POST
def set_theme(request):
    theme = request.POST.get("theme")
    if theme not in dict(User.THEMES):
        return JsonResponse({"ok": False}, status=400)
    request.user.theme = theme
    request.user.save(update_fields=["theme"])
    return JsonResponse({"ok": True})


DEFAULT_AVATAR_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><rect width="64" height="64" fill="#64748b"/>'
    '<circle cx="32" cy="24" r="12" fill="#e2e8f0"/><path d="M8 64c2-16 14-24 24-24s22 8 24 24z" fill="#e2e8f0"/></svg>'
)


@login_required
def avatar(request, user_id):
    user = get_object_or_404(User, pk=user_id)
    if not user.avatar:
        resp = HttpResponse(DEFAULT_AVATAR_SVG, content_type="image/svg+xml")
    else:
        try:
            resp = FileResponse(user.avatar.open("rb"), content_type="image/jpeg")
        except FileNotFoundError:
            raise Http404
    resp["X-Content-Type-Options"] = "nosniff"
    resp["Cache-Control"] = "private, max-age=300"
    return resp
