"""Regression tests for baseline HTTP security headers and Swagger/API compatibility."""

from fastapi.testclient import TestClient

from app.main import app


def test_security_headers_on_json_endpoints() -> None:
    client = TestClient(app)
    for path in ("/health", "/api/restaurants"):
        resp = client.get(path)
        assert resp.status_code == 200
        assert resp.headers.get("x-content-type-options") == "nosniff"
        assert resp.headers.get("x-frame-options") == "DENY"
        assert resp.headers.get("referrer-policy") == "strict-origin-when-cross-origin"
        assert resp.headers.get("content-security-policy") == (
            "default-src 'none'; frame-ancestors 'none'; base-uri 'none'"
        )


def test_swagger_and_redoc_exempt_from_strict_json_csp() -> None:
    client = TestClient(app)
    for path in ("/docs", "/redoc"):
        resp = client.get(path)
        assert resp.status_code == 200
        assert resp.headers.get("x-content-type-options") == "nosniff"
        assert resp.headers.get("x-frame-options") == "DENY"
        assert resp.headers.get("content-security-policy") is None


def test_hsts_enabled_only_in_production(monkeypatch) -> None:
    import app.main as main_mod

    client = TestClient(app)
    monkeypatch.setattr(main_mod.settings, "app_env", "development")
    dev_resp = client.get("/health")
    assert dev_resp.headers.get("strict-transport-security") is None

    monkeypatch.setattr(main_mod.settings, "app_env", "production")
    prod_resp = client.get("/health")
    assert prod_resp.headers.get("strict-transport-security") == (
        "max-age=31536000; includeSubDomains"
    )
