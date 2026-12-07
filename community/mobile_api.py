from django.db import transaction
from datetime import timedelta
import json

from django.contrib.auth import get_user_model
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status
from rest_framework.authentication import TokenAuthentication
from rest_framework.decorators import (
    api_view,
    authentication_classes,
    parser_classes,
    permission_classes,
)
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from closet.models import Item
from community.models import Comment, CommunityProfile, Follow, Post, PostImage
from community.notifications import notify_follow, notify_like, notify_mentions, notify_reply, undo_follow, undo_like
from community.views import MAX_PHOTOS, MAX_TAGS, check_photos, toggle_user
from restyle.image_processing import optimize_image_upload


def _absolute_file(request, file_field):
    if not file_field:
        return None
    try:
        return request.build_absolute_uri(file_field.url)
    except (ValueError, AttributeError):
        return None


def _profile_photo(request, user):
    profile = getattr(user, "community_profile", None)
    return _absolute_file(request, profile.photo) if profile else None



def _item_data(request, item):
    return {
        "id": item.id,
        "name": item.name,
        "category": item.get_category_display(),
        "category_key": item.category,
        "color": item.get_color_display(),
        "color_key": item.color,
        "color_hex": item.color_hex,
        "material": item.get_material_display() if item.material else "",
        "styles": item.styles or [],
        "store": item.store or "",
        "purchase_link": item.purchase_link or "",
        "photo_url": _absolute_file(request, item.photo),
        "owner_username": item.user.username,
    }


def _comment_data(request, comment, user):
    return {
        "id": comment.id,
        "post_id": comment.post_id,
        "parent_id": comment.parent_id,
        "author_username": comment.author.username,
        "author_avatar_url": _profile_photo(request, comment.author),
        "content": comment.content,
        "photo_url": _absolute_file(request, comment.photo),
        "created_at": comment.created_at.isoformat(),
        "likes_count": comment.likes.count(),
        "is_liked": user.is_authenticated and comment.likes.filter(pk=user.pk).exists(),
        "tagged_items": [_item_data(request, item) for item in comment.tagged_items.all()],
        "replies": [
            {
                "id": reply.id,
                "post_id": reply.post_id,
                "parent_id": reply.parent_id,
                "author_username": reply.author.username,
                "author_avatar_url": _profile_photo(request, reply.author),
                "content": reply.content,
                "photo_url": _absolute_file(request, reply.photo),
                "created_at": reply.created_at.isoformat(),
                "likes_count": reply.likes.count(),
                "is_liked": user.is_authenticated and reply.likes.filter(pk=user.pk).exists(),
                "tagged_items": [_item_data(request, item) for item in reply.tagged_items.all()],
                "replies": [],
            }
            for reply in comment.replies.select_related("author").prefetch_related("likes", "tagged_items")
        ],
    }


def _post_data(request, post):
    user = request.user
    return {
        "id": post.id,
        "author_id": post.author_id,
        "author_username": post.author.username,
        "author_avatar_url": _profile_photo(request, post.author),
        "content": post.content,
        "created_at": post.created_at.isoformat(),
        "likes_count": post.likes.count(),
        "comments_count": post.comments.count(),
        "is_liked": user.is_authenticated and post.likes.filter(pk=user.pk).exists(),
        "is_saved": user.is_authenticated and post.saved_by.filter(pk=user.pk).exists(),
        "images": [
            {"id": image.id, "url": _absolute_file(request, image.image)}
            for image in post.images.all()
        ],
        "tagged_items": [_item_data(request, item) for item in post.tagged_items.all()],
    }


def _list_values(data, key):
    if hasattr(data, "getlist"):
        values = data.getlist(key)
    else:
        value = data.get(key, [])
        values = value if isinstance(value, list) else [value] if value else []
    if len(values) == 1 and isinstance(values[0], str) and values[0].startswith("["):
        try:
            decoded = json.loads(values[0])
            if isinstance(decoded, list):
                return decoded
        except json.JSONDecodeError:
            pass
    return values


