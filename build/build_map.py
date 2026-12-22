"""
Build the Chekhla survey-number map.

Inputs  (project root):  CHEKHLA.pdf, Chekhla_SurveyNo_Reconciliation_Master.xlsx
Outputs (output/):       chekhla_map.html, chekhla_parcels.geojson, Chekhla_Map_Index.xlsx

Run:  python build/build_map.py
Needs: pymupdf, shapely, openpyxl
"""
import base64
import collections
import json
import math
import re
import sys
from pathlib import Path

import fitz  # pymupdf
import openpyxl
import shapely
from shapely.geometry import LineString, MultiPoint, Point, box
from shapely.ops import polygonize, unary_union, voronoi_diagram
from shapely.strtree import STRtree

ROOT = Path(__file__).resolve().parent.parent
PDF = ROOT / "CHEKHLA.pdf"
XLSX = ROOT / "Chekhla_SurveyNo_Reconciliation_Master.xlsx"
OUT = ROOT / "output"
OUT.mkdir(exist_ok=True)

GAMTAL_POINT = Point(1700, 890)  # "CHEKHLA BL.NO" village-site label
BOUNDARY_W = 2.52                # village boundary stroke width
PARCEL_W = 0.48                  # parcel line stroke width
LABEL_H = (6.5, 7.5)             # survey-number text height


def path_lines(g):
    """Split a drawing path into continuous LineStrings."""
    out, pts = [], []
    for it in g["items"]:
        if it[0] in ("l", "c"):
            a = (it[1].x, it[1].y)
            b = (it[2].x, it[2].y) if it[0] == "l" else (it[4].x, it[4].y)
            if pts and math.dist(pts[-1], a) > 0.3:
                out.append(LineString(pts))
                pts = []
            if not pts:
                pts = [a]
            pts.append(b)
        elif it[0] == "re":
            r = it[1]
            out.append(LineString([(r.x0, r.y0), (r.x1, r.y0), (r.x1, r.y1), (r.x0, r.y1), (r.x0, r.y0)]))
        elif it[0] == "qu":
            q = it[1]
            out.append(LineString([(q.ul.x, q.ul.y), (q.ur.x, q.ur.y), (q.lr.x, q.lr.y), (q.ll.x, q.ll.y), (q.ul.x, q.ul.y)]))
    if g.get("closePath") and len(pts) > 2:
        pts.append(pts[0])
    if len(pts) > 1:
        out.append(LineString(pts))
    return out


def is_black(g, w):
    return g["type"] == "s" and g["color"] == (0, 0, 0) and abs((g["width"] or 0) - w) < 0.05


def endpoint_connectors(lines, maxd, mind=0.05):
    ends = [c for ln in lines for c in (ln.coords[0], ln.coords[-1])]
    tree = STRtree([Point(e) for e in ends])
    out = []
    for i, e in enumerate(ends):
        for j in tree.query(Point(e).buffer(maxd)):
            if j > i and mind < math.dist(e, ends[j]) < maxd:
                out.append(LineString([e, ends[j]]))
    return out


def village_boundary(drawings, frame):
    paths = [ln for g in drawings if is_black(g, BOUNDARY_W) for ln in path_lines(g)]
    # 1) tiny gaps where the sheet's tiles meet
    conn = endpoint_connectors(paths, 15, 0.5)
    # 2) larger gaps where the boundary was drawn with a thin pen: pair remaining dangling ends
    u = unary_union(shapely.set_precision(unary_union(paths + conn), 1.0))
    deg = collections.Counter()
    for gm in u.geoms:
        deg[gm.coords[0]] += 1
        deg[gm.coords[-1]] += 1
    W, H = frame.bounds[2], frame.bounds[3]
    dang = [c for c, n in deg.items() if n == 1 and -5 < c[0] < W + 5 and -5 < c[1] < H + 5]
    used = set()
    for dd, i, j in sorted((math.dist(a, b), i, j) for i, a in enumerate(dang) for j, b in enumerate(dang) if i < j):
        if dd > 75:
            break
        if i in used or j in used:
            continue
        used |= {i, j}
        conn.append(LineString([dang[i], dang[j]]))
    conn.append(LineString([(2117, 754), (2137, 755)]))  # canal junction, east edge
    u = unary_union(shapely.set_precision(unary_union(paths + conn + [frame.exterior]), 1.0))
    polys = [q.intersection(frame) for q in polygonize(u)]
    ch = max((q for q in polys if q.contains(GAMTAL_POINT)), key=lambda q: q.area)
    return ch, paths + conn


