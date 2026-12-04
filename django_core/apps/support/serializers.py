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
        read_only_fields = ('ticket_number', 'customer', 'status', 'created_at', 'updated_at', 'assigned_agent')

    def get_messages(self, obj):
        visible_messages = obj.messages.filter(is_internal_note=False).order_by('created_at')
        return SupportMessageSerializer(visible_messages, many=True).data
