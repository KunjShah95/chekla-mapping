"""Browser tests for the Chekhla map: static plan fallback + mocked Google Maps.

Chromium is driven by Playwright.  The live Google Maps script is replaced by
`fixtures/google_maps_mock.js` (Web-Mercator projection, Map, OverlayView and
Data layer), so the integration is verified end to end without network access
or a billing-enabled API key.
"""
from __future__ import annotations

import json
import math
import re
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest
from playwright.sync_api import expect

from backend import create_app
from backend.config import Settings
from backend.google_maps import GoogleMapsClient

from conftest import mock_google_js, serve_flask_app, serve_static

ROOT = Path(__file__).resolve().parents[1]
BROWSER_KEY = "test-browser-key-AIza"
SERVER_KEY = "test-server-secret-do-not-expose"
GOOGLE_URL = "https://maps.googleapis.com/**"
VIEWPORT = {"width": 1366, "height": 900}


# ---- fixtures --------------------------------------------------------------------------

@pytest.fixture(scope="module")
def map_data() -> dict:
    html = (ROOT / "docs" / "index.html").read_text(encoding="utf-8")
    m = re.search(r"const D = (\{.*?\});\n", html, re.S)
    assert m, "embedded map data not found"
    return json.loads(m.group(1))


@pytest.fixture(scope="module")
def browser():
    pw = pytest.importorskip("playwright.sync_api")
    with pw.sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        yield browser
        browser.close()


@pytest.fixture()
def context(browser):
    ctx = browser.new_context(viewport=VIEWPORT, device_scale_factor=1)
    yield ctx
    ctx.close()


def _settings(**overrides) -> Settings:
    kwargs = dict(
        google_api_key=BROWSER_KEY,
        google_server_key=SERVER_KEY,
        google_enabled=True,
        default_basemap="plan",
        docs_dir=ROOT / "docs",
        output_dir=ROOT / "output",
    )
    kwargs.update(overrides)
    return Settings(**kwargs)


def _app(**overrides):
    # The Google Maps *client* is not exercised by these UI tests; an empty key
    # ensures /api/geocode can never reach the network by accident.
    return create_app(_settings(**overrides), GoogleMapsClient(""))


def _latlng(geo: dict, x: float, y: float) -> tuple[float, float]:
    return (
        geo["lat"][0] * x + geo["lat"][1] * y + geo["lat"][2],
        geo["lon"][0] * x + geo["lon"][1] * y + geo["lon"][2],
    )


def _open(context, base: str):
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.goto(base + "/", wait_until="load")
    page.wait_for_function("document.querySelectorAll('#parcels path.p').length === 2210")
    return page, errors


def _mock_route(ctx, calls: list[str], body: str | None = None):
    script = body if body is not None else mock_google_js()

    def handler(route, request):
        calls.append(request.url)
        route.fulfill(status=200, content_type="application/javascript", body=script)

    ctx.route(GOOGLE_URL, handler)


def _wait_gm_data(page):
    page.wait_for_function(
        "window.__gmMock && window.__gmMock.dataLayers.length === 1 && "
        "__gmMock.dataLayers[0].features.length === 2210 && "
        "__gmMock.dataLayers[0].map === __gmMock.lastMap"
    )


def _vp_matrix(page) -> list[float]:
    t = page.locator("#vp").get_attribute("transform")
    m = re.match(r"matrix\(([^)]+)\)", t or "")
    assert m, f"expected a matrix transform, got {t!r}"
    return [float(v) for v in re.split(r"[ ,]+", m.group(1).strip())]


# ---- plan mode / static fallback -------------------------------------------------------

