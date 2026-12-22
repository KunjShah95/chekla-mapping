"""Runtime configuration for the Chekhla map backend.

Secrets live in environment variables or a local `.env` file (never committed).
Only the browser-restricted Maps JavaScript key is ever handed to the client
through `/api/config`; the server key stays on the server.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VALID_BASEMAPS = ("plan", "roadmap", "satellite", "hybrid", "terrain")
DEFAULT_GEOCODE_URL = "https://maps.googleapis.com/maps/api/geocode/json"


def parse_env_file(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if not path.exists():
        return out
    for raw in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        out[key.strip()] = value
    return out


def _as_bool(value: str | None) -> bool | None:
    if value is None or str(value).strip() == "":
        return None
    return str(value).strip().lower() not in ("0", "false", "no", "off")


def _as_int(value: str | None, default: int) -> int:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


@dataclass
class Settings:
    google_api_key: str = ""
    google_server_key: str = ""
    google_map_id: str = ""
    google_enabled: bool = False
    default_basemap: str = "plan"
    google_region: str = "IN"
    google_language: str = "en"
    geocode_url: str = DEFAULT_GEOCODE_URL
    google_timeout: float = 10.0
    geocode_cache_ttl: int = 300
    docs_dir: Path = field(default_factory=lambda: ROOT / "docs")
    output_dir: Path = field(default_factory=lambda: ROOT / "output")
    port: int = 5000

    def __post_init__(self) -> None:
        self.docs_dir = Path(self.docs_dir).resolve()
        self.output_dir = Path(self.output_dir).resolve()

    @property
    def geojson_path(self) -> Path:
        return self.output_dir / "chekhla_parcels_wgs84.geojson"

    @property
    def georef_path(self) -> Path:
        return self.output_dir / "chekhla_georef.json"

    @property
    def geocoding_configured(self) -> bool:
        return bool(self.google_server_key)

    @classmethod
    def from_env(
        cls,
        env: dict | None = None,
        *,
        env_file: Path | None = None,
        root: Path | None = None,
        load_dotenv: bool = True,
    ) -> "Settings":
        base = Path(root) if root else ROOT
        values: dict[str, str] = {}
        if load_dotenv:
            values.update(parse_env_file(base / ".env"))
        if env_file is not None:
            values.update(parse_env_file(Path(env_file)))
        if env is None:
            env = os.environ
        # Process environment / explicitly passed env overrides .env values.
        merged = dict(values)
        merged.update({str(k): str(v) for k, v in env.items() if v is not None})

        def get(name: str, default: str = "") -> str:
            return merged.get(name, default).strip()

        api_key = get("GOOGLE_MAPS_API_KEY") or get("GOOGLE_API_KEY")
        server_key = get("GOOGLE_MAPS_SERVER_KEY") or api_key
        enabled_flag = _as_bool(merged.get("GOOGLE_MAPS_ENABLED"))
        enabled = bool(api_key) if enabled_flag is None else bool(enabled_flag and api_key)
        default_basemap = get("GOOGLE_MAPS_DEFAULT_BASEMAP").lower()
        if default_basemap not in VALID_BASEMAPS:
            default_basemap = "roadmap" if enabled else "plan"

        return cls(
            google_api_key=api_key,
            google_server_key=server_key,
            google_map_id=get("GOOGLE_MAPS_MAP_ID"),
            google_enabled=enabled,
            default_basemap=default_basemap,
            google_region=get("GOOGLE_MAPS_REGION", "IN") or "IN",
            google_language=get("GOOGLE_MAPS_LANGUAGE", "en") or "en",
            geocode_url=get("GOOGLE_MAPS_GEOCODE_URL", DEFAULT_GEOCODE_URL) or DEFAULT_GEOCODE_URL,
            google_timeout=float(_as_int(get("GOOGLE_MAPS_TIMEOUT"), 10)),
            geocode_cache_ttl=_as_int(get("GOOGLE_MAPS_CACHE_TTL"), 300),
            docs_dir=Path(get("CHEKHLA_DOCS_DIR", str(base / "docs"))),
            output_dir=Path(get("CHEKHLA_OUTPUT_DIR", str(base / "output"))),
            port=_as_int(get("PORT"), 5000),
        )

    def public_config(self, map_store) -> dict:
        """Browser-safe configuration: never includes google_server_key."""
        summary = map_store.summary()
        gm: dict = {
            "enabled": bool(self.google_enabled and self.google_api_key),
            "apiKey": self.google_api_key if (self.google_enabled and self.google_api_key) else None,
            "mapId": self.google_map_id or None,
            "defaultBasemap": self.default_basemap,
            "region": self.google_region,
            "language": self.google_language,
            "geocodeEndpoint": "/api/geocode",
            "loadTimeoutMs": 8000,
        }
        if not gm["enabled"]:
            gm["reason"] = "not_configured" if not self.google_api_key else "disabled_by_env"
        return {
            "name": "Chekhla Survey Number Map",
            "googleMaps": gm,
            "map": {
                "available": summary["available"],
                "center": summary.get("center"),
                "bounds": summary.get("bounds"),
                "geojsonUrl": "/api/map/geojson",
                "georefUrl": "/api/map/georef",
                "features": summary.get("features", 0),
                "error": summary.get("error"),
            },
        }
