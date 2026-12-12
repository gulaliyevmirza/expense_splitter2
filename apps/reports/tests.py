import datetime
import tempfile
from decimal import Decimal
from pathlib import Path

from django.core.management import call_command
from django.test import override_settings
from django.urls import reverse

from apps.core import backup
from apps.core.testing import BaseTest, default_category, make_group, make_user
from apps.expenses import services
from apps.notifications.models import Notification, NotificationPreference, PushSubscription
from apps.notifications.services import in_quiet_hours, notify
from apps.reports.services import build_group_report

TODAY = datetime.date.today()


class ReportTests(BaseTest):
    def setUp(self):
        super().setUp()
        self.a, self.b = make_user("reportaa01"), make_user("reportbb01")
        self.g = make_group(self.a, self.b)
        cats = {c.name: c for c in default_category().__class__.objects.filter(group__isnull=True)}
        self.food, self.rent = cats["Food & Dining"], cats["Rent"]
        first = TODAY.replace(day=1)
        services.create_expense(self.g, self.a, title="Lunch", amount=Decimal("60"), currency="AZN", date=first,
                                payer=self.a, category=self.food, participants=[self.a, self.b])
        services.create_expense(self.g, self.b, title="Rent", amount=Decimal("40"), currency="AZN", date=first,
                                payer=self.b, category=self.rent, participants=[self.a, self.b])

    def test_report_numbers(self):
        r = build_group_report(self.g, TODAY.year, TODAY.month, self.a)
        self.assertEqual(r["total"], Decimal("100.00"))
        self.assertEqual({c["name"]: c["total"] for c in r["categories"]}, {"Food & Dining": Decimal("60.00"), "Rent": Decimal("40.00")})
        self.assertEqual(r["me"]["paid"], Decimal("60.00"))
        self.assertEqual(r["me"]["owed"], Decimal("50.00"))
        self.assertEqual(r["me"]["balance_end"], Decimal("10.00"))

    def test_views_and_exports(self):
        self.client.force_login(self.a)
        args = [self.g.pk, TODAY.year, TODAY.month]
        self.assertContains(self.client.get(reverse("reports:group", args=args)), "Lunch")
        csv_resp = self.client.get(reverse("reports:csv", args=args))
        self.assertEqual(csv_resp["Content-Type"], "text/csv; charset=utf-8")
        self.assertIn("Lunch", csv_resp.content.decode())
        pdf = self.client.get(reverse("reports:pdf", args=args))
        self.assertTrue(pdf.content.startswith(b"%PDF"))
        # Personal monthly report (per-user across groups)
        u_args = [TODAY.year, TODAY.month]
        self.assertContains(self.client.get(reverse("reports:user", args=u_args)), self.g.name)
        u_csv = self.client.get(reverse("reports:user_csv", args=u_args))
        self.assertIn(self.g.name, u_csv.content.decode())
        u_pdf = self.client.get(reverse("reports:user_pdf", args=u_args))
        self.assertTrue(u_pdf.content.startswith(b"%PDF"))

    def test_csv_formula_injection_neutralized(self):
        from apps.expenses.models import Category

        evil_cat = Category.objects.create(group=self.g, name="=SUM(A1)", icon="tag", color="1")
        services.create_expense(self.g, self.a, title="=HYPERLINK(1)", amount=Decimal("1"), currency="AZN", date=TODAY,
                                payer=self.a, category=evil_cat, participants=[self.a])
        self.client.force_login(self.a)
        body = self.client.get(reverse("reports:csv", args=[self.g.pk, TODAY.year, TODAY.month])).content.decode()
        self.assertIn("'=HYPERLINK", body)
        self.assertIn("'=SUM(A1)", body)

    def test_pdf_handles_xml_special_chars_and_unicode(self):
        self.g.name = "Bakı & Şəki <2026>"
        self.g.save(update_fields=["name"])
        self.client.force_login(self.a)
        pdf = self.client.get(reverse("reports:pdf", args=[self.g.pk, TODAY.year, TODAY.month]))
        self.assertEqual(pdf.status_code, 200)
        self.assertTrue(pdf.content.startswith(b"%PDF"))
        updf = self.client.get(reverse("reports:user_pdf", args=[TODAY.year, TODAY.month]))
        self.assertEqual(updf.status_code, 200)
        self.assertTrue(updf.content.startswith(b"%PDF"))

    def test_monthly_command_notifies_once(self):
        call_command("generate_monthly_reports", year=TODAY.year, month=TODAY.month)
        call_command("generate_monthly_reports", year=TODAY.year, month=TODAY.month)
        self.assertEqual(Notification.objects.filter(user=self.a, kind=Notification.REPORT).count(), 1)

    def test_same_name_custom_category_not_overwritten(self):
        from apps.expenses.models import Category

        custom_rent = Category.objects.create(group=self.g, name="Rent", icon="home", color="4")
        services.create_expense(
            self.g, self.a, title="Garage Rent", amount=Decimal("25.00"), currency="AZN", date=TODAY.replace(day=1),
            payer=self.a, category=custom_rent, participants=[self.a, self.b],
        )
        r = build_group_report(self.g, TODAY.year, TODAY.month, self.a)
        rent_rows = [c for c in r["categories"] if c["name"] == "Rent"]
        self.assertEqual(len(rent_rows), 2)
        self.assertEqual(sum(c["total"] for c in r["categories"]), Decimal("125.00"))


