import secrets
import string
from decimal import Decimal
from django.db import transaction
from django.utils import timezone
from rest_framework import viewsets, permissions, status
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.bookings.models import Booking, BookingItem, BookingStatusHistory
from apps.bookings.serializers import BookingSerializer
from apps.locations.models import Address
from apps.pricing.services import calculate_order_totals, resolve_service_unit_price, round_inr
from .models import Cart, CartItem
from .serializers import CartSerializer, CartItemSerializer


def generate_booking_reference():
    alphabet = string.ascii_uppercase + string.digits
    return 'YZ' + ''.join(secrets.choice(alphabet) for _ in range(8))


def recalculate_cart(cart):
    """Recalculates cart totals using the centralized pricing service."""
    items = list(cart.items.select_related('service', 'variant').all())
    subtotal = sum((Decimal(item.total_price) for item in items), Decimal('0'))
    first_service = items[0].service if items else None

    totals = calculate_order_totals(
        user=cart.user,
        items_subtotal=subtotal,
        item_count=len(items),
        service=first_service,
    )

    cart.subtotal = totals['subtotal']
    cart.discount = totals['discount']
    cart.tax = totals['taxes']
    cart.service_fee = totals['platform_fee']
    cart.total = totals['total_amount']
    cart.save(update_fields=['subtotal', 'discount', 'tax', 'service_fee', 'total', 'updated_at'])
    return cart


