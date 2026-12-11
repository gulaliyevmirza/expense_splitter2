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
        self.client.force_login(self.member)
        self.client.post(reverse("groups:invitation", args=[inv.pk]), {"action": "accept"})
        self.assertTrue(Membership.objects.filter(group=self.group, user=self.member).exists())

    def test_join_by_invite_link(self):
        self.client.force_login(self.member)
        url = reverse("groups:join", args=[self.group.invite_token])
        self.assertContains(self.client.get(url), self.group.name)
        self.client.post(url)
        self.assertTrue(Membership.objects.filter(group=self.group, user=self.member).exists())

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
