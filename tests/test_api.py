from __future__ import annotations

import json
from pathlib import Path

import pytest

from backend import create_app
from backend.config import Settings
from backend.google_maps import GoogleMapsClient

ROOT = Path(__file__).resolve().parents[1]
BROWSER_KEY = "browser-key-xyz"
SERVER_KEY = "server-secret-xyz-123"


def _write_data(root: Path, features: list | None = None) -> None:
    out = root / "output"
    out.mkdir(parents=True, exist_ok=True)
    docs = root / "docs"
    docs.mkdir(parents=True, exist_ok=True)
    (docs / "index.html").write_text("<!doctype html><title>Chekhla</title><p>map</p>", encoding="utf-8")
    if features is None:
        features = [
            {"type": "Feature", "properties": {"kind": "parcel", "parcelIndex": 0, "survey": 254, "label": "254"},
             "geometry": {"type": "Polygon", "coordinates": [[[72.36, 23.06], [72.361, 23.06], [72.361, 23.061], [72.36, 23.06]]]}},
            {"type": "Feature", "properties": {"kind": "estimate", "survey": 7},
             "geometry": {"type": "Point", "coordinates": [72.362, 23.062]}},
            {"type": "Feature", "properties": {"kind": "boundary"},
             "geometry": {"type": "Polygon", "coordinates": [[[72.35, 23.05], [72.37, 23.05], [72.37, 23.07], [72.35, 23.05]]]}},
        ]
    (out / "chekhla_parcels_wgs84.geojson").write_text(json.dumps({
        "type": "FeatureCollection",
        "bbox": [72.36, 23.06, 72.37, 23.07],
        "features": features,
    }), encoding="utf-8")
    (out / "chekhla_georef.json").write_text(json.dumps({
        "center": {"lat": 23.059, "lng": 72.355},
        "bounds": {"west": 72.32, "south": 23.03, "east": 72.39, "north": 23.08},
        "lon": [1, 0, 72.32], "lat": [0, -1, 23.08],
        "feature_count": len(features),
    }), encoding="utf-8")


def _settings(root: Path, **overrides) -> Settings:
    kwargs = dict(
        google_api_key=BROWSER_KEY,
        google_server_key=SERVER_KEY,
        google_enabled=True,
        default_basemap="roadmap",
        docs_dir=root / "docs",
        output_dir=root / "output",
    )
    kwargs.update(overrides)
    return Settings(**kwargs)


def _client(root: Path, client=None, **overrides):
    app = create_app(_settings(root, **overrides), client)
    return app, app.test_client()


def test_index_is_served_with_no_store(tmp_path):
    _write_data(tmp_path)
    _, c = _client(tmp_path)
    r = c.get("/")
    assert r.status_code == 200
    assert r.mimetype == "text/html"
    assert b"Chekhla" in r.data
    assert r.headers["Cache-Control"] == "no-store"
    # No API key has any business on the HTML page itself.
    assert BROWSER_KEY.encode() not in r.data
    assert SERVER_KEY.encode() not in r.data
    assert c.get("/index.html").status_code == 200
    assert c.get("/docs/").status_code == 200
    assert c.get("/docs/index.html").status_code == 200
    rr = c.get("/docs")
    assert rr.status_code == 302 and rr.headers["Location"] == "/"
    assert c.get("/favicon.ico").status_code == 204


def test_index_missing_returns_503_json(tmp_path):
    _, c = _client(tmp_path, google_enabled=False, google_api_key="", google_server_key="")
    r = c.get("/")
    assert r.status_code == 503
    assert r.get_json()["error"]["code"] == "page_missing"
    assert r.headers["Cache-Control"] == "no-store"


def test_config_endpoint_exposes_browser_key_but_never_server_key(tmp_path):
    _write_data(tmp_path)
    _, c = _client(tmp_path)
    r = c.get("/api/config")
    assert r.status_code == 200
    assert r.headers["Cache-Control"] == "no-store"
    cfg = r.get_json()
    gm = cfg["googleMaps"]
    assert gm["enabled"] is True
    assert gm["apiKey"] == BROWSER_KEY
    assert gm["defaultBasemap"] == "roadmap"
    assert gm["geocodeEndpoint"] == "/api/geocode"
    assert gm["mapId"] is None
    assert "reason" not in gm
    assert cfg["map"]["available"] is True
    assert cfg["map"]["features"] == 3
    assert cfg["map"]["geojsonUrl"] == "/api/map/geojson"
    assert cfg["map"]["georefUrl"] == "/api/map/georef"
    assert cfg["map"]["center"] == {"lat": 23.059, "lng": 72.355}
    text = r.get_data(as_text=True)
    assert SERVER_KEY not in text
    assert "server-secret" not in text


