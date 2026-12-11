from django.conf import settings
from django.db import models

PALETTE = [(str(i), f"Color {i}") for i in range(1, 13)]

CATEGORY_ICONS = [
    ("tag", "Tag"), ("utensils", "Dining"), ("shopping-cart", "Groceries"), ("bus", "Transport"),
    ("building", "Accommodation"), ("zap", "Utilities"), ("home", "Rent / Home"),
    ("film", "Entertainment"), ("shopping-bag", "Shopping"), ("heart-pulse", "Health"),
    ("plane", "Travel"), ("coffee", "Coffee"), ("receipt", "Bills"), ("wallet", "Finance"),
]


class Category(models.Model):
    """Default categories have group=None; groups can add custom ones (CAT-3)."""

    group = models.ForeignKey("groups.Group", null=True, blank=True, on_delete=models.CASCADE, related_name="categories")
    name = models.CharField(max_length=40)
    icon = models.CharField(max_length=24, choices=CATEGORY_ICONS, default="tag")
    color = models.CharField(max_length=2, choices=PALETTE, default="1")
    hidden = models.BooleanField(default=False)

    class Meta:
        verbose_name_plural = "categories"
        ordering = ["group_id", "id"]

    def __str__(self):
        return self.name


def receipt_path(instance, filename):
    import uuid

    return f"receipts/{uuid.uuid4().hex}.jpg"


class Expense(models.Model):
    group = models.ForeignKey("groups.Group", on_delete=models.CASCADE, related_name="expenses")
    title = models.CharField(max_length=120)
    amount = models.DecimalField(max_digits=14, decimal_places=2)  # in `currency`
    currency = models.CharField(max_length=3)
    date = models.DateField()
    payer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="paid_expenses")
    category = models.ForeignKey(Category, on_delete=models.PROTECT, related_name="expenses")
    note = models.CharField(max_length=500, blank=True)
    receipt = models.ImageField(upload_to=receipt_path, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="created_expenses"
    )
    # FX frozen at creation (FX-4)
    fx_rate = models.DecimalField(max_digits=20, decimal_places=8, default=1)  # base units per 1 `currency`
    fx_source = models.CharField(max_length=40, blank=True)
    fx_timestamp = models.DateTimeField(null=True, blank=True)
    fx_manual = models.BooleanField(default=False)
    amount_base = models.DecimalField(max_digits=14, decimal_places=2)  # in group's base currency
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-date", "-id"]

    def __str__(self):
        return f"{self.title} ({self.amount} {self.currency})"


class ExpenseShare(models.Model):
    expense = models.ForeignKey(Expense, on_delete=models.CASCADE, related_name="shares")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="expense_shares")
    share_base = models.DecimalField(max_digits=14, decimal_places=2)  # in base currency

    class Meta:
        constraints = [models.UniqueConstraint(fields=["expense", "user"], name="uniq_expense_share")]


class Settlement(models.Model):
    PENDING, CONFIRMED, REJECTED = "pending", "confirmed", "rejected"
    STATUSES = [(PENDING, "Pending"), (CONFIRMED, "Confirmed"), (REJECTED, "Rejected")]

    group = models.ForeignKey("groups.Group", on_delete=models.CASCADE, related_name="settlements")
    from_user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="settlements_made")
    to_user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="settlements_received")
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    currency = models.CharField(max_length=3)
    date = models.DateField()
    note = models.CharField(max_length=300, blank=True)
    fx_rate = models.DecimalField(max_digits=20, decimal_places=8, default=1)
    fx_source = models.CharField(max_length=40, blank=True)
    amount_base = models.DecimalField(max_digits=14, decimal_places=2)
    status = models.CharField(max_length=10, choices=STATUSES, default=PENDING, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    confirmed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-date", "-id"]
