import ipaddress
import json
from datetime import time
from urllib.parse import urlparse

from django import forms
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from .models import Notification, PushSubscription
from .services import get_prefs


@login_required
def notification_list(request):
    qs = Notification.objects.filter(user=request.user)[:100]
    return render(request, "notifications/list.html", {"notifications": qs})


@login_required
@require_POST
def mark_read(request, pk=None):
    qs = Notification.objects.filter(user=request.user, read=False)
    if pk:
        qs = qs.filter(pk=pk)
    qs.update(read=True)
    return redirect("notifications:list")


@login_required
def open_notification(request, pk):
    n = get_object_or_404(Notification, pk=pk, user=request.user)
    if not n.read:
        n.read = True
        n.save(update_fields=["read"])
    target = (
        n.url
        if n.url and url_has_allowed_host_and_scheme(n.url, allowed_hosts=None, require_https=request.is_secure())
        else "/notifications/"
    )
    return redirect(target)


class PreferencesForm(forms.Form):
    enabled = forms.MultipleChoiceField(
        label=_("Notify me about"), choices=Notification.KINDS, required=False, widget=forms.CheckboxSelectMultiple
    )
    quiet_start = forms.TimeField(label=_("Quiet hours start"), required=False, widget=forms.TimeInput(attrs={"type": "time", "class": "input"}))
    quiet_end = forms.TimeField(label=_("Quiet hours end"), required=False, widget=forms.TimeInput(attrs={"type": "time", "class": "input"}))


@login_required
def preferences(request):
    prefs = get_prefs(request.user)
    all_kinds = [k for k, _l in Notification.KINDS]
    if request.method == "POST":
        form = PreferencesForm(request.POST)
        if form.is_valid():
            d = form.cleaned_data
            prefs.disabled_kinds = [k for k in all_kinds if k not in d["enabled"]]
            prefs.quiet_start, prefs.quiet_end = d["quiet_start"], d["quiet_end"]
            prefs.save()
            messages.success(request, _("Notification preferences saved."))
            return redirect("notifications:preferences")
    else:
        form = PreferencesForm(initial={
            "enabled": [k for k in all_kinds if prefs.kind_enabled(k)],
            "quiet_start": prefs.quiet_start, "quiet_end": prefs.quiet_end,
        })
    return render(request, "notifications/preferences.html", {
        "form": form, "vapid_public_key": settings.VAPID_PUBLIC_KEY,
        "push_count": PushSubscription.objects.filter(user=request.user).count(),
    })


def _is_safe_push_endpoint(endpoint) -> bool:
    if not isinstance(endpoint, str) or not (10 <= len(endpoint) <= 500):
        return False
    parsed = urlparse(endpoint)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        return False
    host = parsed.hostname.lower().rstrip(".")
    if host in ("localhost",) or host.endswith((".local", ".internal", ".localhost")) or "." not in host:
        try:
            ipaddress.ip_address(host)
        except ValueError:
            return False
    try:
        ip = ipaddress.ip_address(host)
        if not ip.is_global:
            return False
    except ValueError:
        pass
    return True


@login_required
@require_POST
def push_subscribe(request):
    try:
        data = json.loads(request.body)
        endpoint = data["endpoint"]
        keys = data["keys"]
        p256dh = keys["p256dh"]
        auth = keys["auth"]
        if not _is_safe_push_endpoint(endpoint):
            raise ValueError
        if not (isinstance(p256dh, str) and 1 <= len(p256dh) <= 200 and isinstance(auth, str) and 1 <= len(auth) <= 100):
            raise ValueError
    except (ValueError, KeyError, TypeError):
        return JsonResponse({"ok": False}, status=400)
    existing = PushSubscription.objects.filter(endpoint=endpoint).first()
    if existing and existing.user_id != request.user.pk:
        return JsonResponse({"ok": False}, status=403)
    PushSubscription.objects.update_or_create(
        endpoint=endpoint, defaults={"user": request.user, "p256dh": p256dh, "auth": auth}
    )
    return JsonResponse({"ok": True})


@login_required
@require_POST
def push_unsubscribe(request):
    try:
        endpoint = json.loads(request.body)["endpoint"]
    except (ValueError, KeyError, TypeError):
        return JsonResponse({"ok": False}, status=400)
    PushSubscription.objects.filter(user=request.user, endpoint=endpoint).delete()
    return JsonResponse({"ok": True})


def service_worker(request):
    """Served from the site root so its scope covers the whole app."""
    from pathlib import Path
    from django.contrib.staticfiles import finders
    from django.http import Http404

    path = finders.find("js/sw.js")
    if not path:
        candidate = Path(settings.STATIC_ROOT) / "js" / "sw.js"
        if not candidate.is_file():
            raise Http404
        path = str(candidate)
    with open(path, "rb") as fh:
        resp = HttpResponse(fh.read(), content_type="application/javascript")
    resp["Service-Worker-Allowed"] = "/"
    resp["Cache-Control"] = "no-cache"
    return resp
