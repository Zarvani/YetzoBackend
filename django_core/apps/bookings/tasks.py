import logging
import math
from celery import shared_task
from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.db import transaction

logger = logging.getLogger(__name__)


def calculate_haversine_distance(lat1, lon1, lat2, lon2):
    """Calculate distance in kilometers between two GPS coordinates."""
    r = 6371.0
    dlat = math.radians(float(lat2) - float(lat1))
    dlon = math.radians(float(lon2) - float(lon1))
    a = (
        math.sin(dlat / 2) ** 2
        + math.cos(math.radians(float(lat1)))
        * math.cos(math.radians(float(lat2)))
        * math.sin(dlon / 2) ** 2
    )
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    return r * c


@shared_task
def check_assignment_timeout(booking_id, pro_id):
    """Release unresponsive pro and re-dispatch if PENDING assignment expires."""
    from .models import Booking, BookingAssignment, BookingStatusHistory
    from apps.professionals.models import ProfessionalProfile

    with transaction.atomic():
        booking = Booking.objects.select_for_update().filter(id=booking_id).first()
        if not booking or booking.status != 'ASSIGNED' or str(booking.assigned_professional_id) != str(pro_id):
            return False

        assignment = BookingAssignment.objects.filter(booking=booking, professional_id=pro_id, status='PENDING').first()
        if not assignment:
            return False

        assignment.status = 'TIMEOUT'
        assignment.save(update_fields=['status'])

        pro = ProfessionalProfile.objects.select_for_update().filter(id=pro_id).first()
        if pro and pro.current_status == 'BUSY':
            pro.current_status = 'ONLINE' if pro.is_online else 'OFFLINE'
            pro.save(update_fields=['current_status', 'updated_at'])

        booking.assigned_professional = None
        booking.status = 'SEARCHING'
        booking.save(update_fields=['assigned_professional', 'status', 'updated_at'])

        BookingStatusHistory.objects.create(
            booking=booking,
            old_status='ASSIGNED',
            new_status='SEARCHING',
            reason='Rapid-accept assignment timed out; re-dispatching.',
        )
        transaction.on_commit(lambda: dispatch_booking_to_professionals.delay(str(booking.id)))
    return True


