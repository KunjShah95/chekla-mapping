from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "build") not in sys.path:
    sys.path.insert(0, str(ROOT / "build"))

import georef  # noqa: E402


def _walk(coords):
    if isinstance(coords[0], (int, float)):
        yield coords
    else:
        for item in coords:
            yield from _walk(item)


def _gamtal_d_point():
    # D coordinates of the "CHEKHLA BL.NO" gamtal label on the extract sheet.
    return 1702.0, 885.0


def test_affine_is_invertible_and_roundtrips():
    for x, y in [(0, 0), (2383, 1829), (1644.1, 1436.7), (1702.0, 885.0), (-255.5, 2975.2)]:
        lon, lat = georef.d_to_lonlat(x, y)
        rx, ry = georef.lonlat_to_d(lon, lat)
        assert rx == pytest.approx(x, abs=1e-6)
        assert ry == pytest.approx(y, abs=1e-6)


def test_orientation_matches_north_up_and_east_right():
    lon_tl, lat_tl = georef.d_to_lonlat(0, 0)
    lon_tr, lat_tr = georef.d_to_lonlat(2383, 0)
    lon_bl, lat_bl = georef.d_to_lonlat(0, 1829)
    assert lon_tr > lon_tl          # x right -> east
    assert abs(lat_tr - lat_tl) < 0.001
    assert lat_bl < lat_tl          # y down -> south
    assert abs(lon_bl - lon_tl) < 0.001


def test_sheet_scale_is_plausible():
    # The 2,383 pt sheet covers roughly 6.5 km of ground (0.0657 deg lon at 23N).
    w = georef.haversine_m(*georef.d_to_lonlat(0, 0), *georef.d_to_lonlat(2383, 0))
    h = georef.haversine_m(*georef.d_to_lonlat(0, 0), *georef.d_to_lonlat(0, 1829))
    assert 6000 < w < 7200
    assert 4600 < h < 5600


def test_bounds_are_near_chekhla_sanand():
    md = georef.metadata(2383, 1829)
    b = md["bounds"]
    assert 72.30 < b["west"] < 72.34
    assert 72.37 < b["east"] < 72.41
    assert 23.02 < b["south"] < 23.05
    assert 23.07 < b["north"] < 23.10
    assert md["center"]["lat"] == pytest.approx(23.0591, abs=0.001)
    assert md["center"]["lng"] == pytest.approx(72.3550, abs=0.001)


def test_gamtal_label_matches_known_ground_label():
    # Independent ground position of the CHEKHLA place/gamtal label from the
    # AUDA DP label layer (geomapping data/dp2021/labels.geojson).
    ref_lon, ref_lat = 72.3691904, 23.0593314
    lon, lat = georef.d_to_lonlat(*_gamtal_d_point())
    dist = georef.haversine_m(lon, lat, ref_lon, ref_lat)
    assert dist < 65, f"gamtal label is {dist:.1f} m from the reference label"


def test_page_to_lonlat_applies_parcel_crop_offset():
    # Parcels geojson is in PDF page coordinates; D coords are page y - 3.
    lon_a, lat_a = georef.page_to_lonlat(1644.1, 1436.7 + 3.0)
    lon_b, lat_b = georef.d_to_lonlat(1644.1, 1436.7)
    assert (lon_a, lat_a) == pytest.approx((lon_b, lat_b))


def test_transform_geometry_handles_all_geojson_types():
    pt = [100.0, 200.0]
    expected = georef.transform_geometry({"type": "Point", "coordinates": pt})["coordinates"]
    poly = {"type": "Polygon", "coordinates": [[pt, [101.0, 200.0], [101.0, 201.0], pt]]}
    out = georef.transform_geometry(poly)
    assert out["type"] == "Polygon"
    assert out["coordinates"][0][0] == expected
    mp = {"type": "MultiPolygon", "coordinates": [[[[pt[0], pt[1]], [pt[0], pt[1]], [pt[0], pt[1]]]]]}
    assert georef.transform_geometry(mp)["type"] == "MultiPolygon"
    line = {"type": "LineString", "coordinates": [pt, [101.0, 200.0]]}
    assert georef.transform_geometry(line)["type"] == "LineString"
    ml = {"type": "MultiLineString", "coordinates": [[pt, [101.0, 200.0]]]}
    assert georef.transform_geometry(ml)["type"] == "MultiLineString"
    with pytest.raises(ValueError):
        georef.transform_geometry({"type": "Bogus", "coordinates": []})


