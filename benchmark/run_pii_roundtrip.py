"""Run pii-roundtrip on frozen corpora and write protocol-1 predictions.

pii-roundtrip is a Python package, not a single checkpoint, so the onboarding
wrapper does not admit it. This adapter calls the package's own detection path
(Engine.spans) on the original row text and writes one prediction file per
dataset for scripts/evaluate.py.

Run it in a separate inference environment:

    uv venv -p 3.12 .local/venv-prt
    VIRTUAL_ENV=.local/venv-prt uv pip install \
        "pii-roundtrip[all] @ git+https://github.com/beskvladimir-create/pii-roundtrip@v1.2.0"
    .local/venv-prt/bin/pii-roundtrip download-models
    BENCHMARK_DATA=.local/benchmark .local/venv-prt/bin/python benchmark/run_pii_roundtrip.py hivetrace nerel

The [ru] and [all] extras depend on pii-guard from GitHub, which PyPI does not
accept, so the PyPI wheel alone has no Russian ruBERT component; install from
the tagged release as above. DEVICE=cuda moves all three models to the GPU
(default: cpu); W records the number of parallel processes. Any inference error stops the run before the
prediction file is written.
"""
import csv
import hashlib
import importlib.metadata as md
import json
import os
import platform
import resource
import subprocess
import sys
import time
from pathlib import Path

PROTOCOL = 1
NAME = 'pii-roundtrip'
ROOT = Path(os.environ.get('BENCHMARK_DATA', str(Path(__file__).resolve().parent.parent / '.local' / 'research'))).resolve()
BENCH, RESULTS = ROOT / 'BENCH', ROOT / 'RESULTS'
LANG = {'ru': 'ru', 'en': 'en-GB'}


def cpu():
    try:
        if sys.platform == 'darwin':
            return subprocess.check_output(['sysctl', '-n', 'machdep.cpu.brand_string'], text=True).strip()
        for line in Path('/proc/cpuinfo').read_text().splitlines():
            if line.startswith('model name'):
                return line.split(':', 1)[1].strip()
    except (OSError, subprocess.CalledProcessError):
        pass
    return platform.processor() or '?'


def direct_url(dist):
    try:
        info = json.loads(md.distribution(dist).read_text('direct_url.json') or '{}')
    except md.PackageNotFoundError:
        return None
    vcs = info.get('vcs_info') or {}
    return {'url': info.get('url'), 'commit': vcs.get('commit_id'), 'requested': vcs.get('requested_revision')}


def versions():
    out = {}
    for p in ('pii-roundtrip', 'pii-guard', 'gliner2', 'torch', 'transformers', 'tokenizers'):
        try:
            out[p] = md.version(p)
        except md.PackageNotFoundError:
            pass
    return out


def rss_mb():
    r = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return round(r / (1 << 20) if sys.platform == 'darwin' else r / 1024, 1)


def place(device):
    """Put every component on one device, so the recorded device is the real one."""
    from gliner2 import GLiNER2
    from pii_roundtrip.adapters import pii_guard
    load = GLiNER2.from_pretrained
    GLiNER2.from_pretrained = lambda *a, **k: load(*a, **k).to(device).eval()
    pii_guard.default_device = lambda: device


