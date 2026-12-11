from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time

# セッションは署名付き値をhttpOnlyクッキーで運ぶ。CSRFは二重送信方式。
SECRET = os.environ.get("BANTO_SECRET", "dev-only-change-me").encode()


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 200_000)
    return f"pbkdf2${base64.b64encode(salt).decode()}${base64.b64encode(digest).decode()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _, salt_b64, digest_b64 = stored.split("$")
        digest = hashlib.pbkdf2_hmac(
            "sha256", password.encode(), base64.b64decode(salt_b64), 200_000)
        return hmac.compare_digest(base64.b64encode(digest).decode(), digest_b64)
    except Exception:
        return False


def make_token(user_id: int, ttl_seconds: int = 60 * 60 * 12) -> str:
    payload = {"uid": user_id, "exp": int(time.time()) + ttl_seconds}
    body = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode()
    sig = hmac.new(SECRET, body.encode(), hashlib.sha256).hexdigest()
    return f"{body}.{sig}"


def parse_token(token: str) -> int | None:
    try:
        body, sig = token.rsplit(".", 1)
        expected = hmac.new(SECRET, body.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected):
            return None
        payload = json.loads(base64.urlsafe_b64decode(body.encode()))
        if payload["exp"] < int(time.time()):
            return None
        return int(payload["uid"])
    except Exception:
        return None


def make_api_key() -> tuple[str, str, str]:
    """(key_id, 平文キー, 保存用ハッシュ) を返す。平文は一度だけ表示する。"""
    key_id = "key_" + secrets.token_hex(6)
    secret = secrets.token_urlsafe(32)
    return key_id, f"{key_id}.{secret}", hash_secret(secret)


def hash_secret(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def verify_api_key(plain: str, stored_hash: str) -> bool:
    if "." not in plain:
        return False
    secret = plain.split(".", 1)[1]
    return hmac.compare_digest(hash_secret(secret), stored_hash)


def canonical_body_hash(payload: dict) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"),
                           ensure_ascii=False)
    return hashlib.sha256(canonical.encode()).hexdigest()
