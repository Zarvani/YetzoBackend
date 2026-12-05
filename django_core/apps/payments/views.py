import json
import os
import uuid
import razorpay
from django.conf import settings
from django.db import transaction
from rest_framework import generics, status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.bookings.models import Booking, BookingStatusHistory
from apps.bookings.views import _safe_dispatch_booking
from apps.users.permissions import IsFinanceAdmin, has_role, FINANCE_ADMIN_ROLES
from .models import EscrowLedger, Payment, Refund, Wallet, WalletTransaction
from .serializers import (
    PaymentSerializer,
    RefundSerializer,
    WalletSerializer,
    WalletTransactionSerializer,
)


class InitiatePaymentView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        booking_id = request.data.get('booking_id')
        payment_method = str(request.data.get('payment_method') or 'CARD').strip().upper()
        if payment_method == 'CASH':
            payment_method = 'COD'

        try:
            uuid.UUID(str(booking_id))
            booking = Booking.objects.get(id=booking_id, customer=request.user)
        except (Booking.DoesNotExist, ValueError, TypeError):
            return Response({"success": False, "error": "Booking not found."}, status=status.HTTP_404_NOT_FOUND)

        if booking.status != 'PENDING_PAYMENT':
            return Response(
                {"success": False, "error": f"Booking is in {booking.status} state, cannot initiate payment."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Cash on Delivery: confirm booking immediately without opening Razorpay
        if payment_method == 'COD':
            with transaction.atomic():
                locked_booking = Booking.objects.select_for_update().get(id=booking.id)
                if locked_booking.status != 'PENDING_PAYMENT':
                    return Response({"success": False, "error": "Booking already confirmed."}, status=status.HTTP_400_BAD_REQUEST)
                payment = Payment.objects.create(
                    booking=locked_booking,
                    user=request.user,
                    amount=locked_booking.total_amount,
                    provider_order_id=f"cod_{uuid.uuid4().hex[:14]}",
                    payment_method='COD',
                    status='AUTHORIZED',
                )
                old_status = locked_booking.status
                next_status = 'SEARCHING' if locked_booking.is_instant else 'CONFIRMED'
                locked_booking.status = next_status
                locked_booking.save(update_fields=['status', 'updated_at'])
                BookingStatusHistory.objects.create(
                    booking=locked_booking,
                    old_status=old_status,
                    new_status=next_status,
                    changed_by=request.user,
                    reason="Booking confirmed with Cash on Delivery",
                )
                if locked_booking.is_instant:
                    b_id = str(locked_booking.id)
                    transaction.on_commit(lambda: _safe_dispatch_booking(b_id))
            return Response({
                "success": True,
                "data": {
                    "payment": PaymentSerializer(payment).data,
                    "cod_confirmed": True,
                    "booking_status": next_status,
                },
            })

        # Wallet Payment: debit user wallet atomically
        if payment_method == 'WALLET':
            with transaction.atomic():
                locked_booking = Booking.objects.select_for_update().get(id=booking.id)
                if locked_booking.status != 'PENDING_PAYMENT':
                    return Response({"success": False, "error": "Booking already confirmed."}, status=status.HTTP_400_BAD_REQUEST)
                wallet, _ = Wallet.objects.select_for_update().get_or_create(user=request.user)
                if wallet.balance < locked_booking.total_amount:
                    return Response(
                        {"success": False, "error": "Insufficient wallet balance for this booking."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                wallet.balance -= locked_booking.total_amount
                wallet.save(update_fields=['balance', 'updated_at'])
                payment = Payment.objects.create(
                    booking=locked_booking,
                    user=request.user,
                    amount=locked_booking.total_amount,
                    provider_order_id=f"wal_{uuid.uuid4().hex[:14]}",
                    provider_transaction_id=f"wtx_{uuid.uuid4().hex[:12]}",
                    payment_method='WALLET',
                    status='CAPTURED',
                )
                WalletTransaction.objects.create(
                    wallet=wallet,
                    transaction_type='DEBIT',
                    amount=locked_booking.total_amount,
                    reference_id=str(locked_booking.id),
                    description=f"Wallet payment for {locked_booking.booking_reference}",
                )
                EscrowLedger.objects.get_or_create(
                    booking=locked_booking,
                    defaults={'payment': payment, 'amount_held': payment.amount, 'status': 'HELD'},
                )
                old_status = locked_booking.status
                next_status = 'SEARCHING' if locked_booking.is_instant else 'CONFIRMED'
                locked_booking.status = next_status
                locked_booking.save(update_fields=['status', 'updated_at'])
                BookingStatusHistory.objects.create(
                    booking=locked_booking,
                    old_status=old_status,
                    new_status=next_status,
                    changed_by=request.user,
                    reason="Paid via Yetzo Wallet",
                )
                if locked_booking.is_instant:
                    b_id = str(locked_booking.id)
                    transaction.on_commit(lambda: _safe_dispatch_booking(b_id))
            return Response({
                "success": True,
                "data": {
                    "payment": PaymentSerializer(payment).data,
                    "wallet_paid": True,
                    "booking_status": next_status,
                },
            })

        razorpay_key_id = os.environ.get('RAZORPAY_KEY_ID')
        razorpay_key_secret = os.environ.get('RAZORPAY_KEY_SECRET')

        order_amount = int(booking.total_amount) * 100
        order_currency = 'INR'
        order_receipt = f"receipt_{booking.booking_reference}"

        if razorpay_key_id and razorpay_key_secret:
            try:
                client = razorpay.Client(auth=(razorpay_key_id, razorpay_key_secret))
                razorpay_order = client.order.create(
                    dict(amount=order_amount, currency=order_currency, receipt=order_receipt)
                )
                provider_order_id = razorpay_order['id']
            except Exception as e:
                return Response(
                    {"success": False, "error": f"Payment gateway error: {str(e)}"},
                    status=status.HTTP_502_BAD_GATEWAY,
                )
        elif settings.DEBUG:
            provider_order_id = f"order_sim_{uuid.uuid4().hex[:14]}"
            razorpay_key_id = "rzp_test_simulated"
        else:
            return Response(
                {"success": False, "error": "Payment gateway credentials not configured."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        payment = Payment.objects.create(
            booking=booking,
            user=request.user,
            amount=booking.total_amount,
            provider_order_id=provider_order_id,
            payment_method=payment_method,
            status='INITIATED',
        )

        serializer = PaymentSerializer(payment)
        return Response({
            "success": True,
            "data": {
                "payment": serializer.data,
                "provider_order_id": provider_order_id,
                "razorpay_key_id": razorpay_key_id,
                "amount": order_amount,
                "currency": order_currency,
            },
        })


class PaymentWebhookView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        webhook_signature = request.headers.get('X-Razorpay-Signature')
        if not webhook_signature:
            return Response({"success": False, "error": "Missing webhook signature"}, status=status.HTTP_401_UNAUTHORIZED)

        razorpay_key_id = os.environ.get('RAZORPAY_KEY_ID')
        razorpay_key_secret = os.environ.get('RAZORPAY_KEY_SECRET')
        webhook_secret = os.environ.get('RAZORPAY_WEBHOOK_SECRET')
        if not webhook_secret:
            return Response(
                {"success": False, "error": "Webhook secret not configured"},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        client = razorpay.Client(auth=(razorpay_key_id or '', razorpay_key_secret or ''))
        try:
            client.utility.verify_webhook_signature(request.body.decode('utf-8'), webhook_signature, webhook_secret)
        except Exception:
            return Response({"success": False, "error": "Invalid signature"}, status=status.HTTP_400_BAD_REQUEST)

        try:
            event = json.loads(request.body)
        except json.JSONDecodeError:
            return Response({"success": False, "error": "Malformed JSON payload"}, status=status.HTTP_400_BAD_REQUEST)

        event_type = event.get('event')
        if event_type not in ('payment.captured', 'payment.failed'):
            return Response({"success": True, "message": "Event ignored"})

        payment_entity = event.get('payload', {}).get('payment', {}).get('entity', {})
        provider_order_id = payment_entity.get('order_id')
        provider_transaction_id = payment_entity.get('id')
        captured_paise = payment_entity.get('amount')
        captured_currency = payment_entity.get('currency', 'INR')
        payment_status = 'SUCCESS' if event_type == 'payment.captured' else 'FAILED'

        with transaction.atomic():
            try:
                payment = Payment.objects.select_for_update().select_related('booking').get(
                    provider_order_id=provider_order_id
                )
            except Payment.DoesNotExist:
                return Response({"success": False, "error": "Payment not found"}, status=status.HTTP_404_NOT_FOUND)

            if payment.status in ('CAPTURED', 'FAILED', 'REFUNDED'):
                return Response({"success": True, "message": "Webhook already processed"})

            if payment_status == 'SUCCESS':
                if captured_paise is not None and int(captured_paise) != int(payment.amount) * 100:
                    return Response(
                        {"success": False, "error": "Captured amount mismatch"},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                if captured_currency != payment.currency:
                    return Response(
                        {"success": False, "error": "Captured currency mismatch"},
                        status=status.HTTP_400_BAD_REQUEST,
                    )

                payment.status = 'CAPTURED'
                payment.provider_transaction_id = provider_transaction_id
                payment.save(update_fields=['status', 'provider_transaction_id', 'updated_at'])

                booking = Booking.objects.select_for_update().get(id=payment.booking_id)
                old_status = booking.status
                new_booking_status = 'SEARCHING' if booking.is_instant else 'CONFIRMED'
                booking.status = new_booking_status
                booking.save(update_fields=['status', 'updated_at'])

                EscrowLedger.objects.get_or_create(
                    booking=booking,
                    defaults={
                        'payment': payment,
                        'amount_held': payment.amount,
                        'status': 'HELD',
                    },
                )

                BookingStatusHistory.objects.create(
                    booking=booking,
                    old_status=old_status,
                    new_status=new_booking_status,
                    changed_by=payment.user,
                    reason="Payment captured via Razorpay webhook",
                )

                if booking.is_instant:
                    b_id = str(booking.id)
                    transaction.on_commit(lambda: _safe_dispatch_booking(b_id))
            else:
                payment.status = 'FAILED'
                payment.provider_transaction_id = provider_transaction_id
                payment.save(update_fields=['status', 'provider_transaction_id', 'updated_at'])

        return Response({"success": True})


class VerifyPaymentView(APIView):
    """Client callback verification endpoint verifying Razorpay HMAC signature and transitioning booking status."""
    permission_classes = [IsAuthenticated]

    def post(self, request):
        booking_id = request.data.get('booking_id')
        provider_order_id = request.data.get('razorpay_order_id') or request.data.get('provider_order_id')
        provider_payment_id = request.data.get('razorpay_payment_id') or request.data.get('provider_transaction_id')
        signature = request.data.get('razorpay_signature')

        if not booking_id or not provider_order_id:
            return Response(
                {"success": False, "error": "booking_id and razorpay_order_id are required."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            uuid.UUID(str(booking_id))
        except (ValueError, TypeError):
            return Response({"success": False, "error": "Invalid booking_id."}, status=status.HTTP_400_BAD_REQUEST)

        with transaction.atomic():
            payment = (
                Payment.objects.select_for_update()
                .select_related('booking')
                .filter(booking_id=booking_id, user=request.user, provider_order_id=provider_order_id)
                .first()
            )
            if not payment:
                return Response({"success": False, "error": "Payment record not found."}, status=status.HTTP_404_NOT_FOUND)

            if payment.status == 'CAPTURED':
                return Response({
                    "success": True,
                    "data": {"payment": PaymentSerializer(payment).data, "booking_status": payment.booking.status},
                })

            razorpay_key_id = os.environ.get('RAZORPAY_KEY_ID')
            razorpay_key_secret = os.environ.get('RAZORPAY_KEY_SECRET')
            if not (settings.DEBUG and str(provider_order_id).startswith('order_sim_')):
                if not (razorpay_key_id and razorpay_key_secret and provider_payment_id and signature):
                    return Response(
                        {"success": False, "error": "Missing Razorpay payment signature or gateway keys."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                client = razorpay.Client(auth=(razorpay_key_id, razorpay_key_secret))
                try:
                    client.utility.verify_payment_signature({
                        'razorpay_order_id': provider_order_id,
                        'razorpay_payment_id': provider_payment_id,
                        'razorpay_signature': signature,
                    })
                except Exception:
                    return Response({"success": False, "error": "Invalid Razorpay signature."}, status=status.HTTP_400_BAD_REQUEST)

            payment.status = 'CAPTURED'
            payment.provider_transaction_id = provider_payment_id or f"pay_sim_{uuid.uuid4().hex[:12]}"
            payment.save(update_fields=['status', 'provider_transaction_id', 'updated_at'])

            booking = Booking.objects.select_for_update().get(id=payment.booking_id)
            if booking.status == 'PENDING_PAYMENT':
                old_status = booking.status
                next_status = 'SEARCHING' if booking.is_instant else 'CONFIRMED'
                booking.status = next_status
                booking.save(update_fields=['status', 'updated_at'])
                BookingStatusHistory.objects.create(
                    booking=booking,
                    old_status=old_status,
                    new_status=next_status,
                    changed_by=request.user,
                    reason="Payment verified by client callback",
                )
                if booking.is_instant:
                    b_id = str(booking.id)
                    transaction.on_commit(lambda: _safe_dispatch_booking(b_id))

            EscrowLedger.objects.get_or_create(
                booking=booking,
                defaults={'payment': payment, 'amount_held': payment.amount, 'status': 'HELD'},
            )

        return Response({
            "success": True,
            "data": {"payment": PaymentSerializer(payment).data, "booking_status": booking.status},
        })


class WalletView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if has_role(request.user, ('PROFESSIONAL', 'PARTNER')):
            profile = getattr(request.user, 'professional_profile', None)
            if profile:
                wallet, _ = Wallet.objects.prefetch_related('transactions').get_or_create(professional=profile)
            else:
                wallet, _ = Wallet.objects.prefetch_related('transactions').get_or_create(user=request.user)
        else:
            wallet, _ = Wallet.objects.prefetch_related('transactions').get_or_create(user=request.user)
        serializer = WalletSerializer(wallet)
        return Response({"success": True, "data": serializer.data})


class WalletTransactionListView(generics.ListAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = WalletTransactionSerializer

    def get_queryset(self):
        if has_role(self.request.user, ('PROFESSIONAL', 'PARTNER')):
            profile = getattr(self.request.user, 'professional_profile', None)
            if profile:
                wallet, _ = Wallet.objects.get_or_create(professional=profile)
            else:
                wallet, _ = Wallet.objects.get_or_create(user=self.request.user)
        else:
            wallet, _ = Wallet.objects.get_or_create(user=self.request.user)
        return WalletTransaction.objects.filter(wallet=wallet)


class RefundListView(generics.ListAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = RefundSerializer

    def get_queryset(self):
        user = self.request.user
        if has_role(user, FINANCE_ADMIN_ROLES):
            return Refund.objects.select_related('payment', 'payment__booking').all().order_by('-created_at')
        return Refund.objects.select_related('payment', 'payment__booking').filter(payment__user=user).order_by('-created_at')


class RefundProcessView(APIView):
    permission_classes = [IsFinanceAdmin]

    def post(self, request, id):
        with transaction.atomic():
            try:
                refund = Refund.objects.select_for_update().select_related('payment', 'payment__booking').get(id=id)
            except Refund.DoesNotExist:
                return Response({"success": False, "error": "Refund record not found."}, status=status.HTTP_404_NOT_FOUND)

            if refund.status == 'PROCESSED':
                return Response(
                    {"success": True, "message": "Refund already processed.", "data": RefundSerializer(refund).data}
                )

            payment = Payment.objects.select_for_update().get(id=refund.payment_id)
            escrow = EscrowLedger.objects.select_for_update().filter(booking=payment.booking).first()
            if escrow and escrow.status == 'RELEASED':
                return Response(
                    {"success": False, "error": "Escrow already released to professional; manual clawback required."},
                    status=status.HTTP_409_CONFLICT,
                )

            razorpay_key_id = os.environ.get('RAZORPAY_KEY_ID')
            razorpay_key_secret = os.environ.get('RAZORPAY_KEY_SECRET')
            if razorpay_key_id and razorpay_key_secret and payment.provider_transaction_id and not str(
                payment.provider_order_id or ''
            ).startswith('order_sim_'):
                try:
                    client = razorpay.Client(auth=(razorpay_key_id, razorpay_key_secret))
                    rzp_refund = client.payment.refund(
                        payment.provider_transaction_id,
                        {"amount": int(refund.amount) * 100},
                    )
                    refund.provider_refund_id = rzp_refund['id']
                except Exception as e:
                    return Response(
                        {"success": False, "error": f"Razorpay refund failed: {str(e)}"},
                        status=status.HTTP_502_BAD_GATEWAY,
                    )
            elif settings.DEBUG:
                refund.provider_refund_id = f"rfnd_sim_{uuid.uuid4().hex[:12]}"
            else:
                return Response(
                    {"success": False, "error": "Razorpay refund cannot execute without live payment credentials and transaction ID."},
                    status=status.HTTP_503_SERVICE_UNAVAILABLE,
                )

            refund.status = 'PROCESSED'
            refund.save(update_fields=['status', 'provider_refund_id'])

            payment.status = 'REFUNDED'
            payment.save(update_fields=['status', 'updated_at'])

            booking = Booking.objects.select_for_update().get(id=payment.booking_id)
            old_booking_status = booking.status
            booking.status = 'REFUNDED'
            booking.save(update_fields=['status', 'updated_at'])
            BookingStatusHistory.objects.create(
                booking=booking,
                old_status=old_booking_status,
                new_status='REFUNDED',
                changed_by=request.user,
                reason=refund.reason or 'Refund processed',
            )

            if escrow and escrow.status == 'HELD':
                escrow.status = 'REFUNDED'
                escrow.save(update_fields=['status', 'updated_at'])

            # Record customer wallet credit when refunding to wallet or tracking simulated refund
            if payment.payment_method == 'WALLET' or str(refund.provider_refund_id).startswith('rfnd_sim_'):
                customer_wallet, _ = Wallet.objects.select_for_update().get_or_create(user=payment.user)
                WalletTransaction.objects.create(
                    wallet=customer_wallet,
                    transaction_type='CREDIT',
                    amount=refund.amount,
                    reference_id=str(refund.id),
                    description=f"Escrow Refund for Booking #{str(payment.booking.id)[:8].upper()}",
                )
                customer_wallet.balance += refund.amount
                customer_wallet.save(update_fields=['balance', 'updated_at'])

            return Response({"success": True, "data": RefundSerializer(refund).data})
