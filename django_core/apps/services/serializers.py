from django.conf import settings
from rest_framework import serializers
from .models import (
    Category, Subcategory, Service, ServiceVariant,
    ServiceAddon, ServiceQuestion, ServiceQuestionOption
)
from apps.pricing.serializers import ServicePricingRuleSerializer


def resolve_media_url(raw_url, request=None):
    """Normalize stored image_url values into absolute HTTPS URLs usable by Web and Mobile."""
    if not raw_url:
        return None
    val = str(raw_url).strip()
    if not val:
        return None
    if val.startswith('/assets/images/'):
        val = '/media/catalog/' + val.split('/assets/images/', 1)[1]
    elif val.startswith('/images/'):
        val = '/media/catalog/' + val.split('/images/', 1)[1]
    elif val.startswith('catalog/'):
        val = '/media/' + val

    if val.startswith('http://') or val.startswith('https://'):
        return val.replace('http://sak.yetzo.com', 'https://sak.yetzo.com')

    if not val.startswith('/'):
        val = f'/media/{val.lstrip("/")}'

    if request is not None:
        uri = request.build_absolute_uri(val)
        return uri.replace('http://sak.yetzo.com', 'https://sak.yetzo.com')
    base = getattr(settings, 'PUBLIC_BACKEND_URL', 'https://sak.yetzo.com').rstrip('/')
    return f'{base}{val}'


class CategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = Category
        fields = '__all__'

    def to_representation(self, instance):
        data = super().to_representation(instance)
        request = self.context.get('request') if hasattr(self, 'context') else None
        data['image_url'] = resolve_media_url(data.get('image_url'), request=request)
        return data


class SubcategorySerializer(serializers.ModelSerializer):
    image_url = serializers.SerializerMethodField()

    class Meta:
        model = Subcategory
        fields = '__all__'

    def get_image_url(self, obj):
        request = self.context.get('request') if hasattr(self, 'context') else None
        cat_img = getattr(getattr(obj, 'category', None), 'image_url', None)
        return resolve_media_url(cat_img, request=request)


class ServiceVariantSerializer(serializers.ModelSerializer):
    class Meta:
        model = ServiceVariant
        fields = '__all__'


class ServiceAddonSerializer(serializers.ModelSerializer):
    class Meta:
        model = ServiceAddon
        fields = '__all__'


class ServiceQuestionOptionSerializer(serializers.ModelSerializer):
    class Meta:
        model = ServiceQuestionOption
        fields = '__all__'


class ServiceQuestionSerializer(serializers.ModelSerializer):
    options = ServiceQuestionOptionSerializer(many=True, read_only=True)

    class Meta:
        model = ServiceQuestion
        fields = '__all__'


class ServiceSerializer(serializers.ModelSerializer):
    category = CategorySerializer(read_only=True)
    category_id = serializers.PrimaryKeyRelatedField(
        queryset=Category.objects.all(), source='category', write_only=True, required=False
    )
    subcategory = SubcategorySerializer(read_only=True)
    subcategory_id = serializers.PrimaryKeyRelatedField(
        queryset=Subcategory.objects.all(), source='subcategory', write_only=True, required=False, allow_null=True
    )
    variants = ServiceVariantSerializer(many=True, read_only=True)
    addons = ServiceAddonSerializer(many=True, read_only=True)
    pricing_rules = ServicePricingRuleSerializer(many=True, read_only=True)
    
    class Meta:
        model = Service
        fields = '__all__'
        extra_kwargs = {
            'slug': {'required': False, 'allow_blank': True},
        }

    def validate(self, attrs):
        if self.instance is None and 'category' not in attrs:
            raise serializers.ValidationError({'category_id': 'Category is required to create a service.'})
        if not attrs.get('slug') and attrs.get('name'):
            from django.utils.text import slugify
            import uuid
            base_slug = slugify(attrs['name'])[:90] or 'service'
            candidate = base_slug
            if Service.objects.filter(slug=candidate).exists():
                candidate = f"{base_slug}-{uuid.uuid4().hex[:6]}"
            attrs['slug'] = candidate
        return attrs

    def to_representation(self, instance):
        data = super().to_representation(instance)
        request = self.context.get('request') if hasattr(self, 'context') else None
        fallback_cat_img = getattr(getattr(instance, 'category', None), 'image_url', None)
        data['image_url'] = resolve_media_url(data.get('image_url') or fallback_cat_img, request=request)
        return data
