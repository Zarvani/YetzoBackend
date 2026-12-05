import uuid
from decimal import Decimal, InvalidOperation
from rest_framework import viewsets, permissions, status
from rest_framework.views import APIView
from rest_framework.response import Response
from .models import ServicePricingRule, AddonPricing, QuestionOptionPricing, TaxRule
from .serializers import (
    ServicePricingRuleSerializer,
    AddonPricingSerializer,
    QuestionOptionPricingSerializer,
    TaxRuleSerializer
)
from .services import calculate_order_totals, resolve_service_unit_price

class IsAdminOrReadOnly(permissions.BasePermission):
    def has_permission(self, request, view):
        if request.method in permissions.SAFE_METHODS:
            return True
        return bool(request.user and request.user.is_authenticated and (request.user.is_staff or (request.user.role and request.user.role.name in ['ADMIN', 'SUPER_ADMIN'])))

class ServicePricingRuleViewSet(viewsets.ModelViewSet):
    queryset = ServicePricingRule.objects.all()
    serializer_class = ServicePricingRuleSerializer
    permission_classes = [IsAdminOrReadOnly]

class AddonPricingViewSet(viewsets.ModelViewSet):
    queryset = AddonPricing.objects.all()
    serializer_class = AddonPricingSerializer
    permission_classes = [IsAdminOrReadOnly]

class QuestionOptionPricingViewSet(viewsets.ModelViewSet):
    queryset = QuestionOptionPricing.objects.all()
    serializer_class = QuestionOptionPricingSerializer
    permission_classes = [IsAdminOrReadOnly]

class TaxRuleViewSet(viewsets.ModelViewSet):
    queryset = TaxRule.objects.all()
    serializer_class = TaxRuleSerializer
    permission_classes = [IsAdminOrReadOnly]


class CalculateOrderTotalsView(APIView):
    """Public/customer endpoint to preview authoritative pricing totals without needing admin privileges."""
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        service_id = request.data.get('service_id')
        city_id = request.data.get('city_id')
        coupon_code = request.data.get('coupon_code') or None
        raw_subtotal = request.data.get('subtotal')
        item_count = request.data.get('item_count', 1)

        service = None
        city = None
        if service_id:
            try:
                uuid.UUID(str(service_id))
                from apps.services.models import Service
                service = Service.objects.filter(id=service_id).first()
            except (ValueError, TypeError):
                return Response({"success": False, "error": "Invalid service_id"}, status=status.HTTP_400_BAD_REQUEST)
        if city_id:
            try:
                uuid.UUID(str(city_id))
                from apps.locations.models import City
                city = City.objects.filter(id=city_id).first()
            except (ValueError, TypeError):
                return Response({"success": False, "error": "Invalid city_id"}, status=status.HTTP_400_BAD_REQUEST)

        if raw_subtotal is not None:
            try:
                subtotal = Decimal(str(raw_subtotal))
            except (InvalidOperation, ValueError, TypeError):
                return Response({"success": False, "error": "Invalid subtotal"}, status=status.HTTP_400_BAD_REQUEST)
        elif service:
            subtotal = resolve_service_unit_price(service, city=city)
        else:
            subtotal = Decimal('0')

        try:
            cnt = max(1, int(item_count))
        except (TypeError, ValueError):
            cnt = 1

        user = request.user if request.user and request.user.is_authenticated else None
        try:
            totals = calculate_order_totals(
                user=user,
                items_subtotal=subtotal,
                item_count=cnt,
                coupon_code=coupon_code,
                service=service,
                city=city,
            )
        except ValueError as exc:
            return Response({"success": False, "error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        return Response({
            "success": True,
            "data": {
                "subtotal": totals['subtotal'],
                "discount": totals['discount'],
                "taxes": totals['taxes'],
                "platform_fee": totals['platform_fee'],
                "total_amount": totals['total_amount'],
                "coupon_discount": totals['coupon_discount'],
            },
        })

