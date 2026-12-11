"""Server-side validation rules (PRD 4.2). Browser-side rules in static/js/validation.js mirror these."""

import re

from django.core.exceptions import ValidationError
from django.core.validators import EmailValidator
from django.utils.translation import gettext_lazy as _

GMAIL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9]|\.(?!\.)){4,28}[a-z0-9]@gmail\.com$")
FIN_RE = re.compile(r"^[A-Z0-9]{7}$")
USERNAME_RE = re.compile(r"^[A-Za-z0-9_]{3,30}$")
# Unicode letters (covers ə ı ö ü ç ş ğ), separated by single spaces, hyphens or apostrophes.
NAME_RE = re.compile(r"^[^\W\d_]+(?:[ \-'’][^\W\d_]+)*$")

GMAIL_ERROR = _("Please enter a valid Gmail address ending in @gmail.com.")
FIN_ERROR = _("FIN must be exactly 7 characters (letters and digits only).")


def clean_gmail(value: str) -> str:
    value = (value or "").strip().lower()
    try:
        EmailValidator()(value)
    except ValidationError:
        raise ValidationError(GMAIL_ERROR, code="invalid_gmail")
    if not GMAIL_RE.match(value):
        raise ValidationError(GMAIL_ERROR, code="invalid_gmail")
    return value


def normalize_gmail(value: str) -> str:
    """Gmail ignores periods in the local part; used for uniqueness."""
    local, _sep, domain = value.strip().lower().partition("@")
    return f"{local.replace('.', '')}@{domain}"


def clean_fin(value: str) -> str:
    value = (value or "").strip().upper()
    if not FIN_RE.match(value):
        raise ValidationError(FIN_ERROR, code="invalid_fin")
    return value


def clean_full_name(value: str) -> str:
    value = re.sub(r"\s+", " ", (value or "").strip())
    if not 2 <= len(value) <= 100:
        raise ValidationError(_("Full name must be between 2 and 100 characters."), code="invalid_name")
    if not NAME_RE.match(value):
        raise ValidationError(
            _("Full name may contain only letters, spaces, hyphens and apostrophes."), code="invalid_name"
        )
    if len(re.split(r"[ ]+", value)) < 2:
        raise ValidationError(_("Please enter your first name and surname."), code="invalid_name")
    return value


def clean_username(value: str) -> str:
    value = (value or "").strip()
    if not USERNAME_RE.match(value):
        raise ValidationError(
            _("Username must be 3–30 characters: letters, digits and underscores only."), code="invalid_username"
        )
    return value
