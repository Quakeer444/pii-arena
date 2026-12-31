"""Synthetic reproduction of the ZuBrIQ PII Hosted API adapter.

A local stub on 127.0.0.1 answers /v1/pii/detect; nothing leaves the machine.
"""
import contextlib
import csv
import http.server
import importlib.util
import io
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
DUMMY = "synthetic-credential-for-the-stub"
TEXT = "Call Anna Smith at 555-0100."
NAME = (5, 15)


def load_adapter():
    spec = importlib.util.spec_from_file_location("run_zubriq_under_test", ROOT / "benchmark" / "run_zubriq.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.BACKOFF = (0,) * len(module.BACKOFF)
    return module


def write_set(directory, rows):
    bench = directory / "BENCH" / "tiny"
    bench.mkdir(parents=True, exist_ok=True)
    with (bench / "bench.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(["id", "domain", "text", "entities"])
        for rid, text, ents in rows:
            writer.writerow([rid, "demo", text, json.dumps(ents)])
    (bench / "meta.json").write_text(
        json.dumps({"lang": "en", "kind": "pii", "source": "synthetic adapter check", "groups": {"PERSON": "PERSON"}}),
        encoding="utf-8",
    )


class Stub:
    def __init__(self, steps, delay=0.0):
        self.steps, self.delay, self.calls, self.auth = list(steps), delay, 0, []
        self.lock = threading.Lock()
        stub = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                with stub.lock:
                    stub.calls += 1
                    stub.auth.append(self.headers.get("Authorization"))
                    step = stub.steps.pop(0) if len(stub.steps) > 1 else stub.steps[0]
                time.sleep(stub.delay)
                status, payload = step(body) if callable(step) else step
                if status in (301, 302, 307, 308):
                    self.send_response(status)
                    self.send_header("Location", "http://127.0.0.1:9/elsewhere")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                data = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class TestRunZubriq(unittest.TestCase):
    def test_check_url_safety(self):
        mod = load_adapter()
        self.assertTrue(mod.check_url("https://api.zubriq.ai"))
        self.assertTrue(mod.check_url("http://127.0.0.1:4003"))
        self.assertTrue(mod.check_url("http://localhost:4003"))
        self.assertFalse(mod.check_url("http://api.zubriq.ai"))
        self.assertFalse(mod.check_url("ftp://api.zubriq.ai"))

    def test_refuses_redirect(self):
        mod = load_adapter()
        stub = Stub([(302, {})])
        try:
            client = mod.Client(stub.url, DUMMY, "zubriq-pii-v1")
            with self.assertRaises(mod.Fatal):
                client.row(TEXT)
        finally:
            stub.close()

    def test_retries_429_and_validates_offsets(self):
        mod = load_adapter()
        stub = Stub(
            [
                (429, {"error": {"code": "rate_limited"}}),
                (200, {"model": "zubriq-pii-v1", "detections": [{"start": NAME[0], "end": NAME[1], "type": "NAME"}]}),
            ]
        )
        try:
            client = mod.Client(stub.url, DUMMY, "zubriq-pii-v1")
            spans, _ms, err = client.row(TEXT)
            self.assertIsNone(err)
            self.assertEqual(spans, [{"start": NAME[0], "end": NAME[1], "label": "NAME"}])
            self.assertEqual(stub.calls, 2)
            self.assertEqual(stub.auth[0], f"Bearer {DUMMY}")
        finally:
            stub.close()

    def test_key_not_echoed_in_error(self):
        mod = load_adapter()
        stub = Stub([(401, {"error": {"code": DUMMY}})])
        try:
            client = mod.Client(stub.url, DUMMY, "zubriq-pii-v1")
            spans, _ms, err = client.row(TEXT)
            self.assertEqual(spans, [])
            self.assertIsNotNone(err)
            self.assertNotIn(DUMMY, err)
        finally:
            stub.close()

    def test_invalid_offsets_recorded_as_error(self):
        mod = load_adapter()
        stub = Stub([(200, {"model": "zubriq-pii-v1", "detections": [{"start": 0, "end": 9999, "type": "NAME"}]})])
        try:
            client = mod.Client(stub.url, DUMMY, "zubriq-pii-v1")
            spans, _ms, err = client.row(TEXT)
            self.assertEqual(spans, [])
            self.assertEqual(err, "detection offsets outside the row")
        finally:
            stub.close()

    def test_full_run_and_resume(self):
        mod = load_adapter()
        stub = Stub(
            [
                (500, {"error": {"code": "backend_unavailable"}}),
                (500, {"error": {"code": "backend_unavailable"}}),
                (500, {"error": {"code": "backend_unavailable"}}),
                (500, {"error": {"code": "backend_unavailable"}}),
                (500, {"error": {"code": "backend_unavailable"}}),
                (500, {"error": {"code": "backend_unavailable"}}),
                (200, {"model": "zubriq-pii-v1", "detections": [{"start": NAME[0], "end": NAME[1], "type": "NAME"}]}),
            ]
        )
        try:
            with tempfile.TemporaryDirectory() as tmp:
                ws = Path(tmp)
                write_set(ws, [("r1", TEXT, [{"start": NAME[0], "end": NAME[1], "type": "PERSON"}])])
                mod.ROOT = ws
                env = {"ZUBRIQ_PII_API_URL": stub.url, "ZUBRIQ_PII_API_KEY": DUMMY, "W": "1"}
                with mock.patch.dict(os.environ, env, clear=False), contextlib.redirect_stdout(io.StringIO()):
                    rc1 = mod.main(["tiny"])
                self.assertEqual(rc1, 1)
                with mock.patch.dict(os.environ, env, clear=False), contextlib.redirect_stdout(io.StringIO()):
                    rc2 = mod.main(["tiny", "--resume"])
                self.assertEqual(rc2, 0)
                out = ws / "RESULTS" / "tiny" / "pred.zubriq-pii.jsonl"
                lines = out.read_text(encoding="utf-8").splitlines()
                meta = json.loads(lines[0])["meta"]
                row = json.loads(lines[1])
                self.assertEqual(meta["errors"], 0)
                self.assertEqual(meta["revision"], "zubriq-pii-v1")
                self.assertEqual(row["spans"], [{"start": NAME[0], "end": NAME[1], "label": "NAME"}])
        finally:
            stub.close()


if __name__ == "__main__":
    unittest.main()
