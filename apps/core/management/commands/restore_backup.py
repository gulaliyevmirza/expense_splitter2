from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from apps.core import backup


class Command(BaseCommand):
    help = "Decrypt a backup file to a destination path (restore drills into staging, BKP-6). See docs/RUNBOOK.md."

    def add_arguments(self, parser):
        parser.add_argument("source")
        parser.add_argument("destination")

    def handle(self, *args, **opts):
        try:
            out = backup.restore_file(Path(opts["source"]), Path(opts["destination"]))
        except backup.BackupError as exc:
            raise CommandError(str(exc))
        self.stdout.write(self.style.SUCCESS(f"Decrypted to {out}"))