def run(engine, config, bench, device):
    meta_in = json.loads((BENCH / bench / 'meta.json').read_text())
    if meta_in.get('lang') not in LANG:
        sys.exit(f'{bench}: language {meta_in.get("lang")!r} is not supported by pii-roundtrip')
    lang = LANG[meta_in['lang']]
    src = BENCH / bench / 'bench.csv'
    sha = hashlib.sha256(src.read_bytes()).hexdigest()
    rows = list(csv.DictReader(src.open(newline='')))
    import torch
    started_utc = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
    wall0, cpu0 = time.perf_counter(), time.process_time()
    preds = []
    for r in rows:
        spans = engine.spans(r['text'], lang)  # exceptions propagate: no empty prediction for a failed row
        preds.append({'id': r['id'], 'spans': [
            {'start': s.start, 'end': s.end, 'label': s.type, 'score': 1.0} for s in spans]})
    elapsed, cpu_s = time.perf_counter() - wall0, time.process_time() - cpu0
    chars = sum(len(r['text']) for r in rows)
    meta = {'name': NAME, 'family': 'package', 'protocol': PROTOCOL, 'bench': bench, 'bench_sha256': sha,
            **config, 'labels_lang': lang, 'device': device,
            'gpu': torch.cuda.get_device_name(0) if device == 'cuda' else None, 'cpu': cpu(),
            'threads': torch.get_num_threads(), 'workers': int(os.environ.get('W') or 1), 'rows': len(rows), 'chars': chars,
            'elapsed_s': round(elapsed, 1), 'cpu_s': round(cpu_s, 1),
            'wall_s_per_10k_chars': round(elapsed / chars * 10000, 3),
            'cpu_s_per_10k_chars': round(cpu_s / chars * 10000, 3),
            'rows_per_s': round(len(rows) / elapsed, 2), 'chars_per_s': round(chars / elapsed, 1),
            'rss_mb': rss_mb(), 'errors': 0, 'limit': None,
            'started_utc': started_utc, 'finished_utc': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}
    out = RESULTS / bench / f'pred.{NAME}.jsonl'
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix('.jsonl.part')
    with tmp.open('w') as fh:
        fh.write(json.dumps({'meta': meta}, ensure_ascii=False) + '\n')
        for p in preds:
            fh.write(json.dumps(p, ensure_ascii=False) + '\n')
    tmp.replace(out)
    print(f'[{NAME}/{bench}] {len(rows)} rows, {chars} chars, {elapsed:.0f}s wall, '
          f'{meta["wall_s_per_10k_chars"]} s/10k chars -> {out}', flush=True)


def main(names):
    if not names:
        sys.exit('usage: run_pii_roundtrip.py DATASET [DATASET ...]')
    import pii_roundtrip
    from pii_roundtrip import Engine
    from pii_roundtrip.adapters import gliner, pii_guard
    device = os.environ.get('DEVICE', 'cpu')
    place(device)
    t0 = time.perf_counter()
    # the benchmark counts organisations, places, dates and times as PII: the package's broad
    # profile (pii-roundtrip 1.2 and later) masks them; older releases run their default engine
    broad = hasattr(Engine, 'broad')
    engine = Engine.broad() if broad else Engine()
    engine.spans('Иван Петров', 'ru')  # load both models before timing
    engine.spans('John Smith', 'en-GB')
    config = {
        'repo': 'https://github.com/beskvladimir-create/pii-roundtrip',
        'revision': (direct_url('pii-roundtrip') or {}).get('commit'),
        'detector_version': pii_roundtrip.__version__,
        'components': {
            'pii_guard': direct_url('pii-guard'),
            'pii_guard_ner': f'{pii_guard.NER_MODEL}@{pii_guard.NER_REVISION}',
            'gliner': f'{gliner.MODEL}@{gliner.REVISION}',
            'gliner_threshold': gliner.THRESHOLD,
            'gliner_chunk_chars': gliner.CHUNK_CHARS,
            'gliner_chunk_overlap': gliner.CHUNK_OVERLAP,
        },
        'taxonomy': 'native pii-roundtrip entity types (PERSON, ORG, ADDRESS, PHONE, EMAIL, PASSPORT_RU, INN, SNILS, ...), '
                    'written unchanged as labels; scoring is label-blind',
        'chunk': 'whole row to the engine; GLiNER windows inside the engine as listed in components',
        'threshold': 'internal (GLiNER component thresholds above); every emitted span has score 1.0',
        'versions': versions(), 'python': platform.python_version(),
        'warmup_s': round(time.perf_counter() - t0, 1),
    }
    try:  # GLiNER2-PII (pii-roundtrip 1.1 and later)
        from pii_roundtrip.adapters import fastino
        labels = engine.models.fastino_labels if broad else fastino.LABELS_FOR
        config['profile'] = 'Engine.broad(): dates and times masked' if broad else 'Engine()'
        config['components'].update({
            'fastino': f'{fastino.MODEL}@{fastino.REVISION}',
            'fastino_threshold': fastino.BROAD_THRESHOLD if broad else fastino.THRESHOLD,
            'fastino_languages': sorted(labels),
            'fastino_labels': sorted({lab for v in labels.values() for lab in v}),
        })
    except ImportError:
        pass
    for name in names:
        run(engine, config, name, device)


if __name__ == '__main__':
    main(sys.argv[1:])