def test_static_site_without_backend_keeps_plan_and_all_existing_ui(context, map_data):
    """GitHub Pages / offline: no backend, no Google, every existing feature works."""
    with serve_static(ROOT / "docs") as base:
        page, errors = _open(context, base)
        page.wait_for_function("!document.getElementById('basemapNote').textContent.startsWith('Checking backend')")

        expect(page.locator("#basemap")).to_be_disabled()
        expect(page.locator("#basemapNote")).to_contain_text("Backend not reachable")
        expect(page.locator("#basemapNote")).to_contain_text("Showing the original sheet")
        assert not page.locator("#mapwrap").evaluate("el => el.classList.contains('gm')")
        expect(page.locator("#parcels path.p")).to_have_count(2210)
        expect(page.locator(".em")).to_have_count(123)
        # Plan rendering still colours every numbered parcel and draws the sheet.
        numbered = sum(1 for p in map_data["parcels"] if p["m"])
        assert numbered > 1000
        assert page.locator("#parcels path.p[fill]").count() == numbered
        assert page.locator("#bg").is_visible()
        assert page.locator("#gray").is_enabled()

        # Search selects a number, opens the popup, highlights the parcel.
        page.fill("#q", "254")
        page.click("#go")
        expect(page.locator("#pop")).to_have_class(re.compile(r"\bon\b"))
        expect(page.locator("#pop")).to_contain_text("Survey no. 254")
        expect(page.locator("#info")).to_contain_text("254")
        expect(page.locator("#info .h")).to_be_visible()
        assert page.evaluate("location.hash") == "#254"
        assert page.locator("#parcels path.hl").count() >= 1

        # Legend filter hides a status class and restores it.
        hidden_before = page.locator("#parcels path.p.hidden").count()
        first = page.locator("#legend .lg[data-k]").first
        key = first.get_attribute("data-k")
        first.click()
        expect(page.locator(f'#legend .lg[data-k="{key}"]')).to_have_class(re.compile(r"\boff\b"))
        hidden_after = page.locator("#parcels path.p.hidden").count()
        assert hidden_after > hidden_before
        page.locator(f'#legend .lg[data-k="{key}"]').click()
        assert page.locator("#parcels path.p.hidden").count() == hidden_before

        # OCR overlay toggle.
        svg = page.locator("#svg")
        expect(svg).to_have_class(re.compile(r"\bnoocr\b"))
        page.check("#showocr")
        expect(svg).not_to_have_class(re.compile(r"\bnoocr\b"))
        assert page.locator("#ocr rect").count() > 100
        page.uncheck("#showocr")
        expect(svg).to_have_class(re.compile(r"\bnoocr\b"))

        # Estimated positions toggle and clickable chips.
        page.uncheck("#showest")
        expect(page.locator(".em").first).to_be_hidden()
        page.check("#showest")
        expect(page.locator(".em").first).to_be_visible()
        est_chip = page.locator("#estList .chip").first
        est_n = est_chip.get_attribute("data-n")
        est_chip.click()
        expect(page.locator("#info .no")).to_have_text(est_n)
        expect(page.locator("#pop")).to_contain_text(f"Survey no. {est_n}")

        # Zoom buttons and drag panning update the SVG transform.
        page.keyboard.press("Escape")  # close the popup so it cannot cover the drag start
        expect(page.locator("#pop")).not_to_have_class(re.compile(r"\bon\b"))
        t0 = page.locator("#vp").get_attribute("transform")
        page.click("#zi")
        t1 = page.locator("#vp").get_attribute("transform")
        assert t1 != t0
        box = page.locator("#mapwrap").bounding_box()
        assert box is not None
        cx, cy = box["x"] + box["width"] * 0.62, box["y"] + box["height"] * 0.42
        page.mouse.move(cx, cy)
        page.mouse.down()
        page.mouse.move(cx + 70, cy + 45, steps=6)
        page.mouse.up()
        t2 = page.locator("#vp").get_attribute("transform")
        assert t2 != t1
        page.click("#zf")
        assert page.locator("#vp").get_attribute("transform") != t2

        # Data table drawer + filter + row selection.
        page.click("#tbtn")
        expect(page.locator("#drawer")).to_have_class(re.compile(r"\bon\b"))
        expect(page.locator("#tbody tr")).to_have_count(1297)
        expect(page.locator("#tcount")).to_contain_text("1,297")
        page.fill("#tq", "254")
        expect(page.locator("#tbody tr td.num b").first).to_have_text("254")
        page.locator("#tbody tr").first.click()
        expect(page.locator("#pop")).to_contain_text("Survey no. 254")
        page.click("#tclose")
        expect(page.locator("#drawer")).not_to_have_class(re.compile(r"\bon\b"))

        assert errors == []
        page.close()


def test_backend_without_google_key_stays_on_plan(context):
    app = _app(google_api_key="", google_server_key="", google_enabled=False)
    with serve_flask_app(app) as base:
        page, errors = _open(context, base)
        expect(page.locator("#basemapNote")).to_contain_text("Google Maps basemap is not configured")
        expect(page.locator("#basemap")).to_be_disabled()
        assert page.locator("#basemap option").count() == 1
        assert not page.locator("#mapwrap").evaluate("el => el.classList.contains('gm')")
        assert page.evaluate("window.__gmMock === undefined")
        expect(page.locator("#gray")).to_be_enabled()
        page.fill("#q", "254")
        page.click("#go")
        expect(page.locator("#pop")).to_contain_text("Survey no. 254")
        assert errors == []
        page.close()


def test_backend_with_key_but_disabled_by_env(context):
    app = _app(google_enabled=False)
    with serve_flask_app(app) as base:
        page, errors = _open(context, base)
        expect(page.locator("#basemapNote")).to_contain_text("turned off in the backend configuration")
        expect(page.locator("#basemap")).to_be_disabled()
        assert errors == []
        page.close()


# ---- Google Maps mode (mocked Google JS API) -------------------------------------------

