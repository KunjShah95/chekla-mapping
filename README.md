# Chekhla Survey Number Map

Interactive map of every survey number in Chekhla village (Sanand, Ahmedabad), with the
7/12, NA-closed and e-Milkat reconciliation data shown on each parcel.

**Live site:** https://kunjshah95.github.io/chekla-mapping/

## What's on the map
- 2,196 parcel shapes traced from the CHEKHLA development-plan sheet, inside the traced village boundary.
- All 1,297 survey numbers: 1,174 drawn on the sheet, 123 shown as estimated positions (dashed circles) because the sheet prints no label for them.
- Click a parcel for a popup with status, Active 7/12 / Closed / e-Milkat NA entries and counts. The sidebar adds the hissa table, NA amalgamations and the OCR check.
- Colour by status, by each list flag, or by number of hissa entries. Data table of all 1,297 rows with filters.
- OCR cross-check: the whole sheet was OCR'd and compared with the PDF text layer (1,219 labels confirmed, no extra labels found).
- **7/12 scraped layer (Chekhla only):** the live AnyROR 7/12 records for Chekhla
  (Sanand, Ahmedabad) pulled from the LRMS scraper database: 1,721 survey/hissa rows,
  221 of them closed to the property card, plus 193 Nondh register entries. 1,224 of
  the map's 1,297 survey numbers matched. Each parcel's popup/sidebar lists its hissas,
  owners, area, mutations, NA closes and encumbrances, and **Colour by** gains heat-map
  modes for mutations, owners, scanned entries, area and Nondh entries.
  The **🔥 7/12 heat map** card at the top of the sidebar and the heat bar at the top of
  the map switch between these in one click (the map bar stays visible when the panel is
  hidden), a heat legend appears on the map, and hovering a parcel shows its value.
  Share a link that opens with a heat map on: `?heat=mutations|owners|entries|area|nondh`
  (for example `https://kunjshah95.github.io/chekla-mapping/docs/?heat=mutations`).

## Base maps: original sheet + Google Maps (backend)
The site works on its own as an offline/static plan map (this is what GitHub Pages
serves from `docs/index.html`). When the Python backend is running, the **Base map**
list in the sidebar also offers Google Map, Satellite, Hybrid and Terrain basemaps.
The parcel polygons, labels, cards, estimated-position circles, OCR overlay and
selection outlines stay the same layers; Google only replaces the scanned sheet
underneath them.

The backend:
- serves the page at `http://127.0.0.1:5000/` and reads Google configuration from the
  environment / a local `.env` (never committed);
- exposes the browser-restricted Maps JavaScript key through `/api/config`;
- serves the georeferenced (WGS84) parcel data from `/api/map/geojson` and the
  georeference metadata from `/api/map/georef`;
- proxies Google Geocoding through `/api/geocode?q=...` using a server-side key, with
  caching, query validation and error messages that never include the key.

If the backend is unreachable, no key is configured, the Maps script fails to load,
or Google reports an auth/billing error (`gm_authFailure`), the page stays on the
original plan sheet and says why. No existing feature depends on Google Maps.

### Run the backend
```powershell
pip install -r requirements.txt
copy .env.example .env        # then put your key in .env
python -m backend.app --host 127.0.0.1 --port 5000
# open http://127.0.0.1:5000/
```

### Google Maps Platform key
Create a key in Google Cloud with **billing enabled** and both APIs enabled:
- **Maps JavaScript API** (for the basemap in the browser)
- **Geocoding API** (for the optional `/api/geocode` proxy)

Put it in `.env` as `GOOGLE_MAPS_API_KEY`. Restrict the browser key to your site
(HTTP referrers) and restrict the Geocoding API to your server IP; a separate
`GOOGLE_MAPS_SERVER_KEY` can be used for `/api/geocode` so the server key never goes
to the browser. Without billing, Google's own JS reports `BillingNotEnabledMapError`
and the page falls back to the plan sheet.

Configuration variables (all optional except the key):

| Variable | Meaning |
|---|---|
| `GOOGLE_MAPS_API_KEY` | Browser key for Maps JavaScript API; also used server-side for geocoding if no server key is set |
| `GOOGLE_MAPS_SERVER_KEY` | Optional server-only key for `/api/geocode` (never sent to the browser) |
| `GOOGLE_MAPS_ENABLED` | Set `false` to keep Google off even when a key exists |
| `GOOGLE_MAPS_DEFAULT_BASEMAP` | `plan` (default when opening with a key), `roadmap`, `satellite`, `hybrid`, `terrain`. If set, the page opens directly on that basemap |
| `GOOGLE_MAPS_MAP_ID` | Optional cloud-styled map ID |
| `GOOGLE_MAPS_REGION`, `GOOGLE_MAPS_LANGUAGE` | Passed to Maps JS and the geocoding proxy (defaults `IN`, `en`) |
| `GOOGLE_MAPS_CACHE_TTL`, `GOOGLE_MAPS_TIMEOUT` | Geocoding proxy cache seconds and upstream timeout (defaults `300`, `10`) |
| `PORT` | Backend port (default `5000`) |

