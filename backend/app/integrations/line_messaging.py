from __future__ import annotations

import base64
import hashlib
import hmac

import httpx

from ..config import Settings
from .tls import create_tls_context

PUSH_URL = "https://api.line.me/v2/bot/message/push"
FRIENDSHIP_URL = "https://api.line.me/friendship/v1/status"


class LinePushError(Exception):
    def __init__(self, message: str, *, retryable: bool, not_friend: bool = False):
        super().__init__(message)
        self.retryable = retryable
        self.not_friend = not_friend


def messaging_configured(settings: Settings) -> bool:
    return bool(settings.line_messaging_channel_access_token.strip())


def valid_webhook_signature(settings: Settings, body: bytes, signature: str) -> bool:
    secret = settings.line_messaging_channel_secret.strip()
    if not secret or not signature:
        return False
    expected = base64.b64encode(hmac.new(secret.encode(), body, hashlib.sha256).digest()).decode()
    return hmac.compare_digest(expected, signature)


async def push_text(settings: Settings, to: str, text: str, retry_key: str) -> None:
    """Send one text message; the retry key makes LINE ignore duplicates for 24 hours."""
    token = settings.line_messaging_channel_access_token.strip()
    if not token:
        raise LinePushError("LINE 推播尚未設定", retryable=False)
    try:
        async with httpx.AsyncClient(timeout=10, follow_redirects=False, verify=create_tls_context()) as client:
            response = await client.post(PUSH_URL, json={"to": to, "messages": [{"type": "text", "text": text[:5000]}]},
                headers={"Authorization": f"Bearer {token}", "X-Line-Retry-Key": retry_key})
    except httpx.HTTPError as exc:
        raise LinePushError("LINE 推播服務暫時無法連線", retryable=True) from exc
    if response.status_code == 200 or (response.status_code == 409 and response.headers.get("x-line-accepted-request-id")):
        return
    try:
        detail = str(response.json().get("message") or "")[:200]
    except ValueError:
        detail = ""
    if response.status_code == 429 or response.status_code >= 500:
        raise LinePushError(f"LINE 推播暫時失敗（{response.status_code}）", retryable=True)
    not_friend = response.status_code in {400, 403} and "friend" in detail.lower()
    raise LinePushError(f"LINE 推播被拒絕（{response.status_code}）{detail}", retryable=False, not_friend=not_friend)


async def friendship_status(access_token: str) -> bool | None:
    """Return whether the LINE Login user follows the linked official account, or None when unknown."""
    try:
        async with httpx.AsyncClient(timeout=10, follow_redirects=False, verify=create_tls_context()) as client:
            response = await client.get(FRIENDSHIP_URL, headers={"Authorization": f"Bearer {access_token}"})
        if response.status_code != 200:
            return None
        flag = response.json().get("friendFlag")
    except (httpx.HTTPError, ValueError, AttributeError):
        return None
    return flag if isinstance(flag, bool) else None
