"""Flask backend for the Chekhla survey-number map.

Serves the map page, browser-safe Google Maps configuration, the georeferenced
map data, and a server-side Google Geocoding proxy.  The Google API key is read
from the environment / `.env` and is never written into the repository.
"""
from __future__ import annotations

import argparse

from flask import Flask, Response, jsonify, request, send_file
from flask import make_response

from .config import Settings
from .data import MapStore
from .google_maps import GoogleMapsClient, GoogleMapsError

MAX_QUERY_LEN = 200


def _no_store(resp: Response) -> Response:
    resp.headers["Cache-Control"] = "no-store"
    return resp


def create_app(settings: Settings | None = None, client: GoogleMapsClient | None = None) -> Flask:
    settings = settings or Settings.from_env()
    app = Flask(__name__)
    app.json.ensure_ascii = False
    app.config["MAX_CONTENT_LENGTH"] = 64 * 1024

    store = MapStore(settings.output_dir)
    if client is None:
        client = GoogleMapsClient(
            settings.google_server_key or settings.google_api_key,
            endpoint=settings.geocode_url,
            timeout=settings.google_timeout,
            cache_ttl=settings.geocode_cache_ttl,
        )
    app.extensions["chekhla"] = {
        "settings": settings,
        "store": store,
        "google": client,
    }

    @app.after_request
    def _headers(resp: Response) -> Response:
        # Read-only JSON endpoints are safe to open to a separately hosted
        # frontend (for example the GitHub Pages copy of docs/index.html).
        if request.path.startswith("/api/"):
            resp.headers.setdefault("Access-Control-Allow-Origin", "*")
            resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        return resp

    # ---- pages -------------------------------------------------------------
    @app.get("/")
    @app.get("/index.html")
    @app.get("/docs/")
    @app.get("/docs/index.html")
    def index():
        page = settings.docs_dir / "index.html"
        if not page.is_file():
            return _no_store(jsonify({
                "error": {"code": "page_missing",
                          "message": "docs/index.html not found (run build/build_geo.py)"}
            })), 503
        resp = make_response(send_file(str(page), mimetype="text/html; charset=utf-8"))
        return _no_store(resp)

    @app.get("/docs")
    def docs_redirect():
        return _no_store(make_response("", 302, {"Location": "/"}))

    @app.get("/favicon.ico")
    def favicon():
        return Response(status=204)

    # ---- API ---------------------------------------------------------------
    @app.get("/api/health")
    def health():
        summary = store.summary()
        cfg = settings.public_config(store)
        gm = cfg["googleMaps"]
        return _no_store(jsonify({
            "status": "ok",
            "map_available": summary["available"],
            "map_features": summary["features"],
            "google_maps": {
                "enabled": gm["enabled"],
                "configured": bool(settings.google_api_key),
                "reason": gm.get("reason"),
                "geocoding_configured": client.configured,
            },
        }))

    @app.get("/api/config")
    def config():
        return _no_store(jsonify(settings.public_config(store)))

    @app.get("/api/map/geojson")
    def map_geojson():
        gj = store.geojson()
        if not isinstance(gj, dict) or not isinstance(gj.get("features"), list):
            return _no_store(jsonify({
                "error": {"code": "map_unavailable",
                          "message": "Georeferenced map data not found (run build/build_geo.py)"}
            })), 404
        resp = jsonify(gj)
        resp.headers["Cache-Control"] = "public, max-age=60"
        return resp

    @app.get("/api/map/georef")
    def map_georef():
        gr = store.georef()
        if not isinstance(gr, dict):
            return _no_store(jsonify({
                "error": {"code": "georef_unavailable",
                          "message": "Georeference metadata not found (run build/build_geo.py)"}
            })), 404
        return _no_store(jsonify(gr))

    @app.get("/api/geocode")
    def geocode():
        query = (request.args.get("q") or "").strip()
        if not query:
            return _no_store(jsonify({
                "error": {"code": "invalid_query", "message": "Missing required 'q' parameter"}
            })), 400
        if len(query) > MAX_QUERY_LEN:
            return _no_store(jsonify({
                "error": {"code": "invalid_query",
                          "message": f"'q' must be at most {MAX_QUERY_LEN} characters"}
            })), 400
        region = (request.args.get("region") or settings.google_region or "").strip()[:8]
        language = (request.args.get("language") or settings.google_language or "").strip()[:8]
        try:
            result = client.geocode(query, region=region or None, language=language or None)
        except ValueError:
            return _no_store(jsonify({
                "error": {"code": "invalid_query", "message": "Invalid query"}
            })), 400
        except GoogleMapsError as exc:
            return _no_store(jsonify({
                "error": {"code": exc.code, "message": exc.message}
            })), exc.http_status
        except Exception:  # never leak internals or the API key to the browser
            return _no_store(jsonify({
                "error": {"code": "internal_error", "message": "Geocoding request failed"}
            })), 500
        return _no_store(jsonify(result))

    return app


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the Chekhla map backend")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--debug", action="store_true")
    args = parser.parse_args(argv)

    settings = Settings.from_env()
    app = create_app(settings)
    port = args.port if args.port is not None else settings.port
    print(f"Chekhla map: http://{args.host}:{port}/  (Google Maps enabled: "
          f"{settings.google_enabled and bool(settings.google_api_key)})")
    app.run(host=args.host, port=port, debug=args.debug, use_reloader=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
