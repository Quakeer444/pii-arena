"""Opami Protect through its public API.

Usage: BENCHMARK_DATA=<workspace> W=<workers> OPAMI_API_KEY=... \
    uv run python benchmark/run_opami.py <dataset> [<dataset> ...] [--resume]
    OPAMI_MODEL=protect-v2 ... run_opami.py <dataset> ... [--setting everyday|precise|cautious]

One POST {OPAMI_API_URL}/v1/detect per row with the whole row text (no chunking,
no normalisation). Standard library only. OPAMI_API_URL defaults to
https://api-protect.opami.ai and must be https (http only for localhost or
127.0.0.1); it is checked before the key is read. Redirects are refused, so the
key is sent only to that URL. OPAMI_MODEL defaults to protect-v1.

The API returns final detections, so spans are written without `score` and every
returned detection counts (`threshold: null` in the meta). Rows whose 429, 5xx or
timeout retries run out, and rows answered with another 4xx, are written with
`spans: []` and `err`; strict evaluate.py then fails for that set and `--resume`
sends those rows again.

protect-v2 only (requests and output of protect-v1 are unchanged):
- `--setting` picks one of its three settings (default everyday). Each has its own
  detector name and prediction file, see SETTINGS.
- opami_v2_types.json lists, per dataset, the API's types that match the labels of
  that dataset. All other types go into `exclude`, and a returned type that is not
  on the list is dropped. The list is written to the meta as `labels`. The type
  `unknown` is kept: the API hides that place in its masked text without naming a type.
- Detections are merged into untyped mask intervals.
- The API takes 20,000 characters per request. A longer row is sent in pieces that
  overlap by 1,000 characters, and the meta says how many rows were.
"""
import csv, hashlib, json, os, platform, re, socket, sys, threading, time, urllib.error, urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit
sys.path.insert(0, str(Path(__file__).resolve().parent))
from benchlib import PROTOCOL, bench_sha256, machine
ROOT = Path(os.environ.get('BENCHMARK_DATA', str(Path(__file__).resolve().parent.parent / '.local' / 'research'))).resolve()
csv.field_size_limit(10 ** 7)
NAME = 'opami-protect'
DEFAULT_URL = 'https://api-protect.opami.ai'
DEFAULT_MODEL = 'protect-v1'
LOCAL_HOSTS = ('localhost', '127.0.0.1')
TIMEOUT = 120
# The public API refuses urllib's default User-Agent (HTTP 403), so the adapter names itself.
USER_AGENT = 'pii-arena-run-opami/1 (+https://github.com/Quakeer444/pii-arena)'
BACKOFF = (1, 2, 4, 8, 16)
V2 = 'protect-v2'
SETTINGS = {'everyday': 'opami-protect-v2', 'precise': 'opami-protect-v2-precise', 'cautious': 'opami-protect-v2-cautious'}
TYPES = Path(__file__).with_name('opami_v2_types.json')
MAX_EXCLUDE = 200
LIMIT, OVERLAP = 20_000, 1_000  # protect-v2: characters per request; characters shared by two neighbouring pieces
_CODE = re.compile(r'[A-Za-z0-9_.:-]{1,64}')


class Fatal(Exception):
    """Stops the whole run (exit 2): nothing is written for the set in progress."""


class RowError(Exception):
    pass


class _RefuseRedirect(urllib.request.HTTPRedirectHandler):
    """Never follow a redirect, so the API key is sent only to OPAMI_API_URL."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        fp.close()
        raise Fatal(f'OPAMI_API_URL answered with a redirect ({code}). Redirects are not followed, so the API key '
                    'is not sent again. Set OPAMI_API_URL to the final https URL.')


def check_url(url):
    """True if url is https, or http to localhost / 127.0.0.1 (local testing)."""
    try:
        parts = urlsplit(url)
        scheme, host = parts.scheme.lower(), parts.hostname
    except ValueError:
        return False
    return bool(host) and (scheme == 'https' or (scheme == 'http' and host in LOCAL_HOSTS))


def _api_code(body):
    """The API's error code from an error body, if it has a plain one. Never the row text."""
    try:
        o = json.loads(body)
    except (ValueError, UnicodeDecodeError):
        return ''
    e = o.get('error') if isinstance(o, dict) else None
    code = e.get('code') if isinstance(e, dict) else e if isinstance(e, str) else o.get('code') if isinstance(o, dict) else None
    return code if isinstance(code, str) and _CODE.fullmatch(code) else ''


