import hashlib
import hmac
from django.conf import settings
from rest_framework import permissions

ADMIN_ROLES = ('ADMIN', 'SUPER_ADMIN', 'OPERATIONS_MANAGER')
KYC_ADMIN_ROLES = ('ADMIN', 'SUPER_ADMIN', 'KYC_MANAGER', 'OPERATIONS_MANAGER')
FINANCE_ADMIN_ROLES = ('ADMIN', 'SUPER_ADMIN', 'FINANCE', 'OPERATIONS_MANAGER')
DISPATCH_ADMIN_ROLES = ('ADMIN', 'SUPER_ADMIN', 'OPERATIONS_MANAGER', 'DISPATCHER')


def has_role(user, roles):
    """Return True if user is authenticated staff/superuser or holds one of the allowed role names."""
    if not user or not user.is_authenticated:
        return False
    if user.is_staff or user.is_superuser:
        return True
    role = getattr(user, 'role', None)
    return bool(role and role.name in roles)


class IsPlatformAdmin(permissions.BasePermission):
    def has_permission(self, request, view):
        return has_role(request.user, ADMIN_ROLES)


class IsPlatformAdminOrReadOnly(permissions.BasePermission):
    def has_permission(self, request, view):
        if request.method in permissions.SAFE_METHODS:
            return True
        return has_role(request.user, ADMIN_ROLES)


class IsKYCAdmin(permissions.BasePermission):
    def has_permission(self, request, view):
        return has_role(request.user, KYC_ADMIN_ROLES)


class IsFinanceAdmin(permissions.BasePermission):
    def has_permission(self, request, view):
        return has_role(request.user, FINANCE_ADMIN_ROLES)


class IsInternalWebhookOrAdmin(permissions.BasePermission):
    """
    Allows requests signed with HMAC-SHA256 using INTERNAL_WEBHOOK_SECRET
    (header X-Internal-Signature) or authenticated platform admins.
    """
    def has_permission(self, request, view):
        if has_role(request.user, ADMIN_ROLES):
            return True
        secret = getattr(settings, 'INTERNAL_WEBHOOK_SECRET', None)
        sig = request.headers.get('X-Internal-Signature')
        if not secret or not sig:
            return False
        expected = hmac.new(secret.encode('utf-8'), request.body, hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, sig)
