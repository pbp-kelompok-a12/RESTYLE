import io
import json

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from PIL import Image
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from closet.models import Item
from community.models import Comment, Follow, Post


SIMPLE_STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.InMemoryStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}


def _photo():
    buffer = io.BytesIO()
    Image.new("RGB", (12, 12), "blue").save(buffer, format="PNG")
    return SimpleUploadedFile("outfit.png", buffer.getvalue(), content_type="image/png")


@override_settings(STORAGES=SIMPLE_STORAGES)
class MobileCommunityApiTests(TestCase):
    def setUp(self):
        user_model = get_user_model()
        self.alice = user_model.objects.create_user(username="alice", password="pw")
        self.bob = user_model.objects.create_user(username="bob", password="pw")
        self.client = APIClient()
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {Token.objects.create(user=self.alice).key}")
        self.base = "/community/api/mobile/v1/"
        self.shirt = Item.objects.create(
            user=self.alice, name="Blue shirt", category="top", color="blue"
        )
        self.post = Post.objects.create(author=self.bob, content="A community outfit")

    def test_feed_has_personal_status_and_following_filter(self):
        self.post.likes.add(self.alice)
        self.post.saved_by.add(self.alice)
        response = self.client.get(self.base + "posts/")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data["posts"][0]["is_liked"])
        self.assertTrue(response.data["posts"][0]["is_saved"])

        Follow.objects.create(follower=self.alice, followed=self.bob)
        following = self.client.get(self.base + "posts/?tab=following")
        self.assertEqual([item["id"] for item in following.data["posts"]], [self.post.id])

    def test_create_post_accepts_photo_and_json_encoded_owned_tags(self):
        response = self.client.post(
            self.base + "posts/",
            {
                "content": "My blue outfit",
                "tagged_items": json.dumps([self.shirt.id]),
                "photos": _photo(),
            },
            format="multipart",
        )
        self.assertEqual(response.status_code, 201, response.data)
        post = Post.objects.get(content="My blue outfit")
        self.assertEqual(list(post.tagged_items.all()), [self.shirt])
        self.assertEqual(post.images.count(), 1)

    def test_closet_endpoint_only_returns_current_users_items(self):
        Item.objects.create(user=self.bob, name="Bob coat", category="outerwear", color="black")
        response = self.client.get(self.base + "closet/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual([item["name"] for item in response.data["items"]], ["Blue shirt"])

    def test_create_nested_reply_and_toggle_comment_like(self):
        parent_response = self.client.post(
            self.base + f"posts/{self.post.id}/comments/",
            {"content": "Looks good"},
            format="json",
        )
        self.assertEqual(parent_response.status_code, 201, parent_response.data)
        parent_id = parent_response.data["id"]
        reply_response = self.client.post(
            self.base + f"posts/{self.post.id}/comments/",
            {"content": "Thanks", "parent": parent_id},
            format="json",
        )
        self.assertEqual(reply_response.status_code, 201, reply_response.data)
        detail = self.client.get(self.base + f"posts/{self.post.id}/")
        self.assertEqual(detail.data["comments"][0]["replies"][0]["content"], "Thanks")

        like = self.client.post(self.base + f"comments/{parent_id}/like/")
        self.assertEqual(like.data, {"active": True, "count": 1})
        self.assertTrue(Comment.objects.get(id=parent_id).likes.filter(id=self.alice.id).exists())

    def test_anonymous_client_cannot_create_or_toggle(self):
        anonymous = APIClient()
        create = anonymous.post(
            self.base + "posts/", {"content": "Should fail"}, format="json"
        )
        like = anonymous.post(self.base + f"posts/{self.post.id}/like/")
        self.assertEqual(create.status_code, 401)
        self.assertEqual(like.status_code, 401)