def scope_of(bench, setting):
    """What protect-v2 is asked for on one dataset, or None if the types file has no list for it."""
    o = json.loads(TYPES.read_text(encoding='utf-8'))
    wanted = o['datasets'].get(bench)
    if not wanted:
        return None
    exclude = sorted(set(o['types']) - set(wanted))
    if len(exclude) > MAX_EXCLUDE or not set(wanted) <= set(o['types']):
        raise Fatal(f'{TYPES.name}: the list for this dataset does not fit the API')
    return {'setting': setting, 'types': sorted(wanted), 'exclude': exclude}


def pieces(text):
    """[(offset, first, end)] of the requests for one row. A piece starts at `offset` and answers for the
    characters [first, end). Neighbours change over in the middle of the overlap, so a detection damaged
    by the cut at the edge of one piece stands whole in the other."""
    out, a, first = [], 0, 0
    while len(text) - a > LIMIT:
        end = a + LIMIT - OVERLAP // 2
        out.append((a, first, end))
        a, first = a + LIMIT - OVERLAP, end
    return out + [(a, first, len(text))]


def merged(spans):
    """Untyped mask intervals: overlapping and touching detections become one."""
    out = []
    for a, b in sorted((s['start'], s['end']) for s in spans):
        if out and a <= out[-1]['end']:
            out[-1]['end'] = max(out[-1]['end'], b)
        else:
            out.append({'start': a, 'end': b, 'label': 'PII'})
    return out


class Client:
    def __init__(self, url, key, model, scope=None):
        self.endpoint = url.rstrip('/') + '/v1/detect'
        self.headers = {'Content-Type': 'application/json', 'User-Agent': USER_AGENT, 'Authorization': f'Bearer {key}'}
        self.model = model
        self.scope = scope  # protect-v2 only, see scope_of
        self.dropped = 0
        self._key = key
        self.opener = urllib.request.build_opener(_RefuseRedirect)
        self.versions = set()
        self.scores_seen = 0
        self.lock = threading.Lock()
        self.here = threading.local()  # model_ms of the last answer, one value per worker

    def attempt(self, text):
        """One request. Returns (spans, None) or (None, (retryable, message))."""
        ask = {'model': self.model, 'text': text}
        if self.scope:
            ask['setting'] = self.scope['setting']
            if self.scope['exclude']:
                ask['exclude'] = self.scope['exclude']
        req = urllib.request.Request(self.endpoint, json.dumps(ask).encode(), self.headers, method='POST')
        try:
            with self.opener.open(req, timeout=TIMEOUT) as r:
                body = json.loads(r.read())
        except urllib.error.HTTPError as e:
            code = _api_code(e.read() or b'')
            e.close()
            if self._key in code:
                code = ''
            return None, (e.code == 429 or e.code >= 500, f"http {e.code}{f' {code}' if code else ''}")
        except (TimeoutError, socket.timeout):
            return None, (True, 'timeout')
        except urllib.error.URLError as e:
            if isinstance(e.reason, (TimeoutError, socket.timeout)):
                return None, (True, 'timeout')
            return None, (True, f'connection error {type(e.reason).__name__}')
        except (ConnectionError, ValueError) as e:
            return None, (True, f'connection error {type(e).__name__}')
        dets = body.get('detections') if isinstance(body, dict) else None
        if not isinstance(dets, list):
            return None, (False, 'response without detections')
        if self.scope and body.get('setting', self.scope['setting']) != self.scope['setting']:
            return None, (False, 'answered with another setting')
        spans, dropped = [], 0
        for d in dets:
            a, b = (d.get('start'), d.get('end')) if isinstance(d, dict) else (None, None)
            if type(a) is not int or type(b) is not int or not 0 <= a < b <= len(text):
                return None, (False, 'detection offsets outside the row')
            label = d.get('type')
            if self.scope and not (isinstance(label, str) and label):
                return None, (False, 'detection without a type')
            if self.scope and label != 'unknown' and label not in self.scope['types']:
                dropped += 1
                continue
            spans.append({'start': a, 'end': b, 'label': label if isinstance(label, str) and label else 'PII'})
        with self.lock:
            if isinstance(body.get('model'), str):
                self.versions.add(body['model'])
            self.dropped += dropped
            self.scores_seen += sum(isinstance(d, dict) and 'score' in d for d in dets)
        t = body.get('model_ms')
        self.here.model_ms = t if type(t) is int and t >= 0 else None
        return spans, None

    def row(self, text, sleep=time.sleep):
        """Spans, ms (backoff excluded) and err for one row. protect-v2: one failed piece fails the row."""
        if not self.scope:
            return self.send(text, sleep)
        spans, ms, own = [], 0, []
        for a, first, end in pieces(text):
            got, t, err = self.send(text[a:a + LIMIT], sleep)
            ms = round(ms + t, 3)
            if err:
                return [], ms, err
            own.append(self.here.model_ms)
            spans += [{'start': s['start'] + a, 'end': s['end'] + a} for s in got if s['start'] + a < end and s['end'] + a > first]
        self.here.row_ms = None if None in own else sum(own)
        return merged(spans), ms, None

    def send(self, text, sleep=time.sleep):
        """Spans, ms of the last attempt (backoff excluded) and err for one request."""
        for n in range(len(BACKOFF) + 1):
            t = time.perf_counter()
            spans, fail = self.attempt(text)
            ms = round((time.perf_counter() - t) * 1000, 3)
            if fail is None:
                return spans, ms, None
            retryable, msg = fail
            if not retryable:
                return [], ms, msg
            if n < len(BACKOFF):
                sleep(BACKOFF[n])
        return [], ms, f'{msg} after {len(BACKOFF)} retries'


