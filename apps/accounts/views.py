import hmac
import json
import logging
import secrets
from pathlib import Path
from smtplib import SMTPException

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login, logout, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import PasswordChangeForm
from django.core import signing
from django.core.cache import cache
from django.core.mail import EmailMultiAlternatives
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext as _
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_POST

from apps.core import crypto, ratelimit
from apps.core.models import audit

from . import forms as f, totp
from .models import User
from .validators import normalize_gmail

log = logging.getLogger(__name__)
SALT = "accounts.email-verification"
CODE_TTL_SECONDS = 15 * 60
CODE_MAX_ATTEMPTS = 5


def make_token(user):
    return signing.dumps({"uid": user.pk}, salt=SALT)


def _code_cache_key(user_id):
    return f"email_verify_code:{user_id}"


def generate_verification_code(user):
    code = f"{secrets.randbelow(1_000_000):06d}"
    cache.set(
        _code_cache_key(user.pk),
        {"hash": crypto.keyed_hash(f"email-code:{user.pk}:{code}"), "tries": 0},
        CODE_TTL_SECONDS,
    )
    return code


def check_verification_code(user, code):
    key = _code_cache_key(user.pk)
    rec = cache.get(key)
    if not rec:
        return False
    expected = crypto.keyed_hash(f"email-code:{user.pk}:{code}")
    if hmac.compare_digest(rec["hash"], expected):
        cache.delete(key)
        return True
    tries = rec["tries"] + 1
    if tries >= CODE_MAX_ATTEMPTS:
        cache.delete(key)
    else:
        cache.set(key, {"hash": rec["hash"], "tries": tries}, CODE_TTL_SECONDS)
    return False


def send_verification_email(user, request=None):
    path = reverse("accounts:verify", args=[make_token(user)])
    if request is not None and request.get_host() != "testserver":
        link = request.build_absolute_uri(path)
    else:
        link = settings.SITE_URL.rstrip("/") + path
    code = generate_verification_code(user)
    ctx = {"user": user, "link": link, "code": code}
    text_body = render_to_string("accounts/email/verify.txt", ctx)
    html_body = render_to_string("accounts/email/verify.html", ctx)
    msg = EmailMultiAlternatives(
        subject=_("Verify your Expense Splitter account (code: %(code)s)") % {"code": code},
        body=text_body,
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=[user.email],
    )
    msg.attach_alternative(html_body, "text/html")
    try:
        msg.send(fail_silently=False)
        return True
    except (SMTPException, OSError) as exc:
        log.error("Failed to send verification email for user %s: %s", user.pk, exc)
        return False


def _activate_and_login(request, user):
    if not user.email_verified:
        user.email_verified = True
        user.save(update_fields=["email_verified"])
        audit(user, "account.verified", user.pk, request=request)
    request.session.pop("pending_verification_email", None)
    login(request, user, backend="apps.accounts.backends.EmailBackend")
    messages.success(request, _("Your email is verified. Welcome!"))
    return redirect("accounts:onboarding")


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
                sent = send_verification_email(user, request=request)
                request.session["pending_verification_email"] = user.email
                if not sent:
                    messages.warning(
                        request,
                        _("Your account was created, but we could not send the email right now. Check SMTP settings and try resending."),
                    )
                return redirect("accounts:verify_sent")
    return render(request, "accounts/register.html", {"form": form})


def _lookup_by_email(email, **extra):
    email = (email or "").strip().lower()
    if email.endswith("@gmail.com"):
        return User.objects.filter(email_normalized=normalize_gmail(email), **extra).first()
    return User.objects.filter(email=email, **extra).first()


