from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from apps.accounts.validators import clean_fin, clean_full_name
from django.core.exceptions import ValidationError


class Command(BaseCommand):
    help = "Audited identity correction (support process). A documented --reason is mandatory."

    def add_arguments(self, parser):
        parser.add_argument("email")
        parser.add_argument("--full-name")
        parser.add_argument("--fin")
        parser.add_argument("--reason", required=True, help="Reference to the support ticket / evidence")
        parser.add_argument("--actor", required=True, help="Email of the staff member performing the change")

    def handle(self, *args, **o):
        User = get_user_model()
        try:
            user = User.objects.get(email=o["email"].lower())
            actor = User.objects.get(email=o["actor"].lower(), is_staff=True)
        except User.DoesNotExist:
            raise CommandError("User or staff actor not found.")
        try:
            name = clean_full_name(o["full_name"]) if o["full_name"] else None
            fin = clean_fin(o["fin"]) if o["fin"] else None
        except ValidationError as exc:
            raise CommandError("; ".join(exc.messages))
        if not (name or fin):
            raise CommandError("Nothing to change.")
        user.correct_identity(actor, o["reason"], full_name=name, fin=fin)
        self.stdout.write(self.style.SUCCESS("Identity corrected and logged in the audit log."))
