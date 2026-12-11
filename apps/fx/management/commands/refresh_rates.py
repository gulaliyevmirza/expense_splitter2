from django.core.management.base import BaseCommand

from apps.fx.services import refresh_rates


class Command(BaseCommand):
    help = "Fetch the latest exchange rates (schedule hourly with cron/Celery Beat)."

    def handle(self, *args, **options):
        for source, count in refresh_rates().items():
            self.stdout.write(f"{source}: {count} rates" if count else self.style.WARNING(f"{source}: failed"))
