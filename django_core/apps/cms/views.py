from rest_framework import viewsets, permissions
from .models import CMSPage, Banner, Blog, SEOMetadata
from .serializers import (
    CMSPageSerializer,
    BannerSerializer,
    BlogSerializer,
    SEOMetadataSerializer
)

class IsAdminOrReadOnly(permissions.BasePermission):
    def has_permission(self, request, view):
        if request.method in permissions.SAFE_METHODS:
            return True
        return bool(request.user and request.user.is_authenticated and (request.user.is_staff or request.user.is_superuser or (request.user.role and request.user.role.name in ['ADMIN', 'SUPER_ADMIN', 'CONTENT_MANAGER'])))

def _is_cms_admin(user):
    return bool(
        user and user.is_authenticated and (
            user.is_staff
            or user.is_superuser
            or (user.role and user.role.name in ['ADMIN', 'SUPER_ADMIN', 'CONTENT_MANAGER'])
        )
    )

class CMSPageViewSet(viewsets.ModelViewSet):
    serializer_class = CMSPageSerializer
    permission_classes = [IsAdminOrReadOnly]
    lookup_field = 'slug'

    def get_queryset(self):
        if _is_cms_admin(self.request.user):
            return CMSPage.objects.all()
        return CMSPage.objects.filter(status='PUBLISHED')

class BannerViewSet(viewsets.ModelViewSet):
    serializer_class = BannerSerializer
    permission_classes = [IsAdminOrReadOnly]

    def get_queryset(self):
        if _is_cms_admin(self.request.user):
            return Banner.objects.all().order_by('display_order')
        return Banner.objects.filter(is_active=True).order_by('display_order')

class BlogViewSet(viewsets.ModelViewSet):
    serializer_class = BlogSerializer
    permission_classes = [IsAdminOrReadOnly]
    lookup_field = 'slug'

    def get_queryset(self):
        if _is_cms_admin(self.request.user):
            return Blog.objects.all()
        return Blog.objects.filter(status='PUBLISHED')

