import hashlib
import hmac
import json
from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.test import override_settings
from rest_framework import status
from rest_framework.test import APITestCase

from apps.bookings.models import Booking
from apps.locations.models import Address
from apps.payments.models import EscrowLedger, Payment
from apps.services.models import Category, Service

User = get_user_model()


class RazorpayWebhookEscrowTests(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(email="test2@yetzo.com", phone="+919999999998", password="Password123!")
        self.category = Category.objects.create(name="Cleaning", slug="cleaning")
        self.service = Service.objects.create(
            category=self.category, name="Deep Cleaning", slug="deep-cleaning", starting_price=1000, estimated_duration_minutes=120
        )
        self.address = Address.objects.create(
            user=self.user, house_flat="Flat 101", street="123 Test St", city="Testville", state="Karnataka", pincode="123456"
        )
        self.booking = Booking.objects.create(
            booking_reference="YZ-TEST-PAY",
            customer=self.user,
            service=self.service,
            address=self.address,
            status='PENDING_PAYMENT',
            total_amount=1000,
        )
        self.payment = Payment.objects.create(
            booking=self.booking, user=self.user, amount=1000, provider_order_id='order_test123', status='INITIATED'
        )
        self.webhook_url = '/api/v1/payments/webhook/'

    @override_settings()
    @patch('razorpay.Client')
    def test_webhook_creates_escrow_and_is_idempotent(self, mock_rzp_client):
        mock_rzp_client.return_value.utility.verify_webhook_signature.return_value = True
        payload = {
            "event": "payment.captured",
            "payload": {
                "payment": {
                    "entity": {
                        "id": "pay_test123",
                        "order_id": "order_test123",
                        "amount": 100000,
                        "currency": "INR",
                        "status": "captured",
                    }
                }
            },
        }
        with patch.dict('os.environ', {'RAZORPAY_WEBHOOK_SECRET': 'test_secret'}):
            res1 = self.client.post(self.webhook_url, data=payload, format='json', HTTP_X_RAZORPAY_SIGNATURE='valid_sig')
            res2 = self.client.post(self.webhook_url, data=payload, format='json', HTTP_X_RAZORPAY_SIGNATURE='valid_sig')

        self.assertEqual(res1.status_code, status.HTTP_200_OK)
        self.assertEqual(res2.status_code, status.HTTP_200_OK)
        self.payment.refresh_from_db()
        self.booking.refresh_from_db()
        self.assertEqual(self.payment.status, 'CAPTURED')
        self.assertEqual(self.booking.status, 'CONFIRMED')
        self.assertEqual(EscrowLedger.objects.filter(booking=self.booking, status='HELD').count(), 1)
