"""Small ASGI middleware used to bound request bodies before parsing."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

ASGIMessage = dict[str, Any]
Receive = Callable[[], Awaitable[ASGIMessage]]
Send = Callable[[ASGIMessage], Awaitable[None]]
ASGIApp = Callable[[dict[str, Any], Receive, Send], Awaitable[None]]


class ContourUploadLimitMiddleware:
    """Limit only contour-preview POST bodies while they are being received."""

    def __init__(self, app: ASGIApp, *, max_body_bytes: int) -> None:
        self.app = app
        self.max_body_bytes = max_body_bytes

    async def __call__(self, scope: dict[str, Any], receive: Receive, send: Send) -> None:
        if (
            scope.get("type") != "http"
            or scope.get("method") != "POST"
            or scope.get("path") != "/api/contour-preview"
        ):
            await self.app(scope, receive, send)
            return

        content_length = _content_length(scope)
        if content_length is not None and content_length > self.max_body_bytes:
            await _send_too_large(send)
            return

        first_message = await receive()
        if first_message.get("type") == "http.request":
            first_body = first_message.get("body", b"")
            if len(first_body) > self.max_body_bytes:
                await _send_too_large(send)
                return

        received = 0
        rejected = False
        response_started = False
        first_message_pending = True

        async def reject() -> None:
            nonlocal rejected, response_started
            rejected = True
            if response_started:
                return
            response_started = True
            await _send_too_large(send)

        async def limited_receive() -> ASGIMessage:
            nonlocal first_message_pending, received
            if rejected:
                return {"type": "http.disconnect"}

            if first_message_pending:
                first_message_pending = False
                message = first_message
            else:
                message = await receive()
            if message.get("type") != "http.request":
                return message

            body = message.get("body", b"")
            received += len(body)
            if received > self.max_body_bytes:
                await reject()
                return {"type": "http.disconnect"}
            return message

        async def guarded_send(message: ASGIMessage) -> None:
            nonlocal response_started
            if rejected:
                return
            if message.get("type") == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, limited_receive, guarded_send)
        except Exception:
            if not rejected:
                raise


def _content_length(scope: dict[str, Any]) -> int | None:
    for name, value in scope.get("headers", []):
        if name.lower() != b"content-length":
            continue
        try:
            length = int(value)
        except (TypeError, ValueError):
            return None
        return length if length >= 0 else None
    return None


async def _send_too_large(send: Send) -> None:
    body = b"Contour upload request is too large."
    await send(
        {
            "type": "http.response.start",
            "status": 413,
            "headers": [
                (b"content-type", b"text/plain; charset=utf-8"),
                (b"content-length", str(len(body)).encode("ascii")),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})