def verify_sent(request):
    pending_email = request.session.get("pending_verification_email", "")
    initial = {"email": pending_email} if pending_email else None
    form = f.VerifyCodeForm(request.POST or None, initial=initial)
    if request.method == "POST":
        ip = ratelimit.client_ip(request)
        if ratelimit.is_limited("verify_code", ip, settings.LOGIN_RATE_LIMIT):
            messages.error(request, _("Too many verification attempts. Please try again later."))
        elif form.is_valid():
            email = form.cleaned_data["email"].strip().lower()
            code = form.cleaned_data["code"]
            user = _lookup_by_email(email, email_verified=False)
            if user and check_verification_code(user, code):
                ratelimit.reset("verify_code", ip)
                return _activate_and_login(request, user)
            ratelimit.hit("verify_code", ip, settings.LOGIN_RATE_LIMIT)
            form.add_error("code", _("Invalid or expired verification code. Please check your email or request a new one."))
    is_console = settings.DEBUG and settings.EMAIL_BACKEND.endswith("console.EmailBackend")
    return render(
        request,
        "accounts/verify_sent.html",
        {"email": pending_email, "form": form, "is_console_email": is_console},
    )


def verify_email(request, token):
    try:
        data = signing.loads(token, salt=SALT, max_age=settings.EMAIL_VERIFICATION_MAX_AGE)
        user = User.objects.get(pk=data["uid"])
    except (signing.BadSignature, User.DoesNotExist):
        return render(request, "accounts/verify_failed.html", status=400)
    if not user.is_active or user.is_deleted:
        return render(request, "accounts/verify_failed.html", status=400)
    if user.email_verified:
        messages.info(request, _("Your email is already verified. Please log in."))
        return redirect("accounts:login")
    return _activate_and_login(request, user)


def resend_verification(request):
    form = f.ResendVerificationForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        ip = ratelimit.client_ip(request)
        email = form.cleaned_data["email"].strip().lower()
        if not ratelimit.is_limited("resend", ip, settings.PASSWORD_RESET_RATE_LIMIT):
            ratelimit.hit("resend", ip, settings.PASSWORD_RESET_RATE_LIMIT)
            user = _lookup_by_email(email, email_verified=False)
            if user:
                sent = send_verification_email(user, request=request)
                request.session["pending_verification_email"] = user.email
                if not sent:
                    messages.warning(
                        request,
                        _("Could not send the email right now. Please check the server SMTP configuration."),
                    )
                    return redirect("accounts:verify_sent")
        messages.info(request, _("If that address needs verification, we sent a new code and link."))
        return redirect("accounts:verify_sent")
    return render(request, "accounts/resend_verification.html", {"form": form})


@sensitive_post_parameters("password")
def login_view(request):
    if request.user.is_authenticated:
        return redirect("core:dashboard")
    form = f.LoginForm(request, request.POST or None)
    if request.method == "POST" and form.is_valid():
        nxt = request.GET.get("next", "")
        safe_next = (
            nxt
            if nxt and url_has_allowed_host_and_scheme(nxt, allowed_hosts=None, require_https=request.is_secure())
            else ""
        )
        if form.user.totp_enabled:
            request.session["pending_2fa_uid"] = form.user.pk
            request.session["pending_2fa_at"] = timezone.now().timestamp()
            request.session["pending_2fa_next"] = safe_next
            return redirect("accounts:two_factor_verify")
        login(request, form.user)
        audit(form.user, "account.login", form.user.pk, request=request)
        return redirect(safe_next or "core:dashboard")
    return render(request, "accounts/login.html", {"form": form})


def _verify_user_2fa(user, code):
    """Verify either live TOTP code or consume a one-time recovery code. Returns (ok, used_recovery)."""
    if not (user.totp_enabled and user.totp_secret_encrypted):
        return False, False
    secret = crypto.decrypt_text(user.totp_secret_encrypted)
    cleaned = (code or "").strip().replace(" ", "")
    if totp.verify_totp(secret, cleaned):
        if not cache.add(f"totp_used:{user.pk}:{cleaned}", 1, 90):
            return False, False
        return True, False
    normalized = cleaned.upper().replace("-", "")
    hashed = crypto.keyed_hash(f"recovery:{user.pk}:{normalized}")
    if hashed in user.totp_recovery_hashes:
        remaining = [h for h in user.totp_recovery_hashes if h != hashed]
        user.totp_recovery_hashes = remaining
        user.save(update_fields=["totp_recovery_hashes"])
        return True, True
    return False, False