def test_mocked_google_mode_activation_alignment_styles_and_sync(context, map_data):
    app = _app(default_basemap="plan")
    calls: list[str] = []
    geo = map_data["geo"]
    w, h = map_data["w"], map_data["h"]
    parcel = next(p for p in map_data["parcels"] if p["i"] == 642)
    assert parcel["l"] == "254"
    record = map_data["records"]["254"]
    status_index = map_data["statusOrder"].index(record["s"])
    _mock_route(context, calls)

    with serve_flask_app(app) as base:
        page, errors = _open(context, base)
        expect(page.locator("#basemap")).to_be_enabled()
        expect(page.locator("#basemapNote")).to_contain_text("Google Maps basemap is available")
        expect(page.locator("#basemap option")).to_have_count(5)
        assert page.locator("#basemap").input_value() == "plan"
        # The Google script is loaded lazily, only when Google is actually chosen.
        assert page.evaluate("window.__gmMock === undefined")
        assert calls == []

        page.select_option("#basemap", "google:roadmap")
        _wait_gm_data(page)
        expect(page.locator("#mapwrap")).to_have_class(re.compile(r"\bgm\b"))
        expect(page.locator("#basemap")).to_have_value("google:roadmap")
        expect(page.locator("#basemapNote")).to_contain_text("Google Maps basemap (Google Map)")
        expect(page.locator("#basemapNote")).to_contain_text("approximate sheet georeference")

        # Script URL carries the browser key from /api/config + normal Maps params,
        # and never the server-only key.  The server key is nowhere in the DOM.
        assert len(calls) == 1
        url = calls[0]
        params = parse_qs(urlparse(url).query)
        assert params["key"] == [BROWSER_KEY]
        assert params["loading"] == ["async"]
        assert params["v"] == ["weekly"]
        assert params["language"] == ["en"]
        assert params["region"] == ["IN"]
        assert params["callback"][0].startswith("__chekhlaGmapsReady_")
        assert SERVER_KEY not in url
        assert page.evaluate("s => !document.documentElement.outerHTML.includes(s)", SERVER_KEY) is True

        # --- map + data layer constructed with only parcel polygons ---------
        state = page.evaluate("""() => {
          const d = __gmMock.dataLayers[0];
          const kinds = [...new Set(d.features.map(f => f.getProperty('kind')))];
          return {
            maps: __gmMock.maps.length,
            overlays: __gmMock.overlays.length,
            mapTypeId: __gmMock.lastMap.mapTypeId,
            features: d.features.length,
            kinds: kinds,
            firstHasGeometryProps: d.features[0].getProperty('parcelIndex') !== null,
            dataMapSet: d.map === __gmMock.lastMap,
            styleFn: typeof d.styleFn,
          };
        }""")
        assert state == {
            "maps": 1, "overlays": 1, "mapTypeId": "roadmap", "features": 2210,
            "kinds": ["parcel"], "firstHasGeometryProps": True, "dataMapSet": True, "styleFn": "function",
        }
        # No estimate point or village boundary leaked into the parcel Data layer.
        assert page.evaluate("__gmMock.dataLayers[0].features.some(f => f.getProperty('kind') !== 'parcel')") is False
        # Zoom + centre come from the georeferenced sheet bounds.
        assert page.evaluate("__gmMock.lastMap._fitCalls.length >= 1") is True
        fit_zoom = page.evaluate("__gmMock.lastMap.getZoom()")
        assert 12 <= fit_zoom <= 17

        # --- plan-only controls are disabled, shared controls stay live -----
        expect(page.locator("#bgo")).to_be_disabled()
        expect(page.locator("#gray")).to_be_disabled()
        expect(page.locator("#fo")).to_be_enabled()
        expect(page.locator("#showlbl")).to_be_enabled()
        assert page.locator(".plan-only.off").count() == 2
        # Base imagery + plan polygons are hidden; overlay is non-interactive.
        assert page.locator("#bg").evaluate("el => getComputedStyle(el).display") == "none"
        assert page.locator("#parcels").evaluate("el => getComputedStyle(el).display") == "none"
        assert page.locator("#svg").evaluate("el => getComputedStyle(el).pointerEvents") == "none"
        assert page.locator("#svg").evaluate("el => getComputedStyle(el).position") == "relative"

        # --- overlay affine matches the Google projection -------------------
        def overlay_residuals():
            pts = []
            for x, y in [(0, 0), (w, 0), (0, h), (w, h), (w / 2, h / 2),
                         (parcel["x"], parcel["y"]), (parcel["b"][0], parcel["b"][1]),
                         (parcel["b"][2], parcel["b"][3])]:
                lat, lng = _latlng(geo, x, y)
                pts.append([x, y, lat, lng])
            return page.evaluate("""(pts) => {
              const wrap = document.getElementById('mapwrap').getBoundingClientRect();
              const gm = document.getElementById('gmap').getBoundingClientRect();
              const s = document.getElementById('svg').getBoundingClientRect();
              const t = document.getElementById('vp').getAttribute('transform');
              const m = t.match(/matrix\\(([^)]+)\\)/)[1].split(/[ ,]+/).map(Number);
              const map = __gmMock.lastMap;
              return pts.map(([x, y, lat, lng]) => {
                const expected = map._project(lat, lng);
                const actual = [m[0]*x + m[2]*y + m[4], m[1]*x + m[3]*y + m[5]];
                return {
                  dx: actual[0] - expected.x, dy: actual[1] - expected.y,
                  originDx: (gm.left + expected.x) - (s.left + actual[0]),
                  originDy: (gm.top + expected.y) - (s.top + actual[1]),
                  inside: gm.left === wrap.left && gm.top === wrap.top && gm.width === wrap.width && gm.height === wrap.height,
                };
              });
            }""", pts)

        res = overlay_residuals()
        assert all(r["inside"] for r in res)
        # Corners are exact anchors by construction; the sheet-centre/meridian
        # non-linearity of Web Mercator vs the linear georeference stays tiny.
        assert max(abs(r["dx"]) for r in res) < 0.25
        assert max(abs(r["dy"]) for r in res) < 0.25
        assert max(abs(r["originDx"]) for r in res) < 0.25
        assert max(abs(r["originDy"]) for r in res) < 0.25

        # --- Google Data styling follows status colours, legend + fill ------
        expected_colour = page.evaluate(
            "i => getComputedStyle(document.documentElement).getPropertyValue('--s' + Math.min(i, 6)).trim()",
            status_index,
        )
        style = page.evaluate("""() => {
          const d = __gmMock.dataLayers[0];
          const f = __gmMock.featureForParcel(642);
          return d.styleFor(f);
        }""")
        assert style["visible"] is True and style["clickable"] is True
        assert style["fillColor"].lower() == expected_colour.lower()
        assert style["fillOpacity"] == pytest.approx(0.55, abs=0.011)
        assert style["strokeColor"] == "#3a3a3a"

        # Colour fill slider repaints the Data layer.
        calls_before = page.evaluate("__gmMock.dataLayers[0].styleCalls")
        page.evaluate("""() => {
          const el = document.getElementById('fo');
          el.value = '0.3';
          el.dispatchEvent(new Event('input', {bubbles: true}));
        }""")
        style2 = page.evaluate("() => __gmMock.dataLayers[0].styleFor(__gmMock.featureForParcel(642))")
        assert style2["fillOpacity"] == pytest.approx(0.3, abs=0.011)
        assert page.evaluate("__gmMock.dataLayers[0].styleCalls") > calls_before

        # Legend filter hides the status class inside Google Data too.
        legend = page.locator(f'#legend .lg[data-k="{record["s"]}"]')
        legend.click()
        assert page.evaluate("() => __gmMock.dataLayers[0].styleFor(__gmMock.featureForParcel(642)).visible") is False
        legend.click()
        assert page.evaluate("() => __gmMock.dataLayers[0].styleFor(__gmMock.featureForParcel(642)).visible") is True

        # --- tooltip from Google feature mouse events -----------------------
        page.evaluate("""() => {
          const d = __gmMock.dataLayers[0];
          const f = __gmMock.featureForParcel(642);
          __gmMock.fireDataEvent(d, 'mousemove', f, {clientX: 640, clientY: 360});
        }""")
        expect(page.locator("#tip")).to_be_visible()
        expect(page.locator("#tip")).to_contain_text("254")
        assert "hissa" in page.locator("#tip").inner_text()
        page.evaluate("""() => {
          const d = __gmMock.dataLayers[0];
          const f = __gmMock.featureForParcel(642);
          __gmMock.fireDataEvent(d, 'mouseout', f, {clientX: 640, clientY: 360});
        }""")
        expect(page.locator("#tip")).to_be_hidden()

        # --- clicking a Google parcel selects it, highlights it, anchors popup
        result = page.evaluate("""() => {
          const d = __gmMock.dataLayers[0];
          const f = __gmMock.featureForParcel(642);
          const before = d.overrideCalls;
          __gmMock.fireDataEvent(d, 'click', f, {clientX: 640, clientY: 360});
          return {
            overridden: d.overrides.has(f),
            overrideCalls: d.overrideCalls - before,
            hlClass: document.querySelector('#parcels path[data-i="642"]').classList.contains('hl'),
          };
        }""")
        assert result["overridden"] is True and result["overrideCalls"] >= 1
        assert result["hlClass"] is True
        expect(page.locator("#pop")).to_have_class(re.compile(r"\bon\b"))
        expect(page.locator("#pop")).to_contain_text("Survey no. 254")
        expect(page.locator("#info .no")).to_have_text("254")
        expect(page.locator("#info .h")).to_be_visible()
        assert page.evaluate("location.hash") == "#254"

        p_lat, p_lng = _latlng(geo, parcel["x"], parcel["y"])
        pin = page.evaluate("""([lat, lng]) => {
          const pin = document.getElementById('pin');
          const pp = __gmMock.lastMap._project(lat, lng);
          const wrap = document.getElementById('mapwrap').getBoundingClientRect();
          const gm = document.getElementById('gmap').getBoundingClientRect();
          return {
            display: getComputedStyle(pin).display,
            left: parseFloat(pin.style.left), top: parseFloat(pin.style.top),
            expLeft: pp.x + gm.left - wrap.left, expTop: pp.y + gm.top - wrap.top,
          };
        }""", [p_lat, p_lng])
        assert pin["display"] == "block"
        assert pin["left"] == pytest.approx(pin["expLeft"], abs=1.0)
        assert pin["top"] == pytest.approx(pin["expTop"], abs=1.0)

        # The selected parcel also gets a Google Data override style.
        assert page.evaluate("""() => {
          const d = __gmMock.dataLayers[0];
          const f = __gmMock.featureForParcel(642);
          const st = d.overrides.get(f);
          return !!st && st.strokeColor === '#000' && st.strokeWeight === 3;
        }""") is True

        # --- zoom buttons drive the Google map; label thresholds use kEff --
        z0 = page.evaluate("__gmMock.lastMap.getZoom()")
        page.click("#zi")
        z1 = page.evaluate("__gmMock.lastMap.getZoom()")
        assert z1 > z0
        page.click("#zo")
        assert page.evaluate("__gmMock.lastMap.getZoom()") < z1

        def set_zoom(z):
            page.evaluate("z => { const m = __gmMock.lastMap; m.setZoom(z); m._changed(); }", z)

        set_zoom(16)
        expect(page.locator("#svg")).to_have_class(re.compile(r"\bnolbl\b"))
        set_zoom(17)
        expect(page.locator("#svg")).not_to_have_class(re.compile(r"\bnolbl\b"))
        lbl = page.locator("#labels text").first
        assert lbl.evaluate("el => getComputedStyle(el).display") != "none"
        assert page.locator("#svg").evaluate("el => el.classList.contains('z2')") is False
        set_zoom(18)
        expect(page.locator("#svg")).to_have_class(re.compile(r"\bz2\b"))
        assert page.locator("#svg").evaluate("el => el.classList.contains('z3')") is False
        set_zoom(19)
        expect(page.locator("#svg")).to_have_class(re.compile(r"\bz3\b"))
        # "Show numbers" still gates labels at high zoom.
        page.uncheck("#showlbl")
        expect(page.locator("#svg")).to_have_class(re.compile(r"\bnolbl\b"))
        page.check("#showlbl")
        expect(page.locator("#svg")).not_to_have_class(re.compile(r"\bnolbl\b"))
        # At this high zoom the overlay still matches the projection (recomputed
        # from the same three anchor corners, so only Web-Mercator curvature shows).
        res_hi = overlay_residuals()
        assert max(abs(r["dx"]) for r in res_hi) < 3.0
        assert max(abs(r["dy"]) for r in res_hi) < 3.0

        # --- search in Google mode zooms/fits the Google map ----------------
        fits_before = page.evaluate("__gmMock.lastMap._fitCalls.length")
        page.fill("#q", "254")
        page.click("#go")
        assert page.evaluate("__gmMock.lastMap._fitCalls.length") == fits_before + 1
        assert page.evaluate("__gmMock.lastMap.getZoom()") > fit_zoom
        expect(page.locator("#pop")).to_contain_text("Survey no. 254")
        # Popup pin follows the new Google view.
        pin2 = page.evaluate("""([lat, lng]) => {
          const pin = document.getElementById('pin');
          const pp = __gmMock.lastMap._project(lat, lng);
          const wrap = document.getElementById('mapwrap').getBoundingClientRect();
          const gm = document.getElementById('gmap').getBoundingClientRect();
          return {left: parseFloat(pin.style.left), top: parseFloat(pin.style.top),
                  expLeft: pp.x + gm.left - wrap.left, expTop: pp.y + gm.top - wrap.top};
        }""", [p_lat, p_lng])
        assert pin2["left"] == pytest.approx(pin2["expLeft"], abs=1.0)
        assert pin2["top"] == pytest.approx(pin2["expTop"], abs=1.0)

        # --- estimated-position circles remain clickable over Google maps ---
        est_n = page.evaluate("() => +document.querySelector('.em').dataset.n")
        ex, ey = map_data["records"][str(est_n)]["est"][:2]
        e_lat, e_lng = _latlng(geo, ex, ey)
        page.keyboard.press("Escape")
        expect(page.locator("#pop")).not_to_have_class(re.compile(r"\bon\b"))
        page.evaluate("""([lat, lng]) => {
          const m = __gmMock.lastMap;
          m.panTo(new google.maps.LatLng(lat, lng));
          m.setZoom(18);
          m._changed();
        }""", [e_lat, e_lng])
        circle = page.evaluate("""(n) => {
          const c = document.querySelector(`.em[data-n="${n}"] circle`);
          const r = c.getBoundingClientRect();
          return {x: r.left + r.width / 2, y: r.top + r.height / 2, w: r.width, h: r.height};
        }""", est_n)
        assert circle["w"] > 4 and circle["h"] > 4
        page.mouse.click(circle["x"], circle["y"])
        expect(page.locator("#info .no")).to_have_text(str(est_n))
        expect(page.locator("#pop")).to_contain_text(f"Survey no. {est_n}")
        expect(page.locator("#pop")).to_contain_text("Estimated position")
        expect(page.locator(f'.em[data-n="{est_n}"]')).to_have_class(re.compile(r"\bhl\b"))

        # --- switching map types and back to plan syncs the view ------------
        page.select_option("#basemap", "google:hybrid")
        assert page.evaluate("__gmMock.lastMap.mapTypeId") == "hybrid"
        expect(page.locator("#basemapNote")).to_contain_text("Google Maps basemap (Google Hybrid)")
        assert page.evaluate("__gmMock.maps.length") == 1  # map reused, not recreated

        google_bounds = page.evaluate("""([lat, lng]) => {
          const m = __gmMock.lastMap; const b = m.getBounds();
          const a = m._project(lat, lng);
          const gm = document.getElementById('gmap').getBoundingClientRect();
          const r = document.getElementById('gmap').getBoundingClientRect();
          const ne = b.getNorthEast(), sw = b.getSouthWest();
          return {n: ne.lat(), s: sw.lat(), w: sw.lng(), e: ne.lng(), px: a.x, py: a.y, W: r.width, H: r.height};
        }""", [e_lat, e_lng])

        page.select_option("#basemap", "plan")
        page.wait_for_function("!document.getElementById('mapwrap').classList.contains('gm')")
        expect(page.locator("#basemap")).to_have_value("plan")
        expect(page.locator("#basemapNote")).to_contain_text("Showing the original scanned sheet")
        expect(page.locator("#gray")).to_be_enabled()
        expect(page.locator("#bgo")).to_be_enabled()
        assert page.locator(".plan-only.off").count() == 0
        assert page.locator("#bg").evaluate("el => getComputedStyle(el).display") != "none"
        assert page.locator("#parcels").evaluate("el => getComputedStyle(el).display") != "none"
        assert page.locator("#svg").evaluate("el => getComputedStyle(el).pointerEvents") != "none"
        transform = page.locator("#vp").get_attribute("transform")
        assert re.match(r"translate\(.+\) scale\(.+\)", transform or "")
        # The plan viewport still covers the same Google view centre: project the
        # Google view centre into page coords and check it sits at wrap centre.
        k_plan, tx_plan, ty_plan = page.evaluate("""() => {
          const t = document.getElementById('vp').getAttribute('transform');
          const m = t.match(/translate\\(([^)]+)\\) scale\\(([^)]+)\\)/);
          const [tx, ty] = m[1].split(/[ ,]+/).map(Number);
          return [parseFloat(m[2]), tx, ty];
        }""")
        ne_lat, sw_lat = google_bounds["n"], google_bounds["s"]
        # Web-Mercator view centre -> affine D centre of the lat/lng box.
        c_lng = (google_bounds["w"] + google_bounds["e"]) / 2
        def _merc(lat):
            return math.log(math.tan(math.pi / 4 + math.radians(lat) / 2))
        yc = (_merc(ne_lat) + _merc(sw_lat)) / 2
        # inverse of _merc
        c_lat = math.degrees(2 * math.atan(math.exp(yc)) - math.pi / 2)
        inv_det = geo["lon"][0] * geo["lat"][1] - geo["lon"][1] * geo["lat"][0]
        u, v = c_lng - geo["lon"][2], c_lat - geo["lat"][2]
        dx = (geo["lat"][1] * u - geo["lon"][1] * v) / inv_det
        dy = (-geo["lat"][0] * u + geo["lon"][0] * v) / inv_det
        W = google_bounds["W"]
        H = google_bounds["H"]
        # On the plan view the D point at the Google view centre should land at
        # the centre of the map wrap.
        screen_x = dx * k_plan + tx_plan
        screen_y = dy * k_plan + ty_plan
        assert screen_x == pytest.approx(W / 2, abs=3.0)
        assert screen_y == pytest.approx(H / 2, abs=35.0)

        # Switching back to Google reuses the same map and keeps it interactive.
        page.select_option("#basemap", "google:terrain")
        _wait_gm_data(page)
        expect(page.locator("#mapwrap")).to_have_class(re.compile(r"\bgm\b"))
        assert page.evaluate("__gmMock.maps.length") == 1
        assert page.evaluate("__gmMock.lastMap.mapTypeId") == "terrain"
        expect(page.locator("#basemapNote")).to_contain_text("Google Maps basemap (Google Terrain)")
        expect(page.locator("#gray")).to_be_disabled()

        # --- a later auth failure falls back to the plan sheet --------------
        page.evaluate("window.gm_authFailure()")
        expect(page.locator("#basemapNote")).to_contain_text("rejected the API key")
        expect(page.locator("#basemapNote")).to_contain_text("Showing the original sheet")
        page.wait_for_function("!document.getElementById('mapwrap').classList.contains('gm')")
        expect(page.locator("#basemap")).to_have_value("plan")
        expect(page.locator("#gray")).to_be_enabled()
        assert page.locator('#basemap option[value^="google:"]').evaluate_all(
            "els => els.every(o => o.disabled)") is True
        # Plan map still works after the fallback.
        page.fill("#q", "254")
        page.click("#go")
        expect(page.locator("#pop")).to_contain_text("Survey no. 254")

        assert errors == []
        page.close()


