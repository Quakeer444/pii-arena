# Opami Protect (protect-v2): detector record

Measured through the public API from 2027-01-02T14:08:12Z to 2027-01-02T15:54:41Z (UTC).

Aggregates only: no corpus text, predictions or credentials are in this file or in the repository.

## Detector

One model, three settings. Each setting has its own detector name and its own prediction files.

| Detector name | Setting | Meaning |
|---|---|---|
| `opami-protect-v2` | `everyday` | the default |
| `opami-protect-v2-precise` | `precise` | masks less text that is not private, and leaves more private text visible |
| `opami-protect-v2-cautious` | `cautious` | masks more, and leaves less private text visible |

| Field | Value |
|---|---|
| API URL | `https://api-protect.opami.ai` (public API, `POST /v1/detect`) |
| Model revision | `protect-v2` |
| Detector version returned by the API | protect-v2 (the `model` field of the responses) |
| Family | `api` (hosted, no downloadable weights; adapter `benchmark/run_opami.py`, standard library only) |
| Adapter sha256 | `5e5c82972009ce71dffc6dc4cacc9240cca42627d49af5f5965390642b3138f8` |
| Protocol | `1` |
| Training data (`train`) | Opami Protect v2 was trained on our own text datasets in 98 languages and on the training split of one public dataset, AI4Privacy OpenPII-1.5M. We did not train it on OpamiBench, PII Arena, REDACT or Tonic. We also compared every training text with the texts of these four benchmarks, by passages of 12 words, and found none of the benchmark texts in the training data. Very short texts cannot be compared this way, and neither can one of the 41 PII Arena datasets, which only its maintainer has. PII Arena results were used during development to choose between versions and settings of protect-v2; no text from the PII Arena datasets was chosen for training. |
| Proposed `contaminated` value | `[]` |

## Training data and PII Arena

Opami Protect v2 was trained on our own text datasets in 98 languages and on the training split of one public dataset, AI4Privacy OpenPII-1.5M. We did not train it on OpamiBench, PII Arena, REDACT or Tonic. We also compared every training text with the texts of these four benchmarks, by passages of 12 words, and found none of the benchmark texts in the training data. Very short texts cannot be compared this way, and neither can one of the 41 PII Arena datasets, which only its maintainer has.

PII Arena results were used during development to choose between versions and settings of protect-v2; no text from the PII Arena datasets was chosen for training.

## Input taxonomy: the types are limited per dataset

For each dataset the detector is asked only for those of its types that match the labels of that dataset. The [methodology](../methodology.md) does the same for zero-shot detectors, which receive the taxonomy of each dataset. `protect-v1` was measured without such a limit, so its extra masking cannot be compared one to one.

The lists are in [`benchmark/opami_v2_types.json`](../../benchmark/opami_v2_types.json), one line per dataset. They were made as follows:

1. The published `groups` of each dataset put every label into a group such as `PERSON` or `SECRET`. Each group stands for a fixed list of our types.
2. For every label of the dataset, our own type for that label is added, so that a label filed under another group is not lost.
3. Labels for dates and times bring in our date and time types.
4. Eleven datasets keep the lists that our own benchmark already used. `nym-ru` takes the list of `nym-multi`. `redact-ru` takes the list of `redact-multi` and our types for job title, team and employment status.
5. `secrets-rules`: the repository gives it one label, `SECRET`, with the same label list and the same group as `secrets-issues` (`benchmark/bench.py`, `datasets/catalog.json`). It gets the same eight types as the other sets with that one label: `authentication.API_key`, `authentication.OTP`, `authentication.credential`, `authentication.password`, `authentication.password_hash`, `authentication.private_key`, `authentication.token`, `authentication.username`.
6. A type that is a narrower form of another one is asked for wherever that other type is, for example `insurance.policy` with the general identifier type.

The match is by group, so a list can hold types that the dataset does not label. The adapter sends the setting in `setting` and all other types of the file (184 types in total) in `exclude`. The type `unknown` marks a place that the API hides in its masked text without naming a type. The adapter never excludes the type `unknown` and keeps it. A single space, comma, semicolon or full stop between two details also comes back as `unknown`. It counts as masked here, although our labelled text can show it. Any other returned type that is not on the list is dropped.

