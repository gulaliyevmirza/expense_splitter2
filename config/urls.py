from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path

from apps.core.views import web_manifest
from apps.notifications.views import service_worker

urlpatterns = [
    path("admin/", admin.site.urls),
    path("i18n/", include("django.conf.urls.i18n")),
    path("sw.js", service_worker, name="service_worker"),
    path("manifest.json", web_manifest, name="web_manifest"),
    path("", include("apps.core.urls")),
    path("accounts/", include("apps.accounts.urls")),
    path("groups/", include("apps.groups.urls")),
    path("", include("apps.expenses.urls")),
    path("fx/", include("apps.fx.urls")),
    path("notifications/", include("apps.notifications.urls")),
    path("gamification/", include("apps.gamification.urls")),
    path("reports/", include("apps.reports.urls")),
    path("help/", include("apps.helpdesk.urls")),
]
