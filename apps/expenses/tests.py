import datetime
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.core.testing import BaseTest, default_category, make_group, make_user, seed_rates
from apps.expenses import services
from apps.expenses.models import Expense, Settlement
from apps.fx.models import ExchangeRate
from apps.notifications.models import Notification

TODAY = datetime.date.today()


class SplitTests(TestCase):
    def test_exact_sum(self):
        s = services.split_equally(Decimal("100.00"), [3, 1, 2])
        self.assertEqual([s[1], s[2], s[3]], [Decimal("33.34"), Decimal("33.33"), Decimal("33.33")])
        self.assertEqual(sum(s.values()), Decimal("100.00"))

    def test_four_way(self):
        s = services.split_equally(Decimal("100.00"), [1, 2, 3, 4])
        self.assertTrue(all(v == Decimal("25.00") for v in s.values()))

    def test_property_always_sums(self):
        import random

        rnd = random.Random(1)
        for _ in range(500):
            total = Decimal(rnd.randint(1, 10**8)) / 100
            n = rnd.randint(1, 13)
            s = services.split_equally(total, range(n))
            self.assertEqual(sum(s.values()), total)
            self.assertLessEqual(max(s.values()) - min(s.values()), Decimal("0.01"))

    def test_no_participants(self):
        with self.assertRaises(services.ServiceError):
            services.split_equally(Decimal("10"), [])


class SimplifyTests(TestCase):
    def test_min_transfers(self):
        plan = services.simplify_debts({1: Decimal("75"), 2: Decimal("-25"), 3: Decimal("-25"), 4: Decimal("-25")})
        self.assertEqual(len(plan), 3)
        self.assertEqual({p[1] for p in plan}, {1})
        self.assertEqual(sum(p[2] for p in plan), Decimal("75"))

    def test_chain_collapses(self):
        plan = services.simplify_debts({1: Decimal("10"), 2: Decimal("0"), 3: Decimal("-10")})
        self.assertEqual(plan, [(3, 1, Decimal("10"))])


