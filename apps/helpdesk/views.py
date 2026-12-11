from django import forms
from django.conf import settings
from django.contrib import messages
from django.core.mail import mail_admins, send_mail
from django.shortcuts import redirect, render
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from .models import ContactMessage

FAQ = [
    ("How do I add an expense?", "Open a group, press “Add expense”, fill in the title, amount, currency, category, who paid and who shared it. You will see the equal split preview before saving."),
    ("How is an expense split?", "Equally between the selected participants. Amounts are handled in cents; any remaining cent is assigned deterministically so shares always add up exactly to the total (100.00 split 3 ways = 33.34 + 33.33 + 33.33)."),
    ("What if an expense is in another currency?", "Pick the currency in the form. The app converts it to the group's base currency using the latest exchange rate and freezes that rate on the expense, so past balances never change."),
    ("What if the exchange-rate service is down?", "The most recent cached rate is used with a “rate as of” warning, and you may enter a manual rate."),
    ("How do I settle a debt?", "Open the group, press “Record settlement”, choose who you paid and how much. The recipient must confirm it before balances change."),
    ("Why can't I leave a group?", "You can only leave when your balance is zero. Settle up first."),
    ("Can I change my name or FIN?", "No. Your legal name and FIN are permanent so that others can trust who you are. Contact support to request a correction."),
    ("How do points and badges work?", "Points and badges come only from confirmed settlements: +10 per settled debt, +5 if settled within 3 days, +2 within 7 days, and a small penalty for debts overdue by more than 14 days."),
]

GUIDES = [
    ("Adding expenses", "Group → Add expense. The payer defaults to you and all members are selected as participants."),
    ("Splitting", "Uncheck members who did not take part. The preview shows each person's share."),
    ("Currencies", "Each group has a base currency. Foreign expenses are shown in both the original and base currency."),
    ("Settling up", "Use the suggested repayments on the group page: they minimise the number of transfers."),
]

GLOSSARY = [
    ("Base currency", "The currency in which a group's balances are calculated and displayed."),
    ("Settlement", "A recorded repayment between two members that reduces a debt."),
    ("FIN", "Fixed identification number from your national ID; exactly 7 characters."),
    ("Balance", "What you are owed (positive) or owe (negative) within a group."),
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
