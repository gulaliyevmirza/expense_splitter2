from django.conf import settings


def global_context(request):
    ctx = {"SUPPORTED_CURRENCIES": settings.SUPPORTED_CURRENCIES}
    user = getattr(request, "user", None)
    if user is not None and user.is_authenticated:
        from apps.gamification.services import pending_celebrations
        from apps.groups.models import Invitation, Membership
        from apps.notifications.models import Notification

        ctx["unread_count"] = Notification.objects.filter(user=user, read=False).count()
        ctx["drawer_groups"] = [m.group for m in Membership.objects.filter(user=user).select_related("group")]
        ctx["pending_invites"] = Invitation.objects.filter(invitee=user, status=Invitation.PENDING).count()
        # Skip celebration on non-HTML/AJAX requests so the message is not consumed unseen.
        if request.method == "GET":
            ctx["celebrations"] = pending_celebrations(user)
        ctx["theme"] = user.theme
    else:
        ctx["theme"] = "system"
    return ctx
