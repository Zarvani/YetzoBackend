import os
import razorpay
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from django.conf import settings
from django.db import transaction
from rest_framework import generics, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.payments.models import Wallet, WalletTransaction
from apps.users.permissions import DISPATCH_ADMIN_ROLES, FINANCE_ADMIN_ROLES, has_role
from .models import Invoice, ProfessionalEarning, ProfessionalPayout
from .serializers import (
    InvoiceSerializer,
    ProfessionalEarningSerializer,
    ProfessionalPayoutSerializer,
)


class InvoiceDetailView(generics.RetrieveAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = InvoiceSerializer
    lookup_field = 'id'

    def get_queryset(self):
        if has_role(self.request.user, DISPATCH_ADMIN_ROLES + FINANCE_ADMIN_ROLES):
            return Invoice.objects.all()
        return Invoice.objects.filter(user=self.request.user)


class ProfessionalEarningsListView(generics.ListAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = ProfessionalEarningSerializer

    def get_queryset(self):
        if has_role(self.request.user, ('PROFESSIONAL', 'PARTNER')):
            return ProfessionalEarning.objects.filter(professional__user=self.request.user).order_by('-created_at')
        if has_role(self.request.user, FINANCE_ADMIN_ROLES):
            return ProfessionalEarning.objects.all().order_by('-created_at')
        return ProfessionalEarning.objects.none()


class ProfessionalPayoutRequestView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        if not has_role(request.user, ('PROFESSIONAL', 'PARTNER')):
            return Response({"error": "Only professionals can request payouts."}, status=status.HTTP_403_FORBIDDEN)

        raw_amount = request.data.get('amount')
        try:
            amount_dec = Decimal(str(raw_amount))
        except (InvalidOperation, TypeError, ValueError):
            return Response({"error": "Invalid payout amount."}, status=status.HTTP_400_BAD_REQUEST)

        if not amount_dec.is_finite() or amount_dec <= Decimal('0'):
            return Response({"error": "Payout amount must be positive."}, status=status.HTTP_400_BAD_REQUEST)

        amount_int = int(amount_dec.quantize(Decimal('1'), rounding=ROUND_HALF_UP))
        profile = getattr(request.user, 'professional_profile', None)
        if not profile:
            return Response({"error": "Professional profile not found."}, status=status.HTTP_404_NOT_FOUND)

        with transaction.atomic():
            wallet, _ = Wallet.objects.select_for_update().get_or_create(professional=profile)
            if amount_int > wallet.balance:
                return Response({"error": "Insufficient balance for payout."}, status=status.HTTP_400_BAD_REQUEST)

            linked_account_id = getattr(profile, 'razorpay_account_id', None)
            if not linked_account_id:
                return Response(
                    {"error": "Professional has no linked bank account or Razorpay Account ID configured."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            razorpay_key_id = os.environ.get('RAZORPAY_KEY_ID')
            razorpay_key_secret = os.environ.get('RAZORPAY_KEY_SECRET')
            if not (razorpay_key_id and razorpay_key_secret):
                return Response(
                    {"error": "Razorpay payout credentials not configured."},
                    status=status.HTTP_503_SERVICE_UNAVAILABLE,
                )

            try:
                client = razorpay.Client(auth=(razorpay_key_id, razorpay_key_secret))
                transfer = client.transfer.create({
                    "account": linked_account_id,
                    "amount": amount_int * 100,
                    "currency": "INR",
                    "notes": {"pro_id": str(profile.id)},
                })
            except Exception as e:
                return Response(
                    {"error": f"Razorpay Route Transfer Failed: {str(e)}"},
                    status=status.HTTP_502_BAD_GATEWAY,
                )

            wallet.balance -= amount_int
            wallet.save(update_fields=['balance', 'updated_at'])
            WalletTransaction.objects.create(
                wallet=wallet,
                transaction_type='DEBIT',
                amount=amount_int,
                reference_id=transfer['id'],
                description=f"Partner Payout Transfer {transfer['id']}",
            )
            payout = ProfessionalPayout.objects.create(
                professional=profile,
                amount=amount_int,
                status='PROCESSED',
                payout_reference=transfer['id'],
            )
            return Response(
                {"success": True, "data": ProfessionalPayoutSerializer(payout).data, "transfer": transfer},
                status=status.HTTP_201_CREATED,
            )
