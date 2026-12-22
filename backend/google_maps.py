"""Server-side Google Maps Platform client (Geocoding API).

The API key never leaves the server for these calls.  Errors are normalised
so an upstream response or exception can never leak the key to the client.
"""
from __future__ import annotations

import copy
import threading
import time
from typing import Callable


class GoogleMapsError(Exception):
    """Normalised upstream/config error safe to return to the browser."""

    def __init__(self, code: str, message: str, http_status: int = 502):
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status


def _sanitize(text: str, secret: str) -> str:
    if not text:
        return ""
    if secret:
        text = text.replace(secret, "[redacted]")
    return text[:300]


class GoogleMapsClient:
    def __init__(
        self,
        api_key: str,
        *,
        endpoint: str = "https://maps.googleapis.com/maps/api/geocode/json",
        timeout: float = 10.0,
        cache_ttl: int = 300,
        http_get: Callable | None = None,
    ):
        self.api_key = api_key or ""
        self.endpoint = endpoint
        self.timeout = timeout
        self.cache_ttl = max(0, int(cache_ttl))
        self._http_get = http_get
        self._cache: dict[tuple, tuple[float, dict]] = {}
        self._lock = threading.Lock()

    @property
    def configured(self) -> bool:
        return bool(self.api_key)

    def _get(self, url: str, params: dict, timeout: float):
        if self._http_get is not None:
            return self._http_get(url, params=params, timeout=timeout)
        import requests  # imported lazily so tests can run without network

        return requests.get(url, params=params, timeout=timeout)

    def geocode(self, query: str, *, region: str | None = None, language: str | None = None) -> dict:
        query = (query or "").strip()
        if not query:
            raise ValueError("query must not be empty")
        if not self.configured:
            raise GoogleMapsError("google_not_configured",
                                  "Google Maps server key is not configured", 503)

        cache_key = (query.lower(), region or "", language or "")
        now = time.monotonic()
        if self.cache_ttl:
            with self._lock:
                hit = self._cache.get(cache_key)
                if hit and now - hit[0] < self.cache_ttl:
                    cached = copy.deepcopy(hit[1])
                    cached["cached"] = True
                    return cached

        params = {"address": query, "key": self.api_key}
        if region:
            params["region"] = region
        if language:
            params["language"] = language

        try:
            resp = self._get(self.endpoint, params=params, timeout=self.timeout)
        except Exception as exc:  # requests.Timeout/ConnectionError etc.
            raise GoogleMapsError("google_upstream_unavailable",
                                  f"Could not reach Google Geocoding API: {type(exc).__name__}", 502) from None

        status_code = getattr(resp, "status_code", 200)
        try:
            payload = resp.json()
        except Exception:
            payload = None

        if status_code == 429:
            raise GoogleMapsError("google_quota_exceeded",
                                  "Google Geocoding API rate limit exceeded", 429)
        if status_code >= 400 or not isinstance(payload, dict):
            body = payload if isinstance(payload, dict) else {}
            msg = body.get("error_message") or body.get("error") or f"Google Geocoding API returned HTTP {status_code}"
            if not isinstance(msg, str):
                msg = str(msg)
            raise GoogleMapsError("google_upstream_error",
                                  _sanitize(msg, self.api_key), 502)

        status = str(payload.get("status") or "UNKNOWN_ERROR")
        if status == "ZERO_RESULTS":
            out = {"query": query, "status": "ZERO_RESULTS", "results": [], "cached": False}
        elif status == "OK":
            out = {"query": query, "status": "OK",
                   "results": [self._normalize_result(r) for r in payload.get("results", [])[:5]],
                   "cached": False}
        elif status == "OVER_QUERY_LIMIT":
            raise GoogleMapsError("google_quota_exceeded",
                                  "Google Geocoding API quota exceeded", 429)
        elif status == "REQUEST_DENIED":
            msg = _sanitize(str(payload.get("error_message") or "Google denied the geocoding request"),
                            self.api_key)
            raise GoogleMapsError("google_request_denied", msg, 502)
        elif status == "INVALID_REQUEST":
            raise GoogleMapsError("google_invalid_request",
                                  "Google rejected the geocoding request as invalid", 502)
        else:
            raise GoogleMapsError("google_upstream_error",
                                  _sanitize(str(payload.get("error_message") or f"Google status {status}"),
                                            self.api_key), 502)

        if self.cache_ttl and status in ("OK", "ZERO_RESULTS"):
            with self._lock:
                self._cache[cache_key] = (now, copy.deepcopy(out))
        return out

    @staticmethod
    def _normalize_result(r: dict) -> dict:
        geo = r.get("geometry") or {}
        loc = geo.get("location") or {}
        out = {
            "formatted_address": r.get("formatted_address"),
            "lat": loc.get("lat"),
            "lng": loc.get("lng"),
            "place_id": r.get("place_id"),
            "types": r.get("types") or [],
            "location_type": geo.get("location_type"),
        }
        vp = geo.get("viewport")
        if isinstance(vp, dict):
            out["viewport"] = vp
        return out
