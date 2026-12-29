"""Synthetic reproduction of the Opami Protect API adapter.

A local stub on 127.0.0.1 answers /v1/detect; nothing leaves the machine. The
fabricated `tiny` set follows tests/test_evaluate_strict.py.
"""
import contextlib
import csv
import http.server
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
DUMMY = 'synthetic-credential-for-the-stub'
TEXT = 'Call Anna Smith at 555-0100.'
NAME = (5, 15)


def load_adapter():
    spec = importlib.util.spec_from_file_location('run_opami_under_test', ROOT / 'benchmark' / 'run_opami.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.BACKOFF = (0,) * len(module.BACKOFF)
    return module


def write_set(directory, rows):
    bench = directory / 'BENCH' / 'tiny'
    bench.mkdir(parents=True, exist_ok=True)
    with (bench / 'bench.csv').open('w', newline='') as stream:
        writer = csv.writer(stream)
        writer.writerow(['id', 'domain', 'text', 'entities'])
        for rid, text, ents in rows:
            writer.writerow([rid, 'demo', text, json.dumps(ents)])
    (bench / 'meta.json').write_text(json.dumps({
        'lang': 'en', 'kind': 'pii', 'source': 'synthetic adapter check', 'groups': {'PERSON': 'PERSON'}}))


ONE_ROW = [('one', TEXT, [{'start': NAME[0], 'end': NAME[1], 'type': 'PERSON'}])]


class Stub:
    """Answers /v1/detect from a list of (status, body) steps; the last step repeats."""

    def __init__(self, steps, delay=0.0):
        self.steps, self.delay, self.calls, self.auth, self.agents = list(steps), delay, 0, [], []
        self.active = self.peak = 0
        self.lock = threading.Lock()
        stub = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                with stub.lock:
                    stub.calls += 1
                    stub.auth.append(self.headers.get('Authorization'))
                    stub.agents.append(self.headers.get('User-Agent'))
                    stub.active += 1
                    stub.peak = max(stub.peak, stub.active)
                    step = stub.steps.pop(0) if len(stub.steps) > 1 else stub.steps[0]
                time.sleep(stub.delay)
                with stub.lock:
                    stub.active -= 1
                status, payload = step(body) if callable(step) else step
                if status in (301, 302, 307, 308):
                    self.send_response(status)
                    self.send_header('Location', 'http://127.0.0.1:9/elsewhere')
                    self.send_header('Content-Length', '0')
                    self.end_headers()
                    return
                data = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        self.server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.url = f'http://127.0.0.1:{self.server.server_address[1]}'
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def found(body, score=None):
    det = {'text': body['text'][NAME[0]:NAME[1]], 'type': 'person.name.full', 'start': NAME[0], 'end': NAME[1], 'entity_id': 'e1'}
    if score is not None:
        det['score'] = score
    return 200, {'request_id': 'r', 'model': body['model'], 'detections': [det]}


class AdapterTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.stubs = []

    def tearDown(self):
        for stub in self.stubs:
            stub.close()
        self.tmp.cleanup()

    def stub(self, steps, delay=0.0):
        stub = Stub(steps, delay)
        self.stubs.append(stub)
        return stub

    def adapter(self, url, *args, key=DUMMY, workers=None):
        env = {k: v for k, v in os.environ.items() if k not in ('W', 'OPAMI_API_KEY', 'OPAMI_API_URL', 'OPAMI_MODEL')}
        env['BENCHMARK_DATA'] = str(self.dir)
        if url is not None:
            env['OPAMI_API_URL'] = url
        if key is not None:
            env['OPAMI_API_KEY'] = key
        if workers is not None:
            env['W'] = str(workers)
        module = load_adapter()
        module.ROOT = self.dir
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, env, clear=True), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = module.main(['tiny', *args])
        return code, out.getvalue() + err.getvalue()

    def pred_path(self):
        return self.dir / 'RESULTS' / 'tiny' / 'pred.opami-protect.jsonl'

    def pred(self):
        lines = self.pred_path().read_text().splitlines()
        return json.loads(lines[0])['meta'], [json.loads(line) for line in lines[1:]]

    def evaluate(self):
        env = {k: v for k, v in os.environ.items() if k not in ('ALLOW_ERR', 'ALLOW_STALE', 'THRESH')}
        return subprocess.run(
            [sys.executable, 'scripts/evaluate.py', '--data', str(self.dir), '--dataset', 'tiny', '--model', 'opami-protect'],
            cwd=ROOT, capture_output=True, text=True, env=env)

    def test_happy_path_strict_evaluate(self):
        write_set(self.dir, ONE_ROW)
        stub = self.stub([found])
        code, _ = self.adapter(stub.url)
        self.assertEqual(code, 0)
        meta, rows = self.pred()
        self.assertEqual(rows, [{'id': 'one', 'spans': [{'start': 5, 'end': 15, 'label': 'person.name.full'}], 'ms': rows[0]['ms'], 'err': None}])
        self.assertEqual(stub.auth, [f'Bearer {DUMMY}'])
        # The public API sits behind a firewall that refuses urllib's default User-Agent (HTTP 403).
        self.assertEqual(stub.agents, [load_adapter().USER_AGENT])
        self.assertNotIn('Python-urllib', stub.agents[0])
        for field, value in {'name': 'opami-protect', 'family': 'api', 'revision': 'protect-v1', 'detector_version': 'protect-v1',
                             'protocol': 1, 'device': 'remote API (hosted)', 'gpu': None, 'threads': None, 'batch': 1,
                             'chunk': None, 'chunk_mode': 'none', 'normalize': False, 'threshold': None, 'labels': None,
                             'rows': 1, 'chars': len(TEXT), 'errors': 0}.items():
            self.assertEqual(meta[field], value, field)
        for field in ('bench', 'bench_sha256', 'cpu', 'host', 'workers', 'repo', 'elapsed_s', 'rows_per_s', 'chars_per_s',
                      'started_utc', 'finished_utc'):
            self.assertIn(field, meta)
        self.assertEqual(set(meta['versions']), {'python', 'adapter_sha256'})
        result = self.evaluate()
        self.assertEqual(result.returncode, 0, result.stderr)
        body = json.loads(result.stdout)
        self.assertEqual((body['missed'], body['gold_spans'], body['fully_hidden'], body['legacy']), (0, 1, 1, False))

    def test_low_score_is_not_written_and_counts(self):
        write_set(self.dir, ONE_ROW)
        stub = self.stub([lambda body: found(body, score=0.3)])
        code, output = self.adapter(stub.url)
        self.assertEqual(code, 0)
        meta, rows = self.pred()
        self.assertNotIn('score', rows[0]['spans'][0])
        self.assertIsNone(meta['threshold'])
        self.assertIn('ignored', output)
        result = self.evaluate()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['missed'], 0)

    def test_workers_match_pool(self):
        rows = [(f'r{i}', TEXT, []) for i in range(9)]
        for workers, expect in ((None, 1), (3, 3)):
            with self.subTest(W=workers):
                write_set(self.dir, rows)
                stub = self.stub([(200, {'model': 'protect-v1', 'detections': []})], delay=0.3)
                code, _ = self.adapter(stub.url, workers=workers)
                self.assertEqual(code, 0)
                meta, _ = self.pred()
                self.assertEqual(meta['workers'], expect)
                self.assertEqual(stub.peak, expect)

    def test_retry_500_then_200(self):
        write_set(self.dir, ONE_ROW)
        stub = self.stub([(500, {'error': {'code': 'internal'}}), found])
        code, _ = self.adapter(stub.url)
        self.assertEqual(code, 0)
        self.assertEqual(stub.calls, 2)
        _, rows = self.pred()
        self.assertIsNone(rows[0]['err'])
        self.assertEqual(len(rows[0]['spans']), 1)
        self.assertEqual(self.evaluate().returncode, 0)

    def test_retries_run_out_then_resume(self):
        write_set(self.dir, ONE_ROW + [('two', 'Nothing here.', [])])
        failing = self.stub([(500, {'error': {'code': 'internal'}})])
        code, _ = self.adapter(failing.url)
        self.assertEqual(code, 1)
        _, rows = self.pred()
        self.assertEqual(failing.calls, 12)
        for row in rows:
            self.assertEqual(row['spans'], [])
            self.assertEqual(row['err'], 'http 500 internal after 5 retries')
        result = self.evaluate()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('err 2', result.stderr)
        failing.steps, failing.calls = [lambda body: found(body) if 'Anna' in body['text'] else (200, {'model': body['model'], 'detections': []})], 0
        code, _ = self.adapter(failing.url, '--resume')
        self.assertEqual(code, 0)
        self.assertEqual(failing.calls, 2)
        result = self.evaluate()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['missed'], 0)

    def test_resume_keeps_good_rows(self):
        write_set(self.dir, ONE_ROW + [('two', 'Nothing here.', [])])
        first = self.stub([lambda body: (400, {'error': {'code': 'bad'}}) if 'Anna' in body['text'] else (200, {'model': body['model'], 'detections': []})])
        self.assertEqual(self.adapter(first.url)[0], 1)
        first.steps, first.calls = [found], 0
        self.assertEqual(self.adapter(first.url, '--resume')[0], 0)
        self.assertEqual(first.calls, 1)
        meta, rows = self.pred()
        self.assertEqual((meta['resumed_rows'], meta['sent_rows'], meta['errors']), (1, 1, 0))
        third = self.stub([found])
        self.assertEqual(self.adapter(third.url, '--resume')[0], 1)  # another URL: nothing is kept
        self.assertEqual(third.calls, 2)
        self.assertEqual([r['id'] for r in rows], ['one', 'two'])

    def test_detector_version_is_recorded(self):
        write_set(self.dir, ONE_ROW)
        stub = self.stub([found])
        self.assertEqual(self.adapter(stub.url)[0], 0)
        meta, _ = self.pred()
        self.assertEqual((meta['detector_version'], meta['detector_versions']), ('protect-v1', ['protect-v1']))

    def test_two_versions_are_listed_and_fail(self):
        write_set(self.dir, ONE_ROW + [('two', 'Nothing here.', [])])
        stub = self.stub([lambda body: (200, {'model': 'protect-v1' if 'Anna' in body['text'] else 'protect-v1.1', 'detections': []})])
        code, output = self.adapter(stub.url)
        self.assertEqual(code, 1)
        self.assertIn('more than one model version', output)
        meta, _ = self.pred()
        self.assertEqual(meta['detector_versions'], ['protect-v1', 'protect-v1.1'])
        self.assertEqual(meta['detector_version'], 'protect-v1+protect-v1.1')

    def test_resume_tolerates_corrupt_line(self):
        write_set(self.dir, ONE_ROW + [('two', 'Nothing here.', [])])
        stub = self.stub([lambda body: found(body) if 'Anna' in body['text'] else (200, {'model': body['model'], 'detections': []})])
        self.assertEqual(self.adapter(stub.url)[0], 0)
        lines = self.pred_path().read_text().splitlines()
        lines[1] = lines[1][:10]
        self.pred_path().write_text('\n'.join(lines) + '\n')
        stub.calls = 0
        self.assertEqual(self.adapter(stub.url, '--resume')[0], 0)
        self.assertEqual(stub.calls, 1)
        meta, rows = self.pred()
        self.assertEqual((meta['resumed_rows'], meta['sent_rows'], meta['detector_version']), (1, 1, 'protect-v1'))
        self.assertEqual([r['id'] for r in rows], ['one', 'two'])
        self.assertEqual(self.evaluate().returncode, 0)

    def test_400_is_row_error(self):
        write_set(self.dir, ONE_ROW)
        stub = self.stub([(400, {'error': {'code': 'invalid_request', 'message': TEXT}})])
        code, output = self.adapter(stub.url)
        self.assertEqual(code, 1)
        self.assertEqual(stub.calls, 1)
        _, rows = self.pred()
        self.assertEqual((rows[0]['spans'], rows[0]['err']), ([], 'http 400 invalid_request'))
        self.assertNotIn('Anna', rows[0]['err'])
        result = self.evaluate()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('err 1', result.stderr)

    def test_offsets_outside_row_are_error(self):
        write_set(self.dir, ONE_ROW)
        stub = self.stub([(200, {'model': 'protect-v1', 'detections': [{'type': 'x', 'start': 3, 'end': 999}]})])
        self.assertEqual(self.adapter(stub.url)[0], 1)
        _, rows = self.pred()
        self.assertEqual(rows[0]['err'], 'detection offsets outside the row')

    def test_non_https_refused_before_key(self):
        write_set(self.dir, ONE_ROW)
        for url in ('http://example.com', 'ftp://127.0.0.1', 'http://127.0.0.1.example.com'):
            with self.subTest(url=url):
                code, output = self.adapter(url, key=None)
                self.assertEqual(code, 2)
                self.assertIn('https', output)
        self.assertFalse(self.pred_path().exists())

    def test_missing_key(self):
        write_set(self.dir, ONE_ROW)
        code, output = self.adapter(None, key=None)
        self.assertEqual(code, 2)
        self.assertIn('OPAMI_API_KEY', output)

    def test_redirect_refused(self):
        write_set(self.dir, ONE_ROW)
        stub = self.stub([(307, None)])
        code, output = self.adapter(stub.url)
        self.assertEqual(code, 2)
        self.assertIn('redirect', output)
        self.assertEqual(stub.calls, 1)
        self.assertFalse(self.pred_path().exists())

    def test_key_absent_from_output(self):
        write_set(self.dir, ONE_ROW)
        stub = self.stub([(500, {'error': {'code': DUMMY}}), (401, {'error': DUMMY}), found])
        code, output = self.adapter(stub.url)
        self.assertEqual(code, 1)
        self.assertNotIn(DUMMY, self.pred_path().read_text())
        self.assertNotIn(DUMMY, output)
        stub.steps = [found]
        self.assertEqual(self.adapter(stub.url, '--resume')[0], 0)
        self.assertNotIn(DUMMY, self.pred_path().read_text())


if __name__ == '__main__':
    unittest.main()
