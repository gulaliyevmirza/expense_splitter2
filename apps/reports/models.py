from django.db import models


class MonthlyReport(models.Model):
    """Marker that the automatic report for a group/month was generated and announced (REP-1, REP-4)."""

    group = models.ForeignKey("groups.Group", on_delete=models.CASCADE, related_name="monthly_reports")
    year = models.PositiveSmallIntegerField()
    month = models.PositiveSmallIntegerField()
    generated_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["group", "year", "month"], name="uniq_group_report")]
        ordering = ["-year", "-month"]
