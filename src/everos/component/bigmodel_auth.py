"""BigModel gateway authentication helpers.

The gateway requires two signatures per request:

- ``gpt_signature``: HMAC-SHA1 over app key/secret/request time.
- ``openApiSignature``: RSA PKCS#1 v1.5 SHA256 signature over request time.

The RSA private key provided by the gateway docs is a hex-encoded PKCS#8
DER key. This module parses only the small ASN.1 subset needed for that
format so BigModel support does not add an extra crypto dependency.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import time
from dataclasses import dataclass
from urllib.parse import urlencode


def build_bigmodel_headers(
    *,
    open_api_code: str,
    app_key: str,
    app_secret: str,
    rsa_private_key: str,
    open_api_credential: str = "CRE00000187",
    request_time: str | None = None,
) -> dict[str, str]:
    """Build BigModel gateway headers for one request."""
    req_time = request_time or str(int(time.time() * 1000))
    return {
        "Content-Type": "application/json",
        "openApiCode": open_api_code,
        "openApiCredential": open_api_credential,
        "openApiRequestTime": req_time,
        "openApiSignature": _get_open_api_signature(rsa_private_key, req_time),
        "gpt_app_key": app_key,
        "gpt_signature": _get_gpt_signature(app_key, app_secret, req_time),
    }


def _get_gpt_signature(app_key: str, app_secret: str, request_time: str) -> str:
    params = {
        "openApiRequestTime": request_time,
        "appKey": app_key,
        "appSecret": app_secret,
    }
    query_string = urlencode(params).lower()
    digest = hmac.new(
        app_secret.encode("utf-8"),
        query_string.encode("utf-8"),
        hashlib.sha1,
    ).digest()
    return base64.b64encode(digest).decode("utf-8")


def _get_open_api_signature(rsa_private_key: str, request_time: str) -> str:
    return sign_rsa_sha256_hex(rsa_private_key, request_time)


def sign_rsa_sha256_hex(rsa_private_key: str, payload: str) -> str:
    """Sign ``payload`` with a hex-encoded PKCS#8 RSA private key."""
    key_der = binascii.a2b_hex(_normalise_hex_key(rsa_private_key))
    rsa_key = _parse_pkcs8_rsa_private_key(key_der)
    digest_info = bytes.fromhex("3031300d060960864801650304020105000420")
    digest = hashlib.sha256(payload.encode("utf-8")).digest()
    encoded = _pkcs1_v1_5_pad(digest_info + digest, rsa_key.size_bytes)
    signature_int = pow(int.from_bytes(encoded, "big"), rsa_key.d, rsa_key.n)
    return signature_int.to_bytes(rsa_key.size_bytes, "big").hex().upper()


def _normalise_hex_key(value: str) -> str:
    return "".join(value.strip().split())


def _pkcs1_v1_5_pad(digest_info: bytes, size_bytes: int) -> bytes:
    padding_len = size_bytes - len(digest_info) - 3
    if padding_len < 8:
        raise ValueError("RSA key is too short for SHA256 PKCS#1 v1.5 signing")
    return b"\x00\x01" + (b"\xff" * padding_len) + b"\x00" + digest_info


@dataclass(frozen=True)
class _RsaPrivateKey:
    n: int
    d: int

    @property
    def size_bytes(self) -> int:
        return (self.n.bit_length() + 7) // 8


def _parse_pkcs8_rsa_private_key(data: bytes) -> _RsaPrivateKey:
    reader = _DerReader(data)
    outer = reader.read_sequence()
    outer.read_integer()  # version
    outer.read_sequence()  # algorithm identifier
    rsa_reader = _DerReader(outer.read_octet_string())
    rsa = rsa_reader.read_sequence()
    rsa.read_integer()  # version
    n = rsa.read_integer()
    rsa.read_integer()  # e
    d = rsa.read_integer()
    return _RsaPrivateKey(n=n, d=d)


class _DerReader:
    def __init__(self, data: bytes) -> None:
        self._data = data
        self._pos = 0

    def read_sequence(self) -> _DerReader:
        return _DerReader(self._read_tlv(0x30))

    def read_integer(self) -> int:
        raw = self._read_tlv(0x02)
        return int.from_bytes(raw, "big", signed=False)

    def read_octet_string(self) -> bytes:
        return self._read_tlv(0x04)

    def _read_tlv(self, expected_tag: int) -> bytes:
        if self._pos >= len(self._data):
            raise ValueError("unexpected end of DER data")
        tag = self._data[self._pos]
        self._pos += 1
        if tag != expected_tag:
            raise ValueError(f"unexpected DER tag 0x{tag:02x}")
        length = self._read_length()
        end = self._pos + length
        if end > len(self._data):
            raise ValueError("DER length exceeds available data")
        value = self._data[self._pos : end]
        self._pos = end
        return value

    def _read_length(self) -> int:
        first = self._data[self._pos]
        self._pos += 1
        if first < 0x80:
            return first
        size = first & 0x7F
        if size == 0 or size > 4:
            raise ValueError("unsupported DER length")
        end = self._pos + size
        if end > len(self._data):
            raise ValueError("unexpected end of DER length")
        value = int.from_bytes(self._data[self._pos : end], "big")
        self._pos = end
        return value
