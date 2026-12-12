from decimal import Decimal

from django.core.exceptions import PermissionDenied, ValidationError
from django.core import mail
from django.test import TestCase
from django.urls import reverse

from apps.accounts import validators as v
from apps.core.testing import BaseTest, make_user
from apps.accounts.models import User


class ValidatorTests(TestCase):
    def test_gmail_ok(self):
        self.assertEqual(v.clean_gmail("  John.Doe99@Gmail.com "), "john.doe99@gmail.com")

    def test_gmail_rejects(self):
        for bad in ["a@gmail.com", "abcde@gmail.com", "john@yahoo.com", "john..doe@gmail.com", ".johnny@gmail.com",
                    "johnny.@gmail.com", "johnny+tag@gmail.com", "john@gmail.com.evil.com", "jo hn123@gmail.com",
                    "a" * 31 + "@gmail.com"]:
            with self.assertRaises(ValidationError, msg=bad):
                v.clean_gmail(bad)

    def test_gmail_normalization(self):
        self.assertEqual(v.normalize_gmail("A.b.c.d.e.f@gmail.com"), "abcdef@gmail.com")

    def test_fin(self):
        self.assertEqual(v.clean_fin(" 4a7zq1k "), "4A7ZQ1K")
        for bad in ["ABC123", "ABC12345", "ABC 123", "ABC-123", "ÄBC1234", ""]:
            with self.assertRaises(ValidationError, msg=bad):
                v.clean_fin(bad)

    def test_full_name(self):
        self.assertEqual(v.clean_full_name("Əli  Məmmədov"), "Əli Məmmədov")
        self.assertEqual(v.clean_full_name("Anne-Marie O'Neil"), "Anne-Marie O'Neil")
        for bad in ["Madonna", "John 3rd", "J", "John_Doe Smith", "A" * 101 + " B"]:
            with self.assertRaises(ValidationError, msg=bad):
                v.clean_full_name(bad)

    def test_username(self):
        v.clean_username("good_name1")
        for bad in ["ab", "a" * 31, "bad name", "bad-name", "ünder"]:
            with self.assertRaises(ValidationError):
                v.clean_username(bad)


REG = {"email": "newperson@gmail.com", "full_name": "Rustam Aliyev", "fin": "4a7zq1k",
       "password1": "Tr1cky-horse-battery", "password2": "Tr1cky-horse-battery", "accept_terms": "on"}


