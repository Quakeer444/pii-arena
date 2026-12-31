"""ZuBrIQ PII Detector through its public Hosted API.

Usage: BENCHMARK_DATA=<workspace> W=<workers> ZUBRIQ_PII_API_KEY=... \
    uv run python benchmark/run_zubriq.py <dataset> [<dataset> ...] [--resume]

One POST {ZUBRIQ_PII_API_URL}/v1/pii/detect per row with the whole row text
(no client-side chunking or normalisation). Standard library only.
ZUBRIQ_PII_API_URL defaults to https://api.zubriq.ai and must be https
(http only for localhost or 127.0.0.1); it is checked before the key is read.
Redirects are refused so the API key is sent only to that URL.
ZUBRIQ_PII_MODEL defaults to zubriq-pii-v1 (also supports zubriq-pii-v1-strict).

The API returns final detections, so spans are written without `score` and every
returned detection counts (`threshold: null` in the meta). Rows whose 429, 5xx or
timeout retries run out, and rows answered with another 4xx, are written with
`spans: []` and `err`; strict evaluate.py then fails for that set and `--resume`
sends those rows again.
"""
import csv
import hashlib
import json
import os
import platform
import re
import sys
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
from benchlib import PROTOCOL, bench_sha256, machine

ROOT = Path(os.environ.get("BENCHMARK_DATA", str(Path(__file__).resolve().parent.parent / ".local" / "research"))).resolve()
csv.field_size_limit(10 ** 7)
NAME = "zubriq-pii"
DEFAULT_URL = "https://api.zubriq.ai"
DEFAULT_MODEL = "zubriq-pii-v1"
LOCAL_HOSTS = ("localhost", "127.0.0.1")
TIMEOUT = 120
USER_AGENT = "pii-arena-run-zubriq/1 (+https://github.com/Quakeer444/pii-arena)"
BACKOFF = (1, 2, 4, 8, 16)
_CODE = re.compile(r"[A-Za-z0-9_.:-]{1,64}")


class Fatal(Exception):
    """Stops the whole run (exit 2): nothing is written for the set in progress."""


class _RefuseRedirect(urllib.request.HTTPRedirectHandler):
    """Never follow a redirect, so the API key is sent only to ZUBRIQ_PII_API_URL."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        fp.close()
        raise Fatal(
            f"ZUBRIQ_PII_API_URL answered with a redirect ({code}). Redirects are not followed, "
            "so the API key is not sent again. Set ZUBRIQ_PII_API_URL to the final https URL."
        )


def check_url(url):
    """True if url is https, or http to localhost / 127.0.0.1 (local testing)."""
    try:
        parts = urlsplit(url)
        scheme, host = parts.scheme.lower(), parts.hostname
    except ValueError:
        return False
    return bool(host) and (scheme == "https" or (scheme == "http" and host in LOCAL_HOSTS))


def _api_code(body):
    """The API's plain error code, if any. Never the row text."""
    try:
        o = json.loads(body)
    except (ValueError, UnicodeDecodeError):
        return ""
    e = o.get("error") if isinstance(o, dict) else None
    code = (
        e.get("code")
        if isinstance(e, dict)
        else e
        if isinstance(e, str)
        else o.get("code")
        if isinstance(o, dict)
        else None
    )
    return code if isinstance(code, str) and _CODE.fullmatch(code) else ""


class Client:
    def __init__(self, url, key, model):
        self.endpoint = url.rstrip("/") + "/v1/pii/detect"
        self.headers = {
            "Content-Type": "application/json",
            "User-Agent": USER_AGENT,
            "Authorization": f"Bearer {key}",
        }
        self.model = model
        self._key = key
        self.opener = urllib.request.build_opener(_RefuseRedirect)
        self.versions = set()
        self.scores_seen = 0
        self.lock = threading.Lock()

    def attempt(self, text):
        """One request. Returns (spans, None) or (None, (retryable, message))."""
        req = urllib.request.Request(
            self.endpoint,
            json.dumps({"model": self.model, "text": text}).encode("utf-8"),
            self.headers,
            method="POST",
        )
        try:
            with self.opener.open(req, timeout=TIMEOUT) as r:
                body = json.loads(r.read())
        except urllib.error.HTTPError as e:
            code = _api_code(e.read() or b"")
            e.close()
            if self._key in code:
                code = ""
            return None, (e.code == 429 or e.code >= 500, f"http {e.code}{f' {code}' if code else ''}")
        except TimeoutError:
            return None, (True, "timeout")
        except urllib.error.URLError as e:
            if isinstance(e.reason, TimeoutError):
                return None, (True, "timeout")
            return None, (True, f"connection error {type(e.reason).__name__}")
        except (ConnectionError, ValueError) as e:
            return None, (True, f"connection error {type(e).__name__}")
        dets = body.get("detections") if isinstance(body, dict) else None
        if not isinstance(dets, list):
            return None, (False, "response without detections")
        spans = []
        for d in dets:
            a, b = (d.get("start"), d.get("end")) if isinstance(d, dict) else (None, None)
            if type(a) is not int or type(b) is not int or not 0 <= a < b <= len(text):
                return None, (False, "detection offsets outside the row")
            label = d.get("type")
            spans.append({"start": a, "end": b, "label": label if isinstance(label, str) and label else "PII"})
        with self.lock:
            if isinstance(body.get("model"), str):
                self.versions.add(body["model"])
            self.scores_seen += sum(isinstance(d, dict) and "score" in d for d in dets)
        return spans, None

    def row(self, text, sleep=time.sleep):
        """Spans, ms of the last attempt (backoff excluded) and err for one row."""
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
        return [], ms, f"{msg} after {len(BACKOFF)} retries"


