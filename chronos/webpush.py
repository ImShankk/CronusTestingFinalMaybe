"""Web Push: notifications on the phone while the Chronos app is closed.

The standard way browsers receive push (RFC 8030), with the message
encrypted for the phone alone (RFC 8291, aes128gcm) and signed with this
PC's own key (VAPID, RFC 8292). Apple's push service carries it but can't
read it. No account, no paid service: the key pair lives in
state/push_key.pem, made on first use.

Only push services the big browsers actually use are ever contacted, so a
subscription can't be used to make this PC fetch some other address.
"""
from __future__ import annotations

import base64
import json
import os
import ssl
import struct
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

from cryptography.hazmat.primitives import hashes, hmac, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

# Who the push service can contact about this sender. Apple wants a mailto:
# or https: address; a neutral one keeps the person's own details out of it.
CONTACT = "mailto:chronos@example.com"
PUSH_HOSTS = ("web.push.apple.com", "fcm.googleapis.com", "updates.push.services.mozilla.com",
              "notify.windows.com")
RECORD_SIZE = 4096


def b64u(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def unb64u(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _hkdf(salt: bytes, ikm: bytes, info: bytes, length: int) -> bytes:
    """HKDF-SHA256 for outputs of one block (all Web Push needs)."""
    h = hmac.HMAC(salt, hashes.SHA256())
    h.update(ikm)
    prk = h.finalize()
    h = hmac.HMAC(prk, hashes.SHA256())
    h.update(info + b"\x01")
    return h.finalize()[:length]


def _raw_public(key: ec.EllipticCurvePrivateKey | ec.EllipticCurvePublicKey) -> bytes:
    pub = key.public_key() if isinstance(key, ec.EllipticCurvePrivateKey) else key
    return pub.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)


def encrypt(payload: bytes, p256dh: str, auth: str, *, salt: bytes | None = None,
            server_key: ec.EllipticCurvePrivateKey | None = None) -> bytes:
    """RFC 8291: one aes128gcm record for the phone's subscription keys."""
    ua_public = unb64u(p256dh)
    auth_secret = unb64u(auth)
    as_key = server_key or ec.generate_private_key(ec.SECP256R1())
    as_public = _raw_public(as_key)
    shared = as_key.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), ua_public))
    ikm = _hkdf(auth_secret, shared, b"WebPush: info\x00" + ua_public + as_public, 32)
    salt = salt or os.urandom(16)
    cek = _hkdf(salt, ikm, b"Content-Encoding: aes128gcm\x00", 16)
    nonce = _hkdf(salt, ikm, b"Content-Encoding: nonce\x00", 12)
    if len(payload) + 1 + 16 > RECORD_SIZE:
        raise ValueError("notification too long")
    body = AESGCM(cek).encrypt(nonce, payload + b"\x02", None)     # \x02: the last (only) record
    return salt + struct.pack("!IB", RECORD_SIZE, len(as_public)) + as_public + body


class Keys:
    """This PC's VAPID key pair, made once and kept in state/."""

    def __init__(self, path: Path):
        self.path = path
        self._key: ec.EllipticCurvePrivateKey | None = None

    def key(self) -> ec.EllipticCurvePrivateKey:
        if self._key is None:
            try:
                self._key = serialization.load_pem_private_key(self.path.read_bytes(), password=None)
            except (OSError, ValueError):
                self._key = ec.generate_private_key(ec.SECP256R1())
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self.path.write_bytes(self._key.private_bytes(
                    serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                    serialization.NoEncryption()))
        return self._key

    def public(self) -> str:
        """What the phone needs to subscribe (applicationServerKey)."""
        return b64u(_raw_public(self.key()))

    def jwt(self, audience: str, now: float | None = None) -> str:
        header = b64u(json.dumps({"typ": "JWT", "alg": "ES256"}, separators=(",", ":")).encode())
        claims = {"aud": audience, "exp": int((now or time.time()) + 12 * 3600), "sub": CONTACT}
        body = b64u(json.dumps(claims, separators=(",", ":")).encode())
        signed = f"{header}.{body}".encode("ascii")
        r, s = decode_dss_signature(self.key().sign(signed, ec.ECDSA(hashes.SHA256())))
        return f"{header}.{body}.{b64u(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))}"


def allowed(endpoint: str) -> bool:
    try:
        u = urlsplit(endpoint)
    except ValueError:
        return False
    if os.environ.get("CHRONOS_PUSH_TEST") == "1" and u.scheme == "http" and u.hostname == "127.0.0.1":
        return True                     # the test suite's stand-in push service
    host = (u.hostname or "").lower()
    return u.scheme == "https" and any(host == h or host.endswith("." + h) for h in PUSH_HOSTS)


def _tls() -> ssl.SSLContext:
    """Verify push services against Windows' own certificate store: Python's
    bundled store can't complete Apple's chain on some PCs
    (CERTIFICATE_VERIFY_FAILED), and then no notification ever leaves."""
    try:
        import truststore
        return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    except ImportError:
        pass
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


def send(keys: Keys, subscription: dict, message: dict, ttl: int = 6 * 3600,
         urgency: str = "high", timeout: float = 10.0) -> int:
    """Send one notification. Returns the push service's HTTP status
    (201 = accepted; 404 or 410 = the phone dropped this subscription)."""
    return send_detailed(keys, subscription, message, ttl, urgency, timeout)[0]


def send_detailed(keys: Keys, subscription: dict, message: dict, ttl: int = 6 * 3600,
                  urgency: str = "high", timeout: float = 10.0) -> tuple[int, str]:
    """send(), plus the push service's reason when it refuses (Apple says
    e.g. {"reason": "BadJwtToken"})."""
    endpoint = str(subscription.get("endpoint", ""))
    if not allowed(endpoint):
        raise ValueError("not a known push service")
    k = subscription.get("keys") or {}
    body = encrypt(json.dumps(message, ensure_ascii=False).encode("utf-8"), k["p256dh"], k["auth"])
    u = urlsplit(endpoint)
    req = urllib.request.Request(endpoint, data=body, method="POST", headers={
        "Content-Type": "application/octet-stream", "Content-Encoding": "aes128gcm",
        "TTL": str(ttl), "Urgency": urgency,
        "Authorization": f"vapid t={keys.jwt(f'{u.scheme}://{u.netloc}')}, k={keys.public()}"})
    try:
        ctx = _tls() if u.scheme == "https" else None
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
            return r.status, ""
    except urllib.error.HTTPError as e:
        try:
            raw = e.read(2000).decode("utf-8", "replace").strip()
        except Exception:
            raw = ""
        try:
            reason = str(json.loads(raw).get("reason") or raw)
        except (ValueError, AttributeError):
            reason = raw
        return e.code, reason[:200]
