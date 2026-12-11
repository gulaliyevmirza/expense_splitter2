from django.urls import path

from . import views

app_name = "fx"
urlpatterns = [path("rate/", views.rate_api, name="rate")]
