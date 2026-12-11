import datetime
import io
from decimal import Decimal

from django import forms
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from PIL import Image, ImageOps, UnidentifiedImageError

from apps.groups.models import Membership

from .models import Category

MAX_AMOUNT = Decimal("999999999.99")
RECEIPT_MAX_BYTES = 5 * 1024 * 1024
CURRENCY_CHOICES = [(c, c) for c in settings.SUPPORTED_CURRENCIES]


def process_receipt(upload):
    if upload.size > RECEIPT_MAX_BYTES:
        raise ValidationError(_("Receipt must be 5 MB or smaller."))
    try:
        img = Image.open(upload)
        fmt = img.format
        img.load()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError):
        raise ValidationError(_("Upload a valid JPG, PNG or WebP image."))
    if fmt not in {"JPEG", "PNG", "WEBP"}:
        raise ValidationError(_("Only JPG, PNG or WebP images are allowed."))
    img = ImageOps.exif_transpose(img).convert("RGB")
    img.thumbnail((1600, 1600))
    out = io.BytesIO()
    img.save(out, "JPEG", quality=85, optimize=True)
    return ContentFile(out.getvalue(), name="receipt.jpg")


class ExpenseForm(forms.Form):
    title = forms.CharField(label=_("Title"), max_length=120, widget=forms.TextInput(attrs={"class": "input", "autofocus": True}))
    amount = forms.DecimalField(
        label=_("Amount"), max_digits=14, decimal_places=2, min_value=Decimal("0.01"), max_value=MAX_AMOUNT,
        widget=forms.NumberInput(attrs={"class": "input", "step": "0.01", "min": "0.01", "inputmode": "decimal"}),
    )
    currency = forms.ChoiceField(label=_("Currency"), choices=CURRENCY_CHOICES, widget=forms.Select(attrs={"class": "input"}))
    date = forms.DateField(label=_("Date"), widget=forms.DateInput(attrs={"class": "input", "type": "date"}))
    payer = forms.ModelChoiceField(label=_("Paid by"), queryset=None, widget=forms.Select(attrs={"class": "input"}))
    category = forms.ModelChoiceField(label=_("Category"), queryset=None, widget=forms.Select(attrs={"class": "input"}))
    participants = forms.ModelMultipleChoiceField(
        label=_("Split equally between"), queryset=None, widget=forms.CheckboxSelectMultiple,
        error_messages={"required": _("Select at least one participant.")},
    )
    note = forms.CharField(label=_("Note"), max_length=500, required=False, widget=forms.TextInput(attrs={"class": "input"}))
    receipt = forms.FileField(
        label=_("Receipt (optional)"), required=False,
        widget=forms.ClearableFileInput(attrs={"accept": "image/jpeg,image/png,image/webp"}),
    )
    manual_rate = forms.DecimalField(
        label=_("Manual rate (optional)"), required=False, max_digits=20, decimal_places=8, min_value=Decimal("0.00000001"),
        help_text=_("Only needed if no automatic rate is available."),
        widget=forms.NumberInput(attrs={"class": "input", "step": "any"}),
    )

    def __init__(self, group, *args, **kwargs):
        self.group = group
        super().__init__(*args, **kwargs)
        from django.contrib.auth import get_user_model

        members = get_user_model().objects.filter(memberships__group=group).order_by("username_lower")
        self.fields["payer"].queryset = members
        self.fields["participants"].queryset = members
        self.fields["payer"].label_from_instance = lambda u: u.display_name
        self.fields["participants"].label_from_instance = lambda u: u.display_name
        from django.db.models import Q

        self.fields["category"].queryset = Category.objects.filter(Q(group__isnull=True) | Q(group=group), hidden=False)
        self.fields["category"].label_from_instance = lambda c: c.name
        if not self.is_bound:
            self.initial.setdefault("currency", group.base_currency)
            self.initial.setdefault("date", timezone.localdate())
            self.initial.setdefault("participants", list(members))

    def clean_receipt(self):
        f = self.cleaned_data.get("receipt")
        return process_receipt(f) if f else None

    def clean_date(self):
        d = self.cleaned_data["date"]
        if d > timezone.localdate() + datetime.timedelta(days=1):
            raise ValidationError(_("Date cannot be in the future."))
        return d


class SettlementForm(forms.Form):
    to_user = forms.ModelChoiceField(label=_("Paid to"), queryset=None, widget=forms.Select(attrs={"class": "input"}))
    amount = forms.DecimalField(
        label=_("Amount"), max_digits=14, decimal_places=2, min_value=Decimal("0.01"), max_value=MAX_AMOUNT,
        widget=forms.NumberInput(attrs={"class": "input", "step": "0.01", "min": "0.01"}),
    )
    currency = forms.ChoiceField(label=_("Currency"), choices=CURRENCY_CHOICES, widget=forms.Select(attrs={"class": "input"}))
    date = forms.DateField(label=_("Date"), widget=forms.DateInput(attrs={"class": "input", "type": "date"}))
    note = forms.CharField(label=_("Note"), max_length=300, required=False, widget=forms.TextInput(attrs={"class": "input"}))
    manual_rate = forms.DecimalField(
        label=_("Manual rate (optional)"), required=False, max_digits=20, decimal_places=8, min_value=Decimal("0.00000001"),
        widget=forms.NumberInput(attrs={"class": "input", "step": "any"}),
    )

    def __init__(self, group, user, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from django.contrib.auth import get_user_model

        qs = get_user_model().objects.filter(memberships__group=group).exclude(pk=user.pk).order_by("username_lower")
        self.fields["to_user"].queryset = qs
        self.fields["to_user"].label_from_instance = lambda u: u.display_name
        if not self.is_bound:
            self.initial.setdefault("currency", group.base_currency)
            self.initial.setdefault("date", timezone.localdate())
