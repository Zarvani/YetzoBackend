from rest_framework import generics, status
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.permissions import AllowAny, IsAuthenticated
from .models import BookingSlot
from .serializers import BookingSlotSerializer
from apps.services.models import Service

class AvailableSlotsView(APIView):
    permission_classes = [AllowAny]

    def get(self, request):
        service_id = request.query_params.get('service_id')
        date = request.query_params.get('date')
        
        if not service_id or not date:
            return Response({"error": "service_id and date are required parameters"}, status=status.HTTP_400_BAD_REQUEST)
            
        # Logic to find available slots for a given service and date
        # In production, this complex query checks ProfessionalAvailability
        # vs Existing Bookings vs Travel Time
        slots = BookingSlot.objects.filter(
            service_id=service_id,
            date=date,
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
            try:
                locked_slot = BookingSlot.objects.select_for_update().get(id=slot_id)
            except (BookingSlot.DoesNotExist, ValueError):
                return Response({"error": "Slot not found"}, status=status.HTTP_404_NOT_FOUND)

            if booking_id:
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
