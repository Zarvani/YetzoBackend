from decimal import Decimal
from rest_framework import viewsets, permissions, status
from rest_framework.response import Response
from rest_framework.decorators import action
from django.utils import timezone
from apps.users.permissions import IsPlatformAdminOrReadOnly
from apps.pricing.services import validate_and_calculate_coupon, round_inr
from .models import Coupon, CouponUsage, MembershipPlan, UserMembership
from .serializers import (
    CouponSerializer,
    CouponUsageSerializer,
    MembershipPlanSerializer,
    UserMembershipSerializer
)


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

        subtotal = Decimal(str(request.data.get('subtotal', 0) or 0))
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