@sensitive_post_parameters("code")
def two_factor_verify(request):
    if request.user.is_authenticated:
        return redirect("core:dashboard")
    uid = request.session.get("pending_2fa_uid")
    started = request.session.get("pending_2fa_at", 0)
    if not uid or timezone.now().timestamp() - started > 600:
        for k in ("pending_2fa_uid", "pending_2fa_at", "pending_2fa_next"):
            request.session.pop(k, None)
        return redirect("accounts:login")
    user = User.objects.filter(pk=uid, is_active=True, totp_enabled=True).first()
    if user is None:
        return redirect("accounts:login")
    form = f.TotpCodeForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        ident = f"2fa:{user.pk}|{ratelimit.client_ip(request)}"
        if ratelimit.is_limited("2fa", ident, settings.LOGIN_RATE_LIMIT):
            form.add_error(None, _("Too many failed attempts. Please try again later."))
        else:
            ok, used_recovery = _verify_user_2fa(user, form.cleaned_data["code"])
            if ok:
                ratelimit.reset("2fa", ident)
                nxt = request.session.pop("pending_2fa_next", "")
                if nxt and not url_has_allowed_host_and_scheme(nxt, allowed_hosts=None, require_https=request.is_secure()):
                    nxt = ""
                request.session.pop("pending_2fa_uid", None)
                request.session.pop("pending_2fa_at", None)
                login(request, user, backend="apps.accounts.backends.EmailBackend")
                audit(user, "account.2fa_recovery_used" if used_recovery else "account.login", user.pk, request=request)
                if used_recovery:
                    messages.warning(request, _("Signed in with a one-time recovery code."))
                return redirect(nxt or "core:dashboard")
            ratelimit.hit("2fa", ident, settings.LOGIN_RATE_LIMIT)
            form.add_error("code", _("Invalid authenticator or recovery code."))
    return render(request, "accounts/two_factor_verify.html", {"form": form})


@login_required
@sensitive_post_parameters("code")
def two_factor_setup(request):
    if request.user.totp_enabled:
        return redirect("accounts:profile")
    secret = request.session.get("setup_totp_secret")
    if not secret:
        secret = totp.generate_secret()
        request.session["setup_totp_secret"] = secret
    form = f.TotpCodeForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        cleaned = form.cleaned_data["code"].strip().replace(" ", "")
        if totp.verify_totp(secret, cleaned):
            cache.add(f"totp_used:{request.user.pk}:{cleaned}", 1, 90)
            codes = totp.generate_recovery_codes()
            request.user.totp_secret_encrypted = crypto.encrypt_text(secret)
            request.user.totp_enabled = True
            request.user.totp_recovery_hashes = [
                crypto.keyed_hash(f"recovery:{request.user.pk}:{c.replace('-', '')}") for c in codes
            ]
            request.user.save(update_fields=["totp_secret_encrypted", "totp_enabled", "totp_recovery_hashes"])
            request.session.pop("setup_totp_secret", None)
            audit(request.user, "account.2fa_enable", request.user.pk, request=request)
            messages.success(request, _("Two-factor authentication is now enabled."))
            return render(request, "accounts/two_factor_recovery.html", {"codes": codes})
        form.add_error("code", _("That code did not match. Check your authenticator app and try again."))
    grouped_secret = " ".join(secret[i : i + 4] for i in range(0, len(secret), 4))
    return render(request, "accounts/two_factor_setup.html", {"form": form, "secret": grouped_secret})