class ExpenseFlowTests(BaseTest):
    def setUp(self):
        super().setUp()
        self.a, self.b, self.c, self.d = (make_user(n) for n in ("aysel0001", "bob000001", "carol0001", "dave00001"))
        self.group = make_group(self.a, self.b, self.c, self.d)
        self.cat = default_category()

    def add(self, amount="100.00", currency="AZN", participants=None, payer=None, **kw):
        return services.create_expense(
            self.group, self.a, title="Dinner", amount=Decimal(amount), currency=currency, date=TODAY,
            payer=payer or self.a, category=self.cat, participants=participants or [self.a, self.b, self.c, self.d], **kw,
        )

    def test_acceptance_example(self):
        self.add()
        bal = services.compute_balances(self.group)
        self.assertEqual(bal[self.a.pk], Decimal("75.00"))
        for u in (self.b, self.c, self.d):
            self.assertEqual(bal[u.pk], Decimal("-25.00"))
        self.assertEqual(sum(bal.values()), 0)

    def test_three_way_rounding(self):
        self.add(participants=[self.a, self.b, self.c])
        shares = sorted(Expense.objects.get().shares.values_list("share_base", flat=True))
        self.assertEqual(shares, [Decimal("33.33"), Decimal("33.33"), Decimal("33.34")])
        self.assertEqual(sum(services.compute_balances(self.group).values()), 0)

    def test_foreign_currency_and_frozen_rate(self):
        e = self.add(amount="10.00", currency="EUR")
        # EUR->AZN = 1.7/0.85 = 2
        self.assertEqual(e.fx_rate, Decimal("2.00000000"))
        self.assertEqual(e.amount_base, Decimal("20.00"))
        ExchangeRate.objects.filter(currency="EUR").update(rate=Decimal("0.5"))
        e.refresh_from_db()
        self.assertEqual(services.compute_balances(self.group)[self.a.pk], Decimal("15.00"))  # unchanged
        # editing something else keeps the frozen rate
        services.update_expense(e, self.a, title="Dinner 2", amount=Decimal("10.00"), currency="EUR", date=TODAY,
                                payer=self.a, category=self.cat, participants=[self.a, self.b, self.c, self.d])
        e.refresh_from_db()
        self.assertEqual(e.fx_rate, Decimal("2.00000000"))

    def test_manual_rate_when_no_provider(self):
        ExchangeRate.objects.filter(currency="TRY").delete()
        with self.assertRaises(services.ServiceError):
            self.add(currency="TRY")
        e = self.add(currency="TRY", amount="30.00", manual_rate=Decimal("0.05"))
        self.assertTrue(e.fx_manual)
        self.assertEqual(e.amount_base, Decimal("1.50"))

    def test_zero_converted_amount_rejected(self):
        from apps.gamification.models import UserBadge

        with self.assertRaises(services.ServiceError):
            self.add(currency="TRY", amount="0.01")
        with self.assertRaises(services.ServiceError):
            services.request_settlement(
                self.group, self.b, to_user=self.a, amount=Decimal("0.01"), currency="TRY", date=TODAY
            )
        e = self.add(currency="AZN", amount="10.00")
        with self.assertRaises(services.ServiceError):
            services.update_expense(
                e, self.a, title="Tiny", amount=Decimal("0.01"), currency="TRY", date=TODAY,
                payer=self.a, category=self.cat, participants=[self.a, self.b],
            )
        self.assertFalse(Settlement.objects.exists())
        self.assertFalse(UserBadge.objects.filter(user=self.b).exists())

    def test_edit_permissions_audit_and_notifications(self):
        from apps.core.models import AuditLog

        e = self.add()
        with self.assertRaises(services.ServiceError):
            services.update_expense(e, self.b, title="x", amount=Decimal("1"), currency="AZN", date=TODAY,
                                    payer=self.a, category=self.cat, participants=[self.a])
        services.update_expense(e, self.a, title="Dinner", amount=Decimal("200.00"), currency="AZN", date=TODAY,
                                payer=self.a, category=self.cat, participants=[self.a, self.b])
        log = AuditLog.objects.get(action="expense.edit")
        self.assertEqual(log.details["changes"]["amount"]["to"], "200.00")
        self.assertTrue(Notification.objects.filter(user=self.c, kind=Notification.EXPENSE_EDITED).exists())
        services.delete_expense(e, self.a)
        self.assertTrue(Notification.objects.filter(user=self.b, kind=Notification.EXPENSE_DELETED).exists())
        self.assertFalse(Expense.objects.exists())

    def test_non_member_participant_rejected(self):
        outsider = make_user("outsider01")
        with self.assertRaises(services.ServiceError):
            self.add(participants=[self.a, outsider])

    def test_archived_group_is_read_only(self):
        from apps.expenses.models import ExpenseComment, RecurringExpense

        exp = self.add()
        comment = services.add_comment(exp, self.a, "Before archive")
        settlement = services.request_settlement(
            self.group, self.b, to_user=self.a, amount=Decimal("25.00"), currency="AZN", date=TODAY
        )
        rec = RecurringExpense.objects.create(
            group=self.group, title="Sub", amount=Decimal("10.00"), currency="AZN",
            payer=self.a, category=self.cat, frequency=RecurringExpense.MONTHLY,
            next_run=TODAY, created_by=self.a,
        )
        rec.participants.set([self.a, self.b])
        self.group.archived = True
        self.group.save()
        with self.assertRaises(services.ServiceError):
            self.add()
        with self.assertRaises(services.ServiceError):
            services.confirm_settlement(settlement, self.a)
        with self.assertRaises(services.ServiceError):
            services.reject_settlement(settlement, self.a)
        with self.assertRaises(services.ServiceError):
            services.delete_comment(comment, self.a)
        self.client.force_login(self.a)
        self.client.post(reverse("expenses:recurring_action", args=[rec.pk]), {"action": "toggle"})
        rec.refresh_from_db()
        self.assertTrue(rec.active)
        self.client.post(reverse("expenses:recurring_action", args=[rec.pk]), {"action": "delete"})
        self.assertTrue(RecurringExpense.objects.filter(pk=rec.pk).exists())
        self.assertTrue(ExpenseComment.objects.filter(pk=comment.pk).exists())

    def test_missing_receipt_file_returns_404(self):
        exp = self.add()
        exp.receipt.name = "receipts/nonexistent-file.jpg"
        exp.save(update_fields=["receipt"])
        self.client.force_login(self.a)
        resp = self.client.get(reverse("expenses:receipt", args=[exp.pk]))
        self.assertEqual(resp.status_code, 404)

    def test_exact_and_percentage_splits(self):
        # Exact split in EUR (rate EUR->AZN = 2): 10 EUR total = 20 AZN (7 EUR -> 14 AZN, 3 EUR -> 6 AZN)
        e1 = services.create_expense(
            self.group, self.a, title="Unequal", amount=Decimal("10.00"), currency="EUR", date=TODAY,
            payer=self.a, category=self.cat, participants=[], split_type=Expense.SPLIT_EXACT,
            custom_shares={self.a.pk: Decimal("7.00"), self.b.pk: Decimal("3.00")},
        )
        shares1 = dict(e1.shares.values_list("user_id", "share_base"))
        self.assertEqual(shares1, {self.a.pk: Decimal("14.00"), self.b.pk: Decimal("6.00")})
        # Editing foreign-currency exact split pre-fills original-currency amounts (7.00 / 3.00)
        self.client.force_login(self.a)
        edit_page = self.client.get(reverse("expenses:edit", args=[e1.pk]))
        self.assertEqual(edit_page.status_code, 200)
        self.assertContains(edit_page, 'value="7.00"')
        self.assertContains(edit_page, 'value="3.00"')
        # Percentage split summing to 100% with remainder preservation
        e2 = services.create_expense(
            self.group, self.a, title="Percent", amount=Decimal("100.00"), currency="AZN", date=TODAY,
            payer=self.a, category=self.cat, participants=[], split_type=Expense.SPLIT_PERCENT,
            custom_shares={self.a.pk: Decimal("33.33"), self.b.pk: Decimal("33.33"), self.c.pk: Decimal("33.34")},
        )
        shares2 = dict(e2.shares.values_list("user_id", "share_base"))
        self.assertEqual(sum(shares2.values()), Decimal("100.00"))
        # Invalid sums rejected
        with self.assertRaises(services.ServiceError):
            services.split_exact(Decimal("10"), Decimal("10"), {self.a.pk: Decimal("4"), self.b.pk: Decimal("4")})
        with self.assertRaises(services.ServiceError):
            services.split_percentage(Decimal("100"), {self.a.pk: Decimal("50"), self.b.pk: Decimal("40")})

    def test_comments_and_recurring_expenses(self):
        from django.core.management import call_command
        from apps.expenses.models import ExpenseComment, RecurringExpense

        e = self.add()
        # Comment & notification
        self.client.force_login(self.b)
        self.client.post(reverse("expenses:comment_add", args=[e.pk]), {"body": "Looks right!"})
        c = ExpenseComment.objects.get(expense=e)
        self.assertTrue(Notification.objects.filter(user=self.a, kind=Notification.COMMENT).exists())
        # Another non-admin member cannot delete b's comment
        self.client.force_login(self.c)
        self.client.post(reverse("expenses:comment_delete", args=[c.pk]))
        self.assertTrue(ExpenseComment.objects.filter(pk=c.pk).exists())
        # Admin can delete
        self.client.force_login(self.a)
        self.client.post(reverse("expenses:comment_delete", args=[c.pk]))
        self.assertFalse(ExpenseComment.objects.filter(pk=c.pk).exists())

        # Month-end date advance safety
        self.assertEqual(services.advance_date(datetime.date(2026, 1, 31), RecurringExpense.MONTHLY), datetime.date(2026, 2, 28))

        # Schedule & run recurring expense via management command
        self.client.post(reverse("expenses:recurring_list", args=[self.group.pk]), {
            "title": "Monthly Rent", "amount": "400.00", "currency": "AZN", "frequency": "monthly",
            "next_run": str(TODAY), "payer": self.a.pk, "category": self.cat.pk,
            "participants": [self.a.pk, self.b.pk],
        })
        rec = RecurringExpense.objects.get(title="Monthly Rent")
        call_command("run_recurring_expenses")
        self.assertTrue(Expense.objects.filter(title="Monthly Rent", amount=Decimal("400.00")).exists())
        rec.refresh_from_db()
        self.assertGreater(rec.next_run, TODAY)
        # Pause & delete
        self.client.post(reverse("expenses:recurring_action", args=[rec.pk]), {"action": "toggle"})
        rec.refresh_from_db()
        self.assertFalse(rec.active)