def test_google_default_basemap_autoactivates(context):
    app = _app(default_basemap="roadmap")
    calls: list[str] = []
    _mock_route(context, calls)
    with serve_flask_app(app) as base:
        page, errors = _open(context, base)
        _wait_gm_data(page)
        expect(page.locator("#mapwrap")).to_have_class(re.compile(r"\bgm\b"))
        expect(page.locator("#basemap")).to_have_value("google:roadmap")
        expect(page.locator("#basemapNote")).to_contain_text("Google Maps basemap (Google Map)")
        expect(page.locator("#gray")).to_be_disabled()
        assert page.evaluate("__gmMock.lastMap.mapTypeId") == "roadmap"
        assert len(calls) == 1
        # The initial fit came from the georeferenced bounds.
        assert page.evaluate("__gmMock.lastMap._fitCalls.length >= 1") is True
        assert errors == []
        page.close()


def test_google_script_load_failure_falls_back_to_plan(context):
    app = _app(default_basemap="roadmap")
    calls: list[str] = []
    context.route(GOOGLE_URL, lambda route, request: (calls.append(request.url), route.abort()))
    with serve_flask_app(app) as base:
        page, errors = _open(context, base)
        page.wait_for_function("document.getElementById('basemapNote').textContent.includes('Google Maps could not be loaded')")
        expect(page.locator("#basemapNote")).to_contain_text("Showing the original sheet")
        expect(page.locator("#basemap")).to_have_value("plan")
        expect(page.locator("#basemap")).to_be_enabled()
        assert page.locator("#basemap option").count() == 5
        assert page.locator('#basemap option[value^="google:"]').evaluate_all(
            "els => els.every(o => o.disabled)") is True
        assert not page.locator("#mapwrap").evaluate("el => el.classList.contains('gm')")
        expect(page.locator("#gray")).to_be_enabled()
        expect(page.locator("#parcels path.p")).to_have_count(2210)
        assert page.locator("#svg").evaluate("el => getComputedStyle(el).pointerEvents") != "none"
        assert len(calls) == 1
        # Existing plan interactions still work after the failed load.
        page.fill("#q", "254")
        page.click("#go")
        expect(page.locator("#pop")).to_contain_text("Survey no. 254")
        expect(page.locator("#info .no")).to_have_text("254")
        assert errors == []
        page.close()


