from __future__ import annotations

import json

import pytest

from backend import create_app
from backend.config import Settings
from backend.google_maps import GoogleMapsClient, GoogleMapsError

SECRET = "server-secret-key-do-not-leak-987"


class FakeResp:
    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


def _client(handler, **kwargs):
    calls = []

    def http_get(url, params=None, timeout=None):
        calls.append({"url": url, "params": dict(params or {}), "timeout": timeout})
        return handler(url, params or {}, timeout)

    client = GoogleMapsClient(SECRET, http_get=http_get, **kwargs)
    client.calls = calls
    return client


def test_geocode_ok_normalises_results_and_sends_key_server_side():
    payload = {
        "status": "OK",
        "results": [{
            "formatted_address": "Chekhla, Gujarat 382110, India",
            "place_id": "place-1",
            "types": ["locality", "political"],
            "geometry": {"location": {"lat": 23.06, "lng": 72.37}, "location_type": "APPROXIMATE",
                         "viewport": {"north": 23.1, "south": 23.0, "east": 72.4, "west": 72.3}},
        }],
    }
    client = _client(lambda *a: FakeResp(200, payload), endpoint="https://geo.example/json", timeout=7)
    out = client.geocode("Chekhla, Sanand", region="IN", language="en")
    assert out["status"] == "OK"
    assert out["cached"] is False
    assert out["query"] == "Chekhla, Sanand"
    r = out["results"][0]
    assert r["lat"] == 23.06 and r["lng"] == 72.37
    assert r["formatted_address"].startswith("Chekhla")
    assert r["viewport"]["north"] == 23.1
    call = client.calls[0]
    assert call["url"] == "https://geo.example/json"
    assert call["params"] == {"address": "Chekhla, Sanand", "key": SECRET, "region": "IN", "language": "en"}
    assert call["timeout"] == 7


def test_geocode_cache_avoids_second_upstream_call():
    payload = {"status": "OK", "results": [{"formatted_address": "A", "geometry": {"location": {"lat": 1, "lng": 2}}}]}
    client = _client(lambda *a: FakeResp(200, payload), cache_ttl=300)
    first = client.geocode("Chekhla")
    second = client.geocode("  chekhla  ")
    assert len(client.calls) == 1
    assert first["cached"] is False
    assert second["cached"] is True
    assert second["results"][0]["lat"] == 1
    # The cached payload is copied, so callers cannot mutate our cache entry.
    second["results"].append({"x": 1})
    third = client.geocode("CHEKHLA")
    assert len(third["results"]) == 1


def test_geocode_zero_results_is_cached():
    client = _client(lambda *a: FakeResp(200, {"status": "ZERO_RESULTS", "results": []}))
    first = client.geocode("nowhere")
    second = client.geocode("nowhere")
    assert first["status"] == "ZERO_RESULTS" and first["results"] == []
    assert second["cached"] is True
    assert len(client.calls) == 1


def test_geocode_request_denied_redacts_key():
    payload = {"status": "REQUEST_DENIED", "results": [], "error_message": f"API key {SECRET} is invalid"}
    client = _client(lambda *a: FakeResp(200, payload))
    with pytest.raises(GoogleMapsError) as exc:
        client.geocode("Chekhla")
    err = exc.value
    assert err.code == "google_request_denied"
    assert err.http_status == 502
    assert SECRET not in err.message
    assert "[redacted]" in err.message


def test_geocode_http_error_redacts_key():
    payload = {"error_message": f"Bad request for key {SECRET}"}
    client = _client(lambda *a: FakeResp(403, payload))
    with pytest.raises(GoogleMapsError) as exc:
        client.geocode("Chekhla")
    assert exc.value.code == "google_upstream_error"
    assert SECRET not in exc.value.message
    assert "[redacted]" in exc.value.message


def test_geocode_rate_limit_and_over_query_limit():
    limited = _client(lambda *a: FakeResp(429, {"error": "slow down"}))
    with pytest.raises(GoogleMapsError) as exc:
        limited.geocode("Chekhla")
    assert (exc.value.code, exc.value.http_status) == ("google_quota_exceeded", 429)

    over = _client(lambda *a: FakeResp(200, {"status": "OVER_QUERY_LIMIT", "results": []}))
    with pytest.raises(GoogleMapsError) as exc:
        over.geocode("Chekhla")
    assert (exc.value.code, exc.value.http_status) == ("google_quota_exceeded", 429)


def test_geocode_network_exception_is_normalised():
    def boom(*a):
        raise TimeoutError("connect timed out")

    client = _client(boom)
    with pytest.raises(GoogleMapsError) as exc:
        client.geocode("Chekhla")
    assert exc.value.code == "google_upstream_unavailable"
    assert exc.value.http_status == 502
    assert "TimeoutError" in exc.value.message
    assert SECRET not in exc.value.message


