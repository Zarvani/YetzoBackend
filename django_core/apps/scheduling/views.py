from datetime import datetime
from rest_framework import generics, status
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.permissions import AllowAny, IsAuthenticated
from django.utils import timezone
from .models import BookingSlot, RecurringBooking
from .serializers import BookingSlotSerializer, RecurringBookingSerializer
from apps.services.models import Service

class AvailableSlotsView(APIView):
    permission_classes = [AllowAny]

    def get(self, request):
        import uuid
        from datetime import date as date_cls
        service_id = request.query_params.get('service_id')
        date_str = request.query_params.get('date')

        if not service_id or not date_str:
            return Response({"error": "service_id and date are required parameters"}, status=status.HTTP_400_BAD_REQUEST)

        try:
            uuid.UUID(str(service_id))
        except (ValueError, TypeError):
            return Response({"error": "Invalid service_id UUID"}, status=status.HTTP_400_BAD_REQUEST)

        try:
            parsed_date = date_cls.fromisoformat(str(date_str)[:10])
        except ValueError:
            return Response({"error": "Invalid date format (expected YYYY-MM-DD)"}, status=status.HTTP_400_BAD_REQUEST)

        slots = BookingSlot.objects.filter(
            service_id=service_id,
            date=parsed_date,
            status='OPEN',
            available_capacity__gt=0
        ).order_by('start_time')

        return Response({
            "success": True,
            "data": BookingSlotSerializer(slots, many=True).data
        })

class ReserveSlotView(APIView):
    permission_classes = [IsAuthenticated]
    
    def post(self, request):
        slot_id = request.data.get('slot_id')
        booking_id = request.data.get('booking_id')
        if not slot_id:
            return Response({"error": "slot_id is required"}, status=status.HTTP_400_BAD_REQUEST)

        from django.core.cache import cache
        from django.db import transaction

        # Prevent unbounded slot-exhaustion DoS per user
        user_lock_key = f"slot_reserve_limit_{request.user.id}"
        if cache.get(user_lock_key, 0) >= 5:
            return Response({"error": "Too many active slot reservations"}, status=status.HTTP_429_TOO_MANY_REQUESTS)

        with transaction.atomic():
            import uuid
            try:
                uuid.UUID(str(slot_id))
                locked_slot = BookingSlot.objects.select_for_update().get(id=slot_id)
            except (BookingSlot.DoesNotExist, ValueError, TypeError):
                return Response({"error": "Slot not found"}, status=status.HTTP_404_NOT_FOUND)

            if booking_id:
                try:
                    uuid.UUID(str(booking_id))
                except (ValueError, TypeError):
                    return Response({"error": "Invalid booking_id"}, status=status.HTTP_400_BAD_REQUEST)
                from apps.bookings.models import Booking
                if not Booking.objects.filter(id=booking_id, customer=request.user).exists():
                    return Response({"error": "Booking not found for user"}, status=status.HTTP_404_NOT_FOUND)

            if locked_slot.available_capacity > 0:
                locked_slot.available_capacity -= 1
                locked_slot.reserved_capacity += 1
                if locked_slot.available_capacity == 0:
                    locked_slot.status = 'FULL'
                locked_slot.save()
                cache.add(user_lock_key, 0, timeout=900)
                try:
                    cache.incr(user_lock_key)
                except ValueError:
                    pass
                return Response({"success": True, "message": "Slot reserved"})
            return Response({"error": "Slot just got fully booked by another user"}, status=status.HTTP_409_CONFLICT)


class RecurringBookingListCreateView(generics.ListCreateAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = RecurringBookingSerializer

    def get_queryset(self):
        return RecurringBooking.objects.filter(user=self.request.user).select_related('service').order_by('-start_date')

    def perform_create(self, serializer):
        start_date = serializer.validated_data['start_date']
        time_val = serializer.validated_data['time']
        next_at = timezone.make_aware(datetime.combine(start_date, time_val), timezone.get_current_timezone())
        serializer.save(user=self.request.user, status='ACTIVE', next_booking_at=next_at)


class RecurringBookingDetailView(generics.RetrieveUpdateDestroyAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = RecurringBookingSerializer

    def get_queryset(self):
        return RecurringBooking.objects.filter(user=self.request.user)

    def perform_destroy(self, instance):
        instance.status = 'CANCELLED'
        instance.save(update_fields=['status'])