def test_google_auth_failure_during_load_falls_back_to_plan(context):
    app = _app(default_basemap="roadmap")
    calls: list[str] = []
    body = mock_google_js() + "\nsetTimeout(function(){ if (window.gm_authFailure) window.gm_authFailure(); }, 0);\n"
    _mock_route(context, calls, body=body)
    with serve_flask_app(app) as base:
        page, errors = _open(context, base)
        page.wait_for_function("document.getElementById('basemapNote').textContent.includes('rejected the API key')")
        expect(page.locator("#basemapNote")).to_contain_text("Showing the original sheet")
        page.wait_for_function("!document.getElementById('mapwrap').classList.contains('gm')")
        expect(page.locator("#basemap")).to_have_value("plan")
        assert page.locator('#basemap option[value^="google:"]').evaluate_all(
            "els => els.every(o => o.disabled)") is True
        expect(page.locator("#gray")).to_be_enabled()
        page.fill("#q", "254")
        page.click("#go")
        expect(page.locator("#pop")).to_contain_text("Survey no. 254")
        assert len(calls) == 1
        assert errors == []
        page.close()


def test_geojson_fetch_failure_shows_google_without_parcels(context):
    """If the WGS84 data endpoint fails, the Google base still loads with a note."""
    app = _app(default_basemap="roadmap")
    calls: list[str] = []
    _mock_route(context, calls)
    context.route("**/api/map/geojson", lambda route, request: route.fulfill(status=500, body="boom"))
    with serve_flask_app(app) as base:
        page, errors = _open(context, base)
        page.wait_for_function("document.getElementById('basemapNote').textContent.includes('Google parcel overlay could not load')")
        expect(page.locator("#basemapNote")).to_contain_text("HTTP 500")
        expect(page.locator("#mapwrap")).to_have_class(re.compile(r"\bgm\b"))
        assert page.evaluate("__gmMock.maps.length") == 1
        assert page.evaluate("__gmMock.dataLayers.length === 0") is True
        # Switching off and on again retries the data load.
        page.select_option("#basemap", "plan")
        page.wait_for_function("!document.getElementById('mapwrap').classList.contains('gm')")
        context.unroute("**/api/map/geojson")
        page.select_option("#basemap", "google:roadmap")
        _wait_gm_data(page)
        expect(page.locator("#basemapNote")).to_contain_text("Google Maps basemap (Google Map)")
        assert errors == []
        page.close()

