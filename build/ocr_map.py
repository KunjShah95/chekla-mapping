"""
OCR the whole Chekhla area of CHEKHLA.pdf (rendered image, not the text layer).

Output: output/ocr_labels.json  -> [{"t": text, "c": confidence, "b": [x0,y0,x1,y1] in PDF points}, ...]
Run:    python build/ocr_map.py      (needs rapidocr_onnxruntime, ~10-15 min on CPU)
"""
import json
import sys
import time
from pathlib import Path

import fitz
import numpy as np
from rapidocr_onnxruntime import RapidOCR

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "output"
OUT.mkdir(exist_ok=True)

Z = 4            # render scale: 7pt labels -> ~28px tall
TILE = 1200      # px
OVER = 140       # px overlap so labels on tile edges are read whole
AREA = fitz.Rect(0, 0, 2383, 1840)  # whole visible sheet; filtered to the village later


def main():
    page = fitz.open(ROOT / "CHEKHLA.pdf")[0]
    eng = RapidOCR()
    step = (TILE - OVER) / Z
    size = TILE / Z
    tiles = [(x, y) for y in np.arange(AREA.y0, AREA.y1, step) for x in np.arange(AREA.x0, AREA.x1, step)]
    out, t0 = [], time.time()
    for k, (x, y) in enumerate(tiles):
        clip = fitz.Rect(x, y, min(x + size, AREA.x1), min(y + size, AREA.y1))
        pix = page.get_pixmap(matrix=fitz.Matrix(Z, Z), clip=clip)
        img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.h, pix.w, pix.n)[:, :, :3].copy()
        res, _ = eng(img)
        for box, txt, conf in res or []:
            xs = [pt[0] for pt in box]
            ys = [pt[1] for pt in box]
            out.append({"t": txt, "c": round(float(conf), 3),
                        "b": [round(clip.x0 + min(xs) / Z, 1), round(clip.y0 + min(ys) / Z, 1),
                              round(clip.x0 + max(xs) / Z, 1), round(clip.y0 + max(ys) / Z, 1)]})
        el = time.time() - t0
        print(f"tile {k + 1}/{len(tiles)}  detections {len(out)}  {el:.0f}s  eta {el / (k + 1) * (len(tiles) - k - 1):.0f}s", flush=True)
    (OUT / "ocr_labels.json").write_text(json.dumps(out), encoding="utf-8")
    print("saved", len(out))


if __name__ == "__main__":
    sys.exit(main())