def test_geocode_not_configured_and_empty_query():
    client = GoogleMapsClient("")
    assert client.configured is False
    with pytest.raises(GoogleMapsError) as exc:
        client.geocode("Chekhla")
    assert (exc.value.code, exc.value.http_status) == ("google_not_configured", 503)
    with pytest.raises(ValueError):
        client.geocode("   ")


def test_geocode_non_json_upstream_response():
    client = _client(lambda *a: FakeResp(500, ValueError("not json")))
    with pytest.raises(GoogleMapsError) as exc:
        client.geocode("Chekhla")
    assert exc.value.code == "google_upstream_error"
    assert "HTTP 500" in exc.value.message


def test_geocode_invalid_request_status():
    client = _client(lambda *a: FakeResp(200, {"status": "INVALID_REQUEST"}))
    with pytest.raises(GoogleMapsError) as exc:
        client.geocode("Chekhla")
    assert exc.value.code == "google_invalid_request"


# ---- Flask route integration ---------------------------------------------------------

def _app(client, tmp_path):
    settings = Settings(
        google_api_key="browser-key",
        google_server_key=SECRET,
        google_enabled=True,
        default_basemap="roadmap",
        docs_dir=tmp_path,
        output_dir=tmp_path,
    )
    return create_app(settings, client)


def test_geocode_route_success(tmp_path):
    payload = {"status": "OK", "results": [{"formatted_address": "Chekhla", "geometry": {"location": {"lat": 23.06, "lng": 72.37}}}]}
    client = _client(lambda *a: FakeResp(200, payload))
    resp = _app(client, tmp_path).test_client().get("/api/geocode?q=Chekhla&region=IN&language=en")
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["results"][0]["lat"] == 23.06
    assert body["cached"] is False
    assert resp.headers["Cache-Control"] == "no-store"
    assert resp.headers["Access-Control-Allow-Origin"] == "*"
    assert SECRET not in resp.get_data(as_text=True)
    assert client.calls[0]["params"]["region"] == "IN"
    assert client.calls[0]["params"]["language"] == "en"


def test_geocode_route_uses_defaults_from_settings(tmp_path):
    client = _client(lambda *a: FakeResp(200, {"status": "ZERO_RESULTS", "results": []}))
    settings = Settings(google_api_key="k", google_enabled=True, google_region="IN", google_language="gu",
                        docs_dir=tmp_path, output_dir=tmp_path)
    app = create_app(settings, client)
    resp = app.test_client().get("/api/geocode?q=Chekhla")
    assert resp.status_code == 200
    assert client.calls[0]["params"]["region"] == "IN"
    assert client.calls[0]["params"]["language"] == "gu"


def test_geocode_route_validates_query(tmp_path):
    client = _client(lambda *a: FakeResp(200, {"status": "OK", "results": []}))
    app = _app(client, tmp_path)
    c = app.test_client()
    missing = c.get("/api/geocode")
    assert missing.status_code == 400
    assert missing.get_json()["error"]["code"] == "invalid_query"
    blank = c.get("/api/geocode?q=%20%20")
    assert blank.status_code == 400
    too_long = c.get("/api/geocode?q=" + "a" * 201)
    assert too_long.status_code == 400
    assert too_long.get_json()["error"]["code"] == "invalid_query"
    assert client.calls == []


def test_geocode_route_error_is_safe(tmp_path):
    payload = {"status": "REQUEST_DENIED", "results": [], "error_message": f"key {SECRET} denied"}
    client = _client(lambda *a: FakeResp(200, payload))
    app = _app(client, tmp_path)
    resp = app.test_client().get("/api/geocode?q=Chekhla")
    assert resp.status_code == 502
    body = resp.get_json()
    assert body["error"]["code"] == "google_request_denied"
    assert SECRET not in resp.get_data(as_text=True)

    limited = _client(lambda *a: FakeResp(429, {}))
    resp = _app(limited, tmp_path).test_client().get("/api/geocode?q=Chekhla")
    assert resp.status_code == 429
    assert resp.get_json()["error"]["code"] == "google_quota_exceeded"


def test_geocode_route_not_configured(tmp_path):
    app = _app(GoogleMapsClient(""), tmp_path)
    resp = app.test_client().get("/api/geocode?q=Chekhla")
    assert resp.status_code == 503
    assert resp.get_json()["error"]["code"] == "google_not_configured"


def test_geocode_route_unexpected_client_error_is_500_without_details(tmp_path):
    class Exploding:
        configured = True

        def geocode(self, *a, **k):
            raise RuntimeError("secret internal detail " + SECRET)

    app = _app(Exploding(), tmp_path)
    resp = app.test_client().get("/api/geocode?q=Chekhla")
    assert resp.status_code == 500
    text = resp.get_data(as_text=True)
    assert "internal detail" not in text
    assert SECRET not in text
    assert json.loads(text)["error"]["code"] == "internal_error"
