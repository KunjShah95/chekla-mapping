"""Generate WGS84 map data and re-render the site with the georeferenced template.

Outputs:
  output/chekhla_parcels_wgs84.geojson  parcels, estimated points and boundary in WGS84
  output/chekhla_georef.json            affine + provenance + bounds (embedded as D.geo)
  docs/index.html                       re-rendered from build/template.html
  output/chekhla_map.html               same content, kept in sync

Run:  python build/build_geo.py
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import georef  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "output"
DOCS = ROOT / "docs"
TEMPLATE = Path(__file__).resolve().parent / "template.html"

SRC_GEOJSON = OUT / "chekhla_parcels.geojson"
DST_GEOJSON = OUT / "chekhla_parcels_wgs84.geojson"
GEOREF_JSON = OUT / "chekhla_georef.json"
SITE_HTML = DOCS / "index.html"
OUT_HTML = OUT / "chekhla_map.html"


def attach_identity(features: list[dict]) -> None:
    """Add frontend-friendly id/kind/survey properties.

    Source GeoJSON order is: parcel polygons (same order as ``D.parcels`` in the
    page), estimated-position points, then the village boundary.  The Google
    Maps Data layer uses these properties to style, click and highlight the
    same parcels the SVG plan view renders.
    """
    parcel_index = 0
    for f in features:
        props = f["properties"]
        if props.get("estimated_position"):
            props["kind"] = "estimate"
            nos = props.get("survey_nos") or []
            props["survey"] = nos[0] if nos else None
        elif isinstance(props.get("label"), str) and props["label"].endswith("village boundary"):
            props["kind"] = "boundary"
            props["survey"] = None
        else:
            props["kind"] = "parcel"
            props["parcelIndex"] = parcel_index
            parcel_index += 1
            nos = props.get("survey_nos") or []
            props["survey"] = nos[0] if nos else None


def build_geojson() -> dict:
    src = json.loads(SRC_GEOJSON.read_text(encoding="utf-8"))
    out_features = []
    for f in src["features"]:
        props = dict(f.get("properties") or {})
        out_features.append({
            "type": "Feature",
            "properties": props,
            "geometry": georef.transform_geometry(f["geometry"]),
        })
    attach_identity(out_features)
    bounds = georef.bounds_of_geometries([f["geometry"] for f in out_features])
    out = {
        "type": "FeatureCollection",
        "name": "chekhla_parcels_wgs84",
        "crs_note": "WGS84 longitude/latitude (EPSG:4326). Transformed from the AUDA DP extract sheet; "
                    "approximate viewing geometry, not a cadastral survey.",
        "georeference": {
            "source": georef.PROVENANCE["source"],
            "method": georef.PROVENANCE["method"],
            "accuracy_note": georef.PROVENANCE["accuracy_note"],
            "affine_d_to_lon": list(georef.LON),
            "affine_d_to_lat": list(georef.LAT),
            "page_offset_xy": [georef.PAGE_OFFSET_X, georef.PAGE_OFFSET_Y],
        },
        "bbox": [bounds["west"], bounds["south"], bounds["east"], bounds["north"]],
        "features": out_features,
    }
    DST_GEOJSON.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"wrote {DST_GEOJSON.relative_to(ROOT)} ({len(out_features)} features, bbox {out['bbox']})")
    return out


def write_georef(out_geojson: dict) -> dict:
    md = georef.metadata(2383, 1829)
    md["wgs84_bbox"] = out_geojson["bbox"]
    md["feature_count"] = len(out_geojson["features"])
    md["source_geojson"] = "output/chekhla_parcels.geojson"
    md["wgs84_geojson"] = "output/chekhla_parcels_wgs84.geojson"
    GEOREF_JSON.write_text(json.dumps(md, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"wrote {GEOREF_JSON.relative_to(ROOT)} (center {md['center']})")
    return md


def _extract_current(site_html: Path):
    html = site_html.read_text(encoding="utf-8")
    m = re.search(r"const D = (\{.*?\});\n", html, re.S)
    if not m:
        raise SystemExit("could not find embedded data D in docs/index.html")
    data = json.loads(m.group(1))
    bm = re.search(r'href="data:image/jpeg;base64,([A-Za-z0-9+/=]+)"', html)
    if not bm:
        raise SystemExit("could not find embedded background image in docs/index.html")
    return data, bm.group(1)


def render_site(md: dict) -> None:
    """Re-render docs/index.html + output/chekhla_map.html from build/template.html.

    Uses the data + background raster already embedded in the current site, so
    the georeferenced template can be applied without the source PDF / workbook.
    """
    data, bg = _extract_current(SITE_HTML)
    # Do not persist an oversized/duplicated copy of the provenance note in every build.
    data.pop("geo", None)
    data["geo"] = md
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    tpl = TEMPLATE.read_text(encoding="utf-8")
    html = tpl.replace("/*__DATA__*/null", payload).replace("__BG__", bg)
    SITE_HTML.write_text(html, encoding="utf-8")
    OUT_HTML.write_text(html, encoding="utf-8")
    print(f"re-rendered {SITE_HTML.relative_to(ROOT)} and {OUT_HTML.relative_to(ROOT)} "
          f"({len(html) / 1e6:.1f} MB)")


def main() -> int:
    gj = build_geojson()
    md = write_georef(gj)
    if SITE_HTML.exists():
        render_site(md)
    else:
        print("docs/index.html not found; skipped site render")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
