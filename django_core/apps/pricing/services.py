from decimal import Decimal, ROUND_HALF_UP
from django.db.models import F
from django.utils import timezone
from apps.pricing.models import ServicePricingRule, AddonPricing, TaxRule
from apps.admin_core.models import Coupon, CouponUsage, UserMembership


def round_inr(value: Decimal) -> int:
    """Round a Decimal INR amount to nearest integer rupee using standard half-up rounding."""
    return int(Decimal(value).quantize(Decimal('1'), rounding=ROUND_HALF_UP))


def resolve_service_unit_price(service, variant=None, city=None) -> Decimal:
    """Resolve authoritative unit price in INR from PricingRules / Variant / Service."""
    if variant is not None:
        if city is not None:
            v_rule = ServicePricingRule.objects.filter(service=service, variant=variant, city=city, is_active=True).first()
            if v_rule and v_rule.base_price is not None:
                return Decimal(v_rule.base_price)
        v_rule = ServicePricingRule.objects.filter(service=service, variant=variant, city__isnull=True, is_active=True).first()
        if v_rule and v_rule.base_price is not None:
            return Decimal(v_rule.base_price)

    variant_price = getattr(variant, 'price', None) if variant is not None else None
    if variant_price is not None:
        return Decimal(variant_price)

    rule = None
    if city is not None:
        rule = ServicePricingRule.objects.filter(service=service, variant__isnull=True, city=city, is_active=True).first()
    if rule is None:
        rule = ServicePricingRule.objects.filter(service=service, variant__isnull=True, city__isnull=True, is_active=True).first()
    if rule is not None and rule.base_price is not None:
        return Decimal(rule.base_price)

    if service is not None and service.starting_price is not None:
        return Decimal(service.starting_price)

    return Decimal('199')


def resolve_addon_price(addon, city=None) -> Decimal:
    """Resolve authoritative addon price in INR from AddonPricing / ServiceAddon."""
    if addon is None:
        return Decimal('0')
    rule = None
    if city is not None:
        rule = AddonPricing.objects.filter(addon=addon, city=city).first()
    if rule is None:
        rule = AddonPricing.objects.filter(addon=addon, city__isnull=True).first()
    if rule is not None and rule.price is not None:
        return Decimal(rule.price)
    addon_price = getattr(addon, 'price', None)
    if addon_price is not None:
        return Decimal(addon_price)
    return Decimal('0')


def validate_and_calculate_coupon(user, code, subtotal: Decimal, service=None, city=None):
    """
    Validate all coupon eligibility & limit rules and compute discount in INR.
    Returns (coupon, discount_decimal) or raises ValueError with a user-facing message.
    """
    now = timezone.now()
    try:
        coupon = Coupon.objects.get(code__iexact=code.strip(), is_active=True)
    except Coupon.DoesNotExist:
        raise ValueError("Invalid coupon code")

    if coupon.valid_from and coupon.valid_from > now:
        raise ValueError("Coupon is not yet active")
    if coupon.valid_until and coupon.valid_until < now:
        raise ValueError("Coupon has expired")
    if coupon.usage_limit is not None:
        total_used = CouponUsage.objects.filter(coupon=coupon).count()
        if total_used >= coupon.usage_limit:
            raise ValueError("Coupon usage limit reached")
    if user is not None and coupon.per_user_limit is not None:
        user_used = CouponUsage.objects.filter(coupon=coupon, user=user).count()
        if user_used >= coupon.per_user_limit:
            raise ValueError("You have already reached the usage limit for this coupon")
    if coupon.min_order_amount and subtotal < Decimal(coupon.min_order_amount):
        raise ValueError(f"Minimum order amount of ₹{coupon.min_order_amount} required for this coupon")
    if coupon.new_users_only and user is not None:
        if user.bookings.exclude(status__in=['CANCELLED', 'FAILED']).exists():
            raise ValueError("This coupon is valid for new users only")
    if coupon.specific_service_id and (service is None or service.id != coupon.specific_service_id):
        raise ValueError("Coupon is not valid for the selected service")
    if coupon.specific_city_id and (city is None or city.id != coupon.specific_city_id):
        raise ValueError("Coupon is not valid in this city")

    if coupon.discount_type == 'PERCENTAGE':
        discount = (subtotal * Decimal(coupon.discount_value)) / Decimal('100')
        if coupon.max_discount_amount:
            discount = min(discount, Decimal(coupon.max_discount_amount))
    else:
        discount = Decimal(coupon.discount_value)

    discount = min(subtotal, max(Decimal('0'), discount))
    return coupon, discount