def _owned_tags(request, data):
    values = _list_values(data, "tagged_items")
    ids = [int(value) for value in values if str(value).isdigit()]
    if len(ids) > MAX_TAGS:
        return None, "You can tag up to 5 closet items."
    items = Item.objects.filter(user=request.user, id__in=ids)
    if items.count() != len(set(ids)):
        return None, "One or more tagged items are unavailable in your closet."
    return items, None


@api_view(["GET", "POST"])
@authentication_classes([TokenAuthentication])
@permission_classes([AllowAny])
@parser_classes([JSONParser, MultiPartParser, FormParser])
def mobile_post_list(request):
    if request.method == "POST":
        if not request.user.is_authenticated:
            return Response({"detail": "Authentication required."}, status=status.HTTP_401_UNAUTHORIZED)
        content = str(request.data.get("content", "")).strip()
        if not content or len(content) > 1000:
            return Response({"content": "Write something (up to 1000 characters)."}, status=status.HTTP_400_BAD_REQUEST)
        photos = request.FILES.getlist("photos")
        photo_error = check_photos(photos)
        if photo_error:
            return Response({"photos": photo_error}, status=status.HTTP_400_BAD_REQUEST)
        tagged_items, error = _owned_tags(request, request.data)
        if error:
            return Response({"tagged_items": error}, status=status.HTTP_400_BAD_REQUEST)
        post = Post.objects.create(author=request.user, content=content)
        post.tagged_items.set(tagged_items)
        for photo in photos:
            PostImage.objects.create(post=post, image=optimize_image_upload(photo))
        notify_mentions(request.user, post)
        return Response(_post_data(request, post), status=status.HTTP_201_CREATED)

    posts = Post.objects.select_related("author").prefetch_related(
        "images", "tagged_items", "likes", "saved_by", "comments"
    )
    tab = request.query_params.get("tab", "for-you")
    if tab == "following":
        if not request.user.is_authenticated:
            return Response({"detail": "Authentication required."}, status=status.HTTP_401_UNAUTHORIZED)
        followed_ids = Follow.objects.filter(follower=request.user).values_list("followed_id", flat=True)
        posts = posts.filter(author_id__in=followed_ids)
    elif tab == "mine":
        if not request.user.is_authenticated:
            return Response({"detail": "Authentication required."}, status=status.HTTP_401_UNAUTHORIZED)
        posts = posts.filter(author=request.user)
    elif tab == "saved":
        if not request.user.is_authenticated:
            return Response({"detail": "Authentication required."}, status=status.HTTP_401_UNAUTHORIZED)
        posts = posts.filter(saved_by=request.user)
    query = request.query_params.get("q", "").strip()
    if query:
        posts = posts.filter(
            Q(content__icontains=query)
            | Q(author__username__icontains=query)
            | Q(tagged_items__name__icontains=query)
        ).distinct()
    return Response({"posts": [_post_data(request, post) for post in posts[:50]]})