## Execution fields

| Field | Value |
|---|---|
| Model revision, detector version | `protect-v2`, protect-v2 |
| Dataset fingerprint | `bench_sha256` per dataset, in the [CSV](opami-protect-v2.csv); each equals the catalog value |
| Input taxonomy | the types of the dataset, see above; written to the metadata as `labels`, together with `excluded` and the sha256 of the types file |
| Output | merged mask intervals without type and without score |
| Chunking | none for rows up to 20,000 characters, the most the API takes in one request. A longer row is sent in pieces of 20,000 characters that overlap by 1,000. In the 40 datasets this is one row of `leak-museum`, sent in two pieces |
| Normalisation | none |
| Threshold | `null`: every returned detection counts. `evaluate.py` reports its own threshold 0.5, which does not apply to spans without a score |
| Device | remote API (hosted); `gpu: null` |
| Processor (client) | Apple M1 Pro |
| Thread count | `null` (not controlled by the client) |
| Concurrent workers | 4 |
| Run dates (UTC) | 2027-01-02T14:08:12Z to 2027-01-02T15:54:41Z |

## Commands

```sh
export OPAMI_API_KEY=...   # never committed
export OPAMI_MODEL=protect-v2 BENCHMARK_DATA=$PWD/.local/benchmark W=4
uv run python benchmark/run_opami.py <set> --setting everyday
uv run python benchmark/run_opami.py <set> --setting precise
uv run python benchmark/run_opami.py <set> --setting cautious
uv run python benchmark/run_opami.py <set> --setting everyday --resume   # sends only rows with err again
uv run python scripts/evaluate.py --data .local/benchmark --dataset <set> --model opami-protect-v2
uv run python scripts/evaluate.py --data .local/benchmark --dataset <set> --model opami-protect-v2-precise
uv run python scripts/evaluate.py --data .local/benchmark --dataset <set> --model opami-protect-v2-cautious
uv run python scripts/verify.py
```

Strict mode throughout (no `--legacy`, `ALLOW_ERR` and `ALLOW_STALE` unset).

## Coverage

All 41 catalog sets. We ran 40 of them: 40,147 rows and 226,720 gold spans per setting. The 41st is `secrets-rules`, which we could not rebuild from its permitted sources. We ask the maintainer to run it in the three settings, as for `protect-v1`.

## Speed

Every response of the API has a field `model_ms`: the run time of the model with its rules, without queue and network. The adapter saves it for every row as `model_ms`, next to `ms`, the time of the whole request. The metadata holds the median and the 95th percentile (`model_ms_p50`, `model_ms_p95`). For a row sent in pieces the times are added up.

| Setting | Model time per row, median | 95th percentile |
|---|---:|---:|
| everyday | 5 ms | 23 ms |
| precise | 5 ms | 23 ms |
| cautious | 6 ms | 24 ms |

Measured on 40,147 rows from 40 datasets per setting. This is the time for one row, reported by the provider; for the row sent in two pieces it is the sum of both requests. It is not a throughput figure and cannot be compared with the characters per second in [Speed](../../results/speed.md).

## Results

Fully hidden: gold spans whose every character is covered. Missed: gold spans that no predicted span touches. Extra masking: share of the characters masked in rows without annotations. Percentages are computed from summed counts.

| Datasets | Setting | Sets | Fully hidden ↑ | Missed ↓ | Extra masking ↓ | Char P ↑ | Char R ↑ | Char F1 ↑ |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| All 40 | everyday | 40 | 93.90% | 3.18% (7,210) | 3.16% | 76.47 | 95.88 | 0.851 |
| All 40 | precise | 40 | 93.00% | 3.88% (8,787) | 2.81% | 81.12 | 95.16 | 0.876 |
| All 40 | cautious | 40 | 96.98% | 2.01% (4,551) | 4.14% | 71.98 | 97.34 | 0.828 |

### Pooled per cut

