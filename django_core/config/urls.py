from django.contrib import admin
from django.urls import path, include, re_path
from django.conf import settings
from django.views.static import serve
from apps.services.views import AppConfigView

urlpatterns = [
    path('admin/', admin.site.urls),
    path('api/v1/app/config/', AppConfigView.as_view(), name='app-config'),
    path('api/v1/auth/', include('apps.authentication.urls')),
    path('api/v1/', include('apps.services.urls')),
    path('api/v1/bookings/', include('apps.bookings.urls')),
    path('api/v1/professionals/', include('apps.professionals.urls')),
    path('api/v1/payments/', include('apps.payments.urls')),
    path('api/v1/support/', include('apps.support.urls')),
    path('api/v1/reviews/', include('apps.reviews.urls')),
    path('api/v1/locations/', include('apps.locations.urls')),
    path('api/v1/notifications/', include('apps.notifications.urls')),
    path('api/v1/audit/', include('apps.audit.urls')),
    path('api/v1/scheduling/', include('apps.scheduling.urls')),
    path('api/v1/finance/', include('apps.finance.urls')),
    path('api/v1/fraud/', include('apps.fraud.urls')),
    path('api/v1/users/', include('apps.users.urls')),
    path('api/v1/pricing/', include('apps.pricing.urls')),
    path('api/v1/carts/', include('apps.carts.urls')),
    path('api/v1/admin-core/', include('apps.admin_core.urls')),
    path('api/v1/cms/', include('apps.cms.urls')),
    re_path(r'^media/(?P<path>.*)$', serve, {'document_root': settings.MEDIA_ROOT}),
]
