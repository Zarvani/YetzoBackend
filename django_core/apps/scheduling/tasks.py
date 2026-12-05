import calendar
import datetime
import logging
import secrets
import uuid
from celery import shared_task
from django.db import transaction
from django.utils import timezone

logger = logging.getLogger(__name__)


def _advance_schedule_date(current_date, frequency):
    if frequency == 'BIWEEKLY':
        return current_date + datetime.timedelta(days=14)
    if frequency == 'MONTHLY':
        month = current_date.month % 12 + 1
        year = current_date.year + (1 if current_date.month == 12 else 0)
        day = min(current_date.day, calendar.monthrange(year, month)[1])
        return datetime.date(year, month, day)
    return current_date + datetime.timedelta(days=7)


@shared_task
def generate_due_recurring_bookings():
    """
    Materialize due RecurringBooking schedules into Booking + RecurringBookingInstance rows.
    """
    from .models import RecurringBooking, RecurringBookingInstance
    from apps.bookings.models import Booking
    from apps.locations.models import Address
    from apps.pricing.services import calculate_order_totals

    now = timezone.now()
    created_count = 0

    due_plans = RecurringBooking.objects.select_related('user', 'service').filter(
        status='ACTIVE',
        next_booking_at__isnull=False,
        next_booking_at__lte=now,
    )

    for plan in due_plans:
        with transaction.atomic():
            locked = RecurringBooking.objects.select_for_update().filter(id=plan.id, status='ACTIVE').first()
            if not locked or not locked.next_booking_at or locked.next_booking_at > now:
                continue

            if locked.next_booking_at.date() > locked.end_date:
                locked.status = 'COMPLETED'
                locked.save(update_fields=['status'])
                continue

            address = Address.objects.filter(user=locked.user).order_by('-created_at').first()
            if not address:
                logger.warning(f"Skipping RecurringBooking {locked.id}: customer has no saved address.")
                continue

            totals = calculate_order_totals(
                user=locked.user,
                items_subtotal=locked.service.starting_price,
                item_count=1,
            )
            booking_ref = f"YZR-{uuid.uuid4().hex[:8].upper()}"
            booking = Booking.objects.create(
                booking_reference=booking_ref,
                customer=locked.user,
                service=locked.service,
                address=address,
                is_instant=False,
                scheduled_date=locked.next_booking_at.date(),
                scheduled_time=locked.time,
                start_otp=f"{1000 + secrets.randbelow(9000)}",
                end_otp=f"{1000 + secrets.randbelow(9000)}",
                status='PENDING_PAYMENT',
                base_price=totals['subtotal'],
                discount=totals['discount'],
                taxes=totals['taxes'],
                platform_fee=totals['platform_fee'],
                total_amount=totals['total_amount'],
                metadata={'recurring_booking_id': str(locked.id), 'duration_minutes': locked.duration_minutes},
            )
            RecurringBookingInstance.objects.create(
                recurring_booking=locked,
                booking_id=booking.id,
                scheduled_at=locked.next_booking_at,
                status='GENERATED',
            )

            next_date = _advance_schedule_date(locked.next_booking_at.date(), locked.frequency)
            if next_date > locked.end_date:
                locked.status = 'COMPLETED'
                locked.next_booking_at = None
            else:
                locked.next_booking_at = timezone.make_aware(
                    datetime.datetime.combine(next_date, locked.time),
                    timezone.get_current_timezone(),
                )
            locked.save(update_fields=['status', 'next_booking_at'])
            created_count += 1

    return created_count