| Cut | Setting | Sets | Fully hidden ↑ | Missed ↓ | Extra masking ↓ | Char P ↑ | Char R ↑ | Char F1 ↑ |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| ru x pii | everyday | 18 | 93.28% | 3.12% (4,235) | 1.64% | 86.62 | 96.67 | 0.914 |
| ru x pii | precise | 18 | 92.32% | 3.79% (5,153) | 1.42% | 90.30 | 95.98 | 0.931 |
| ru x pii | cautious | 18 | 97.39% | 1.80% (2,443) | 2.26% | 82.77 | 97.97 | 0.897 |
| ru x secrets | everyday | 1 | 98.45% | 0.34% (2) | 2.03% | 82.83 | 99.04 | 0.902 |
| ru x secrets | precise | 1 | 97.93% | 0.86% (5) | 1.68% | 86.01 | 98.92 | 0.920 |
| ru x secrets | cautious | 1 | 99.83% | 0.00% (0) | 3.00% | 75.85 | 99.96 | 0.863 |
| en x pii | everyday | 8 | 95.86% | 2.98% (1,015) | 5.66% | 75.76 | 96.10 | 0.847 |
| en x pii | precise | 8 | 94.97% | 3.80% (1,294) | 4.61% | 81.44 | 95.22 | 0.878 |
| en x pii | cautious | 8 | 97.25% | 1.90% (646) | 7.69% | 70.81 | 97.52 | 0.820 |
| en x secrets | everyday | 8 | 89.79% | 3.78% (106) | 3.46% | 53.99 | 92.39 | 0.682 |
| en x secrets | precise | 8 | 88.97% | 4.53% (127) | 3.20% | 55.55 | 91.75 | 0.692 |
| en x secrets | cautious | 8 | 92.72% | 2.14% (60) | 4.43% | 48.13 | 96.09 | 0.641 |
| multi x pii | everyday | 5 | 94.40% | 3.47% (1,852) | 3.10% | 61.14 | 94.21 | 0.742 |
| multi x pii | precise | 5 | 93.61% | 4.13% (2,208) | 1.77% | 67.93 | 93.41 | 0.787 |
| multi x pii | cautious | 5 | 95.96% | 2.62% (1,402) | 3.41% | 57.17 | 95.47 | 0.715 |

### Per dataset

Fully hidden in percent, missed as a count. "Types" is the number of types asked for. Exact counts, fingerprints and character counts are in the [CSV](opami-protect-v2.csv).

