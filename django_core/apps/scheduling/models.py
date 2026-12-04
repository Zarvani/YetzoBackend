from django.db import models
import uuid
from django.conf import settings
from apps.services.models import Service
from apps.locations.models import City, Zone
from apps.professionals.models import ProfessionalProfile
from apps.bookings.models import Booking

class ProfessionalTimeSlot(models.Model):
    """
    Prevents double-booking by locking a professional's calendar for a specific job duration.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    professional = models.ForeignKey(ProfessionalProfile, on_delete=models.CASCADE, related_name='time_slots')
    booking = models.ForeignKey(Booking, on_delete=models.CASCADE, related_name='locked_slots', null=True, blank=True)
    
    date = models.DateField()
    start_time = models.TimeField()
    end_time = models.TimeField()
    
    # STATUS: 'LOCKED_FOR_JOB', 'UNAVAILABLE_PERSONAL', 'BUFFER_TIME'
    status = models.CharField(max_length=30, default='LOCKED_FOR_JOB')
    
    class Meta:
        db_table = 'professional_time_slots'
        unique_together = ('professional', 'date', 'start_time')
        constraints = [
            models.CheckConstraint(
                condition=models.Q(end_time__gt=models.F('start_time')),
                name='slot_end_after_start',
            ),
        ]

    def clean(self):
        from django.core.exceptions import ValidationError
        if self.end_time <= self.start_time:
            raise ValidationError("end_time must be after start_time.")
        overlap = ProfessionalTimeSlot.objects.filter(
            professional=self.professional,
            date=self.date,
            start_time__lt=self.end_time,
            end_time__gt=self.start_time,
        ).exclude(pk=self.pk)
        if overlap.exists():
            raise ValidationError("Time slot overlaps an existing booking or block.")

    @classmethod
    def lock_slot(cls, professional, date, start_time, end_time, booking=None, slot_status='LOCKED_FOR_JOB'):
        from django.db import transaction
        from django.core.exceptions import ValidationError
        if end_time <= start_time:
            raise ValidationError("end_time must be after start_time.")
        with transaction.atomic():
            conflict = cls.objects.select_for_update().filter(
                professional=professional,
                date=date,
                start_time__lt=end_time,
                end_time__gt=start_time,
            ).exists()
            if conflict:
                raise ValidationError("Selected professional is already booked for an overlapping time slot.")
            return cls.objects.create(
                professional=professional,
                booking=booking,
                date=date,
                start_time=start_time,
                end_time=end_time,
                status=slot_status,
            )

class BookingSlot(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    service = models.ForeignKey(Service, on_delete=models.CASCADE)
    city = models.ForeignKey(City, on_delete=models.CASCADE)
    zone = models.ForeignKey(Zone, on_delete=models.CASCADE)
    
    date = models.DateField()
    start_time = models.TimeField()
    end_time = models.TimeField()
    
    capacity = models.IntegerField(default=10)
    available_capacity = models.IntegerField(default=10)
    reserved_capacity = models.IntegerField(default=0)
    status = models.CharField(max_length=20, default='OPEN')

class RecurringBooking(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    service = models.ForeignKey(Service, on_delete=models.CASCADE)
    
    frequency = models.CharField(max_length=20) # WEEKLY, BIWEEKLY, MONTHLY
    day_of_week = models.IntegerField()
    time = models.TimeField()
    duration_minutes = models.IntegerField()
    
    start_date = models.DateField()
    end_date = models.DateField()
    timezone = models.CharField(max_length=50, default='UTC')
    
    status = models.CharField(max_length=20, default='ACTIVE')
    next_booking_at = models.DateTimeField(null=True, blank=True)

class RecurringBookingInstance(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    recurring_booking = models.ForeignKey(RecurringBooking, on_delete=models.CASCADE)
    booking_id = models.UUIDField(null=True, blank=True) # Ref to actual Booking
    scheduled_at = models.DateTimeField()
    status = models.CharField(max_length=20, default='SCHEDULED')
