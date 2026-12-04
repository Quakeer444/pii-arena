# Opami Protect (protect-v1): detector record

Aggregates only. No corpus text, predictions or credentials are in this file or in the repository. Predictions and logs stay in the local workspace (`.local/`).

## Detector

| Field | Value |
|---|---|
| Detector name | `opami-protect` (Opami Protect) |
| API URL | `https://api-protect.opami.ai` (public API, `POST /v1/detect`) |
| Model revision | `protect-v1` |
| Detector version returned by the API | `protect-v1` (the `model` field of every response) |
| Family | `api` (hosted; adapter `benchmark/run_opami.py`, standard library only) |
| Adapter sha256 | `23903ef35776d4633b933bcc4a9b61e62dc76669173b59f50b4bc02741e1426b` (from the run's prediction metadata) |
| Protocol | `1` |
| Training data (`train`) | Opami Protect was trained mostly on our own text datasets in 52 languages, plus the training splits of two public datasets: the Text Anonymization Benchmark (European Court of Human Rights cases, also machine-translated) and AI4Privacy OpenPII-1.5M. No other dataset on PII Arena was used for training. |
| Contaminated sets | `tab-echr` (same source as the Text Anonymization Benchmark training split; its test split was never trained on) |

## Execution fields

| Field | Value |
|---|---|
| Model revision | `protect-v1` |
| Detector version | `protect-v1` |
| Dataset fingerprint | `bench_sha256` per set, in the table below; each equals the catalog value and the value strict `evaluate.py` recomputed |
| Input taxonomy | none sent (`labels: null`); the API returns its own entity types, written as span labels. Scoring is label-blind |
| Chunking | none (`chunk: null`, `chunk_mode: "none"`); one request per row with the whole row text, no normalisation |
| Threshold | `null`: the API returns final detections, so spans are written without `score` and every returned detection counts. evaluate.py reports its own threshold 0.5, which does not apply to scoreless spans |
| Device | remote API (hosted); `gpu: null` |
| Processor (client) | `Apple M1 Pro` |
| Thread count | `null` (inference runs on the hosted service; not controlled by the client) |
| Concurrent workers | `4` (`W=4`; one request per worker, batch 1) for the full run of every set. 15 rows in 12 sets got HTTP 429 (rate limited) after 5 retries and were resent with `--resume` at `W=1`: `ameau01` (1), `corrupt-hivetrace` (1), `dialogpii-multi` (1), `hivetrace` (1), `nerel` (1), `privy` (1), `redact-ru` (3), `redmadrobot` (1), `rubai-ru` (1), `russian-pii-66k` (1), `secrets-issues` (2), `tonicai` (1). The metadata line of those prediction files therefore records the resume pass (`workers: 1`, `resumed_rows`, `sent_rows`) |
| Run dates (UTC) | 2026-12-03T20:35:45Z to 2026-12-03T22:56:16Z |

## Commands

```sh
export OPAMI_API_KEY=...   # an Opami Protect API key; never committed
BENCHMARK_DATA=$PWD/.local/benchmark W=4 uv run python benchmark/run_opami.py <set>
BENCHMARK_DATA=$PWD/.local/benchmark W=4 uv run python benchmark/run_opami.py <set> --resume   # resend rows with err only
uv run python scripts/evaluate.py --data .local/benchmark --dataset <set> --model opami-protect > .local/benchmark/eval/<set>.json
uv run python scripts/verify.py
```

Strict mode throughout (no `--legacy`, `ALLOW_ERR` and `ALLOW_STALE` unset).

## Coverage

39 of 41 catalog sets have a strict result. Not covered: `leak-museum` (1 of 97 rows returns http 413 text_too_long from the API; no chunking was applied, so strict evaluate.py fails for this set); `secrets-rules` (the set cannot be rebuilt locally from its permitted sources, so it was not imported or run).

## Per set

Missed counts gold spans that no predicted span overlaps; fully hidden counts gold spans whose every character is covered by predicted spans (both from evaluate.py). Char P, R and F1 are micro scores from evaluate.py's character counts. Rows marked trained-on-source are kept out of the pooled figures.

| Set | Lang | Kind | Missed | Gold spans | Missed % | Fully hidden | Char P | Char R | Char F1 | Dropped spans | bench_sha256 |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| `alexen2` | ru | pii | 1 | 1261 | 0.08 | 363 | 95.83 | 95.34 | 95.58 | 0 | `6327093544bff3010b4d15757c775081db2fd116a075c59cc8d106fb13480ee6` |
| `alrosait` | ru | pii | 0 | 1862 | 0.00 | 1494 | 71.98 | 97.63 | 82.87 | 0 | `9933acce56bcb3e2e620dc8eac3c92f53759109f96004a9a775687416478a47e` |
| `ameau01` | en | pii | 2 | 2242 | 0.09 | 2236 | 35.26 | 99.91 | 52.12 | 0 | `8886698794f8444191abbbeaf8501d6860c9ca0b059aa87c3cd784d48d5fb167` |
| `arthur-passwords` | en | secrets | 0 | 280 | 0.00 | 280 | 11.76 | 100.00 | 21.04 | 0 | `7874a6d4917bae6eedf148847e59d3c660e63ca523401d59f228874cc238bf21` |
| `corrupt-hivetrace` | ru | pii | 0 | 1667 | 0.00 | 1502 | 70.96 | 98.66 | 82.54 | 0 | `abf1968c07a3b45f41d4daf3ba478469f28dc3eed22f73a79d8d2063dfe94b02` |
| `corrupt-redmadrobot` | ru | pii | 42 | 5531 | 0.76 | 4978 | 51.04 | 96.43 | 66.75 | 0 | `fb819ee2130ebdd7ddd77cfeb28d7f1d6c4ab9055d330ddc1ecdebfb1251c5fe` |
| `corrupt-secrets-issues` | en | secrets | 0 | 288 | 0.00 | 215 | 9.00 | 95.93 | 16.46 | 0 | `55e31bb746e07132b67074c1d3c2f6b87c1e92ea2163ebf1f66a3c90338b9d9b` |
| `creddata` | en | secrets | 0 | 776 | 0.00 | 738 | 55.39 | 96.20 | 70.30 | 0 | `9f76e85fadeb3b3b9debaddf23129d958aa078fb42bad8d4e6fdd3d511f8c143` |
| `dialogpii-en` | en | pii | 152 | 3087 | 4.92 | 2629 | 53.39 | 92.62 | 67.74 | 0 | `08ee021a437cbdb6e2556de2dad686e5249eb9e670c9332d66199d3bde484aba` |
| `dialogpii-multi` | multi | pii | 657 | 10345 | 6.35 | 8648 | 46.44 | 88.23 | 60.85 | 0 | `e6d0fe27b8b70046ded9edb3ff3492aaefff80fca71cf8af57f3f8f8dce5f2c6` |
| `factrueval` | ru | pii | 368 | 7966 | 4.62 | 7456 | 46.60 | 94.30 | 62.38 | 0 | `486ff0d216aeb6730848174fdfd40fa9deda837cd3054e00192755ec75eea018` |
| `gretel-multi` | multi | pii | 451 | 4484 | 10.06 | 3633 | 43.61 | 92.51 | 59.28 | 0 | `cd9842f26cc77190d19c4c9955fc7bb8541621be49d1baddcee01e76e57c1f5c` |
| `hivetrace` | ru | pii | 0 | 1667 | 0.00 | 1559 | 77.70 | 98.77 | 86.98 | 0 | `5f320646fd24ffedf90a1d76b1fac1db726cc2344cf55852bcd19122550620c6` |
| `jayguard` | ru | pii | 86 | 1195 | 7.20 | 977 | 22.09 | 94.85 | 35.83 | 0 | `a3bb65baeb47493b584aa839ad4971bf52c7ab037db13f2fe01123475722fb51` |
| `kiji-en` | en | pii | 16 | 7623 | 0.21 | 7510 | 71.35 | 99.71 | 83.18 | 0 | `f6bbae4ca5327b7fc57a7db1a0f848432900cda68856cc92d5e95aa3be985bf9` |
| `kiji-multi` | multi | pii | 33 | 7565 | 0.44 | 7474 | 70.12 | 99.61 | 82.30 | 0 | `2223b43dc4894e36e7a0f2a40e892596067644c5bfd7294f23deb32ce179a1f9` |
| `leaky-repo` | en | secrets | 3 | 95 | 3.16 | 82 | 38.76 | 98.03 | 55.55 | 0 | `74306c052ae23195b34cfa948eee8abbe2bf6df7cb4e13c9c7588f8714fce729` |
| `multiconer-ru` | ru | pii | 29 | 1208 | 2.40 | 939 | 36.75 | 93.29 | 52.73 | 0 | `8753773d33eb8914e66f3b4c9f839939e2a97931382dff08fd63470577ca8d4a` |
| `nemotron-pii` | en | pii | 23 | 9391 | 0.24 | 9240 | 60.14 | 98.77 | 74.76 | 0 | `cb0d0271e59249dd530bef9e681626fb1ee90cce326247d5b7bbc42b371e01dc` |
| `nerel` | ru | pii | 1277 | 24369 | 5.24 | 21784 | 52.65 | 92.49 | 67.10 | 0 | `5cf20208ee694adafe8dc1766052958be944ad09b39ea95ca8effd04d93f86cf` |
| `nym-en` | en | pii | 0 | 3584 | 0.00 | 3462 | 61.56 | 99.41 | 76.04 | 0 | `08361ff1a0d4380a89f37045b041d3e604ebc61d7ebb287ae0cf17b595d48c66` |
| `nym-multi` | multi | pii | 8 | 8169 | 0.10 | 8015 | 75.94 | 99.68 | 86.21 | 0 | `667ecddc72c43b3dc9333542652fcedfeb2eed93fb9087beadb1113a079dd50c` |
| `nym-ru` | ru | pii | 1 | 9497 | 0.01 | 9251 | 76.64 | 99.54 | 86.60 | 0 | `387cdcf699dd13dc607ec2e4ad0a26a11cb1f59d68a164e523b33a709d7aa7e5` |
| `privy` | en | pii | 4 | 1899 | 0.21 | 1827 | 27.00 | 99.19 | 42.44 | 0 | `1d260f2afd12a906091c86aebef5dbaf4bca336e4d66cfb330b7cc3eb2b35035` |
| `redact-multi` | multi | pii | 153 | 22864 | 0.67 | 20796 | 43.92 | 93.50 | 59.77 | 0 | `8f2029fadbbc299edd3df78588c11b297059eb8cf854464faa8a476f977d129e` |
| `redact-ru` | ru | pii | 27 | 9230 | 0.29 | 8332 | 44.83 | 92.75 | 60.45 | 0 | `5da378db18a5a170f5b948bed34a9d8cb63ea8c813524590b0227b210f0288e8` |
| `redmadrobot` | ru | pii | 45 | 5516 | 0.82 | 5151 | 51.78 | 97.56 | 67.65 | 0 | `e44d06b1eebed4e4e62264a64ef086f65bde67620b2386bbc39a63aaeea64976` |
| `rubai-ru` | ru | pii | 20 | 3458 | 0.58 | 291 | 79.32 | 92.09 | 85.23 | 0 | `53cc1d721ccf5ff6e7536e24ce36c10a8e8785f3d67895278762fe7eb48d8f5a` |
| `russian-pii-66k` | ru | pii | 0 | 4805 | 0.00 | 4670 | 87.37 | 99.58 | 93.07 | 0 | `236215a5d62efb77ae14042233600252aefc1628c563a8be12f6699e67bcffa4` |
| `scanpatch` | ru | pii | 39 | 8708 | 0.45 | 8312 | 78.77 | 98.01 | 87.34 | 0 | `f5386c954e2d13f089ee480dc8c0eec22daa55ae2744716a07a6eae30d48ebd9` |
| `secrets-issues` | en | secrets | 0 | 288 | 0.00 | 224 | 8.99 | 95.98 | 16.44 | 0 | `686e316bfdf848efa6514951f3f128d673b768cb22e703c532a405bb98f6e44d` |
| `synth-env-configs` | en | secrets | 0 | 392 | 0.00 | 390 | 22.87 | 99.99 | 37.22 | 0 | `70f9e6424afa28f5f2469cd230be9ec81bb4b2014e0f093c78892d3513c431d9` |
| `synth-jira-comments` | ru | pii | 0 | 2705 | 0.00 | 2701 | 54.84 | 99.99 | 70.83 | 0 | `8e111bf354e8f9b17aa0399653c24506836cc6f35b29eae7887ee18ca076389a` |
| `synth-ru-tickets` | ru | pii | 0 | 32099 | 0.00 | 31288 | 58.56 | 99.31 | 73.68 | 0 | `6645bf6341bf283cbce2302b021c6f9a3eb8caab4df2f30a089e547f4017f8f4` |
| `synth-secrets-en` | en | secrets | 0 | 581 | 0.00 | 569 | 17.21 | 98.49 | 29.29 | 0 | `6237765ef7133cceed2a400420abd0b548f72057ba234813d5cc8aab409db37e` |
| `synth-secrets-ru` | ru | secrets | 0 | 581 | 0.00 | 564 | 17.10 | 98.56 | 29.14 | 0 | `50a41a2e369a113cccc1ff85653cd0e043807361d60acb47d21047f79c28e74b` |
| `synth-wiki-tables` | ru | pii | 0 | 13094 | 0.00 | 12479 | 84.77 | 98.34 | 91.06 | 0 | `0a1459c9aea9c8fbf72e129dbb06f36ceb23a4363b2f37073240e4a50c3ddf9e` |
| `tab-echr` (trained-on-source) | en | pii | 1075 | 3830 | 28.07 | 2380 | 42.71 | 61.36 | 50.37 | 0 | `28fb0b2d32aae2bcf82a9cd339529fedd4a6b0d380bdaeb9129ca497c6d075bb` |
| `tonicai` | en | pii | 67 | 2417 | 2.77 | 2249 | 51.61 | 97.51 | 67.49 | 0 | `11db4676fe1b48fd00da2d6c89f2c7b74be4c526219abbce635234bc38692056` |

## Pooled per cut

Sums of the per-set counts above within each language x kind cut (no other data), trained-on-source sets excluded. Percentages are computed from the summed counts.

| Cut | Sets | Missed | Gold spans | Missed % | Fully hidden % | Char P | Char R | Char F1 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| en x pii | 7 | 264 | 30243 | 0.87 | 96.40 | 53.50 | 98.55 | 69.35 |
| en x secrets | 7 | 3 | 2700 | 0.11 | 92.52 | 15.96 | 96.94 | 27.41 |
| multi x pii | 5 | 1302 | 53427 | 2.44 | 90.90 | 49.62 | 94.01 | 64.96 |
| ru x pii | 18 | 1935 | 135838 | 1.42 | 90.94 | 60.36 | 96.98 | 74.41 |
| ru x secrets | 1 | 0 | 581 | 0.00 | 97.07 | 17.10 | 98.56 | 29.14 |

## Proposed models.toml entry

Not committed: `scripts/verify.py` pins the 62 published entries, and result releases are reviewed separately. The proposed `[models.opami-protect]` block is in the pull request description.