@pytest.mark.skipif(not (ROOT / "output" / "chekhla_parcels.geojson").exists(), reason="generated data missing")
def test_wgs84_geojson_matches_source_transformation():
    src = json.loads((ROOT / "output" / "chekhla_parcels.geojson").read_text(encoding="utf-8"))
    dst = json.loads((ROOT / "output" / "chekhla_parcels_wgs84.geojson").read_text(encoding="utf-8"))
    assert len(dst["features"]) == len(src["features"]) == 2334

    for i in (0, 642, 1100, 2210, 2333):
        expected = georef.transform_geometry(src["features"][i]["geometry"])
        actual = dst["features"][i]["geometry"]
        for (ex, ey), (ax, ay) in zip(_walk(expected["coordinates"]), _walk(actual["coordinates"])):
            assert (ax, ay) == pytest.approx((ex, ey), abs=1e-6)

    bbox = dst["bbox"]
    full = georef.bounds_of_geometries([f["geometry"] for f in dst["features"]])
    assert bbox == pytest.approx([full["west"], full["south"], full["east"], full["north"]])
    # Every geometry lies inside the georeferenced sheet bounds.
    sheet = georef.metadata(2383, 1829)["bounds"]
    assert sheet["west"] <= bbox[0] <= bbox[2] <= sheet["east"]
    assert sheet["south"] <= bbox[1] <= bbox[3] <= sheet["north"]


@pytest.mark.skipif(not (ROOT / "output" / "chekhla_parcels_wgs84.geojson").exists(), reason="generated data missing")
def test_wgs84_geojson_identity_properties_link_to_page_parcels():
    dst = json.loads((ROOT / "output" / "chekhla_parcels_wgs84.geojson").read_text(encoding="utf-8"))
    feats = dst["features"]
    parcels = [f for f in feats if f["properties"].get("kind") == "parcel"]
    estimates = [f for f in feats if f["properties"].get("kind") == "estimate"]
    boundaries = [f for f in feats if f["properties"].get("kind") == "boundary"]
    assert len(parcels) == 2210 and len(estimates) == 123 and len(boundaries) == 1
    indices = sorted(f["properties"]["parcelIndex"] for f in parcels)
    assert indices == list(range(2210))
    by_index = {f["properties"]["parcelIndex"]: f for f in parcels}
    # Parcel 642 in the page data is survey 254.
    assert by_index[642]["properties"]["label"] == "254"
    assert by_index[642]["properties"]["survey"] == 254
    assert by_index[0]["properties"]["survey"] is None
    assert all(f["properties"]["survey"] == f["properties"]["survey_nos"][0] for f in estimates)
    # Estimated points line up with their page-data positions (page y = D y + 3).
    html = (ROOT / "docs" / "index.html").read_text(encoding="utf-8")
    m = re.search(r"const D = (\{.*?\});\n", html, re.S)
    assert m, "embedded page data not found"
    data = json.loads(m.group(1))
    for e in estimates[:5]:
        n = e["properties"]["survey"]
        ex, ey = data["records"][str(n)]["est"][:2]
        lon, lat = georef.d_to_lonlat(ex, ey)
        assert e["geometry"]["coordinates"] == pytest.approx([lon, lat], abs=5e-6)


@pytest.mark.skipif(not (ROOT / "docs" / "index.html").exists(), reason="site not built")
def test_site_embeds_georef_metadata_consistent_with_georef_json():
    html = (ROOT / "docs" / "index.html").read_text(encoding="utf-8")
    m = re.search(r"const D = (\{.*?\});\n", html, re.S)
    assert m
    data = json.loads(m.group(1))
    geo = data["geo"]
    md = json.loads((ROOT / "output" / "chekhla_georef.json").read_text(encoding="utf-8"))
    assert geo["lon"] == pytest.approx(md["lon"])
    assert geo["lat"] == pytest.approx(md["lat"])
    assert geo["bounds"] == pytest.approx(md["bounds"])
    assert geo["center"] == pytest.approx(md["center"])
    assert len(data["parcels"]) == 2210
    assert len(data["records"]) == 1297
