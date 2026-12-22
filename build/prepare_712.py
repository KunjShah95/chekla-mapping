"""Pull the Chekhla village 7/12 records from the LRMS scraper database.

Reads SCRAPER_DATABASE_URL from the project .env (or the environment) and
queries the `scraper` schema for district 07 / taluka 04 / village 009
(Chekhla, Sanand, Ahmedabad):

  scraper.viewer_survey     one row per 7/12 survey/hissa (owners, area, mutations…)
  scraper.anyror_closed     surveys closed to the property card (NA)
  scraper.nondh_entries    the village's Nondh register entries
  scraper.nondh_entry_surveys  which survey each Nondh entry names

Outputs:
  output/chekhla_712_scraped.csv   flat, one row per scraped survey/hissa
  output/chekhla_712_scraped.json  per map survey number, aggregated for the heat map

Run:  python build/prepare_712.py
"""
from __future__ import annotations

import csv
import json
import os
import re
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "output"
SITE = ROOT / "docs" / "index.html"

DISTRICT, TALUKA, VILLAGE = "07", "04", "009"


def load_env(path: Path) -> dict:
    env = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def db_url() -> str:
    env = load_env(ROOT / ".env")
    url = os.environ.get("SCRAPER_DATABASE_URL") or env.get("SCRAPER_DATABASE_URL")
    if not url:
        raise SystemExit("SCRAPER_DATABASE_URL is not set (add it to .env)")
    return url


def map_numbers() -> set[int]:
    """Base survey numbers already in the Chekhla map page."""
    if not SITE.exists():
        return set()
    html = SITE.read_text(encoding="utf-8")
    m = re.search(r"const D = (\{.*?\});\n", html, re.S)
    if not m:
        return set()
    return {int(k) for k in json.loads(m.group(1))["records"]}


def base_no(survey_no: str) -> int | None:
    m = re.match(r"(\d+)", str(survey_no))
    return int(m.group(1)) if m else None


def fetch(url: str) -> dict:
    import psycopg2

    con = psycopg2.connect(url, connect_timeout=30)
    try:
        cur = con.cursor()
        cur.execute(
            """
            select survey_no, unified_no, status, area_text, area_sqm, owners,
                   owner_count, khata_nos, entry_nos, mutation_count,
                   first_mutation, last_mutation, has_encumbrance, scan_entries
            from scraper.viewer_survey
            where district=%s and taluka=%s and village=%s
            order by survey_no
            """,
            (DISTRICT, TALUKA, VILLAGE),
        )
        surveys = cur.fetchall()
        cur.execute(
            "select survey_no, status, city_survey_no, closed_on from scraper.anyror_closed "
            "where district=%s and taluka=%s and village=%s order by survey_no",
            (DISTRICT, TALUKA, VILLAGE),
        )
        closed = cur.fetchall()
        cur.execute(
            "select survey, count(*) from scraper.nondh_entry_surveys "
            "where district=%s and taluka=%s and village=%s group by survey",
            (DISTRICT, TALUKA, VILLAGE),
        )
        nondh = dict(cur.fetchall())
        cur.execute(
            "select count(*) from scraper.nondh_entries where district=%s and taluka=%s and village=%s",
            (DISTRICT, TALUKA, VILLAGE),
        )
        nondh_total = cur.fetchone()[0]
        return {"surveys": surveys, "closed": closed, "nondh": nondh, "nondh_total": nondh_total}
    finally:
        con.close()


