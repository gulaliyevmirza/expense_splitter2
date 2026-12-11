import json
from datetime import time

from django import forms
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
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
    target = n.url if n.url.startswith("/") and not n.url.startswith("//") else "/notifications/"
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


@login_required
@require_POST
def push_subscribe(request):
    try:
        data = json.loads(request.body)
        endpoint = data["endpoint"]
        keys = data["keys"]
        if not str(endpoint).startswith("https://"):
            raise ValueError
        PushSubscription.objects.update_or_create(
            endpoint=endpoint, defaults={"user": request.user, "p256dh": keys["p256dh"], "auth": keys["auth"]}
        )
    except (ValueError, KeyError, TypeError):
        return JsonResponse({"ok": False}, status=400)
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
    from django.contrib.staticfiles import finders

    path = finders.find("js/sw.js")
    with open(path, "rb") as fh:
        resp = HttpResponse(fh.read(), content_type="application/javascript")
    resp["Service-Worker-Allowed"] = "/"
    resp["Cache-Control"] = "no-cache"
    return resp
