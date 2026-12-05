from rest_framework import serializers
from .models import (
    ProfessionalProfile, ProfessionalDocument, 
    ProfessionalSkill, ProfessionalAvailability, ProfessionalZone
)

class ProfessionalDocumentSerializer(serializers.ModelSerializer):
    class Meta:
        model = ProfessionalDocument
        fields = '__all__'
        read_only_fields = ('profile', 'is_verified', 'verified_at')


class ProfessionalSkillSerializer(serializers.ModelSerializer):
    category_name = serializers.CharField(source='category.name', read_only=True)
    service_name = serializers.CharField(source='service.name', read_only=True)
    
    class Meta:
        model = ProfessionalSkill
        fields = '__all__'
        read_only_fields = ('profile', 'is_verified',)


class ProfessionalAvailabilitySerializer(serializers.ModelSerializer):
    class Meta:
        model = ProfessionalAvailability
        fields = '__all__'
        read_only_fields = ('profile',)


class ProfessionalZoneSerializer(serializers.ModelSerializer):
    zone_name = serializers.CharField(source='zone.name', read_only=True)
    
    class Meta:
        model = ProfessionalZone
        fields = '__all__'
        read_only_fields = ('profile',)


class ProfessionalProfileSerializer(serializers.ModelSerializer):
    documents = ProfessionalDocumentSerializer(many=True, read_only=True)
    skills = ProfessionalSkillSerializer(many=True, read_only=True)
    availability = ProfessionalAvailabilitySerializer(read_only=True)
    zones = ProfessionalZoneSerializer(many=True, read_only=True)
    
    first_name = serializers.CharField(source='user.first_name', read_only=True)
    last_name = serializers.CharField(source='user.last_name', read_only=True)
    phone = serializers.CharField(source='user.phone', read_only=True)
    email = serializers.SerializerMethodField()
    is_verified = serializers.SerializerMethodField()
    verification_status = serializers.CharField(source='kyc_status', read_only=True)
    average_rating = serializers.SerializerMethodField()
    wallet_balance = serializers.SerializerMethodField()

    class Meta:
        model = ProfessionalProfile
        fields = '__all__'
        read_only_fields = (
            'user', 'kyc_status', 'is_online', 'current_status', 'rating', 'total_reviews',
            'total_jobs_completed', 'acceptance_rate', 'completion_rate', 'cancellation_rate'
        )

    def get_email(self, obj):
        return getattr(obj.user, 'email', None) or ''

    def get_is_verified(self, obj):
        return obj.kyc_status in ('APPROVED', 'ACTIVE')

    def get_average_rating(self, obj):
        try:
            return float(obj.rating or 0.0)
        except Exception:
            return 0.0

    def get_wallet_balance(self, obj):
        try:
            from apps.payments.models import Wallet
            wallet = Wallet.objects.filter(professional=obj).first()
            return float(wallet.balance) if wallet else 0.0
        except Exception:
            return 0.0