def build(raw: dict, mapnos: set[int]) -> dict:
    closed_nos = {r[0]: r for r in raw["closed"]}
    per_base: dict[int, list] = defaultdict(list)
    unmatched = []
    for row in raw["surveys"]:
        (survey_no, unified_no, status, area_text, area_sqm, owners, owner_count,
         khata_nos, entry_nos, mutation_count, first_mutation, last_mutation,
         has_encumbrance, scan_entries) = row
        b = base_no(survey_no)
        item = {
            "survey_no": survey_no, "unified_no": unified_no, "status": status,
            "area_text": area_text, "area_sqm": float(area_sqm) if area_sqm is not None else None,
            "owners": owners or [], "owner_count": owner_count or 0,
            "khata_nos": khata_nos or [], "entry_nos": entry_nos or [],
            "mutation_count": mutation_count or 0,
            "first_mutation": str(first_mutation) if first_mutation else "",
            "last_mutation": str(last_mutation) if last_mutation else "",
            "has_encumbrance": bool(has_encumbrance), "scan_entries": scan_entries or 0,
            "nondh_entries": int(raw["nondh"].get(survey_no, 0)),
            "closed": closed_nos.get(survey_no, (None,))[0] if survey_no in closed_nos else None,
        }
        if b in mapnos:
            per_base[b].append(item)
        else:
            unmatched.append(item)

    agg = {}
    for b, items in per_base.items():
        owners = []
        for it in items:
            for o in it["owners"]:
                if o and o not in owners:
                    owners.append(o)
        agg[str(b)] = {
            "rows": [[it["survey_no"], it["area_sqm"], it["owner_count"], it["mutation_count"],
                      it["scan_entries"], it["last_mutation"], 1 if it["has_encumbrance"] else 0,
                      1 if it["status"] == "closed_na" else 0] for it in items],
            # Owner names stay in the local CSV export only; the published page
            # gets counts, never a bulk list of people's names.
            "owners": [],
            "ownerNames": len(owners),
            "ownerCount": sum(it["owner_count"] for it in items),
            "area": round(sum(it["area_sqm"] or 0 for it in items), 2),
            "mutations": sum(it["mutation_count"] for it in items),
            "entries": sum(it["scan_entries"] for it in items),
            "closed": sum(1 for it in items if it["status"] == "closed_na"),
            "nondh": sum(it["nondh_entries"] for it in items),
            "enc": 1 if any(it["has_encumbrance"] for it in items) else 0,
            "lastMutation": max((it["last_mutation"] for it in items), default=""),
        }
    return {"agg": agg, "unmatched": unmatched}


def write_csv(raw: dict, mapnos: set[int]) -> None:
    path = OUT / "chekhla_712_scraped.csv"
    fields = ["base_no", "survey_no", "unified_no", "status", "area_text", "area_sqm",
              "owners", "owner_count", "khata_nos", "entry_nos", "mutation_count",
              "first_mutation", "last_mutation", "has_encumbrance", "scan_entries", "closed_on"]
    closed_nos = {r[0]: r for r in raw["closed"]}
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for row in raw["surveys"]:
            (survey_no, unified_no, status, area_text, area_sqm, owners, owner_count,
             khata_nos, entry_nos, mutation_count, first_mutation, last_mutation,
             has_encumbrance, scan_entries) = row
            w.writerow({
                "base_no": base_no(survey_no), "survey_no": survey_no, "unified_no": unified_no,
                "status": status, "area_text": area_text, "area_sqm": area_sqm,
                "owners": " | ".join(owners or []), "owner_count": owner_count,
                "khata_nos": " | ".join(khata_nos or []), "entry_nos": " | ".join(entry_nos or []),
                "mutation_count": mutation_count, "first_mutation": first_mutation or "",
                "last_mutation": last_mutation or "", "has_encumbrance": has_encumbrance,
                "scan_entries": scan_entries,
                "closed_on": closed_nos.get(survey_no, (None, None, None, ""))[3] or "",
            })
    print(f"wrote {path.relative_to(ROOT)}")


def main() -> int:
    mapnos = map_numbers()
    raw = fetch(db_url())
    built = build(raw, mapnos)
    agg = built["agg"]
    meta = {
        "source": "LRMS scraper database · scraper.viewer_survey / anyror_closed / nondh_entries",
        "village": f"{DISTRICT}/{TALUKA}/{VILLAGE}",
        "villageName": "Chekhla",
        "fetchedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "scrapedSurveys": len(raw["surveys"]),
        "matchedMapNumbers": len(agg),
        "mapNumbers": len(mapnos),
        "closedSurveys": len(raw["closed"]),
        "nondhEntries": raw["nondh_total"],
        "unmatchedScraped": len(built["unmatched"]),
    }
    OUT.mkdir(exist_ok=True)
    payload = {"meta": meta, "byNumber": agg}
    path = OUT / "chekhla_712_scraped.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    write_csv(raw, mapnos)
    print(f"wrote {path.relative_to(ROOT)} ({path.stat().st_size/1024:.0f} KB)")
    print(json.dumps(meta, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
