"""A cap on the size of any request body, enforced while it arrives.

Each upload endpoint checks its own limit, but only once Starlette has parsed
the form, and Starlette writes every uploaded file to temporary disk in full
before the handler runs. A multi-gigabyte upload would fill the pod's disk
before any per-endpoint check got a look at it. This stops the body at
MAX_BODY_BYTES as it streams in: a declared Content-Length over the cap is
refused before anything is read, and a chunked body with no length is counted
and cut off at the cap.

Set comfortably above the largest single limit (newsletter PDFs, 50 MB), so
every per-endpoint limit and its friendlier message still applies first.
"""

import json

MAX_BODY_BYTES = 60 * 1024 * 1024

_DETAIL = "That upload is too big."


async def _refuse(send) -> None:
    body = json.dumps({"detail": _DETAIL}).encode()
    await send({
        "type": "http.response.start",
        "status": 413,
        "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())],
    })
    await send({"type": "http.response.body", "body": body})


class BodyLimitMiddleware:
    def __init__(self, app, max_bytes: int = MAX_BODY_BYTES):
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        length = dict(scope.get("headers") or []).get(b"content-length")
        if length is not None:
            try:
                declared = int(length)
            except ValueError:
                declared = None
            if declared is not None and declared > self.max_bytes:
                return await _refuse(send)

        seen = 0
        started = False
        refused = False

        async def counted_receive():
            # Over the cap: answer 413 here and now, then tell the app the
            # client went away so it stops reading. Raising instead doesn't
            # survive the stack: FastAPI turns it into a 400, and the rate
            # limiter's middleware into a 500.
            nonlocal seen, refused
            if refused:
                return {"type": "http.disconnect"}
            message = await receive()
            if message["type"] == "http.request":
                seen += len(message.get("body", b""))
                if seen > self.max_bytes:
                    refused = True
                    if not started:
                        await _refuse(send)
                    return {"type": "http.disconnect"}
            return message

        async def tracked_send(message):
            nonlocal started
            if refused:
                return  # the 413 has gone; whatever the app says next is dropped
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, counted_receive, tracked_send)
        except Exception:
            # The app failing because its body was cut off is expected and
            # already answered; anything else is a real error.
            if not refused:
                raise
