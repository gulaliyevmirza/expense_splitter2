from django.conf import settings
from django.db import models


class UserBadge(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="badges")
    code = models.CharField(max_length=30)
    earned_at = models.DateTimeField(auto_now_add=True)
    celebrated = models.BooleanField(default=False)  # in-app celebration shown (GAM-3)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["user", "code"], name="uniq_user_badge")]
        ordering = ["earned_at"]
