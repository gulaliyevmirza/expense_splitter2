"""Rate lookup service. Business code only uses get_rate()/convert(); providers are pluggable."""

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.core.cache import cache
from django.utils import timezone
from django.utils.module_loading import import_string

from .models import ExchangeRate
from .providers import ProviderError

log = logging.getLogger(__name__)

STALE_AFTER = timedelta(hours=26)
CENT = Decimal("0.01")


@dataclass
class RateResult:
    rate: Decimal            # units of `to` per 1 unit of `from`
    source: str
    timestamp: datetime
    stale: bool = False


def money(value) -> Decimal:
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


def provider_classes():
    return [import_string(p) for p in settings.FX_PROVIDERS]


def refresh_rates() -> dict:
    """Fetch from every provider and store; returns {source: count}. Failures are tolerated (FX-5)."""
    results = {}
    now = timezone.now()
    for cls in provider_classes():
        provider = cls()
        try:
            rates = provider.fetch()
        except ProviderError as exc:
            log.warning("FX provider %s failed: %s", provider.name, exc)
            results[provider.name] = 0
            continue
        for code, rate in rates.items():
            if len(code) == 3 and rate > 0:
                ExchangeRate.objects.update_or_create(
                    currency=code, source=provider.name, defaults={"rate": rate, "fetched_at": now}
                )
        results[provider.name] = len(rates)
    cache.set("fx:last_refresh_ok", any(results.values()), settings.FX_CACHE_SECONDS)
    return results


def ensure_fresh():
    """Lazy refresh when data is old; throttled via cache so a dead API is not hammered."""
    latest = ExchangeRate.objects.order_by("-fetched_at").values_list("fetched_at", flat=True).first()
    if latest and timezone.now() - latest < timedelta(seconds=settings.FX_CACHE_SECONDS):
        return
    if cache.add("fx:refresh_lock", 1, 300):
        try:
            refresh_rates()
        except Exception:  # never break a page because of FX
            log.exception("FX refresh failed")


def _usd_rate(currency, source):
    if currency == "USD":
        return Decimal(1), timezone.now()
    row = ExchangeRate.objects.filter(currency=currency, source=source).first()
    return (row.rate, row.fetched_at) if row else (None, None)


def get_rate(from_cur: str, to_cur: str, refresh: bool = True):
    """Return RateResult or None if no cached rate exists (caller then asks for a manual rate)."""
    if from_cur == to_cur:
        return RateResult(Decimal(1), "same-currency", timezone.now())
    if refresh:
        ensure_fresh()
    for cls in provider_classes():
        name = cls.name
        a, ta = _usd_rate(from_cur, name)
        b, tb = _usd_rate(to_cur, name)
        if a and b:
            ts = min(t for t in (ta, tb) if t)
            if from_cur == "USD":
                ts = tb
            elif to_cur == "USD":
                ts = ta
            return RateResult((b / a), name, ts, stale=timezone.now() - ts > STALE_AFTER)
    return None


def convert(amount, from_cur, to_cur, rate=None):
    if rate is not None:
        fx_rate = Decimal(rate)
    else:
        res = get_rate(from_cur, to_cur)
        if res is None:
            raise ValueError(f"No exchange rate available for {from_cur} -> {to_cur}.")
        fx_rate = res.rate
    return money(Decimal(amount) * fx_rate)
