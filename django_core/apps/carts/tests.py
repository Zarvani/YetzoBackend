from django.contrib.auth import get_user_model
from rest_framework import status
from rest_framework.test import APITestCase

from apps.locations.models import Address
from apps.services.models import Category, Service

User = get_user_model()


class CartSecurityAndPricingTests(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(phone='+919777777777', email='cart@yetzo.test', password='Password123!')
        self.cat = Category.objects.create(name='Cleaning', slug='cleaning-cart')
        self.service = Service.objects.create(
            category=self.cat, name='Bathroom Clean', slug='bath-clean', starting_price=499, estimated_duration_minutes=60
        )
        self.address = Address.objects.create(
            user=self.user, house_flat='10A', street='Main St', city='Delhi', state='Delhi', pincode='110001'
        )
        self.client.force_authenticate(user=self.user)

    def test_client_cannot_spoof_price_or_negative_quantity(self):
        bad_qty = self.client.post(
            '/api/v1/carts/cart-items/',
            {'service': str(self.service.id), 'quantity': -5, 'unit_price': 1},
            format='json',
        )
        self.assertEqual(bad_qty.status_code, status.HTTP_400_BAD_REQUEST)

        ok = self.client.post(
            '/api/v1/carts/cart-items/',
            {'service': str(self.service.id), 'quantity': 1, 'unit_price': 1},
            format='json',
        )
        self.assertEqual(ok.status_code, status.HTTP_201_CREATED)
        self.assertEqual(ok.data['unit_price'], 499)

    def test_instant_cart_checkout_requires_payment(self):
        self.client.post('/api/v1/carts/cart-items/', {'service': str(self.service.id), 'quantity': 1}, format='json')
        res = self.client.post(
            '/api/v1/carts/cart/checkout/',
            {'address_id': str(self.address.id), 'is_instant': True},
            format='json',
        )
        self.assertEqual(res.status_code, status.HTTP_201_CREATED)
        self.assertEqual(res.data['data']['status'], 'PENDING_PAYMENT')
