import logging
import secrets
import string
from decimal import Decimal, ROUND_HALF_UP
from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.utils import timezone
from rest_framework import generics, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.admin_core.models import CouponUsage
from apps.locations.models import Address, City
from apps.pricing.services import (
    calculate_order_totals,
    resolve_addon_price,
    resolve_service_unit_price,
    round_inr,
)
from apps.professionals.models import ProfessionalProfile
from apps.services.models import Service, ServiceAddon, ServiceQuestion, ServiceVariant
from apps.users.permissions import DISPATCH_ADMIN_ROLES, has_role
from .models import Booking, BookingAnswer, BookingAssignment, BookingItem, BookingStatusHistory
from .permissions import IsBookingParticipantOrAdmin
from .serializers import (
    BookingCreateSerializer,
    BookingProfessionalSerializer,
    BookingSerializer,
    BookingStatusUpdateSerializer,
)

logger = logging.getLogger(__name__)

# Valid transitions per actor role category: 'CUSTOMER', 'PROFESSIONAL', 'ADMIN'
ALLOWED_TRANSITIONS = {
    ('PENDING_PAYMENT', 'CANCELLED'): ('CUSTOMER', 'ADMIN'),
    ('CONFIRMED', 'SEARCHING'): ('ADMIN',),
    ('CONFIRMED', 'ASSIGNED'): ('ADMIN',),
    ('CONFIRMED', 'CANCELLED'): ('CUSTOMER', 'ADMIN'),
    ('SEARCHING', 'ASSIGNED'): ('ADMIN',),
    ('SEARCHING', 'CANCELLED'): ('CUSTOMER', 'ADMIN'),
    ('SEARCHING', 'TIMEOUT'): ('ADMIN',),
    ('ASSIGNED', 'ACCEPTED'): ('PROFESSIONAL', 'ADMIN'),
    ('ASSIGNED', 'REJECTED'): ('PROFESSIONAL', 'ADMIN'),
    ('ASSIGNED', 'TIMEOUT'): ('PROFESSIONAL', 'ADMIN'),
    ('ASSIGNED', 'CANCELLED'): ('CUSTOMER', 'PROFESSIONAL', 'ADMIN'),
    ('ASSIGNED', 'ASSIGNED'): ('ADMIN',),
    ('ACCEPTED', 'ON_THE_WAY'): ('PROFESSIONAL', 'ADMIN'),
    ('ACCEPTED', 'CANCELLED'): ('CUSTOMER', 'ADMIN'),
    ('ON_THE_WAY', 'ARRIVED'): ('PROFESSIONAL', 'ADMIN'),
    ('ON_THE_WAY', 'CANCELLED'): ('CUSTOMER', 'ADMIN'),
    ('ARRIVED', 'IN_PROGRESS'): ('PROFESSIONAL', 'ADMIN'),
    ('ARRIVED', 'NO_SHOW'): ('PROFESSIONAL', 'ADMIN'),
    ('ARRIVED', 'CANCELLED'): ('ADMIN',),
    ('IN_PROGRESS', 'PAUSED'): ('PROFESSIONAL', 'ADMIN'),
    ('PAUSED', 'IN_PROGRESS'): ('PROFESSIONAL', 'ADMIN'),
    ('IN_PROGRESS', 'COMPLETED'): ('PROFESSIONAL', 'ADMIN'),
}


def generate_booking_reference():
    alphabet = string.ascii_uppercase + string.digits
    return 'YZ' + ''.join(secrets.choice(alphabet) for _ in range(8))


def _release_professional(pro_profile):
    if pro_profile and pro_profile.current_status == 'BUSY':
        pro_profile.current_status = 'ONLINE' if pro_profile.is_online else 'OFFLINE'
        pro_profile.save(update_fields=['current_status', 'updated_at'])


def _safe_dispatch_booking(booking_id):
    try:
        from .tasks import dispatch_booking_to_professionals
        dispatch_booking_to_professionals.delay(str(booking_id))
    except Exception as exc:
        logger.warning(f"Celery dispatch unavailable for booking {booking_id}: {exc}")


