from django import forms
from django.conf import settings
from django.utils.translation import gettext_lazy as _

from apps.expenses.models import CATEGORY_ICONS, PALETTE

CURRENCY_CHOICES = [(c, c) for c in settings.SUPPORTED_CURRENCIES]


class GroupForm(forms.Form):
    name = forms.CharField(label=_("Group name"), max_length=80, widget=forms.TextInput(attrs={"class": "input"}))
    description = forms.CharField(
        label=_("Description"), max_length=300, required=False, widget=forms.TextInput(attrs={"class": "input"})
    )
    base_currency = forms.ChoiceField(
        label=_("Base currency"), choices=CURRENCY_CHOICES, widget=forms.Select(attrs={"class": "input"})
    )


class InviteForm(forms.Form):
    query = forms.CharField(
        label=_("Username or Gmail"), max_length=254, widget=forms.TextInput(attrs={"class": "input", "autocomplete": "off"})
    )


class CategoryForm(forms.Form):
    name = forms.CharField(label=_("Name"), max_length=40, widget=forms.TextInput(attrs={"class": "input"}))
    icon = forms.ChoiceField(label=_("Icon"), choices=CATEGORY_ICONS, initial="tag", widget=forms.Select(attrs={"class": "input"}))
    color = forms.ChoiceField(label=_("Color"), choices=PALETTE, widget=forms.Select(attrs={"class": "input"}))
