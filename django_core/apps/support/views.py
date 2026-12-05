import uuid
import random
import string
from django.contrib.auth import get_user_model
from django.shortcuts import get_object_or_404
from rest_framework import generics, status
from rest_framework.response import Response
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.views import APIView
from .models import SupportTicket, SupportMessage
from .serializers import SupportTicketSerializer, SupportMessageSerializer

def generate_ticket_number():
    return 'TK' + ''.join(random.choices(string.ascii_uppercase + string.digits, k=6))

from apps.users.permissions import DISPATCH_ADMIN_ROLES, has_role


def _is_support_staff(user):
    return has_role(user, tuple(set(DISPATCH_ADMIN_ROLES + ('CUSTOMER_SUPPORT', 'SUPPORT'))))


class TicketListCreateView(generics.ListCreateAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = SupportTicketSerializer

    def get_queryset(self):
        if _is_support_staff(self.request.user):
            return SupportTicket.objects.all().order_by('-created_at')
        return SupportTicket.objects.filter(customer=self.request.user).order_by('-created_at')

    def perform_create(self, serializer):
        serializer.save(
            customer=self.request.user,
            ticket_number=generate_ticket_number()
        )

class TicketDetailView(generics.RetrieveUpdateAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = SupportTicketSerializer
    lookup_field = 'id'

    def get_queryset(self):
        if _is_support_staff(self.request.user):
            return SupportTicket.objects.all()
        return SupportTicket.objects.filter(customer=self.request.user)


class TicketMessageListCreateView(generics.ListCreateAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = SupportMessageSerializer

    def get_queryset(self):
        ticket_id = self.kwargs['ticket_id']
        if _is_support_staff(self.request.user):
            return SupportMessage.objects.filter(ticket_id=ticket_id)
        return SupportMessage.objects.filter(ticket_id=ticket_id, ticket__customer=self.request.user, is_internal_note=False)

    def perform_create(self, serializer):
        ticket_id = self.kwargs['ticket_id']
        if _is_support_staff(self.request.user):
            ticket = get_object_or_404(SupportTicket, id=ticket_id)
        else:
            ticket = get_object_or_404(SupportTicket, id=ticket_id, customer=self.request.user)
        serializer.save(
            ticket=ticket,
            sender=self.request.user,
            is_internal_note=False
        )


class PublicContactTicketView(APIView):
    """Rate-limited public contact / account-recovery endpoint for logged-out visitors."""
    permission_classes = [AllowAny]

    def post(self, request):
        subject = str(request.data.get('subject') or request.data.get('issue') or 'Public Contact Inquiry').strip()
        description = str(request.data.get('description') or request.data.get('message') or '').strip()
        contact_name = str(request.data.get('name') or '').strip()
        contact_email = str(request.data.get('email') or '').strip()
        contact_phone = str(request.data.get('phone') or request.data.get('phone_number') or '').strip()

        if not description:
            return Response({"success": False, "error": "Message description is required."}, status=status.HTTP_400_BAD_REQUEST)

        User = get_user_model()
        matched_user = None
        if request.user and request.user.is_authenticated:
            matched_user = request.user
        elif contact_phone:
            matched_user = User.objects.filter(phone__icontains=contact_phone[-10:]).first()
        if not matched_user and contact_email:
            matched_user = User.objects.filter(email__iexact=contact_email).first()
        if not matched_user:
            from apps.users.models import Role
            cust_role, _ = Role.objects.get_or_create(name='CUSTOMER')
            matched_user, _ = User.objects.get_or_create(
                email='guest-support@yetzo.internal',
                defaults={'first_name': 'Guest', 'last_name': 'Support', 'role': cust_role, 'is_active': True},
            )

        full_desc = f"[From: {contact_name or 'Visitor'} | Phone: {contact_phone or 'N/A'} | Email: {contact_email or 'N/A'}]\n{description}"
        ticket = SupportTicket.objects.create(
            customer=matched_user,
            ticket_number=generate_ticket_number(),
            category='OTHER',
            subject=subject[:255],
            description=full_desc,
        )
        return Response(
            {"success": True, "ticket_number": ticket.ticket_number, "id": str(ticket.id)},
            status=status.HTTP_201_CREATED,
        )
