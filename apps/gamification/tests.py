import datetime
from decimal import Decimal

from django.utils import timezone

from apps.core.testing import BaseTest, default_category, make_group, make_user
from apps.expenses import services
from apps.expenses.models import Expense, Settlement
from apps.gamification import services as gam
from apps.gamification.models import UserBadge
from apps.notifications.models import Notification

TODAY = datetime.date.today()


def expense(group, payer, participants, amount="100.00", day=None):
    return services.create_expense(
        group, payer, title="E", amount=Decimal(amount), currency=group.base_currency, date=day or TODAY,
        payer=payer, category=default_category(), participants=participants)


def settle(group, debtor, creditor, amount, day=None):
    s = services.request_settlement(group, debtor, to_user=creditor, amount=Decimal(amount), currency=group.base_currency,
                                    date=day or TODAY)
    services.confirm_settlement(s, creditor)
    return s


class PointsTests(BaseTest):
    def setUp(self):
        super().setUp()
        self.a, self.b = make_user("pointsaa01"), make_user("pointsbb01")
        self.g = make_group(self.a, self.b)

    def test_quick_settlement_points(self):
        expense(self.g, self.a, [self.a, self.b])
        settle(self.g, self.b, self.a, "50.00")
        rows = {r["user"].pk: r for r in gam.compute_leaderboard(self.g, "all")}
        self.assertEqual(rows[self.b.pk]["points"], 15)  # +10 +5 (within 3 days)
        self.assertEqual(rows[self.a.pk]["points"], 0)

    def test_slow_settlement_gets_no_bonus_and_pending_gives_nothing(self):
        old = TODAY - datetime.timedelta(days=10)
        expense(self.g, self.a, [self.a, self.b], day=old)
        services.request_settlement(self.g, self.b, to_user=self.a, amount=Decimal("50"), currency="AZN", date=TODAY)
        rows = {r["user"].pk: r for r in gam.compute_leaderboard(self.g, "all")}
        self.assertEqual(rows[self.b.pk]["points"], 0)  # pending is ignored (GAM-1)

    def test_delay_buckets(self):
        self.assertEqual(gam.settlement_points(0), 15)
        self.assertEqual(gam.settlement_points(3), 15)
        self.assertEqual(gam.settlement_points(5), 12)
        self.assertEqual(gam.settlement_points(8), 10)
        self.assertEqual(gam.settlement_points(None), 10)

    def test_overdue_penalty_never_below_zero(self):
        old = TODAY - datetime.timedelta(days=60)
        expense(self.g, self.a, [self.a, self.b], day=old)
        rows = {r["user"].pk: r for r in gam.compute_leaderboard(self.g, "all")}
        self.assertEqual(rows[self.b.pk]["points"], 0)
        _ev, pen = gam.group_events(self.g)
        self.assertEqual(pen[self.b.pk], 4)  # 60 // 14

    def test_tie_break_by_faster_average(self):
        c = make_user("pointscc01")
        g = make_group(self.a, self.b, c)
        expense(g, self.a, [self.a, self.b, c], amount="90.00", day=TODAY - datetime.timedelta(days=9))
        settle(g, self.b, self.a, "30.00")   # 9 days -> 10 pts
        settle(g, c, self.a, "30.00")        # 9 days -> 10 pts: same delay, tie resolved by username
        rows = gam.compute_leaderboard(g, "all")
        self.assertEqual([r["rank"] for r in rows[:2]], [1, 2])
        self.assertEqual(rows[0]["points"], rows[1]["points"])

    def test_global_leaderboard_respects_opt_out(self):
        from django.urls import reverse

        expense(self.g, self.a, [self.a, self.b])
        settle(self.g, self.b, self.a, "50.00")
        # Populate global leaderboard cache
        self.assertIn(self.b.pk, [r["user"].pk for r in gam.leaderboard(None, "all")])
        # Opt out via profile view -> cache must be invalidated immediately
        self.client.force_login(self.b)
        self.client.post(reverse("accounts:profile"), {"action": "preferences", "theme": self.b.theme})
        self.assertNotIn(self.b.pk, [r["user"].pk for r in gam.leaderboard(None, "all")])


class BadgeTests(BaseTest):
    def setUp(self):
        super().setUp()
        self.a, self.b = make_user("badgeaaa01"), make_user("badgebbb01")
        self.g = make_group(self.a, self.b)

    def codes(self, u):
        return set(UserBadge.objects.filter(user=u).values_list("code", flat=True))

    def test_first_settle_and_debt_free_with_notification(self):
        expense(self.g, self.a, [self.a, self.b])
        settle(self.g, self.b, self.a, "50.00")
        self.assertIn("first_settle", self.codes(self.b))
        self.assertIn("first_settle", self.codes(self.a))
        self.assertIn("debt_free", self.codes(self.b))
        self.assertTrue(Notification.objects.filter(user=self.b, kind=Notification.BADGE).exists())
        self.assertEqual(len(gam.pending_celebrations(self.b)), 2)
        self.assertEqual(gam.pending_celebrations(self.b), [])  # shown once

    def test_no_badge_without_confirmation(self):
        expense(self.g, self.a, [self.a, self.b])
        services.request_settlement(self.g, self.b, to_user=self.a, amount=Decimal("50"), currency="AZN", date=TODAY)
        self.assertEqual(self.codes(self.b), set())

    def test_quick_payer(self):
        for _ in range(5):
            expense(self.g, self.a, [self.a, self.b], amount="10.00")
            settle(self.g, self.b, self.a, "5.00")
        self.assertIn("quick_payer", self.codes(self.b))

    def test_globetrotter(self):
        for cur in ("AZN", "USD", "EUR", "TRY"):
            services.create_expense(self.g, self.a, title="x", amount=Decimal("5"), currency=cur, date=TODAY,
                                    payer=self.a, category=default_category(), participants=[self.a, self.b])
        self.assertNotIn("globetrotter", self.codes(self.a))
        from apps.fx.models import ExchangeRate

        ExchangeRate.objects.create(currency="GBP", source="cbar", rate=Decimal("0.8"), fetched_at=timezone.now())
        services.create_expense(self.g, self.a, title="x", amount=Decimal("5"), currency="GBP", date=TODAY,
                                payer=self.a, category=default_category(), participants=[self.a, self.b])
        self.assertIn("globetrotter", self.codes(self.a))

    def test_streak_keeper(self):
        for months_back in (2, 1, 0):
            d = (TODAY.replace(day=15) - datetime.timedelta(days=30 * months_back))
            expense(self.g, self.a, [self.a, self.b], amount="10.00", day=d)
            settle(self.g, self.b, self.a, "5.00", day=d)
        self.assertIn("streak_keeper", self.codes(self.b))

    def test_group_hero(self):
        for _ in range(50):
            expense(self.g, self.a, [self.a, self.b], amount="2.00")
        settle(self.g, self.b, self.a, "50.00")
        gam.check_badges(self.a)
        self.assertIn("group_hero", self.codes(self.a))