class BookingListCreateView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        base_qs = Booking.objects.select_related(
            'customer', 'service', 'assigned_professional', 'assigned_professional__user', 'address'
        ).prefetch_related('items', 'answers', 'status_history')

        if has_role(request.user, DISPATCH_ADMIN_ROLES):
            bookings = base_qs.all().order_by('-created_at')
            serializer_cls = BookingSerializer
        elif has_role(request.user, ('PROFESSIONAL', 'PARTNER')):
            bookings = base_qs.filter(assigned_professional__user=request.user).order_by('-created_at')
            serializer_cls = BookingProfessionalSerializer
        else:
            bookings = base_qs.filter(customer=request.user).order_by('-created_at')
            serializer_cls = BookingSerializer

        serializer = serializer_cls(bookings, many=True)
        return Response({"success": True, "data": serializer.data})

    def post(self, request):
        serializer = BookingCreateSerializer(data=request.data)
        if not serializer.is_valid():
            return Response({"success": False, "error": serializer.errors}, status=status.HTTP_400_BAD_REQUEST)

        data = serializer.validated_data
        try:
            address = Address.objects.get(id=data['address_id'], user=request.user)
        except Address.DoesNotExist:
            return Response(
                {"success": False, "error": "Address not found or does not belong to user."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            service = Service.objects.get(id=data['service_id'], status='ACTIVE')
        except Service.DoesNotExist:
            return Response({"success": False, "error": "Service not found."}, status=status.HTTP_400_BAD_REQUEST)

        city_obj = City.objects.filter(name__iexact=address.city).first() if address.city else None
        if not city_obj and address.area and address.area.zone:
            city_obj = address.area.zone.city

        base_price = resolve_service_unit_price(service, city=city_obj)
        items_data = data.get('items', [])
        addons_data = data.get('addons', [])

        def _is_uuid(val):
            import uuid
            try:
                uuid.UUID(str(val))
                return True
            except (ValueError, TypeError):
                return False

        computed_items = []
        items_subtotal = Decimal('0')
        if items_data:
            for itm in items_data:
                v_id = itm.get('variant_id')
                a_id = itm.get('addon_id')
                itm_srv_id = itm.get('service_id') or itm.get('id')
                try:
                    qty = int(itm.get('quantity', 1))
                except (TypeError, ValueError):
                    return Response({"success": False, "error": "Invalid item quantity."}, status=status.HTTP_400_BAD_REQUEST)
                if qty < 1:
                    return Response({"success": False, "error": "Quantity must be at least 1."}, status=status.HTTP_400_BAD_REQUEST)

                target_service = service
                if itm_srv_id and _is_uuid(itm_srv_id) and str(itm_srv_id) != str(service.id):
                    extra_srv = Service.objects.filter(id=itm_srv_id, status='ACTIVE').first()
                    if extra_srv:
                        target_service = extra_srv
                variant = ServiceVariant.objects.filter(id=v_id, service=target_service).first() if (v_id and _is_uuid(v_id)) else None
                addon = ServiceAddon.objects.filter(id=a_id, service=target_service).first() if (a_id and _is_uuid(a_id)) else None
                unit_price = resolve_addon_price(addon, city=city_obj) if addon else resolve_service_unit_price(target_service, variant=variant, city=city_obj)
                line_total = unit_price * qty
                items_subtotal += line_total
                computed_items.append((variant, addon, qty, round_inr(line_total)))
        else:
            items_subtotal = base_price

        addons_price = Decimal('0')
        for addon_id in addons_data:
            if not _is_uuid(addon_id):
                return Response({"success": False, "error": f"Invalid addon_id: {addon_id}"}, status=status.HTTP_400_BAD_REQUEST)
            addon_obj = ServiceAddon.objects.filter(id=addon_id, service=service).first()
            if not addon_obj:
                return Response({"success": False, "error": f"Invalid addon_id: {addon_id}"}, status=status.HTTP_400_BAD_REQUEST)
            addons_price += resolve_addon_price(addon_obj, city=city_obj)

        total_before_discounts = items_subtotal + addons_price
        item_count = max(1, len(computed_items) + len(addons_data))

        try:
            totals = calculate_order_totals(
                user=request.user,
                items_subtotal=total_before_discounts,
                item_count=item_count,
                coupon_code=data.get('coupon_code'),
                service=service,
                city=city_obj,
            )
        except ValueError as e:
            return Response({"success": False, "error": str(e)}, status=status.HTTP_400_BAD_REQUEST)

        with transaction.atomic():
            booking = Booking.objects.create(
                booking_reference=generate_booking_reference(),
                customer=request.user,
                service=service,
                address=address,
                is_instant=data.get('is_instant', False),
                is_verified_session=data.get('is_verified_session', False),
                scheduled_date=data.get('scheduled_date'),
                scheduled_time=data.get('scheduled_time'),
                start_otp=f"{1000 + secrets.randbelow(9000)}",
                end_otp=f"{1000 + secrets.randbelow(9000)}",
                base_price=round_inr(items_subtotal),
                addons_price=round_inr(addons_price),
                taxes=totals['taxes'],
                discount=totals['discount'],
                platform_fee=totals['platform_fee'],
                total_amount=totals['total_amount'],
                status='PENDING_PAYMENT',
            )

            for variant, addon, qty, line_total in computed_items:
                BookingItem.objects.create(
                    booking=booking,
                    variant=variant,
                    addon=addon,
                    quantity=qty,
                    price_at_booking=line_total,
                )

            if totals.get('coupon'):
                CouponUsage.objects.create(
                    coupon=totals['coupon'],
                    user=request.user,
                    booking_reference=booking.booking_reference,
                    discount_applied=totals.get('coupon_discount', totals.get('discount', 0)),
                )

            for ans in data.get('answers', []):
                q_id = ans.get('question_id')
                q = ServiceQuestion.objects.filter(id=q_id, service=service).first() if (q_id and _is_uuid(q_id)) else None
                if q:
                    BookingAnswer.objects.create(
                        booking=booking,
                        question=q,
                        answer_text=ans.get('answer_text', ''),
                    )

            BookingStatusHistory.objects.create(
                booking=booking,
                old_status='NONE',
                new_status='PENDING_PAYMENT',
                changed_by=request.user,
            )

            return Response({"success": True, "data": BookingSerializer(booking).data}, status=status.HTTP_201_CREATED)


class BookingDetailView(generics.RetrieveUpdateAPIView):
    permission_classes = [IsAuthenticated, IsBookingParticipantOrAdmin]
    queryset = Booking.objects.select_related(
        'customer', 'service', 'assigned_professional', 'assigned_professional__user', 'address'
    ).prefetch_related('items', 'answers', 'status_history').all()
    lookup_field = 'id'

    def get_serializer_class(self):
        obj = self.get_object()
        if (
            not has_role(self.request.user, DISPATCH_ADMIN_ROLES)
            and obj.customer_id != self.request.user.id
            and obj.assigned_professional
            and obj.assigned_professional.user_id == self.request.user.id
        ):
            return BookingProfessionalSerializer
        return BookingSerializer

    def partial_update(self, request, *args, **kwargs):
        booking = self.get_object()
        meta = dict(booking.metadata or {})
        if 'extra_items' in request.data or 'extra_work_requested' in request.data:
            meta['extra_work_requested'] = bool(request.data.get('extra_work_requested', True))
            meta['extra_items'] = request.data.get('extra_items', [])
            if 'custom_description' in request.data:
                meta['extra_work_notes'] = request.data.get('custom_description')
        if 'notes' in request.data:
            meta['notes'] = request.data.get('notes')
        booking.metadata = meta
        booking.save(update_fields=['metadata', 'updated_at'])
        serializer = self.get_serializer(booking)
        return Response({"success": True, "data": serializer.data})


class BookingStatusUpdateView(APIView):
    permission_classes = [IsAuthenticated]

    def _actor_role(self, user, booking):
        if has_role(user, DISPATCH_ADMIN_ROLES):
            return 'ADMIN'
        if booking.assigned_professional and booking.assigned_professional.user_id == user.id:
            return 'PROFESSIONAL'
        if booking.customer_id == user.id:
            return 'CUSTOMER'
        return None

    def patch(self, request, id):
        with transaction.atomic():
            try:
                booking = Booking.objects.select_for_update().select_related(
                    'assigned_professional', 'assigned_professional__user'
                ).get(id=id)
            except Booking.DoesNotExist:
                return Response({"success": False, "error": "Booking not found."}, status=status.HTTP_404_NOT_FOUND)

            permission = IsBookingParticipantOrAdmin()
            if not permission.has_object_permission(request, self, booking):
                return Response(
                    {"success": False, "error": "You do not have permission to modify this booking."},
                    status=status.HTTP_403_FORBIDDEN,
                )

            serializer = BookingStatusUpdateSerializer(data=request.data)
            if not serializer.is_valid():
                return Response({"success": False, "error": serializer.errors}, status=status.HTTP_400_BAD_REQUEST)

            new_status = serializer.validated_data['new_status']
            old_status = booking.status
            actor = self._actor_role(request.user, booking)

            allowed_actors = ALLOWED_TRANSITIONS.get((old_status, new_status))
            if not allowed_actors or actor not in allowed_actors:
                return Response(
                    {"success": False, "error": f"Transition from {old_status} to {new_status} not allowed for {actor}."},
                    status=status.HTTP_403_FORBIDDEN if allowed_actors else status.HTTP_400_BAD_REQUEST,
                )

            # Partner declining/timing out on ASSIGNED offer -> release pro & return booking to SEARCHING
            if actor in ('PROFESSIONAL', 'ADMIN') and new_status in ('REJECTED', 'CANCELLED', 'TIMEOUT') and old_status == 'ASSIGNED':
                if booking.assigned_professional:
                    assign_status = 'TIMEOUT' if new_status == 'TIMEOUT' else 'REJECTED'
                    BookingAssignment.objects.filter(booking=booking, professional=booking.assigned_professional).update(status=assign_status)
                    _release_professional(booking.assigned_professional)
                    booking.assigned_professional = None
                new_status = 'SEARCHING'

            # Manual Admin/Dispatcher assignment
            elif new_status == 'ASSIGNED' and request.data.get('professional_id'):
                if actor != 'ADMIN':
                    return Response(
                        {"success": False, "error": "Only dispatchers or admins can manually assign professionals."},
                        status=status.HTTP_403_FORBIDDEN,
                    )
                pro_id = request.data.get('professional_id')
                import uuid as uuid_lib
                try:
                    uuid_lib.UUID(str(pro_id))
                    target_pro = ProfessionalProfile.objects.select_for_update().get(id=pro_id)
                except (ProfessionalProfile.DoesNotExist, ValueError, TypeError):
                    return Response({"success": False, "error": "Selected professional not found."}, status=status.HTTP_404_NOT_FOUND)

                if target_pro.kyc_status not in ('APPROVED', 'ACTIVE'):
                    return Response(
                        {"success": False, "error": "Cannot assign an unverified professional."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                if booking.assigned_professional and booking.assigned_professional_id != target_pro.id:
                    _release_professional(booking.assigned_professional)

                booking.assigned_professional = target_pro
                target_pro.current_status = 'BUSY'
                target_pro.save(update_fields=['current_status', 'updated_at'])
                BookingAssignment.objects.update_or_create(
                    booking=booking,
                    professional=target_pro,
                    defaults={'status': 'PENDING'},
                )

            elif new_status == 'ACCEPTED' and booking.assigned_professional:
                BookingAssignment.objects.filter(
                    booking=booking, professional=booking.assigned_professional
                ).update(status='ACCEPTED')

            elif new_status in ('CANCELLED', 'NO_SHOW'):
                if new_status == 'CANCELLED':
                    booking.cancellation_reason = serializer.validated_data.get('reason', '')
                    from apps.payments.models import Payment, Refund
                    captured_payment = Payment.objects.filter(booking=booking, status='CAPTURED').order_by('-created_at').first()
                    if captured_payment and not Refund.objects.filter(payment=captured_payment).exists():
                        Refund.objects.create(
                            payment=captured_payment,
                            amount=captured_payment.amount,
                            status='PENDING',
                            reason=booking.cancellation_reason or 'Customer booking cancellation',
                        )
                if booking.assigned_professional:
                    _release_professional(booking.assigned_professional)

            elif new_status == 'IN_PROGRESS' and old_status == 'ARRIVED':
                attempts_key = f"booking_start_otp_attempts_{booking.id}"
                attempts = cache.get(attempts_key, 0)
                if attempts >= 5:
                    return Response({"success": False, "error": "Too many invalid Start OTP attempts."}, status=status.HTTP_429_TOO_MANY_REQUESTS)
                provided_otp = str(request.data.get('start_otp', '')).strip()
                if not provided_otp or not booking.start_otp or not secrets.compare_digest(provided_otp, str(booking.start_otp)):
                    cache.set(attempts_key, attempts + 1, timeout=1800)
                    return Response({"success": False, "error": "Invalid or missing Start OTP."}, status=status.HTTP_400_BAD_REQUEST)
                cache.delete(attempts_key)
                before_photo = request.data.get('before_service_photo') or request.data.get('before_photo')
                if before_photo:
                    booking.metadata = booking.metadata or {}
                    booking.metadata['before_service_photo'] = before_photo

            elif new_status == 'COMPLETED' and old_status == 'IN_PROGRESS':
                attempts_key = f"booking_end_otp_attempts_{booking.id}"
                attempts = cache.get(attempts_key, 0)
                if attempts >= 5:
                    return Response({"success": False, "error": "Too many invalid End OTP attempts."}, status=status.HTTP_429_TOO_MANY_REQUESTS)
                provided_otp = str(request.data.get('end_otp', '')).strip()
                if not provided_otp or not booking.end_otp or not secrets.compare_digest(provided_otp, str(booking.end_otp)):
                    cache.set(attempts_key, attempts + 1, timeout=1800)
                    return Response({"success": False, "error": "Invalid or missing End OTP."}, status=status.HTTP_400_BAD_REQUEST)
                cache.delete(attempts_key)

                after_photo = request.data.get('after_service_photo') or request.data.get('after_photo')
                if not after_photo and actor != 'ADMIN':
                    return Response(
                        {"success": False, "error": "Mandatory completion photo proof required before closing booking."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                if after_photo:
                    booking.metadata = booking.metadata or {}
                    booking.metadata['after_service_photo'] = after_photo

                from apps.payments.models import EscrowLedger, Wallet, WalletTransaction
                from apps.finance.models import Invoice, ProfessionalEarning
                from apps.admin_core.models import SystemSetting
                escrow = EscrowLedger.objects.select_for_update().filter(booking=booking, status='HELD').first()
                comm_setting = SystemSetting.objects.filter(key='commission_rate').first()
                try:
                    commission_pct = Decimal(str(comm_setting.value)) if comm_setting else Decimal(str(getattr(settings, 'PLATFORM_COMMISSION_PERCENT', '20')))
                except Exception:
                    commission_pct = Decimal('20')
                net_ratio = (Decimal('100') - commission_pct) / Decimal('100')

                if booking.assigned_professional:
                    gross_amt = int(escrow.amount_held if escrow else booking.total_amount)
                    payout_amount = int((Decimal(gross_amt) * net_ratio).quantize(Decimal('1'), rounding=ROUND_HALF_UP))
                    commission_amt = max(0, gross_amt - payout_amount)

                    if escrow:
                        escrow.status = 'RELEASED'
                        escrow.save(update_fields=['status', 'updated_at'])

                        wallet, _ = Wallet.objects.select_for_update().get_or_create(professional=booking.assigned_professional)
                        wallet.balance += payout_amount
                        wallet.save(update_fields=['balance', 'updated_at'])
                        WalletTransaction.objects.create(
                            wallet=wallet,
                            transaction_type='CREDIT',
                            amount=payout_amount,
                            reference_id=str(booking.id),
                            description=f"Job Completion Payout for {booking.booking_reference}",
                        )

                    ProfessionalEarning.objects.get_or_create(
                        professional=booking.assigned_professional,
                        booking=booking,
                        defaults={
                            'gross_amount': gross_amt,
                            'platform_commission': commission_amt,
                            'tax_deduction': 0,
                            'net_amount': payout_amount,
                            'status': 'CREDITED' if escrow else 'CASH_SETTLED',
                        },
                    )

                Invoice.objects.get_or_create(
                    booking=booking,
                    defaults={
                        'invoice_number': f"INV-{booking.booking_reference}",
                        'user': booking.customer,
                        'professional': booking.assigned_professional,
                        'subtotal': booking.base_price,
                        'discount': booking.discount,
                        'tax': booking.taxes,
                        'platform_fee': booking.platform_fee,
                        'additional_charges': booking.addons_price,
                        'total': booking.total_amount,
                        'status': 'ISSUED',
                    },
                )

                if booking.assigned_professional:
                    pro = booking.assigned_professional
                    pro.total_jobs_completed += 1
                    pro.current_status = 'ONLINE' if pro.is_online else 'OFFLINE'
                    pro.save(update_fields=['total_jobs_completed', 'current_status', 'updated_at'])

            booking.status = new_status
            booking.save()

            BookingStatusHistory.objects.create(
                booking=booking,
                old_status=old_status,
                new_status=new_status,
                changed_by=request.user,
                reason=serializer.validated_data.get('reason', ''),
            )

            # Re-dispatch safely after commit if returned to SEARCHING
            if new_status == 'SEARCHING':
                b_id = str(booking.id)
                transaction.on_commit(lambda: _safe_dispatch_booking(b_id))

        # Broadcast live status update outside transaction
        try:
            from asgiref.sync import async_to_sync
            from channels.layers import get_channel_layer
            channel_layer = get_channel_layer()
            if channel_layer:
                async_to_sync(channel_layer.group_send)(
                    f'tracking_{booking.id}',
                    {'type': 'status_update', 'status': new_status},
                )
        except Exception as e:
            logger.warning(f"WebSocket status broadcast skipped: {e}")

        resp_serializer = BookingProfessionalSerializer(booking) if actor == 'PROFESSIONAL' else BookingSerializer(booking)
        return Response({"success": True, "data": resp_serializer.data})
