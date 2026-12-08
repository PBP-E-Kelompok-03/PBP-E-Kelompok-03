import requests
from authlib.jose import JsonWebKey, jwt
from authlib.jose.errors import JoseError
from django.conf import settings
from django.core.cache import cache

from .models import User

JWKS_URI = "https://www.googleapis.com/oauth2/v3/certs"
FRESH_KEY = "google:jwks"
STALE_KEY = "google:jwks:stale"
FRESH_TTL = 60 * 60
STALE_TTL = 60 * 60 * 24


def fetch_google_keys():
    """ambil key public google, pakai cache supaya tidak request terus"""
    keys = cache.get(FRESH_KEY)
    if keys is not None:
        return keys
    try:
        response = requests.get(JWKS_URI, timeout=5)
        response.raise_for_status()
        keys = response.json()
    except (requests.RequestException, ValueError):
        return cache.get(STALE_KEY)
    cache.set(FRESH_KEY, keys, FRESH_TTL)
    cache.set(STALE_KEY, keys, STALE_TTL)
    return keys


def verify_id_token(id_token):
    """cek id token dari aplikasi mobile, None kalau tidak sah"""
    keys = fetch_google_keys()
    if not (keys and id_token and settings.GOOGLE_CLIENT_ID):
        return None
    options = {
        "iss": {"essential": True, "values": ["https://accounts.google.com", "accounts.google.com"]},
        "aud": {"essential": True, "value": settings.GOOGLE_CLIENT_ID},
        "exp": {"essential": True},
    }
    try:
        claims = jwt.decode(id_token, JsonWebKey.import_key_set(keys), claims_options=options)
        claims.validate()
    except (JoseError, ValueError):
        return None
    return claims


def google_user(info):
    """buat atau ambil user dari data google, hasilnya (user, pesan_error)"""
    sub = info.get("sub")
    email = info.get("email") or ""
    if not sub or not email or not info.get("email_verified"):
        return None, "Akun Google kamu tidak punya email yang terverifikasi."

    username = f"google_{sub}"
    if User.objects.filter(email__iexact=email).exclude(username=username).exists():
        return None, "Email ini sudah dipakai akun lain. Masuk dengan username dan password."

    user, created = User.objects.get_or_create(
        username=username,
        defaults={"email": email, "first_name": (info.get("name") or "")[:150]},
    )
    if created:
        user.set_unusable_password()
        user.save(update_fields=["password"])
    return user, None
