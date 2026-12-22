"""Georeference for the Chekhla survey-number map.

The source sheet (CHEKHLA.pdf, the AUDA DP 2021 per-village extract) is not
georeferenced: its own /VP viewport is empty.  It *is* a direct crop of the
NW part sheet (DP 2021 AUDA Final-1.pdf), so we can recover its position on
the Earth:

1. Align the extract's 2,693 survey-number labels to the same labels on the
   NW part sheet.  Voting on page-space offsets gives one overwhelming mode
   at (5411.2, 11079.1) pt (444 exact label matches vs 3 for the runner-up).
2. Convert part-sheet page space to ground coordinates using the AUDA DP
   grid fit + ground correction used by the geomapping project
   (grid scale / TM projection, central meridian 71.5E, ground affine +
   local warp).
3. Fit a longitude/latitude affine in the map-data coordinate system
   (D coords = PDF page points shifted by the map crop) over the sheet.  The
   affine tracks the exact projection to within ~2 m across the whole sheet.

Checks against independent ground positions from the AUDA part sheet:
- The gamtal label "CHEKHLA BL.NO" (D coords 1702, 885) lands ~50 m from the
  part sheet's own CHEKHLA place label at 72.36919, 23.05933 (the difference
  is label centring, not georeference error).
- The village centre lands at ~72.355E, 23.059N -- Chekhla, Sanand taluka,
  Ahmedabad district.

The result is a viewing aid on top of Google Maps, not a cadastral survey.
"""
from __future__ import annotations

import math

# Map-data ("D") coordinates are PDF page coordinates shifted by the map crop:
#   d_x = page_x - 0.0
#   d_y = page_y - 3.0
PAGE_OFFSET_X = 0.0
PAGE_OFFSET_Y = 3.0

# Affine from map-data (D) coordinates (PDF points, y down) to WGS84:
#   lon = LON[0] * x + LON[1] * y + LON[2]
#   lat = LAT[0] * x + LAT[1] * y + LAT[2]
LON = (2.7528679860587076e-05, -1.457565546036932e-07, 72.32236468594616)
LAT = (-1.55931740061078e-07, -2.5473068896806478e-05, 23.082586222463064)

# Registration of the extract on the NW part sheet (page space, y down).
PART_BLOCK = "NW"
PART_OFFSET_X = 5411.2
PART_OFFSET_Y = 11079.1
PART_PAGE_HEIGHT = 12240.0
LABEL_MATCH_VOTES = 444

# Page-size of the source sheet and its map crop (from build_map.py).
SOURCE_PAGE_W = 2383.429931640625
SOURCE_PAGE_H = 1839.719970703125

PROVENANCE = {
    "source": "AUDA DP 2021 per-village extract CHEKHLA.pdf (Chekhla, Sanand, Ahmedabad)",
    "method": "label-offset registration onto AUDA DP 2021 NW part sheet + AUDA sheet georeference fit",
    "part_block": PART_BLOCK,
    "part_offset_pt": [PART_OFFSET_X, PART_OFFSET_Y],
    "matched_labels": LABEL_MATCH_VOTES,
    "page_offset_xy": [PAGE_OFFSET_X, PAGE_OFFSET_Y],
    "accuracy_note": "Viewing aid only: derived from the AUDA DP sheet (ground accuracy ~tens of metres, "
                     "inherits AUDA DP 2021 georeference); not a cadastral or survey measurement.",
    "landmark_checks": [
        {
            "name": "CHEKHLA BL.NO gamtal label",
            "d_point": [1702.0, 885.0],
            "reference_lonlat": [72.3691904, 23.0593314],
            "distance_m_approx": 50.0,
        },
        {
            "name": "CHEKHLA village place label (north)",
            "d_point": [1804.0, 1237.0],
            "reference_lonlat": [72.3632506, 23.0651621],
            "distance_m_approx": 1000.0,
            "note": "place-name labels are positioned where the text fits, not at a surveyed point",
        },
    ],
}


def d_to_lonlat(x: float, y: float) -> tuple[float, float]:
    """Map-data (D) coordinates -> (longitude, latitude) in WGS84."""
    lon = LON[0] * x + LON[1] * y + LON[2]
    lat = LAT[0] * x + LAT[1] * y + LAT[2]
    return lon, lat


def page_to_lonlat(px: float, py: float) -> tuple[float, float]:
    """PDF page coordinates (as stored in output/chekhla_parcels.geojson) -> lon/lat."""
    return d_to_lonlat(px - PAGE_OFFSET_X, py - PAGE_OFFSET_Y)


