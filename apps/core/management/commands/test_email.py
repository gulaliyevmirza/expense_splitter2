from smtplib import SMTPAuthenticationError, SMTPException

from django.conf import settings
from django.core.mail import send_mail
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Send a test email to verify SMTP configuration in .env."

    def add_arguments(self, parser):
        parser.add_argument("to", help="Recipient email address")

    def handle(self, *args, **opts):
        self.stdout.write(f"Backend: {settings.EMAIL_BACKEND}")
        self.stdout.write(f"Host: {settings.EMAIL_HOST}:{settings.EMAIL_PORT} (TLS={settings.EMAIL_USE_TLS}, SSL={settings.EMAIL_USE_SSL})")
        self.stdout.write(f"From: {settings.DEFAULT_FROM_EMAIL}")
        if settings.EMAIL_BACKEND.endswith("console.EmailBackend"):
            self.stdout.write(
                self.style.WARNING(
                    "Console backend is active (EMAIL_HOST_USER / EMAIL_HOST_PASSWORD are empty in .env). "
                    "Set both in .env with a Google App Password to send real emails."
                )
            )
        try:
            send_mail(
                "Expense Splitter SMTP Test",
                "Your SMTP email configuration is working.",
                settings.DEFAULT_FROM_EMAIL,
                [opts["to"]],
                fail_silently=False,
            )
        except SMTPAuthenticationError as exc:
            raise CommandError(
                f"SMTP authentication failed: {exc}. For Gmail, enable 2-Step Verification and use a 16-character App Password (not your normal Gmail password)."
            )
        except (SMTPException, OSError) as exc:
            raise CommandError(f"SMTP error: {exc}")
        self.stdout.write(self.style.SUCCESS(f"Test email sent to {opts['to']}."))
