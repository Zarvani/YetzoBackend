import os
import uuid
from django.core.files.storage import default_storage
from django.db.models.deletion import ProtectedError
from django.shortcuts import get_object_or_404
from rest_framework import generics, status
from rest_framework.parsers import MultiPartParser, FormParser
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from .models import UserDevice, Role, User
from .permissions import IsPlatformAdmin
from .serializers import RoleSerializer, UserAdminSerializer

class RoleListCreateView(generics.ListCreateAPIView):
    permission_classes = [IsPlatformAdmin]
    serializer_class = RoleSerializer
    queryset = Role.objects.all().order_by('name')

class RoleDetailView(generics.RetrieveUpdateDestroyAPIView):
    permission_classes = [IsPlatformAdmin]
    serializer_class = RoleSerializer
    queryset = Role.objects.all()
    lookup_field = 'id'

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        try:
            self.perform_destroy(instance)
        except ProtectedError:
            return Response(
                {"success": False, "error": "Cannot delete role while active users are assigned to it."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response(status=status.HTTP_204_NO_CONTENT)

class UserAdminListView(generics.ListAPIView):
    permission_classes = [IsPlatformAdmin]
    serializer_class = UserAdminSerializer
    queryset = User.objects.select_related('role').all().order_by('-date_joined')


class UserRoleUpdateView(APIView):
    permission_classes = [IsPlatformAdmin]

    def patch(self, request, id):
        target_user = get_object_or_404(User, id=id)
        role_name = str(request.data.get('role') or request.data.get('role_name') or '').strip().upper()
        if not role_name:
            return Response({"success": False, "error": "role is required"}, status=status.HTTP_400_BAD_REQUEST)
        role_obj, _ = Role.objects.get_or_create(name=role_name)
        target_user.role = role_obj
        target_user.save(update_fields=['role'])
        return Response({"success": True, "data": UserAdminSerializer(target_user).data})


class MediaUploadView(APIView):
    """Sanctioned authenticated upload endpoint for KYC documents, job photos, and avatars."""
    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request):
        uploaded_file = request.FILES.get('file')
        if not uploaded_file:
            return Response({"success": False, "error": "No file uploaded."}, status=status.HTTP_400_BAD_REQUEST)
        allowed_ext = {'.jpg', '.jpeg', '.png', '.webp', '.pdf'}
        ext = os.path.splitext(uploaded_file.name or '')[1].lower() or '.jpg'
        if ext not in allowed_ext:
            return Response({"success": False, "error": "Unsupported file type."}, status=status.HTTP_400_BAD_REQUEST)
        if uploaded_file.size > 10 * 1024 * 1024:
            return Response({"success": False, "error": "File size exceeds 10MB limit."}, status=status.HTTP_400_BAD_REQUEST)

        folder = str(request.data.get('folder') or 'uploads').strip().replace('..', '').strip('/') or 'uploads'
        filename = f"{folder}/{request.user.id}_{uuid.uuid4().hex[:10]}{ext}"
        saved_path = default_storage.save(filename, uploaded_file)
        file_url = default_storage.url(saved_path)
        from apps.services.serializers import resolve_media_url
        abs_url = resolve_media_url(file_url, request=request)
        return Response(
            {"success": True, "url": abs_url, "file_url": abs_url, "file_name": os.path.basename(saved_path)},
            status=status.HTTP_201_CREATED,
        )

class UpdateFCMTokenView(APIView):
    permission_classes = [IsAuthenticated]
    
    def post(self, request):
        fcm_token = request.data.get('fcm_token') or request.data.get('token')
        device_id = request.data.get('device_id', str(uuid.uuid4()))
        device_type = request.data.get('device_type') or request.data.get('platform') or 'Mobile'
        
        if not fcm_token:
            return Response({"success": False, "error": "fcm_token is required"}, status=status.HTTP_400_BAD_REQUEST)
            
        user = request.user
        
        # Update or create the device token
        device, created = UserDevice.objects.update_or_create(
            user=user,
            device_id=device_id,
            defaults={
                'fcm_token': fcm_token,
                'device_type': device_type,
                'is_active': True
            }
        )
        
        return Response({"success": True, "message": "FCM token registered successfully"})