# ---- compare mode + blur transitions ----------------------------------------------------

def test_compare_normal_map_vs_google_earth_blur_slide_and_sync(context, map_data):
    app = _app(default_basemap="plan")
    calls: list[str] = []
    _mock_route(context, calls)
    record = map_data["records"]["254"]
    with serve_flask_app(app) as base:
        page, errors = _open(context, base)
        expect(page.locator("#basemap")).to_be_enabled()
        expect(page.locator("#compare")).to_be_disabled()
        expect(page.locator("#compareRow")).to_have_class(re.compile(r"\boff\b"))
        assert page.locator("#cmpDivider").evaluate("el => getComputedStyle(el).display") == "none"

        page.select_option("#basemap", "google:roadmap")
        _wait_gm_data(page)
        expect(page.locator("#compare")).to_be_enabled()
        expect(page.locator("#compareRow")).not_to_have_class(re.compile(r"\boff\b"))

        # The blur/keyframe effects used for the right-to-left reveal are present.
        assert page.evaluate("""() => {
          const rules = [...document.styleSheets].flatMap(sh => { try { return [...sh.cssRules]; } catch (e) { return []; } });
          return rules.some(r => r.name === 'gmSwapBlur') && rules.some(r => r.name === 'gmSweepMove');
        }""") is True

        page.check("#compare")
        page.wait_for_function(
            "window.__gmMock.maps.length === 2 && __gmMock.dataLayers.length === 2 && "
            "__gmMock.dataLayers[1].features.length === 2210 && __gmMock.dataLayers[1].map === __gmMock.maps[1]"
        )
        expect(page.locator("#mapwrap")).to_have_class(re.compile(r"\bcompare\b"))
        expect(page.locator("#basemap")).to_have_value("google:roadmap")
        expect(page.locator("#basemapNote")).to_contain_text(
            "Comparing Google Map (left) and Google Earth satellite imagery (right)")
        expect(page.locator("#cmpTagL")).to_be_visible()
        expect(page.locator("#cmpTagR")).to_be_visible()
        expect(page.locator("#cmpHandle")).to_be_visible()
        assert page.locator("#cmpDivider").evaluate("el => getComputedStyle(el).display") != "none"

        m = page.evaluate("""() => {
          const maps = __gmMock.maps;
          return {
            n: maps.length,
            baseType: maps[0].mapTypeId, cmpType: maps[1].mapTypeId,
            baseZoom: maps[0].getZoom(), cmpZoom: maps[1].getZoom(),
            baseCenter: [maps[0].getCenter().lat(), maps[0].getCenter().lng()],
            cmpCenter: [maps[1].getCenter().lat(), maps[1].getCenter().lng()],
            layers: __gmMock.dataLayers.map(d => d.features.length),
          };
        }""")
        assert m["n"] == 2 and m["baseType"] == "roadmap" and m["cmpType"] == "satellite"
        assert m["cmpZoom"] == pytest.approx(m["baseZoom"], abs=0.01)
        assert m["cmpCenter"][0] == pytest.approx(m["baseCenter"][0], abs=1e-6)
        assert m["cmpCenter"][1] == pytest.approx(m["baseCenter"][1], abs=1e-6)
        assert m["layers"] == [2210, 2210]

        # The reveal slide has finished: satellite map sits right of the 50% divider,
        # unblurred, with the transition wired for clip-path + blur.
        page.wait_for_timeout(1000)
        cmp_state = page.evaluate("""() => {
          const m2 = document.getElementById('gmap2');
          const div = document.getElementById('cmpDivider').getBoundingClientRect();
          const wr = document.getElementById('mapwrap').getBoundingClientRect();
          const clip = m2.style.clipPath || m2.style.webkitClipPath || '';
          const nums = [...clip.matchAll(/([\\d.]+)%/g)].map(x => +x[1]);
          return {
            display: getComputedStyle(m2).display, filter: m2.style.filter,
            split: nums.length ? nums[nums.length - 1] : null,
            divPct: (div.left - wr.left) / wr.width * 100,
            transition: m2.style.transition,
          };
        }""")
        assert cmp_state["display"] != "none"
        assert cmp_state["filter"] in ("blur(0)", "blur(0px)", "")
        assert cmp_state["split"] == pytest.approx(50, abs=0.5)
        assert cmp_state["divPct"] == pytest.approx(50, abs=1.5)
        assert "clip-path" in cmp_state["transition"] and "filter" in cmp_state["transition"]

        # Dragging the divider to the left transfers the satellite view right-to-left
        # streaming at 32% with a motion blur while moving; it settles unblurred.
        drag = page.evaluate("""() => {
          const h = document.getElementById('cmpHandle');
          const r = document.getElementById('mapwrap').getBoundingClientRect();
          h.dispatchEvent(new PointerEvent('pointerdown', {bubbles: true, pointerId: 7, clientX: r.left + r.width * 0.5, clientY: r.top + r.height / 2}));
          h.dispatchEvent(new PointerEvent('pointermove', {bubbles: true, pointerId: 7, clientX: r.left + r.width * 0.32, clientY: r.top + r.height / 2}));
          const m2 = document.getElementById('gmap2');
          const clip = m2.style.clipPath || m2.style.webkitClipPath || '';
          const nums = [...clip.matchAll(/([\\d.]+)%/g)].map(x => +x[1]);
          return {
            filter: m2.style.filter, split: nums.length ? nums[nums.length - 1] : null,
            dragging: document.getElementById('mapwrap').classList.contains('cmp-drag'),
            now: +document.getElementById('cmpHandle').getAttribute('aria-valuenow'),
          };
        }""")
        assert drag["dragging"] is True
        assert drag["split"] == pytest.approx(32, abs=0.6)
        assert drag["now"] == pytest.approx(32, abs=1)
        assert "blur(" in drag["filter"] and drag["filter"] != "blur(0)"
        page.wait_for_timeout(550)
        settled = page.evaluate("""() => {
          const h = document.getElementById('cmpHandle');
          const m2 = document.getElementById('gmap2');
          const before = document.getElementById('mapwrap').classList.contains('cmp-drag');
          h.dispatchEvent(new PointerEvent('pointerup', {bubbles: true, pointerId: 7}));
          return {filter: m2.style.filter, before,
                  after: document.getElementById('mapwrap').classList.contains('cmp-drag')};
        }""")
        assert settled["filter"] in ("blur(0)", "blur(0px)", "")
        assert settled["before"] is True and settled["after"] is False

        # Keyboard access moves the divider as well.
        page.focus("#cmpHandle")
        page.keyboard.press("Home")
        assert int(page.locator("#cmpHandle").get_attribute("aria-valuenow")) == 6
        page.keyboard.press("ArrowRight")
        assert int(page.locator("#cmpHandle").get_attribute("aria-valuenow")) == 10

        # Zoom buttons and search keep the normal map and satellite layer in sync.
        z0 = page.evaluate("__gmMock.maps[0].getZoom()")
        page.click("#zi")
        zs = page.evaluate("() => [__gmMock.maps[0].getZoom(), __gmMock.maps[1].getZoom()]")
        assert zs[0] > z0 and zs[1] == pytest.approx(zs[0], abs=0.01)
        page.fill("#q", "254")
        page.click("#go")
        page.wait_for_timeout(600)
        sync = page.evaluate("""() => {
          const a = __gmMock.maps[0], b = __gmMock.maps[1];
          return {za: a.getZoom(), zb: b.getZoom(),
                  ca: [a.getCenter().lat(), a.getCenter().lng()],
                  cb: [b.getCenter().lat(), b.getCenter().lng()]};
        }""")
        assert sync["zb"] == pytest.approx(sync["za"], abs=0.01)
        assert sync["cb"][0] == pytest.approx(sync["ca"][0], abs=1e-6)
        assert sync["cb"][1] == pytest.approx(sync["ca"][1], abs=1e-6)
        expect(page.locator("#pop")).to_contain_text("Survey no. 254")

        # Parcel highlight from search applies to both the normal and Earth layers.
        assert page.evaluate("""() => __gmMock.dataLayers.map(d => {
          const f = d.features.find(f => f.getProperty('parcelIndex') === 642);
          return !!f && d.overrides.has(f);
        })""") == [True, True]

        # Legend filter and fill slider restyle both Layers.
        legend = page.locator(f'#legend .lg[data-k="{record["s"]}"]')
        legend.click()
        assert page.evaluate("""() => __gmMock.dataLayers.map(d => {
          const f = d.features.find(f => f.getProperty('parcelIndex') === 642);
          return d.styleFor(f).visible;
        })""") == [False, False]
        legend.click()
        assert page.evaluate("""() => __gmMock.dataLayers.map(d => {
          const f = d.features.find(f => f.getProperty('parcelIndex') === 642);
          return d.styleFor(f).visible;
        })""") == [True, True]
        page.evaluate("""() => {
          const el = document.getElementById('fo');
          el.value = '0.3';
          el.dispatchEvent(new Event('input', {bubbles: true}));
        }""")
        assert page.evaluate("""() => __gmMock.dataLayers.map(d => {
          const f = d.features.find(f => f.getProperty('parcelIndex') === 642);
          return d.styleFor(f).fillOpacity;
        })""") == [pytest.approx(0.3, abs=0.011), pytest.approx(0.3, abs=0.011)]

        # Turning compare off slides the Earth layer back right and hides it.
        page.uncheck("#compare")
        page.wait_for_timeout(800)
        expect(page.locator("#mapwrap")).not_to_have_class(re.compile(r"\bcompare\b"))
        expect(page.locator("#basemapNote")).to_contain_text("Google Maps basemap (Google Map)")
        hidden = page.evaluate("""() => {
          const el = document.getElementById('gmap2');
          return {on: el.classList.contains('on'), display: getComputedStyle(el).display,
                  filter: el.style.filter, checked: document.getElementById('compare').checked,
                  maps: __gmMock.maps.length};
        }""")
        assert hidden["on"] is False and hidden["display"] == "none"
        assert hidden["filter"] in ("blur(0)", "blur(0px)", "")
        assert hidden["checked"] is False
        assert hidden["maps"] == 2  # the compare map is reused on the next compare
        page.fill("#q", "254")
        page.click("#go")
        expect(page.locator("#pop")).to_contain_text("Survey no. 254")
        # Re-entering compare reuses the same map and Data layer.
        page.check("#compare")
        page.wait_for_timeout(900)
        assert page.evaluate("__gmMock.maps.length === 2 && __gmMock.dataLayers.length === 2") is True

        # Returning to the plan sheet exits compare and disables the toggle.
        page.select_option("#basemap", "plan")
        page.wait_for_function("!document.getElementById('mapwrap').classList.contains('gm')")
        expect(page.locator("#compare")).to_be_disabled()
        expect(page.locator("#compare")).not_to_be_checked()
        expect(page.locator("#compareRow")).to_have_class(re.compile(r"\boff\b"))
        expect(page.locator("#gray")).to_be_enabled()
        assert page.locator("#cmpDivider").evaluate("el => getComputedStyle(el).display") == "none"
        assert errors == []
        page.close()


