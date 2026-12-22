"""Loads the georeferenced map data served by the backend."""
from __future__ import annotations

import json
import threading
from pathlib import Path


class MapStore:
    """Cached access to the generated WGS84 GeoJSON and georeference metadata."""

    def __init__(self, output_dir: Path):
        self.output_dir = Path(output_dir)
        self.geojson_path = self.output_dir / "chekhla_parcels_wgs84.geojson"
        self.georef_path = self.output_dir / "chekhla_georef.json"
        self._lock = threading.Lock()
        self._cache: dict | None = None
        self._cache_key = None

    def _current_key(self):
        parts = []
        for p in (self.geojson_path, self.georef_path):
            try:
                st = p.stat()
                parts.append((str(p), st.st_mtime_ns, st.st_size))
            except FileNotFoundError:
                parts.append((str(p), None, None))
        return tuple(parts)

    def _load(self) -> dict:
        key = self._current_key()
        with self._lock:
            if self._cache is not None and self._cache_key == key:
                return self._cache
            geojson = None
            georef = None
            error = None
            if self.geojson_path.exists():
                try:
                    geojson = json.loads(self.geojson_path.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError) as exc:
                    error = f"geojson_unreadable: {exc}"
            if self.georef_path.exists():
                try:
                    georef = json.loads(self.georef_path.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError) as exc:
                    error = f"georef_unreadable: {exc}"
            self._cache = {"geojson": geojson, "georef": georef, "error": error}
            self._cache_key = key
            return self._cache

    def geojson(self) -> dict | None:
        return self._load()["geojson"]

    def georef(self) -> dict | None:
        return self._load()["georef"]

    def summary(self) -> dict:
        d = self._load()
        gj, gr = d["geojson"], d["georef"]
        available = isinstance(gj, dict) and isinstance(gj.get("features"), list)
        if not available:
            return {
                "available": False,
                "features": 0,
                "center": None,
                "bounds": None,
                "error": d["error"] or "map data not generated (run build/build_geo.py)",
            }
        bbox = gj.get("bbox")
        bounds = None
        if isinstance(bbox, list) and len(bbox) == 4:
            bounds = {"west": bbox[0], "south": bbox[1], "east": bbox[2], "north": bbox[3]}
        center = None
        if isinstance(gr, dict) and isinstance(gr.get("center"), dict):
            center = gr["center"]
        elif bounds:
            center = {
                "lat": (bounds["south"] + bounds["north"]) / 2.0,
                "lng": (bounds["west"] + bounds["east"]) / 2.0,
            }
        return {
            "available": True,
            "features": len(gj["features"]),
            "center": center,
            "bounds": bounds,
            "data_version": gr.get("feature_count") if isinstance(gr, dict) else None,
            "error": None,
        }
