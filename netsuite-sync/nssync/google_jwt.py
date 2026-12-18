"""RS256 signing for the two certificate logins (Salesforce connected app, Google service account)."""
import base64
import json

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding


def _b64(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b'=').decode()


def sign(claims, key_pem):
    key = serialization.load_pem_private_key(key_pem, password=None)
    text = _b64(json.dumps({'alg': 'RS256', 'typ': 'JWT'}).encode()) + '.' + _b64(json.dumps(claims).encode())
    return text + '.' + _b64(key.sign(text.encode(), padding.PKCS1v15(), hashes.SHA256()))
