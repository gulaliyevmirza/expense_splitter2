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

from .models import Category, Expense, RecurringExpense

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
    split_type = forms.ChoiceField(
        label=_("Split method"), choices=Expense.SPLIT_TYPES, required=False, initial=Expense.SPLIT_EQUAL,
        widget=forms.Select(attrs={"class": "input"}),
    )
    participants = forms.ModelMultipleChoiceField(
        label=_("Split equally between"), queryset=None, required=False, widget=forms.CheckboxSelectMultiple,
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
        from django.db.models import Q

        members = get_user_model().objects.filter(memberships__group=group).order_by("username_lower")
        self.fields["payer"].queryset = members
        self.fields["participants"].queryset = members
        self.fields["payer"].label_from_instance = lambda u: u.display_name
        self.fields["participants"].label_from_instance = lambda u: u.display_name
        self.fields["category"].queryset = Category.objects.filter(Q(group__isnull=True) | Q(group=group), hidden=False)
        self.fields["category"].label_from_instance = lambda c: c.name
        self.members_list = list(members)
        if not self.is_bound:
            self.initial.setdefault("currency", group.base_currency)
            self.initial.setdefault("date", timezone.localdate())
            self.initial.setdefault("participants", self.members_list)
            self.initial.setdefault("split_type", Expense.SPLIT_EQUAL)

    def member_share_rows(self):
        preset = self.initial.get("custom_shares") or {}
        rows = []
        for u in self.members_list:
            key = f"share_{u.pk}"
            val = self.data.get(key, "") if self.is_bound else preset.get(u.pk, "")
            rows.append({"user": u, "input_name": key, "value": val})
        return rows

    def clean_receipt(self):
        f = self.cleaned_data.get("receipt")
        return process_receipt(f) if f else None

    def clean_date(self):
        d = self.cleaned_data["date"]
        if d > timezone.localdate() + datetime.timedelta(days=1):
            raise ValidationError(_("Date cannot be in the future."))
        return d

    def clean_split_type(self):
        return self.cleaned_data.get("split_type") or Expense.SPLIT_EQUAL

    def clean(self):
        data = super().clean()
        st = data.get("split_type") or Expense.SPLIT_EQUAL
        data["split_type"] = st
        if st == Expense.SPLIT_EQUAL:
            if not data.get("participants"):
                self.add_error("participants", _("Select at least one participant."))
            data["custom_shares"] = None
        else:
            shares = {}
            for u in self.members_list:
                raw = (self.data.get(f"share_{u.pk}") or "").strip()
                if not raw:
                    continue
                try:
                    val = Decimal(raw)
                except Exception:
                    self.add_error(None, _("Enter valid numbers for custom shares."))
                    return data
                if val < 0:
                    self.add_error(None, _("Share values cannot be negative."))
                    return data
                if val > 0:
                    shares[u.pk] = val
            if not shares:
                self.add_error(None, _("Enter a positive share for at least one member."))
            elif st == Expense.SPLIT_EXACT and data.get("amount"):
                if sum(shares.values()).quantize(Decimal("0.01")) != data["amount"]:
                    self.add_error(None, _("Exact shares must sum to %(amt)s.") % {"amt": data["amount"]})
            elif st == Expense.SPLIT_PERCENT:
                if sum(shares.values()).quantize(Decimal("0.01")) != Decimal("100.00"):
                    self.add_error(None, _("Percentages must sum to 100%."))
            data["custom_shares"] = shares
        return data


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

    def clean_date(self):
        d = self.cleaned_data["date"]
        if d > timezone.localdate() + datetime.timedelta(days=1):
            raise ValidationError(_("Date cannot be in the future."))
        return d


class CommentForm(forms.Form):
    body = forms.CharField(
        label=_("Add a comment"), max_length=1000,
        widget=forms.Textarea(attrs={"class": "input", "rows": 2, "placeholder": _("Write a note or question about this expense...")}),
    )


class RecurringExpenseForm(forms.Form):
    title = forms.CharField(label=_("Title"), max_length=120, widget=forms.TextInput(attrs={"class": "input", "placeholder": _("e.g. Monthly Rent")}))
    amount = forms.DecimalField(
        label=_("Amount"), max_digits=14, decimal_places=2, min_value=Decimal("0.01"), max_value=MAX_AMOUNT,
        widget=forms.NumberInput(attrs={"class": "input", "step": "0.01", "min": "0.01"}),
    )
    currency = forms.ChoiceField(label=_("Currency"), choices=CURRENCY_CHOICES, widget=forms.Select(attrs={"class": "input"}))
    frequency = forms.ChoiceField(label=_("Frequency"), choices=RecurringExpense.FREQUENCIES, widget=forms.Select(attrs={"class": "input"}))
    next_run = forms.DateField(label=_("First / next date"), widget=forms.DateInput(attrs={"class": "input", "type": "date"}))
    payer = forms.ModelChoiceField(label=_("Paid by"), queryset=None, widget=forms.Select(attrs={"class": "input"}))
    category = forms.ModelChoiceField(label=_("Category"), queryset=None, widget=forms.Select(attrs={"class": "input"}))
    participants = forms.ModelMultipleChoiceField(
        label=_("Split equally between"), queryset=None, widget=forms.CheckboxSelectMultiple,
        error_messages={"required": _("Select at least one participant.")},
    )
    note = forms.CharField(label=_("Note"), max_length=500, required=False, widget=forms.TextInput(attrs={"class": "input"}))

    def __init__(self, group, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from django.contrib.auth import get_user_model
        from django.db.models import Q

        members = get_user_model().objects.filter(memberships__group=group).order_by("username_lower")
        self.fields["payer"].queryset = members
        self.fields["participants"].queryset = members
        self.fields["payer"].label_from_instance = lambda u: u.display_name
        self.fields["participants"].label_from_instance = lambda u: u.display_name
        self.fields["category"].queryset = Category.objects.filter(Q(group__isnull=True) | Q(group=group), hidden=False)
        self.fields["category"].label_from_instance = lambda c: c.name
        if not self.is_bound:
            self.initial.setdefault("currency", group.base_currency)
            self.initial.setdefault("next_run", timezone.localdate())
            self.initial.setdefault("frequency", RecurringExpense.MONTHLY)
            self.initial.setdefault("participants", list(members))
