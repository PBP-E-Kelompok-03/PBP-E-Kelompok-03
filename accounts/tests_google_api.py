import time
from unittest.mock import patch

from authlib.jose import JsonWebKey, jwt
from django.core.cache import cache
from django.test import TestCase, override_settings

from .models import User

KEY = JsonWebKey.generate_key("RSA", 2048, {"kid": "test"}, is_private=True)
KEYS = {"keys": [KEY.as_dict(is_private=False)]}


def make_token(**changes):
    claims = {
        "iss": "https://accounts.google.com",
        "aud": "cid",
        "exp": int(time.time()) + 600,
        "sub": "999",
        "email": "mobile@example.com",
        "email_verified": True,
        **changes,
    }
    return jwt.encode({"alg": "RS256", "kid": "test"}, claims, KEY).decode()


@override_settings(GOOGLE_CLIENT_ID="cid")
@patch("accounts.google.fetch_google_keys", return_value=KEYS)
class GoogleLoginApiTest(TestCase):
    def setUp(self):
        cache.clear()

    def post(self, token):
        return self.client.post("/api/auth/google/", {"id_token": token})

    def test_valid_token_logs_in(self, _keys):
        response = self.post(make_token())
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["username"], "google_999")
        self.assertEqual(response.json()["role"], "buyer")
        self.assertEqual(self.client.get("/api/auth/me/").status_code, 200)

    def test_rejects_other_audience_and_expired_token(self, _keys):
        self.assertEqual(self.post(make_token(aud="lain")).status_code, 401)
        self.assertEqual(self.post(make_token(exp=int(time.time()) - 600)).status_code, 401)
        self.assertEqual(self.post("bukan-token").status_code, 401)
        self.assertFalse(User.objects.exists())

    def test_rejects_email_used_by_other_account(self, _keys):
        User.objects.create_user(username="lama", email="mobile@example.com", password="x12345678!")
        self.assertEqual(self.post(make_token()).status_code, 400)
