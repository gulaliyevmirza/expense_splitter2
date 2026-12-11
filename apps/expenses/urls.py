from django.urls import path

from . import views

app_name = "expenses"
urlpatterns = [
    path("groups/<int:group_id>/expenses/new/", views.expense_add, name="add"),
    path("groups/<int:group_id>/settlements/new/", views.settlement_add, name="settlement_add"),
    path("expenses/<int:pk>/", views.expense_detail, name="detail"),
    path("expenses/<int:pk>/edit/", views.expense_edit, name="edit"),
    path("expenses/<int:pk>/delete/", views.expense_delete, name="delete"),
    path("expenses/<int:pk>/receipt/", views.receipt, name="receipt"),
    path("settlements/<int:pk>/", views.settlement_action, name="settlement_action"),
]
