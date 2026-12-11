from django.db import models


class ExchangeRate(models.Model):
    """USD-based rate table: `rate` = units of `currency` per 1 USD. One row per provider/currency."""

    currency = models.CharField(max_length=3)
    rate = models.DecimalField(max_digits=24, decimal_places=10)
    source = models.CharField(max_length=40)
    fetched_at = models.DateTimeField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=["currency", "source"], name="uniq_rate_per_source")]
        indexes = [models.Index(fields=["currency", "-fetched_at"])]

    def __str__(self):
        return f"1 USD = {self.rate} {self.currency} ({self.source})"
