from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework import generics, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from closet.models import Item, MANUAL_STATUS_CATEGORIES
from .api_serializers import ClosetItemSerializer, ClosetItemStatusSerializer


class ClosetItemListCreateAPIView(generics.ListCreateAPIView):
    serializer_class = ClosetItemSerializer
    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    def get_queryset(self):
        return Item.objects.filter(user=self.request.user)

    def perform_create(self, serializer):
        serializer.save(user=self.request.user)


class ClosetItemDetailAPIView(generics.RetrieveUpdateDestroyAPIView):
    serializer_class = ClosetItemSerializer
    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    def get_queryset(self):
        return Item.objects.filter(user=self.request.user)


class ClosetItemStatusAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, item_id):
        serializer = ClosetItemStatusSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        with transaction.atomic():
            item = get_object_or_404(
                Item.objects.select_for_update(), pk=item_id, user=request.user
            )
            if item.category not in MANUAL_STATUS_CATEGORIES:
                return Response(
                    {"error": "Status can only be changed manually for shoes and accessories."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            item.status = serializer.validated_data["status"]
            item.save(update_fields=["status"])

        return Response(ClosetItemSerializer(item, context={"request": request}).data)
