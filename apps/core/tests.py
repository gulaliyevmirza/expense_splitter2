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
            reverse("expenses:add", args=[group.pk]),
            reverse("expenses:detail", args=[exp.pk]),
            reverse("expenses:settlement_add", args=[group.pk]),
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