class AuthFlowTests(BaseTest):
    def test_register_verify_login(self):
        r = self.client.post(reverse("accounts:register"), REG)
        self.assertRedirects(r, reverse("accounts:verify_sent"))
        u = User.objects.get(email="newperson@gmail.com")
        self.assertFalse(u.email_verified)
        self.assertEqual(u.fin_last4, "ZQ1K")
        self.assertNotIn("4A7ZQ1K", u.fin_encrypted)
        self.assertEqual(u.masked_fin, "***ZQ1K")
        self.assertEqual(len(mail.outbox), 1)
        # login blocked until verified
        r = self.client.post(reverse("accounts:login"), {"email": "newperson@gmail.com", "password": REG["password1"]})
        self.assertContains(r, "verify your email")
        link = [l for l in mail.outbox[0].body.splitlines() if "/accounts/verify/" in l][0]
        r = self.client.get(link.replace("http://localhost:8000", ""))
        self.assertRedirects(r, reverse("accounts:onboarding"))
        u.refresh_from_db()
        self.assertTrue(u.email_verified)
        # Reusing the verification link after logout must NOT auto-login (prevents 2FA/password bypass)
        self.client.post(reverse("accounts:logout"))
        reuse = self.client.get(link.replace("http://localhost:8000", ""))
        self.assertRedirects(reuse, reverse("accounts:login"))
        self.assertEqual(self.client.get(reverse("core:dashboard")).status_code, 302)
        # Deactivated user cannot verify via old link
        u.email_verified = False
        u.is_active = False
        u.save(update_fields=["email_verified", "is_active"])
        inactive = self.client.get(link.replace("http://localhost:8000", ""))
        self.assertEqual(inactive.status_code, 400)

    def test_register_verify_with_6_digit_code(self):
        import re

        r = self.client.post(reverse("accounts:register"), REG)
        self.assertRedirects(r, reverse("accounts:verify_sent"))
        self.assertEqual(len(mail.outbox), 1)
        m = re.search(r"Code:\s*(\d{6})", mail.outbox[0].body)
        self.assertIsNotNone(m)
        code = m.group(1)
        # Wrong code fails
        bad = self.client.post(reverse("accounts:verify_sent"), {"email": REG["email"], "code": "000000" if code != "000000" else "999999"})
        self.assertContains(bad, "Invalid or expired")
        # Correct code (even pasted with spaces like "123 456") verifies and logs in
        spaced_code = f"{code[:3]} {code[3:]}"
        ok = self.client.post(reverse("accounts:verify_sent"), {"email": REG["email"], "code": spaced_code})
        self.assertRedirects(ok, reverse("accounts:onboarding"))
        u = User.objects.get(email=REG["email"])
        self.assertTrue(u.email_verified)

    def test_smtp_failure_handled_gracefully(self):
        from smtplib import SMTPException
        from unittest import mock

        with mock.patch("django.core.mail.EmailMultiAlternatives.send", side_effect=SMTPException("auth failed")):
            r = self.client.post(reverse("accounts:register"), REG, follow=True)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "could not send the email")

    def test_two_factor_totp_setup_login_recovery_and_disable(self):
        from apps.accounts import totp

        u = make_user("twofauser1")
        self.client.force_login(u)
        # Step 1: start setup & fetch QR
        r = self.client.get(reverse("accounts:two_factor_setup"))
        self.assertEqual(r.status_code, 200)
        qr = self.client.get(reverse("accounts:two_factor_qr"))
        self.assertEqual(qr.status_code, 200)
        self.assertIn("<svg", qr.content.decode())
        secret = self.client.session["setup_totp_secret"]
        # Confirm with valid TOTP
        r = self.client.post(reverse("accounts:two_factor_setup"), {"code": totp.current_totp(secret)})
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Save your recovery codes")
        recovery_codes = r.context["codes"]
        self.assertEqual(len(recovery_codes), 8)
        u.refresh_from_db()
        self.assertTrue(u.totp_enabled)
        # Log out and verify password login requires 2FA
        self.client.post(reverse("accounts:logout"))
        r = self.client.post(reverse("accounts:login"), {"email": u.email, "password": "Str0ng-Pass-123"})
        self.assertRedirects(r, reverse("accounts:two_factor_verify"))
        # Wrong code fails
        bad = self.client.post(reverse("accounts:two_factor_verify"), {"code": "000000"})
        self.assertContains(bad, "Invalid authenticator")
        # Recovery code works once
        ok = self.client.post(reverse("accounts:two_factor_verify"), {"code": recovery_codes[0]})
        self.assertRedirects(ok, reverse("core:dashboard"))
        # Reusing same recovery code fails
        self.client.post(reverse("accounts:logout"))
        self.client.post(reverse("accounts:login"), {"email": u.email, "password": "Str0ng-Pass-123"})
        reuse = self.client.post(reverse("accounts:two_factor_verify"), {"code": recovery_codes[0]})
        self.assertContains(reuse, "Invalid authenticator")
        # Replaying setup TOTP code fails (replay protection)
        setup_code = totp.current_totp(secret)
        replay_setup = self.client.post(reverse("accounts:two_factor_verify"), {"code": setup_code})
        self.assertContains(replay_setup, "Invalid authenticator")
        # Fresh TOTP from next step (within ±1 window) succeeds once, then cannot be replayed on disable
        import time
        next_code = totp.current_totp(secret, now=time.time() + totp.PERIOD)
        ok2 = self.client.post(reverse("accounts:two_factor_verify"), {"code": next_code})
        self.assertRedirects(ok2, reverse("core:dashboard"))
        replay_disable = self.client.post(
            reverse("accounts:two_factor_disable"),
            {"password": "Str0ng-Pass-123", "code": next_code},
        )
        self.assertContains(replay_disable, "Invalid authenticator")
        # Disable 2FA rate-limit triggers after repeated failures
        for _ in range(4):
            self.client.post(reverse("accounts:two_factor_disable"), {"password": "wrong", "code": "000000"})
        limited = self.client.post(
            reverse("accounts:two_factor_disable"),
            {"password": "Str0ng-Pass-123", "code": recovery_codes[1]},
        )
        self.assertContains(limited, "Too many failed attempts")
        # After clearing cache, disabling with a valid recovery code succeeds
        from django.core.cache import cache
        cache.clear()
        dis = self.client.post(
            reverse("accounts:two_factor_disable"),
            {"password": "Str0ng-Pass-123", "code": recovery_codes[1]},
        )
        self.assertRedirects(dis, reverse("accounts:profile"))
        u.refresh_from_db()
        self.assertFalse(u.totp_enabled)

    def test_register_errors_preserve_values(self):
        data = {**REG, "fin": "ABC123", "email": "x@yahoo.com"}
        r = self.client.post(reverse("accounts:register"), data)
        self.assertContains(r, "FIN must be exactly 7 characters")
        self.assertContains(r, "valid Gmail address")
        self.assertContains(r, "Rustam Aliyev")  # preserved
        self.assertNotContains(r, REG["password1"])
        self.assertFalse(User.objects.filter(full_name="Rustam Aliyev").exists())

    def test_duplicate_email_and_fin(self):
        self.client.post(reverse("accounts:register"), REG)
        r = self.client.post(reverse("accounts:register"), {**REG, "email": "new.person@gmail.com", "fin": "ABCDEFG"})
        self.assertContains(r, "cannot be used")
        r = self.client.post(reverse("accounts:register"), {**REG, "email": "someoneelse1@gmail.com"})
        self.assertContains(r, "FIN cannot be used")
        self.assertEqual(User.objects.count(), 1)

    def test_weak_password(self):
        r = self.client.post(reverse("accounts:register"), {**REG, "password1": "12345678", "password2": "12345678"})
        self.assertEqual(User.objects.count(), 0)
        self.assertContains(r, "password")

    def test_login_rate_limit(self):
        from django.test import RequestFactory, override_settings
        from apps.core import ratelimit

        make_user("ratelimited1")
        for _ in range(5):
            self.client.post(reverse("accounts:login"), {"email": "ratelimited1@gmail.com", "password": "wrong"})
        r = self.client.post(reverse("accounts:login"), {"email": "ratelimited1@gmail.com", "password": "Str0ng-Pass-123"})
        self.assertContains(r, "Too many failed attempts")
        # IP-wide spraying limit across distinct accounts
        with override_settings(LOGIN_IP_RATE_LIMIT=(3, 900)):
            from django.core.cache import cache
            cache.clear()
            for i in range(3):
                self.client.post(reverse("accounts:login"), {"email": f"spray{i:03d}@gmail.com", "password": "wrong"})
            blocked = self.client.post(reverse("accounts:login"), {"email": "ratelimited1@gmail.com", "password": "Str0ng-Pass-123"})
            self.assertContains(blocked, "Too many failed attempts")
        # Proxy-aware client_ip ignores spoofed XFF when TRUSTED_PROXY_COUNT=0 and uses rightmost trusted hop when >0
        req = RequestFactory().get("/", REMOTE_ADDR="10.0.0.1", HTTP_X_FORWARDED_FOR="1.2.3.4, 203.0.113.5")
        with override_settings(TRUSTED_PROXY_COUNT=0):
            self.assertEqual(ratelimit.client_ip(req), "10.0.0.1")
        with override_settings(TRUSTED_PROXY_COUNT=1):
            self.assertEqual(ratelimit.client_ip(req), "203.0.113.5")

    def test_login_ok_and_logout_requires_post(self):
        make_user("loginuser1")
        # Open redirect via backslash or scheme-relative URL is ignored
        r = self.client.post(reverse("accounts:login") + "?next=/\\evil.com", {"email": "loginuser1@gmail.com", "password": "Str0ng-Pass-123"})
        self.assertRedirects(r, reverse("core:dashboard"))
        self.assertEqual(self.client.get(reverse("accounts:logout")).status_code, 405)
        self.client.post(reverse("accounts:logout"))
        self.assertEqual(self.client.get(reverse("core:dashboard")).status_code, 302)

    def test_dotted_gmail_login_and_verify(self):
        import re

        reg = {**REG, "email": "john.doe123@gmail.com"}
        self.client.post(reverse("accounts:register"), reg)
        code = re.search(r"Code:\s*(\d{6})", mail.outbox[0].body).group(1)
        # Verify using dotless Gmail variant
        ok = self.client.post(reverse("accounts:verify_sent"), {"email": "johndoe123@gmail.com", "code": code})
        self.assertRedirects(ok, reverse("accounts:onboarding"))
        self.client.post(reverse("accounts:logout"))
        # Log in using dotless Gmail variant
        login_resp = self.client.post(reverse("accounts:login"), {"email": "johndoe123@gmail.com", "password": reg["password1"]})
        self.assertRedirects(login_resp, reverse("core:dashboard"))

    def test_password_reset_email(self):
        make_user("resetuser1")
        self.client.post(reverse("accounts:password_reset"), {"email": "resetuser1@gmail.com"})
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("/accounts/password-reset/", mail.outbox[0].body)


