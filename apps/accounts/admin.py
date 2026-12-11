from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin

from .models import User


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    """Identity fields (legal name, FIN) are read-only here; corrections go through
    User.correct_identity() via the audited `correct_identity` management command."""

    list_display = ("email", "username", "email_verified", "is_active", "is_staff", "date_joined")
    list_filter = ("email_verified", "is_active", "is_staff")
    search_fields = ("email", "username")
    ordering = ("-date_joined",)
    readonly_fields = ("email", "full_name", "masked_fin", "date_joined", "last_login", "terms_accepted_at")
    fieldsets = (
        (None, {"fields": ("email", "username", "password")}),
        ("Identity (read-only)", {"fields": ("full_name", "masked_fin")}),
        ("Status", {"fields": ("email_verified", "is_active", "is_staff", "is_superuser", "groups", "user_permissions")}),
        ("Dates", {"fields": ("date_joined", "last_login", "terms_accepted_at")}),
    )

    def has_add_permission(self, request):
        return False
