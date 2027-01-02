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
import re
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
V2_NAMES = {'everyday': 'opami-protect-v2', 'precise': 'opami-protect-v2-precise', 'cautious': 'opami-protect-v2-cautious'}
TINY_TYPES = {'types': ['contact.phone', 'person.name.first', 'person.name.last', 'time.clock', 'time.date.absolute'],
              'datasets': {'tiny': ['person.name.last', 'contact.phone', 'person.name.first']}}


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
        self.bodies = []
        self.active = self.peak = 0
        self.lock = threading.Lock()
        stub = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                with stub.lock:
                    stub.calls += 1
                    stub.bodies.append(body)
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


def detections(*spans, **extra):
    """An answer with one detection per (start, end, type)."""
    return lambda body: (200, {'model': body['model'], 'detections': [{'start': a, 'end': b, 'type': t} for a, b, t in spans], **extra})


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

    def adapter(self, url, *args, key=DUMMY, workers=None, model=None, types=None):
        env = {k: v for k, v in os.environ.items() if k not in ('W', 'OPAMI_API_KEY', 'OPAMI_API_URL', 'OPAMI_MODEL')}
        env['BENCHMARK_DATA'] = str(self.dir)
        if url is not None:
            env['OPAMI_API_URL'] = url
        if key is not None:
            env['OPAMI_API_KEY'] = key
        if workers is not None:
            env['W'] = str(workers)
        if model is not None:
            env['OPAMI_MODEL'] = model
        module = load_adapter()
        module.ROOT = self.dir
        if types is not None:
            module.TYPES = self.dir / 'types.json'
            module.TYPES.write_text(json.dumps(types))
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, env, clear=True), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = module.main(['tiny', *args])
        return code, out.getvalue() + err.getvalue()

    def v2(self, url, *args, types=TINY_TYPES):
        return self.adapter(url, *args, model='protect-v2', types=types)

    def pred_path(self, name='opami-protect'):
        return self.dir / 'RESULTS' / 'tiny' / f'pred.{name}.jsonl'

    def pred(self, name='opami-protect'):
        lines = self.pred_path(name).read_text().splitlines()
        return json.loads(lines[0])['meta'], [json.loads(line) for line in lines[1:]]

    def evaluate(self, name='opami-protect'):
        env = {k: v for k, v in os.environ.items() if k not in ('ALLOW_ERR', 'ALLOW_STALE', 'THRESH')}
        return subprocess.run(
            [sys.executable, 'scripts/evaluate.py', '--data', str(self.dir), '--dataset', 'tiny', '--model', name],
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

    # protect-v1 stays as published

    def test_v1_request_and_output_are_unchanged(self):
        write_set(self.dir, ONE_ROW + [('long', 'x' * 20_001, [])])
        both = detections((5, 9, 'person.name.first'), (10, 15, 'person.name.last'), (19, 27, 'time.clock'))
        stub = self.stub([lambda body: (413, {'error': {'code': 'text_too_long'}}) if len(body['text']) > 20_000 else both(body)])
        self.assertEqual(self.adapter(stub.url)[0], 1)
        self.assertEqual(stub.bodies, [{'model': 'protect-v1', 'text': TEXT}, {'model': 'protect-v1', 'text': 'x' * 20_001}])
        meta, rows = self.pred()
        self.assertEqual(rows[0]['spans'], [{'start': 5, 'end': 9, 'label': 'person.name.first'}, {'start': 10, 'end': 15, 'label': 'person.name.last'},
                                            {'start': 19, 'end': 27, 'label': 'time.clock'}])
        self.assertEqual((rows[1]['spans'], rows[1]['err']), ([], 'http 413 text_too_long'))
        self.assertEqual((meta['labels'], meta['chunk'], meta['chunk_mode']), (None, None, 'none'))
        self.assertFalse({'setting', 'excluded', 'types_sha256', 'long_rows', 'sent_requests', 'spans'} & set(meta))

    def test_setting_is_refused_for_v1(self):
        write_set(self.dir, ONE_ROW)
        self.assertEqual(self.adapter('https://example.invalid', '--setting', 'precise', key=None)[0], 2)

    # protect-v2

    def test_v2_each_setting_has_its_own_name_and_file(self):
        write_set(self.dir, ONE_ROW)
        for setting, name in V2_NAMES.items():
            with self.subTest(setting=setting):
                stub = self.stub([detections((5, 9, 'person.name.first'), (9, 15, 'person.name.last'))])
                self.assertEqual(self.v2(stub.url, '--setting', setting)[0], 0)
                self.assertEqual(stub.bodies, [{'model': 'protect-v2', 'text': TEXT, 'setting': setting,
                                                'exclude': ['time.clock', 'time.date.absolute']}])
                meta, rows = self.pred(name)
                self.assertEqual((meta['name'], meta['revision'], meta['setting']), (name, 'protect-v2', setting))
                self.assertEqual(meta['labels'], sorted(TINY_TYPES['datasets']['tiny']))
                self.assertEqual(rows[0]['spans'], [{'start': 5, 'end': 15, 'label': 'PII'}])
                result = self.evaluate(name)
                self.assertEqual(result.returncode, 0, result.stderr)
                body = json.loads(result.stdout)
                self.assertEqual((body['fully_hidden'], body['char_fp'], body['train']), (1, 0, False))
        self.assertFalse(self.pred_path().exists())

    def test_v2_default_setting_is_everyday(self):
        write_set(self.dir, ONE_ROW)
        stub = self.stub([detections()])
        self.assertEqual(self.v2(stub.url)[0], 0)
        self.assertEqual(stub.bodies[0]['setting'], 'everyday')
        self.assertTrue(self.pred_path('opami-protect-v2').exists())

    def test_v2_unknown_setting_is_refused(self):
        write_set(self.dir, ONE_ROW)
        for args in (('--setting', 'other'), ('--setting',)):
            with self.subTest(args=args):
                self.assertEqual(self.v2('https://example.invalid', *args)[0], 2)

    def test_v2_merges_and_drops_types_that_were_not_asked(self):
        write_set(self.dir, ONE_ROW)
        stub = self.stub([detections((19, 27, 'contact.phone'), (5, 9, 'person.name.first'), (7, 15, 'person.name.last'),
                                     (0, 4, 'time.clock'), (16, 18, 'some.new_type'))])
        code, output = self.v2(stub.url)
        self.assertEqual(code, 0)
        self.assertIn('2 detections of a type outside the list', output)
        _, rows = self.pred('opami-protect-v2')
        self.assertEqual(rows[0]['spans'], [{'start': 5, 'end': 15, 'label': 'PII'}, {'start': 19, 'end': 27, 'label': 'PII'}])

    def test_v2_keeps_a_place_whose_type_is_unknown(self):
        write_set(self.dir, ONE_ROW)
        stub = self.stub([detections((5, 9, 'person.name.first'), (12, 15, 'unknown'), (0, 4, 'time.clock'))])
        code, output = self.v2(stub.url)
        self.assertEqual(code, 0)
        self.assertIn('1 detections of a type outside the list', output)
        _, rows = self.pred('opami-protect-v2')
        self.assertEqual(rows[0]['spans'], [{'start': 5, 'end': 9, 'label': 'PII'}, {'start': 12, 'end': 15, 'label': 'PII'}])

    def test_v2_answer_without_type_or_with_another_setting_is_error(self):
        write_set(self.dir, ONE_ROW)
        for step, err in ((detections((5, 15, None)), 'detection without a type'), (detections(setting='precise'), 'answered with another setting')):
            with self.subTest(err=err):
                self.assertEqual(self.v2(self.stub([step]).url)[0], 1)
                self.assertEqual(self.pred('opami-protect-v2')[1][0]['err'], err)

    def test_v2_needs_a_type_list_that_fits(self):
        write_set(self.dir, ONE_ROW)
        many = [f'made.up_{i}' for i in range(201)]
        for types in ({'types': ['a'], 'datasets': {}}, {'types': ['a'], 'datasets': {'tiny': ['b']}},
                      {'types': ['a', *many], 'datasets': {'tiny': ['a']}}):
            with self.subTest(types=len(types['types'])):
                stub = self.stub([detections()])
                self.assertEqual(self.v2(stub.url, types=types)[0], 2)
                self.assertEqual(stub.calls, 0)

    def test_v2_resume_needs_the_same_types(self):
        write_set(self.dir, ONE_ROW)
        stub = self.stub([detections()])
        self.assertEqual(self.v2(stub.url)[0], 0)
        self.assertEqual(self.v2(stub.url, '--resume')[0], 0)
        self.assertEqual(stub.calls, 1)
        self.v2(stub.url, '--resume', types={**TINY_TYPES, 'datasets': {'tiny': ['contact.phone']}})
        self.assertEqual(stub.calls, 2)

    def test_v2_long_row_in_pieces(self):
        rx = re.compile(r'Name[0-9]+')
        find = lambda body: detections(*[(*m.span(), 'person.name.last') for m in rx.finditer(body['text'])])(body)
        for shift in range(0, 12, 3):  # the cuts fall on different places of a name
            with self.subTest(shift=shift):
                text = '.' * shift + ' '.join(f'Name{i:06d}' for i in range(4000))
                gold = [{'start': m.start(), 'end': m.end(), 'type': 'PERSON'} for m in rx.finditer(text)]
                write_set(self.dir, [('long', text, gold), ('limit', 'x' * 20_000, [])])
                stub = self.stub([find])
                self.assertEqual(self.v2(stub.url)[0], 0)
                sizes = [len(body['text']) for body in stub.bodies]
                self.assertEqual(sizes, [20_000, 20_000, len(text) - 38_000, 20_000])
                meta, rows = self.pred('opami-protect-v2')
                self.assertEqual([(s['start'], s['end']) for s in rows[0]['spans']], [m.span() for m in rx.finditer(text)])
                self.assertEqual((meta['long_rows'], meta['sent_requests'], meta['sent_rows'], meta['chunk']), (1, 4, 2, 20_000))
        body = json.loads(self.evaluate('opami-protect-v2').stdout)
        self.assertEqual((body['fully_hidden'], body['char_fp'], body['char_fn']), (body['gold_spans'], 0, 0))

    def test_v2_model_time_is_saved_per_row(self):
        write_set(self.dir, [('long', 'x' * 30_000, []), ('short', 'x', [])])
        self.assertEqual(self.v2(self.stub([detections(model_ms=7)]).url)[0], 0)
        meta, rows = self.pred('opami-protect-v2')
        self.assertEqual([r['model_ms'] for r in rows], [14, 7])  # two pieces, one piece
        self.assertEqual((meta['model_ms_rows'], meta['model_ms_p50'], meta['model_ms_p95']), (2, 14, 14))

    def test_v2_answer_without_model_time_is_not_an_error(self):
        write_set(self.dir, ONE_ROW)
        self.assertEqual(self.v2(self.stub([detections()]).url)[0], 0)
        meta, rows = self.pred('opami-protect-v2')
        self.assertIsNone(rows[0]['model_ms'])
        self.assertNotIn('model_ms_p50', meta)

    def test_v2_long_detection_across_the_cut_stays_whole(self):
        text = 'a' * 18_000 + 'K' * 3_000 + 'a' * 5_000
        write_set(self.dir, [('long', text, [])])

        def key(body):
            a, b = body['text'].find('K'), body['text'].rfind('K') + 1
            return detections((a, b, 'contact.phone'))(body)
        self.assertEqual(self.v2(self.stub([key]).url)[0], 0)
        self.assertEqual(self.pred('opami-protect-v2')[1][0]['spans'], [{'start': 18_000, 'end': 21_000, 'label': 'PII'}])

    def test_v2_failed_piece_fails_the_row(self):
        write_set(self.dir, [('long', 'x' * 30_000, [])])
        stub = self.stub([detections((0, 5, 'contact.phone')), (400, {'error': {'code': 'invalid_request'}})])
        self.assertEqual(self.v2(stub.url)[0], 1)
        row = self.pred('opami-protect-v2')[1][0]
        self.assertEqual((row['spans'], row['err']), ([], 'http 400 invalid_request'))

    def test_v2_type_lists_in_the_repository(self):
        adapter = load_adapter()
        lists = json.loads(adapter.TYPES.read_text())
        catalog = {d['id']: d for d in json.loads((ROOT / 'datasets' / 'catalog.json').read_text())}
        self.assertEqual(set(lists['datasets']), set(catalog))
        for name, types in lists['datasets'].items():
            self.assertEqual(types, sorted(set(types)), name)
            scope = adapter.scope_of(name, 'everyday')
            self.assertEqual(sorted(scope['types'] + scope['exclude']), lists['types'], name)
        # secrets-rules has the one label SECRET, like the other secret sets, and gets the same list.
        self.assertEqual(catalog['secrets-rules']['groups'], catalog['secrets-issues']['groups'])
        self.assertEqual(lists['datasets']['secrets-rules'], lists['datasets']['secrets-issues'])


if __name__ == '__main__':
    unittest.main()