OCR_FILE = OUT / "ocr_labels.json"
OCR_FIX = str.maketrans({"O": "0", "o": "0", "I": "1", "l": "1", "|": "1", "i": "1"})


def norm(s):
    return re.sub(r"[^0-9A-Z]", "", s.translate(OCR_FIX).upper())


def label_key(txt, c):
    return (txt, round(c.x, 1), round(c.y, 1))


def ocr_crosscheck(ch, label_boxes, all_words=None):
    """Compare every OCR reading of the rendered sheet with the PDF's text-layer labels.

    Returns
      meta     {label_key: {"o": ocr_text, "c": conf, "v": match|partial|differs|unread}}
      dets     [[x0,y0,x1,y1,text,conf,verdict], ...]   every OCR detection inside the village
      ocr_only [(text, centre)]  survey-number-like readings with no text-layer label underneath
    """
    meta = {label_key(t, c): {"o": "", "c": 0, "v": "unread"} for t, c, _ in label_boxes}
    if not OCR_FILE.exists():
        print("  (no output/ocr_labels.json - run build/ocr_map.py for the OCR cross-check)")
        return meta, [], []
    raw = json.loads(OCR_FILE.read_text(encoding="utf-8"))
    tree = STRtree([b for _, _, b in label_boxes])
    rank = {"match": 3, "partial": 2, "differs": 1, "unread": 0}
    dets, cand = [], []
    other_words = all_words or []
    otree = STRtree([box(*w[:4]) for w in other_words]) if other_words else None
    for d in raw:
        b = box(*d["b"])
        if not ch.contains(b.centroid):
            continue
        bb = b.buffer(1.5)
        hits, seen = [], set()
        for i in tree.query(bb):
            t_, c_, lb = label_boxes[i]
            if bb.contains(lb.centroid) and label_key(t_, c_) not in seen:
                seen.add(label_key(t_, c_))
                hits.append((t_, c_, lb))
        txt, conf = d["t"].strip(), d["c"]
        if hits:
            hits.sort(key=lambda h: (round(h[2].centroid.y / 4), h[2].centroid.x))
            joined = norm("".join(h[0] for h in hits))
            o = norm(txt)
            v = "match" if o == joined else ("partial" if o and (o in joined or joined in o) else "differs")
            for t, c, _ in hits:
                m = meta[label_key(t, c)]
                single = norm(t) == o
                vv = "match" if single or v == "match" else v
                if (rank[vv], conf) > (rank[m["v"]], m["c"]):
                    meta[label_key(t, c)] = {"o": txt, "c": conf, "v": vv}
            dets.append(d["b"] + [txt, conf, v])
            continue
        o = norm(txt)
        h = d["b"][3] - d["b"][1]
        under_other = otree is not None and any(b.intersects(box(*other_words[i][:4])) for i in otree.query(b))
        if (not under_other and re.fullmatch(r"\d{1,4}(P|[/+][0-9A-Z/+]*)?", o) and conf >= 0.85 and 4 <= h <= 12
                and int(re.match(r"\d+", o).group()) > 0):
            cand.append((txt.translate(OCR_FIX).upper().replace(" ", ""), b.centroid, conf))
            dets.append(d["b"] + [txt, conf, "ocr-only"])
        else:
            dets.append(d["b"] + [txt, conf, "other"])
    ocr_only = []
    for t, c, conf in sorted(cand, key=lambda x: -x[2]):
        if any(t == u and c.distance(v) < 12 for u, v in ocr_only):
            continue
        ocr_only.append((t, c))
        meta[label_key(t, c)] = {"o": t, "c": conf, "v": "ocr-only"}
    cnt = collections.Counter(m["v"] for m in meta.values())
    print(f"  OCR: {len(raw)} raw detections; label verdicts {dict(cnt)}")
    return meta, dets, ocr_only


