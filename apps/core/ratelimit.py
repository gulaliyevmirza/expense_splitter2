"""Simple cache-based rate limiting (SEC-6)."""

from django.conf import settings
from django.core.cache import cache


def client_ip(request) -> str:
    if request is None:
        return "unknown"
    trusted_proxies = getattr(settings, "TRUSTED_PROXY_COUNT", 0)
    if trusted_proxies > 0:
        xff = request.META.get("HTTP_X_FORWARDED_FOR", "")
        parts = [p.strip() for p in xff.split(",") if p.strip()]
        if len(parts) >= trusted_proxies:
            return parts[-trusted_proxies]
    return request.META.get("REMOTE_ADDR", "unknown")


def _key(scope: str, ident: str) -> str:
    return f"rl:{scope}:{ident}"


def is_limited(scope: str, ident: str, limit: tuple) -> bool:
    max_attempts, _window = limit
    return cache.get(_key(scope, ident), 0) >= max_attempts


def hit(scope: str, ident: str, limit: tuple) -> int:
    _max, window = limit
    key = _key(scope, ident)
    if cache.add(key, 1, window):
        return 1
    try:
        return cache.incr(key)
    except ValueError:
        cache.set(key, 1, window)
        return 1


def reset(scope: str, ident: str) -> None:
    cache.delete(_key(scope, ident))
