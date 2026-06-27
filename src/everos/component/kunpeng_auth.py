"""Kunpeng API authentication helpers."""

from __future__ import annotations

import time
from typing import Any

import httpx

from everos.component.bigmodel_auth import sign_rsa_sha256_hex


class KunpengAuthError(Exception):
    """Raised when Kunpeng access-token acquisition fails."""


class KunpengAuthClient:
    """Fetch and cache Kunpeng access tokens."""

    def __init__(
        self,
        *,
        token_url: str,
        service_id: str,
        private_key: str,
        timeout: float,
    ) -> None:
        self._token_url = token_url
        self._service_id = service_id
        self._private_key = private_key
        self._timeout = timeout
        self._access_token: str | None = None

    async def get_access_token(self) -> str:
        if self._access_token:
            return self._access_token

        headers = self.build_headers(auth_type="App_Token")
        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                response = await client.post(self._token_url, headers=headers)
                response.raise_for_status()
                data = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise KunpengAuthError(str(exc)) from exc

        token = _extract_token(data)
        if not token:
            raise KunpengAuthError("Kunpeng token response does not contain a token")
        self._access_token = token
        return token

    def build_headers(
        self,
        *,
        access_token: str | None = None,
        auth_type: str | None = None,
    ) -> dict[str, str]:
        """Build Kunpeng signed request headers."""
        request_time = str(int(time.time() * 1000))
        signature = sign_rsa_sha256_hex(self._private_key, request_time)
        headers = {
            "serviceId": self._service_id,
            "openApiRequestTime": request_time,
            "openApiSignature": signature,
        }
        if auth_type is not None:
            headers["X-Auth-Type"] = auth_type
        if access_token is not None:
            headers["accessToken"] = access_token
        return headers

    def invalidate_access_token(self) -> None:
        """Drop the cached token so the next request fetches a fresh one."""
        self._access_token = None


def _extract_token(data: Any) -> str | None:
    if isinstance(data, str):
        return data or None
    if not isinstance(data, dict):
        return None

    for key in ("accessToken", "access_token", "token"):
        value = data.get(key)
        if isinstance(value, str) and value:
            return value

    nested = data.get("data") or data.get("result")
    if isinstance(nested, dict):
        for key in ("accessToken", "access_token", "token"):
            value = nested.get(key)
            if isinstance(value, str) and value:
                return value
    return None
