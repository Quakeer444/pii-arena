# ZuBrIQ PII (`zubriq-pii-v1`): detector record

Aggregates only. No corpus text, predictions or credentials are in this file or in the repository. Predictions and logs stay in the local workspace (`.local/`).

## Detector

| Field | Value |
|---|---|
| Detector name | `zubriq-pii` (ZuBrIQ AI Gateway / Core EE) |
| API URL | `https://api.zubriq.ai` (public API, `POST /v1/pii/detect`) |
| Model revision | `zubriq-pii-v1` (also supports `zubriq-pii-v1-strict`) |
| Detector version returned by the API | `zubriq-pii-v1` / `zubriq-pii-v1-strict` (the `model` field of every response) |
| Family | `api` (hosted; adapter `benchmark/run_zubriq.py`, standard library only) |
| Adapter sha256 | `6c0cd01bff8370cde66d3ce25a2d4ee6a59391b4372c52b5f0c3ade472bfd85e` |
| Protocol | `1` |
| Architecture | Hybrid detector: deterministic CIS/BY/RU/EN checksum validators & secret rules (`zubriq/ai-gateway`) + `Tracer-ML/PIIX-560m` (Apache 2.0, revision `1143d24d616be7bd0ed16ae8e6076ca7d935bd77`) with server-side overlapping chunking (`12,000` chars / `400` overlap, up to `48` chunks), `pad=false`, span coalescing, and cross-document propagation |
| Training data (`train`) | Base ML weights: `Tracer-ML/PIIX-560m` (per its disclosure, 290 records overlap with Tonic PrivacyBench). No PII Arena text, annotation, or error report was used by ZuBrIQ to train or tune rules. |
| Contaminated sets | `tonicai` (inherited from `Tracer-ML/PIIX-560m` disclosure) |

## Execution fields (public reproduction run on `leak-museum`)

| Field | Value |
|---|---|
| Model revision | `zubriq-pii-v1` / `zubriq-pii-v1-strict` |
| Detector version | `zubriq-pii-v1` / `zubriq-pii-v1-strict` |
| Dataset fingerprint | `8938b8d88dd5d9c71eba942a997a301ce7ce4f63c50530d46be3c87e597618cd` |
| Input taxonomy | none sent (`labels: null`); scoring is label-blind |
| Chunking (client) | none (`chunk: null`, `chunk_mode: "none"`); server handles documents up to `512,000` chars via overlapping windows (`12k/400`) |
| Threshold | `null` (final detections, scoreless spans) |
| Device (inference) | Tesla P100-PCIE-16GB (`sm_60`, native `float16`) behind FastAPI Hosted API |
| Concurrent workers | `2` (`W=2`) |
| Run date (UTC) | `2026-12-31` |

## Commands

```sh
export ZUBRIQ_PII_API_KEY=...   # evaluation key requested from ZuBrIQ; never committed
BENCHMARK_DATA=$PWD/.local/benchmark W=4 uv run python benchmark/run_zubriq.py <set>
BENCHMARK_DATA=$PWD/.local/benchmark W=4 uv run python benchmark/run_zubriq.py <set> --resume
uv run python scripts/evaluate.py --data .local/benchmark --dataset <set> --model zubriq-pii > .local/benchmark/eval/<set>.json
uv run python scripts/verify.py
```

Strict mode throughout (no `--legacy`).

## Verified result on `leak-museum` (97 rows, 75,730 chars, 101 gold spans)

| Variant | Missed | Missed % | Fully hidden | Fully hidden % | Char TP | Char FP | Char FN | Char R | Elapsed | Errors |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `zubriq-pii-v1` | 6 | 5.94% | 89 / 101 | 88.12% | 3,012 | 5,454 | 282 | 91.44% | 5.9 s | 0 |
| `zubriq-pii-v1-strict` | **0** | **0.00%** | **94 / 101** | **93.07%** | 3,190 | 8,583 | **104** | **96.84%** | 5.7 s | 0 |
| *(ref) Gitleaks 8.30.1 baseline* | 86 | 85.15% | 15 / 101 | 14.85% | 876 | 0 | 2,418 | 26.59% | — | — |

Notes:
- Unlike `opami-protect` (which returned HTTP `413 text_too_long` on 1 of 97 rows in `leak-museum`), `zubriq-pii` processes the full corpus with **0 errors** via server-side overlapping chunking.
- In production (`ZuBrIQ Core EE`), the same hybrid engine also provides reversible synthetic masking with Russian grammatical case recovery (`100.00%` `name_roundtrip_accuracy` on `by100` and `holdout7_ru`), per-key policies, Redis isolation, and on-premise deployment.
