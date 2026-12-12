import datetime
from decimal import Decimal

from django.urls import reverse

from apps.core.testing import BaseTest, default_category, make_group, make_user
from apps.expenses import services
from apps.expenses.models import Category
from apps.groups.models import Group, Invitation, Membership
from apps.helpdesk.models import ContactMessage


class GroupAndHelpTests(BaseTest):
    def setUp(self):
        super().setUp()
        self.admin = make_user("grpadmin01")
        self.member = make_user("grpmemb001")
        self.group = make_group(self.admin)

    def test_invite_search_and_accept(self):
        self.client.force_login(self.admin)
        self.client.post(reverse("groups:members", args=[self.group.pk]), {"query": self.member.username})
        inv = Invitation.objects.get(group=self.group, invitee=self.member)
        self.assertFalse(Membership.objects.filter(group=self.group, user=self.member).exists())
        # Cannot accept invitation while group is archived
        self.group.archived = True
        self.group.save(update_fields=["archived"])
        self.client.force_login(self.member)
        self.client.post(reverse("groups:invitation", args=[inv.pk]), {"action": "accept"})
        self.assertFalse(Membership.objects.filter(group=self.group, user=self.member).exists())
        inv.refresh_from_db()
        self.assertEqual(inv.status, Invitation.PENDING)
        # Unarchive and accept succeeds
        self.group.archived = False
        self.group.save(update_fields=["archived"])
        self.client.post(reverse("groups:invitation", args=[inv.pk]), {"action": "accept"})
        self.assertTrue(Membership.objects.filter(group=self.group, user=self.member).exists())

    def test_join_by_invite_link(self):
        self.client.force_login(self.member)
        url = reverse("groups:join", args=[self.group.invite_token])
        self.assertContains(self.client.get(url), self.group.name)
        self.client.post(url)
        self.assertTrue(Membership.objects.filter(group=self.group, user=self.member).exists())

    def test_invite_qr_code_and_permissions(self):
        qr_url = reverse("groups:invite_qr", args=[self.group.pk])
        # Anonymous redirected
        self.assertEqual(self.client.get(qr_url).status_code, 302)
        # Non-member gets 404
        self.client.force_login(self.member)
        self.assertEqual(self.client.get(qr_url).status_code, 404)
        # Non-admin member also gets 404
        Membership.objects.create(group=self.group, user=self.member, role=Membership.MEMBER)
        self.assertEqual(self.client.get(qr_url).status_code, 404)
        # Admin gets crisp SVG with safe headers
        self.client.force_login(self.admin)
        resp = self.client.get(qr_url)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "image/svg+xml; charset=utf-8")
        self.assertEqual(resp["X-Content-Type-Options"], "nosniff")
        self.assertEqual(resp["Cache-Control"], "no-store")
        first_svg = resp.content.decode()
        self.assertIn("<svg", first_svg)
        self.assertIn("<path", first_svg)
        # Download option sets attachment header
        dl = self.client.get(qr_url + "?download=1")
        self.assertEqual(dl.status_code, 200)
        self.assertIn("attachment", dl["Content-Disposition"])
        # Members page embeds the QR code
        page = self.client.get(reverse("groups:members", args=[self.group.pk]))
        self.assertContains(page, qr_url)
        # Regenerating invite link produces a different QR code
        self.client.post(reverse("groups:regenerate_link", args=[self.group.pk]))
        second_svg = self.client.get(qr_url).content.decode()
        self.assertNotEqual(first_svg, second_svg)

    def test_base_currency_locked_after_expense(self):
        self.client.force_login(self.admin)
        url = reverse("groups:settings", args=[self.group.pk])
        self.client.post(url, {"name": "Trip", "description": "", "base_currency": "EUR"})
        self.group.refresh_from_db()
        self.assertEqual(self.group.base_currency, "EUR")
        services.create_expense(
            self.group, self.admin, title="Ticket", amount=Decimal("10"), currency="EUR",
            date=datetime.date.today(), payer=self.admin, category=default_category(), participants=[self.admin],
        )
        r = self.client.post(url, {"name": "Trip", "description": "", "base_currency": "USD"})
        self.assertContains(r, "cannot change")
        self.group.refresh_from_db()
        self.assertEqual(self.group.base_currency, "EUR")

    def test_custom_category_and_archive(self):
        self.client.force_login(self.admin)
        self.client.post(reverse("groups:categories", args=[self.group.pk]), {
            "action": "add", "name": "Coffee", "icon": "coffee", "color": "3",
        })
        cat = Category.objects.get(group=self.group, name="Coffee")
        self.client.post(reverse("groups:categories", args=[self.group.pk]), {
            "action": "toggle", "category_id": cat.pk,
        })
        cat.refresh_from_db()
        self.assertTrue(cat.hidden)
        bad_id = self.client.post(reverse("groups:categories", args=[self.group.pk]), {
            "action": "toggle", "category_id": "abc",
        })
        self.assertEqual(bad_id.status_code, 404)
        self.client.post(reverse("groups:archive", args=[self.group.pk]))
        self.group.refresh_from_db()
        self.assertTrue(self.group.archived)

    def test_helpdesk_and_theme_toggle(self):
        self.client.force_login(self.admin)
        r = self.client.get(reverse("helpdesk:index"))
        self.assertContains(r, "Frequently asked questions")
        self.client.post(reverse("helpdesk:index"), {"subject": "Need help", "message": "How do I split?"})
        self.assertTrue(ContactMessage.objects.filter(user=self.admin, subject="Need help").exists())
        resp = self.client.post(reverse("accounts:set_theme"), {"theme": "dark"})
        self.assertEqual(resp.status_code, 200)
        self.admin.refresh_from_db()
        self.assertEqual(self.admin.theme, "dark")

    def test_group_activity_feed_and_permissions(self):
        exp = services.create_expense(
            self.group, self.admin, title="Coffee Run", amount=Decimal("15.00"), currency="AZN",
            date=datetime.date.today(), payer=self.admin, category=default_category(), participants=[self.admin],
        )
        for i in range(1, 23):
            services.add_comment(exp, self.admin, f"Comment #{i:02d}")
        act_url = reverse("groups:activity", args=[self.group.pk])
        self.client.force_login(self.member)
        self.assertEqual(self.client.get(act_url).status_code, 404)
        self.client.force_login(self.admin)
        r = self.client.get(act_url)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Coffee Run")
        self.assertContains(r, "Comment #22")
        self.assertNotContains(r, "Comment #01")

    def test_group_detail_computes_balances_once(self):
        from unittest import mock
        from apps.groups import views as group_views

        self.client.force_login(self.admin)
        with mock.patch("apps.groups.views.compute_balances", wraps=group_views.compute_balances) as spy:
            r = self.client.get(reverse("groups:detail", args=[self.group.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(spy.call_count, 1)
