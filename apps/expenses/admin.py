from django.contrib import admin

from .models import Category, Expense, ExpenseShare, Settlement


class ShareInline(admin.TabularInline):
    model = ExpenseShare
    extra = 0


@admin.register(Expense)
class ExpenseAdmin(admin.ModelAdmin):
    list_display = ("title", "group", "amount", "currency", "amount_base", "payer", "date")
    inlines = [ShareInline]


admin.site.register(Category)
admin.site.register(Settlement)
