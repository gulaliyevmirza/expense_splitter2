from django.contrib import admin

from .models import Group, Invitation, Membership


class MembershipInline(admin.TabularInline):
    model = Membership
    extra = 0


@admin.register(Group)
class GroupAdmin(admin.ModelAdmin):
    list_display = ("name", "base_currency", "created_by", "archived", "created_at")
    inlines = [MembershipInline]


admin.site.register(Invitation)
