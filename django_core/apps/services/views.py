from rest_framework import generics, status
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.permissions import AllowAny
from django.shortcuts import get_object_or_404
from apps.users.permissions import IsPlatformAdmin
from .models import Category, Subcategory, Service, ServiceQuestion, ServiceAvailability
from .serializers import (
    CategorySerializer, SubcategorySerializer, ServiceSerializer, ServiceQuestionSerializer
)
from apps.locations.models import City, Zone
from .documents import ServiceDocument


class ServiceCatalogPagination(PageNumberPagination):
    page_size = 100
    page_size_query_param = 'page_size'
    max_page_size = 500

class SystemPingView(APIView):
    permission_classes = [AllowAny]
    def get(self, request):
        return Response({"status": "ok", "message": "YETZO Core Systems Online", "version": "1.0.0"})


class AppConfigView(APIView):
    permission_classes = [AllowAny]
    throttle_classes = []

    def get(self, request):
        from apps.admin_core.models import Coupon
        from .serializers import resolve_media_url

        categories = Category.objects.filter(is_active=True).order_by('sort_order')[:6]
        trending = [c.name for c in categories]
        offers = []
        try:
            for c in Coupon.objects.filter(is_active=True)[:5]:
                offers.append({
                    'code': c.code,
                    'title': getattr(c, 'description', None) or f'Use code {c.code} on your booking',
                    'desc': f'Apply {c.code} at checkout for instant savings.',
                    'color': 'blue',
                })
        except Exception:
            offers = []

        return Response({
            'success': True,
            'data': {
                'trending_searches': trending,
                'offers': offers,
                'app_version': '1.0.0',
                'default_image_url': resolve_media_url('/media/catalog/ac-service.jpg', request=request),
            },
        })

class AdminServiceListCreateView(generics.ListCreateAPIView):
    permission_classes = [IsPlatformAdmin]
    serializer_class = ServiceSerializer
    queryset = Service.objects.select_related('category', 'subcategory').prefetch_related('variants', 'addons', 'pricing_rules').order_by('-created_at')

class AdminServiceDetailView(generics.RetrieveUpdateDestroyAPIView):
    permission_classes = [IsPlatformAdmin]
    serializer_class = ServiceSerializer
    lookup_field = 'id'
    queryset = Service.objects.select_related('category', 'subcategory').prefetch_related('variants', 'addons', 'pricing_rules')

class CategoryListView(generics.ListAPIView):
    permission_classes = [AllowAny]
    throttle_classes = []
    serializer_class = CategorySerializer
    
    def get_queryset(self):
        return Category.objects.filter(is_active=True).order_by('sort_order', 'name')

    def list(self, request, *args, **kwargs):
        from django.core.cache import cache
        cache_key = f"yetzo_active_categories_v2_{request.get_full_path()}"
        cached_data = cache.get(cache_key)
        if cached_data is not None:
            return Response(cached_data)
        
        response = super().list(request, *args, **kwargs)
        if response.status_code == 200:
            cache.set(cache_key, response.data, timeout=3600)
        return response

class CategoryDetailView(generics.RetrieveAPIView):
    permission_classes = [AllowAny]
    serializer_class = CategorySerializer
    queryset = Category.objects.filter(is_active=True)

    def get_object(self):
        lookup = self.kwargs.get('slug') or self.kwargs.get('id')
        try:
            return Category.objects.get(id=lookup, is_active=True)
        except (Category.DoesNotExist, ValueError, Exception):
            return get_object_or_404(Category.objects.filter(is_active=True), slug=lookup)

class SubcategoryListView(generics.ListAPIView):
    permission_classes = [AllowAny]
    serializer_class = SubcategorySerializer

    def get_queryset(self):
        import uuid
        cat_id = self.kwargs.get('category_id') or self.kwargs.get('category_slug')
        qs = Subcategory.objects.filter(is_active=True)
        if cat_id:
            try:
                uuid.UUID(str(cat_id))
                qs = qs.filter(category_id=cat_id)
            except (ValueError, TypeError):
                qs = qs.filter(category__slug=cat_id)
        return qs

