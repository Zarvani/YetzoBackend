from rest_framework import serializers
from .models import Cart, CartItem
from apps.services.serializers import ServiceSerializer, ServiceVariantSerializer


class CartItemSerializer(serializers.ModelSerializer):
    service_details = ServiceSerializer(source='service', read_only=True)
    variant_details = ServiceVariantSerializer(source='variant', read_only=True)
    quantity = serializers.IntegerField(min_value=1, default=1)

    class Meta:
        model = CartItem
        fields = '__all__'
        read_only_fields = ('cart', 'unit_price', 'total_price', 'created_at')


class CartSerializer(serializers.ModelSerializer):
    items = CartItemSerializer(many=True, read_only=True)

    class Meta:
        model = Cart
        fields = '__all__'
        read_only_fields = ('user', 'subtotal', 'discount', 'tax', 'service_fee', 'total', 'created_at', 'updated_at')
