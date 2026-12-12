from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _


class Notification(models.Model):
    BADGE, GROUP_ADDED, EXPENSE_NEW, EXPENSE_EDITED, EXPENSE_DELETED = "badge", "group_added", "expense_new", "expense_edited", "expense_deleted"
    SETTLE_REQ, SETTLE_CONF, REMINDER, REPORT, COMMENT = "settlement_requested", "settlement_confirmed", "reminder", "report_ready", "expense_comment"
    KINDS = [
        (GROUP_ADDED, _("Added to a group")),
        (EXPENSE_NEW, _("New expense involving me")),
        (EXPENSE_EDITED, _("Expense edited")),
        (EXPENSE_DELETED, _("Expense deleted")),
        (COMMENT, _("New comment on an expense")),
        (SETTLE_REQ, _("Settlement requested")),
        (SETTLE_CONF, _("Settlement confirmed")),
        (REMINDER, _("Payment reminder")),
        (REPORT, _("Monthly report ready")),
        (BADGE, _("Badge earned")),
    ]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notifications")
    kind = models.CharField(max_length=30, choices=KINDS)
    title = models.CharField(max_length=120)
    body = models.CharField(max_length=300, blank=True)
    url = models.CharField(max_length=200, blank=True)
    read = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]


class NotificationPreference(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notification_prefs")
    disabled_kinds = models.JSONField(default=list, blank=True)
    quiet_start = models.TimeField(null=True, blank=True)
    quiet_end = models.TimeField(null=True, blank=True)

    def kind_enabled(self, kind):
        return kind not in self.disabled_kinds


class PushSubscription(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="push_subscriptions")
    endpoint = models.TextField(unique=True)
    p256dh = models.CharField(max_length=200)
    auth = models.CharField(max_length=100)
    created_at = models.DateTimeField(auto_now_add=True)


class DebtReminder(models.Model):
    """Throttle: at most one reminder per debt (group + debtor + creditor) per N days (NOT-4)."""

    group = models.ForeignKey("groups.Group", on_delete=models.CASCADE)
    debtor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    creditor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    last_sent = models.DateTimeField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=["group", "debtor", "creditor"], name="uniq_debt_reminder")]
