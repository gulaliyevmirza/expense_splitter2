from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.groups.models import Group
from apps.notifications.models import Notification
from apps.notifications.services import notify_many
from apps.reports.models import MonthlyReport


class Command(BaseCommand):
    help = "Generate/announce last month's reports (run on the 1st of every month)."

    def add_arguments(self, parser):
        parser.add_argument("--year", type=int)
        parser.add_argument("--month", type=int)

    def handle(self, *args, **opts):
        today = timezone.localdate()
        year, month = opts["year"], opts["month"]
        if not (year and month):
            year, month = (today.year, today.month - 1) if today.month > 1 else (today.year - 1, 12)
        created = 0
        for group in Group.objects.all():
            report, new = MonthlyReport.objects.get_or_create(group=group, year=year, month=month)
            if new:
                created += 1
                users = [m.user for m in group.memberships.select_related("user")]
                notify_many(users, Notification.REPORT, f"{group.name}: {year}-{month:02d} report is ready",
                            "Open your monthly report to see spending and balances.",
                            f"/reports/{group.pk}/{year}/{month}/")
        self.stdout.write(f"Generated {created} report(s) for {year}-{month:02d}.")
