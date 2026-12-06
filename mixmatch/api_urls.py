from django.urls import path

from .api_views import (
    OutfitListCreateAPIView,
    OutfitDetailAPIView,
    share_outfit_api,
)

app_name = "mixmatch_api"

urlpatterns = [
    path(
        "",
        OutfitListCreateAPIView.as_view(),
        name="outfit_list_create",
    ),
    path(
        "<int:pk>/share/",
        share_outfit_api,
        name="share_outfit",
    ),
    path(
        "<int:pk>/",
        OutfitDetailAPIView.as_view(),
        name="outfit_detail",
    ),
]