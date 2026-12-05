from datetime import timedelta
from django.db import transaction
from django.db.models import Avg, Count
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.bookings.models import Booking
from apps.users.permissions import DISPATCH_ADMIN_ROLES, has_role
from .models import Review, WarrantyClaim
from .serializers import ReviewCreateSerializer, ReviewSerializer, WarrantyClaimSerializer


class ReviewListView(APIView):
    permission_classes = [AllowAny]

    def get(self, request):
        is_featured = str(request.query_params.get('is_featured', '')).lower() == 'true'
        if is_featured or not (request.user and request.user.is_authenticated):
            qs = Review.objects.filter(rating__gte=4).order_by('-created_at')[:30]
        elif hasattr(request.user, 'professional_profile'):
            qs = Review.objects.filter(professional=request.user.professional_profile).order_by('-created_at')
        elif has_role(request.user, DISPATCH_ADMIN_ROLES):
            qs = Review.objects.all().order_by('-created_at')[:100]
        else:
            qs = Review.objects.filter(customer=request.user).order_by('-created_at')
        return Response({"success": True, "data": ReviewSerializer(qs, many=True).data})


class ReviewCreateView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        serializer = ReviewCreateSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        booking_id = serializer.validated_data['booking'].id
        with transaction.atomic():
            try:
                booking = Booking.objects.select_for_update().select_related(
                    'assigned_professional', 'service'
                ).get(id=booking_id, customer=request.user)
            except Booking.DoesNotExist:
                return Response({"error": "Booking not found or not owned by user"}, status=status.HTTP_404_NOT_FOUND)

            if booking.status != 'COMPLETED':
                return Response({"error": "Can only review completed bookings"}, status=status.HTTP_400_BAD_REQUEST)

            if hasattr(booking, 'review'):
                return Response({"error": "Booking already reviewed"}, status=status.HTTP_400_BAD_REQUEST)

            if not booking.assigned_professional:
                return Response({"error": "Booking has no assigned professional to review"}, status=status.HTTP_400_BAD_REQUEST)

            review = Review.objects.create(
                customer=request.user,
                booking=booking,
                professional=booking.assigned_professional,
                service=booking.service,
                rating=serializer.validated_data['rating'],
                text=serializer.validated_data.get('text', ''),
            )

            pro = booking.assigned_professional
            pro_stats = Review.objects.filter(professional=pro).aggregate(avg=Avg('rating'), cnt=Count('id'))
            pro.rating = round(pro_stats['avg'] or 5.0, 2)
            pro.total_reviews = pro_stats['cnt'] or 0
            pro.save(update_fields=['rating', 'total_reviews', 'updated_at'])

            svc = booking.service
            svc_stats = Review.objects.filter(service=svc).aggregate(avg=Avg('rating'), cnt=Count('id'))
            svc.rating = round(svc_stats['avg'] or 5.0, 2)
            svc.reviews_count = svc_stats['cnt'] or 0
            svc.save(update_fields=['rating', 'reviews_count', 'updated_at'])

        return Response({"success": True, "data": ReviewSerializer(review).data}, status=status.HTTP_201_CREATED)


class WarrantyClaimCreateView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        booking_id = request.data.get('booking_id')
        issue_description = request.data.get('issue_description')

        if not booking_id or not issue_description:
            return Response(
                {"success": False, "error": "booking_id and issue_description are required"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            booking = Booking.objects.get(id=booking_id, customer=request.user)
        except Exception:
            return Response(
                {"success": False, "error": "Booking not found or not owned by user"},
                status=status.HTTP_404_NOT_FOUND,
            )

        if booking.status != 'COMPLETED':
            return Response(
                {"success": False, "error": "Warranty claims can only be filed on completed bookings"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # 30-day warranty window anchored on service completion timestamp (`updated_at`)
        completed_at = booking.updated_at or booking.created_at
        if completed_at and timezone.now() - completed_at > timedelta(days=30):
            return Response(
                {"success": False, "error": "Warranty claim window has expired (30 days from service)"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if WarrantyClaim.objects.filter(original_booking=booking, status__in=['PENDING', 'APPROVED', 'IN_PROGRESS']).exists():
            return Response(
                {"success": False, "error": "An active warranty claim already exists for this booking"},
                status=status.HTTP_409_CONFLICT,
            )

        claim = WarrantyClaim.objects.create(
            original_booking=booking,
            customer=request.user,
            issue_description=issue_description,
            status='PENDING',
        )

        return Response(
            {
                "success": True,
                "data": WarrantyClaimSerializer(claim).data,
                "message": "Warranty claim registered. A free re-work visit will be dispatched.",
            },
            status=status.HTTP_201_CREATED,
        )


class WarrantyClaimListView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if has_role(request.user, DISPATCH_ADMIN_ROLES):
            claims = WarrantyClaim.objects.all().order_by('-created_at')
        else:
            claims = WarrantyClaim.objects.filter(customer=request.user).order_by('-created_at')
        return Response({"success": True, "data": WarrantyClaimSerializer(claims, many=True).data})


class WarrantyClaimDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def patch(self, request, id):
        if not has_role(request.user, DISPATCH_ADMIN_ROLES):
            return Response({"success": False, "error": "Permission denied"}, status=status.HTTP_403_FORBIDDEN)
        try:
            claim = WarrantyClaim.objects.get(id=id)
        except Exception:
            return Response({"success": False, "error": "Warranty claim not found"}, status=status.HTTP_404_NOT_FOUND)
        new_status = str(request.data.get('status', '') or '').upper().strip()
        valid_statuses = {c[0] for c in WarrantyClaim._meta.get_field('status').choices}
        if new_status:
            if new_status not in valid_statuses:
                return Response(
                    {"success": False, "error": f"Invalid status '{new_status}'. Allowed: {sorted(valid_statuses)}"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            claim.status = new_status
        notes = str(request.data.get('resolution_notes') or '').strip()
        if notes:
            marker = f"\n[Resolution Notes]: {notes}"
            if marker not in (claim.issue_description or ''):
                claim.issue_description = f"{claim.issue_description or ''}{marker}".strip()
        claim.save()
        return Response({"success": True, "data": WarrantyClaimSerializer(claim).data})
