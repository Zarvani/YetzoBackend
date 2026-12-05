import os
import re
import secrets
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from rest_framework import status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.tokens import RefreshToken
from twilio.rest import Client

from apps.users.models import Role
from .serializers import RegisterSerializer, UserSerializer

User = get_user_model()


def normalize_phone(phone):
    """Normalize phone numbers consistently (strip formatting; default 10-digit Indian numbers to +91)."""
    if not phone:
        return ''
    cleaned = re.sub(r'[\s\-()]', '', str(phone).strip())
    if re.fullmatch(r'\d{10}', cleaned):
        return f'+91{cleaned}'
    return cleaned


def _atomic_cache_incr(key, timeout):
    cache.add(key, 0, timeout=timeout)
    try:
        return cache.incr(key)
    except ValueError:
        cache.set(key, 1, timeout=timeout)
        return 1


def get_tokens_for_user(user):
    refresh = RefreshToken.for_user(user)
    return {
        'refresh': str(refresh),
        'access': str(refresh.access_token),
    }


def get_client_ip(request):
    # Only read rightmost trusted X-Forwarded-For hop when explicitly enabled behind a proxy;
    # otherwise fall back to REMOTE_ADDR to prevent client IP-spoofing rate-limit bypasses.
    if getattr(settings, 'TRUST_X_FORWARDED_FOR', False):
        xff = request.META.get('HTTP_X_FORWARDED_FOR')
        if xff:
            return xff.split(',')[-1].strip()
    return request.META.get('REMOTE_ADDR', '')


class RegisterView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        data = request.data.copy()
        if data.get('phone'):
            data['phone'] = normalize_phone(data['phone'])
        serializer = RegisterSerializer(data=data)
        if serializer.is_valid():
            customer_role, _ = Role.objects.get_or_create(
                name='CUSTOMER', defaults={'description': 'End-user customer'}
            )
            user = serializer.save()
            if not user.role:
                user.role = customer_role
                user.save(update_fields=['role'])
            tokens = get_tokens_for_user(user)
            response_data = {
                **tokens,
                'user': UserSerializer(user).data,
            }
            return Response({"success": True, "data": response_data}, status=status.HTTP_201_CREATED)
        return Response({"success": False, "error": serializer.errors}, status=status.HTTP_400_BAD_REQUEST)


