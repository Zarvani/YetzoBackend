from django.urls import path
from .views import (
    AvailableSlotsView,
    ReserveSlotView,
    RecurringBookingListCreateView,
    RecurringBookingDetailView,
)

urlpatterns = [
    path('available/', AvailableSlotsView.as_view(), name='available-slots'),
    path('reserve/', ReserveSlotView.as_view(), name='reserve-slot'),
    path('recurring/', RecurringBookingListCreateView.as_view(), name='recurring-bookings'),
    path('recurring/<uuid:pk>/', RecurringBookingDetailView.as_view(), name='recurring-booking-detail'),
]
