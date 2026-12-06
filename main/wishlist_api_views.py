from rest_framework import status
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from rest_framework.parsers import MultiPartParser, FormParser, JSONParser
from django.shortcuts import get_object_or_404

from .models import WishlistItem
from .views import COLOR_HEX_MAP
from closet.models import Item as ClosetItem


def serialize_wishlist_item(item, request, closet_items=None):
    if closet_items is None:
        closet_items = ClosetItem.objects.filter(
            user=item.user,
            category__iexact=item.category,
            color__iexact=item.color,
        )
    else:
        closet_items = [
            c for c in closet_items
            if c.category.lower() == item.category.lower()
            and c.color.lower() == item.color.lower()
        ]

    matched_items = [
        {
            "id": c.id,
            "name": c.name,
            "photo_url": request.build_absolute_uri(c.photo.url) if c.photo else "",
        }
        for c in closet_items
    ]

    price_int = int(item.price or 0)
    return {
        "id": item.id,
        "name": item.name,
        "category": item.category,
        "color": item.color,
        "color_hex": COLOR_HEX_MAP.get(item.color.capitalize(), "#3F6699"),
        "material": item.material or "",
        "brand": item.brand or "",
        "link": item.link or "",
        "price": price_int,
        "formatted_price": f"Rp {price_int:,.0f}".replace(",", "."),
        "photo_url": request.build_absolute_uri(item.photo.url) if item.photo else "",
        "style_tag": item.style_tag or "",
        "target_date": item.target_date.strftime("%Y-%m-%d") if item.target_date else None,
        "has_match": len(matched_items) > 0,
        "matched_items": matched_items,
        "created_at": item.created_at.isoformat(),
    }


class WishlistListCreateAPIView(APIView):
    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    def get(self, request):
        items = WishlistItem.objects.filter(user=request.user).order_by("-id")
        closet_items = list(ClosetItem.objects.filter(user=request.user))
        data = [serialize_wishlist_item(item, request, closet_items) for item in items]
        return Response(data, status=status.HTTP_200_OK)

    def post(self, request):
        name = request.data.get("name", "").strip()
        category = request.data.get("category", "").strip()
        color = request.data.get("color", "").strip()
        if not name or not category or not color:
            return Response(
                {"detail": "Name, category, and color are required."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        item = WishlistItem.objects.create(
            user=request.user,
            name=name,
            category=category,
            color=color,
            material=request.data.get("material", ""),
            brand=request.data.get("brand", ""),
            link=request.data.get("link", ""),
            price=request.data.get("price") or 0,
            style_tag=request.data.get("style_tag", ""),
            target_date=request.data.get("target_date") or None,
            photo=request.FILES.get("photo"),
        )
        return Response(
            serialize_wishlist_item(item, request),
            status=status.HTTP_201_CREATED,
        )


class WishlistDetailAPIView(APIView):
    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    def get(self, request, item_id):
        item = get_object_or_404(WishlistItem, pk=item_id, user=request.user)
        return Response(serialize_wishlist_item(item, request), status=status.HTTP_200_OK)

    def patch(self, request, item_id):
        item = get_object_or_404(WishlistItem, pk=item_id, user=request.user)
        for field in ["name", "category", "color", "material", "brand", "link", "style_tag"]:
            if field in request.data:
                setattr(item, field, request.data.get(field) or "")
        if "price" in request.data:
            item.price = request.data.get("price") or 0
        if "target_date" in request.data:
            item.target_date = request.data.get("target_date") or None
        if request.FILES.get("photo"):
            item.photo = request.FILES.get("photo")
        item.save()
        return Response(serialize_wishlist_item(item, request), status=status.HTTP_200_OK)

    def delete(self, request, item_id):
        item = get_object_or_404(WishlistItem, pk=item_id, user=request.user)
        item.delete()
        return Response({"status": "success"}, status=status.HTTP_200_OK)