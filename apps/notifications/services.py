"""Notification delivery: always stored in-app (NOT-5), pushed when enabled/allowed (NOT-1..3, NOT-6)."""

import json
import logging

from django.conf import settings
from django.utils import timezone

from .models import Notification, NotificationPreference, PushSubscription

log = logging.getLogger(__name__)


def get_prefs(user):
    prefs, _ = NotificationPreference.objects.get_or_create(user=user)
    return prefs


def in_quiet_hours(prefs, now=None):
    if not (prefs.quiet_start and prefs.quiet_end):
        return False
    t = timezone.localtime(now or timezone.now()).time()
    s, e = prefs.quiet_start, prefs.quiet_end
    return s <= t < e if s <= e else (t >= s or t < e)


def notify(user, kind, title, body="", url=""):
    """`title`/`body` must never contain FIN or email addresses (NOT-6)."""
    if user is None or user.is_deleted:
        return None
    note = Notification.objects.create(user=user, kind=kind, title=title[:120], body=body[:300], url=url[:200])
    prefs = get_prefs(user)
    if prefs.kind_enabled(kind) and not in_quiet_hours(prefs):
        send_push(user, note)
    return note


def notify_many(users, kind, title, body="", url="", exclude=None):
    for user in users:
        if exclude is not None and user.pk == getattr(exclude, "pk", exclude):
            continue
        notify(user, kind, title, body, url)


def send_push(user, note):
    if not (settings.VAPID_PRIVATE_KEY and settings.VAPID_PUBLIC_KEY):
        return
    try:
        from pywebpush import WebPushException, webpush
    except ImportError:  # pragma: no cover
        return
    payload = json.dumps({"title": note.title, "body": note.body, "url": note.url or "/notifications/"})
    for sub in PushSubscription.objects.filter(user=user):
        try:
            webpush(
                subscription_info={"endpoint": sub.endpoint, "keys": {"p256dh": sub.p256dh, "auth": sub.auth}},
                data=payload,
                vapid_private_key=settings.VAPID_PRIVATE_KEY,
                vapid_claims={"sub": settings.VAPID_CLAIMS_EMAIL},
                timeout=5,
            )
        except WebPushException as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None)
            if status in (404, 410):
                sub.delete()
            else:
                log.warning("push failed: %s", exc)
        except Exception:  # network etc. must never break the request
            log.exception("push error")
