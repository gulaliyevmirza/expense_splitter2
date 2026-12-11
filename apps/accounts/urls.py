from django.conf import settings
from django.contrib.auth import views as auth_views
from django.shortcuts import render
from django.urls import path, reverse_lazy

from apps.core import ratelimit

from . import views

app_name = "accounts"


class LimitedPasswordResetView(auth_views.PasswordResetView):
    template_name = "accounts/password_reset.html"
    email_template_name = "accounts/email/password_reset.txt"
    subject_template_name = "accounts/email/password_reset_subject.txt"
    success_url = reverse_lazy("accounts:password_reset_done")

    def post(self, request, *args, **kwargs):
        ip = ratelimit.client_ip(request)
        if ratelimit.is_limited("pwreset", ip, settings.PASSWORD_RESET_RATE_LIMIT):
            return render(request, "accounts/rate_limited.html", status=429)
        ratelimit.hit("pwreset", ip, settings.PASSWORD_RESET_RATE_LIMIT)
        return super().post(request, *args, **kwargs)


urlpatterns = [
    path("register/", views.register, name="register"),
    path("register/sent/", views.verify_sent, name="verify_sent"),
    path("verify/<str:token>/", views.verify_email, name="verify"),
    path("verify-resend/", views.resend_verification, name="resend_verification"),
    path("login/", views.login_view, name="login"),
    path("2fa/verify/", views.two_factor_verify, name="two_factor_verify"),
    path("2fa/setup/", views.two_factor_setup, name="two_factor_setup"),
    path("2fa/qr/", views.two_factor_qr, name="two_factor_qr"),
    path("2fa/disable/", views.two_factor_disable, name="two_factor_disable"),
    path("logout/", views.logout_view, name="logout"),
    path("onboarding/", views.onboarding, name="onboarding"),
    path("profile/", views.profile, name="profile"),
    path("profile/password/", views.password_change, name="password_change"),
    path("profile/delete/", views.delete_account, name="delete"),
    path("profile/export/", views.export_data, name="export"),
    path("theme/", views.set_theme, name="set_theme"),
    path("avatar/<int:user_id>/", views.avatar, name="avatar"),
    path("password-reset/", LimitedPasswordResetView.as_view(), name="password_reset"),
    path(
        "password-reset/done/",
        auth_views.PasswordResetDoneView.as_view(template_name="accounts/password_reset_done.html"),
        name="password_reset_done",
    ),
    path(
        "password-reset/<uidb64>/<token>/",
        auth_views.PasswordResetConfirmView.as_view(
            template_name="accounts/password_reset_confirm.html",
            success_url=reverse_lazy("accounts:password_reset_complete"),
        ),
        name="password_reset_confirm",
    ),
    path(
        "password-reset/complete/",
        auth_views.PasswordResetCompleteView.as_view(template_name="accounts/password_reset_complete.html"),
        name="password_reset_complete",
    ),
]
