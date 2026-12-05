from decimal import Decimal, InvalidOperation
from datetime import timedelta
from rest_framework import viewsets, permissions, status
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.decorators import action
from django.utils import timezone
from apps.users.permissions import IsPlatformAdmin, IsPlatformAdminOrReadOnly
from apps.pricing.services import validate_and_calculate_coupon, round_inr
from .models import (
    Coupon,
    CouponUsage,
    MembershipPlan,
    UserMembership,
    SystemSetting,
    FeatureFlag,
)
from .serializers import (
    CouponSerializer,
    CouponUsageSerializer,
    MembershipPlanSerializer,
    UserMembershipSerializer,
    SystemSettingSerializer,
    FeatureFlagSerializer,
)

DEFAULT_SYSTEM_SETTINGS = {
    'commission_rate': ('20', 'Platform Commission Rate (%)'),
    'convenience_fee': ('49', 'Safety & Convenience Fee (INR)'),
    'instant_timeout_mins': ('15', 'Yetzo Instant Arrival SLA (Minutes)'),
    'bodycam_retention_hours': ('48', 'Yetzo Bodycam Retention (Hours)'),
    'gst_rate': ('18', 'GST Tax Rate (%)'),
}

DEFAULT_FEATURE_FLAGS = [
    {
        'key': 'YETZO_BODYCAM_RECORDING',
        'name': 'Yetzo Verified: Tamper-proof Bodycam Audio/Video',
        'desc': 'Mandates field technician bodycam recording with 48h anonymized encrypted storage and customer safety badge.',
        'benchmark': 'YETZO Benchmark',
        'enabled': True,
    },
    {
        'key': 'YETZO_INSTANT_15MIN_DISPATCH',
        'name': 'Yetzo Instant 10-15 Min Arrival SLA Engine',
        'desc': 'Enables quick-commerce micro-cluster dispatch algorithm with candidate sequencing and real-time countdown timer.',
        'benchmark': 'YETZO INSTANT Benchmark',
        'enabled': True,
    },
    {
        'key': 'YETZO_30DAY_WARRANTY',
        'name': 'Yetzo Certified 30-Day Free Re-work Service Guarantee',
        'desc': 'Enables customer claim workflow with photographic evidence upload and free senior technician re-dispatch.',
        'benchmark': 'YETZO CERTIFIED Benchmark',
        'enabled': True,
    },
    {
        'key': 'YETZO_CLUB_MEMBERSHIP',
        'name': 'Yetzo Club Plus Membership Subscription Program',
        'desc': 'Unlocks 15% flat chore discount, zero convenience/safety fees, and priority dispatch in booking queue.',
        'benchmark': 'YETZO CERTIFIED Plus Benchmark',
        'enabled': True,
    },
    {
        'key': 'MULTI_CHORE_STACKING_DISCOUNT',
        'name': 'Multi-Chore Task Stacking Bundle Discount',
        'desc': 'Applies automated multi-service discount on cart subtotal when a homeowner books 2 or more distinct chore services.',
        'benchmark': 'YETZO Stacking Benchmark',
        'enabled': True,
    },
    {
        'key': 'LIVE_GPS_MAP_TELEMETRY',
        'name': 'Bi-Directional WebSocket GPS Driver Tracking',
        'desc': 'Broadcasts partner GPS coordinates to customer map view in real time over Channels groups.',
        'benchmark': 'Core Telemetry',
        'enabled': True,
    },
]


