import uuid
from django.db.models.deletion import ProtectedError
from rest_framework import generics, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from apps.users.permissions import IsPlatformAdmin, IsPlatformAdminOrReadOnly
from .models import Address, City, Zone, Area
from .serializers import AddressSerializer, CitySerializer, ZoneSerializer, AreaSerializer

class CityListCreateView(generics.ListCreateAPIView):
    queryset = City.objects.all().order_by('name')
    serializer_class = CitySerializer
    permission_classes = [IsPlatformAdminOrReadOnly]

    def list(self, request, *args, **kwargs):
        from django.core.cache import cache
        cache_key = f"yetzo_active_cities_v1_{request.get_full_path()}"
        cached_data = cache.get(cache_key)
        if cached_data is not None:
            from rest_framework.response import Response
            return Response(cached_data)
        
        response = super().list(request, *args, **kwargs)
        if response.status_code == 200:
            cache.set(cache_key, response.data, timeout=3600)
        return response

    def perform_create(self, serializer):
        from django.core.cache import cache
        cache.delete("yetzo_active_cities_v1_/api/v1/locations/cities/")
        serializer.save()

class CityDetailView(generics.RetrieveUpdateDestroyAPIView):
    queryset = City.objects.all()
    serializer_class = CitySerializer
    permission_classes = [IsPlatformAdmin]
    lookup_field = 'id'

    def perform_update(self, serializer):
        from django.core.cache import cache
        cache.delete("yetzo_active_cities_v1_/api/v1/locations/cities/")
        serializer.save()

    def perform_destroy(self, instance):
        from django.core.cache import cache
        cache.delete("yetzo_active_cities_v1_/api/v1/locations/cities/")
        instance.delete()

class ZoneListCreateView(generics.ListCreateAPIView):
    serializer_class = ZoneSerializer
    permission_classes = [IsPlatformAdminOrReadOnly]

    def get_queryset(self):
        qs = Zone.objects.all().select_related('city').order_by('name')
        city_id = self.request.query_params.get('city_id')
        if city_id:
            try:
                uuid.UUID(str(city_id))
            except (ValueError, TypeError):
                return Zone.objects.none()
            qs = qs.filter(city_id=city_id)
        return qs

class ZoneDetailView(generics.RetrieveUpdateDestroyAPIView):
    queryset = Zone.objects.all()
    serializer_class = ZoneSerializer
    permission_classes = [IsPlatformAdmin]
    lookup_field = 'id'

class AddressListCreateView(generics.ListCreateAPIView):
    serializer_class = AddressSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return Address.objects.filter(user=self.request.user)

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        try:
            self.perform_destroy(instance)
        except ProtectedError:
            return Response(
                {"success": False, "error": "This address is used by an existing booking and cannot be deleted."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response(status=status.HTTP_204_NO_CONTENT).select_related('area')

    def perform_create(self, serializer):
        serializer.save(user=self.request.user)

class AddressDetailView(generics.RetrieveUpdateDestroyAPIView):
    serializer_class = AddressSerializer
    permission_classes = [IsAuthenticated]
    lookup_field = 'id'

    def get_queryset(self):
        return Address.objects.filter(user=self.request.user)

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        try:
            self.perform_destroy(instance)
        except ProtectedError:
            return Response(
                {"success": False, "error": "This address is used by an existing booking and cannot be deleted."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response(status=status.HTTP_204_NO_CONTENT)