def previous(out, digest, model, url):
    """Rows of an earlier run on the same text, model and URL that have spans and no err."""
    if not out.exists():
        return {}, set()
    try:
        lines = out.read_text(encoding="utf-8").splitlines()
        meta = json.loads(lines[0])["meta"]
    except (ValueError, KeyError, IndexError, TypeError):
        return {}, set()
    if not isinstance(meta, dict) or (meta.get("bench_sha256"), meta.get("revision"), meta.get("api_url")) != (digest, model, url):
        return {}, set()
    done = {}
    for line in lines[1:]:
        try:
            o = json.loads(line)
            if isinstance(o.get("spans"), list) and not o.get("err"):
                done[o["id"]] = o
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
    versions = meta.get("detector_versions") or [meta.get("detector_version")]
    return done, {v for v in versions if isinstance(v, str) and v} if done else set()


def run(bench, client, url, model, workers, resume):
    src = ROOT / "BENCH" / bench / "bench.csv"
    rows = list(csv.DictReader(src.open(newline="", encoding="utf-8")))
    digest = bench_sha256(src)
    out = ROOT / "RESULTS" / bench / f"pred.{NAME}.jsonl"
    done, old_versions = previous(out, digest, model, url) if resume else ({}, set())
    client.versions = set()
    todo = [r for r in rows if r["id"] not in done]
    started, t0 = time.gmtime(), time.perf_counter()
    stop = threading.Event()

    def one(r):
        if stop.is_set():
            raise Fatal("stopped")
        try:
            spans, ms, err = client.row(r["text"])
        except Fatal:
            stop.set()
            raise
        return {"id": r["id"], "spans": spans, "ms": ms, "err": err}

    with ThreadPoolExecutor(max_workers=workers) as pool:
        new = dict(zip((r["id"] for r in todo), pool.map(one, todo), strict=True))
    el = time.perf_counter() - t0
    res = [done.get(r["id"]) or new[r["id"]] for r in rows]
    nchars = sum(len(r["text"]) for r in rows)
    errs = sum(1 for o in res if o["err"])
    versions = sorted(client.versions | old_versions) or [model]
    m = machine()
    meta = {
        "name": NAME,
        "repo": f"{DEFAULT_URL} (public API)" if url == DEFAULT_URL else f"{url} (API)",
        "api_url": url,
        "revision": model,
        "detector_version": "+".join(versions),
        "detector_versions": versions,
        "family": "api",
        "protocol": PROTOCOL,
        "bench": bench,
        "bench_sha256": digest,
        **m,
        "device": "remote API (hosted)",
        "gpu": None,
        "threads": None,
        "batch": 1,
        "chunk": None,
        "chunk_mode": "none",
        "normalize": False,
        "threshold": None,
        "labels": None,
        "versions": {
            "python": platform.python_version(),
            "adapter_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        },
        "rows": len(rows),
        "chars": nchars,
        "resumed_rows": len(rows) - len(todo),
        "sent_rows": len(todo),
        "elapsed_s": round(el, 1),
        "rows_per_s": round(len(todo) / el, 2) if el else None,
        "chars_per_s": round(sum(len(r["text"]) for r in todo) / el, 1) if el else None,
        "errors": errs,
        "started_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", started),
        "finished_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        fh.write(json.dumps({"meta": meta}, ensure_ascii=False) + "\n")
        for o in res:
            fh.write(json.dumps(o, ensure_ascii=False) + "\n")
    tmp.replace(out)
    by = {}
    for o in res:
        for s in o["spans"]:
            by[s["label"]] = by.get(s["label"], 0) + 1
    print(f"{NAME}/{bench}: {len(rows)} rows ({len(todo)} sent), findings {sum(by.values())}, errors {errs}, {el:.1f}s -> {out}")
    if errs:
        kinds = {}
        for o in res:
            if o["err"]:
                kinds[o["err"]] = kinds.get(o["err"], 0) + 1
        print("   errors: " + ", ".join(f"{k} x{v}" for k, v in sorted(kinds.items(), key=lambda x: -x[1])))
    if client.scores_seen:
        print(f"   the API returned a score on {client.scores_seen} detections; ignored (final detections)")
    if len(versions) > 1:
        print(f"   the API returned more than one model version in this file: {', '.join(versions)}; rerun without --resume", file=sys.stderr)
        return errs + 1
    return errs


def main(argv):
    resume = "--resume" in argv
    benches = [a for a in argv if a != "--resume"]
    if not benches or any(a.startswith("-") or Path(a).name != a for a in benches):
        print("usage: run_zubriq.py <dataset> [<dataset> ...] [--resume]", file=sys.stderr)
        return 2
    url = os.environ.get("ZUBRIQ_PII_API_URL") or DEFAULT_URL
    if not check_url(url):
        print("ZUBRIQ_PII_API_URL must start with https:// (http only for localhost or 127.0.0.1)", file=sys.stderr)
        return 2
    key = os.environ.get("ZUBRIQ_PII_API_KEY")
    if not key:
        print("ZUBRIQ_PII_API_KEY is not set. Request an evaluation key from ZuBrIQ (zubriq.ai).", file=sys.stderr)
        return 2
    model = os.environ.get("ZUBRIQ_PII_MODEL") or DEFAULT_MODEL
    workers = machine()["workers"]
    if workers < 1:
        print("W must be at least 1", file=sys.stderr)
        return 2
    client = Client(url, key, model)
    errs = 0
    for bench in benches:
        if not (ROOT / "BENCH" / bench / "bench.csv").exists():
            print(f"{bench}: no bench.csv under {ROOT / 'BENCH'}", file=sys.stderr)
            return 2
        try:
            errs += run(bench, client, url, model, workers, resume)
        except Fatal as e:
            print(f"{bench}: {e}", file=sys.stderr)
            return 2
    return 1 if errs else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
