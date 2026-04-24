from __future__ import annotations

import hashlib
import hmac
from typing import Any

import httpx


class MetaApiError(RuntimeError):
    def __init__(self, message: str, response: dict[str, Any] | None = None):
        super().__init__(message)
        self.response = response or {}


def verify_meta_signature(app_secret: str, body: bytes, signature_header: str | None) -> bool:
    if not signature_header or not signature_header.startswith("sha256="):
        return False
    expected = "sha256=" + hmac.new(app_secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature_header)


class MetaClient:
    def __init__(self, *, graph_api_version: str, timeout: float = 20.0):
        self.base_url = f"https://graph.facebook.com/{graph_api_version}"
        self.timeout = timeout

    async def request(
        self,
        method: str,
        path: str,
        *,
        token: str,
        params: dict[str, Any] | None = None,
        data: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        params = dict(params or {})
        data = dict(data or {})
        method_upper = method.upper()
        if method_upper in {"GET", "DELETE"}:
            params["access_token"] = token
        else:
            data["access_token"] = token

        async with httpx.AsyncClient(timeout=self.timeout) as client:
            response = await client.request(method_upper, f"{self.base_url}/{path.lstrip('/')}", params=params, data=data)
        try:
            payload = response.json()
        except ValueError:
            payload = {"raw": response.text}
        if response.status_code >= 400 or "error" in payload:
            error = payload.get("error", payload)
            message = error.get("message") if isinstance(error, dict) else str(error)
            raise MetaApiError(message or f"Meta API error {response.status_code}", payload)
        return payload

    async def refresh_pages(self, system_token: str, business_id: str | None = None) -> list[dict[str, Any]]:
        fields = "id,name,access_token,tasks,is_webhooks_subscribed"
        attempts: list[tuple[str, dict[str, Any]]] = [
            ("me/accounts", {"fields": fields, "limit": 100}),
            ("me/assigned_pages", {"fields": fields, "limit": 100}),
        ]
        if business_id:
            attempts.extend(
                [
                    (f"{business_id}/owned_pages", {"fields": fields, "limit": 100}),
                    (f"{business_id}/client_pages", {"fields": fields, "limit": 100}),
                ]
            )
        last_error: MetaApiError | None = None
        for path, params in attempts:
            try:
                payload = await self.request("GET", path, token=system_token, params=params)
                return list(payload.get("data", []))
            except MetaApiError as exc:
                last_error = exc
        try:
            me = await self.request("GET", "me", token=system_token, params={"fields": "id,name"})
            system_user_id = me.get("id")
            if system_user_id:
                payload = await self.request(
                    "GET",
                    f"{system_user_id}/assigned_pages",
                    token=system_token,
                    params={"fields": fields, "limit": 100},
                )
                return list(payload.get("data", []))
        except MetaApiError as exc:
            last_error = exc
        if last_error is not None:
            raise last_error
        return []

    async def subscribe_page(self, page_id: str, token: str, fields: str = "feed") -> bool:
        await self.request(
            "POST",
            f"{page_id}/subscribed_apps",
            token=token,
            data={"subscribed_fields": fields},
        )
        return True

    async def get_comment(self, comment_id: str, token: str) -> dict[str, Any]:
        fields = ",".join(
            [
                "id",
                "message",
                "from",
                "created_time",
                "permalink_url",
                "parent",
                "object",
                "can_hide",
                "can_remove",
                "is_hidden",
            ]
        )
        return await self.request("GET", comment_id, token=token, params={"fields": fields})

    async def hide_comment(self, comment_id: str, token: str, hidden: bool = True) -> dict[str, Any]:
        return await self.request(
            "POST",
            comment_id,
            token=token,
            data={"is_hidden": "true" if hidden else "false"},
        )

    async def delete_comment(self, comment_id: str, token: str) -> dict[str, Any]:
        return await self.request("DELETE", comment_id, token=token)

    async def reply_to_comment(self, comment_id: str, token: str, message: str) -> dict[str, Any]:
        return await self.request(
            "POST",
            f"{comment_id}/comments",
            token=token,
            data={"message": message},
        )