def parse_mains(label):
    """'172+173' -> [172,173]; '55P/1' -> [55]; '1240/P' -> [1240]."""
    mains = []
    for part in re.split(r"[+,]", label):
        m = re.match(r"\s*(\d+)", part)
        if m:
            mains.append(int(m.group(1)))
    return mains


def load_workbook():
    wb = openpyxl.load_workbook(XLSX, read_only=True)
    ws = wb["Master by Survey No"]
    rows = list(ws.iter_rows(values_only=True))
    hdr = rows[0]
    rec = {}
    for r in rows[1:]:
        if r[0] is None or int(r[0]) == 0:  # skip the "0g" odd-entries row
            continue
        d = dict(zip(hdr, r))
        rec[int(r[0])] = {
            "status": d["Status"],
            "in_a": d["In active 7/12?"], "in_c": d["In closed list?"], "in_e": d["In e-Milkat (NA)?"],
            "active": d["Active 7/12 entries"] or "",
            "closed": d["Closed entries"] or "",
            "emilkat": d["e-Milkat NA entries"] or "",
            "n_a": d["# active"] or 0, "n_c": d["# closed"] or 0, "n_e": d["# e-Milkat"] or 0,
        }
    summary = [r for r in wb["Summary"].iter_rows(values_only=True)]
    sv = [r[0] for r in wb["e-Milkat SV list"].iter_rows(min_row=2, values_only=True) if r[0] is not None]
    return rec, summary, sv


GU = str.maketrans("૦૧૨૩૪૫૬૭૮૯", "0123456789")
GU_WORDS = [("પૈકી", " (part)"), ("પૈ", " (part)"), ("અ", "A"), ("બ", "B"), ("ક", "K"), ("ડ", "D"), ("પ", "P")]


def translit(s):
    s = s.translate(GU)
    for g, a in GU_WORDS:
        s = s.replace(g, a)
    return s


def split_entries(s):
    return [t.strip() for t in str(s or "").split(",") if t.strip()]


def hissa_table(r):
    """Union of entries across the three lists -> [[original, ascii, inActive, inClosed, inEmilkat], ...]."""
    rows = {}
    for col, k in (("active", 0), ("closed", 1), ("emilkat", 2)):
        for t in split_entries(r[col]):
            row = rows.setdefault(t, [t, translit(t), 0, 0, 0])
            row[2 + k] = 1
    return list(rows.values())


def merge_groups(g):
    """Same amalgamated entry recorded under several survey numbers -> one item listing all owners."""
    out = {}
    for o, t, x in g:
        it = out.setdefault(x, {"o": [], "t": t, "x": x, "m": sorted(set(combo_members(t)))})
        if o not in it["o"]:
            it["o"].append(o)
    return list(out.values())


def combo_members(token):
    """'૧૦૬+૧૨૦+૧૨૨પૈકી' -> [106, 120, 122]  (only for amalgamated '+' entries)."""
    if "+" not in token:
        return []
    out = []
    for part in translit(token).split("+"):
        m = re.match(r"\s*(\d+)", part)
        if m:
            out.append(int(m.group(1)))
    return out