def test_config_endpoint_without_key_disables_google(tmp_path):
    _write_data(tmp_path)
    s = Settings.from_env(env={}, load_dotenv=False, root=tmp_path)
    c = create_app(s).test_client()
    r = c.get("/api/config")
    assert r.status_code == 200
    gm = r.get_json()["googleMaps"]
    assert gm["enabled"] is False
    assert gm["apiKey"] is None
    assert gm["defaultBasemap"] == "plan"
    assert gm["reason"] == "not_configured"
    assert gm["geocodeEndpoint"] == "/api/geocode"


def test_health_endpoint(tmp_path):
    _write_data(tmp_path)
    _, c = _client(tmp_path)
    r = c.get("/api/health")
    assert r.status_code == 200
    body = r.get_json()
    assert body["status"] == "ok"
    assert body["map_available"] is True
    assert body["map_features"] == 3
    assert body["google_maps"] == {"enabled": True, "configured": True, "reason": None, "geocoding_configured": True}
    assert SERVER_KEY not in r.get_data(as_text=True)
    assert BROWSER_KEY not in r.get_data(as_text=True)


def test_health_reports_missing_data_and_google(tmp_path):
    _, c = _client(tmp_path, google_api_key="", google_enabled=False, google_server_key="")
    body = c.get("/api/health").get_json()
    assert body["map_available"] is False
    assert body["map_features"] == 0
    assert body["google_maps"]["enabled"] is False
    assert body["google_maps"]["configured"] is False
    assert body["google_maps"]["geocoding_configured"] is False
    assert body["google_maps"]["reason"] == "not_configured"


def test_geojson_endpoint_returns_features_and_cache_header(tmp_path):
    _write_data(tmp_path)
    _, c = _client(tmp_path)
    r = c.get("/api/map/geojson")
    assert r.status_code == 200
    assert r.mimetype == "application/json"
    assert "max-age=60" in r.headers["Cache-Control"]
    assert r.headers["Access-Control-Allow-Origin"] == "*"
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    gj = r.get_json()
    assert gj["type"] == "FeatureCollection"
    assert len(gj["features"]) == 3
    assert gj["features"][0]["properties"]["parcelIndex"] == 0
    # The browser key is only served through /api/config.
    assert BROWSER_KEY not in r.get_data(as_text=True)
    assert SERVER_KEY not in r.get_data(as_text=True)


def test_georef_endpoint_returns_metadata(tmp_path):
    _write_data(tmp_path)
    _, c = _client(tmp_path)
    r = c.get("/api/map/georef")
    assert r.status_code == 200
    assert r.headers["Cache-Control"] == "no-store"
    assert r.get_json()["center"] == {"lat": 23.059, "lng": 72.355}
    assert r.get_json()["feature_count"] == 3


def test_missing_data_endpoints_return_404_json(tmp_path):
    _, c = _client(tmp_path)
    for url, code in [("/api/map/geojson", "map_unavailable"), ("/api/map/georef", "georef_unavailable")]:
        r = c.get(url)
        assert r.status_code == 404
        assert r.get_json()["error"]["code"] == code
        assert r.headers["Cache-Control"] == "no-store"


def test_corrupt_geojson_is_treated_as_unavailable(tmp_path):
    _write_data(tmp_path)
    (tmp_path / "output" / "chekhla_parcels_wgs84.geojson").write_text("{not json", encoding="utf-8")
    _, c = _client(tmp_path)
    r = c.get("/api/map/geojson")
    assert r.status_code == 404
    assert r.get_json()["error"]["code"] == "map_unavailable"
    health = c.get("/api/health").get_json()
    assert health["map_available"] is False
    cfg = c.get("/api/config").get_json()
    assert cfg["map"]["available"] is False
    assert "geojson_unreadable" in cfg["map"]["error"]


