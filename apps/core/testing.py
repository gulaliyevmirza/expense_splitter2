import datetime
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone

from apps.expenses.models import Category
from apps.fx.models import ExchangeRate
from apps.groups.models import Group, Membership

User = get_user_model()
_n = 0


def make_user(name=None, verified=True, **kw):
    global _n
    _n += 1
    name = name or f"user{_n:03d}abc"
    fin = kw.pop("fin", f"FIN{_n:04d}"[:7].upper())
    return User.objects.create_user(
        f"{name}@gmail.com", "Str0ng-Pass-123", full_name=kw.pop("full_name", "Test User"), fin=fin,
        email_verified=verified, **kw,
    )


def make_group(admin, *others, currency="AZN"):
    g = Group.objects.create(name="Trip", base_currency=currency, created_by=admin)
    Membership.objects.create(group=g, user=admin, role=Membership.ADMIN)
    for o in others:
        Membership.objects.create(group=g, user=o)
    return g


def default_category():
    return Category.objects.filter(group__isnull=True).first()


def seed_rates():
    now = timezone.now()
    for cur, rate in (("USD", 1), ("AZN", Decimal("1.7")), ("EUR", Decimal("0.85")), ("TRY", 30)):
        for src in ("cbar", "er-api"):
            ExchangeRate.objects.update_or_create(currency=cur, source=src, defaults={"rate": rate, "fetched_at": now})


class BaseTest(TestCase):
    def setUp(self):
        cache.clear()
        seed_rates()
        # Prevent network calls in tests
        from unittest import mock

        p = mock.patch("apps.fx.services.ensure_fresh", lambda: None)
        p.start()
        self.addCleanup(p.stop)