def test_switching_google_basemap_plays_right_to_left_blur_sweep(context):
    app = _app(default_basemap="roadmap")
    calls: list[str] = []
    _mock_route(context, calls)
    with serve_flask_app(app) as base:
        page, errors = _open(context, base)
        _wait_gm_data(page)
        page.evaluate("""() => {
          const sel = document.getElementById('basemap');
          sel.value = 'google:hybrid';
          sel.dispatchEvent(new Event('change', {bubbles: true}));
        }""")
        cls = page.evaluate("""() => ({
          swap: document.getElementById('gmap').classList.contains('gm-swap'),
          sweep: document.getElementById('gmSweep').classList.contains('on'),
          type: __gmMock.lastMap.mapTypeId,
        })""")
        assert cls == {"swap": True, "sweep": True, "type": "hybrid"}
        page.wait_for_timeout(900)
        after = page.evaluate("""() => ({
          swap: document.getElementById('gmap').classList.contains('gm-swap'),
          sweep: document.getElementById('gmSweep').classList.contains('on'),
        })""")
        assert after == {"swap": False, "sweep": False}
        # Normal mode still uses a single map / data layer.
        assert page.evaluate("__gmMock.maps.length === 1 && __gmMock.dataLayers.length === 1") is True
        assert errors == []
        page.close()
