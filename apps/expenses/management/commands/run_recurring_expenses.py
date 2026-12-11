from django.core.management.base import BaseCommand

from apps.expenses.services import run_due_recurring


class Command(BaseCommand):
    help = "Generate expenses from due recurring schedules (run daily via cron/Celery Beat)."

    def handle(self, *args, **options):
        count = run_due_recurring()
        self.stdout.write(f"Generated {count} recurring expense(s).")
