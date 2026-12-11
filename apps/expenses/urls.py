from django.urls import path

from . import views

app_name = "expenses"
urlpatterns = [
    path("groups/<int:group_id>/expenses/new/", views.expense_add, name="add"),
    path("groups/<int:group_id>/recurring/", views.recurring_list, name="recurring_list"),
    path("groups/<int:group_id>/settlements/new/", views.settlement_add, name="settlement_add"),
    path("expenses/<int:pk>/", views.expense_detail, name="detail"),
    path("expenses/<int:pk>/edit/", views.expense_edit, name="edit"),
    path("expenses/<int:pk>/delete/", views.expense_delete, name="delete"),
    path("expenses/<int:pk>/receipt/", views.receipt, name="receipt"),
    path("expenses/<int:pk>/comments/", views.comment_add, name="comment_add"),
    path("comments/<int:pk>/delete/", views.comment_delete, name="comment_delete"),
    path("recurring/<int:pk>/action/", views.recurring_action, name="recurring_action"),
    path("settlements/<int:pk>/", views.settlement_action, name="settlement_action"),
]