def calculate_order_totals(user, items_subtotal: Decimal, item_count: int, coupon_code=None, service=None, city=None):
    """
    Single authoritative order total calculation used across Cart and Direct Booking.
    All returned monetary amounts are integer INR values.
    """
    subtotal = max(Decimal('0'), Decimal(items_subtotal))

    # 1. Multi-chore stacking bundle discount (10% when 2+ items stacked)
    chore_discount = (subtotal * Decimal('0.10')) if item_count >= 2 else Decimal('0')

    # 2. Active Membership discount (from MembershipPlan or 10% default)
    active_membership = None
    if user is not None:
        active_membership = UserMembership.objects.select_related('plan').filter(
            user=user, is_active=True, end_date__gte=timezone.now()
        ).first()
    is_member = bool(active_membership)
    member_pct = Decimal(str(getattr(getattr(active_membership, 'plan', None), 'discount_percentage', 10) or 10))
    membership_discount = ((subtotal - chore_discount) * (member_pct / Decimal('100'))) if is_member else Decimal('0')

    # 3. Optional Coupon discount
    coupon = None
    coupon_discount = Decimal('0')
    remaining = max(Decimal('0'), subtotal - chore_discount - membership_discount)
    if coupon_code:
        coupon, coupon_discount = validate_and_calculate_coupon(
            user=user, code=coupon_code, subtotal=remaining, service=service, city=city
        )

    total_discount = chore_discount + membership_discount + coupon_discount
    discounted_subtotal = max(Decimal('0'), subtotal - total_discount)

    # 4. Tax calculation via TaxRule or SystemSetting (fallback 18% GST)
    from apps.admin_core.models import SystemSetting
    tax_rule = TaxRule.objects.filter(is_active=True).first()
    if tax_rule:
        tax_rate = (Decimal(tax_rule.cgst_percent) + Decimal(tax_rule.sgst_percent)) / Decimal('100')
    else:
        gst_setting = SystemSetting.objects.filter(key='gst_rate').first()
        try:
            tax_rate = (Decimal(str(gst_setting.value)) / Decimal('100')) if gst_setting else Decimal('0.18')
        except Exception:
            tax_rate = Decimal('0.18')

    taxes = discounted_subtotal * tax_rate

    # 5. Platform fee via SystemSetting (fallback ₹49, waived for active members or zero-subtotal carts)
    fee_setting = SystemSetting.objects.filter(key='convenience_fee').first()
    try:
        configured_fee = int(Decimal(str(fee_setting.value))) if fee_setting else 49
    except Exception:
        configured_fee = 49
    platform_fee = 0 if is_member or subtotal == 0 else configured_fee

    subtotal_int = round_inr(subtotal)
    discount_int = round_inr(total_discount)
    taxes_int = round_inr(taxes)
    discounted_int = max(0, subtotal_int - discount_int)
    total_int = discounted_int + taxes_int + platform_fee

    return {
        'subtotal': subtotal_int,
        'discount': discount_int,
        'taxes': taxes_int,
        'platform_fee': platform_fee,
        'total_amount': total_int,
        'coupon': coupon,
        'coupon_discount': round_inr(coupon_discount),
    }
