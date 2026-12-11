from django.urls import path

from . import views

app_name = "reports"
urlpatterns = [
    path("", views.index, name="index"),
    path("me/<int:year>/<int:month>/", views.user_report, name="user"),
    path("me/<int:year>/<int:month>/csv/", views.user_report_csv, name="user_csv"),
    path("me/<int:year>/<int:month>/pdf/", views.user_report_pdf, name="user_pdf"),
    path("<int:group_id>/<int:year>/<int:month>/", views.group_report, name="group"),
    path("<int:group_id>/<int:year>/<int:month>/csv/", views.group_report_csv, name="csv"),
    path("<int:group_id>/<int:year>/<int:month>/pdf/", views.group_report_pdf, name="pdf"),
]