class SendOTPView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        phone_number = normalize_phone(request.data.get('phone_number'))
        if not phone_number or not re.fullmatch(r'\+?\d{10,15}', phone_number):
            return Response({"success": False, "error": "Valid phone number is required"}, status=status.HTTP_400_BAD_REQUEST)

        # 1. IP Rate Limiting (Max 15 requests per 10 mins per IP)
        client_ip = get_client_ip(request)
        if _atomic_cache_incr(f"otp_ip_{client_ip}", timeout=600) > 15:
            return Response(
                {"success": False, "error": "Too many requests from this IP address. Please try again later."},
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )

        # 2. Per-phone Cooldown (60 seconds)
        if not cache.add(f"otp_cooldown_{phone_number}", True, timeout=60):
            return Response(
                {"success": False, "error": "Please wait 60 seconds before requesting another OTP."},
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )

        # 3. Per-phone Hourly Throttle (Max 5 OTP requests per hour)
        if _atomic_cache_incr(f"otp_hourly_{phone_number}", timeout=3600) > 5:
            return Response(
                {"success": False, "error": "Hourly OTP limit exceeded for this number. Please try again later."},
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )

        # Generate a cryptographically secure 6-digit OTP
        otp = str(100000 + secrets.randbelow(900000))

        # Store OTP in cache for 5 minutes
        cache.set(f"otp_{phone_number}", otp, timeout=300)
        cache.set(f"otp_attempts_{phone_number}", 0, timeout=300)

        account_sid = os.environ.get('TWILIO_ACCOUNT_SID')
        auth_token = os.environ.get('TWILIO_AUTH_TOKEN')
        messaging_service_sid = os.environ.get('TWILIO_SERVICE_SID')

        if account_sid and auth_token and not account_sid.startswith('AC_fake'):
            try:
                client = Client(account_sid, auth_token)
                message = client.messages.create(
                    messaging_service_sid=messaging_service_sid,
                    body=f"Your Yetzo verification code is {otp}. Do not share this with anyone.",
                    to=phone_number,
                )
                return Response({"success": True, "message": "OTP sent successfully", "sid": message.sid})
            except Exception as e:
                return Response({"success": False, "error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        return Response({"success": True, "message": "OTP sent successfully (Simulated mode for testing)"})


class VerifyOTPView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        phone_number = normalize_phone(request.data.get('phone_number'))
        otp_input = str(request.data.get('otp', '')).strip()

        if not phone_number or not otp_input:
            return Response({"success": False, "error": "Phone number and OTP required"}, status=status.HTTP_400_BAD_REQUEST)

        # Atomic brute-force protection: max 5 attempts per OTP
        attempts_key = f"otp_attempts_{phone_number}"
        attempts = _atomic_cache_incr(attempts_key, timeout=300)
        if attempts > 5:
            cache.delete(f"otp_{phone_number}")
            return Response(
                {"success": False, "error": "Maximum verification attempts exceeded. Please request a new OTP."},
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )

        cached_otp = cache.get(f"otp_{phone_number}")
        if cached_otp and secrets.compare_digest(str(cached_otp), otp_input):
            cache.delete(f"otp_{phone_number}")
            cache.delete(attempts_key)

            customer_role, _ = Role.objects.get_or_create(
                name='CUSTOMER', defaults={'description': 'End-user customer'}
            )
            user, created = User.objects.get_or_create(
                phone=phone_number,
                defaults={'role': customer_role},
            )
            requested_portal = str(
                request.data.get('account_type')
                or request.data.get('portal')
                or request.data.get('role')
                or ''
            ).strip().upper()
            if requested_portal in ('PROFESSIONAL', 'PARTNER') and not user.is_staff:
                current_role_name = user.role.name if user.role else 'CUSTOMER'
                if created or current_role_name == 'CUSTOMER':
                    pro_role, _ = Role.objects.get_or_create(
                        name='PROFESSIONAL', defaults={'description': 'Service partner professional'}
                    )
                    user.role = pro_role
                    user.save(update_fields=['role'])
                from apps.professionals.models import ProfessionalProfile
                ProfessionalProfile.objects.get_or_create(user=user)
            if not user.is_active:
                return Response(
                    {"success": False, "error": "Account is suspended or inactive."},
                    status=status.HTTP_403_FORBIDDEN,
                )

            tokens = get_tokens_for_user(user)
            response_data = {
                **tokens,
                'user': UserSerializer(user).data,
            }
            return Response({"success": True, "data": response_data, "is_new_user": created}, status=status.HTTP_200_OK)

        remaining = max(0, 5 - attempts)
        return Response(
            {"success": False, "error": f"Invalid or expired OTP ({remaining} attempts remaining)"},
            status=status.HTTP_401_UNAUTHORIZED,
        )


class ResetPasswordWithOTPView(APIView):
    """Verify OTP and atomically reset password for an active account."""
    permission_classes = [AllowAny]

    def post(self, request):
        phone_number = normalize_phone(request.data.get('phone_number') or request.data.get('phone') or '')
        otp_input = str(request.data.get('otp', '')).strip()
        new_password = request.data.get('new_password') or request.data.get('password') or ''

        if not phone_number or not otp_input or not new_password:
            return Response(
                {"success": False, "error": "phone_number, otp, and new_password are required"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        attempts_key = f"otp_attempts_{phone_number}"
        cache.add(attempts_key, 0, timeout=300)
        try:
            attempts = cache.incr(attempts_key)
        except ValueError:
            cache.set(attempts_key, 1, timeout=300)
            attempts = 1

        if attempts > 5:
            return Response(
                {"success": False, "error": "Too many failed OTP attempts. Please request a new OTP."},
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )

        cached_otp = cache.get(f"otp_{phone_number}")
        if not cached_otp or not secrets.compare_digest(str(cached_otp), otp_input):
            remaining = max(0, 5 - attempts)
            return Response(
                {"success": False, "error": f"Invalid or expired OTP ({remaining} attempts remaining)"},
                status=status.HTTP_401_UNAUTHORIZED,
            )

        user = User.objects.filter(phone=phone_number, is_active=True).first()
        if not user:
            return Response(
                {"success": False, "error": "No active account found for this phone number."},
                status=status.HTTP_404_NOT_FOUND,
            )

        from django.contrib.auth.password_validation import validate_password
        from django.core.exceptions import ValidationError as DjangoValidationError
        try:
            validate_password(new_password, user=user)
        except DjangoValidationError as exc:
            return Response({"success": False, "error": " ".join(exc.messages)}, status=status.HTTP_400_BAD_REQUEST)

        cache.delete(f"otp_{phone_number}")
        cache.delete(attempts_key)
        user.set_password(new_password)
        user.save(update_fields=['password'])

        return Response({"success": True, "message": "Password reset successfully."})


class MeView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        serializer = UserSerializer(request.user)
        return Response({"success": True, "data": {"user": serializer.data}})

    def patch(self, request):
        user = request.user
        data = request.data if isinstance(request.data, dict) else {}
        update_fields = []
        full_name = str(data.get('full_name') or '').strip()
        if full_name:
            parts = full_name.split(None, 1)
            user.first_name = parts[0]
            user.last_name = parts[1] if len(parts) > 1 else ''
            update_fields.extend(['first_name', 'last_name'])
        if 'first_name' in data:
            user.first_name = str(data.get('first_name') or '').strip()
            if 'first_name' not in update_fields:
                update_fields.append('first_name')
        if 'last_name' in data:
            user.last_name = str(data.get('last_name') or '').strip()
            if 'last_name' not in update_fields:
                update_fields.append('last_name')
        if 'email' in data:
            new_email = str(data.get('email') or '').strip() or None
            if new_email and User.objects.filter(email__iexact=new_email).exclude(id=user.id).exists():
                return Response(
                    {"success": False, "error": "This email address is already linked to another account."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            user.email = new_email
            update_fields.append('email')
        if update_fields:
            user.save(update_fields=update_fields)
        if 'avatar_url' in data or 'profile_picture_url' in data:
            from apps.users.models import UserProfile
            avatar_val = data.get('avatar_url') or data.get('profile_picture_url') or None
            UserProfile.objects.update_or_create(user=user, defaults={'avatar_url': avatar_val})
        serializer = UserSerializer(user)
        return Response({"success": True, "data": {"user": serializer.data}})

    def put(self, request):
        return self.patch(request)