class IdentityImmutabilityTests(BaseTest):
    def test_model_blocks_changes(self):
        u = make_user("identity01", full_name="Real Name")
        u.full_name = "Other Name"
        with self.assertRaises(PermissionDenied):
            u.save()
        u = User.objects.get(pk=u.pk)
        u.set_fin("ZZZZZZZ")
        with self.assertRaises(PermissionDenied):
            u.save()

    def test_correction_is_audited(self):
        from apps.core.models import AuditLog

        u = make_user("identity02", full_name="Typo Name")
        staff = make_user("staffer001", is_staff=True)
        u.correct_identity(staff, "ticket #42", full_name="Fixed Name")
        u.refresh_from_db()
        self.assertEqual(u.full_name, "Fixed Name")
        self.assertTrue(AuditLog.objects.filter(action="identity.correction", target=str(u.pk)).exists())

    def test_username_unique_case_insensitive(self):
        a, b = make_user("firstuser1"), make_user("seconduser")
        self.client.force_login(b)
        a.username = "Taken_Name"
        a.save()
        r = self.client.post(reverse("accounts:profile"), {"action": "username", "username": "taken_name"})
        self.assertContains(r, "already taken")

    def test_fin_never_exposed(self):
        a = make_user("secretfin01", fin="ABCD123")
        b = make_user("viewerfin01")
        self.client.force_login(a)
        self.assertContains(self.client.get(reverse("accounts:profile")), "***D123")
        self.assertNotContains(self.client.get(reverse("accounts:profile")), "ABCD123")

    def test_delete_account_anonymizes(self):
        u = make_user("deleteme001")
        self.client.force_login(u)
        r = self.client.post(reverse("accounts:delete"), {"password": "Str0ng-Pass-123"})
        self.assertRedirects(r, reverse("core:home"))
        u.refresh_from_db()
        self.assertTrue(u.is_deleted)
        self.assertEqual(u.display_name, "Deleted user")
        self.assertFalse(u.is_active)
        self.assertEqual(u.fin_last4, "")

    def test_delete_account_blocks_sole_admin_and_cleans_up(self):
        import datetime
        from apps.core.testing import default_category, make_group
        from apps.expenses.models import RecurringExpense, Settlement
        from apps.groups.models import Invitation, Membership

        admin = make_user("soleadm001")
        other = make_user("othermem01")
        invitee = make_user("invitee001")
        group = make_group(admin, other)
        inv = Invitation.objects.create(group=group, invitee=invitee, invited_by=admin)
        rec = RecurringExpense.objects.create(
            group=group, title="Internet", amount=Decimal("20.00"), currency="AZN",
            payer=admin, category=default_category(), frequency=RecurringExpense.MONTHLY,
            next_run=datetime.date.today(), created_by=admin,
        )
        rec.participants.set([admin, other])
        stl = Settlement.objects.create(
            group=group, from_user=admin, to_user=other, amount=Decimal("5.00"), currency="AZN",
            date=datetime.date.today(), fx_rate=Decimal("1"), fx_source="same-currency", amount_base=Decimal("5.00"),
        )
        # Blocked while sole admin of a multi-member group
        self.client.force_login(admin)
        blocked = self.client.post(reverse("accounts:delete"), {"password": "Str0ng-Pass-123"})
        self.assertEqual(blocked.status_code, 200)
        self.assertContains(blocked, "only admin")
        admin.refresh_from_db()
        self.assertFalse(admin.is_deleted)
        # Promote other member -> deletion now succeeds and cleans up pending records
        Membership.objects.filter(group=group, user=other).update(role=Membership.ADMIN)
        ok = self.client.post(reverse("accounts:delete"), {"password": "Str0ng-Pass-123"})
        self.assertRedirects(ok, reverse("core:home"))
        admin.refresh_from_db()
        self.assertTrue(admin.is_deleted)
        inv.refresh_from_db()
        self.assertEqual(inv.status, Invitation.DECLINED)
        stl.refresh_from_db()
        self.assertEqual(stl.status, Settlement.REJECTED)
        rec.refresh_from_db()
        self.assertFalse(rec.active)
        self.assertNotIn(admin, rec.participants.all())

    def test_avatar_upload_resize_and_validation(self):
        import io
        import tempfile
        from django.core.files.uploadedfile import SimpleUploadedFile
        from django.test import override_settings
        from PIL import Image

        u = make_user("avataruser1")
        self.client.force_login(u)
        # Default avatar SVG served safely
        resp = self.client.get(reverse("accounts:avatar", args=[u.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["X-Content-Type-Options"], "nosniff")
        # Invalid file rejected
        bad = SimpleUploadedFile("fake.jpg", b"not an image at all", content_type="image/jpeg")
        r = self.client.post(reverse("accounts:profile"), {"action": "avatar", "avatar": bad})
        self.assertContains(r, "valid JPG, PNG or WebP")
        # Valid large PNG resized to 256x256 JPEG with EXIF stripped
        buf = io.BytesIO()
        Image.new("RGBA", (600, 400), (255, 0, 0, 128)).save(buf, format="PNG")
        good = SimpleUploadedFile("pic.png", buf.getvalue(), content_type="image/png")
        with tempfile.TemporaryDirectory() as media_dir:
            with override_settings(MEDIA_ROOT=media_dir):
                r = self.client.post(reverse("accounts:profile"), {"action": "avatar", "avatar": good})
                self.assertRedirects(r, reverse("accounts:profile"))
                u.refresh_from_db()
                img = Image.open(u.avatar.path)
                self.assertEqual(img.size, (256, 256))
                self.assertEqual(img.format, "JPEG")
                self.assertEqual(len(img.getexif()), 0)

    def test_export_data_excludes_fin_and_error_filter_scrubs_fin(self):
        from django.test import RequestFactory
        from apps.core.logging import SafeFinExceptionReporterFilter

        u = make_user("exportuser1", fin="XYZ9876")
        self.client.force_login(u)
        r = self.client.get(reverse("accounts:export"))
        self.assertEqual(r.status_code, 200)
        self.assertNotIn("XYZ9876", r.content.decode())
        req = RequestFactory().post(
            "/accounts/register/",
            {"fin": "XYZ9876", "code": "654321", "totp_secret_encrypted": "enc-secret", "email": "a@gmail.com"},
        )
        filtered = SafeFinExceptionReporterFilter().get_post_parameters(req)
        self.assertNotEqual(filtered["fin"], "XYZ9876")
        self.assertNotEqual(filtered["code"], "654321")
        self.assertNotEqual(filtered["totp_secret_encrypted"], "enc-secret")