class SettlementTests(BaseTest):
    def setUp(self):
        super().setUp()
        self.a, self.b = make_user("payer00001"), make_user("payee00001")
        self.group = make_group(self.a, self.b)
        self.cat = default_category()
        services.create_expense(self.group, self.a, title="Rent", amount=Decimal("100.00"), currency="AZN", date=TODAY,
                                payer=self.a, category=self.cat, participants=[self.a, self.b])

    def test_only_confirmed_settlements_change_balances(self):
        s = services.request_settlement(self.group, self.b, to_user=self.a, amount=Decimal("50.00"), currency="AZN", date=TODAY)
        self.assertEqual(services.compute_balances(self.group)[self.b.pk], Decimal("-50.00"))
        self.assertTrue(Notification.objects.filter(user=self.a, kind=Notification.SETTLE_REQ).exists())
        with self.assertRaises(services.ServiceError):  # payer cannot confirm own payment
            services.confirm_settlement(s, self.b)
        services.confirm_settlement(s, self.a)
        bal = services.compute_balances(self.group)
        self.assertEqual(bal[self.a.pk], 0)
        self.assertEqual(bal[self.b.pk], 0)
        self.assertTrue(Notification.objects.filter(user=self.b, kind=Notification.SETTLE_CONF).exists())

    def test_reject(self):
        s = services.request_settlement(self.group, self.b, to_user=self.a, amount=Decimal("50.00"), currency="AZN", date=TODAY)
        services.reject_settlement(s, self.a)
        self.assertEqual(services.compute_balances(self.group)[self.b.pk], Decimal("-50.00"))

    def test_cannot_leave_with_balance(self):
        self.client.force_login(self.b)
        r = self.client.post(reverse("groups:leave", args=[self.group.pk]), follow=True)
        self.assertContains(r, "not zero")
        self.assertTrue(self.group.memberships.filter(user=self.b).exists())

    def test_settlement_form_rejects_future_date(self):
        self.client.force_login(self.b)
        future = TODAY + datetime.timedelta(days=10)
        r = self.client.post(reverse("expenses:settlement_add", args=[self.group.pk]), {
            "to_user": self.a.pk, "amount": "50.00", "currency": "AZN", "date": str(future), "note": "",
        })
        self.assertContains(r, "cannot be in the future")
        self.assertFalse(Settlement.objects.exists())


