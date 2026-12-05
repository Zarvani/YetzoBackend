from django.urls import path
from apps.authentication.views import MeView
from .views import UpdateFCMTokenView, RoleListCreateView, RoleDetailView, UserAdminListView, UserRoleUpdateView, MediaUploadView

urlpatterns = [
    path('profile/', MeView.as_view(), name='user-profile'),
    path('roles/', RoleListCreateView.as_view(), name='role-list-create'),
    path('roles/<uuid:id>/', RoleDetailView.as_view(), name='role-detail'),
    path('admin/list/', UserAdminListView.as_view(), name='user-admin-list'),
    path('admin/<uuid:id>/role/', UserRoleUpdateView.as_view(), name='user-role-update'),
    path('fcm-token/', UpdateFCMTokenView.as_view(), name='update_fcm_token'),
    path('media/upload/', MediaUploadView.as_view(), name='media-upload'),
]
