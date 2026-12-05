from django.urls import path
from .views import TicketListCreateView, TicketDetailView, TicketMessageListCreateView, PublicContactTicketView

urlpatterns = [
    path('public-contact/', PublicContactTicketView.as_view(), name='public-contact'),
    path('tickets/', TicketListCreateView.as_view(), name='ticket-list'),
    path('tickets/<uuid:id>/', TicketDetailView.as_view(), name='ticket-detail'),
    path('tickets/<uuid:ticket_id>/messages/', TicketMessageListCreateView.as_view(), name='ticket-messages'),
]
