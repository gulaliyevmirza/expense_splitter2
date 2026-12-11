import sys

from django.conf import settings
from django.core.mail import send_mail
from django.core.management.base import BaseCommand

from apps.core import backup


class Command(BaseCommand):
    help = "Run an encrypted, verified backup of the database and media (schedule daily with cron/Celery Beat)."

    def handle(self, *args, **options):
        try:
            files = backup.run_backup()
        except Exception as exc:  # alert on ANY failure (BKP-5)
            send_mail("[ALERT] Expense Splitter backup FAILED", str(exc), settings.DEFAULT_FROM_EMAIL,
                      [settings.ALERT_EMAIL], fail_silently=True)
            self.stderr.write(self.style.ERROR(f"Backup failed: {exc}"))
            sys.exit(1)
        for f in files:
            self.stdout.write(self.style.SUCCESS(f"OK {f}"))
