import datetime
import re
from decimal import Decimal

from django.urls import reverse

from apps.core.testing import BaseTest, default_category, make_group, make_user
from apps.expenses import services

EMOJI_RE = re.compile(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]")


class TemplateRenderTests(BaseTest):
    def test_all_pages_render_cleanly_without_emojis_or_inline_styles(self):
        admin = make_user("uiadmin001")
        member = make_user("uimemb0001")
        group = make_group(admin, member)
        today = datetime.date.today()
        exp = services.create_expense(
            group, admin, title="Lunch", amount=Decimal("40.00"), currency="AZN", date=today,
            payer=admin, category=default_category(), participants=[admin, member],
        )

        # Public pages
        for url in [reverse("core:home"), reverse("accounts:login"), reverse("accounts:register"),
                    reverse("core:privacy"), reverse("core:terms"), reverse("helpdesk:index")]:
            resp = self.client.get(url)
            self.assertEqual(resp.status_code, 200, url)
            html = resp.content.decode()
            self.assertIsNone(EMOJI_RE.search(html), f"Emoji found in {url}")
            self.assertNotIn('style="', html, f"Inline style in {url}")

        # Authenticated pages
        self.client.force_login(admin)
        for url in [
            reverse("core:dashboard"),
            reverse("accounts:profile"),
            reverse("accounts:onboarding"),
            reverse("groups:list"),
            reverse("groups:create"),
            reverse("groups:detail", args=[group.pk]),
            reverse("groups:members", args=[group.pk]),
            reverse("groups:settings", args=[group.pk]),
            reverse("groups:activity", args=[group.pk]),
            reverse("expenses:add", args=[group.pk]),
            reverse("expenses:recurring_list", args=[group.pk]),
            reverse("expenses:detail", args=[exp.pk]),
            reverse("expenses:settlement_add", args=[group.pk]),
            reverse("accounts:two_factor_setup"),
            reverse("gamification:leaderboard"),
            reverse("gamification:badges"),
            reverse("reports:index"),
            reverse("reports:group", args=[group.pk, today.year, today.month]),
            reverse("reports:user", args=[today.year, today.month]),
            reverse("notifications:list"),
            reverse("notifications:preferences"),
            reverse("helpdesk:index"),
        ]:
            resp = self.client.get(url)
            self.assertEqual(resp.status_code, 200, url)
            html = resp.content.decode()
            self.assertIsNone(EMOJI_RE.search(html), f"Emoji found in {url}")
            self.assertNotIn('style="', html, f"Inline style in {url}")
            self.assertIn("<svg", html, f"SVG icons missing in {url}")

    def test_pwa_manifest_and_i18n_language_switching(self):
        # PWA manifest
        m = self.client.get(reverse("web_manifest"))
        self.assertEqual(m.status_code, 200)
        self.assertEqual(m["Content-Type"], "application/manifest+json")
        data = m.json()
        self.assertEqual(data["display"], "standalone")
        self.assertEqual(data["start_url"], "/dashboard/")
        # Switch to Azerbaijani
        self.client.post(reverse("set_language"), {"language": "az", "next": "/"})
        az_home = self.client.get(reverse("core:home"))
        self.assertContains(az_home, 'lang="az"')
        self.assertContains(az_home, "Qeydiyyat")
        self.assertContains(az_home, 'value="az" class="lang-btn active"')
        az_help = self.client.get(reverse("helpdesk:index"))
        self.assertContains(az_help, "Xərc necə əlavə olunur?")
        # Authenticated AZ badges & split choices
        u = make_user("i18nuser01")
        g = make_group(u)
        self.client.force_login(u)
        self.assertContains(self.client.get(reverse("gamification:badges")), "İlk Ödəniş")
        az_exp = self.client.get(reverse("expenses:add", args=[g.pk]))
        self.assertContains(az_exp, "Dəqiq məbləğlər")
        self.assertContains(az_exp, "Bölgünü görmək üçün məbləğ daxil edin.")
        # Switch to Russian
        self.client.post(reverse("set_language"), {"language": "ru", "next": "/"})
        ru_help = self.client.get(reverse("helpdesk:index"))
        self.assertContains(ru_help, 'lang="ru"')
        self.assertContains(ru_help, "Как добавить расход?")
        self.assertContains(self.client.get(reverse("gamification:badges")), "Первый расчёт")
        ru_exp = self.client.get(reverse("expenses:add", args=[g.pk]))
        self.assertContains(ru_exp, "Точные суммы")
        self.assertContains(ru_exp, "Введите сумму для предпросмотра разделения.")
        self.client.post(reverse("accounts:logout"))
        ru_home = self.client.get(reverse("core:home"))
        self.assertContains(ru_home, "Регистрация")
        self.assertContains(ru_home, 'value="ru" class="lang-btn active"')
        # Switch back to English even when browser prefers AZ
        self.client.post(reverse("set_language"), {"language": "en", "next": "/"}, HTTP_ACCEPT_LANGUAGE="az-AZ,az;q=0.9")
        en_home = self.client.get(reverse("core:home"), HTTP_ACCEPT_LANGUAGE="az-AZ,az;q=0.9")
        self.assertContains(en_home, 'lang="en"')
        self.assertContains(en_home, "Sign up")


class CryptoTests(BaseTest):
    def test_production_requires_explicit_fin_keys(self):
        from django.test import override_settings
        from apps.core import crypto

        with override_settings(DEBUG=False, FIN_ENCRYPTION_KEY="", FIN_HMAC_KEY=""):
            with self.assertRaises(RuntimeError):
                crypto.encrypt_text("ABC1234")
            with self.assertRaises(RuntimeError):
                crypto.keyed_hash("ABC1234")
        with override_settings(DEBUG=True, FIN_ENCRYPTION_KEY="", FIN_HMAC_KEY=""):
            token = crypto.encrypt_text("ABC1234")
            self.assertEqual(crypto.decrypt_text(token), "ABC1234")
            self.assertEqual(len(crypto.keyed_hash("ABC1234")), 64)