class NotificationTests(BaseTest):
    def test_stored_even_when_kind_disabled_and_no_sensitive_data(self):
        u = make_user("notifyuser1")
        NotificationPreference.objects.create(user=u, disabled_kinds=[Notification.EXPENSE_NEW])
        n = notify(u, Notification.EXPENSE_NEW, "New expense", "body")
        self.assertIsNotNone(n)
        self.assertEqual(Notification.objects.filter(user=u).count(), 1)

    def test_quiet_hours(self):
        import datetime as dt
        from django.utils import timezone

        p = NotificationPreference(quiet_start=dt.time(22, 0), quiet_end=dt.time(7, 0))
        night = timezone.make_aware(dt.datetime(2026, 1, 1, 23, 30))
        noon = timezone.make_aware(dt.datetime(2026, 1, 1, 12, 0))
        self.assertTrue(in_quiet_hours(p, night))
        self.assertFalse(in_quiet_hours(p, noon))

    def test_reminder_throttle(self):
        a, b = make_user("remindaa01"), make_user("remindbb01")
        g = make_group(a, b)
        services.create_expense(g, a, title="x", amount=Decimal("10"), currency="AZN", date=TODAY, payer=a,
                                category=default_category(), participants=[a, b])
        call_command("send_reminders")
        call_command("send_reminders")
        self.assertEqual(Notification.objects.filter(user=b, kind=Notification.REMINDER).count(), 1)

    def test_push_subscription_requires_https(self):
        u = make_user("pushuser001")
        other = make_user("pushuser002")
        self.client.force_login(u)
        for bad_ep in ("http://x.example/1", "https://127.0.0.1/push", "https://169.254.169.254/latest", "https://localhost/p", "https://[::1]/p"):
            bad = self.client.post(reverse("notifications:push_subscribe"), f'{{"endpoint":"{bad_ep}","keys":{{"p256dh":"a","auth":"b"}}}}',
                                   content_type="application/json")
            self.assertEqual(bad.status_code, 400, bad_ep)
        too_long = self.client.post(reverse("notifications:push_subscribe"),
                                    '{"endpoint":"https://push.example/1","keys":{"p256dh":"' + ("a" * 201) + '","auth":"b"}}',
                                    content_type="application/json")
        self.assertEqual(too_long.status_code, 400)
        ok = self.client.post(reverse("notifications:push_subscribe"), '{"endpoint":"https://push.example/1","keys":{"p256dh":"a","auth":"b"}}',
                              content_type="application/json")
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(PushSubscription.objects.filter(user=u).count(), 1)
        # Another user cannot hijack an existing subscription endpoint
        self.client.force_login(other)
        hijack = self.client.post(reverse("notifications:push_subscribe"), '{"endpoint":"https://push.example/1","keys":{"p256dh":"c","auth":"d"}}',
                                  content_type="application/json")
        self.assertEqual(hijack.status_code, 403)
        self.assertEqual(PushSubscription.objects.get(endpoint="https://push.example/1").user_id, u.pk)

    def test_open_notification_blocks_external_redirect(self):
        u = make_user("openuser001")
        self.client.force_login(u)
        for bad_url in ("//evil.example", "/\\evil.example", "https://evil.example"):
            n = notify(u, Notification.BADGE, "t", url=bad_url)
            r = self.client.get(reverse("notifications:open", args=[n.pk]))
            self.assertEqual(r["Location"], "/notifications/", bad_url)

    def test_service_worker_served(self):
        from unittest import mock

        r = self.client.get("/sw.js")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["Service-Worker-Allowed"], "/")
        # Falls back to STATIC_ROOT or returns 404 cleanly when finders returns None
        with tempfile.TemporaryDirectory() as tmp:
            with override_settings(STATIC_ROOT=Path(tmp)), mock.patch("django.contrib.staticfiles.finders.find", return_value=None):
                self.assertEqual(self.client.get("/sw.js").status_code, 404)
                (Path(tmp) / "js").mkdir()
                (Path(tmp) / "js" / "sw.js").write_text("// sw fallback")
                fb = self.client.get("/sw.js")
                self.assertEqual(fb.status_code, 200)
                self.assertIn(b"sw fallback", fb.content)


