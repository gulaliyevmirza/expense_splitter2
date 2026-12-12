import secrets
import string
import uuid

from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.contrib.auth.models import PermissionsMixin
from django.core.exceptions import PermissionDenied
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.core import crypto
from apps.core.models import audit

from .validators import normalize_gmail


def avatar_path(instance, filename):
    return f"avatars/{uuid.uuid4().hex}.jpg"


class UserManager(BaseUserManager):
    use_in_migrations = True

    def create_user(self, email, password=None, full_name="", fin=None, **extra):
        email = (email or "").strip().lower()
        if not email:
            raise ValueError("Email is required")
        user = self.model(email=email, full_name=full_name, **extra)
        user.set_fin(fin or "".join(secrets.choice(string.ascii_uppercase + string.digits) for _ in range(7)))
        if not user.username:
            user.username = self.default_username(email)
        user.set_password(password)
        user._identity_unlocked = True
        user.save()
        user._identity_unlocked = False
        return user

    def create_superuser(self, email, password=None, full_name="Admin User", **extra):
        extra.setdefault("is_staff", True)
        extra.setdefault("is_superuser", True)
        extra.setdefault("email_verified", True)
        return self.create_user(email, password, full_name=full_name, **extra)

    def default_username(self, email):
        base = normalize_gmail(email).split("@")[0][:26] or "user"
        base = "".join(c for c in base if c.isalnum() or c == "_") or "user"
        candidate, i = base, 1
        while self.filter(username_lower=candidate.lower()).exists():
            i += 1
            candidate = f"{base}{i}"
        return candidate


class User(AbstractBaseUser, PermissionsMixin):
    THEMES = [("system", _("System")), ("light", _("Light")), ("dark", _("Dark"))]

    email = models.EmailField(unique=True)
    email_normalized = models.CharField(max_length=254, unique=True, editable=False)
    full_name = models.CharField(max_length=100)
    # FIN: encrypted at rest + keyed hash for uniqueness; never stored in plaintext (SEC-3).
    fin_encrypted = models.TextField(editable=False)
    fin_hash = models.CharField(max_length=64, unique=True, editable=False)
    fin_last4 = models.CharField(max_length=4, editable=False)
    username = models.CharField(max_length=30)
    username_lower = models.CharField(max_length=30, unique=True, editable=False)
    avatar = models.ImageField(upload_to=avatar_path, blank=True)
    theme = models.CharField(max_length=10, choices=THEMES, default="system")
    show_in_global_leaderboard = models.BooleanField(default=True)
    email_verified = models.BooleanField(default=False)
    totp_secret_encrypted = models.TextField(blank=True, editable=False)
    totp_enabled = models.BooleanField(default=False)
    totp_recovery_hashes = models.JSONField(default=list, blank=True, editable=False)
    terms_accepted_at = models.DateTimeField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    is_staff = models.BooleanField(default=False)
    is_deleted = models.BooleanField(default=False)
    date_joined = models.DateTimeField(default=timezone.now)

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = ["full_name"]
    objects = UserManager()

    # Identity fields that may never change after creation (PROF-1).
    IMMUTABLE = ("full_name", "fin_hash", "fin_encrypted", "fin_last4")

    def __str__(self):
        return self.display_name

    @property
    def display_name(self):
        return "Deleted user" if self.is_deleted else self.username

    @property
    def masked_fin(self):
        return f"***{self.fin_last4}" if self.fin_last4 else "***"

    def set_fin(self, fin: str):
        self.fin_encrypted = crypto.encrypt_text(fin)
        self.fin_hash = crypto.keyed_hash(fin)
        self.fin_last4 = fin[-4:]

    def save(self, *args, **kwargs):
        self.email = (self.email or "").strip().lower()
        self.email_normalized = normalize_gmail(self.email) if self.email.endswith("@gmail.com") else self.email
        self.username_lower = (self.username or "").lower()
        if self.pk and not getattr(self, "_identity_unlocked", False):
            original = type(self).objects.filter(pk=self.pk).values(*self.IMMUTABLE).first()
            if original and any(original[f] != getattr(self, f) for f in self.IMMUTABLE):
                raise PermissionDenied("Legal name and FIN are read-only after registration.")
        super().save(*args, **kwargs)

    def correct_identity(self, actor, reason, full_name=None, fin=None):
        """The only sanctioned path for identity corrections (support process, audited)."""
        if not reason:
            raise ValueError("A documented reason is required.")
        changes = []
        if full_name and full_name != self.full_name:
            self.full_name = full_name
            changes.append("full_name")
        if fin:
            self.set_fin(fin)
            changes.append("fin")
        self._identity_unlocked = True
        try:
            self.save()
        finally:
            self._identity_unlocked = False
        audit(actor, "identity.correction", self.pk, {"fields": changes, "reason": reason})

    def anonymize(self):
        """Account deletion (9.3): remove personal identifiers, keep history as 'Deleted user'."""
        if self.avatar:
            self.avatar.delete(save=False)
        self.is_deleted = True
        self.is_active = False
        self.email = f"deleted-{self.pk}@deleted.invalid"
        self.full_name = "Deleted user"
        self.username = f"deleted_{self.pk}"
        self.fin_encrypted = ""
        self.fin_last4 = ""
        self.fin_hash = secrets.token_hex(32)
        self.totp_secret_encrypted = ""
        self.totp_enabled = False
        self.totp_recovery_hashes = []
        self.set_unusable_password()
        self.show_in_global_leaderboard = False
        self._identity_unlocked = True
        try:
            self.save()
        finally:
            self._identity_unlocked = False
