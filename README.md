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

Shapes are relative (the sheet is not georeferenced) and estimated positions are approximate.

## Files
| Path | Contents |
|---|---|
| `docs/index.html` | The website (self-contained, works offline too) |
| `output/chekhla_parcels.geojson` | Parcel polygons + estimated points (PDF coordinates) |
| `output/Chekhla_Map_Index.xlsx` | Every survey number with all fields, map position and OCR check |
| `output/ocr_labels.json` | Raw OCR readings of the sheet |
| `build/` | Scripts that generate everything |

## Rebuild
The source `CHEKHLA.pdf` and `Chekhla_SurveyNo_Reconciliation_Master.xlsx` are not in this repo.
Put them in the repo root, then:

```
pip install pymupdf shapely openpyxl rapidocr_onnxruntime
python build/ocr_map.py      # optional, ~5 min: refreshes output/ocr_labels.json
python build/build_map.py    # writes docs/index.html and output/*
```