| Set | Lang | Kind | Types | Gold spans | Hidden, everyday | Hidden, precise | Hidden, cautious | Missed, everyday | Missed, precise | Missed, cautious |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `alexen2` | ru | pii | 22 | 1261 | 28.95 | 28.95 | 99.60 | 5 | 5 | 1 |
| `alrosait` | ru | pii | 25 | 1862 | 96.24 | 95.81 | 99.73 | 0 | 0 | 0 |
| `ameau01` | en | pii | 49 | 2242 | 98.62 | 97.95 | 99.20 | 28 | 43 | 17 |
| `arthur-passwords` | en | secrets | 8 | 280 | 97.14 | 95.71 | 98.57 | 8 | 12 | 4 |
| `corrupt-hivetrace` | ru | pii | 73 | 1667 | 96.76 | 96.10 | 99.10 | 16 | 26 | 7 |
| `corrupt-redmadrobot` | ru | pii | 76 | 5531 | 94.63 | 91.95 | 98.34 | 121 | 220 | 61 |
| `corrupt-secrets-issues` | en | secrets | 8 | 288 | 65.62 | 64.58 | 70.49 | 30 | 32 | 16 |
| `creddata` | en | secrets | 19 | 776 | 95.23 | 94.72 | 98.07 | 13 | 18 | 11 |
| `dialogpii-en` | en | pii | 86 | 3087 | 88.47 | 87.17 | 92.03 | 223 | 257 | 161 |
| `dialogpii-multi` | multi | pii | 86 | 10345 | 86.61 | 84.87 | 91.01 | 930 | 1074 | 681 |
| `factrueval` | ru | pii | 36 | 7966 | 92.13 | 91.06 | 96.28 | 591 | 666 | 269 |
| `gretel-multi` | multi | pii | 108 | 4484 | 86.33 | 85.64 | 87.27 | 531 | 555 | 504 |
| `hivetrace` | ru | pii | 73 | 1667 | 98.38 | 97.90 | 99.76 | 10 | 18 | 2 |
| `jayguard` | ru | pii | 25 | 1195 | 82.01 | 81.76 | 89.12 | 88 | 89 | 87 |
| `kiji-en` | en | pii | 108 | 7623 | 99.82 | 99.78 | 99.83 | 13 | 16 | 12 |
| `kiji-multi` | multi | pii | 108 | 7565 | 99.46 | 99.38 | 99.60 | 36 | 42 | 27 |
| `leak-museum` | en | secrets | 8 | 101 | 81.19 | 78.22 | 86.14 | 15 | 19 | 13 |
| `leaky-repo` | en | secrets | 8 | 95 | 86.32 | 81.05 | 96.84 | 7 | 10 | 1 |
| `multiconer-ru` | ru | pii | 36 | 1208 | 68.13 | 63.74 | 80.30 | 256 | 288 | 157 |
| `nemotron-pii` | en | pii | 108 | 9391 | 98.85 | 98.79 | 99.00 | 47 | 62 | 40 |
| `nerel` | ru | pii | 36 | 24369 | 86.27 | 84.28 | 91.39 | 2851 | 3245 | 1693 |
| `nym-en` | en | pii | 110 | 3584 | 99.50 | 97.66 | 99.89 | 9 | 71 | 0 |
| `nym-multi` | multi | pii | 110 | 8169 | 99.22 | 97.66 | 99.78 | 36 | 149 | 6 |
| `nym-ru` | ru | pii | 110 | 9497 | 99.54 | 98.14 | 99.96 | 18 | 148 | 0 |
| `privy` | en | pii | 101 | 1899 | 97.74 | 94.47 | 99.47 | 27 | 83 | 10 |
| `redact-multi` | multi | pii | 134 | 22864 | 96.11 | 95.78 | 97.34 | 319 | 388 | 184 |
| `redact-ru` | ru | pii | 137 | 9230 | 94.69 | 94.37 | 96.68 | 83 | 105 | 43 |
| `redmadrobot` | ru | pii | 76 | 5516 | 96.74 | 95.03 | 98.46 | 100 | 166 | 61 |
| `rubai-ru` | ru | pii | 65 | 3458 | 35.83 | 35.05 | 97.11 | 17 | 20 | 8 |
| `russian-pii-66k` | ru | pii | 86 | 4805 | 99.77 | 99.69 | 99.96 | 1 | 2 | 0 |
| `scanpatch` | ru | pii | 93 | 8708 | 97.32 | 95.91 | 98.25 | 73 | 151 | 51 |
| `secrets-issues` | en | secrets | 8 | 288 | 67.01 | 65.97 | 71.53 | 24 | 26 | 14 |
| `secrets-rules` | en | secrets | 8 | 746 | by the maintainer | by the maintainer | by the maintainer | by the maintainer | by the maintainer | by the maintainer |
| `synth-env-configs` | en | secrets | 8 | 392 | 100.00 | 100.00 | 100.00 | 0 | 0 | 0 |
| `synth-jira-comments` | ru | pii | 48 | 2705 | 100.00 | 100.00 | 100.00 | 0 | 0 | 0 |
| `synth-ru-tickets` | ru | pii | 67 | 32099 | 99.89 | 99.64 | 99.97 | 5 | 4 | 3 |
| `synth-secrets-en` | en | secrets | 8 | 581 | 97.42 | 97.25 | 99.83 | 9 | 10 | 1 |
| `synth-secrets-ru` | ru | secrets | 8 | 581 | 98.45 | 97.93 | 99.83 | 2 | 5 | 0 |
| `synth-wiki-tables` | ru | pii | 53 | 13094 | 99.98 | 99.94 | 100.00 | 0 | 0 | 0 |
| `tab-echr` | en | pii | 71 | 3830 | 81.49 | 79.01 | 88.20 | 546 | 625 | 314 |
| `tonicai` | en | pii | 41 | 2417 | 94.58 | 93.88 | 95.86 | 122 | 137 | 92 |

## Proposed models.toml entries

Not committed: `scripts/verify.py` pins the published entries, and result releases are reviewed separately. The three proposed blocks are in the pull request description.