class CartViewSet(viewsets.ModelViewSet):
    serializer_class = CartSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        return Cart.objects.filter(user=self.request.user).prefetch_related('items', 'items__service', 'items__variant')

    def create(self, request, *args, **kwargs):
        cart, _ = Cart.objects.get_or_create(user=request.user)
        recalculate_cart(cart)
        return Response(self.get_serializer(cart).data, status=status.HTTP_200_OK)

    def perform_create(self, serializer):
        serializer.save(user=self.request.user)

    @action(detail=False, methods=['get'])
    def my_cart(self, request):
        cart, _ = Cart.objects.get_or_create(user=request.user)
        recalculate_cart(cart)
        serializer = self.get_serializer(cart)
        return Response(serializer.data)

    @action(detail=False, methods=['post'])
    def checkout(self, request):
        """
        Creates a PENDING_PAYMENT Booking from the active Cart items.
        Payment capture via Razorpay webhook transitions the booking to CONFIRMED/SEARCHING.
        """
        import uuid as uuid_lib
        from datetime import date as date_cls, time as time_cls
        from apps.locations.models import City

        address_id = request.data.get('address_id')
        if not address_id:
            return Response({"success": False, "error": "address_id is required."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            uuid_lib.UUID(str(address_id))
        except (ValueError, TypeError):
            return Response({"success": False, "error": "Invalid address_id format."}, status=status.HTTP_400_BAD_REQUEST)

        try:
            address = Address.objects.get(id=address_id, user=request.user)
        except Address.DoesNotExist:
            return Response({"success": False, "error": "Address not found or unauthorized."}, status=status.HTTP_404_NOT_FOUND)

        city_obj = City.objects.filter(name__iexact=address.city).first() if address.city else None
        if not city_obj and getattr(address, 'area', None) and getattr(address.area, 'zone', None):
            city_obj = address.area.zone.city

        with transaction.atomic():
            cart, _ = Cart.objects.select_for_update().get_or_create(user=request.user)
            items = list(cart.items.select_related('service', 'variant').all())
            if not items:
                return Response({"success": False, "error": "Cart is empty."}, status=status.HTTP_400_BAD_REQUEST)

            # Recompute item unit prices authoritatively before creating booking
            for item in items:
                unit_price = round_inr(resolve_service_unit_price(item.service, variant=item.variant, city=city_obj))
                total_price = unit_price * max(1, item.quantity)
                if item.unit_price != unit_price or item.total_price != total_price:
                    item.unit_price = unit_price
                    item.total_price = total_price
                    item.save(update_fields=['unit_price', 'total_price'])

            recalculate_cart(cart)

            first_service = items[0].service
            is_instant = bool(request.data.get('is_instant', False))
            is_verified_session = bool(request.data.get('is_verified_session', False))
            coupon_code = request.data.get('coupon_code')

            try:
                totals = calculate_order_totals(
                    user=request.user,
                    items_subtotal=Decimal(cart.subtotal),
                    item_count=len(items),
                    coupon_code=coupon_code,
                    service=first_service,
                    city=city_obj,
                )
            except ValueError as e:
                return Response({"success": False, "error": str(e)}, status=status.HTTP_400_BAD_REQUEST)

            scheduled_date = request.data.get('scheduled_date')
            scheduled_time = request.data.get('scheduled_time')
            if is_instant:
                now_local = timezone.localtime()
                scheduled_date = now_local.date()
                scheduled_time = now_local.time()
            else:
                if scheduled_date and isinstance(scheduled_date, str):
                    try:
                        scheduled_date = date_cls.fromisoformat(scheduled_date[:10])
                    except ValueError:
                        return Response({"success": False, "error": "Invalid scheduled_date (expected YYYY-MM-DD)."}, status=status.HTTP_400_BAD_REQUEST)
                if scheduled_time and isinstance(scheduled_time, str):
                    try:
                        time_part = scheduled_time.split('T')[-1].split('.')[0].rstrip('Z')
                        scheduled_time = time_cls.fromisoformat(time_part)
                    except ValueError:
                        return Response({"success": False, "error": "Invalid scheduled_time (expected HH:MM:SS)."}, status=status.HTTP_400_BAD_REQUEST)

            cart_service_snapshots = [
                {
                    'service_id': str(it.service_id),
                    'service_name': it.service.name,
                    'variant_id': str(it.variant_id) if it.variant_id else None,
                    'quantity': it.quantity,
                    'total_price': it.total_price,
                }
                for it in items
            ]

            booking = Booking.objects.create(
                booking_reference=generate_booking_reference(),
                customer=request.user,
                service=first_service,
                address=address,
                is_instant=is_instant,
                is_verified_session=is_verified_session,
                scheduled_date=scheduled_date,
                scheduled_time=scheduled_time,
                start_otp=f"{1000 + secrets.randbelow(9000)}",
                end_otp=f"{1000 + secrets.randbelow(9000)}",
                base_price=totals['subtotal'],
                discount=totals['discount'],
                taxes=totals['taxes'],
                platform_fee=totals['platform_fee'],
                total_amount=totals['total_amount'],
                metadata={'cart_items': cart_service_snapshots},
                status='PENDING_PAYMENT',
            )

            for item in items:
                BookingItem.objects.create(
                    booking=booking,
                    variant=item.variant,
                    quantity=item.quantity,
                    price_at_booking=item.total_price,
                )

            if totals.get('coupon'):
                from apps.admin_core.models import CouponUsage
                CouponUsage.objects.create(
                    coupon=totals['coupon'],
                    user=request.user,
                    booking_reference=booking.booking_reference,
                    discount_applied=totals.get('coupon_discount', totals.get('discount', 0)),
                )

            BookingStatusHistory.objects.create(
                booking=booking,
                old_status='NONE',
                new_status='PENDING_PAYMENT',
                changed_by=request.user,
                reason="Created via Cart Checkout with Multi-Chore Stacking",
            )

            cart.items.all().delete()
            recalculate_cart(cart)

            return Response(
                {"success": True, "data": BookingSerializer(booking).data},
                status=status.HTTP_201_CREATED,
            )


class CartItemViewSet(viewsets.ModelViewSet):
    serializer_class = CartItemSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        return CartItem.objects.filter(cart__user=self.request.user).select_related('service', 'variant')

    def perform_create(self, serializer):
        cart, _ = Cart.objects.get_or_create(user=self.request.user)
        service = serializer.validated_data.get('service')
        variant = serializer.validated_data.get('variant')
        qty = max(1, int(serializer.validated_data.get('quantity', 1)))
        unit_price = round_inr(resolve_service_unit_price(service, variant=variant))
        total_price = unit_price * qty
        serializer.save(cart=cart, unit_price=unit_price, quantity=qty, total_price=total_price)
        recalculate_cart(cart)

    def perform_update(self, serializer):
        instance = serializer.instance
        qty = max(1, int(serializer.validated_data.get('quantity', instance.quantity)))
        service = serializer.validated_data.get('service', instance.service)
        variant = serializer.validated_data.get('variant', instance.variant)
        unit_price = round_inr(resolve_service_unit_price(service, variant=variant))
        total_price = unit_price * qty
        item = serializer.save(unit_price=unit_price, quantity=qty, total_price=total_price)
        recalculate_cart(item.cart)

    def perform_destroy(self, instance):
        cart = instance.cart
        instance.delete()
        recalculate_cart(cart)