@login_required
def two_factor_qr(request):
    from apps.groups.qr import make_qr_svg

    secret = request.session.get("setup_totp_secret")
    if not secret or request.user.totp_enabled:
        raise Http404
    svg = make_qr_svg(totp.provisioning_uri(secret, request.user.email))
    resp = HttpResponse(svg, content_type="image/svg+xml; charset=utf-8")
    resp["X-Content-Type-Options"] = "nosniff"
    resp["Cache-Control"] = "no-store"
    return resp


@login_required
@sensitive_post_parameters("password", "code")
def two_factor_disable(request):
    if not request.user.totp_enabled:
        return redirect("accounts:profile")
    form = f.Disable2faForm(request.user, request.POST or None)
    if request.method == "POST":
        ident = f"2fa_disable:{request.user.pk}|{ratelimit.client_ip(request)}"
        if ratelimit.is_limited("2fa_disable", ident, settings.LOGIN_RATE_LIMIT):
            form.add_error(None, _("Too many failed attempts. Please try again later."))
        elif form.is_valid():
            ok, _rec = _verify_user_2fa(request.user, form.cleaned_data["code"])
            if ok:
                ratelimit.reset("2fa_disable", ident)
                request.user.totp_secret_encrypted = ""
                request.user.totp_enabled = False
                request.user.totp_recovery_hashes = []
                request.user.save(update_fields=["totp_secret_encrypted", "totp_enabled", "totp_recovery_hashes"])
                audit(request.user, "account.2fa_disable", request.user.pk, request=request)
                messages.info(request, _("Two-factor authentication was disabled."))
                return redirect("accounts:profile")
            ratelimit.hit("2fa_disable", ident, settings.LOGIN_RATE_LIMIT)
            form.add_error("code", _("Invalid authenticator or recovery code."))
        else:
            ratelimit.hit("2fa_disable", ident, settings.LOGIN_RATE_LIMIT)
    return render(request, "accounts/two_factor_disable.html", {"form": form})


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
                cache.delete_many([f"lb:global:{p}" for p in ("month", "year", "all")])
                messages.success(request, _("Username updated."))
                return redirect("accounts:profile")
        elif action == "preferences":
            prefs_form = f.PreferencesForm(request.POST, instance=request.user)
            if prefs_form.is_valid():
                prefs_form.save()
                cache.delete_many([f"lb:global:{p}" for p in ("month", "year", "all")])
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
    from django.db import transaction
    from django.db.models import Q
    from apps.expenses.models import RecurringExpense, Settlement
    from apps.expenses.services import user_has_open_balance
    from apps.groups.models import Invitation, Membership

    blocked_balance = user_has_open_balance(request.user)
    sole_admin_groups = [
        m.group
        for m in Membership.objects.filter(user=request.user, role=Membership.ADMIN).select_related("group")
        if m.group.memberships.count() > 1 and m.group.memberships.filter(role=Membership.ADMIN).count() == 1
    ]
    blocked = blocked_balance or bool(sole_admin_groups)
    form = f.DeleteAccountForm(request.user, request.POST or None)
    if request.method == "POST" and not blocked and form.is_valid():
        user = request.user
        with transaction.atomic():
            audit(user, "account.delete", user.pk, request=request)
            Settlement.objects.filter(status=Settlement.PENDING).filter(
                Q(from_user=user) | Q(to_user=user)
            ).update(status=Settlement.REJECTED)
            Invitation.objects.filter(status=Invitation.PENDING).filter(
                Q(invitee=user) | Q(invited_by=user)
            ).update(status=Invitation.DECLINED)
            RecurringExpense.objects.filter(payer=user, active=True).update(active=False)
            for rec in RecurringExpense.objects.filter(participants=user):
                rec.participants.remove(user)
            Membership.objects.filter(user=user).delete()
            user.anonymize()
        logout(request)
        messages.info(request, _("Your account was deleted."))
        return redirect("core:home")
    return render(request, "accounts/delete_account.html", {
        "form": form, "blocked": blocked, "blocked_balance": blocked_balance, "sole_admin_groups": sole_admin_groups,
    })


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
