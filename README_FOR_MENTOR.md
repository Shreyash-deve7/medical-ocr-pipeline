# MedVault OCR — Docker Image

CPU-only OCR service for printed medical lab reports. PaddleOCR 3.x behind a
FastAPI API. No GPU, no internet, no build step required.

- **Image:** `medvault-ocr:1.0`
- **Archive:** `medvault-ocr-1.0.tar.gz` — 586 MB (2.57 GB once loaded)
- **Platform:** `linux/arm64` — built natively for Apple Silicon

---

## 1. Load

```bash
gunzip -c medvault-ocr-1.0.tar.gz | docker load
```

Confirm:

```bash
docker images medvault-ocr:1.0
# medvault-ocr   1.0   2.57GB
```

## 2. Run

```bash
docker run --rm -p 3000:3000 --name medvault-ocr medvault-ocr:1.0
```

Startup takes about 5 seconds — the OCR model is loaded once, before the server
accepts requests. It is ready when the log shows:

```
[startup] OCR warmup complete: {'paddle': True}
INFO:     Application startup complete.
INFO:     Uvicorn running on http://0.0.0.0:3000
```

To run detached: `docker run -d -p 3000:3000 --name medvault-ocr medvault-ocr:1.0`,
then `docker logs -f medvault-ocr`. Stop with `docker stop medvault-ocr`.

---

## 3. Endpoints

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/api/ocr` | Extract text from an image or PDF |
| `GET`  | `/api/ocr/status` | Which engines exist and which are loaded |
| `POST` | `/api/pipeline/run` | Full pipeline: OCR → lab values → diagnosis |
| `GET`  | `/docs` | Swagger UI — try any endpoint from the browser |

### POST `/api/ocr`

Multipart upload.

| Field | Type | Required | Notes |
|---|---|---|---|
| `file` | file | yes | `.jpg` `.jpeg` `.png` `.bmp` `.tif` `.tiff` `.webp` `.pdf` |
| `engine` | query string | no | Defaults to `paddle`, the only engine in this image |

Returns `filename`, `engine`, `text`, `confidence`, `line_count`,
`ocr_seconds`, `total_seconds`, and `lines[]` — one entry per detected line with
its own confidence and four-point bounding box.

Errors: `400` unsupported extension or empty file · `500` OCR failure, carrying
the real reason. The endpoint never returns an empty success to mask a failure.

### GET `/api/ocr/status`

No parameters. Reports the default engine, the registered engines, and whether
each is loaded in memory.

### POST `/api/pipeline/run`

Multipart upload.

| Field | Type | Required | Notes |
|---|---|---|---|
| `file` | file | yes | Same formats as above |
| `doc_type` | string | **yes** | `printed`, `table`, `tabular`, or `handwritten` |
| `evaluate` | bool | no | Merge evaluation metrics — default `false` |
| `summary` | bool | no | Attach a doctor-facing summary — default `false` |

`doc_type` is required by design. The pipeline does not auto-detect document
type — the caller states it, so the routing decision is always explicit and
auditable.

Errors: `400` missing `doc_type` or file · `422` unrecognised `doc_type` ·
`500` pipeline failure with the real reason.

---

## 4. Try it

```bash
curl -X POST -F "file=@report.png" http://localhost:3000/api/ocr
```

Full pipeline:

```bash
curl -X POST \
     -F "file=@report.png" \
     -F "doc_type=printed" \
     http://localhost:3000/api/pipeline/run
