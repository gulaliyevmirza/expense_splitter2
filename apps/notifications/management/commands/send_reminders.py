from django.core.management.base import BaseCommand
from datetime import timedelta

from django.utils import timezone

from django.conf import settings

from apps.expenses.services import compute_balances, simplify_debts
from apps.groups.models import Group
from apps.notifications.models import DebtReminder, Notification
from apps.notifications.services import notify


class Command(BaseCommand):
    help = "Send payment reminders for unsettled debts (max one per debt per REMINDER_MIN_DAYS)."

    def handle(self, *args, **options):
        from django.contrib.auth import get_user_model

        User = get_user_model()
        sent = 0
        now = timezone.now()
        for group in Group.objects.filter(archived=False):
            for debtor_id, creditor_id, amount in simplify_debts(compute_balances(group)):
                rem, _ = DebtReminder.objects.get_or_create(
                    group=group, debtor_id=debtor_id, creditor_id=creditor_id, defaults={"last_sent": now - timedelta(days=365)}
                )
                if (now - rem.last_sent).days < settings.REMINDER_MIN_DAYS:
                    continue
                creditor = User.objects.get(pk=creditor_id)
                notify(User.objects.get(pk=debtor_id), Notification.REMINDER, f"Reminder: you owe in {group.name}",
                       f"You owe {amount} {group.base_currency} to {creditor.display_name}.", f"/groups/{group.pk}/")
                rem.last_sent = now
                rem.save(update_fields=["last_sent"])
                sent += 1
        self.stdout.write(f"Sent {sent} reminder(s).")
