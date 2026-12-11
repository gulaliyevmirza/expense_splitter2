from django.urls import path

from . import views

app_name = "groups"
urlpatterns = [
    path("", views.group_list, name="list"),
    path("new/", views.group_create, name="create"),
    path("invitations/<int:invitation_id>/", views.invitation_respond, name="invitation"),
    path("join/<uuid:token>/", views.join_by_link, name="join"),
    path("<int:pk>/", views.group_detail, name="detail"),
    path("<int:pk>/settings/", views.group_settings, name="settings"),
    path("<int:pk>/archive/", views.group_archive, name="archive"),
    path("<int:pk>/delete/", views.group_delete, name="delete"),
    path("<int:pk>/members/", views.members, name="members"),
    path("<int:pk>/members/<int:user_id>/", views.member_action, name="member_action"),
    path("<int:pk>/leave/", views.leave, name="leave"),
    path("<int:pk>/link/", views.regenerate_link, name="regenerate_link"),
    path("<int:pk>/invite-qr/", views.invite_qr, name="invite_qr"),
    path("<int:pk>/activity/", views.group_activity, name="activity"),
    path("<int:pk>/categories/", views.category_action, name="categories"),
]
