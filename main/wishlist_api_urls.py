from django.urls import path
from .wishlist_api_views import WishlistListCreateAPIView, WishlistDetailAPIView

urlpatterns = [
    path("", WishlistListCreateAPIView.as_view(), name="api_wishlist_list_create"),
    path("<int:item_id>/", WishlistDetailAPIView.as_view(), name="api_wishlist_detail"),
]
