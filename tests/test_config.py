from __future__ import annotations

import json
from pathlib import Path

from backend.config import Settings, parse_env_file
from backend.data import MapStore


def _store(tmp_path: Path) -> MapStore:
    out = tmp_path / "output"
    out.mkdir(exist_ok=True)
    (out / "chekhla_parcels_wgs84.geojson").write_text(json.dumps({
        "type": "FeatureCollection",
        "bbox": [72.32, 23.03, 72.38, 23.08],
        "features": [{"type": "Feature", "properties": {"kind": "parcel", "parcelIndex": 0}, "geometry": {"type": "Point", "coordinates": [72.35, 23.06]}}],
    }), encoding="utf-8")
    (out / "chekhla_georef.json").write_text(json.dumps({
        "center": {"lat": 23.059, "lng": 72.355}, "feature_count": 1,
        "lon": [1, 0, 0], "lat": [0, 1, 0],
    }), encoding="utf-8")
    return MapStore(out)


def test_parse_env_file_handles_quotes_comments_and_blanks(tmp_path: Path):
    p = tmp_path / ".env"
    p.write_text(
        "# comment\n"
        "GOOGLE_MAPS_API_KEY=\"abc123\"\n"
        "GOOGLE_MAPS_ENABLED = 'false'\n"
        "\n"
        "NO_EQUALS_LINE\n"
        "EMPTY=\n"
        "OTHER = value=with=equals\n",
        encoding="utf-8",
    )
    parsed = parse_env_file(p)
    assert parsed["GOOGLE_MAPS_API_KEY"] == "abc123"
    assert parsed["GOOGLE_MAPS_ENABLED"] == "false"
    assert parsed["EMPTY"] == ""
    assert parsed["OTHER"] == "value=with=equals"
    assert parse_env_file(tmp_path / "missing.env") == {}


def test_disabled_without_key(tmp_path: Path):
    s = Settings.from_env(env={}, load_dotenv=False, root=tmp_path)
    cfg = s.public_config(_store(tmp_path))
    gm = cfg["googleMaps"]
    assert gm["enabled"] is False
    assert gm["apiKey"] is None
    assert gm["defaultBasemap"] == "plan"
    assert gm["reason"] == "not_configured"
    assert cfg["map"]["available"] is True
    assert cfg["map"]["features"] == 1
    assert cfg["map"]["center"] == {"lat": 23.059, "lng": 72.355}


def test_enabled_with_browser_key_defaults_to_roadmap(tmp_path: Path):
    s = Settings.from_env(env={"GOOGLE_MAPS_API_KEY": "browser-key"}, load_dotenv=False, root=tmp_path)
    cfg = s.public_config(_store(tmp_path))
    gm = cfg["googleMaps"]
    assert gm["enabled"] is True
    assert gm["apiKey"] == "browser-key"
    assert gm["defaultBasemap"] == "roadmap"
    assert "reason" not in gm
    assert s.google_server_key == "browser-key"
    assert s.geocoding_configured is True


def test_google_api_key_alias_is_accepted(tmp_path: Path):
    s = Settings.from_env(env={"GOOGLE_API_KEY": "alias-key"}, load_dotenv=False, root=tmp_path)
    assert s.google_api_key == "alias-key"
    assert s.public_config(_store(tmp_path))["googleMaps"]["enabled"] is True


def test_server_key_is_never_in_public_config(tmp_path: Path):
    s = Settings.from_env(env={
        "GOOGLE_MAPS_API_KEY": "browser-key",
        "GOOGLE_MAPS_SERVER_KEY": "super-secret-server-key",
    }, load_dotenv=False, root=tmp_path)
    cfg = s.public_config(_store(tmp_path))
    serialized = json.dumps(cfg)
    assert cfg["googleMaps"]["apiKey"] == "browser-key"
    assert "super-secret-server-key" not in serialized
    assert s.google_server_key == "super-secret-server-key"
    # The client used for geocoding should prefer the server-only key.
    from backend.google_maps import GoogleMapsClient
    client = GoogleMapsClient(s.google_server_key or s.google_api_key, http_get=lambda *a, **k: None)
    assert client.api_key == "super-secret-server-key"


def test_enabled_flag_off_disables_even_with_key(tmp_path: Path):
    s = Settings.from_env(env={
        "GOOGLE_MAPS_API_KEY": "browser-key",
        "GOOGLE_MAPS_ENABLED": "false",
    }, load_dotenv=False, root=tmp_path)
    gm = s.public_config(_store(tmp_path))["googleMaps"]
    assert gm["enabled"] is False
    assert gm["apiKey"] is None
    assert gm["reason"] == "disabled_by_env"


def test_default_basemap_validation(tmp_path: Path):
    s = Settings.from_env(env={
        "GOOGLE_MAPS_API_KEY": "browser-key",
        "GOOGLE_MAPS_DEFAULT_BASEMAP": "satellite",
    }, load_dotenv=False, root=tmp_path)
    assert s.default_basemap == "satellite"
    assert s.public_config(_store(tmp_path))["googleMaps"]["defaultBasemap"] == "satellite"

    bad = Settings.from_env(env={
        "GOOGLE_MAPS_API_KEY": "browser-key",
        "GOOGLE_MAPS_DEFAULT_BASEMAP": "not-a-basemap",
    }, load_dotenv=False, root=tmp_path)
    assert bad.default_basemap == "roadmap"

    plan = Settings.from_env(env={
        "GOOGLE_MAPS_API_KEY": "browser-key",
        "GOOGLE_MAPS_DEFAULT_BASEMAP": "plan",
    }, load_dotenv=False, root=tmp_path)
    assert plan.public_config(_store(tmp_path))["googleMaps"]["defaultBasemap"] == "plan"


def test_env_file_is_read_and_process_env_wins(tmp_path: Path):
    (tmp_path / ".env").write_text("GOOGLE_MAPS_API_KEY=from-dotenv\nGOOGLE_MAPS_MAP_ID=map-1\n", encoding="utf-8")
    s = Settings.from_env(env={"GOOGLE_MAPS_API_KEY": "from-env"}, root=tmp_path)
    assert s.google_api_key == "from-env"
    assert s.google_map_id == "map-1"
    from_file = Settings.from_env(env={}, root=tmp_path)
    assert from_file.google_api_key == "from-dotenv"


def test_summary_reports_missing_data(tmp_path: Path):
    store = MapStore(tmp_path / "empty")
    s = Settings.from_env(env={}, load_dotenv=False, root=tmp_path)
    cfg = s.public_config(store)
    assert cfg["map"]["available"] is False
    assert cfg["map"]["features"] == 0
    assert cfg["map"]["center"] is None
    assert "not generated" in cfg["map"]["error"]