def d_to_latlng(x: float, y: float) -> dict:
    lon, lat = d_to_lonlat(x, y)
    return {"lat": lat, "lng": lon}


def _inverse_affine() -> tuple[float, ...]:
    """Inverse of the 2x2 affine, returned as (m00, m01, m10, m11)."""
    a, b = LON[0], LON[1]
    d, e = LAT[0], LAT[1]
    det = a * e - b * d
    return (e / det, -b / det, -d / det, a / det)


def lonlat_to_d(lon: float, lat: float) -> tuple[float, float]:
    """Inverse of d_to_lonlat (useful for tests and diagnostics)."""
    m00, m01, m10, m11 = _inverse_affine()
    u = lon - LON[2]
    v = lat - LAT[2]
    return m00 * u + m01 * v, m10 * u + m11 * v


def _transform_point(coords) -> list:
    lon, lat = page_to_lonlat(coords[0], coords[1])
    return [round(lon, 7), round(lat, 7)]


def transform_geometry(geom: dict) -> dict:
    """GeoJSON geometry in PDF page coordinates -> WGS84 geometry."""
    t = geom["type"]
    if t == "Point":
        return {"type": "Point", "coordinates": _transform_point(geom["coordinates"])}
    if t == "MultiPoint":
        return {"type": "MultiPoint", "coordinates": [_transform_point(c) for c in geom["coordinates"]]}
    if t == "LineString":
        return {"type": "LineString", "coordinates": [_transform_point(c) for c in geom["coordinates"]]}
    if t == "MultiLineString":
        return {"type": "MultiLineString",
                "coordinates": [[_transform_point(c) for c in line] for line in geom["coordinates"]]}
    if t == "Polygon":
        return {"type": "Polygon",
                "coordinates": [[_transform_point(c) for c in ring] for ring in geom["coordinates"]]}
    if t == "MultiPolygon":
        return {"type": "MultiPolygon",
                "coordinates": [[[_transform_point(c) for c in ring] for ring in poly]
                                for poly in geom["coordinates"]]}
    if t == "GeometryCollection":
        return {"type": "GeometryCollection",
                "geometries": [transform_geometry(g) for g in geom["geometries"]]}
    raise ValueError(f"Unsupported geometry type: {t}")


def _walk_coords(coords):
    if isinstance(coords[0], (int, float)):
        yield coords
    else:
        for c in coords:
            yield from _walk_coords(c)


def bounds_of_geometries(geometries) -> dict:
    """WGS84 bounds of transformed geometries."""
    lons, lats = [], []
    for g in geometries:
        for lon, lat in _walk_coords(g["coordinates"]):
            lons.append(lon)
            lats.append(lat)
    return {
        "west": min(lons), "south": min(lats),
        "east": max(lons), "north": max(lats),
    }


def map_bbox_to_lonlat(bounds) -> dict:
    """D-coordinate bbox [x0, y0, x1, y1] -> WGS84 bounds dict."""
    x0, y0, x1, y1 = bounds
    corners = [d_to_lonlat(x, y) for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]
    return {
        "west": min(c[0] for c in corners),
        "south": min(c[1] for c in corners),
        "east": max(c[0] for c in corners),
        "north": max(c[1] for c in corners),
    }


def metadata(w: float, h: float) -> dict:
    """Small geo block embedded in the map HTML as D.geo."""
    b = map_bbox_to_lonlat([0, 0, w, h])
    center_lon, center_lat = d_to_lonlat(w / 2.0, h / 2.0)
    return {
        "lon": list(LON),
        "lat": list(LAT),
        "bounds": b,
        "center": {"lat": center_lat, "lng": center_lon},
        "page_offset": [PAGE_OFFSET_X, PAGE_OFFSET_Y],
        "provenance": PROVENANCE,
    }


def haversine_m(lon1: float, lat1: float, lon2: float, lat2: float) -> float:
    """Great-circle distance in metres (for verification/tests)."""
    r = 6371008.8
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


if __name__ == "__main__":
    w, h = 2383, 1829
    md = metadata(w, h)
    print("center:", md["center"])
    print("bounds:", md["bounds"])
    for name, (x, y) in (("TL", (0, 0)), ("TR", (w, 0)), ("BR", (w, h)), ("BL", (0, h))):
        lon, lat = d_to_lonlat(x, y)
        print(f"  {name}: {lon:.6f}, {lat:.6f}")
    ref = (72.3691904, 23.0593314)
    lon, lat = d_to_lonlat(1702.0, 885.0)
    print("gamtal label check:", lon, lat, "distance m:", round(haversine_m(lon, lat, *ref), 1))
