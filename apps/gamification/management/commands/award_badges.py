from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand

from apps.gamification.services import check_badges


class Command(BaseCommand):
    help = "Re-evaluate badges for all users (background job; badges are also awarded on events)."

    def handle(self, *args, **options):
        total = 0
        for user in get_user_model().objects.filter(is_active=True):
            total += len(check_badges(user))
        self.stdout.write(f"Awarded {total} badge(s).")
