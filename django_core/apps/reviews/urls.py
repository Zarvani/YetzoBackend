from django.urls import path
from .views import (
    ReviewListView, ReviewCreateView, WarrantyClaimCreateView,
    WarrantyClaimListView, WarrantyClaimDetailView,
)

urlpatterns = [
    path('', ReviewListView.as_view(), name='list-reviews'),
    path('create/', ReviewCreateView.as_view(), name='create-review'),
    path('warranty/claim/', WarrantyClaimCreateView.as_view(), name='create-warranty-claim'),
    path('warranty/claims/', WarrantyClaimListView.as_view(), name='list-warranty-claims'),
    path('warranty/claims/<uuid:id>/', WarrantyClaimDetailView.as_view(), name='detail-warranty-claim'),
]
