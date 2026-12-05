from rest_framework import generics, status
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.permissions import IsAuthenticated
from django.contrib.auth import get_user_model
from django.shortcuts import get_object_or_404
from apps.users.permissions import IsInternalWebhookOrAdmin
from .models import SafetyIncident, FraudFlag
from .serializers import SafetyIncidentSerializer, FraudFlagSerializer
import uuid

class ReportSafetyIncidentView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        data = request.data
        booking_id = data.get('booking_id')
        incident_type = data.get('incident_type')
        description = data.get('description')
        severity = str(data.get('severity') or 'HIGH').upper().strip()
        if severity not in ('LOW', 'MEDIUM', 'HIGH', 'CRITICAL'):
            severity = 'HIGH'

        if not incident_type or not description:
            return Response({"error": "Type and description are required"}, status=status.HTTP_400_BAD_REQUEST)

        if booking_id:
            try:
                uuid.UUID(str(booking_id))
            except (ValueError, TypeError):
                return Response({"error": "Invalid booking_id UUID"}, status=status.HTTP_400_BAD_REQUEST)

        incident = SafetyIncident.objects.create(
            incident_number=f"INC-{uuid.uuid4().hex[:8].upper()}",
            booking_id=booking_id or None,
            incident_type=incident_type,
            description=description,
            severity=severity,
            reported_by=request.user.id
        )

        # Dispatch in-app safety escalation alerts to active Ops & Admin staff
        from apps.notifications.models import Notification
        User = get_user_model()
        staff_ids = list(
            User.objects.filter(
                is_active=True,
                role__name__in=['ADMIN', 'SUPER_ADMIN', 'OPERATIONS_MANAGER', 'DISPATCHER', 'CUSTOMER_SUPPORT', 'OPS', 'SUPPORT'],
            ).values_list('id', flat=True)
        )
        if staff_ids:
            Notification.objects.bulk_create([
                Notification(
                    user_id=uid,
                    title=f"Safety Incident {incident.incident_number}",
                    body=f"{incident_type} reported on booking {booking_id or 'N/A'}",
                    channel='IN_APP',
                )
                for uid in staff_ids
            ])
        
        return Response({"success": True, "data": SafetyIncidentSerializer(incident).data}, status=status.HTTP_201_CREATED)

class FraudCheckWebhookView(APIView):
    """Internal webhook for payment gateway or rule engine to trigger fraud flags"""
    permission_classes = [IsInternalWebhookOrAdmin]

    def post(self, request):
        user_id = request.data.get('user_id')
        reason = request.data.get('reason')
        score = request.data.get('risk_score', 50)

        if not user_id or not reason:
            return Response({"error": "user_id and reason are required"}, status=status.HTTP_400_BAD_REQUEST)

        try:
            uuid.UUID(str(user_id))
        except (ValueError, TypeError):
            return Response({"error": "Invalid user_id UUID"}, status=status.HTTP_400_BAD_REQUEST)

        User = get_user_model()
        target_user = get_object_or_404(User, id=user_id)

        try:
            score_int = max(0, min(100, int(score)))
        except (TypeError, ValueError):
            return Response({"error": "risk_score must be an integer between 0 and 100"}, status=status.HTTP_400_BAD_REQUEST)

        flag = FraudFlag.objects.create(
            user_id=target_user.id,
            risk_score=score_int,
            reason=reason,
            status='OPEN'
        )
        
        return Response({"success": True, "flag_id": flag.id})
