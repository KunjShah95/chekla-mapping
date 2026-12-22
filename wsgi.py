"""Vercel / WSGI entrypoint for the Chekhla map backend."""
from __future__ import annotations

from backend.app import create_app

app = create_app()