### Georeference (important)
The source extract sheet is not georeferenced on its own, so this project registers it
onto the AUDA DP 2021 NW part sheet by matching survey-number labels (444 exact
matches) and reuses that sheet's ground fit. The affine is stored in
`output/chekhla_georef.json` and embedded as `D.geo` in the page. It tracks the
projection to within about 2 m across the sheet, but the underlying DP sheet is only
good to tens of metres. The village centre lands at about 72.355°E, 23.059°N, and the
CHEKHLA gamtal label lands ~50 m from the AUDA place label. **The Google basemap is a
viewing aid, not a cadastral or survey measurement**; confirm boundaries against the
DILR map before relying on them.

Registration / georeference inputs:
- Extract sheet registered to NW part sheet by label-offset voting at
  `(5411.2, 11079.1)` pt (444 exact matches vs 3 runner-up).
- Affine D (PDF point, y down) → WGS84:
  `lon = 2.752868e-05·x − 1.457566e-07·y + 72.322365`,
  `lat = −1.559317e-07·x − 2.547307e-05·y + 23.082586`.

### API
| Endpoint | Returns |
|---|---|
| `GET /api/health` | Map availability + Google configured/enabled status (no keys) |
| `GET /api/config` | Browser-safe config: browser key, default basemap, data URLs |
| `GET /api/map/geojson` | All 2,334 features in WGS84: 2,210 parcel polygons (`kind:"parcel"`, `parcelIndex`), 123 estimated points (`kind:"estimate"`), 1 village boundary (`kind:"boundary"`) |
| `GET /api/map/georef` | Affine, bounds, centre and provenance |
| `GET /api/geocode?q=...` | Google Geocoding proxy (server key, cached, max 200 chars) |

## Tests
```powershell
pip install pytest playwright
python -m playwright install chromium
python -m pytest -q
```

| File | Covers |
|---|---|
| `tests/test_georef.py` | Affine round-trip, orientation/scale, landmark checks, WGS84 GeoJSON parity + identity properties, embedded `D.geo` consistency |
| `tests/test_config.py` | `.env` parsing, env precedence, key/server-key separation, basemap validation, missing data |
| `tests/test_geocode.py` | Geocoding normalisation, caching, quota/denial/network errors, key redaction, route-level error mapping |
| `tests/test_api.py` | All Flask routes, headers, error cases, real generated data, no key leakage |
| `tests/test_ui.py` | Chromium via Playwright: static plan fallback with full existing UI, no-key backend, mocked Google activation/alignment/styling/filtering/highlighting/tooltip/estimated-circle clicks/zoom thresholds/map-type switching/view sync, auto roadmap, script-error fallback, auth-failure fallback, data-fetch failure retry |

The browser tests replace `https://maps.googleapis.com/maps/api/js` with
`tests/fixtures/google_maps_mock.js` (Web-Mercator projection, `Map`, `OverlayView`,
`Data`). That makes the integration assertions deterministic and offline, and checks
the overlay against the mock's independent projection. Live Google tiles and the
Geocoding API still need a billing-enabled key to be verified against Google's
servers.

## Files
| Path | Contents |
|---|---|
| `docs/index.html` | The static site (self-contained, works offline too) |
| `backend/` | Flask app: config, map data store, Google Geocoding client |
| `output/chekhla_parcels.geojson` | Parcel polygons + estimated points (PDF coordinates) |
| `output/chekhla_parcels_wgs84.geojson` | Same features transformed to WGS84 with `kind`/`parcelIndex`/`survey` |
| `output/chekhla_georef.json` | Affine D→WGS84, bounds, centre, provenance |
| `output/Chekhla_Map_Index.xlsx` | Every survey number with all fields, map position and OCR check |
| `output/chekhla_712_scraped.csv` | Local-only flat Chekhla 7/12 export from the LRMS scraper DB (gitignored: it carries owner names) |
| `output/chekhla_712_scraped.json` | The same records aggregated per map survey number (the embedded heat-map data) |
| `output/ocr_labels.json` | Raw OCR readings of the sheet |
| `build/` | Scripts that generate everything (`build_map.py`, `georef.py`, `build_geo.py`, `template.html`) |
| `tests/` | pytest + Playwright suite and Google Maps mock |
| `.env.example` | Template for local Google settings |

## Rebuild
The source `CHEKHLA.pdf` and `Chekhla_SurveyNo_Reconciliation_Master.xlsx` are not in this repo.
Put them in the repo root, then:

```
pip install pymupdf shapely openpyxl rapidocr_onnxruntime
python build/ocr_map.py      # optional, ~5 min: refreshes output/ocr_labels.json
python build/build_map.py    # writes docs/index.html and output/*
python build/build_geo.py    # writes WGS84 GeoJSON + georef JSON, re-renders the site
```

`python build/build_geo.py` can be run on its own after changing `build/template.html`:
it re-renders `docs/index.html` and `output/chekhla_map.html` from the data and
background raster already embedded in the site.

### Refresh the scraped 7/12 layer
The credentials live in `.env` (`SCRAPER_DATABASE_URL`, `SCRAPER_API_URL`,
`SUPABASE_*`) and are never committed. With access to the LRMS scraper database:

```
python build/prepare_712.py   # query Chekhla 07/04/009 -> output/chekhla_712_scraped.{csv,json}
python build/add_712.py       # embed the JSON as D.s712 and re-render the site
```
