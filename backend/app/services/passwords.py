import base64
import hashlib
import hmac

from cryptography.fernet import Fernet

from app.config import settings


def password_keys() -> tuple[bytes, bytes]:
    secret = settings.upload_password_key
    if secret is None:
        raise ValueError("Upload password key is not configured")

    key = base64.urlsafe_b64decode(secret.get_secret_value())

    if len(key) != 32:
        raise ValueError("Invalid upload password key")

    encryption_key = hmac.digest(key, b"encryption", "sha256")
    fingerprint_key = hmac.digest(key, b"fingerprint", "sha256")

    return base64.urlsafe_b64encode(encryption_key), fingerprint_key


def protect_password(password: str) -> tuple[str, str]:
    encryption_key, fingerprint_key = password_keys()
    raw = password.encode("utf-8")

    encrypted = Fernet(encryption_key).encrypt(raw).decode("ascii")
    fingerprint = hmac.new(
        fingerprint_key, raw, hashlib.sha256
    ).hexdigest()

    return encrypted, fingerprint


def decrypt_password(encrypted: str) -> str:
    encryption_key, _ = password_keys()
    return Fernet(encryption_key).decrypt(
        encrypted.encode("ascii")
    ).decode("utf-8")
