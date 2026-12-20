"""Request bodies are cut off at MAX_BODY_BYTES as they arrive.

Starlette writes an uploaded file to temporary disk in full before the handler
and its own size check run, so without this a multi-gigabyte upload would fill
the pod's disk first.
"""

import pytest
from fastapi import FastAPI, File, UploadFile
from fastapi.testclient import TestClient

from core import body_limit
from core.body_limit import BodyLimitMiddleware

LIMIT = 1000


@pytest.fixture
def client():
    app = FastAPI()
    app.add_middleware(BodyLimitMiddleware, max_bytes=LIMIT)
    seen = {"handler_ran": False}

    @app.post("/upload")
    def upload(file: UploadFile = File(...)):
        seen["handler_ran"] = True
        return {"size": len(file.file.read())}

    @app.post("/echo")
    async def echo(request: dict):
        return request

    c = TestClient(app)
    c.seen = seen
    return c


def test_a_small_upload_goes_through(client):
    res = client.post("/upload", files={"file": ("a.png", b"x" * 100, "image/png")})
    assert res.status_code == 200 and res.json() == {"size": 100}


def test_a_declared_length_over_the_cap_is_refused_before_the_handler_runs(client):
    res = client.post("/upload", files={"file": ("a.png", b"x" * (LIMIT * 2), "image/png")})
    assert res.status_code == 413
    assert res.json() == {"detail": "That upload is too big."}
    assert client.seen["handler_ran"] is False


def test_a_chunked_body_with_no_length_is_counted_and_cut_off(client):
    # No Content-Length to go on: the bytes themselves are counted.
    def chunks():
        for _ in range(5):
            yield b"x" * (LIMIT // 2)

    res = client.post("/echo", content=chunks(), headers={"content-type": "application/json"})
    assert res.status_code == 413


def test_ordinary_json_requests_are_untouched(client):
    assert client.post("/echo", json={"a": 1}).json() == {"a": 1}


def test_the_cap_sits_above_every_endpoint_limit():
    # Each endpoint's own limit, and its clearer message, must apply first.
    from routers.newsletters import MAX_PDF_BYTES
    from routers.volunteer_portal import MAX_BODY_BYTES as PORTAL_BYTES

    assert body_limit.MAX_BODY_BYTES > max(MAX_PDF_BYTES, PORTAL_BYTES)


def test_the_api_refuses_an_oversized_request_with_a_413_a_browser_can_read(api):
    # Registered inside CORS, so the browser sees the reason, not a CORS error.
    res = api.post("/save-signature", headers={**api.as_("nco"), "Origin": "https://sms.317atc.co.uk",
                                               "Content-Length": str(body_limit.MAX_BODY_BYTES + 1)},
                   content=b"x")
    assert res.status_code == 413
    assert res.headers.get("access-control-allow-origin") == "https://sms.317atc.co.uk"


def test_a_chunked_upload_with_no_length_is_cut_off_before_the_handler_runs(client):
    boundary = b"b0undary"

    def chunks():
        yield b"--" + boundary + b'\r\nContent-Disposition: form-data; name="file"; filename="a.png"\r\n'
        yield b"Content-Type: image/png\r\n\r\n"
        for _ in range(5):
            yield b"x" * (LIMIT // 2)
        yield b"\r\n--" + boundary + b"--\r\n"

    res = client.post("/upload", content=chunks(),
                      headers={"content-type": f"multipart/form-data; boundary={boundary.decode()}"})
    assert res.status_code == 413
    assert client.seen["handler_ran"] is False


def test_the_api_cuts_off_a_chunked_upload_through_its_whole_middleware_stack(api, monkeypatch):
    # The rate limiter sits inside this middleware; the cut-off must still come
    # back as a 413 through it, not a 500.
    monkeypatch.setattr(body_limit, "MAX_BODY_BYTES", 10_000)
    import api as api_module

    for m in api_module.app.user_middleware:
        if m.cls is BodyLimitMiddleware:
            monkeypatch.setitem(m.kwargs, "max_bytes", 10_000)
    api_module.app.middleware_stack = None  # rebuild with the smaller cap

    def chunks():
        yield b'--b\r\nContent-Disposition: form-data; name="file"; filename="s.png"\r\nContent-Type: image/png\r\n\r\n'
        for _ in range(5):
            yield b"x" * 5000
        yield b"\r\n--b--\r\n"

    try:
        res = api.post("/save-signature", content=chunks(),
                       headers={**api.as_("nco"), "content-type": "multipart/form-data; boundary=b"})
    finally:
        api_module.app.middleware_stack = None
    # 25 KB is under the signature's own limit: only the cap refuses it.
    assert res.status_code == 413
