from django.urls import re_path
from . import consumers

websocket_urlpatterns = [
    re_path(r'ws/tracking/(?P<booking_id>[a-zA-Z0-9\-]+)/$', consumers.TrackingConsumer.as_asgi()),
    re_path(r'ws/chat/(?P<booking_id>[a-zA-Z0-9\-]+)/$', consumers.BookingChatConsumer.as_asgi()),
]
