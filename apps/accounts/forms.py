import io

from django import forms
from django.contrib.auth import authenticate, get_user_model, password_validation
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.utils.translation import gettext_lazy as _
from PIL import Image, ImageOps, UnidentifiedImageError

from apps.core import crypto, ratelimit
from django.conf import settings

from . import validators as v

User = get_user_model()

AVATAR_MAX_BYTES = 2 * 1024 * 1024
AVATAR_FORMATS = {"JPEG", "PNG", "WEBP"}


def _attrs(rule=None, **extra):
    attrs = {"class": "input"}
    if rule:
        attrs["data-rule"] = rule
    attrs.update(extra)
    return attrs


class RegisterForm(forms.Form):
    email = forms.CharField(
        label=_("Gmail address"),
        widget=forms.EmailInput(attrs=_attrs("gmail", autocomplete="email", placeholder="name@gmail.com")),
    )
    full_name = forms.CharField(
        label=_("Full legal name"),
        help_text=_("Exactly as on your ID. This cannot be changed later."),
        widget=forms.TextInput(attrs=_attrs("fullname", autocomplete="name")),
    )
    fin = forms.CharField(
        label=_("FIN"),
        help_text=_("7 characters from your national ID. Stored encrypted and never shown in full. Permanent."),
        widget=forms.TextInput(attrs=_attrs("fin", maxlength="12", autocomplete="off", autocapitalize="characters")),
    )
    password1 = forms.CharField(
        label=_("Password"), strip=False,
        widget=forms.PasswordInput(attrs=_attrs("password", autocomplete="new-password")),
        help_text=_("At least 8 characters; not too common, not entirely numeric."),
    )
    password2 = forms.CharField(
        label=_("Confirm password"), strip=False,
        widget=forms.PasswordInput(attrs=_attrs("password2", autocomplete="new-password")),
    )
    accept_terms = forms.BooleanField(
        label=_("I accept the Privacy Policy and Terms of Service"),
        error_messages={"required": _("You must accept the Privacy Policy and Terms of Service.")},
    )

    def clean_email(self):
        email = v.clean_gmail(self.cleaned_data["email"])
        if User.objects.filter(email_normalized=v.normalize_gmail(email)).exists():
            raise ValidationError(_("This Gmail address cannot be used to register."), code="duplicate")
        return email

    def clean_full_name(self):
        return v.clean_full_name(self.cleaned_data["full_name"])

    def clean_fin(self):
        fin = v.clean_fin(self.cleaned_data["fin"])
        if User.objects.filter(fin_hash=crypto.keyed_hash(fin)).exists():
            raise ValidationError(_("This FIN cannot be used to register."), code="duplicate")
        return fin

    def clean(self):
        data = super().clean()
        p1, p2 = data.get("password1"), data.get("password2")
        if p1 and p2 and p1 != p2:
            self.add_error("password2", _("The two passwords do not match."))
        elif p1:
            probe = User(email=data.get("email", ""), full_name=data.get("full_name", ""))
            try:
                password_validation.validate_password(p1, probe)
            except ValidationError as exc:
                self.add_error("password1", exc)
        return data


class LoginForm(forms.Form):
    email = forms.CharField(
        label=_("Gmail address"), widget=forms.EmailInput(attrs=_attrs(autocomplete="email", autofocus=True))
    )
    password = forms.CharField(
        label=_("Password"), strip=False, widget=forms.PasswordInput(attrs=_attrs(autocomplete="current-password"))
    )

    def __init__(self, request=None, *args, **kwargs):
        self.request = request
        self.user = None
        super().__init__(*args, **kwargs)

    def clean(self):
        data = super().clean()
        email = (data.get("email") or "").strip().lower()
        password = data.get("password")
        if not email or not password:
            return data
        ip = ratelimit.client_ip(self.request)
        email_key = v.normalize_gmail(email) if email.endswith("@gmail.com") else email
        ident = f"{email_key}|{ip}"
        limit = settings.LOGIN_RATE_LIMIT
        ip_limit = getattr(settings, "LOGIN_IP_RATE_LIMIT", (30, 15 * 60))
        if ratelimit.is_limited("login", ident, limit) or ratelimit.is_limited("login_ip", ip, ip_limit):
            raise ValidationError(_("Too many failed attempts. Please try again in 15 minutes."), code="ratelimited")
        user = authenticate(self.request, username=email, password=password)
        if user is None:
            ratelimit.hit("login", ident, limit)
            ratelimit.hit("login_ip", ip, ip_limit)
            raise ValidationError(_("Incorrect Gmail address or password."), code="invalid_login")
        if not user.email_verified:
            self.unverified_user = user
            raise ValidationError(
                _("Please verify your email first. Check your inbox for the verification link."),
                code="unverified",
            )
        ratelimit.reset("login", ident)
        self.user = user
        return data


