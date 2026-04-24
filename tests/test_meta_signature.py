import hashlib
import hmac

from app.meta_client import verify_meta_signature


def test_verify_meta_signature_accepts_valid_signature():
    body = b'{"ok": true}'
    secret = "secret"
    signature = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()

    assert verify_meta_signature(secret, body, signature)


def test_verify_meta_signature_rejects_invalid_signature():
    assert not verify_meta_signature("secret", b"body", "sha256=bad")