```

---

## 5. Sample responses

All captured from a real run of this image against a printed lab report.

### GET `/api/ocr/status`

```json
{"default_engine":"paddle","available":["paddle"],"loaded":{"paddle":true}}
```

### POST `/api/ocr`

`lines[]` is trimmed to the first 2 of 5 entries here for readability;
everything else is verbatim.

```json
{
  "filename": "printed_1.png",
  "engine": "paddle",
  "text": "Alanine Aminotransferase 78 U/L\nAspartate Aminotransferase 65 U/L\nAlkaline Phosphatase 120 U/L\nAlbumin 3.2 g/dL\nTotal Bilirubin 1.5 mg/dL",
  "confidence": 0.9959,
  "line_count": 5,
  "ocr_seconds": 3.525,
  "total_seconds": 3.529,
  "lines": [
    {
      "text": "Alanine Aminotransferase 78 U/L",
      "confidence": 0.9991,
      "bbox": [[48, 60], [549, 59], [549, 93], [48, 94]]
    },
    {
      "text": "Aspartate Aminotransferase 65 U/L",
      "confidence": 1.0,
      "bbox": [[47, 150], [580, 149], [580, 186], [47, 187]]
    }
  ]
}
```

### POST `/api/pipeline/run`

Trimmed to two of five `lab_results` and one of two `clinical_patterns`.

```json
{
  "classification": {"class": "PRINTED_TEXT", "confidence": 1.0, "fallback_triggered": false},
  "ocr": {
    "raw_output": "Alanine Aminotransferase 78 U/L\nAspartate Aminotransferase 65 U/L\n...",
    "engine": "PaddleOCRProviderWrapper"
  },
  "lab_report": {
    "lab_results": [
      {
        "test_name": "alt",
        "value": 78.0,
        "unit": "unitless",
        "reference_range": {"low": 7.0, "high": 56.0, "unit": "U/L"},
        "flag": "HIGH",
        "clinical_significance": null
      },
      {
        "test_name": "albumin",
        "value": 3.2,
        "unit": "unitless",
        "reference_range": {"low": 3.5, "high": 5.0, "unit": "g/dL"},
        "flag": "LOW",
        "clinical_significance": null
      }
    ]
  },
  "diagnosis": {
    "clinical_patterns": [
      {
        "pattern": "Hepatocellular injury pattern",
        "supporting_tests": ["alt", "sgpt", "ast", "sgot"],
        "description": "Predominant elevation of ALT and/or AST (transaminases) relative to ALP/GGT, suggesting hepatocyte necrosis or inflammation (e.g. viral hepatitis, drug-induced liver injury, steatohepatitis)."
      }
    ],
    "urgent_flags": [],
    "summary_for_doctor": "3 abnormal liver-function value(s) identified. consistent with Hepatocellular injury pattern, Synthetic dysfunction. 1 further value(s) could not be evaluated and were excluded from this assessment."
  }
}
```

### Error responses

```json
// POST /api/pipeline/run without doc_type          → 400
{"detail":"doc_type is required (auto-classification is intentionally disabled). Valid values: printed, table, tabular, handwritten"}

// POST /api/pipeline/run with doc_type=xyz         → 422
{"detail":"Invalid doc_type 'xyz'. Valid values: printed, table, tabular, handwritten"}

// POST /api/ocr with a .txt file                   → 400
{"detail":"Unsupported file type .txt. Allowed: .bmp, .jpeg, .jpg, .pdf, .png, .tif, .tiff, .webp"}
```

---

## 6. Notes

**CPU only.** Timings measured on an Apple Silicon Mac inside this container:

| Input | Time |
|---|---|
| Small crop, 5 lines (600×800) | ~3.5 s |
| Full A4 page at 300 dpi, 91 lines (2480×3508) | ~22 s |

Expect roughly 15–25 seconds for a normal full-page scan. Inputs whose longest
edge exceeds 2000 px are downscaled for inference — the uploaded file itself is
never modified. Override with `-e OCR_MAX_SIDE=3000` if accuracy on dense scans
matters more than speed.

**No internet needed.** The detection and recognition models are baked into the
image at build time. Verified by running the container with `--network none`:
warmup completed and OCR returned identical output.

**The model loads once, at startup.** Warmup happens before the server accepts
traffic, so no request pays the load cost and the model is never reloaded
between requests. This is why the first request is as fast as the hundredth.

**`handwritten` is not usable in this image.** The value is accepted by the API
and routes to Qwen2.5-VL, which needs a CUDA GPU and is deliberately excluded
here — including it would have added roughly 5 GB of PyTorch that could never
run on CPU. Requests with `doc_type=handwritten` return `500` with that reason.
Use `printed`, `table`, or `tabular`. To enable handwriting, run the Qwen
service on a GPU host and point `QWEN_VL_SERVER_URL` at it.

**Table extraction is degraded.** PP-Structure ships only with PaddleOCR 2.x,
so on the 3.x engine here `doc_type=table` falls back to one recognised text
line per row rather than true cell structure. Text is extracted correctly;
column structure is not preserved.

**Configuration.** Override any of these with `-e`:

| Variable | Default | Purpose |
|---|---|---|
| `OCR_DEVICE` | `cpu` | Set to `gpu` on a CUDA host — no code change needed |
| `OCR_LANG` | `en` | Recognition language |
| `OCR_MAX_SIDE` | `2000` | Longest edge before downscaling |
| `OCR_ENGINE` | `paddle` | Default engine |

**State.** The container writes a SQLite database and an uploads directory
inside itself; both are discarded when the container is removed. Nothing is
written to the host unless a volume is mounted.
