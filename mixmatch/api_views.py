from rest_framework import generics
from rest_framework.permissions import IsAuthenticated

from .models import Outfit
from .api_serializers import OutfitSerializer
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response

from community.models import Post
from community.views import MAX_TAGS


class OutfitListCreateAPIView(generics.ListCreateAPIView):
    serializer_class = OutfitSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return Outfit.objects.filter(
            user=self.request.user
        )

    def perform_create(self, serializer):
        serializer.save(user=self.request.user)


class OutfitDetailAPIView(generics.RetrieveUpdateDestroyAPIView):
    serializer_class = OutfitSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return Outfit.objects.filter(
            user=self.request.user
        )

@api_view(["POST"])
@permission_classes([IsAuthenticated])
def share_outfit_api(request, pk):
    outfit = get_object_or_404(
        Outfit,
        pk=pk,
        user=request.user,
    )

    parts = [f"My outfit: {outfit.name}"]

    if outfit.notes:
        parts.append(outfit.notes)

    if outfit.tags:
        parts.append(
            " ".join(
                f"#{tag.lower()}"
                for tag in outfit.tags
            )
        )

    post = Post.objects.create(
        author=request.user,
        content="\n\n".join(parts)[:1000],
    )

    post.tagged_items.set(
        outfit.pieces[:MAX_TAGS]
    )

    return Response(
        {
            "id": post.id,
            "message": "Outfit shared.",
        },
        status=status.HTTP_201_CREATED,
    )