class AccessControlTests(BaseTest):
    """SEC-5: every group/expense view rejects non-members."""

    def setUp(self):
        super().setUp()
        self.a, self.b, self.outsider = make_user("memberaa01"), make_user("memberbb01"), make_user("outsider02")
        self.group = make_group(self.a, self.b)
        self.expense = services.create_expense(
            self.group, self.a, title="Secret", amount=Decimal("10"), currency="AZN", date=TODAY, payer=self.a,
            category=default_category(), participants=[self.a, self.b])
        self.settlement = services.request_settlement(self.group, self.b, to_user=self.a, amount=Decimal("1"), currency="AZN", date=TODAY)

    def test_outsider_gets_404(self):
        self.client.force_login(self.outsider)
        gid, eid = self.group.pk, self.expense.pk
        urls = [
            reverse("groups:detail", args=[gid]), reverse("groups:settings", args=[gid]), reverse("groups:members", args=[gid]),
            reverse("groups:delete", args=[gid]), reverse("expenses:add", args=[gid]), reverse("expenses:settlement_add", args=[gid]),
            reverse("expenses:detail", args=[eid]), reverse("expenses:edit", args=[eid]), reverse("expenses:delete", args=[eid]),
            reverse("expenses:receipt", args=[eid]), reverse("reports:group", args=[gid, TODAY.year, TODAY.month]),
            reverse("reports:csv", args=[gid, TODAY.year, TODAY.month]), reverse("reports:pdf", args=[gid, TODAY.year, TODAY.month]),
        ]
        for url in urls:
            self.assertEqual(self.client.get(url).status_code, 404, url)
        for url in [reverse("groups:leave", args=[gid]), reverse("groups:archive", args=[gid]),
                    reverse("expenses:settlement_action", args=[self.settlement.pk]),
                    reverse("groups:categories", args=[gid]), reverse("groups:regenerate_link", args=[gid])]:
            self.assertEqual(self.client.post(url, {"action": "confirm"}).status_code, 404, url)
        self.assertTrue(Expense.objects.filter(pk=eid).exists())

    def test_plain_member_cannot_admin(self):
        self.client.force_login(self.b)
        gid = self.group.pk
        self.assertEqual(self.client.get(reverse("groups:settings", args=[gid])).status_code, 404)
        self.assertEqual(self.client.post(reverse("groups:delete", args=[gid]), {"confirm": "Trip"}).status_code, 404)
        self.assertEqual(self.client.get(reverse("expenses:edit", args=[self.expense.pk])).status_code, 404)

    def test_anonymous_redirected(self):
        for url in [reverse("groups:list"), reverse("core:dashboard"), reverse("reports:index"), reverse("notifications:list")]:
            self.assertEqual(self.client.get(url).status_code, 302, url)

    def test_add_expense_via_form(self):
        self.client.force_login(self.a)
        r = self.client.post(reverse("expenses:add", args=[self.group.pk]), {
            "title": "Taxi", "amount": "12.50", "currency": "EUR", "date": str(TODAY), "payer": self.a.pk,
            "category": default_category().pk, "participants": [self.a.pk, self.b.pk]})
        self.assertRedirects(r, reverse("groups:detail", args=[self.group.pk]))
        e = Expense.objects.get(title="Taxi")
        self.assertEqual(e.amount_base, Decimal("25.00"))
        page = self.client.get(reverse("groups:detail", args=[self.group.pk]))
        self.assertContains(page, "Taxi")

    def test_csp_header_and_no_inline_style(self):
        self.client.force_login(self.a)
        r = self.client.get(reverse("core:dashboard"))
        self.assertIn("script-src 'self'", r["Content-Security-Policy"])
        self.assertNotContains(r, 'style="')
        self.assertNotContains(r, "<script>")