def main():
    doc = fitz.open(PDF)
    page = doc[0]
    W, H = page.rect.width, page.rect.height
    frame = box(0, 0, W, H)
    print("reading drawings ...")
    drawings = page.get_drawings()

    ch, boundary_lines = village_boundary(drawings, frame)
    print(f"village polygon: area {ch.area:,.0f}  bounds {[round(b) for b in ch.bounds]}")

    # ---- parcels -------------------------------------------------------------------
    chb = ch.buffer(5)
    thin = [ln for g in drawings if is_black(g, PARCEL_W) and chb.intersects(box(*g["rect"])) for ln in path_lines(g)]
    thin += endpoint_connectors(thin, 2.0)
    net = unary_union(shapely.set_precision(unary_union(thin + boundary_lines), 0.05))
    faces = []
    for f in polygonize(net):
        f = f.intersection(ch)
        if f.is_empty or f.area <= 3:
            continue
        for part in getattr(f, "geoms", [f]):
            if part.geom_type == "Polygon" and part.area > 3:
                faces.append(part)
    print(f"parcel faces: {len(faces)}")

    # ---- labels (dedupe tile-overlap copies) ---------------------------------------
    labels, label_boxes = [], []
    for w in page.get_text("words"):
        txt, h = w[4].strip(), w[3] - w[1]
        if not re.match(r"^\d", txt) or not (LABEL_H[0] < h < LABEL_H[1]):
            continue
        c = Point((w[0] + w[2]) / 2, (w[1] + w[3]) / 2)
        if not ch.contains(c):
            continue
        txt = txt.rstrip(",")
        dup = next((ln for ln in labels if ln[0] == txt and ln[1].distance(c) < 15), None)
        if dup:  # tile-overlap copy: keep its box so OCR can match either copy
            label_boxes.append((txt, dup[1], box(w[0], w[1], w[2], w[3])))
            continue
        labels.append((txt, c))
        label_boxes.append((txt, c, box(w[0], w[1], w[2], w[3])))
    print(f"survey labels inside Chekhla (text layer): {len(labels)}")

    # ---- OCR cross-check -----------------------------------------------------------
    meta, ocr_dets, ocr_only = ocr_crosscheck(ch, label_boxes, page.get_text("words"))
    for txt, c in ocr_only:
        labels.append((txt, c))
    print(f"labels after OCR: {len(labels)} (+{len(ocr_only)} found only by OCR)")

    ftree = STRtree(faces)
    by_face = collections.defaultdict(list)
    for txt, c in labels:
        hit = [i for i in ftree.query(c) if faces[i].contains(c)]
        if not hit:
            hit = [min(ftree.query(c.buffer(10)), key=lambda i: faces[i].distance(c), default=None)]
        if hit[0] is not None:
            by_face[hit[0]].append((txt, c))

    # ---- workbook ------------------------------------------------------------------
    rec, summary, sv = load_workbook()

    parcels = []
    for i, f in enumerate(faces):
        labs = by_face.get(i, [])
        distinct = {}
        for t, c in labs:
            distinct.setdefault(t, c)
        if len(distinct) <= 1:
            pieces = [(f, next(iter(distinct), None), next(iter(distinct.values()), None))]
        else:  # face missing an internal line: split it between its labels (Voronoi)
            pts = list(distinct.items())
            vd = voronoi_diagram(MultiPoint([c for _, c in pts]), envelope=f.envelope.buffer(50))
            pieces = []
            for t, c in pts:
                cell = next(v for v in vd.geoms if v.contains(c))
                g = cell.intersection(f)
                if not g.is_empty:
                    pieces.append((g, t, c))
        for g, t, c in pieces:
            parcels.append({"geom": g, "label": t, "pt": c, "split": len(pieces) > 1})

    STATUS_ORDER = [
        "Active 7/12 only",
        "Partly closed (some hissa active, some on property card)",
        "Fully closed → property card",
        "Active 7/12 + also on e-Milkat (not in closed list)",
        "e-Milkat only (not in 7/12, not in closed list)",
        "Missing from all three lists",
    ]
    for p in parcels:
        mains = parse_mains(p["label"]) if p["label"] else []
        p["mains"] = mains
        sts = [rec[m]["status"] for m in mains if m in rec]
        if not p["label"]:
            p["status"] = "Unnumbered"
        elif not sts:
            p["status"] = "Not in workbook"
        else:
            p["status"] = min(sts, key=STATUS_ORDER.index) if len(set(sts)) > 1 else sts[0]

    # ---- coverage --------------------------------------------------------------------
    on_map = collections.defaultdict(list)
    for p in parcels:
        for m in p["mains"]:
            on_map[m].append(p["label"])
    all_nos = sorted(rec)
    not_on_map = [n for n in all_nos if n not in on_map]
    extra = sorted(m for m in on_map if m not in rec)
    print(f"survey numbers located: {sum(1 for n in all_nos if n in on_map)}/{len(all_nos)}; not on map: {len(not_on_map)}; on map but not in workbook: {extra}")

    # ---- estimated positions for numbers with no label on the sheet -------------------
    # Survey numbers run in spatial sequence, so a missing number is interpolated between the
    # nearest located lower and higher numbers -- only when those two are close on the sheet.
    anchor = {}
    for p in parcels:
        for m in p["mains"]:
            if m not in anchor or p["geom"].area > anchor[m][1]:
                pt = p["pt"] if (p["pt"] is not None and p["geom"].contains(p["pt"])) else p["geom"].representative_point()
                anchor[m] = (pt, p["geom"].area)
    located = sorted(anchor)
    import bisect
    estimated, unplaced = {}, []
    for n in not_on_map:
        k = bisect.bisect_left(located, n)
        lo = located[k - 1] if k > 0 else None
        hi = located[k] if k < len(located) else None
        if (lo is None) != (hi is None):  # end of the series (e.g. the last number): place beside its one neighbour
            nb = lo if lo is not None else hi
            if abs(n - nb) <= 3:
                a = anchor[nb][0]
                pt = Point(a.x + 9 * (n - nb), a.y + 9)
                if not ch.contains(pt):
                    pt = ch.exterior.interpolate(ch.exterior.project(pt))
                estimated[n] = (pt, nb, nb)
                continue
        if lo is None or hi is None or hi - lo > 15:
            unplaced.append(n)
            continue
        a, b = anchor[lo][0], anchor[hi][0]
        if a.distance(b) > 260:
            unplaced.append(n)
            continue
        t = (n - lo) / (hi - lo)
        pt = Point(a.x + (b.x - a.x) * t, a.y + (b.y - a.y) * t)
        if not ch.contains(pt):
            pt = ch.exterior.interpolate(ch.exterior.project(pt))
        estimated[n] = (pt, lo, hi)
    print(f"estimated positions: {len(estimated)}; unplaced: {len(unplaced)} {unplaced}")

    # ---- NA amalgamations: one e-Milkat entry covering several survey numbers ----------
    groups = collections.defaultdict(list)  # member -> [(owner, original, ascii)]
    for n in all_nos:
        for t in split_entries(rec[n]["emilkat"]) + split_entries(rec[n]["closed"]) + split_entries(rec[n]["active"]):
            mem = combo_members(t)
            if len(mem) > 1:
                for m in set(mem + [n]):
                    if (n, t) not in [(o, x) for o, x, _ in groups[m]]:
                        groups[m].append((n, t, translit(t)))

    # ---- outputs ---------------------------------------------------------------------
    minx, miny, maxx, maxy = [round(v) for v in ch.buffer(15).bounds]
    minx, miny = max(minx, 0), max(miny, 0)
    maxx, maxy = min(maxx, round(W)), min(maxy, round(H))

    def ring(coords):
        return "M" + "L".join(f"{x - minx:.1f},{y - miny:.1f}" for x, y in coords) + "Z"

    def svg_path(g):
        polys = getattr(g, "geoms", [g])
        return "".join(ring(pl.exterior.coords) + "".join(ring(r.coords) for r in pl.interiors) for pl in polys if pl.geom_type == "Polygon")

    def ocr_of(p):
        if not p["label"]:
            return None
        m = meta.get(label_key(p["label"], p["pt"]), {"o": "", "c": 0, "v": "unread"})
        return [m["o"], m["c"], m["v"]]

    feats_js = []
    for idx, p in enumerate(parcels):
        g = p["geom"]
        lp = p["pt"] if (p["pt"] is not None and not p["split"] and g.contains(p["pt"])) else g.representative_point()
        feats_js.append({
            "i": idx, "d": svg_path(g), "l": p["label"] or "", "m": p["mains"], "s": p["status"],
            "o": ocr_of(p),
            "x": round(lp.x - minx, 1), "y": round(lp.y - miny, 1),
            "b": [round(v - o, 1) for v, o in zip(g.bounds, (minx, miny, minx, miny))],
        })

    records_js = {}
    for n in all_nos:
        r = rec[n]
        e = estimated.get(n)
        g = groups.get(n, [])
        records_js[n] = {
            "s": r["status"], "f": [r["in_a"], r["in_c"], r["in_e"]], "k": [r["n_a"], r["n_c"], r["n_e"]],
            "a": r["active"], "c": r["closed"], "e": r["emilkat"],
            "h": hissa_table(r),
            "map": sorted(set(on_map.get(n, []))),
            "est": [round(e[0].x - minx, 1), round(e[0].y - miny, 1), e[1], e[2]] if e else None,
            "g": merge_groups(g),
        }

    # background raster of the original sheet, clipped to the village
    clip = fitz.Rect(minx, miny, maxx, maxy)
    zoom = 2.0
    pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), clip=clip)
    bg = base64.b64encode(pix.tobytes("jpeg", jpg_quality=72)).decode()
    print(f"background: {pix.width}x{pix.height}, {len(bg) / 1e6:.1f} MB b64")

    data = {
        "w": maxx - minx, "h": maxy - miny,
        "outline": svg_path(ch),
        "parcels": feats_js,
        "records": records_js,
        "notOnMap": not_on_map,
        "extra": extra,
        "statusOrder": STATUS_ORDER,
        "summary": [[a, b] for a, b in summary if a],
        "sv": sv,
        "ocr": [[round(d[0] - minx, 1), round(d[1] - miny, 1), round(d[2] - minx, 1), round(d[3] - miny, 1), d[4], d[5], d[6]] for d in ocr_dets],
        "unplaced": unplaced,
    }
    # WGS84 affine + provenance for the optional Google Maps basemap overlay.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import georef
    data["geo"] = georef.metadata(round(data["w"]), round(data["h"]))
    tpl = (Path(__file__).parent / "template.html").read_text(encoding="utf-8")
    html = tpl.replace("/*__DATA__*/null", json.dumps(data, ensure_ascii=False, separators=(",", ":"))) \
              .replace("__BG__", bg)
    (OUT / "chekhla_map.html").write_text(html, encoding="utf-8")
    (ROOT / "docs").mkdir(exist_ok=True)
    (ROOT / "docs" / "index.html").write_text(html, encoding="utf-8")  # GitHub Pages site

    # GeoJSON (PDF point coordinates, y down — not georeferenced)
    gj = {"type": "FeatureCollection", "name": "chekhla_parcels",
          "crs_note": "PDF page coordinates of CHEKHLA.pdf (points, origin top-left of visible sheet, y down). Not georeferenced.",
          "features": [{"type": "Feature", "properties": {"label": p["label"], "survey_nos": p["mains"], "status": p["status"],
                                                           "ocr_reading": (ocr_of(p) or [None])[0], "ocr_confidence": (ocr_of(p) or [None, None])[1],
                                                           "ocr_check": (ocr_of(p) or [None, None, None])[2],
                                                           "split_from_shared_face": p["split"]},
                        "geometry": shapely.geometry.mapping(p["geom"])} for p in parcels]
                       + [{"type": "Feature", "properties": {"label": str(n), "survey_nos": [n], "status": rec[n]["status"], "estimated_position": True,
                                                             "interpolated_between": [lo, hi]},
                           "geometry": shapely.geometry.mapping(pt)} for n, (pt, lo, hi) in estimated.items()]
                       + [{"type": "Feature", "properties": {"label": "CHEKHLA village boundary"}, "geometry": shapely.geometry.mapping(ch)}]}
    (OUT / "chekhla_parcels.geojson").write_text(json.dumps(gj), encoding="utf-8")

    # Index workbook
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Map index"
    ws.append(["Main Survey No", "Status (workbook)", "In active 7/12?", "In closed list?", "In e-Milkat (NA)?",
               "Map position", "Map labels", "# map parcels",
               "Active 7/12 entries", "Closed entries", "e-Milkat NA entries", "# active", "# closed", "# e-Milkat",
               "Hissa entries (English)", "Part of NA amalgamation", "OCR reading(s)", "OCR check", "Map X (pt)", "Map Y (pt)"])
    cnt = collections.Counter(m for p in parcels for m in p["mains"])
    ocr_by_no = collections.defaultdict(list)
    for p in parcels:
        o = ocr_of(p)
        if o:
            for m in p["mains"]:
                ocr_by_no[m].append(o)
    first_pt = {}
    for p in parcels:
        for m in p["mains"]:
            first_pt.setdefault(m, p["pt"] or p["geom"].representative_point())
    for n in all_nos:
        r = rec[n]
        pt = first_pt.get(n)
        pos = "On sheet"
        if pt is None and n in estimated:
            pt = estimated[n][0]
            pos = f"Estimated (between {estimated[n][1]} and {estimated[n][2]})" if estimated[n][1] != estimated[n][2] else f"Estimated (beside {estimated[n][1]})"
        elif pt is None:
            pos = "Not placed"
        ws.append([n, r["status"], r["in_a"], r["in_c"], r["in_e"], pos, ", ".join(sorted(set(on_map.get(n, [])))), cnt.get(n, 0),
                   r["active"], r["closed"], r["emilkat"], r["n_a"], r["n_c"], r["n_e"],
                   ", ".join(h[1] for h in hissa_table(r)),
                   "; ".join(f"{it['x']} (listed under {', '.join(map(str, it['o']))})" for it in merge_groups(groups.get(n, []))),
                   ", ".join(f"{o[0]} ({o[1]:.0%})" for o in ocr_by_no.get(n, []) if o[0]),
                   ", ".join(sorted({o[2] for o in ocr_by_no.get(n, [])})),
                   round(pt.x, 1) if pt else None, round(pt.y, 1) if pt else None])
    ws2 = wb.create_sheet("Missing list vs map")
    ws2.append(["Survey No (in no 7/12 / closed / e-Milkat list)", "Found on map?", "Map labels"])
    for n in all_nos:
        if rec[n]["status"].startswith("Missing"):
            ws2.append([n, "Yes" if n in on_map else "No", ", ".join(sorted(set(on_map.get(n, []))))])
    ws3 = wb.create_sheet("Not on map")
    ws3.append(["Survey No in workbook but no label on map", "Status"])
    for n in not_on_map:
        ws3.append([n, rec[n]["status"]])
    ws4 = wb.create_sheet("Status x map")
    ws4.append(["Status", "Survey nos", "Found on map", "Not on map"])
    for s in STATUS_ORDER:
        ns = [n for n in all_nos if rec[n]["status"] == s]
        ws4.append([s, len(ns), sum(1 for n in ns if n in on_map), sum(1 for n in ns if n not in on_map)])
    for w_ in wb.worksheets:
        for col in w_.columns:
            w_.column_dimensions[col[0].column_letter].width = min(60, max(10, max(len(str(c.value or "")) for c in col) + 2))
        w_.freeze_panes = "A2"
    wb.save(OUT / "Chekhla_Map_Index.xlsx")
    print("done ->", OUT)


if __name__ == "__main__":
    sys.exit(main())
