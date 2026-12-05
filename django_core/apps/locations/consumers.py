import json
from urllib.parse import parse_qs
from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncWebsocketConsumer
from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework_simplejwt.tokens import AccessToken
from apps.bookings.models import Booking
from apps.users.permissions import DISPATCH_ADMIN_ROLES, has_role


class _AuthenticatedBookingConsumer(AsyncWebsocketConsumer):
    group_prefix = 'booking'

    async def connect(self):
        self.booking_id = self.scope['url_route']['kwargs']['booking_id']
        self.room_group_name = f'{self.group_prefix}_{self.booking_id}'
        self.user = await self._authenticate_user()

        if not self.user or not self.user.is_authenticated:
            await self.close(code=4001)
            return

        role = await self._authorize_booking_access(self.user, self.booking_id)
        if not role:
            await self.close(code=4003)
            return

        self.participant_role = role
        await self.channel_layer.group_add(self.room_group_name, self.channel_name)
        await self.accept()

    async def disconnect(self, close_code):
        if hasattr(self, 'room_group_name'):
            await self.channel_layer.group_discard(self.room_group_name, self.channel_name)

    @database_sync_to_async
    def _authenticate_user(self):
        scope_user = self.scope.get('user')
        if scope_user and scope_user.is_authenticated:
            return scope_user

        query_string = self.scope.get('query_string', b'').decode('utf-8')
        token = parse_qs(query_string).get('token', [None])[0]
        if not token:
            for header_name, header_val in self.scope.get('headers', []):
                if header_name == b'authorization':
                    decoded = header_val.decode('utf-8')
                    if decoded.startswith('Bearer '):
                        token = decoded.split(' ', 1)[1].strip()
                        break
        if not token:
            return None

        try:
            access = AccessToken(token)
            User = get_user_model()
            return User.objects.select_related('role').filter(id=access['user_id'], is_active=True).first()
        except Exception:
            return None

    @database_sync_to_async
    def _authorize_booking_access(self, user, booking_id):
        import uuid
        if has_role(user, DISPATCH_ADMIN_ROLES):
            return 'ADMIN'
        try:
            uuid.UUID(str(booking_id))
        except (ValueError, TypeError):
            return None
        booking = Booking.objects.select_related('assigned_professional').filter(id=booking_id).first()
        if not booking:
            return None
        if booking.assigned_professional and booking.assigned_professional.user_id == user.id:
            return 'PROFESSIONAL'
        if booking.customer_id == user.id:
            return 'CUSTOMER'
        return None


class TrackingConsumer(_AuthenticatedBookingConsumer):
    group_prefix = 'tracking'

    async def receive(self, text_data):
        if getattr(self, 'participant_role', None) not in ('PROFESSIONAL', 'ADMIN'):
            return
        try:
            data = json.loads(text_data)
            latitude = float(data.get('latitude'))
            longitude = float(data.get('longitude'))
        except (TypeError, ValueError, json.JSONDecodeError):
            return

        if not (-90.0 <= latitude <= 90.0 and -180.0 <= longitude <= 180.0):
            return

        await self.channel_layer.group_send(
            self.room_group_name,
            {
                'type': 'location_update',
                'latitude': latitude,
                'longitude': longitude,
            },
        )

    async def location_update(self, event):
        await self.send(text_data=json.dumps(event))

    async def status_update(self, event):
        await self.send(text_data=json.dumps(event))


class BookingChatConsumer(_AuthenticatedBookingConsumer):
    group_prefix = 'chat'

    async def receive(self, text_data):
        try:
            data = json.loads(text_data)
            raw_message = str(data.get('message', '')).strip()
        except (TypeError, ValueError, json.JSONDecodeError):
            return

        if not raw_message or len(raw_message) > 2000:
            return

        await self.channel_layer.group_send(
            self.room_group_name,
            {
                'type': 'chat_message',
                'message': raw_message,
                'sender_id': str(self.user.id),
                'sender_role': self.participant_role,
                'sender_channel': self.channel_name,
                'timestamp': timezone.now().isoformat(),
            },
        )

    async def chat_message(self, event):
        if event.get('sender_channel') == self.channel_name:
            return
        payload = {k: v for k, v in event.items() if k != 'sender_channel'}
        await self.send(text_data=json.dumps(payload))
