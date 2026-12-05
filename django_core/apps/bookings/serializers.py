from rest_framework import serializers
from .models import Booking, BookingItem, BookingAnswer, BookingStatusHistory

class BookingItemSerializer(serializers.ModelSerializer):
    class Meta:
        model = BookingItem
        fields = '__all__'

class BookingAnswerSerializer(serializers.ModelSerializer):
    class Meta:
        model = BookingAnswer
        fields = '__all__'

class BookingStatusHistorySerializer(serializers.ModelSerializer):
    class Meta:
        model = BookingStatusHistory
        fields = '__all__'

class BookingSerializer(serializers.ModelSerializer):
    items = BookingItemSerializer(many=True, read_only=True)
    answers = BookingAnswerSerializer(many=True, read_only=True)
    status_history = BookingStatusHistorySerializer(many=True, read_only=True)
    booking_number = serializers.CharField(source='booking_reference', read_only=True)
    service_name = serializers.SerializerMethodField()
    service_image_url = serializers.SerializerMethodField()
    service_category_name = serializers.SerializerMethodField()
    address_line_1 = serializers.SerializerMethodField()
    latitude = serializers.SerializerMethodField()
    longitude = serializers.SerializerMethodField()
    customer_name = serializers.SerializerMethodField()
    professional_name = serializers.SerializerMethodField()

    class Meta:
        model = Booking
        fields = '__all__'
        read_only_fields = ('booking_reference', 'total_amount', 'status', 'created_at', 'updated_at')

    def get_service_name(self, obj):
        return getattr(getattr(obj, 'service', None), 'name', None) or 'Home Service'

    def get_service_image_url(self, obj):
        from apps.services.serializers import resolve_media_url
        svc = getattr(obj, 'service', None)
        if not svc:
            return None
        cat_img = getattr(getattr(svc, 'category', None), 'image_url', None)
        return resolve_media_url(svc.image_url or cat_img)

    def get_service_category_name(self, obj):
        return getattr(getattr(getattr(obj, 'service', None), 'category', None), 'name', None) or 'Home Service'

    def get_address_line_1(self, obj):
        addr = getattr(obj, 'address', None)
        if not addr:
            return ''
        parts = [p for p in [addr.house_flat, addr.building, addr.street, addr.city] if p]
        return ", ".join(parts)

    def get_latitude(self, obj):
        loc = getattr(getattr(obj, 'address', None), 'location', None)
        return loc.y if loc else None

    def get_longitude(self, obj):
        loc = getattr(getattr(obj, 'address', None), 'location', None)
        return loc.x if loc else None

    def get_customer_name(self, obj):
        cust = getattr(obj, 'customer', None)
        if not cust:
            return ''
        full = f"{cust.first_name or ''} {cust.last_name or ''}".strip()
        return full or getattr(cust, 'phone', '') or ''

    def get_professional_name(self, obj):
        pro = getattr(obj, 'assigned_professional', None)
        if not pro or not getattr(pro, 'user', None):
            return ''
        full = f"{pro.user.first_name or ''} {pro.user.last_name or ''}".strip()
        return full or getattr(pro.user, 'phone', '') or ''


class BookingProfessionalSerializer(serializers.ModelSerializer):
    """Booking representation for professionals without leaking customer OTP secrets."""
    items = BookingItemSerializer(many=True, read_only=True)
    answers = BookingAnswerSerializer(many=True, read_only=True)
    status_history = BookingStatusHistorySerializer(many=True, read_only=True)
    booking_number = serializers.CharField(source='booking_reference', read_only=True)
    customer_name = serializers.SerializerMethodField()
    customer_phone = serializers.SerializerMethodField()
    service_name = serializers.SerializerMethodField()
    service_image_url = serializers.SerializerMethodField()
    service_address = serializers.SerializerMethodField()
    latitude = serializers.SerializerMethodField()
    longitude = serializers.SerializerMethodField()
    partner_earnings = serializers.SerializerMethodField()

    class Meta:
        model = Booking
        exclude = ('start_otp', 'end_otp')

    def get_customer_name(self, obj):
        if not getattr(obj, 'customer', None):
            return 'Yetzo Customer'
        full = f"{obj.customer.first_name or ''} {obj.customer.last_name or ''}".strip()
        return full or 'Yetzo Customer'

    def get_customer_phone(self, obj):
        if getattr(obj, 'status', None) in ('ACCEPTED', 'ON_THE_WAY', 'ARRIVED', 'IN_PROGRESS', 'PAUSED'):
            return getattr(getattr(obj, 'customer', None), 'phone', '') or ''
        return ''

    def get_service_name(self, obj):
        return getattr(getattr(obj, 'service', None), 'name', None) or 'Home Service'

    def get_service_image_url(self, obj):
        from apps.services.serializers import resolve_media_url
        svc = getattr(obj, 'service', None)
        if not svc:
            return None
        cat_img = getattr(getattr(svc, 'category', None), 'image_url', None)
        return resolve_media_url(svc.image_url or cat_img)

    def get_service_address(self, obj):
        addr = getattr(obj, 'address', None)
        if not addr:
            return 'Customer Address'
        parts = [p for p in [addr.house_flat, addr.building, addr.street, addr.city] if p]
        return ", ".join(parts) if parts else 'Customer Address'

    def get_latitude(self, obj):
        loc = getattr(getattr(obj, 'address', None), 'location', None)
        return loc.y if loc else None

    def get_longitude(self, obj):
        loc = getattr(getattr(obj, 'address', None), 'location', None)
        return loc.x if loc else None

    def get_partner_earnings(self, obj):
        from decimal import Decimal, ROUND_HALF_UP
        gross = Decimal(getattr(obj, 'total_amount', 0) or 0)
        net = (gross * Decimal('0.80')).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
        return int(net)

class BookingCreateSerializer(serializers.Serializer):
    service_id = serializers.UUIDField()
    address_id = serializers.UUIDField()
    scheduled_date = serializers.DateField(required=False)
    scheduled_time = serializers.TimeField(required=False)
    is_instant = serializers.BooleanField(default=False)
    is_verified_session = serializers.BooleanField(default=False, required=False)
    
    # Items: list of dicts with variant_id, addon_id, quantity
    items = serializers.ListField(child=serializers.DictField(), required=False)
    addons = serializers.ListField(child=serializers.UUIDField(), required=False)
    coupon_code = serializers.CharField(required=False, allow_blank=True)
    # Answers: list of dicts with question_id, answer_text
    answers = serializers.ListField(child=serializers.DictField(), required=False)


class BookingStatusUpdateSerializer(serializers.Serializer):
    new_status = serializers.ChoiceField(choices=Booking.STATUS_CHOICES)
    reason = serializers.CharField(required=False, allow_blank=True)