def previous(out, digest, model, url, scope=None):
    """Rows of an earlier run on the same text, model and URL (protect-v2: also the same setting and types)
    that have spans and no err, and the detector versions that run recorded. A corrupt row line is skipped
    (that row is resent)."""
    if not out.exists():
        return {}, set()
    try:
        lines = out.read_text(encoding='utf-8').splitlines()
        meta = json.loads(lines[0])['meta']
    except (ValueError, KeyError, IndexError, TypeError):
        return {}, set()
    if not isinstance(meta, dict) or (meta.get('bench_sha256'), meta.get('revision'), meta.get('api_url')) != (digest, model, url):
        return {}, set()
    if scope and (meta.get('setting'), meta.get('labels'), meta.get('excluded')) != (scope['setting'], scope['types'], scope['exclude']):
        return {}, set()
    done = {}
    for line in lines[1:]:
        try:
            o = json.loads(line)
            if isinstance(o.get('spans'), list) and not o.get('err'):
                done[o['id']] = o
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
    versions = meta.get('detector_versions') or [meta.get('detector_version')]
    return done, {v for v in versions if isinstance(v, str) and v} if done else set()


def run(bench, client, url, model, workers, resume):
    src = ROOT / 'BENCH' / bench / 'bench.csv'
    rows = list(csv.DictReader(src.open(newline='', encoding='utf-8')))
    digest = bench_sha256(src)
    scope = client.scope
    name = SETTINGS[scope['setting']] if scope else NAME
    out = ROOT / 'RESULTS' / bench / f'pred.{name}.jsonl'
    done, old_versions = previous(out, digest, model, url, scope) if resume else ({}, set())
    client.versions, client.dropped = set(), 0
    todo = [r for r in rows if r['id'] not in done]
    started, t0 = time.gmtime(), time.perf_counter()
    stop = threading.Event()

    def one(r):
        if stop.is_set():
            raise Fatal('stopped')
        try:
            spans, ms, err = client.row(r['text'])
        except Fatal:
            stop.set()
            raise
        row = {'id': r['id'], 'spans': spans, 'ms': ms, 'err': err}
        if scope and not err:
            row['model_ms'] = client.here.row_ms
        return row

    with ThreadPoolExecutor(max_workers=workers) as pool:
        new = dict(zip((r['id'] for r in todo), pool.map(one, todo)))
    el = time.perf_counter() - t0
    res = [done.get(r['id']) or new[r['id']] for r in rows]
    nchars = sum(len(r['text']) for r in rows)
    errs = sum(1 for o in res if o['err'])
    versions = sorted(client.versions | old_versions) or [model]
    m = machine()
    meta = {'name': name, 'repo': f'{DEFAULT_URL} (public API)' if url == DEFAULT_URL else f'{url} (API)', 'api_url': url,
            'revision': model, 'detector_version': '+'.join(versions), 'detector_versions': versions,
            'family': 'api', 'protocol': PROTOCOL, 'bench': bench, 'bench_sha256': digest, **m,
            'device': 'remote API (hosted)', 'gpu': None, 'threads': None, 'batch': 1, 'chunk': None, 'chunk_mode': 'none',
            'normalize': False, 'threshold': None, 'labels': None,
            'versions': {'python': platform.python_version(), 'adapter_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest()},
            'rows': len(rows), 'chars': nchars, 'resumed_rows': len(rows) - len(todo), 'sent_rows': len(todo),
            'elapsed_s': round(el, 1), 'rows_per_s': round(len(todo) / el, 2) if el else None,
            'chars_per_s': round(sum(len(r['text']) for r in todo) / el, 1) if el else None, 'errors': errs,
            'started_utc': time.strftime('%Y-%m-%dT%H:%M:%SZ', started), 'finished_utc': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}
    if scope:
        long_rows = sum(len(r['text']) > LIMIT for r in rows)
        meta |= {'setting': scope['setting'], 'labels': scope['types'], 'excluded': scope['exclude'],
                 'types_sha256': hashlib.sha256(TYPES.read_bytes()).hexdigest(), 'spans': 'merged, untyped',
                 'long_rows': long_rows, 'sent_requests': sum(len(pieces(r['text'])) for r in todo)}
        own = sorted(o['model_ms'] for o in res if o.get('model_ms') is not None)
        if own:  # reported by the provider: the model alone, without queue and network
            meta |= {'model_ms_rows': len(own), 'model_ms_p50': own[len(own) // 2], 'model_ms_p95': own[int(len(own) * .95)]}
        if long_rows:
            meta |= {'chunk': LIMIT, 'chunk_mode': f'characters, overlap {OVERLAP}, rows over {LIMIT} only'}
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix('.tmp')
    with tmp.open('w', encoding='utf-8') as fh:
        fh.write(json.dumps({'meta': meta}, ensure_ascii=False) + '\n')
        for o in res:
            fh.write(json.dumps(o, ensure_ascii=False) + '\n')
    tmp.replace(out)
    by = {}
    for o in res:
        for s in o['spans']:
            by[s['label']] = by.get(s['label'], 0) + 1
    print(f'{name}/{bench}: {len(rows)} rows ({len(todo)} sent), findings {sum(by.values())}, errors {errs}, {el:.1f}s -> {out}')
    if errs:
        kinds = {}
        for o in res:
            if o['err']:
                kinds[o['err']] = kinds.get(o['err'], 0) + 1
        print('   errors: ' + ', '.join(f'{k} x{v}' for k, v in sorted(kinds.items(), key=lambda x: -x[1])))
    if client.scores_seen:
        print(f'   the API returned a score on {client.scores_seen} detections; ignored (final detections)')
    if client.dropped:
        print(f'   the API returned {client.dropped} detections of a type outside the list of this dataset; dropped')
    if len(versions) > 1:
        print(f'   the API returned more than one model version in this file: {", ".join(versions)}; rerun without --resume', file=sys.stderr)
        return errs + 1
    return errs


def main(argv):
    resume = '--resume' in argv
    benches = [a for a in argv if a != '--resume']
    model = os.environ.get('OPAMI_MODEL') or DEFAULT_MODEL
    setting = 'everyday' if model == V2 else None
    if model == V2 and '--setting' in benches:
        i = benches.index('--setting')
        setting = benches[i + 1] if i + 1 < len(benches) else ''
        del benches[i:i + 2]
    if not benches or any(a.startswith('-') or Path(a).name != a for a in benches) or (setting is not None and setting not in SETTINGS):
        print('usage: run_opami.py <dataset> [<dataset> ...] [--resume]\n'
              f'       with OPAMI_MODEL={V2} also [--setting {"|".join(SETTINGS)}]', file=sys.stderr)
        return 2
    url = os.environ.get('OPAMI_API_URL') or DEFAULT_URL
    if not check_url(url):
        print('OPAMI_API_URL must start with https:// (http only for localhost or 127.0.0.1)', file=sys.stderr)
        return 2
    key = os.environ.get('OPAMI_API_KEY')
    if not key:
        print('OPAMI_API_KEY is not set. Keys come from console.opami.ai.', file=sys.stderr)
        return 2
    workers = machine()['workers']
    if workers < 1:
        print('W must be at least 1', file=sys.stderr)
        return 2
    client = Client(url, key, model)
    errs = 0
    for bench in benches:
        if not (ROOT / 'BENCH' / bench / 'bench.csv').exists():
            print(f'{bench}: no bench.csv under {ROOT / "BENCH"}', file=sys.stderr)
            return 2
        try:
            if setting:
                client.scope = scope_of(bench, setting)
                if client.scope is None:
                    raise Fatal(f'no type list in {TYPES.name}')
            errs += run(bench, client, url, model, workers, resume)
        except Fatal as e:
            print(f'{bench}: {e}', file=sys.stderr)
            return 2
    return 1 if errs else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