class ResendVerificationForm(forms.Form):
    email = forms.CharField(label=_("Gmail address"), widget=forms.EmailInput(attrs=_attrs()))


class VerifyCodeForm(forms.Form):
    email = forms.CharField(
        label=_("Gmail address"),
        widget=forms.EmailInput(attrs=_attrs("gmail", autocomplete="email", placeholder="name@gmail.com")),
    )
    code = forms.CharField(
        label=_("6-digit verification code"),
        max_length=12,
        min_length=6,
        widget=forms.TextInput(
            attrs=_attrs(
                inputmode="numeric",
                autocomplete="one-time-code",
                maxlength="12",
                placeholder="123456",
            )
        ),
    )

    def clean_code(self):
        code = (self.cleaned_data["code"] or "").strip().replace(" ", "")
        if not (len(code) == 6 and code.isdigit()):
            raise ValidationError(_("Enter the 6-digit code from your email."))
        return code


class UsernameForm(forms.ModelForm):
    class Meta:
        model = User
        fields = ["username"]
        widgets = {"username": forms.TextInput(attrs=_attrs("username", maxlength="30"))}

    def clean_username(self):
        username = v.clean_username(self.cleaned_data["username"])
        if User.objects.filter(username_lower=username.lower()).exclude(pk=self.instance.pk).exists():
            raise ValidationError(_("This username is already taken."), code="duplicate")
        return username


class PreferencesForm(forms.ModelForm):
    class Meta:
        model = User
        fields = ["theme", "show_in_global_leaderboard"]
        labels = {
            "theme": _("Theme"),
            "show_in_global_leaderboard": _("Show me on the global leaderboard"),
        }
        widgets = {"theme": forms.Select(attrs=_attrs())}


def process_avatar(upload):
    """Validate the real file type, enforce size, resize to 256x256 and strip metadata (PROF-3)."""
    if upload.size > AVATAR_MAX_BYTES:
        raise ValidationError(_("Image must be 2 MB or smaller."), code="too_large")
    try:
        img = Image.open(upload)
        fmt = img.format
        img.load()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError):
        raise ValidationError(_("Upload a valid JPG, PNG or WebP image."), code="invalid_image")
    if fmt not in AVATAR_FORMATS:
        raise ValidationError(_("Only JPG, PNG or WebP images are allowed."), code="invalid_format")
    img = ImageOps.exif_transpose(img)
    if img.mode in ("RGBA", "LA", "P"):
        rgba = img.convert("RGBA")
        bg = Image.new("RGB", rgba.size, "white")
        bg.paste(rgba, mask=rgba.split()[3])
        img = bg
    else:
        img = img.convert("RGB")
    img = ImageOps.fit(img, (256, 256), Image.Resampling.LANCZOS)
    out = io.BytesIO()
    img.save(out, "JPEG", quality=88, optimize=True)  # re-encoding drops EXIF and other metadata
    return ContentFile(out.getvalue(), name="avatar.jpg")


class AvatarForm(forms.Form):
    avatar = forms.FileField(label=_("Profile picture"), widget=forms.ClearableFileInput(attrs={"accept": "image/jpeg,image/png,image/webp"}))

    def clean_avatar(self):
        return process_avatar(self.cleaned_data["avatar"])


class DeleteAccountForm(forms.Form):
    password = forms.CharField(label=_("Confirm your password"), strip=False, widget=forms.PasswordInput(attrs=_attrs()))

    def __init__(self, user, *args, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)

    def clean_password(self):
        if not self.user.check_password(self.cleaned_data["password"]):
            raise ValidationError(_("Incorrect password."))
        return self.cleaned_data["password"]


class TotpCodeForm(forms.Form):
    code = forms.CharField(
        label=_("Authenticator code or recovery code"),
        max_length=16,
        widget=forms.TextInput(attrs=_attrs(autocomplete="one-time-code", placeholder="123456", autofocus=True)),
    )

    def clean_code(self):
        return (self.cleaned_data["code"] or "").strip().replace(" ", "")


class Disable2faForm(forms.Form):
    password = forms.CharField(label=_("Current password"), strip=False, widget=forms.PasswordInput(attrs=_attrs()))
    code = forms.CharField(
        label=_("Authenticator code or recovery code"),
        max_length=16,
        widget=forms.TextInput(attrs=_attrs(autocomplete="one-time-code", placeholder="123456")),
    )

    def __init__(self, user, *args, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)

    def clean_password(self):
        if not self.user.check_password(self.cleaned_data["password"]):
            raise ValidationError(_("Incorrect password."))
        return self.cleaned_data["password"]

    def clean_code(self):
        return (self.cleaned_data["code"] or "").strip().replace(" ", "")
