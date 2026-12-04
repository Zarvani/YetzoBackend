from rest_framework import serializers
from .models import Coupon, CouponUsage, MembershipPlan, UserMembership, SystemSetting, FeatureFlag

class CouponSerializer(serializers.ModelSerializer):
    class Meta:
        model = Coupon
        fields = '__all__'

class CouponUsageSerializer(serializers.ModelSerializer):
    class Meta:
        model = CouponUsage
        fields = '__all__'

class MembershipPlanSerializer(serializers.ModelSerializer):
    class Meta:
        model = MembershipPlan
        fields = '__all__'

class UserMembershipSerializer(serializers.ModelSerializer):
    class Meta:
        model = UserMembership
        fields = '__all__'


class SystemSettingSerializer(serializers.ModelSerializer):
    class Meta:
        model = SystemSetting
        fields = ('id', 'key', 'value', 'description', 'updated_at')
        read_only_fields = ('id', 'updated_at')


class FeatureFlagSerializer(serializers.ModelSerializer):
    class Meta:
        model = FeatureFlag
        fields = ('id', 'key', 'name', 'desc', 'benchmark', 'enabled', 'updated_at')
        read_only_fields = ('id', 'key', 'updated_at')
