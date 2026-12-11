from django.contrib import admin

from .models import Category, Expense, ExpenseComment, ExpenseShare, RecurringExpense, Settlement


class ShareInline(admin.TabularInline):
    model = ExpenseShare
    extra = 0


@admin.register(Expense)
class ExpenseAdmin(admin.ModelAdmin):
    list_display = ("title", "group", "amount", "currency", "split_type", "amount_base", "payer", "date")
    inlines = [ShareInline]


admin.site.register(Category)
admin.site.register(Settlement)
admin.site.register(ExpenseComment)
admin.site.register(RecurringExpense)