class CouponViewSet(viewsets.ModelViewSet):
    queryset = Coupon.objects.all()
    serializer_class = CouponSerializer
    permission_classes = [IsPlatformAdminOrReadOnly]

    def get_queryset(self):
        user = self.request.user
        if user and user.is_authenticated and (
            user.is_staff or user.is_superuser or (user.role and user.role.name in ['ADMIN', 'SUPER_ADMIN', 'OPERATIONS_MANAGER'])
        ):
            return Coupon.objects.all()
        now = timezone.now()
        return Coupon.objects.filter(is_active=True).exclude(valid_until__lt=now)

    @action(detail=False, methods=['post'], permission_classes=[permissions.IsAuthenticated])
    def apply(self, request):
        code = request.data.get('code')
        if not code:
            return Response({'error': 'Coupon code is required'}, status=status.HTTP_400_BAD_REQUEST)

        raw_subtotal = request.data.get('subtotal', 0) or 0
        try:
            subtotal = Decimal(str(raw_subtotal))
        except (InvalidOperation, TypeError, ValueError):
            return Response({'error': 'Invalid subtotal amount.'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            coupon, discount = validate_and_calculate_coupon(
                user=request.user,
                code=code,
                subtotal=subtotal,
            )
            data = self.get_serializer(coupon).data
            data['calculated_discount'] = round_inr(discount)
            return Response(data)
        except ValueError as e:
            msg = str(e)
            code_status = status.HTTP_404_NOT_FOUND if msg == "Invalid coupon code" else status.HTTP_400_BAD_REQUEST
            return Response({'error': msg}, status=code_status)


class MembershipPlanViewSet(viewsets.ModelViewSet):
    queryset = MembershipPlan.objects.all()
    serializer_class = MembershipPlanSerializer
    permission_classes = [IsPlatformAdminOrReadOnly]

    @action(detail=True, methods=['post'], permission_classes=[permissions.IsAuthenticated])
    def subscribe(self, request, pk=None):
        plan = self.get_object()
        if not plan.is_active:
            return Response({'error': 'Membership plan is not active.'}, status=status.HTTP_400_BAD_REQUEST)
        now = timezone.now()
        end_at = now + timedelta(days=30 * max(1, int(plan.duration_months or 1)))
        UserMembership.objects.filter(user=request.user, is_active=True).update(is_active=False)
        sub = UserMembership.objects.create(
            user=request.user,
            plan=plan,
            start_date=now,
            end_date=end_at,
            is_active=True,
        )
        return Response({'success': True, 'data': UserMembershipSerializer(sub).data}, status=status.HTTP_201_CREATED)

    @action(detail=False, methods=['get'], permission_classes=[permissions.IsAuthenticated])
    def my_subscription(self, request):
        active = UserMembership.objects.select_related('plan').filter(
            user=request.user, is_active=True, end_date__gte=timezone.now()
        ).first()
        return Response({'success': True, 'data': UserMembershipSerializer(active).data if active else None})


class SystemSettingsView(APIView):
    permission_classes = [IsPlatformAdmin]

    def _ensure_defaults(self):
        for key, (val, desc) in DEFAULT_SYSTEM_SETTINGS.items():
            SystemSetting.objects.get_or_create(
                key=key,
                defaults={'value': val, 'description': desc},
            )

    def get(self, request):
        self._ensure_defaults()
        rows = SystemSetting.objects.all()
        payload = {row.key: row.value for row in rows}
        return Response({'success': True, 'data': payload})

    def put(self, request):
        return self.patch(request)

    def patch(self, request):
        self._ensure_defaults()
        updated = {}
        for key in DEFAULT_SYSTEM_SETTINGS:
            if key in request.data:
                raw = str(request.data.get(key)).strip()
                try:
                    num = float(raw)
                except ValueError:
                    return Response({'error': f'{key} must be numeric'}, status=status.HTTP_400_BAD_REQUEST)
                if num < 0 or (key in ('commission_rate', 'gst_rate') and num > 100):
                    return Response({'error': f'{key} out of valid range'}, status=status.HTTP_400_BAD_REQUEST)
                obj, _ = SystemSetting.objects.update_or_create(
                    key=key,
                    defaults={
                        'value': raw,
                        'description': DEFAULT_SYSTEM_SETTINGS[key][1],
                        'updated_by': request.user,
                    },
                )
                updated[key] = obj.value

        payload = {row.key: row.value for row in SystemSetting.objects.all()}
        return Response({'success': True, 'data': payload, 'updated': updated})


class FeatureFlagViewSet(viewsets.ModelViewSet):
    queryset = FeatureFlag.objects.all()
    serializer_class = FeatureFlagSerializer
    permission_classes = [IsPlatformAdminOrReadOnly]

    def _ensure_defaults(self):
        for spec in DEFAULT_FEATURE_FLAGS:
            FeatureFlag.objects.get_or_create(
                key=spec['key'],
                defaults={
                    'name': spec['name'],
                    'desc': spec['desc'],
                    'benchmark': spec['benchmark'],
                    'enabled': spec['enabled'],
                },
            )

    def list(self, request, *args, **kwargs):
        self._ensure_defaults()
        qs = self.filter_queryset(self.get_queryset())
        serializer = self.get_serializer(qs, many=True)
        return Response({'success': True, 'data': serializer.data})

    def perform_update(self, serializer):
        serializer.save(updated_by=self.request.user)
