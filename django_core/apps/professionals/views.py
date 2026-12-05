from rest_framework import generics, status
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.permissions import IsAuthenticated
from django.shortcuts import get_object_or_404
from django.utils import timezone
from apps.users.permissions import IsKYCAdmin
from .models import ProfessionalProfile, ProfessionalDocument, ProfessionalAvailability
from .serializers import (
    ProfessionalProfileSerializer, ProfessionalDocumentSerializer,
    ProfessionalAvailabilitySerializer
)
from apps.bookings.models import Booking
from apps.bookings.serializers import BookingProfessionalSerializer

class ProfessionalProfileView(generics.RetrieveUpdateAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = ProfessionalProfileSerializer

    def get_object(self):
        profile, _ = ProfessionalProfile.objects.get_or_create(user=self.request.user)
        return profile

    def partial_update(self, request, *args, **kwargs):
        user = request.user
        current_role = user.role.name if getattr(user, 'role', None) else 'CUSTOMER'
        if current_role == 'CUSTOMER' and not user.is_staff:
            from apps.users.models import Role
            pro_role, _ = Role.objects.get_or_create(
                name='PROFESSIONAL', defaults={'description': 'Service partner professional'}
            )
            user.role = pro_role
            user.save(update_fields=['role'])

        profile = self.get_object()
        # Persist KYC metadata passed cleanly from Partner Web/Mobile onboarding forms
        aadhaar = str(request.data.get('aadhaar_number') or '').strip()
        pan = str(request.data.get('pan_number') or '').strip()
        upi = str(request.data.get('upi_id') or '').strip()
        if aadhaar:
            ProfessionalDocument.objects.get_or_create(
                profile=profile,
                document_type='ID_PROOF',
                defaults={'file_url': f'https://kyc.yetzo.com/aadhaar/{profile.id}/{aadhaar[-4:]}.ref'},
            )
        if pan:
            ProfessionalDocument.objects.get_or_create(
                profile=profile,
                document_type='BACKGROUND_CHECK',
                defaults={'file_url': f'https://kyc.yetzo.com/pan/{profile.id}/{pan}.ref'},
            )
        if upi:
            ProfessionalDocument.objects.get_or_create(
                profile=profile,
                document_type='BANK_DETAILS',
                defaults={'file_url': f'https://payouts.yetzo.com/upi/{profile.id}?upi={upi}'},
            )
        return super().partial_update(request, *args, **kwargs)


class ProfessionalStatusToggleView(APIView):
    permission_classes = [IsAuthenticated]

    def patch(self, request):
        profile, _ = ProfessionalProfile.objects.get_or_create(user=request.user)
        if profile.current_status == 'BUSY':
            return Response(
                {"success": False, "error": "Cannot change online availability while on an active job."},
                status=status.HTTP_409_CONFLICT,
            )
        raw_online = request.data.get('is_online', not profile.is_online)
        if isinstance(raw_online, str):
            is_online = raw_online.strip().lower() in ('true', '1', 'yes', 'online')
        else:
            is_online = bool(raw_online)
        if is_online and profile.kyc_status not in ('APPROVED', 'ACTIVE'):
            return Response(
                {"success": False, "error": "KYC approval required before going online."},
                status=status.HTTP_403_FORBIDDEN
            )
        profile.is_online = is_online
        profile.current_status = 'ONLINE' if is_online else 'OFFLINE'
        profile.save(update_fields=['is_online', 'current_status', 'updated_at'])
        return Response({"success": True, "data": {"is_online": profile.is_online, "current_status": profile.current_status}})


class ProfessionalLocationUpdateView(APIView):
    permission_classes = [IsAuthenticated]

    def patch(self, request):
        profile, _ = ProfessionalProfile.objects.get_or_create(user=request.user)
        lat = request.data.get('latitude')
        lng = request.data.get('longitude')
        if lat is not None and lng is not None:
            try:
                lat_val = float(lat)
                lng_val = float(lng)
            except (TypeError, ValueError):
                return Response({"success": False, "error": "Invalid latitude/longitude values"}, status=status.HTTP_400_BAD_REQUEST)
            if not (-90.0 <= lat_val <= 90.0 and -180.0 <= lng_val <= 180.0):
                return Response({"success": False, "error": "Latitude/longitude out of valid range"}, status=status.HTTP_400_BAD_REQUEST)

            profile.current_latitude = lat_val
            profile.current_longitude = lng_val
            update_fields = ['current_latitude', 'current_longitude', 'last_location_at', 'updated_at']
            try:
                from django.contrib.gis.geos import Point
                profile.current_location = Point(lng_val, lat_val, srid=4326)
                update_fields.append('current_location')
            except Exception:
                pass
            profile.last_location_at = timezone.now()
            profile.save(update_fields=update_fields)
            
            # Live GPS streaming to active customer tracking room
            active_booking = Booking.objects.filter(
                assigned_professional=profile,
                status__in=['ACCEPTED', 'ON_THE_WAY', 'ARRIVED']
            ).first()
            if active_booking:
                try:
                    from channels.layers import get_channel_layer
                    from asgiref.sync import async_to_sync
                    channel_layer = get_channel_layer()
                    if channel_layer:
                        async_to_sync(channel_layer.group_send)(
                            f'tracking_{active_booking.id}',
                            {
                                'type': 'location_update',
                                'latitude': lat_val,
                                'longitude': lng_val
                            }
                        )
                except Exception:
                    pass
                    
            return Response({"success": True, "message": "Location updated successfully"})
        return Response({"success": False, "error": "latitude and longitude required"}, status=status.HTTP_400_BAD_REQUEST)


class ProfessionalPendingJobsView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        profile, _ = ProfessionalProfile.objects.get_or_create(user=request.user)
        pending_bookings = Booking.objects.select_related(
            'customer', 'service', 'address'
        ).prefetch_related('items', 'answers', 'status_history').filter(
            assigned_professional=profile, status='ASSIGNED'
        ).order_by('-created_at')
        serializer = BookingProfessionalSerializer(pending_bookings, many=True)
        return Response({"success": True, "data": serializer.data})


class ProfessionalActiveJobsView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        profile, _ = ProfessionalProfile.objects.get_or_create(user=request.user)
        active_statuses = ['ACCEPTED', 'ON_THE_WAY', 'ARRIVED', 'OTP_VERIFIED', 'IN_PROGRESS']
        active_bookings = Booking.objects.select_related(
            'customer', 'service', 'address'
        ).prefetch_related('items', 'answers', 'status_history').filter(
            assigned_professional=profile, status__in=active_statuses
        ).order_by('-created_at')
        serializer = BookingProfessionalSerializer(active_bookings, many=True)
        return Response({"success": True, "data": serializer.data})


class ProfessionalDocumentUploadView(generics.ListCreateAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = ProfessionalDocumentSerializer

    def get_queryset(self):
        profile, _ = ProfessionalProfile.objects.get_or_create(user=self.request.user)
        return profile.documents.all().order_by('-uploaded_at')

    def create(self, request, *args, **kwargs):
        data = request.data.copy() if hasattr(request.data, 'copy') else dict(request.data)
        doc_type = str(data.get('document_type', '')).upper()
        alias_map = {
            'AADHAAR': 'ID_PROOF',
            'PAN': 'ID_PROOF',
            'DRIVING_LICENSE': 'ID_PROOF',
            'SELFIE': 'BACKGROUND_CHECK',
            'BANK_CHEQUE': 'BANK_DETAILS',
            'TRADE_CERTIFICATE': 'CERTIFICATION',
        }
        if doc_type in alias_map:
            data['document_type'] = alias_map[doc_type]
        serializer = self.get_serializer(data=data)
        serializer.is_valid(raise_exception=True)
        self.perform_create(serializer)
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    def perform_create(self, serializer):
        profile, _ = ProfessionalProfile.objects.get_or_create(user=self.request.user)
        serializer.save(profile=profile)


class ProfessionalAvailabilityView(generics.RetrieveUpdateAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = ProfessionalAvailabilitySerializer

    def get_object(self):
        profile, _ = ProfessionalProfile.objects.get_or_create(user=self.request.user)
        avail, _ = ProfessionalAvailability.objects.get_or_create(profile=profile)
        return avail

    def post(self, request, *args, **kwargs):
        return self.partial_update(request, *args, **kwargs)


class AdminProfessionalListView(generics.ListAPIView):
    permission_classes = [IsKYCAdmin]
    serializer_class = ProfessionalProfileSerializer
    queryset = ProfessionalProfile.objects.select_related('user').prefetch_related('skills', 'skills__service').all().order_by('-created_at')


class AdminProfessionalDetailView(generics.RetrieveUpdateAPIView):
    permission_classes = [IsKYCAdmin]
    serializer_class = ProfessionalProfileSerializer
    queryset = ProfessionalProfile.objects.select_related('user').prefetch_related('skills', 'skills__service').all()
    lookup_field = 'id'


class AdminProfessionalKYCUpdateView(APIView):
    permission_classes = [IsKYCAdmin]

    def patch(self, request, id):
        profile = get_object_or_404(ProfessionalProfile, id=id)

        new_status = request.data.get('kyc_status')
        if new_status == 'VERIFIED':
            new_status = 'ACTIVE'

        if new_status not in [c[0] for c in ProfessionalProfile.STATUS_CHOICES]:
            return Response({"error": f"Invalid status: {new_status}"}, status=status.HTTP_400_BAD_REQUEST)

        profile.kyc_status = new_status
        if new_status in ['APPROVED', 'ACTIVE']:
            profile.current_status = 'ONLINE'
            profile.is_online = True
        elif new_status in ['REJECTED', 'SUSPENDED', 'BLOCKED', 'PENDING', 'APPLIED']:
            profile.current_status = 'OFFLINE'
            profile.is_online = False
        profile.save(update_fields=['kyc_status', 'current_status', 'is_online', 'updated_at'])
        return Response({"success": True, "data": ProfessionalProfileSerializer(profile).data})


class AdminDocumentVerifyView(APIView):
    permission_classes = [IsKYCAdmin]

    def patch(self, request, id, doc_id):
        doc = get_object_or_404(ProfessionalDocument, id=doc_id, profile_id=id)

        is_verified = request.data.get('is_verified', True)
        doc.is_verified = bool(is_verified)
        if is_verified:
            doc.verified_at = timezone.now()
        doc.save(update_fields=['is_verified', 'verified_at'])
        return Response({"success": True, "data": ProfessionalDocumentSerializer(doc).data})


class ProfessionalSkillsView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        profile, _ = ProfessionalProfile.objects.get_or_create(user=request.user)
        from .serializers import ProfessionalSkillSerializer
        skills = profile.skills.all()
        return Response({"success": True, "data": ProfessionalSkillSerializer(skills, many=True).data})

    def post(self, request):
        import uuid as uuid_lib
        from apps.services.models import Service, Category
        from .models import ProfessionalSkill
        from .serializers import ProfessionalSkillSerializer

        profile, _ = ProfessionalProfile.objects.get_or_create(user=request.user)
        service_ids = request.data.get('service_ids')
        category_ids = request.data.get('category_ids')

        if isinstance(service_ids, list) and service_ids:
            created_skills = []
            for sid in service_ids:
                try:
                    uuid_lib.UUID(str(sid))
                except (ValueError, TypeError):
                    return Response({"success": False, "error": f"Invalid UUID for service_id: {sid}"}, status=status.HTTP_400_BAD_REQUEST)
                svc = Service.objects.filter(id=sid).first()
                if svc:
                    sk, _ = ProfessionalSkill.objects.get_or_create(
                        profile=profile, service=svc, defaults={'category_id': svc.category_id, 'is_verified': False}
                    )
                    created_skills.append(sk)
            return Response({"success": True, "data": ProfessionalSkillSerializer(created_skills, many=True).data}, status=status.HTTP_201_CREATED)

        if isinstance(category_ids, list) and category_ids:
            created_skills = []
            for cid in category_ids:
                try:
                    uuid_lib.UUID(str(cid))
                except (ValueError, TypeError):
                    return Response({"success": False, "error": f"Invalid UUID for category_id: {cid}"}, status=status.HTTP_400_BAD_REQUEST)
                cat = Category.objects.filter(id=cid).first()
                if cat:
                    sk, _ = ProfessionalSkill.objects.get_or_create(
                        profile=profile, category=cat, defaults={'is_verified': False}
                    )
                    created_skills.append(sk)
            return Response({"success": True, "data": ProfessionalSkillSerializer(created_skills, many=True).data}, status=status.HTTP_201_CREATED)

        service_id = request.data.get('service_id')
        category_id = request.data.get('category_id')
        if not service_id:
            return Response({"success": False, "error": "service_id is required"}, status=status.HTTP_400_BAD_REQUEST)
        try:
            uuid_lib.UUID(str(service_id))
        except (ValueError, TypeError):
            return Response({"success": False, "error": "Invalid UUID for service_id"}, status=status.HTTP_400_BAD_REQUEST)
        service = get_object_or_404(Service, id=service_id)
        skill, _ = ProfessionalSkill.objects.get_or_create(
            profile=profile,
            service=service,
            defaults={'category_id': category_id or service.category_id, 'is_verified': False}
        )
        return Response({"success": True, "data": ProfessionalSkillSerializer(skill).data}, status=status.HTTP_201_CREATED)

