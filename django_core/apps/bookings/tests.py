from django.test import TransactionTestCase
from django.contrib.auth import get_user_model
from rest_framework import status
from rest_framework.test import APIClient

from apps.bookings.models import Booking
from apps.bookings.tasks import dispatch_booking_to_professionals
from apps.locations.models import Address
from apps.professionals.models import ProfessionalProfile
from apps.services.models import Category, Service
from apps.users.models import Role

User = get_user_model()


class BookingStateAndDispatchTests(TransactionTestCase):
    def setUp(self):
        self.cust_role, _ = Role.objects.get_or_create(name='CUSTOMER')
        self.pro_role, _ = Role.objects.get_or_create(name='PROFESSIONAL')
        self.customer = User.objects.create_user(
            email="test@yetzo.com", phone="+919999999999", password="Password123!", role=self.cust_role
        )
        self.unverified_user = User.objects.create_user(
            email="unverified@yetzo.com", phone="+919888888888", password="Password123!", role=self.pro_role
        )
        self.unverified_pro = ProfessionalProfile.objects.create(
            user=self.unverified_user, kyc_status='APPLIED', is_online=True, current_status='ONLINE'
        )
        self.category = Category.objects.create(name="Cleaning", slug="cleaning")
        self.service = Service.objects.create(
            category=self.category, name="Deep Cleaning", slug="deep-cleaning", starting_price=1000, estimated_duration_minutes=120
        )
        self.address = Address.objects.create(
            user=self.customer, house_flat="Flat 101", street="123 Test St", city="Testville", state="Karnataka", pincode="123456"
        )
        self.client = APIClient()

    def test_customer_cannot_bypass_payment_to_completed(self):
        booking = Booking.objects.create(
            booking_reference="YZ-TEST-123",
            customer=self.customer,
            service=self.service,
            address=self.address,
            status='PENDING_PAYMENT',
            total_amount=1000,
            start_otp='1111',
            end_otp='2222',
        )
        self.client.force_authenticate(user=self.customer)
        res = self.client.patch(f'/api/v1/bookings/{booking.id}/status/', {'new_status': 'COMPLETED'}, format='json')
        self.assertIn(res.status_code, [status.HTTP_400_BAD_REQUEST, status.HTTP_403_FORBIDDEN])
        booking.refresh_from_db()
        self.assertEqual(booking.status, 'PENDING_PAYMENT')

    def test_dispatch_never_assigns_unverified_professional(self):
        booking = Booking.objects.create(
            booking_reference="YZ-TEST-UNV",
            customer=self.customer,
            service=self.service,
            address=self.address,
            status='SEARCHING',
            total_amount=1000,
            is_instant=True,
        )
        assigned = dispatch_booking_to_professionals(str(booking.id))
        self.assertFalse(assigned)
        booking.refresh_from_db()
        self.assertIsNone(booking.assigned_professional)
        self.assertEqual(booking.status, 'SEARCHING')
