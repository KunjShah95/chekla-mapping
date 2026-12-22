"""Embed the scraped Chekhla 7/12 data into the map page and re-render it.

Reads the data already embedded in docs/index.html (D + the background raster),
adds D.s712 from output/chekhla_712_scraped.json, and re-renders
docs/index.html + output/chekhla_map.html from build/template.html.

Run `python build/prepare_712.py` first (it refreshes the 7/12 JSON).
Run:  python build/add_712.py
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE = ROOT / "build" / "template.html"
SITE = ROOT / "docs" / "index.html"
OUT_HTML = ROOT / "output" / "chekhla_map.html"
DATA712 = ROOT / "output" / "chekhla_712_scraped.json"


def extract_current():
    html = SITE.read_text(encoding="utf-8")
    m = re.search(r"const D = (\{.*?\});\n", html, re.S)
    if not m:
        raise SystemExit("could not find embedded data D in docs/index.html")
    bm = re.search(r'href="data:image/jpeg;base64,([A-Za-z0-9+/=]+)"', html)
    if not bm:
        raise SystemExit("could not find embedded background image in docs/index.html")
    return json.loads(m.group(1)), bm.group(1)


def main() -> int:
    if not DATA712.exists():
        raise SystemExit("output/chekhla_712_scraped.json missing; run build/prepare_712.py first")
    data, bg = extract_current()
    payload = json.loads(DATA712.read_text(encoding="utf-8"))
    data["s712"] = payload
    body = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    tpl = TEMPLATE.read_text(encoding="utf-8")
    html = tpl.replace("/*__DATA__*/null", body).replace("__BG__", bg)
    SITE.write_text(html, encoding="utf-8")
    OUT_HTML.write_text(html, encoding="utf-8")
    print(f"embedded {len(payload['byNumber'])} 7/12 records")
    print(f"re-rendered {SITE.relative_to(ROOT)} and {OUT_HTML.relative_to(ROOT)} ({len(html)/1e6:.1f} MB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
