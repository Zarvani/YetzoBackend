from rest_framework import generics
from apps.users.permissions import IsPlatformAdmin
from .models import AuditLog
from .serializers import AuditLogSerializer

class AuditLogListView(generics.ListAPIView):
    serializer_class = AuditLogSerializer
    permission_classes = [IsPlatformAdmin]

    def get_queryset(self):
        return AuditLog.objects.all().order_by('-created_at')
