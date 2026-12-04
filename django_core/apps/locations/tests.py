from django.contrib.auth import get_user_model
from rest_framework import status
from rest_framework.test import APITestCase

from apps.locations.models import Address

User = get_user_model()


class LocationAddressEndpointTests(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(phone='+919666666666', email='loc@yetzo.test', password='Password123!')
        Address.objects.create(
            user=self.user, house_flat='B-2', street='MG Road', city='Bengaluru', state='Karnataka', pincode='560001'
        )
        self.client.force_authenticate(user=self.user)

    def test_list_addresses_does_not_crash(self):
        res = self.client.get('/api/v1/locations/addresses/')
        self.assertEqual(res.status_code, status.HTTP_200_OK)

    def test_websocket_routes_include_tracking_and_chat(self):
        from apps.locations.routing import websocket_urlpatterns
        patterns = [str(p.pattern) for p in websocket_urlpatterns]
        self.assertTrue(any('tracking' in p for p in patterns))
        self.assertTrue(any('chat' in p for p in patterns))
