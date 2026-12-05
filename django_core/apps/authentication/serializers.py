from rest_framework import serializers
from django.contrib.auth import get_user_model
from rest_framework_simplejwt.tokens import RefreshToken

User = get_user_model()

class UserSerializer(serializers.ModelSerializer):
    role = serializers.SerializerMethodField()
    role_name = serializers.SerializerMethodField()
    role_id = serializers.UUIDField(source='role.id', read_only=True)
    avatar_url = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = ('id', 'phone', 'email', 'first_name', 'last_name', 'role', 'role_name', 'role_id', 'avatar_url')
        read_only_fields = ('id', 'role', 'role_name', 'role_id', 'avatar_url')

    def get_role(self, obj):
        return obj.role.name if getattr(obj, 'role', None) else 'CUSTOMER'

    def get_role_name(self, obj):
        return obj.role.name if getattr(obj, 'role', None) else 'CUSTOMER'

    def get_avatar_url(self, obj):
        profile = getattr(obj, 'profile', None)
        return getattr(profile, 'avatar_url', None) if profile else None


class RegisterSerializer(serializers.ModelSerializer):
    password = serializers.CharField(write_only=True, min_length=8)
    
    class Meta:
        model = User
        fields = ('phone', 'email', 'first_name', 'last_name', 'password')

    def create(self, validated_data):
        user = User.objects.create_user(**validated_data)
        return user


class AuthResponseSerializer(serializers.Serializer):
    access = serializers.CharField()
    refresh = serializers.CharField()
    user = UserSerializer()


class LoginSerializer(serializers.Serializer):
    email = serializers.EmailField(required=False)
    phone = serializers.CharField(required=False)
    password = serializers.CharField(write_only=True)

    def validate(self, attrs):
        email = attrs.get('email')
        phone = attrs.get('phone')
        password = attrs.get('password')

        if not (email or phone):
            raise serializers.ValidationError("Must include either 'email' or 'phone'.")

        return attrs
