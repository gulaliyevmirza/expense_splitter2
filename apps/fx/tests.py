from decimal import Decimal
from unittest import mock

from django.test import TestCase

from apps.core.testing import BaseTest
from apps.fx import services
from apps.fx.models import ExchangeRate
from apps.fx.providers import CbarProvider, ProviderError

CBAR_XML = """<?xml version="1.0" encoding="UTF-8"?>
<ValCurs Date="07.12.2026" Name="AZN rates"><ValType Type="Xarici valyutalar">
<Valute Code="USD"><Nominal>1</Nominal><Name>1 ABS dollari</Name><Value>1.7000</Value></Valute>
<Valute Code="EUR"><Nominal>1</Nominal><Name>1 Avro</Name><Value>2.0000</Value></Valute>
<Valute Code="RUB"><Nominal>100</Nominal><Name>100 Rus rublu</Name><Value>2.0000</Value></Valute>
</ValType></ValCurs>""".encode("utf-8")


class ProviderParseTests(TestCase):
    def test_cbar_parse(self):
        r = CbarProvider.parse(CBAR_XML)
        self.assertEqual(r["USD"], Decimal(1))
        self.assertEqual(r["AZN"], Decimal("1.7"))
        self.assertEqual(r["EUR"], Decimal("1.7") / Decimal("2"))
        self.assertEqual(r["RUB"], Decimal("1.7") / Decimal("0.02"))

    def test_cbar_rejects_entities(self):
        with self.assertRaises(ProviderError):
            CbarProvider.parse(b'<!DOCTYPE x [<!ENTITY a "b">]><ValCurs/>')


class RateServiceTests(BaseTest):
    def test_same_currency(self):
        self.assertEqual(services.get_rate("AZN", "AZN").rate, 1)

    def test_cross_rate_via_usd(self):
        r = services.get_rate("EUR", "AZN")
        self.assertEqual(r.rate, Decimal("2"))

    def test_missing_currency_returns_none(self):
        self.assertIsNone(services.get_rate("XYZ", "AZN"))
        with self.assertRaises(ValueError):
            services.convert(Decimal("10"), "XYZ", "AZN")

    def test_fallback_to_second_provider(self):
        ExchangeRate.objects.filter(source="cbar", currency="EUR").delete()
        ExchangeRate.objects.filter(source="er-api", currency="EUR").update(rate=Decimal("0.8"))
        self.assertEqual(services.get_rate("EUR", "USD").source, "er-api")

    def test_stale_flag(self):
        from datetime import timedelta
        from django.utils import timezone

        ExchangeRate.objects.update(fetched_at=timezone.now() - timedelta(days=3))
        self.assertTrue(services.get_rate("EUR", "AZN").stale)

    def test_refresh_survives_provider_failure(self):
        class Boom:
            name = "boom"
            def fetch(self):
                raise ProviderError("down")

        class Good:
            name = "good"
            def fetch(self):
                return {"USD": Decimal(1), "JPY": Decimal("150")}

        with mock.patch("apps.fx.services.provider_classes", return_value=[Boom, Good]):
            res = services.refresh_rates()
        self.assertEqual(res["boom"], 0)
        self.assertEqual(res["good"], 2)
        self.assertTrue(ExchangeRate.objects.filter(currency="JPY", source="good").exists())

    def test_api_endpoint(self):
        from apps.core.testing import make_user

        self.client.force_login(make_user("fxapiuser1"))
        r = self.client.get("/fx/rate/?from=EUR&to=AZN").json()
        self.assertTrue(r["ok"])
        self.assertEqual(Decimal(r["rate"]), Decimal("2"))
        self.assertEqual(self.client.get("/fx/rate/?from=XXX&to=AZN").status_code, 400)
        self.assertEqual(self.client.get("/fx/rate/?from=EUR&to=AZN").status_code, 200)
