import base64
import hashlib
import json
import logging
from typing import Optional

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from django.core.signing import BadSignature, SignatureExpired, TimestampSigner

logger = logging.getLogger(__name__)

KEY_VERSION = "v1"
_KEY_DOMAIN = b"QualityReviewAgent.qr_review_u." + KEY_VERSION.encode("ascii")
_SIGNER_SALT = "QualityReviewAgent.qr_review_u.sign." + KEY_VERSION


def _derive_fernet_key() -> bytes:
    secret = getattr(settings, "SECRET_KEY", "") or ""
    if not secret:
        raise RuntimeError("Django SECRET_KEY is empty; cannot derive Fernet key.")
    material = hashlib.sha256(_KEY_DOMAIN + b"|" + secret.encode("utf-8")).digest()
    return base64.urlsafe_b64encode(material)


def _fernet() -> Fernet:
    return Fernet(_derive_fernet_key())


def _signer() -> TimestampSigner:
    return TimestampSigner(salt=_SIGNER_SALT)


def encrypt_username(plain: str, fingerprint: str) -> str:
    if plain is None:
        plain = ""
    payload = {"u": str(plain), "fp": str(fingerprint or "")}
    token = _fernet().encrypt(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    return _signer().sign(token.decode("ascii"))


def decrypt_username(token: str, fingerprint: str, max_age: Optional[int] = None) -> Optional[str]:
    if not token:
        return None
    try:
        if max_age is not None and max_age > 0:
            signed_value = _signer().unsign(token, max_age=int(max_age))
        else:
            signed_value = _signer().unsign(token)
    except (BadSignature, SignatureExpired):
        return None
    except Exception:
        logger.exception("Quality Review: cookie signature check failed")
        return None
    try:
        if max_age is not None and max_age > 0:
            data = _fernet().decrypt(str(signed_value).encode("ascii"), ttl=int(max_age))
        else:
            data = _fernet().decrypt(str(signed_value).encode("ascii"))
    except InvalidToken:
        return None
    except Exception:
        logger.exception("Quality Review: cookie decrypt failed")
        return None
    try:
        payload = json.loads(data.decode("utf-8"))
        if not isinstance(payload, dict):
            return None
        if str(payload.get("fp") or "") != str(fingerprint or ""):
            return None
        username = payload.get("u")
        return str(username) if username is not None else None
    except (UnicodeDecodeError, ValueError, TypeError):
        return None
