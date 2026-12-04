from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .views import CouponViewSet, MembershipPlanViewSet, SystemSettingsView, FeatureFlagViewSet

router = DefaultRouter()
router.register(r'coupons', CouponViewSet, basename='coupons')
router.register(r'memberships', MembershipPlanViewSet, basename='memberships')
router.register(r'feature-flags', FeatureFlagViewSet, basename='feature-flags')

urlpatterns = [
    path('settings/', SystemSettingsView.as_view(), name='admin-system-settings'),
    path('', include(router.urls)),
]
