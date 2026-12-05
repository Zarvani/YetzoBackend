from rest_framework import serializers
from .models import SupportTicket, SupportMessage


class SupportMessageSerializer(serializers.ModelSerializer):
    class Meta:
        model = SupportMessage
        fields = '__all__'
        read_only_fields = ('ticket', 'sender', 'is_internal_note', 'created_at')


class SupportTicketSerializer(serializers.ModelSerializer):
    messages = serializers.SerializerMethodField()

    class Meta:
        model = SupportTicket
        fields = '__all__'
        read_only_fields = ('ticket_number', 'customer', 'created_at', 'updated_at')

    def update(self, instance, validated_data):
        from apps.users.permissions import DISPATCH_ADMIN_ROLES, has_role
        request = self.context.get('request') if hasattr(self, 'context') else None
        user = getattr(request, 'user', None)
        is_staff = bool(user and has_role(user, tuple(set(DISPATCH_ADMIN_ROLES + ('CUSTOMER_SUPPORT', 'SUPPORT')))))
        if not is_staff:
            validated_data.pop('status', None)
            validated_data.pop('assigned_agent', None)
        return super().update(instance, validated_data)

    def to_internal_value(self, data):
        mutable = data.copy() if hasattr(data, 'copy') else dict(data)
        raw_cat = str(mutable.get('category', '') or '').upper().strip()
        cat_alias = {
            'PRIVACY_DELETION': 'OTHER',
            'PAYOUT_ONBOARDING': 'PAYMENT',
            'SCOPE_CHANGE': 'BOOKING',
            'CUSTOMER_NO_SHOW': 'BOOKING',
            'DISPUTE': 'QUALITY',
            'PARTNER_OPS': 'PROFESSIONAL',
        }
        if raw_cat in cat_alias:
            mutable['category'] = cat_alias[raw_cat]
        elif not raw_cat:
            mutable['category'] = 'OTHER'
        if not mutable.get('subject'):
            mutable['subject'] = mutable.get('issue') or mutable.get('title') or 'Support Request'
        if 'bookingId' in mutable and not mutable.get('booking'):
            mutable['booking'] = mutable.get('bookingId')
        return super().to_internal_value(mutable)

    def get_messages(self, obj):
        visible_messages = obj.messages.filter(is_internal_note=False).order_by('created_at')
        return SupportMessageSerializer(visible_messages, many=True).data