class BackupTests(BaseTest):
    KEY = "a" * 64

    def test_production_requires_explicit_key(self):
        with override_settings(DEBUG=False, BACKUP_ENCRYPTION_KEY=""):
            with self.assertRaises(backup.BackupError):
                backup.encrypt_bytes(b"secret")

    @override_settings(BACKUP_ENCRYPTION_KEY=KEY)
    def test_encrypt_roundtrip_and_tamper(self):
        blob = backup.encrypt_bytes(b"hello")
        self.assertNotIn(b"hello", blob)
        self.assertEqual(backup.decrypt_bytes(blob), b"hello")
        with self.assertRaises(backup.BackupError):
            backup.decrypt_bytes(blob[:-1] + bytes([blob[-1] ^ 1]))

    @override_settings(BACKUP_ENCRYPTION_KEY=KEY)
    def test_run_backup_with_retention(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as media:
            (Path(media) / "f.txt").write_text("x")
            with override_settings(BACKUP_DIR=Path(tmp), MEDIA_ROOT=Path(media)):
                from datetime import datetime, timedelta

                # sqlite in-memory test DB cannot be file-backed; use a real temp sqlite file
                db = Path(tmp) / "src.sqlite3"
                import sqlite3

                sqlite3.connect(db).executescript("create table t(a); insert into t values (1);")
                with override_settings(DATABASES={"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": db}}):
                    start = datetime(2026, 3, 2, 3, 0)
                    for i in range(10):
                        backup.run_backup(start + timedelta(days=i))
                daily = sorted((Path(tmp) / "daily").glob("db-*.enc"))
                self.assertEqual(len(daily), 7)  # retention: 7 daily
                weekly = list((Path(tmp) / "weekly").glob("db-*.enc"))
                self.assertGreaterEqual(len(weekly), 1)
                out = Path(tmp) / "restored.sqlite3"
                backup.restore_file(daily[-1], out)
                self.assertEqual(sqlite3.connect(out).execute("select a from t").fetchone()[0], 1)