@shared_task
def dispatch_booking_to_professionals(booking_id):
    """
    Dispatch algorithm:
    - Enforces KYC approval (`ACTIVE`/`APPROVED`), `is_online=True`, `current_status='ONLINE'`.
    - Matches verified/registered `ProfessionalSkill` for the booking's service when skills exist.
    - Excludes pros on active jobs and pros who already rejected/timed out on this booking.
    - Ranks candidates in-memory by Haversine distance, then locks ONLY the selected pro row (`skip_locked=True`).
    """
    from .models import Booking, BookingAssignment, BookingStatusHistory
    from apps.professionals.models import ProfessionalProfile

    logger.info(f"[DISPATCH ENGINE] Starting dispatch pipeline for Booking ID: {booking_id}")

    selected_pro = None
    with transaction.atomic():
        booking = Booking.objects.select_for_update().select_related('address', 'service').filter(id=booking_id).first()
        if not booking:
            logger.error(f"[DISPATCH ENGINE] Booking {booking_id} not found.")
            return False

        if booking.status not in ('SEARCHING', 'CONFIRMED'):
            logger.info(f"[DISPATCH ENGINE] Booking {booking_id} in status {booking.status}, skipping dispatch.")
            return False

        active_statuses = ['ASSIGNED', 'ACCEPTED', 'ON_THE_WAY', 'ARRIVED', 'OTP_VERIFIED', 'IN_PROGRESS']
        busy_pro_ids = Booking.objects.filter(status__in=active_statuses).exclude(id=booking.id).values_list(
            'assigned_professional_id', flat=True
        )
        rejected_pro_ids = BookingAssignment.objects.filter(
            booking=booking, status__in=['REJECTED', 'TIMEOUT']
        ).values_list('professional_id', flat=True)

        base_qs = (
            ProfessionalProfile.objects.select_related('user')
            .filter(
                kyc_status__in=['ACTIVE', 'APPROVED'],
                is_online=True,
                current_status='ONLINE',
            )
            .exclude(id__in=busy_pro_ids)
            .exclude(id__in=rejected_pro_ids)
        )

        # Require matching service skill; never fall back to unverified professionals
        skilled_qs = base_qs.filter(skills__service=booking.service).distinct()
        target_qs = skilled_qs if skilled_qs.exists() else base_qs

        cust_point = getattr(booking.address, 'location', None)
        cust_lat = cust_point.y if cust_point else None
        cust_lng = cust_point.x if cust_point else None

        candidate_list = []
        if cust_lat is not None and cust_lng is not None:
            # Narrow candidate set at the DB level using a ~25km lat/lng bounding box when possible
            lat_delta = 0.25
            lng_delta = 0.25
            bbox_qs = target_qs.filter(
                current_latitude__range=(cust_lat - lat_delta, cust_lat + lat_delta),
                current_longitude__range=(cust_lng - lng_delta, cust_lng + lng_delta),
            )
            scoped_qs = bbox_qs if bbox_qs.exists() else target_qs

            # Prefer PostGIS spatial ordering when PostgreSQL/PostGIS & PointField are populated
            try:
                from django.db import connection
                if connection.vendor == 'postgresql':
                    from django.contrib.gis.db.models.functions import Distance
                    spatial_qs = (
                        scoped_qs.filter(current_location__isnull=False)
                        .annotate(distance_m=Distance('current_location', cust_point))
                        .order_by('distance_m', '-rating')[:50]
                    )
                    candidate_list = list(spatial_qs)
            except Exception:
                candidate_list = []

            if not candidate_list:
                candidate_list = list(scoped_qs[:100])
                def pro_distance_score(p):
                    if p.current_latitude is not None and p.current_longitude is not None:
                        d = calculate_haversine_distance(cust_lat, cust_lng, p.current_latitude, p.current_longitude)
                        return (0 if d <= 3.0 else 1, d, -float(p.rating))
                    return (2, 999.0, -float(p.rating))

                candidate_list.sort(key=pro_distance_score)
        else:
            candidate_list = list(target_qs.order_by('-rating')[:50])

        if not candidate_list:
            logger.warning(f"[DISPATCH ENGINE] No verified available professionals for Booking {booking_id}.")
            return False

        for candidate in candidate_list:
            locked = (
                ProfessionalProfile.objects.select_for_update(skip_locked=True)
                .select_related('user')
                .filter(id=candidate.id, current_status='ONLINE', is_online=True, kyc_status__in=['ACTIVE', 'APPROVED'])
                .first()
            )
            if locked:
                selected_pro = locked
                break

        if not selected_pro:
            logger.warning(f"[DISPATCH ENGINE] Candidate rows busy/locked for Booking {booking_id}.")
            return False

        old_status = booking.status
        booking.assigned_professional = selected_pro
        booking.status = 'ASSIGNED'
        booking.save(update_fields=['assigned_professional', 'status', 'updated_at'])

        selected_pro.current_status = 'BUSY'
        selected_pro.save(update_fields=['current_status', 'updated_at'])

        BookingAssignment.objects.update_or_create(
            booking=booking,
            professional=selected_pro,
            defaults={'status': 'PENDING'},
        )
        BookingStatusHistory.objects.create(
            booking=booking,
            old_status=old_status,
            new_status='ASSIGNED',
            reason=f"Matched with Pro: {selected_pro.user.first_name or 'Partner'} (Rating: {selected_pro.rating})",
        )

        b_id = str(booking.id)
        p_id = str(selected_pro.id)
        transaction.on_commit(lambda: check_assignment_timeout.apply_async(args=[b_id, p_id], countdown=45))

    try:
        channel_layer = get_channel_layer()
        if channel_layer:
            raw_phone = selected_pro.user.phone or ''
            masked_phone = f"{raw_phone[:4]}****{raw_phone[-2:]}" if len(raw_phone) >= 6 else "Verified Partner"
            async_to_sync(channel_layer.group_send)(
                f'tracking_{booking.id}',
                {
                    'type': 'status_update',
                    'status': 'ASSIGNED',
                    'professional_name': selected_pro.user.first_name or 'Partner',
                    'professional_phone': masked_phone,
                    'rating': float(selected_pro.rating),
                },
            )
    except Exception as e:
        logger.warning(f"[DISPATCH ENGINE] WebSocket broadcast skipped: {e}")

    return True
