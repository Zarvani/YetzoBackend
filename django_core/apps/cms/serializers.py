from rest_framework import serializers
from .models import CMSPage, Banner, Blog, SEOMetadata
from apps.services.serializers import resolve_media_url

class CMSPageSerializer(serializers.ModelSerializer):
    class Meta:
        model = CMSPage
        fields = '__all__'

class BannerSerializer(serializers.ModelSerializer):
    class Meta:
        model = Banner
        fields = '__all__'

    def to_representation(self, instance):
        data = super().to_representation(instance)
        request = self.context.get('request') if hasattr(self, 'context') else None
        data['image_url'] = resolve_media_url(data.get('image_url'), request=request)
        data['mobile_image_url'] = resolve_media_url(data.get('mobile_image_url') or data.get('image_url'), request=request)
        return data

class BlogSerializer(serializers.ModelSerializer):
    class Meta:
        model = Blog
        fields = '__all__'

    def to_representation(self, instance):
        data = super().to_representation(instance)
        request = self.context.get('request') if hasattr(self, 'context') else None
        data['cover_image'] = resolve_media_url(data.get('cover_image'), request=request)
        return data

class SEOMetadataSerializer(serializers.ModelSerializer):
    class Meta:
        model = SEOMetadata
        fields = '__all__'
