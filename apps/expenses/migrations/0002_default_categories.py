from django.db import migrations

DEFAULTS = [
    ("Food & Dining", "🍽️", "1"), ("Groceries", "🛒", "2"), ("Transport", "🚌", "3"),
    ("Accommodation", "🏨", "4"), ("Utilities", "💡", "5"), ("Rent", "🏠", "6"),
    ("Entertainment", "🎬", "7"), ("Shopping", "🛍️", "8"), ("Health", "💊", "9"),
    ("Travel", "✈️", "10"), ("Other", "🏷️", "11"),
]


def seed(apps, schema_editor):
    Category = apps.get_model("expenses", "Category")
    for name, icon, color in DEFAULTS:
        Category.objects.get_or_create(group=None, name=name, defaults={"icon": icon, "color": color})


class Migration(migrations.Migration):
    dependencies = [("expenses", "0001_initial")]
    operations = [migrations.RunPython(seed, migrations.RunPython.noop)]