@api_view(["GET", "PATCH", "DELETE"])
@authentication_classes([TokenAuthentication])
@permission_classes([AllowAny])
@parser_classes([JSONParser, MultiPartParser, FormParser])
def mobile_post_detail(request, post_id):
    post = get_object_or_404(
        Post.objects.select_related("author").prefetch_related(
            "images",
            "tagged_items",
            "likes",
            "saved_by",
            "comments__author",
            "comments__replies__author",
        ),
        id=post_id,
    )

    # Authentication for update and delete.
    if request.method in ("PATCH", "DELETE"):
        if not request.user.is_authenticated:
            return Response(
                {"detail": "Authentication required."},
                status=status.HTTP_401_UNAUTHORIZED,
            )

    # UPDATE POST
    if request.method == "PATCH":

        # Only the author can edit the post.
        if post.author_id != request.user.id:
            return Response(
                {"detail": "You can only edit your own posts."},
                status=status.HTTP_403_FORBIDDEN,
            )

        old_content = post.content

        content = request.data.get("content", post.content)

        if not isinstance(content, str):
            return Response(
                {"content": "Content must be text."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        content = content.strip()

        if not content or len(content) > 1000:
            return Response(
                {"content": "Write something (up to 1000 characters)."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Only update tags when explicitly provided.
        tagged_items = None

        if "tagged_items" in request.data:
            tagged_items, error = _owned_tags(
                request,
                request.data,
            )

            if error:
                return Response(
                    {"tagged_items": error},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        # Existing photos selected for removal.
        remove_values = _list_values(
            request.data,
            "remove_photos",
        )

        if any(not str(value).isdigit() for value in remove_values):
            return Response(
                {"remove_photos": "Invalid photo ID."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        remove_ids = {int(value) for value in remove_values}

        photos_to_remove = post.images.filter(
            id__in=remove_ids,
        )

        if photos_to_remove.count() != len(remove_ids):
            return Response(
                {"remove_photos": "Invalid photo selection."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Newly uploaded photos.
        new_photos = request.FILES.getlist("photos")

        photo_total = (
            post.images.count()
            - photos_to_remove.count()
            + len(new_photos)
        )

        if photo_total > MAX_PHOTOS:
            return Response(
                {
                    "photos":
                    f"You can add up to {MAX_PHOTOS} photos per post."
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        photo_error = check_photos(new_photos)

        if photo_error:
            return Response(
                {"photos": photo_error},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Save validated changes together.
        with transaction.atomic():
            post.content = content
            post.save(update_fields=["content", "updated_at"])

            if tagged_items is not None:
                post.tagged_items.set(tagged_items)

            photos_to_remove.delete()

            for photo in new_photos:
                PostImage.objects.create(
                    post=post,
                    image=optimize_image_upload(photo),
                )

            notify_mentions(
                request.user,
                post,
                old_text=old_content,
            )

        # Reload to avoid returning stale prefetched data.
        post.refresh_from_db()

        return Response(
            _post_data(request, post),
            status=status.HTTP_200_OK,
        )

    # DELETE POST
    if request.method == "DELETE":
        if (
            post.author_id != request.user.id
            and not request.user.is_staff
        ):
            return Response(
                {"detail": "You can only delete your own posts."},
                status=status.HTTP_403_FORBIDDEN,
            )

        post.delete()

        return Response(
            status=status.HTTP_204_NO_CONTENT,
        )

    # READ POST AND COMMENTS
    result = _post_data(request, post)

    result["comments"] = [
        _comment_data(request, comment, request.user)
        for comment in post.comments.filter(
            parent__isnull=True
        ).select_related("author").prefetch_related(
            "likes",
            "tagged_items",
            "replies__author",
            "replies__likes",
            "replies__tagged_items",
        )
    ]

    return Response(result)


@api_view(["POST"])
@authentication_classes([TokenAuthentication])
@permission_classes([AllowAny])
def mobile_post_like(request, post_id):
    if not request.user.is_authenticated:
        return Response({"detail": "Authentication required."}, status=status.HTTP_401_UNAUTHORIZED)
    post = get_object_or_404(Post, id=post_id)
    active = toggle_user(post.likes, request.user)
    notify_like(post, request.user) if active else undo_like(post, request.user)
    return Response({"active": active, "count": post.likes.count()})


@api_view(["POST"])
@authentication_classes([TokenAuthentication])
@permission_classes([AllowAny])
def mobile_post_save(request, post_id):
    if not request.user.is_authenticated:
        return Response({"detail": "Authentication required."}, status=status.HTTP_401_UNAUTHORIZED)
    post = get_object_or_404(Post, id=post_id)
    return Response({"active": toggle_user(post.saved_by, request.user)})


@api_view(["GET", "POST"])
@authentication_classes([TokenAuthentication])
@permission_classes([AllowAny])
@parser_classes([JSONParser, MultiPartParser, FormParser])
def mobile_post_comments(request, post_id):
    post = get_object_or_404(Post, id=post_id)
    if request.method == "GET":
        comments = post.comments.filter(parent__isnull=True).select_related("author").prefetch_related(
            "likes", "tagged_items", "replies__author", "replies__likes", "replies__tagged_items"
        )
        return Response({"comments": [_comment_data(request, item, request.user) for item in comments]})
    if not request.user.is_authenticated:
        return Response({"detail": "Authentication required."}, status=status.HTTP_401_UNAUTHORIZED)
    content = str(request.data.get("content", "")).strip()
    if not content or len(content) > 500:
        return Response({"content": "Write a reply (up to 500 characters)."}, status=status.HTTP_400_BAD_REQUEST)
    photo = request.FILES.get("photo")
    photo_error = check_photos([photo]) if photo else None
    if photo_error:
        return Response({"photo": photo_error}, status=status.HTTP_400_BAD_REQUEST)
    tagged_items, error = _owned_tags(request, request.data)
    if error:
        return Response({"tagged_items": error}, status=status.HTTP_400_BAD_REQUEST)
    parent = None
    parent_id = request.data.get("parent")
    if parent_id:
        parent = get_object_or_404(Comment, id=parent_id, post=post)
        parent = parent.parent or parent
    comment = Comment.objects.create(
        post=post, author=request.user, content=content,
        parent=parent, photo=optimize_image_upload(photo) if photo else "",
    )
    comment.tagged_items.set(tagged_items)
    replied = notify_reply(comment)
    notify_mentions(request.user, post, comment=comment, skip=replied)
    return Response(_comment_data(request, comment, request.user), status=status.HTTP_201_CREATED)


@api_view(["PATCH", "DELETE"])
@authentication_classes([TokenAuthentication])
@permission_classes([AllowAny])
@parser_classes([JSONParser, MultiPartParser, FormParser])
def mobile_comment_detail(request, comment_id):

    if not request.user.is_authenticated:
        return Response(
            {"detail": "Authentication required."},
            status=status.HTTP_401_UNAUTHORIZED,
        )

    comment = get_object_or_404(
        Comment.objects.select_related(
            "author", "post"
        ),
        id=comment_id,
    )

    # UPDATE COMMENT OR REPLY
    if request.method == "PATCH":

        if comment.author_id != request.user.id:
            return Response(
                {"detail": "You can only edit your own replies."},
                status=status.HTTP_403_FORBIDDEN,
            )

        old_content = comment.content
        content = request.data.get(
            "content",
            comment.content,
        )

        if not isinstance(content, str):
            return Response(
                {"content": "Content must be text."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        content = content.strip()

        if not content or len(content) > 500:
            return Response(
                {"content": "Write a reply (up to 500 characters)."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        tagged_items = None

        if "tagged_items" in request.data:
            tagged_items, error = _owned_tags(
                request,
                request.data,
            )

            if error:
                return Response(
                    {"tagged_items": error},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        # Optional new photo.
        photo = request.FILES.get("photo")

        photo_error = check_photos([photo]) if photo else None

        if photo_error:
            return Response(
                {"photo": photo_error},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Optional removal of existing photo.
        remove_photo = str(
            request.data.get("remove_photo", False)
        ).lower() in ("true", "1")

        with transaction.atomic():

            comment.content = content

            if photo:
                comment.photo = optimize_image_upload(photo)
            elif remove_photo:
                comment.photo = ""

            comment.save()

            if tagged_items is not None:
                comment.tagged_items.set(tagged_items)

            notify_mentions(
                request.user,
                comment.post,
                comment=comment,
                old_text=old_content,
            )

        comment.refresh_from_db()

        return Response(
            _comment_data(
                request,
                comment,
                request.user,
            ),
            status=status.HTTP_200_OK,
        )

    # DELETE COMMENT OR REPLY
    if (
        comment.author_id != request.user.id
        and not request.user.is_staff
    ):
        return Response(
            {"detail": "You can only delete your own replies."},
            status=status.HTTP_403_FORBIDDEN,
        )

    comment.delete()

    return Response(
        status=status.HTTP_204_NO_CONTENT,
    )


@api_view(["POST"])
@authentication_classes([TokenAuthentication])
@permission_classes([AllowAny])
def mobile_comment_like(request, comment_id):
    if not request.user.is_authenticated:
        return Response({"detail": "Authentication required."}, status=status.HTTP_401_UNAUTHORIZED)
    comment = get_object_or_404(Comment, id=comment_id)
    active = toggle_user(comment.likes, request.user)
    return Response({"active": active, "count": comment.likes.count()})


@api_view(["GET"])
@authentication_classes([TokenAuthentication])
@permission_classes([AllowAny])
def mobile_closet(request):
    if not request.user.is_authenticated:
        return Response({"detail": "Authentication required."}, status=status.HTTP_401_UNAUTHORIZED)
    items = Item.objects.filter(user=request.user).select_related("user")
    return Response({"items": [_item_data(request, item) for item in items]})


@api_view(["GET"])
@authentication_classes([TokenAuthentication])
@permission_classes([AllowAny])
def mobile_stats(request):
    week_ago = timezone.now() - timedelta(days=7)
    return Response({
        "posts_this_week": Post.objects.filter(created_at__gte=week_ago).count(),
        "members": get_user_model().objects.count(),
        "outfits_tagged": Post.objects.filter(tagged_items__isnull=False).distinct().count(),
    })


@api_view(["POST"])
@authentication_classes([TokenAuthentication])
@permission_classes([AllowAny])
def mobile_follow_toggle(request, username):
    if not request.user.is_authenticated:
        return Response({"detail": "Authentication required."}, status=status.HTTP_401_UNAUTHORIZED)
    target = get_object_or_404(get_user_model(), username=username)
    if target.id == request.user.id:
        return Response({"detail": "You can't follow yourself."}, status=status.HTTP_400_BAD_REQUEST)
    relation = Follow.objects.filter(follower=request.user, followed=target)
    if relation.exists():
        relation.delete()
        undo_follow(request.user, target)
        active = False
    else:
        Follow.objects.create(follower=request.user, followed=target)
        notify_follow(request.user, target)
        active = True
    return Response({"active": active})


@api_view(["GET"])
@authentication_classes([TokenAuthentication])
@permission_classes([AllowAny])
def mobile_user_profile(request, username):
    user = get_object_or_404(get_user_model(), username=username)
    profile = getattr(user, "community_profile", None)
    is_following = request.user.is_authenticated and Follow.objects.filter(
        follower=request.user, followed=user
    ).exists()
    return Response({
        "id": user.id,
        "username": user.username,
        "avatar_url": _profile_photo(request, user),
        "posts_count": user.community_posts.count(),
        "following_count": user.following_links.count(),
        "followers_count": user.follower_links.count(),
        "is_following": is_following,
        "is_self": request.user.is_authenticated and user.id == request.user.id,
    })


@api_view(["GET"])
@authentication_classes([TokenAuthentication])
@permission_classes([AllowAny])
def mobile_user_follow_list(request, username, list_type):

    profile_user = get_object_or_404(
        get_user_model(),
        username=username,
    )

    if list_type == "followers":
        people = get_user_model().objects.filter(
            following_links__followed=profile_user,
        )

    elif list_type == "following":
        people = get_user_model().objects.filter(
            follower_links__follower=profile_user,
        )

    else:
        return Response(
            {"detail": "Invalid follow list type."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    people = people.select_related(
        "community_profile"
    ).order_by("username")

    following_ids = set()

    if request.user.is_authenticated:
        following_ids = set(
            Follow.objects.filter(
                follower=request.user,
            ).values_list(
                "followed_id",
                flat=True,
            )
        )

    return Response({
        "username": profile_user.username,
        "list_type": list_type,
        "count": people.count(),
        "users": [
            {
                "id": user.id,
                "username": user.username,
                "avatar_url": _profile_photo(request, user),
                "is_following": user.id in following_ids,
                "is_self": (
                    request.user.is_authenticated
                    and request.user.id == user.id
                ),
            }
            for user in people
        ],
    })


@api_view(["GET"])
@authentication_classes([TokenAuthentication])
@permission_classes([AllowAny])
def mobile_user_follow_list(request, username, list_type):
    if not request.user.is_authenticated:
        return Response(
            {"detail": "Authentication required."},
            status=status.HTTP_401_UNAUTHORIZED,
        )

    profile_user = get_object_or_404(
        get_user_model(),
        username=username,
    )

    if list_type == "following":
        people = get_user_model().objects.filter(
            follower_links__follower=profile_user,
        )
    else:
        people = get_user_model().objects.filter(
            following_links__followed=profile_user,
        )

    people = people.order_by("username").distinct()

    users = []

    for user in people:
        users.append({
            "id": user.id,
            "username": user.username,
            "avatar_url": _profile_photo(request, user),
            "is_following": Follow.objects.filter(
                follower=request.user,
                followed=user,
            ).exists(),
            "is_self": user.id == request.user.id,
        })

    return Response({"users": users})