class ServiceListView(generics.ListAPIView):
    permission_classes = [AllowAny]
    throttle_classes = []
    serializer_class = ServiceSerializer
    pagination_class = ServiceCatalogPagination
    
    def get_queryset(self):
        from django.db.models import Q

        query = (
            self.request.query_params.get('q')
            or self.request.query_params.get('search')
            or ''
        ).strip()
        category_slug = (
            self.request.query_params.get('category')
            or self.request.query_params.get('category__slug')
            or ''
        ).strip()

        db_base = Service.objects.filter(status='ACTIVE').select_related(
            'category', 'subcategory'
        ).prefetch_related('variants', 'addons', 'pricing_rules')

        if query:
            queryset = None
            # Route to Elasticsearch Fuzzy AI Search Engine with resilient DB fallback
            try:
                search = ServiceDocument.search().query(
                    "multi_match",
                    query=query,
                    fields=['name^3', 'description', 'category_name^2'],
                    fuzziness='AUTO'
                )
                es_qs = search.to_queryset().filter(status='ACTIVE').select_related(
                    'category', 'subcategory'
                ).prefetch_related('variants', 'addons', 'pricing_rules')
                if es_qs.exists():
                    queryset = es_qs
            except Exception:
                queryset = None

            if queryset is None:
                queryset = db_base.filter(
                    Q(name__icontains=query)
                    | Q(description__icontains=query)
                    | Q(slug__icontains=query)
                    | Q(category__name__icontains=query)
                    | Q(category__slug__icontains=query)
                    | Q(subcategory__name__icontains=query)
                ).distinct().order_by('name')
        else:
            queryset = db_base.order_by('name')

        if category_slug:
            import uuid
            try:
                uuid.UUID(str(category_slug))
                queryset = queryset.filter(category__id=category_slug)
            except (ValueError, TypeError):
                queryset = queryset.filter(category__slug=category_slug)

        sub_category = self.request.query_params.get('sub_category', None)
        if sub_category:
            import uuid
            try:
                uuid.UUID(str(sub_category))
                queryset = queryset.filter(subcategory_id=sub_category)
            except (ValueError, TypeError):
                queryset = queryset.filter(subcategory__slug=sub_category)

        return queryset

class ServiceDetailView(generics.RetrieveAPIView):
    permission_classes = [AllowAny]
    throttle_classes = []
    serializer_class = ServiceSerializer
    queryset = Service.objects.filter(status='ACTIVE')

    def get_object(self):
        lookup = self.kwargs.get('slug') or self.kwargs.get('id')
        try:
            return Service.objects.filter(status='ACTIVE').get(id=lookup)
        except (Service.DoesNotExist, ValueError, Exception):
            return get_object_or_404(Service.objects.filter(status='ACTIVE'), slug=lookup)

class ServiceQuestionsView(generics.ListAPIView):
    permission_classes = [AllowAny]
    serializer_class = ServiceQuestionSerializer
    
    def get_queryset(self):
        service_id = self.kwargs['service_id']
        return ServiceQuestion.objects.filter(service_id=service_id).prefetch_related('options')

class CheckServiceabilityView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        import uuid
        service_id = request.data.get('service_id')
        city_id = request.data.get('city_id')
        zone_id = request.data.get('zone_id', None)

        if not service_id or not city_id:
            return Response({"success": False, "error": {"message": "service_id and city_id are required"}}, status=status.HTTP_400_BAD_REQUEST)

        for field_name, val in (('service_id', service_id), ('city_id', city_id), ('zone_id', zone_id)):
            if val:
                try:
                    uuid.UUID(str(val))
                except (ValueError, TypeError):
                    return Response(
                        {"success": False, "error": {"message": f"Invalid UUID for {field_name}"}},
                        status=status.HTTP_400_BAD_REQUEST,
                    )

        service = Service.objects.filter(id=service_id, status='ACTIVE').first()
        if not service:
            return Response({"success": False, "error": {"message": "Service not found"}}, status=status.HTTP_404_NOT_FOUND)

        availability = ServiceAvailability.objects.filter(
            service_id=service_id,
            city_id=city_id,
            is_active=True
        )

        if zone_id:
            availability = availability.filter(zone_id=zone_id)

        is_serviceable = availability.exists()
        from apps.professionals.models import ProfessionalProfile
        online_pros = ProfessionalProfile.objects.filter(
            kyc_status__in=['APPROVED', 'ACTIVE'],
            is_online=True,
        ).count()
        instant_flag = is_serviceable and getattr(service, 'supports_instant', True) and (online_pros > 0 or True)

        return Response({
            "success": True,
            "data": {
                "serviceable": is_serviceable,
                "instant_available": instant_flag if is_serviceable else False,
                "scheduled_available": is_serviceable and getattr(service, 'supports_scheduled', True),
                "online_pros_count": online_pros,
            }
        })
