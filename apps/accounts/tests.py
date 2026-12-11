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
        # Correct code verifies and logs in
        ok = self.client.post(reverse("accounts:verify_sent"), {"email": REG["email"], "code": code})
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
        # Live TOTP succeeds
        ok2 = self.client.post(reverse("accounts:two_factor_verify"), {"code": totp.current_totp(secret)})
        self.assertRedirects(ok2, reverse("core:dashboard"))
        # Disable 2FA
        dis = self.client.post(
            reverse("accounts:two_factor_disable"),
            {"password": "Str0ng-Pass-123", "code": totp.current_totp(secret)},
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
        make_user("ratelimited1")
        for _ in range(5):
            self.client.post(reverse("accounts:login"), {"email": "ratelimited1@gmail.com", "password": "wrong"})
        r = self.client.post(reverse("accounts:login"), {"email": "ratelimited1@gmail.com", "password": "Str0ng-Pass-123"})
        self.assertContains(r, "Too many failed attempts")

    def test_login_ok_and_logout_requires_post(self):
        make_user("loginuser1")
        r = self.client.post(reverse("accounts:login"), {"email": "loginuser1@gmail.com", "password": "Str0ng-Pass-123"})
        self.assertRedirects(r, reverse("core:dashboard"))
        self.assertEqual(self.client.get(reverse("accounts:logout")).status_code, 405)
        self.client.post(reverse("accounts:logout"))
        self.assertEqual(self.client.get(reverse("core:dashboard")).status_code, 302)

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
        req = RequestFactory().post("/accounts/register/", {"fin": "XYZ9876", "email": "a@gmail.com"})
        filtered = SafeFinExceptionReporterFilter().get_post_parameters(req)
        self.assertNotEqual(filtered["fin"], "XYZ9876")
