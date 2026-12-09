from fastapi.testclient import TestClient

from app.main import app


def test_api_responses_are_not_cached_or_embeddable():
    response = TestClient(app).get("/api/health")

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "no-referrer"
    policy = response.headers["content-security-policy"]
    assert "frame-ancestors 'none'" in policy
    assert "frame-src 'none'" in policy
    assert "connect-src 'self'" in policy


def test_a_route_may_keep_its_own_private_cache_but_not_a_shared_one():
    from fastapi import FastAPI, Response

    from app.shared.security_headers import SecurityHeadersMiddleware

    probe = FastAPI()
    probe.add_middleware(SecurityHeadersMiddleware)

    @probe.get("/api/private")
    def private() -> Response:
        return Response(b"x", headers={"Cache-Control": "private, max-age=31536000, immutable"})

    @probe.get("/api/public")
    def public() -> Response:
        return Response(b"x", headers={"Cache-Control": "public, max-age=600"})

    client = TestClient(probe)
    assert client.get("/api/private").headers["cache-control"] == "private, max-age=31536000, immutable"
    assert client.get("/api/public").headers["cache-control"] == "no-store"


def test_https_responses_enable_hsts():
    response = TestClient(app, base_url="https://erp.example.test").get("/api/health")

    assert response.headers["strict-transport-security"].startswith("max-age=31536000")


def test_a_rejected_body_is_not_echoed_back():
    # 21.10: a malformed login answered 422 with the submitted password in `input`.
    import asyncio
    import json

    from fastapi.exceptions import RequestValidationError

    from app.main import validation_error_without_input

    error = RequestValidationError([{"type": "string_type", "loc": ("body", "login"), "msg": "Input should be a valid string",
                                     "input": {"login": ["x"], "password": "Secret-Echo-123"}}])
    response = asyncio.run(validation_error_without_input(None, error))

    assert response.status_code == 422
    assert "Secret-Echo-123" not in response.body.decode()
    assert json.loads(response.body)["detail"] == [{"type": "string_type", "loc": ["body", "login"], "msg": "Input should be a valid string"}]


def test_the_site_page_and_its_version_file_are_never_cached_but_hashed_chunks_may_be(tmp_path):
    # SHELL-02: a cached index.html or version.json would send a reloaded tab back to chunks the release removed.
    from fastapi import FastAPI
    from fastapi.staticfiles import StaticFiles

    from app.shared.security_headers import SecurityHeadersMiddleware

    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<!doctype html><title>ERP</title>", encoding="utf-8")
    (tmp_path / "version.json").write_text('{"version": "abc1234", "date": "", "news": []}', encoding="utf-8")
    (tmp_path / "assets" / "MachinesPage-abc.js").write_text("export {}", encoding="utf-8")
    site = FastAPI()
    site.add_middleware(SecurityHeadersMiddleware)
    site.mount("/", StaticFiles(directory=tmp_path, html=True), name="frontend")
    client = TestClient(site)

    assert client.get("/").headers["cache-control"] == "no-store"
    version = client.get("/version.json")
    assert version.status_code == 200 and version.json()["version"] == "abc1234"
    assert version.headers["cache-control"] == "no-store"
    assert "cache-control" not in client.get("/assets/MachinesPage-abc.js").headers
