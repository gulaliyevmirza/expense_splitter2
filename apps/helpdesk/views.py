from django import forms
from django.conf import settings
from django.contrib import messages
from django.core.mail import mail_admins, send_mail
from django.shortcuts import redirect, render
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from .models import ContactMessage

FAQ = [
    (gettext_lazy("How do I add an expense?"), gettext_lazy("Open a group, press “Add expense”, fill in the title, amount, currency, category, who paid and who shared it. You will see the equal split preview before saving.")),
    (gettext_lazy("How is an expense split?"), gettext_lazy("Equally between the selected participants. Amounts are handled in cents; any remaining cent is assigned deterministically so shares always add up exactly to the total (100.00 split 3 ways = 33.34 + 33.33 + 33.33).")),
    (gettext_lazy("What if an expense is in another currency?"), gettext_lazy("Pick the currency in the form. The app converts it to the group's base currency using the latest exchange rate and freezes that rate on the expense, so past balances never change.")),
    (gettext_lazy("What if the exchange-rate service is down?"), gettext_lazy("The most recent cached rate is used with a “rate as of” warning, and you may enter a manual rate.")),
    (gettext_lazy("How do I settle a debt?"), gettext_lazy("Open the group, press “Record settlement”, choose who you paid and how much. The recipient must confirm it before balances change.")),
    (gettext_lazy("Why can't I leave a group?"), gettext_lazy("You can only leave when your balance is zero. Settle up first.")),
    (gettext_lazy("Can I change my name or FIN?"), gettext_lazy("No. Your legal name and FIN are permanent so that others can trust who you are. Contact support to request a correction.")),
    (gettext_lazy("How do points and badges work?"), gettext_lazy("Points and badges come only from confirmed settlements: +10 per settled debt, +5 if settled within 3 days, +2 within 7 days, and a small penalty for debts overdue by more than 14 days.")),
]

GUIDES = [
    (gettext_lazy("Adding expenses"), gettext_lazy("Group → Add expense. The payer defaults to you and all members are selected as participants.")),
    (gettext_lazy("Splitting"), gettext_lazy("Uncheck members who did not take part. The preview shows each person's share.")),
    (gettext_lazy("Currencies"), gettext_lazy("Each group has a base currency. Foreign expenses are shown in both the original and base currency.")),
    (gettext_lazy("Settling up"), gettext_lazy("Use the suggested repayments on the group page: they minimise the number of transfers.")),
]

GLOSSARY = [
    (gettext_lazy("Base currency"), gettext_lazy("The currency in which a group's balances are calculated and displayed.")),
    (gettext_lazy("Settlement"), gettext_lazy("A recorded repayment between two members that reduces a debt.")),
    (gettext_lazy("FIN"), gettext_lazy("Fixed identification number from your national ID; exactly 7 characters.")),
    (gettext_lazy("Balance"), gettext_lazy("What you are owed (positive) or owe (negative) within a group.")),
]


class ContactForm(forms.ModelForm):
    class Meta:
        model = ContactMessage
        fields = ["subject", "message"]
        labels = {"subject": gettext_lazy("Subject"), "message": gettext_lazy("How can we help?")}
        widgets = {
            "subject": forms.TextInput(attrs={"class": "input"}),
            "message": forms.Textarea(attrs={"class": "input", "rows": 5}),
        }


def help_index(request):
    form = ContactForm()
    if request.method == "POST":
        if not request.user.is_authenticated:
            return redirect("accounts:login")
        form = ContactForm(request.POST)
        if form.is_valid():
            msg = form.save(commit=False)
            msg.user = request.user
            msg.save()
            send_mail(f"[Support] {msg.subject}", f"From user #{request.user.pk} ({request.user.username}):\n\n{msg.message}",
                      settings.DEFAULT_FROM_EMAIL, [settings.SUPPORT_EMAIL], fail_silently=True)
            messages.success(request, _("Thanks! Your message was sent to support."))
            return redirect("helpdesk:index")
    return render(request, "helpdesk/index.html", {"faq": FAQ, "guides": GUIDES, "glossary": GLOSSARY, "form": form})
