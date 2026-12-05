from django.urls import path
from .views import (
    InvoiceListView,
    InvoiceDetailView,
    InvoiceByBookingView,
    ProfessionalEarningsListView,
    ProfessionalPayoutListView,
    ProfessionalPayoutRequestView,
)

urlpatterns = [
    path('invoices/', InvoiceListView.as_view(), name='invoice-list'),
    path('invoices/<uuid:id>/', InvoiceDetailView.as_view(), name='invoice-detail'),
    path('invoices/by-booking/<uuid:booking_id>/', InvoiceByBookingView.as_view(), name='invoice-by-booking'),
    path('earnings/', ProfessionalEarningsListView.as_view(), name='professional-earnings'),
    path('payouts/', ProfessionalPayoutListView.as_view(), name='payout-list'),
    path('payouts/request/', ProfessionalPayoutRequestView.as_view(), name='request-payout'),
]
