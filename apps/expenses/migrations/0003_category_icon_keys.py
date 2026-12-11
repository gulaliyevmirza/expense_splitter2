from django.db import migrations, models

NAME_TO_ICON = {
    "Food & Dining": "utensils",
    "Groceries": "shopping-cart",
    "Transport": "bus",
    "Accommodation": "building",
    "Utilities": "zap",
    "Rent": "home",
    "Entertainment": "film",
    "Shopping": "shopping-bag",
    "Health": "heart-pulse",
    "Travel": "plane",
    "Other": "tag",
}

VALID_KEYS = set(NAME_TO_ICON.values()) | {"coffee", "receipt", "wallet"}


def to_icon_keys(apps, schema_editor):
    Category = apps.get_model("expenses", "Category")
    for cat in Category.objects.all():
        if cat.icon not in VALID_KEYS:
            cat.icon = NAME_TO_ICON.get(cat.name, "tag")
            cat.save(update_fields=["icon"])


class Migration(migrations.Migration):
    dependencies = [("expenses", "0002_default_categories")]
    operations = [
        migrations.AlterField(
            model_name="category",
            name="icon",
            field=models.CharField(
                choices=[
                    ("tag", "Tag"), ("utensils", "Dining"), ("shopping-cart", "Groceries"),
                    ("bus", "Transport"), ("building", "Accommodation"), ("zap", "Utilities"),
                    ("home", "Rent / Home"), ("film", "Entertainment"), ("shopping-bag", "Shopping"),
                    ("heart-pulse", "Health"), ("plane", "Travel"), ("coffee", "Coffee"),
                    ("receipt", "Bills"), ("wallet", "Finance"),
                ],
                default="tag",
                max_length=24,
            ),
        ),
        migrations.RunPython(to_icon_keys, migrations.RunPython.noop),
    ]