def test_geocode_route_uses_server_key_and_not_browser_key(tmp_path):
    _write_data(tmp_path)
    calls = []

    class Resp:
        status_code = 200

        @staticmethod
        def json():
            return {"status": "OK", "results": [{"formatted_address": "Chekhla", "geometry": {"location": {"lat": 23.06, "lng": 72.37}}}]}

    app, c = _client(tmp_path, client=None)
    proxy_client = app.extensions["chekhla"]["google"]
    proxy_client._http_get = lambda url, params=None, timeout=None: calls.append(dict(params)) or Resp()
    r = c.get("/api/geocode?q=Chekhla")
    assert r.status_code == 200
    assert calls[0]["key"] == SERVER_KEY
    assert calls[0]["address"] == "Chekhla"
    assert BROWSER_KEY not in r.get_data(as_text=True)
    assert SERVER_KEY not in r.get_data(as_text=True)
    body = r.get_json()
    assert body["results"][0]["lat"] == 23.06
    # Second identical request hits the in-process cache, not Google.
    r2 = c.get("/api/geocode?q=chekhla")
    assert r2.status_code == 200
    assert r2.get_json()["cached"] is True
    assert len(calls) == 1


def test_geocode_route_without_any_key_returns_503(tmp_path):
    _write_data(tmp_path)
    _, c0 = _client(tmp_path, google_api_key="", google_server_key="", google_enabled=False)
    r = c0.get("/api/geocode?q=Chekhla")
    assert r.status_code == 503
    assert r.get_json()["error"]["code"] == "google_not_configured"


def test_injected_google_client_is_used_for_geocode(tmp_path):
    _write_data(tmp_path)

    class Stub:
        configured = True

        def __init__(self):
            self.seen = []

        def geocode(self, query, **kwargs):
            self.seen.append((query, kwargs))
            return {"query": query, "status": "OK", "results": [], "cached": False}

    stub = Stub()
    _, c = _client(tmp_path, client=stub)
    r = c.get("/api/geocode?q=Chekhla&region=IN")
    assert r.status_code == 200
    assert stub.seen[0][0] == "Chekhla"
    assert stub.seen[0][1]["region"] == "IN"


@pytest.mark.skipif(not (ROOT / "output" / "chekhla_parcels_wgs84.geojson").exists(), reason="generated data missing")
def test_real_generated_data_is_served_by_backend():
    s = Settings(google_api_key="", google_server_key="", google_enabled=False,
                 docs_dir=ROOT / "docs", output_dir=ROOT / "output")
    c = create_app(s, GoogleMapsClient("")).test_client()

    gj = c.get("/api/map/geojson").get_json()
    assert len(gj["features"]) == 2334
    kinds = {}
    for f in gj["features"]:
        kinds[f["properties"]["kind"]] = kinds.get(f["properties"]["kind"], 0) + 1
    assert kinds == {"parcel": 2210, "estimate": 123, "boundary": 1}
    assert gj["features"][642]["properties"]["parcelIndex"] == 642
    assert gj["features"][642]["properties"]["label"] == "254"
    assert gj["bbox"] == pytest.approx([72.322521, 23.0361704, 72.3875915, 23.0819261])

    gr = c.get("/api/map/georef").get_json()
    assert gr["feature_count"] == 2334
    assert gr["center"]["lat"] == pytest.approx(23.0591053, abs=1e-6)
    assert gr["center"]["lng"] == pytest.approx(72.3550318, abs=1e-6)

    cfg = c.get("/api/config").get_json()
    assert cfg["map"]["available"] is True
    assert cfg["map"]["features"] == 2334
    assert cfg["map"]["center"] == gr["center"]

    page = c.get("/")
    assert page.status_code == 200
    assert b'id="gmap"' in page.data
    assert b'id="basemap"' in page.data
    assert b'"geo":{"lon"' in page.data
    assert b"__chekhlaGmapsReady_" in page.data
    assert b"/*__DATA__*/null" not in page.data
    assert b"__BG__" not in page.data
    # docs/index.html and output/chekhla_map.html are kept byte-identical.
    assert page.data == (ROOT / "output" / "chekhla_map.html").read_bytes()
