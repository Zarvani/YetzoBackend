from django.contrib.auth import get_user_model
from django.test import override_settings
from rest_framework import status
from rest_framework.test import APITestCase

from apps.users.models import Role

User = get_user_model()


class FraudAndRBACSecurityTests(APITestCase):
    def setUp(self):
        self.customer_role, _ = Role.objects.get_or_create(name='CUSTOMER')
        self.admin_role, _ = Role.objects.get_or_create(name='ADMIN')
        self.customer = User.objects.create_user(
            phone='+919111111111', email='cust@yetzo.test', password='Password123!', role=self.customer_role
        )
        self.admin = User.objects.create_user(
            phone='+919222222222', email='admin@yetzo.test', password='Password123!', role=self.admin_role, is_staff=True
        )

    def test_customer_cannot_trigger_fraud_webhook_ban(self):
        self.client.force_authenticate(user=self.customer)
        res = self.client.post(
            '/api/v1/fraud/webhooks/check/',
            {'user_id': str(self.admin.id), 'reason': 'abuse', 'risk_score': 99},
            format='json',
        )
        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)
        self.admin.refresh_from_db()
        self.assertTrue(self.admin.is_active)

    def test_customer_cannot_access_admin_endpoints(self):
        self.client.force_authenticate(user=self.customer)
        self.assertEqual(self.client.get('/api/v1/users/roles/').status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(self.client.get('/api/v1/users/admin/list/').status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(self.client.get('/api/v1/professionals/').status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(self.client.post('/api/v1/admin/services/', {'name': 'Hack'}).status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(self.client.post('/api/v1/locations/cities/', {'name': 'Hack', 'state': 'MH'}).status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(
            self.client.post('/api/v1/notifications/internal/send/', {'user_id': str(self.admin.id), 'title': 'Hi', 'body': 'Test'}).status_code,
            status.HTTP_403_FORBIDDEN,
        )

    @override_settings(DEBUG=True)
    def test_debug_magic_otp_is_disabled(self):
        res = self.client.post('/api/v1/auth/otp/verify/', {'phone_number': '+919111111111', 'otp': '123456'}, format='json')
        self.assertEqual(res.status_code, status.HTTP_401_UNAUTHORIZED)
