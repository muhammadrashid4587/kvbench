"""Tests for kvbench.compare and the --compare-file CLI mode."""

import json
import os
import socketserver
import tempfile
import threading
import unittest

from kvbench.bench import BenchmarkResult, Workload
from kvbench.cli import main
from kvbench.compare import compare_results, format_verdict, \
    load_baseline, load_history_baseline, workload_differences, \
    write_comparison_json, _per_op_deltas, _per_op_or_none, \
    _sweep_step_deltas, _sweep_steps_or_none
from kvbench.report import _per_op_delta_table_lines, _workload_dict, \
    render_json, render_markdown
from kvbench.stats import histogram


class _FakeRespHandler(socketserver.StreamRequestHandler):
    """Minimal RESP: SET/GET/INCR/DEL against the server's own dict."""

    def handle(self):
        store = self.server.store
        while True:
            line = self.rfile.readline()
            if not line:
                return
            if not line.startswith(b"*"):
                return
            nargs = int(line[1:-2])
            args = []
            for _ in range(nargs):
                length_line = self.rfile.readline()
                length = int(length_line[1:-2])
                args.append(self.rfile.read(length + 2)[:-2].decode())
            op = args[0].upper()
            if op == "SET":
                store[args[1]] = args[2]
                self.wfile.write(b"+OK\r\n")
            elif op == "GET":
                value = store.get(args[1])
                if value is None:
                    self.wfile.write(b"$-1\r\n")
                else:
                    raw = value.encode()
                    self.wfile.write(
                        f"${len(raw)}\r\n".encode() + raw + b"\r\n")
            elif op == "INCR":
                value = int(store.get(args[1], "0")) + 1
                store[args[1]] = str(value)
                self.wfile.write(f":{value}\r\n".encode())
            elif op == "DEL":
                removed = 1 if args[1] in store else 0
                store.pop(args[1], None)
                self.wfile.write(f":{removed}\r\n".encode())
            else:
                self.wfile.write(b"-ERR unknown command\r\n")
            self.wfile.flush()


class _FakeRespServer(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.store = {}


def _start_server():
    server = _FakeRespServer(("127.0.0.1", 0), _FakeRespHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


def _workload():
    return Workload(ops=100, clients=2, keys=10, value_size=8,
                    set_weight=50, get_weight=40, incr_weight=10)


def _result(name="cinder (127.0.0.1:6379)", latency_ns=100_000,
            elapsed_s=0.01, ops=100):
    return BenchmarkResult(
        name=name,
        ops=ops,
        elapsed_s=elapsed_s,
        errors=0,
        latencies_ns=[latency_ns] * ops,
    )


def _result_with_ops(name="cinder (127.0.0.1:6379)"):
    """A result with per-op latencies: 50 SETs at 0.1 ms and
    50 GETs at 0.2 ms, so its per-op histograms have something
    to draw."""
    by_op = {"SET": [100_000] * 50, "GET": [200_000] * 50}
    return BenchmarkResult(
        name=name,
        ops=100,
        elapsed_s=0.01,
        errors=0,
        latencies_ns=by_op["SET"] + by_op["GET"],
        latencies_by_op=by_op,
    )


def _result_with_op_errors(name="cinder (127.0.0.1:6379)"):
    """A result with per-op latencies and per-op errors: 50 SETs
    at 0.1 ms with 2 failed attempts, 50 GETs at 0.2 ms with 1
    failed attempt, so its per-op summaries carry error counts
    to compare."""
    by_op = {"SET": [100_000] * 50, "GET": [200_000] * 50}
    return BenchmarkResult(
        name=name,
        ops=103,
        elapsed_s=0.01,
        errors=3,
        latencies_ns=by_op["SET"] + by_op["GET"],
        latencies_by_op=by_op,
        errors_by_op={"SET": 2, "GET": 1},
    )


def _baseline_per_op_with_errors():
    """Baseline per-op stats with error counts: SET at 4,000
    ops/sec and p99 0.2 ms with 1 failed attempt, GET at 5,000
    ops/sec and p99 0.1 ms with none — both differ from the
    current run's, so a test can tell the two sides apart."""
    return {
        "SET": {"count": 50, "ops_per_sec": 4_000, "p50_ms": 0.2,
                "p99_ms": 0.2, "errors": 1},
        "GET": {"count": 50, "ops_per_sec": 5_000, "p50_ms": 0.1,
                "p99_ms": 0.1, "errors": 0},
    }


def _baseline_histograms():
    """Baseline per-op histograms: 50 SETs at 0.1 ms, 50 GETs at
    0.4 ms — the GET bucket differs from the current run's, so a
    test can tell the two blocks apart."""
    return {"SET": histogram([100_000] * 50),
            "GET": histogram([400_000] * 50)}


def _baseline_per_op():
    """Baseline per-op stats: SET at 4,000 ops/sec and p99 0.2 ms,
    GET at 5,000 ops/sec and p99 0.1 ms — both differ from the
    current run's, so a test can tell the deltas apart. The p50s
    match the p99s (single-value samples), so the best/worst
    histogram comparison table can tell the two sides apart too."""
    return {
        "SET": {"count": 50, "ops_per_sec": 4_000, "p50_ms": 0.2,
                "p99_ms": 0.2},
        "GET": {"count": 50, "ops_per_sec": 5_000, "p50_ms": 0.1,
                "p99_ms": 0.1},
    }


def _baseline_doc(name="cinder (127.0.0.1:6379)", ops_per_sec=10_000,
                  p99_ms=0.1, workload=None, generated="2026-11-23T00:00:00+00:00",
                  histograms_by_op=None, per_op=None, sweeps=None,
                  errors=0):
    result = {
        "name": name,
        "ops": 100,
        "elapsed_s": 0.01,
        "ops_per_sec": ops_per_sec,
        "errors": errors,
        "error_sample": "",
        "summary": {
            "count": 100,
            "mean_ms": p99_ms,
            "p50_ms": p99_ms,
            "p95_ms": p99_ms,
            "p99_ms": p99_ms,
            "min_ms": p99_ms,
            "max_ms": p99_ms,
        },
    }
    if histograms_by_op is not None:
        result["histograms_by_op"] = histograms_by_op
    if per_op is not None:
        result["per_op"] = per_op
    if sweeps is not None:
        # Sweep step lists, keyed like a JSON report carries
        # them per result ("keyspace_sweep", "client_sweep",
        # ...), so a test can give the baseline a sweep to
        # compare against.
        result.update(sweeps)
    return {
        "tool": "kvbench",
        "version": "0.13.0",
        "generated": generated,
        "command": "kvbench --ops 100 --clients 2",
        "workload": workload if workload is not None
        else _workload_dict(_workload()),
        "results": [result],
    }


class TestLoadBaseline(unittest.TestCase):
    def test_loads_a_report_written_by_kvbench(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "report.json")
            with open(path, "w", encoding="utf-8") as f:
                f.write(render_json([_result()], _workload(), "kvbench"))
            doc = load_baseline(path)
            self.assertEqual(doc["tool"], "kvbench")
            self.assertEqual(len(doc["results"]), 1)

    def test_missing_file(self):
        with self.assertRaises(ValueError) as ctx:
            load_baseline("/nonexistent/report.json")
        self.assertIn("not found", str(ctx.exception))

    def test_invalid_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "bad.json")
            with open(path, "w", encoding="utf-8") as f:
                f.write("{not json")
            with self.assertRaises(ValueError) as ctx:
                load_baseline(path)
            self.assertIn("not a readable JSON report",
                          str(ctx.exception))

    def test_not_a_kvbench_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "other.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"hello": "world"}, f)
            with self.assertRaises(ValueError) as ctx:
                load_baseline(path)
            self.assertIn("not a kvbench JSON report",
                          str(ctx.exception))

    def test_empty_results(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "empty.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"tool": "kvbench", "results": []}, f)
            with self.assertRaises(ValueError) as ctx:
                load_baseline(path)
            self.assertIn("no results", str(ctx.exception))


class TestLoadHistoryBaseline(unittest.TestCase):
    def _write_history(self, tmp, records):
        path = os.path.join(tmp, "history.jsonl")
        with open(path, "w", encoding="utf-8") as f:
            for record in records:
                f.write(json.dumps(record) + "\n")
        return path

    def _record(self, backend, ops_per_sec, p99_ms, timestamp,
                errors=0, workload=None, per_op=None, histograms=None,
                sweeps=None):
        record = {
            "tool": "kvbench",
            "version": "0.18.0",
            "timestamp": timestamp,
            "command": "kvbench --ops 100 --clients 2",
            "backend": backend,
            "ops": 100,
            "elapsed_s": 0.01,
            "ops_per_sec": ops_per_sec,
            "mean_ms": p99_ms,
            "p50_ms": p99_ms,
            "p95_ms": p99_ms,
            "p99_ms": p99_ms,
            "errors": errors,
            "workload": workload if workload is not None
            else _workload_dict(_workload()),
        }
        if per_op is not None:
            record["per_op"] = per_op
        if histograms is not None:
            record["histograms_by_op"] = histograms
        if sweeps is not None:
            record["sweeps"] = sweeps
        return record

    def _other_workload(self):
        # Same shape as the default workload, but 4 clients
        # instead of 2 — a different workload, so it must never
        # be picked as a baseline for the default one.
        return _workload_dict(Workload(
            ops=100, clients=4, keys=10, value_size=8,
            set_weight=50, get_weight=40, incr_weight=10))

    def _mixed_workload_history(self, tmp):
        cinder = "cinder (127.0.0.1:6379)"
        return self._write_history(tmp, [
            self._record(cinder, 8_000, 0.12,
                         "2026-11-21T10:00:00+00:00"),
            self._record(cinder, 9_000, 0.11,
                         "2026-11-22T10:00:00+00:00",
                         workload=self._other_workload()),
            self._record(cinder, 10_000, 0.10,
                         "2026-11-23T10:00:00+00:00",
                         workload=self._other_workload()),
        ])

    def _history_path(self, tmp):
        cinder = "cinder (127.0.0.1:6379)"
        return self._write_history(tmp, [
            self._record(cinder, 8_000, 0.12,
                         "2026-11-21T10:00:00+00:00"),
            self._record("baseline (dict)", 50_000, 0.02,
                         "2026-11-21T10:00:00+00:00"),
            self._record(cinder, 9_000, 0.11,
                         "2026-11-22T10:00:00+00:00"),
            self._record(cinder, 10_000, 0.10,
                         "2026-11-23T10:00:00+00:00"),
        ])

    def test_latest_picks_most_recent_per_backend(self):
        with tempfile.TemporaryDirectory() as tmp:
            doc = load_history_baseline(
                self._history_path(tmp), "latest")
            by_name = {r["name"]: r for r in doc["results"]}
            self.assertEqual(by_name["cinder (127.0.0.1:6379)"]
                             ["ops_per_sec"], 10_000)
            self.assertEqual(by_name["baseline (dict)"]
                             ["ops_per_sec"], 50_000)
            self.assertEqual(doc["generated"],
                             "2026-11-23T10:00:00+00:00")

    def test_negative_one_is_latest(self):
        with tempfile.TemporaryDirectory() as tmp:
            doc = load_history_baseline(
                self._history_path(tmp), "-1")
            by_name = {r["name"]: r for r in doc["results"]}
            self.assertEqual(by_name["cinder (127.0.0.1:6379)"]
                             ["ops_per_sec"], 10_000)

    def test_index_zero_is_oldest(self):
        with tempfile.TemporaryDirectory() as tmp:
            doc = load_history_baseline(
                self._history_path(tmp), "0")
            by_name = {r["name"]: r for r in doc["results"]}
            self.assertEqual(by_name["cinder (127.0.0.1:6379)"]
                             ["ops_per_sec"], 8_000)
            self.assertEqual(doc["generated"],
                             "2026-11-21T10:00:00+00:00")

    def test_positive_index_counts_forward(self):
        with tempfile.TemporaryDirectory() as tmp:
            doc = load_history_baseline(
                self._history_path(tmp), "1")
            by_name = {r["name"]: r for r in doc["results"]}
            self.assertEqual(by_name["cinder (127.0.0.1:6379)"]
                             ["ops_per_sec"], 9_000)
            # The dict backend has only one recorded run, so index
            # 1 has nothing for it — it is skipped, not invented.
            self.assertNotIn("baseline (dict)", by_name)

    def test_negative_two_counts_back_from_latest(self):
        with tempfile.TemporaryDirectory() as tmp:
            doc = load_history_baseline(
                self._history_path(tmp), "-2")
            by_name = {r["name"]: r for r in doc["results"]}
            self.assertEqual(by_name["cinder (127.0.0.1:6379)"]
                             ["ops_per_sec"], 9_000)
            self.assertNotIn("baseline (dict)", by_name)

    def test_timestamp_picks_latest_at_or_before(self):
        with tempfile.TemporaryDirectory() as tmp:
            doc = load_history_baseline(
                self._history_path(tmp), "2026-11-22T12:00:00Z")
            by_name = {r["name"]: r for r in doc["results"]}
            self.assertEqual(by_name["cinder (127.0.0.1:6379)"]
                             ["ops_per_sec"], 9_000)
            # The dict backend's one run (Nov 21) is at or before
            # the timestamp, so it is picked too.
            self.assertEqual(by_name["baseline (dict)"]
                             ["ops_per_sec"], 50_000)

    def test_timestamp_skips_backend_with_no_run_yet(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._write_history(tmp, [
                self._record("cinder (127.0.0.1:6379)", 8_000, 0.12,
                             "2026-11-21T10:00:00+00:00"),
                self._record("baseline (dict)", 50_000, 0.02,
                             "2026-11-23T10:00:00+00:00"),
            ])
            doc = load_history_baseline(
                path, "2026-11-22T00:00:00Z")
            by_name = {r["name"]: r for r in doc["results"]}
            self.assertEqual(by_name["cinder (127.0.0.1:6379)"]
                             ["ops_per_sec"], 8_000)
            # The dict backend's first run is after the timestamp,
            # so it is left out rather than invented.
            self.assertNotIn("baseline (dict)", by_name)

    def test_timestamp_before_all_runs_is_an_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError) as ctx:
                load_history_baseline(
                    self._history_path(tmp), "2026-11-01T00:00:00Z")
            self.assertIn("at or before", str(ctx.exception))

    def test_index_out_of_range_is_an_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            # No backend has 6 recorded runs, so nothing is chosen.
            with self.assertRaises(ValueError) as ctx:
                load_history_baseline(
                    self._history_path(tmp), "5")
            self.assertIn("out of range", str(ctx.exception))
            with self.assertRaises(ValueError):
                load_history_baseline(
                    self._history_path(tmp), "-4")

    def test_invalid_selector_is_an_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError) as ctx:
                load_history_baseline(
                    self._history_path(tmp), "yesterday")
            self.assertIn("invalid --compare-history selector",
                          str(ctx.exception))

    def test_missing_history_file(self):
        with self.assertRaises(ValueError) as ctx:
            load_history_baseline("/nonexistent/history.jsonl", "-1")
        self.assertIn("not found", str(ctx.exception))

    def test_empty_history_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._write_history(tmp, [])
            with self.assertRaises(ValueError) as ctx:
                load_history_baseline(path, "-1")
            self.assertIn("no runs", str(ctx.exception))

    def test_baseline_doc_compares_like_a_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            doc = load_history_baseline(
                self._history_path(tmp), "0")
            comparison = compare_results(
                [_result()], doc, _workload_dict(_workload()),
                "history.jsonl (history run 0)", source="history")
            entry = comparison["entries"][0]
            self.assertAlmostEqual(entry["ops_sec_delta_pct"], 25.0)
            self.assertEqual(entry["verdict"], "faster")
            self.assertEqual(comparison["source"], "history")
            self.assertTrue(comparison["workload_matches"])

    def test_history_baseline_carries_per_op_deltas(self):
        # A record since 0.22.0 carries per-op ops/sec and p99,
        # so the history baseline compares per op the same way a
        # report baseline does.
        with tempfile.TemporaryDirectory() as tmp:
            path = self._write_history(tmp, [
                self._record("cinder (127.0.0.1:6379)", 8_000, 0.12,
                             "2026-11-23T10:00:00+00:00",
                             per_op={
                                 "SET": {"ops": 50, "ops_per_sec": 4_000,
                                         "p99_ms": 0.2},
                                 "GET": {"ops": 50, "ops_per_sec": 5_000,
                                         "p99_ms": 0.1},
                             }),
            ])
            doc = load_history_baseline(path, "latest")
            comparison = compare_results(
                [_result_with_ops()], doc,
                _workload_dict(_workload()),
                "history.jsonl (history run -1)", source="history")
            per_op = comparison["entries"][0]["per_op"]
            self.assertAlmostEqual(
                per_op[0]["ops_sec_delta_pct"], 25.0)
            self.assertAlmostEqual(per_op[0]["p99_delta_pct"], -50.0)
            self.assertAlmostEqual(
                per_op[1]["ops_sec_delta_pct"], 0.0)
            self.assertAlmostEqual(per_op[1]["p99_delta_pct"], 100.0)

    def test_history_record_without_per_op_has_no_deltas(self):
        # A record before 0.22.0 carries no per_op: the rows
        # still list this run's numbers, with n/a deltas.
        with tempfile.TemporaryDirectory() as tmp:
            doc = load_history_baseline(
                self._history_path(tmp), "0")
            comparison = compare_results(
                [_result_with_ops()], doc,
                _workload_dict(_workload()),
                "history.jsonl (history run 0)", source="history")
            per_op = comparison["entries"][0]["per_op"]
            self.assertEqual([row["op"] for row in per_op],
                             ["SET", "GET"])
            for row in per_op:
                self.assertIsNone(row["baseline_ops_per_sec"])
                self.assertIsNone(row["ops_sec_delta_pct"])
                self.assertIsNone(row["p99_delta_pct"])

    def test_history_baseline_passes_through_per_op_histograms(self):
        # A record since 0.43.0 carries per-op latency
        # histograms, so the history baseline carries them the
        # same way a report baseline does — and the comparison
        # renders the baseline's shapes instead of the notes
        # saying the history file carries none.
        with tempfile.TemporaryDirectory() as tmp:
            path = self._write_history(tmp, [
                self._record("cinder (127.0.0.1:6379)", 8_000, 0.12,
                             "2026-11-23T10:00:00+00:00",
                             per_op=_baseline_per_op(),
                             histograms=_baseline_histograms()),
            ])
            doc = load_history_baseline(path, "latest")
            self.assertEqual(doc["results"][0]["histograms_by_op"],
                             _baseline_histograms())
            comparison = compare_results(
                [_result_with_ops()], doc,
                _workload_dict(_workload()),
                "history.jsonl (history run -1)", source="history")
            entry = comparison["entries"][0]
            self.assertEqual(entry["baseline_histograms_by_op"],
                             _baseline_histograms())
            self.assertEqual(
                entry["best_worst"]["best_by_ops_sec"]
                ["baseline_histogram"],
                _baseline_histograms()["SET"])
            # The per-op histogram comparison has rows with real
            # bucket drift now, not a note about missing
            # histograms.
            per_op_comparison = entry["per_op_histogram_comparison"]
            self.assertIsNotNone(per_op_comparison["rows"])
            self.assertEqual(per_op_comparison["notes"], [])
            self.assertEqual(
                [row["op"] for row in per_op_comparison["rows"]],
                ["SET", "GET"])
            self.assertIsNotNone(
                per_op_comparison["rows"][1]["bucket_drift_pp"])
            text = render_markdown(
                [_result_with_ops()], _workload(), "kvbench",
                comparison)
            self.assertIn("per-op latency histogram (prev)", text)
            self.assertIn("per-op histogram comparison", text)
            self.assertNotIn("carries no per-op histograms", text)

    def test_history_record_without_histograms_has_none(self):
        # A record before 0.43.0 carries no histograms_by_op —
        # even when it carries per-op stats, the baseline field
        # is None and the comparison still renders the notes
        # naming the reason.
        with tempfile.TemporaryDirectory() as tmp:
            path = self._write_history(tmp, [
                self._record("cinder (127.0.0.1:6379)", 8_000, 0.12,
                             "2026-11-23T10:00:00+00:00",
                             per_op=_baseline_per_op()),
            ])
            doc = load_history_baseline(path, "latest")
            self.assertIsNone(
                doc["results"][0].get("histograms_by_op"))
            comparison = compare_results(
                [_result_with_ops()], doc,
                _workload_dict(_workload()),
                "history.jsonl (history run -1)", source="history")
            entry = comparison["entries"][0]
            self.assertIsNone(entry["baseline_histograms_by_op"])
            self.assertIsNone(
                entry["per_op_histogram_comparison"]["rows"])
            self.assertIn(
                "The baseline run carries no per-op histograms",
                entry["per_op_histogram_comparison"]["notes"][0])

    def test_malformed_history_histograms_are_ignored(self):
        # A hand-edited record may carry something that is not
        # a histogram mapping: the loader passes it through raw
        # and the comparison ignores it instead of crashing.
        with tempfile.TemporaryDirectory() as tmp:
            path = self._write_history(tmp, [
                self._record("cinder (127.0.0.1:6379)", 8_000, 0.12,
                             "2026-11-23T10:00:00+00:00",
                             per_op=_baseline_per_op(),
                             histograms={"SET": "not-a-list"}),
            ])
            doc = load_history_baseline(path, "latest")
            comparison = compare_results(
                [_result_with_ops()], doc,
                _workload_dict(_workload()),
                "history.jsonl (history run -1)", source="history")
            entry = comparison["entries"][0]
            self.assertIsNone(entry["baseline_histograms_by_op"])
            self.assertIsNone(
                entry["per_op_histogram_comparison"]["rows"])

    def test_same_workload_latest_skips_newer_mismatched_runs(self):
        # The two newest runs used a different workload (4
        # clients); the latest run with the default workload is
        # the oldest one, at 8,000 ops/sec.
        with tempfile.TemporaryDirectory() as tmp:
            doc = load_history_baseline(
                self._mixed_workload_history(tmp), "latest",
                workload=_workload_dict(_workload()))
            by_name = {r["name"]: r for r in doc["results"]}
            self.assertEqual(by_name["cinder (127.0.0.1:6379)"]
                             ["ops_per_sec"], 8_000)

    def test_same_workload_without_filter_picks_latest_anyway(self):
        # Without the filter the newest run wins, whatever its
        # workload was — the default stays unchanged.
        with tempfile.TemporaryDirectory() as tmp:
            doc = load_history_baseline(
                self._mixed_workload_history(tmp), "latest")
            by_name = {r["name"]: r for r in doc["results"]}
            self.assertEqual(by_name["cinder (127.0.0.1:6379)"]
                             ["ops_per_sec"], 10_000)

    def test_same_workload_index_counts_within_matching_runs(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._write_history(tmp, [
                self._record("cinder (127.0.0.1:6379)", 8_000, 0.12,
                             "2026-11-21T10:00:00+00:00"),
                self._record("cinder (127.0.0.1:6379)", 9_000, 0.11,
                             "2026-11-22T10:00:00+00:00",
                             workload=self._other_workload()),
                self._record("cinder (127.0.0.1:6379)", 10_000, 0.10,
                             "2026-11-23T10:00:00+00:00"),
            ])
            doc = load_history_baseline(
                path, "1", workload=_workload_dict(_workload()))
            by_name = {r["name"]: r for r in doc["results"]}
            # Index 1 among the matching runs is the Nov 23 run;
            # the mismatched Nov 22 run is not counted.
            self.assertEqual(by_name["cinder (127.0.0.1:6379)"]
                             ["ops_per_sec"], 10_000)

    def test_same_workload_timestamp_skips_mismatched_runs(self):
        with tempfile.TemporaryDirectory() as tmp:
            doc = load_history_baseline(
                self._mixed_workload_history(tmp),
                "2026-11-23T12:00:00Z",
                workload=_workload_dict(_workload()))
            by_name = {r["name"]: r for r in doc["results"]}
            self.assertEqual(by_name["cinder (127.0.0.1:6379)"]
                             ["ops_per_sec"], 8_000)

    def test_same_workload_no_matching_run_is_an_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._write_history(tmp, [
                self._record("cinder (127.0.0.1:6379)", 9_000, 0.11,
                             "2026-11-22T10:00:00+00:00",
                             workload=self._other_workload()),
            ])
            with self.assertRaises(ValueError) as ctx:
                load_history_baseline(
                    path, "latest",
                    workload=_workload_dict(_workload()))
            self.assertIn("same workload", str(ctx.exception))

    def test_same_workload_record_without_workload_never_matches(self):
        with tempfile.TemporaryDirectory() as tmp:
            record = self._record("cinder (127.0.0.1:6379)",
                                  9_000, 0.11,
                                  "2026-11-22T10:00:00+00:00")
            del record["workload"]
            path = self._write_history(tmp, [record])
            with self.assertRaises(ValueError) as ctx:
                load_history_baseline(
                    path, "latest",
                    workload=_workload_dict(_workload()))
            self.assertIn("same workload", str(ctx.exception))

    def test_same_workload_baseline_compares_clean(self):
        # The filtered baseline used the same workload, so the
        # comparison reports no workload differences.
        with tempfile.TemporaryDirectory() as tmp:
            doc = load_history_baseline(
                self._mixed_workload_history(tmp), "latest",
                workload=_workload_dict(_workload()))
            comparison = compare_results(
                [_result()], doc, _workload_dict(_workload()),
                "history.jsonl (history run latest, same workload)",
                source="history")
            self.assertTrue(comparison["workload_matches"])
            self.assertEqual(comparison["workload_differences"], [])


    def test_history_baseline_passes_through_sweep_steps(self):
        # A run recorded with a keyspace sweep carries its steps
        # under "sweeps", and the baseline maps them onto the
        # same keys a JSON report carries per result, so the
        # sweep-step comparison works the same way as for a
        # report baseline.
        with tempfile.TemporaryDirectory() as tmp:
            path = self._write_history(tmp, [
                self._record("cinder (127.0.0.1:6379)", 10_000, 0.10,
                             "2026-11-23T10:00:00+00:00",
                             sweeps={
                                 "keyspace": [
                                     {"keys": 100, "ops": 100,
                                      "ops_per_sec": 10_000,
                                      "mean_ms": 0.10,
                                      "p99_ms": 0.12},
                                     {"keys": 1000, "ops": 100,
                                      "ops_per_sec": 9_000,
                                      "mean_ms": 0.11,
                                      "p99_ms": 0.15},
                                 ],
                                 "mix": [
                                     {"mix": "90:10", "ops": 100,
                                      "ops_per_sec": 11_000,
                                      "mean_ms": 0.09,
                                      "p99_ms": 0.11},
                                 ]}),
            ])
            doc = load_history_baseline(path, "latest")
            result = doc["results"][0]
            self.assertEqual(
                result["keyspace_sweep"][0]["keys"], 100)
            self.assertEqual(
                result["keyspace_sweep"][0]["ops_per_sec"], 10_000)
            self.assertEqual(
                result["keyspace_sweep"][1]["p99_ms"], 0.15)
            self.assertEqual(result["mix_sweep"][0]["mix"], "90:10")
            # And the comparison built on it compares the steps.
            current = _result()
            current.sweep = [
                {"keys": 100, "ops": 100, "ops_per_sec": 12_000,
                 "p99_ms": 0.10},
                {"keys": 1000, "ops": 100, "ops_per_sec": 9_000,
                 "p99_ms": 0.15},
            ]
            comparison = compare_results(
                [current], doc, _workload_dict(_workload()),
                "history.jsonl (history run latest)", source="history")
            keyspace = comparison["entries"][0]["sweeps"]["keyspace"]
            self.assertEqual(len(keyspace["rows"]), 2)
            self.assertAlmostEqual(
                keyspace["rows"][0]["ops_sec_delta_pct"], 20.0)

    def test_history_baseline_passes_step_histograms(self):
        # A recorded run's sweep steps carry per-op histograms
        # since 0.49.0: the baseline passes them through, so the
        # per-step histogram comparison lights up for a history
        # baseline the same way as for a report baseline.
        with tempfile.TemporaryDirectory() as tmp:
            path = self._write_history(tmp, [
                self._record("cinder (127.0.0.1:6379)", 10_000, 0.10,
                             "2026-11-23T10:00:00+00:00",
                             sweeps={
                                 "keyspace": [
                                     {"keys": 100, "ops": 100,
                                      "ops_per_sec": 10_000,
                                      "mean_ms": 0.10,
                                      "p99_ms": 0.12,
                                      "histograms_by_op": {
                                          "SET": histogram(
                                              [100_000] * 50),
                                          "GET": histogram(
                                              [400_000] * 50)}},
                                 ]}),
            ])
            doc = load_history_baseline(path, "latest")
            current = _result()
            current.sweep = [
                {"keys": 100, "ops": 100, "ops_per_sec": 12_000,
                 "p99_ms": 0.10,
                 "histograms_by_op": {
                     "SET": histogram([100_000] * 50),
                     "GET": histogram([200_000] * 50)}},
            ]
            comparison = compare_results(
                [current], doc, _workload_dict(_workload()),
                "history.jsonl (history run latest)", source="history")
            comp = comparison["entries"][0]["sweeps"]["keyspace"][
                "rows"][0]["per_op_histogram_comparison"]
            self.assertEqual(comp["notes"], [])
            rows = {row["op"]: row for row in comp["rows"]}
            self.assertAlmostEqual(rows["GET"]["p99_change_pct"],
                                   -50.0)

    def test_history_record_without_sweeps_has_none(self):
        # A record before 0.37.0 carries no "sweeps": the
        # baseline result carries no sweep keys, so a current
        # sweep run renders the note naming the reason instead
        # of a table.
        with tempfile.TemporaryDirectory() as tmp:
            doc = load_history_baseline(
                self._history_path(tmp), "latest")
            result = doc["results"][0]
            self.assertNotIn("keyspace_sweep", result)
            current = _result()
            current.sweep = [{"keys": 100, "ops": 100,
                              "ops_per_sec": 12_000, "p99_ms": 0.10}]
            comparison = compare_results(
                [current], doc, _workload_dict(_workload()),
                "history.jsonl (history run latest)", source="history")
            keyspace = comparison["entries"][0]["sweeps"]["keyspace"]
            self.assertEqual(keyspace["rows"], [])
            self.assertIn("ran no sweep", keyspace["notes"][0])


class TestSweepComparison(unittest.TestCase):
    def _steps(self, pairs):
        # (step value, ops/sec, p99) triples in sweep-entry shape.
        return [{"keys": keys, "ops": 100, "ops_per_sec": ops,
                 "mean_ms": p99, "p99_ms": p99}
                for keys, ops, p99 in pairs]

    def test_matching_steps_have_deltas(self):
        current = self._steps([(100, 12_000, 0.10),
                               (1000, 9_000, 0.15)])
        baseline = _sweep_steps_or_none(
            self._steps([(100, 10_000, 0.12),
                         (1000, 9_000, 0.15)]), "keys")
        compared = _sweep_step_deltas(current, baseline, "keys")
        self.assertEqual(compared["notes"], [])
        self.assertEqual([row["step"] for row in compared["rows"]],
                         [100, 1000])
        first, second = compared["rows"]
        self.assertEqual(first["baseline_ops_per_sec"], 10_000)
        self.assertAlmostEqual(first["ops_sec_delta_pct"], 20.0)
        self.assertEqual(first["baseline_p99_ms"], 0.12)
        self.assertAlmostEqual(first["p99_delta_pct"], -100 / 6)
        self.assertAlmostEqual(second["ops_sec_delta_pct"], 0.0)
        self.assertAlmostEqual(second["p99_delta_pct"], 0.0)

    def test_baseline_without_sweep_has_a_note(self):
        compared = _sweep_step_deltas(
            self._steps([(100, 12_000, 0.10)]), None, "keys")
        self.assertEqual(compared["rows"], [])
        self.assertEqual(len(compared["notes"]), 1)
        self.assertIn("ran no sweep", compared["notes"][0])

    def test_step_missing_from_baseline_has_no_delta(self):
        # The baseline swept 100 keys only: the 1000-key step
        # keeps its current numbers with the baseline fields and
        # deltas None, and a note names it.
        current = self._steps([(100, 12_000, 0.10),
                               (1000, 9_000, 0.15)])
        baseline = _sweep_steps_or_none(
            self._steps([(100, 10_000, 0.12)]), "keys")
        compared = _sweep_step_deltas(current, baseline, "keys")
        self.assertAlmostEqual(
            compared["rows"][0]["ops_sec_delta_pct"], 20.0)
        missing = compared["rows"][1]
        self.assertEqual(missing["step"], 1000)
        self.assertIsNone(missing["baseline_ops_per_sec"])
        self.assertIsNone(missing["ops_sec_delta_pct"])
        self.assertIsNone(missing["baseline_p99_ms"])
        self.assertIsNone(missing["p99_delta_pct"])
        self.assertEqual(len(compared["notes"]), 1)
        self.assertIn("1000", compared["notes"][0])
        self.assertIn("not in the baseline run", compared["notes"][0])

    def test_step_missing_from_current_is_noted(self):
        # The baseline swept an extra 10000-key step this run
        # did not: no row for it, but a note names it.
        current = self._steps([(100, 12_000, 0.10)])
        baseline = _sweep_steps_or_none(
            self._steps([(100, 10_000, 0.12),
                         (10000, 8_000, 0.20)]), "keys")
        compared = _sweep_step_deltas(current, baseline, "keys")
        self.assertEqual(len(compared["rows"]), 1)
        self.assertEqual(len(compared["notes"]), 1)
        self.assertIn("10000", compared["notes"][0])
        self.assertIn("not in this run", compared["notes"][0])

    def test_malformed_baseline_steps_are_ignored(self):
        # A hand-made baseline file may carry anything: a step
        # list the helper cannot compare reads as no baseline
        # steps instead of crashing the report.
        for bad in ([{"keys": 100, "ops_per_sec": 10_000}],
                    [{"keys": 100, "ops_per_sec": 10_000,
                      "p99_ms": "fast"}],
                    [{"ops_per_sec": 10_000, "p99_ms": 0.12}],
                    "not a list",
                    [{"keys": 100}]):
            self.assertIsNone(_sweep_steps_or_none(bad, "keys"))
            compared = _sweep_step_deltas(
                self._steps([(100, 12_000, 0.10)]),
                _sweep_steps_or_none(bad, "keys"), "keys")
            self.assertEqual(compared["rows"], [])
            self.assertIn("ran no sweep", compared["notes"][0])

    def test_compare_results_carries_sweep_comparison(self):
        result = _result()
        result.sweep = self._steps([(100, 12_000, 0.10),
                                    (1000, 9_000, 0.15)])
        result.mix_sweep = [
            {"mix": "90:10", "ops": 100, "ops_per_sec": 11_000,
             "p99_ms": 0.11},
            {"mix": "50:50", "ops": 100, "ops_per_sec": 10_000,
             "p99_ms": 0.12},
        ]
        doc = _baseline_doc(sweeps={
            "keyspace_sweep": self._steps([(100, 10_000, 0.12),
                                           (1000, 9_000, 0.15)]),
            "mix_sweep": [
                {"mix": "90:10", "ops": 100, "ops_per_sec": 10_000,
                 "p99_ms": 0.10},
                {"mix": "50:50", "ops": 100, "ops_per_sec": 10_000,
                 "p99_ms": 0.12},
            ]})
        comparison = compare_results(
            [result], doc, _workload_dict(_workload()), "prev.json")
        sweeps = comparison["entries"][0]["sweeps"]
        self.assertEqual(sorted(sweeps), ["keyspace", "mix"])
        keyspace = sweeps["keyspace"]
        self.assertEqual([row["step"] for row in keyspace["rows"]],
                         [100, 1000])
        self.assertAlmostEqual(
            keyspace["rows"][0]["ops_sec_delta_pct"], 20.0)
        self.assertEqual(keyspace["notes"], [])
        mix = sweeps["mix"]
        self.assertEqual([row["step"] for row in mix["rows"]],
                         ["90:10", "50:50"])
        self.assertAlmostEqual(
            mix["rows"][0]["ops_sec_delta_pct"], 10.0)
        self.assertAlmostEqual(
            mix["rows"][0]["p99_delta_pct"], 10.0)

    def test_compare_results_without_sweeps_carries_empty_dict(self):
        # A run that swept nothing compares exactly as before.
        comparison = compare_results(
            [_result()], _baseline_doc(),
            _workload_dict(_workload()), "prev.json")
        self.assertEqual(comparison["entries"][0]["sweeps"], {})

    def test_compare_results_notes_baseline_without_sweep(self):
        result = _result()
        result.sweep = self._steps([(100, 12_000, 0.10)])
        comparison = compare_results(
            [result], _baseline_doc(),
            _workload_dict(_workload()), "prev.json")
        keyspace = comparison["entries"][0]["sweeps"]["keyspace"]
        self.assertEqual(keyspace["rows"], [])
        self.assertEqual(len(keyspace["notes"]), 1)
        self.assertIn("ran no sweep", keyspace["notes"][0])

    def _step_histograms(self, set_ns, get_ns):
        # Per-op histograms for one sweep step: 50 SETs and 50
        # GETs at the given latencies, so a test can tell the two
        # runs' shapes apart — SET at 0.1 ms reads p99 0.1 ms off
        # its bucket, GET at 0.2 ms reads 0.25 ms, at 0.4 ms 0.5.
        return {"SET": histogram([set_ns] * 50),
                "GET": histogram([get_ns] * 50)}

    def test_matching_steps_carry_per_op_histogram_comparison(self):
        # Both steps carry per-op histograms: each row carries a
        # per-op histogram comparison — each op's p50/p99 in the
        # previous and current runs' steps, the p99 change, and
        # the bucket drift — with the percentiles read off the
        # buckets, since a step carries no per-op percentile
        # fields.
        current = self._steps([(100, 12_000, 0.10),
                               (1000, 9_000, 0.15)])
        current[0]["histograms_by_op"] = self._step_histograms(
            100_000, 200_000)
        current[1]["histograms_by_op"] = self._step_histograms(
            100_000, 200_000)
        baseline = _sweep_steps_or_none(
            self._steps([(100, 10_000, 0.12),
                         (1000, 9_000, 0.15)]), "keys")
        baseline[0]["histograms_by_op"] = self._step_histograms(
            100_000, 400_000)
        baseline[1]["histograms_by_op"] = self._step_histograms(
            100_000, 200_000)
        compared = _sweep_step_deltas(current, baseline, "keys")
        first, second = compared["rows"]
        comp = first["per_op_histogram_comparison"]
        self.assertEqual(comp["from"], "prev")
        self.assertEqual(comp["to"], "now")
        self.assertTrue(comp["percentiles_from_histograms"])
        self.assertEqual(comp["notes"], [])
        rows = {row["op"]: row for row in comp["rows"]}
        self.assertEqual(sorted(rows), ["GET", "SET"])
        # SET identical on both sides: no p99 change, no drift.
        self.assertAlmostEqual(rows["SET"]["p99_change_pct"], 0.0)
        self.assertEqual(rows["SET"]["bucket_drift_pp"], 0.0)
        # GET slower in the baseline (0.4 ms) than now (0.2 ms):
        # the p99 fell, and the shape moved.
        self.assertAlmostEqual(rows["GET"]["p99_from_ms"], 0.5)
        self.assertAlmostEqual(rows["GET"]["p99_to_ms"], 0.25)
        self.assertAlmostEqual(rows["GET"]["p99_change_pct"], -50.0)
        self.assertIsNotNone(rows["GET"]["bucket_drift_pp"])
        # The identical second step compares with no change.
        second_comp = second["per_op_histogram_comparison"]
        second_rows = {row["op"]: row
                       for row in second_comp["rows"]}
        self.assertAlmostEqual(
            second_rows["GET"]["p99_change_pct"], 0.0)

    def test_matching_steps_carry_best_worst_op_picks(self):
        # Both steps carry per-op histograms: each row also
        # carries best/worst op picks for that step — the op
        # whose ops/sec rose most and the op whose p99 fell
        # most, and the other end of each — from the step's own
        # per-op numbers, so a step that slowed down also names
        # the op that moved most. SET takes 75 of the step's
        # samples now against 50 in the baseline, so its step
        # ops/sec rose while GET's fell; GET's p99 fell while
        # SET's did not move.
        current = self._steps([(100, 12_000, 0.10),
                               (1000, 9_000, 0.15)])
        current[0]["histograms_by_op"] = {
            "SET": histogram([100_000] * 75),
            "GET": histogram([200_000] * 25)}
        current[1]["histograms_by_op"] = self._step_histograms(
            100_000, 200_000)
        baseline = _sweep_steps_or_none(
            self._steps([(100, 10_000, 0.12),
                         (1000, 9_000, 0.15)]), "keys")
        baseline[0]["histograms_by_op"] = self._step_histograms(
            100_000, 400_000)
        baseline[1]["histograms_by_op"] = self._step_histograms(
            100_000, 200_000)
        compared = _sweep_step_deltas(current, baseline, "keys")
        first, second = compared["rows"]
        best_worst = first["best_worst"]
        self.assertTrue(best_worst["percentiles_from_histograms"])
        self.assertEqual(best_worst["notes"], [])
        self.assertEqual(best_worst["best_by_ops_sec"]["op"], "SET")
        self.assertAlmostEqual(
            best_worst["best_by_ops_sec"]["ops_sec_delta_pct"], 80.0)
        self.assertEqual(best_worst["worst_by_ops_sec"]["op"], "GET")
        self.assertAlmostEqual(
            best_worst["worst_by_ops_sec"]["ops_sec_delta_pct"],
            -40.0)
        self.assertEqual(best_worst["best_by_p99"]["op"], "GET")
        self.assertAlmostEqual(
            best_worst["best_by_p99"]["p99_delta_pct"], -50.0)
        self.assertEqual(best_worst["worst_by_p99"]["op"], "SET")
        self.assertAlmostEqual(
            best_worst["worst_by_p99"]["p99_delta_pct"], 0.0)
        # Each pick carries its op's histograms from both runs,
        # so the Markdown view draws the shapes next to the
        # table from the same dicts.
        self.assertEqual(
            best_worst["best_by_ops_sec"]["histogram"],
            histogram([100_000] * 75))
        self.assertEqual(
            best_worst["best_by_ops_sec"]["baseline_histogram"],
            histogram([100_000] * 50))
        self.assertEqual(
            best_worst["best_by_p99"]["histogram"],
            histogram([200_000] * 25))
        self.assertEqual(
            best_worst["best_by_p99"]["baseline_histogram"],
            histogram([400_000] * 50))
        # The picked ops' histogram comparison table reads off
        # the buckets, like the step's own table.
        rows = {row["op"]: row for row in
                best_worst["histogram_comparison"]["rows"]}
        self.assertEqual(sorted(rows), ["GET", "SET"])
        self.assertAlmostEqual(rows["GET"]["p99_from_ms"], 0.5)
        self.assertAlmostEqual(rows["GET"]["p99_to_ms"], 0.25)
        self.assertAlmostEqual(rows["GET"]["p99_change_pct"], -50.0)
        self.assertAlmostEqual(rows["SET"]["p99_change_pct"], 0.0)
        # The identical second step still picks, but notes that
        # the two runs are identical instead of naming a spread.
        self.assertIn(
            "identical", second["best_worst"]["notes"][0])

    def test_step_without_histograms_has_no_best_worst(self):
        # Neither step carries per-op histograms: there are no
        # per-op numbers to pick from, so the row carries no
        # best/worst picks — the per-op histogram comparison
        # above already names the reason.
        current = self._steps([(100, 12_000, 0.10)])
        baseline = _sweep_steps_or_none(
            self._steps([(100, 10_000, 0.12)]), "keys")
        compared = _sweep_step_deltas(current, baseline, "keys")
        self.assertIsNone(compared["rows"][0]["best_worst"])

    def test_step_missing_from_baseline_has_no_best_worst(self):
        # The baseline swept 100 keys only: the 1000-key step
        # has no baseline step to pick against, so it carries
        # no best/worst picks.
        current = self._steps([(100, 12_000, 0.10),
                               (1000, 9_000, 0.15)])
        current[0]["histograms_by_op"] = self._step_histograms(
            100_000, 200_000)
        current[1]["histograms_by_op"] = self._step_histograms(
            100_000, 200_000)
        baseline = _sweep_steps_or_none(
            self._steps([(100, 10_000, 0.12)]), "keys")
        baseline[0]["histograms_by_op"] = self._step_histograms(
            100_000, 400_000)
        compared = _sweep_step_deltas(current, baseline, "keys")
        self.assertIsNotNone(compared["rows"][0]["best_worst"])
        self.assertIsNone(compared["rows"][1]["best_worst"])

    def test_matching_steps_carry_both_step_histograms(self):
        # The same comparison also carries the two runs' cleaned
        # per-op histograms for the step — the shapes the table
        # was built from — so the Markdown view can draw the
        # step's blocks from the same dict and a script reading
        # the JSON export sees them too.
        current = self._steps([(100, 12_000, 0.10)])
        current[0]["histograms_by_op"] = self._step_histograms(
            100_000, 200_000)
        baseline = _sweep_steps_or_none(
            self._steps([(100, 10_000, 0.12)]), "keys")
        baseline[0]["histograms_by_op"] = self._step_histograms(
            100_000, 400_000)
        compared = _sweep_step_deltas(current, baseline, "keys")
        comp = compared["rows"][0]["per_op_histogram_comparison"]
        self.assertEqual(comp["now_histograms_by_op"],
                         self._step_histograms(100_000, 200_000))
        self.assertEqual(comp["prev_histograms_by_op"],
                         self._step_histograms(100_000, 400_000))

    def test_step_missing_from_baseline_has_no_step_comparison(self):
        # The baseline swept 100 keys only: the 1000-key step
        # carries rows None and a note naming it instead of a
        # per-op histogram comparison.
        current = self._steps([(100, 12_000, 0.10),
                               (1000, 9_000, 0.15)])
        current[0]["histograms_by_op"] = self._step_histograms(
            100_000, 200_000)
        current[1]["histograms_by_op"] = self._step_histograms(
            100_000, 200_000)
        baseline = _sweep_steps_or_none(
            self._steps([(100, 10_000, 0.12)]), "keys")
        baseline[0]["histograms_by_op"] = self._step_histograms(
            100_000, 400_000)
        compared = _sweep_step_deltas(current, baseline, "keys")
        missing = compared["rows"][1]["per_op_histogram_comparison"]
        self.assertIsNone(missing["rows"])
        self.assertEqual(len(missing["notes"]), 1)
        self.assertIn("1000", missing["notes"][0])
        self.assertIn("not in the baseline run", missing["notes"][0])
        # The current run's step histograms still ride along —
        # the baseline side has none — so a script reading the
        # export sees this step's shape even though there is
        # nothing to compare it against.
        self.assertEqual(missing["now_histograms_by_op"],
                         self._step_histograms(100_000, 200_000))
        self.assertIsNone(missing["prev_histograms_by_op"])

    def test_step_without_histograms_has_a_note(self):
        # Neither step carries per-op histograms: the comparison
        # is rows None with one note per side naming the reason
        # instead of a table.
        current = self._steps([(100, 12_000, 0.10)])
        baseline = _sweep_steps_or_none(
            self._steps([(100, 10_000, 0.12)]), "keys")
        compared = _sweep_step_deltas(current, baseline, "keys")
        comp = compared["rows"][0]["per_op_histogram_comparison"]
        self.assertIsNone(comp["rows"])
        self.assertEqual(len(comp["notes"]), 2)
        self.assertIn("no per-op histograms", comp["notes"][0])
        self.assertIn("no per-op histograms", comp["notes"][1])
        self.assertIsNone(comp["now_histograms_by_op"])
        self.assertIsNone(comp["prev_histograms_by_op"])
        # A malformed step histogram reads the same way, on the
        # one side that carries it.
        baseline[0]["histograms_by_op"] = {"SET": "not a list"}
        current[0]["histograms_by_op"] = self._step_histograms(
            100_000, 200_000)
        compared = _sweep_step_deltas(current, baseline, "keys")
        comp = compared["rows"][0]["per_op_histogram_comparison"]
        self.assertIsNone(comp["rows"])
        self.assertEqual(len(comp["notes"]), 1)
        self.assertIn("malformed", comp["notes"][0])
        self.assertEqual(comp["now_histograms_by_op"],
                         self._step_histograms(100_000, 200_000))
        self.assertIsNone(comp["prev_histograms_by_op"])

    def test_compare_results_carries_step_histogram_comparison(self):
        # End to end: the JSON comparison carries the per-step
        # comparison, and the Markdown renders a per-step table
        # under the sweep table from the same dict.
        result = _result_with_ops()
        result.sweep = self._steps([(100, 12_000, 0.10)])
        result.sweep[0]["histograms_by_op"] = \
            self._step_histograms(100_000, 200_000)
        steps = self._steps([(100, 10_000, 0.12)])
        steps[0]["histograms_by_op"] = self._step_histograms(
            100_000, 400_000)
        doc = _baseline_doc(sweeps={"keyspace_sweep": steps})
        comparison = compare_results(
            [result], doc, _workload_dict(_workload()), "prev.json")
        comp = comparison["entries"][0]["sweeps"]["keyspace"][
            "rows"][0]["per_op_histogram_comparison"]
        self.assertEqual(len(comp["rows"]), 2)
        text = render_markdown([result], _workload(), "kvbench",
                               comparison=comparison)
        self.assertIn("Keyspace sweep vs previous run", text)
        self.assertIn(
            "Keyspace sweep 100 keys — per-op histogram "
            "comparison — prev vs now", text)
        self.assertIn("| GET |", text)
        # And the two runs' per-op histogram blocks for the
        # step, drawn next to the table from the same dict — the
        # shape move as bars as well as numbers.
        self.assertIn(
            "Keyspace sweep 100 keys — per-op latency histogram "
            "(now)", text)
        self.assertIn(
            "Keyspace sweep 100 keys — per-op latency histogram "
            "(prev)", text)
        # The JSON report carries the same two shapes, so a
        # script reading it sees what the Markdown draws.
        parsed = json.loads(render_json(
            [result], _workload(), "kvbench",
            comparison=comparison))
        json_comp = parsed["comparison"]["entries"][0]["sweeps"][
            "keyspace"]["rows"][0]["per_op_histogram_comparison"]
        self.assertEqual(json_comp["now_histograms_by_op"]["GET"],
                         histogram([200_000] * 50))
        self.assertEqual(json_comp["prev_histograms_by_op"]["GET"],
                         histogram([400_000] * 50))
        # A step without histograms renders its note instead.
        result.sweep[0].pop("histograms_by_op")
        comparison = compare_results(
            [result], doc, _workload_dict(_workload()), "prev.json")
        text = render_markdown([result], _workload(), "kvbench",
                               comparison=comparison)
        self.assertNotIn("per-op histogram comparison — prev vs now",
                         text)
        self.assertIn("no per-op histograms", text)

    def test_compare_results_step_histogram_comparison_shows_errors(self):
        # End to end: the step's per-op histogram comparison
        # table renders an Errors column per side in Markdown
        # when the steps carry per-op error counts — SET failed
        # 2 now and 1 before, GET none on either side — and the
        # JSON report carries the same counts, so a shape move
        # that came with failures reads as one in both views.
        result = _result_with_ops()
        result.sweep = self._steps([(100, 12_000, 0.10)])
        result.sweep[0]["histograms_by_op"] = \
            self._step_histograms(100_000, 200_000)
        result.sweep[0]["errors_by_op"] = {"SET": 2}
        steps = self._steps([(100, 10_000, 0.12)])
        steps[0]["histograms_by_op"] = self._step_histograms(
            100_000, 400_000)
        steps[0]["errors_by_op"] = {"SET": 1, "GET": 0}
        doc = _baseline_doc(sweeps={"keyspace_sweep": steps})
        comparison = compare_results(
            [result], doc, _workload_dict(_workload()), "prev.json")
        text = render_markdown([result], _workload(), "kvbench",
                               comparison=comparison)
        self.assertIn(
            "Keyspace sweep 100 keys — per-op histogram "
            "comparison — prev vs now", text)
        self.assertIn("| Errors prev | Errors now |", text)
        self.assertIn("| SET | 0.100 | 0.100 | 0.100 | 0.100 | "
                      "+0.0% | +0.0 pp (<= 0.1 ms) | 1 | 2 |", text)
        self.assertIn("| GET | 0.500 | 0.250 | 0.500 | 0.250 | "
                      "-50.0% | +100.0 pp (<= 0.25 ms) | 0 | 0 |",
                      text)
        parsed = json.loads(render_json(
            [result], _workload(), "kvbench",
            comparison=comparison))
        rows = {row["op"]: row for row in parsed["comparison"][
            "entries"][0]["sweeps"]["keyspace"]["rows"][0][
            "per_op_histogram_comparison"]["rows"]}
        self.assertEqual(rows["SET"]["errors_from"], 1)
        self.assertEqual(rows["SET"]["errors_to"], 2)
        self.assertEqual(rows["GET"]["errors_from"], 0)
        self.assertEqual(rows["GET"]["errors_to"], 0)

    def test_compare_results_carries_step_best_worst(self):
        # End to end: the JSON comparison carries the step's
        # best/worst op picks, and the Markdown renders a
        # per-step best/worst section under the step's blocks
        # from the same dict — SET takes 75 of the step's
        # samples now against 50 in the baseline, so its step
        # ops/sec rose while GET's fell, and GET's p99 fell.
        result = _result_with_ops()
        result.sweep = self._steps([(100, 12_000, 0.10)])
        result.sweep[0]["histograms_by_op"] = {
            "SET": histogram([100_000] * 75),
            "GET": histogram([200_000] * 25)}
        steps = self._steps([(100, 10_000, 0.12)])
        steps[0]["histograms_by_op"] = self._step_histograms(
            100_000, 400_000)
        doc = _baseline_doc(sweeps={"keyspace_sweep": steps})
        comparison = compare_results(
            [result], doc, _workload_dict(_workload()), "prev.json")
        best_worst = comparison["entries"][0]["sweeps"][
            "keyspace"]["rows"][0]["best_worst"]
        self.assertEqual(best_worst["best_by_ops_sec"]["op"], "SET")
        self.assertAlmostEqual(
            best_worst["best_by_ops_sec"]["ops_sec_delta_pct"], 80.0)
        self.assertEqual(best_worst["worst_by_ops_sec"]["op"], "GET")
        self.assertEqual(best_worst["best_by_p99"]["op"], "GET")
        self.assertAlmostEqual(
            best_worst["best_by_p99"]["p99_delta_pct"], -50.0)
        text = render_markdown([result], _workload(), "kvbench",
                               comparison=comparison)
        self.assertIn(
            "Keyspace sweep 100 keys — best/worst op vs "
            "previous run", text)
        self.assertIn("| Ops/sec Δ | SET (+80.0%) | GET (-40.0%) |",
                      text)
        self.assertIn("| p99 Δ | GET (-50.0%) | SET (+0.0%) |", text)
        # And the picked ops' histogram comparison table for
        # the step, under the picked ops' blocks.
        self.assertIn(
            "Keyspace sweep 100 keys — best/worst op histogram "
            "comparison", text)
        # The JSON report carries the same picks, so a script
        # reading it sees what the Markdown draws.
        parsed = json.loads(render_json(
            [result], _workload(), "kvbench",
            comparison=comparison))
        json_best_worst = parsed["comparison"]["entries"][0][
            "sweeps"]["keyspace"]["rows"][0]["best_worst"]
        self.assertEqual(
            json_best_worst["best_by_ops_sec"]["op"], "SET")
        self.assertTrue(
            json_best_worst["percentiles_from_histograms"])

    def test_matching_steps_carry_per_op_deltas(self):
        # Both steps carry per-op histograms: each row carries a
        # per-op ops/sec and p99 delta table — one row per op
        # that ran in the step — from the step's own per-op
        # numbers, so a step that slowed down shows which op's
        # throughput moved, not just its tail. The numbers are
        # the same ones the step's best/worst picks come from.
        current = self._steps([(100, 12_000, 0.10)])
        current[0]["histograms_by_op"] = self._step_histograms(
            100_000, 200_000)
        baseline = _sweep_steps_or_none(
            self._steps([(100, 10_000, 0.12)]), "keys")
        baseline[0]["histograms_by_op"] = self._step_histograms(
            100_000, 400_000)
        compared = _sweep_step_deltas(current, baseline, "keys")
        per_op = compared["rows"][0]["per_op"]
        rows = {row["op"]: row for row in per_op}
        self.assertEqual(sorted(rows), ["GET", "SET"])
        # 50 samples each over the step's elapsed time: 6,000
        # ops/sec now against 5,000 in the baseline.
        self.assertEqual(rows["SET"]["ops"], 50)
        self.assertEqual(rows["SET"]["ops_per_sec"], 6_000)
        self.assertEqual(rows["SET"]["baseline_ops_per_sec"], 5_000)
        self.assertAlmostEqual(rows["SET"]["ops_sec_delta_pct"], 20.0)
        self.assertEqual(rows["GET"]["ops_per_sec"], 6_000)
        self.assertEqual(rows["GET"]["baseline_ops_per_sec"], 5_000)
        self.assertAlmostEqual(rows["GET"]["ops_sec_delta_pct"], 20.0)
        # p50/p99 are read off the buckets: SET 0.1 ms on both
        # sides, GET 0.25 ms now against 0.5 ms in the baseline.
        self.assertEqual(rows["SET"]["p50_ms"], 0.1)
        self.assertEqual(rows["SET"]["baseline_p50_ms"], 0.1)
        self.assertEqual(rows["SET"]["p99_ms"], 0.1)
        self.assertEqual(rows["SET"]["baseline_p99_ms"], 0.1)
        self.assertAlmostEqual(rows["SET"]["p99_delta_pct"], 0.0)
        self.assertEqual(rows["GET"]["p50_ms"], 0.25)
        self.assertEqual(rows["GET"]["baseline_p50_ms"], 0.5)
        self.assertEqual(rows["GET"]["p99_ms"], 0.25)
        self.assertEqual(rows["GET"]["baseline_p99_ms"], 0.5)
        self.assertAlmostEqual(rows["GET"]["p99_delta_pct"], -50.0)

    def test_matching_steps_carry_error_only_op_row(self):
        # DEL failed every attempt in the current step's run: it
        # has no histogram, so its per-op row is built from the
        # step's error counts — 0 ops/sec, a null p99 and 40
        # errors — while SET and GET still read their numbers
        # off their buckets, with their own error counts on both
        # sides. DEL ran fine in the baseline, so its ops/sec
        # fell 100% and it is the step's worst op by ops/sec.
        current = self._steps([(100, 12_000, 0.10)])
        current[0]["histograms_by_op"] = self._step_histograms(
            100_000, 200_000)
        current[0]["errors_by_op"] = {"DEL": 40, "SET": 2}
        baseline = _sweep_steps_or_none(
            self._steps([(100, 10_000, 0.12)]), "keys")
        baseline[0]["histograms_by_op"] = {
            "SET": histogram([100_000] * 50),
            "GET": histogram([400_000] * 50),
            "DEL": histogram([100_000] * 50)}
        baseline[0]["errors_by_op"] = {"SET": 1, "GET": 0}
        compared = _sweep_step_deltas(current, baseline, "keys")
        per_op = compared["rows"][0]["per_op"]
        rows = {row["op"]: row for row in per_op}
        self.assertEqual(sorted(rows), ["DEL", "GET", "SET"])
        self.assertEqual(rows["DEL"]["ops"], 0)
        self.assertEqual(rows["DEL"]["ops_per_sec"], 0.0)
        self.assertEqual(rows["DEL"]["baseline_ops_per_sec"], 5_000)
        self.assertAlmostEqual(
            rows["DEL"]["ops_sec_delta_pct"], -100.0)
        self.assertIsNone(rows["DEL"]["p50_ms"])
        self.assertEqual(rows["DEL"]["baseline_p50_ms"], 0.1)
        self.assertIsNone(rows["DEL"]["p99_ms"])
        self.assertEqual(rows["DEL"]["baseline_p99_ms"], 0.1)
        self.assertIsNone(rows["DEL"]["p99_delta_pct"])
        self.assertEqual(rows["DEL"]["errors"], 40)
        self.assertEqual(rows["DEL"]["baseline_errors"], 0)
        self.assertEqual(rows["SET"]["errors"], 2)
        self.assertEqual(rows["SET"]["baseline_errors"], 1)
        self.assertEqual(rows["GET"]["errors"], 0)
        self.assertEqual(rows["GET"]["baseline_errors"], 0)
        best_worst = compared["rows"][0]["best_worst"]
        self.assertEqual(best_worst["worst_by_ops_sec"]["op"], "DEL")
        self.assertIsNone(
            best_worst["worst_by_ops_sec"]["histogram"])
        self.assertEqual(
            best_worst["worst_by_ops_sec"]["baseline_histogram"],
            histogram([100_000] * 50))

    def test_step_best_worst_histogram_comparison_carries_errors(self):
        # The same fixture as the error-only-op test: the
        # step's best/worst histogram comparison rows carry
        # each side's per-op error count too — SET failed 2
        # now and 1 before, GET none on either side, and DEL
        # failed every attempt now (40 errors) and none before,
        # so its row carries the count even though it has no
        # latency shape to compare.
        current = self._steps([(100, 12_000, 0.10)])
        current[0]["histograms_by_op"] = self._step_histograms(
            100_000, 200_000)
        current[0]["errors_by_op"] = {"DEL": 40, "SET": 2}
        baseline = _sweep_steps_or_none(
            self._steps([(100, 10_000, 0.12)]), "keys")
        baseline[0]["histograms_by_op"] = {
            "SET": histogram([100_000] * 50),
            "GET": histogram([400_000] * 50),
            "DEL": histogram([100_000] * 50)}
        baseline[0]["errors_by_op"] = {"SET": 1, "GET": 0}
        compared = _sweep_step_deltas(current, baseline, "keys")
        rows = {row["op"]: row for row in
                compared["rows"][0]["best_worst"]
                ["histogram_comparison"]["rows"]}
        self.assertEqual(sorted(rows), ["DEL", "GET", "SET"])
        self.assertEqual(rows["SET"]["errors_to"], 2)
        self.assertEqual(rows["SET"]["errors_from"], 1)
        self.assertEqual(rows["GET"]["errors_to"], 0)
        self.assertEqual(rows["GET"]["errors_from"], 0)
        self.assertEqual(rows["DEL"]["errors_to"], 40)
        self.assertEqual(rows["DEL"]["errors_from"], 0)

    def test_step_histogram_comparison_carries_errors(self):
        # The same fixture as the best/worst errors test: the
        # step's every-op histogram comparison rows carry each
        # side's per-op error count too — SET failed 2 now and 1
        # before, GET none on either side, and DEL failed every
        # attempt now (40 errors) and none before, so its row
        # carries the count even though it has no latency shape
        # on the current side — the same counts the step's
        # per-op delta table shows, so the two tables cannot
        # disagree.
        current = self._steps([(100, 12_000, 0.10)])
        current[0]["histograms_by_op"] = self._step_histograms(
            100_000, 200_000)
        current[0]["errors_by_op"] = {"DEL": 40, "SET": 2}
        baseline = _sweep_steps_or_none(
            self._steps([(100, 10_000, 0.12)]), "keys")
        baseline[0]["histograms_by_op"] = {
            "SET": histogram([100_000] * 50),
            "GET": histogram([400_000] * 50),
            "DEL": histogram([100_000] * 50)}
        baseline[0]["errors_by_op"] = {"SET": 1, "GET": 0}
        compared = _sweep_step_deltas(current, baseline, "keys")
        rows = {row["op"]: row for row in
                compared["rows"][0]["per_op_histogram_comparison"]
                ["rows"]}
        self.assertEqual(sorted(rows), ["DEL", "GET", "SET"])
        self.assertEqual(rows["SET"]["errors_to"], 2)
        self.assertEqual(rows["SET"]["errors_from"], 1)
        self.assertEqual(rows["GET"]["errors_to"], 0)
        self.assertEqual(rows["GET"]["errors_from"], 0)
        self.assertEqual(rows["DEL"]["errors_to"], 40)
        self.assertEqual(rows["DEL"]["errors_from"], 0)

    def test_step_histogram_comparison_without_error_counts_carries_none(self):
        # Steps recorded before 0.95.0 carry no per-op error
        # counts: the every-op histogram comparison rows read
        # None on both sides instead of claiming 0 errors, and
        # the table shows no Errors columns.
        current = self._steps([(100, 12_000, 0.10)])
        current[0]["histograms_by_op"] = self._step_histograms(
            100_000, 200_000)
        baseline = _sweep_steps_or_none(
            self._steps([(100, 10_000, 0.12)]), "keys")
        baseline[0]["histograms_by_op"] = self._step_histograms(
            100_000, 400_000)
        compared = _sweep_step_deltas(current, baseline, "keys")
        for row in compared["rows"][0][
                "per_op_histogram_comparison"]["rows"]:
            self.assertIsNone(row["errors_from"])
            self.assertIsNone(row["errors_to"])

    def test_step_without_error_counts_carries_none(self):
        # Steps recorded before 0.95.0 carry no per-op error
        # counts: the rows read None on both sides instead of
        # claiming 0 errors, and the table shows no Errors
        # columns.
        current = self._steps([(100, 12_000, 0.10)])
        current[0]["histograms_by_op"] = self._step_histograms(
            100_000, 200_000)
        baseline = _sweep_steps_or_none(
            self._steps([(100, 10_000, 0.12)]), "keys")
        baseline[0]["histograms_by_op"] = self._step_histograms(
            100_000, 400_000)
        compared = _sweep_step_deltas(current, baseline, "keys")
        per_op = compared["rows"][0]["per_op"]
        for row in per_op:
            self.assertIsNone(row["errors"])
            self.assertIsNone(row["baseline_errors"])

    def test_step_missing_from_baseline_carries_per_op_with_na_deltas(self):
        # The baseline never ran this step: the row still carries
        # its per-op numbers, with the baseline fields and
        # deltas None — the table shows what this run measured
        # for the step.
        current = self._steps([(100, 12_000, 0.10)])
        current[0]["histograms_by_op"] = self._step_histograms(
            100_000, 200_000)
        baseline = _sweep_steps_or_none(
            self._steps([(1000, 10_000, 0.12)]), "keys")
        compared = _sweep_step_deltas(current, baseline, "keys")
        per_op = compared["rows"][0]["per_op"]
        rows = {row["op"]: row for row in per_op}
        self.assertEqual(rows["SET"]["ops_per_sec"], 6_000)
        self.assertIsNone(rows["SET"]["baseline_ops_per_sec"])
        self.assertIsNone(rows["SET"]["ops_sec_delta_pct"])
        self.assertEqual(rows["SET"]["p99_ms"], 0.1)
        self.assertIsNone(rows["SET"]["baseline_p99_ms"])
        self.assertIsNone(rows["SET"]["p99_delta_pct"])
        self.assertEqual(rows["GET"]["ops_per_sec"], 6_000)
        self.assertIsNone(rows["GET"]["baseline_ops_per_sec"])

    def test_step_without_histograms_carries_no_per_op(self):
        # Neither step carries per-op histograms: there are no
        # per-op numbers to build a table from, and no
        # best/worst picks either — the step's per-op histogram
        # comparison already carries the note naming the reason.
        current = self._steps([(100, 12_000, 0.10)])
        baseline = _sweep_steps_or_none(
            self._steps([(100, 10_000, 0.12)]), "keys")
        compared = _sweep_step_deltas(current, baseline, "keys")
        self.assertIsNone(compared["rows"][0]["per_op"])
        self.assertIsNone(compared["rows"][0]["best_worst"])

    def test_compare_results_carries_step_per_op_deltas(self):
        # End to end: the JSON comparison carries the step's
        # per-op deltas, and the Markdown renders a per-step
        # per-op table under the sweep table from the same rows
        # — before the step's per-op histogram comparison, the
        # same order as the main comparison's tables.
        result = _result_with_ops()
        result.sweep = self._steps([(100, 12_000, 0.10)])
        result.sweep[0]["histograms_by_op"] = \
            self._step_histograms(100_000, 200_000)
        steps = self._steps([(100, 10_000, 0.12)])
        steps[0]["histograms_by_op"] = self._step_histograms(
            100_000, 400_000)
        doc = _baseline_doc(sweeps={"keyspace_sweep": steps})
        comparison = compare_results(
            [result], doc, _workload_dict(_workload()), "prev.json")
        per_op = comparison["entries"][0]["sweeps"][
            "keyspace"]["rows"][0]["per_op"]
        rows = {row["op"]: row for row in per_op}
        self.assertAlmostEqual(rows["SET"]["ops_sec_delta_pct"], 20.0)
        self.assertAlmostEqual(rows["GET"]["p99_delta_pct"], -50.0)
        text = render_markdown([result], _workload(), "kvbench",
                               comparison=comparison)
        self.assertIn(
            "Keyspace sweep 100 keys — per-op p99 / ops-sec "
            "deltas", text)
        self.assertIn(
            "| SET | 6,000 | 5,000 | +20.0% | 0.100 | 0.100 | "
            "+0.0% |", text)
        self.assertIn(
            "| GET | 6,000 | 5,000 | +20.0% | 0.250 | 0.500 | "
            "-50.0% |", text)
        self.assertLess(
            text.index("Keyspace sweep 100 keys — per-op p99 / "
                       "ops-sec deltas"),
            text.index("Keyspace sweep 100 keys — per-op histogram "
                       "comparison — prev vs now"))
        # The JSON report carries the same rows, so a script
        # reading it sees what the Markdown draws.
        parsed = json.loads(render_json(
            [result], _workload(), "kvbench",
            comparison=comparison))
        json_per_op = parsed["comparison"]["entries"][0][
            "sweeps"]["keyspace"]["rows"][0]["per_op"]
        json_rows = {row["op"]: row for row in json_per_op}
        self.assertAlmostEqual(
            json_rows["SET"]["ops_sec_delta_pct"], 20.0)
        self.assertAlmostEqual(
            json_rows["GET"]["p99_delta_pct"], -50.0)
        # A step without histograms renders no per-op table for
        # the step (the main comparison's own per-op table is
        # still there).
        result.sweep[0].pop("histograms_by_op")
        comparison = compare_results(
            [result], doc, _workload_dict(_workload()), "prev.json")
        text = render_markdown([result], _workload(), "kvbench",
                               comparison=comparison)
        self.assertNotIn(
            "Keyspace sweep 100 keys — per-op p99 / ops-sec "
            "deltas", text)

    def test_compare_results_carries_step_error_only_op(self):
        # End to end: the JSON comparison carries the error-only
        # op's row on the step, and the Markdown renders it with
        # an Errors column — a step that fails every DEL still
        # names DEL in the per-op table, with 0 ops/sec, n/a p99
        # and its 40 errors against the baseline's 5,000 DEL
        # ops/sec.
        result = _result_with_ops()
        result.sweep = self._steps([(100, 12_000, 0.10)])
        result.sweep[0]["histograms_by_op"] = \
            self._step_histograms(100_000, 200_000)
        result.sweep[0]["errors_by_op"] = {"DEL": 40}
        steps = self._steps([(100, 10_000, 0.12)])
        steps[0]["histograms_by_op"] = {
            "SET": histogram([100_000] * 50),
            "GET": histogram([400_000] * 50),
            "DEL": histogram([100_000] * 50)}
        doc = _baseline_doc(sweeps={"keyspace_sweep": steps})
        comparison = compare_results(
            [result], doc, _workload_dict(_workload()), "prev.json")
        per_op = comparison["entries"][0]["sweeps"][
            "keyspace"]["rows"][0]["per_op"]
        rows = {row["op"]: row for row in per_op}
        self.assertEqual(rows["DEL"]["errors"], 40)
        self.assertEqual(rows["DEL"]["ops_per_sec"], 0.0)
        self.assertIsNone(rows["DEL"]["p99_ms"])
        text = render_markdown([result], _workload(), "kvbench",
                               comparison=comparison)
        self.assertIn("Errors now | Errors prev", text)
        self.assertIn(
            "| DEL | 0 | 5,000 | -100.0% | n/a | 0.100 | n/a | "
            "40 | n/a |", text)
        # The JSON report carries the same row, so a script
        # reading it sees what the Markdown draws.
        parsed = json.loads(render_json(
            [result], _workload(), "kvbench",
            comparison=comparison))
        json_rows = {row["op"]: row for row in parsed[
            "comparison"]["entries"][0]["sweeps"]["keyspace"][
            "rows"][0]["per_op"]}
        self.assertEqual(json_rows["DEL"]["errors"], 40)
        self.assertEqual(json_rows["DEL"]["ops_per_sec"], 0.0)

    def test_markdown_sweep_step_with_one_sided_histograms_has_no_blocks(self):
        # The current run's step carries histograms but the
        # baseline's does not: the comparison is a note, and no
        # step blocks are drawn — the single-run report already
        # draws this run's per-step block.
        result = _result_with_ops()
        result.sweep = self._steps([(100, 12_000, 0.10)])
        result.sweep[0]["histograms_by_op"] = \
            self._step_histograms(100_000, 200_000)
        steps = self._steps([(100, 10_000, 0.12)])
        doc = _baseline_doc(sweeps={"keyspace_sweep": steps})
        comparison = compare_results(
            [result], doc, _workload_dict(_workload()), "prev.json")
        text = render_markdown([result], _workload(), "kvbench",
                               comparison=comparison)
        self.assertIn("no per-op histograms", text)
        self.assertNotIn(
            "Keyspace sweep 100 keys — per-op latency histogram "
            "(now)", text)
        self.assertNotIn(
            "Keyspace sweep 100 keys — per-op latency histogram "
            "(prev)", text)


class TestCompareResults(unittest.TestCase):
    def test_write_comparison_json_round_trips(self):
        # The export is the exact dict compare_results returns:
        # it round-trips unchanged, and the parent directory is
        # created when needed.
        comparison = compare_results(
            [_result_with_ops()],
            _baseline_doc(ops_per_sec=8_000, p99_ms=0.12,
                          histograms_by_op=_baseline_histograms()),
            _workload_dict(_workload()), "prev.json")
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "nested", "comparison.json")
            returned = write_comparison_json(path, comparison)
            self.assertIs(returned, comparison)
            with open(path, encoding="utf-8") as f:
                parsed = json.load(f)
            self.assertEqual(parsed, comparison)

    def test_entries_carry_per_op_histograms(self):
        comparison = compare_results(
            [_result_with_ops()],
            _baseline_doc(ops_per_sec=8_000, p99_ms=0.12,
                          histograms_by_op=_baseline_histograms()),
            _workload_dict(_workload()), "prev.json")
        entry = comparison["entries"][0]
        # The current run's histograms are the result's own
        # per-op histograms — same buckets as the single-run
        # report, from the same helper.
        self.assertEqual(entry["histograms_by_op"],
                         _result_with_ops().per_op_histograms)
        self.assertEqual(
            entry["histograms_by_op"]["SET"][0],
            {"upper_ms": 0.1, "count": 50})
        self.assertEqual(
            entry["histograms_by_op"]["GET"][1],
            {"upper_ms": 0.25, "count": 50})
        # The baseline run's histograms come from the baseline
        # report, with the GETs in a slower bucket.
        self.assertEqual(entry["baseline_histograms_by_op"],
                         _baseline_histograms())
        self.assertEqual(
            entry["baseline_histograms_by_op"]["GET"][2],
            {"upper_ms": 0.5, "count": 50})

    def test_baseline_without_histograms_is_none(self):
        # A report written before 0.32.0 carries no
        # histograms_by_op: the field is None, not invented.
        comparison = compare_results(
            [_result_with_ops()], _baseline_doc(),
            _workload_dict(_workload()), "prev.json")
        entry = comparison["entries"][0]
        self.assertEqual(entry["histograms_by_op"],
                         _result_with_ops().per_op_histograms)
        self.assertIsNone(entry["baseline_histograms_by_op"])

    def test_malformed_baseline_histograms_are_ignored(self):
        # A hand-made baseline file may carry anything: a shape
        # the renderer cannot draw reads as no baseline
        # histograms instead of crashing the report.
        for bad in ({"SET": "not a list"}, {"SET": [{"count": 1}]},
                    ["SET"], "histograms"):
            doc = _baseline_doc(histograms_by_op=bad)
            comparison = compare_results(
                [_result_with_ops()], doc,
                _workload_dict(_workload()), "prev.json")
            self.assertIsNone(
                comparison["entries"][0]["baseline_histograms_by_op"])

    def test_entries_carry_per_op_deltas(self):
        # Current run: SET 50 ops at 0.1 ms over 0.01 s — 5,000
        # ops/sec, p99 0.1 ms; GET 50 ops at 0.2 ms — 5,000
        # ops/sec, p99 0.2 ms. Baseline: SET 4,000 ops/sec at
        # p99 0.2 ms, GET 5,000 ops/sec at p99 0.1 ms.
        comparison = compare_results(
            [_result_with_ops()],
            _baseline_doc(ops_per_sec=8_000, p99_ms=0.12,
                          per_op=_baseline_per_op()),
            _workload_dict(_workload()), "prev.json")
        per_op = comparison["entries"][0]["per_op"]
        self.assertEqual([row["op"] for row in per_op],
                         ["SET", "GET"])
        set_row, get_row = per_op
        self.assertEqual(set_row["ops"], 50)
        self.assertAlmostEqual(set_row["ops_per_sec"], 5_000)
        self.assertEqual(set_row["baseline_ops_per_sec"], 4_000)
        self.assertAlmostEqual(set_row["ops_sec_delta_pct"], 25.0)
        self.assertAlmostEqual(set_row["p50_ms"], 0.1)
        self.assertEqual(set_row["baseline_p50_ms"], 0.2)
        self.assertAlmostEqual(set_row["p99_ms"], 0.1)
        self.assertEqual(set_row["baseline_p99_ms"], 0.2)
        self.assertAlmostEqual(set_row["p99_delta_pct"], -50.0)
        self.assertAlmostEqual(get_row["ops_sec_delta_pct"], 0.0)
        self.assertEqual(get_row["baseline_ops_per_sec"], 5_000)
        self.assertAlmostEqual(get_row["p50_ms"], 0.2)
        self.assertEqual(get_row["baseline_p50_ms"], 0.1)
        self.assertAlmostEqual(get_row["p99_delta_pct"], 100.0)

    def test_op_missing_from_baseline_has_no_delta(self):
        # The baseline ran SET only: GET keeps its current
        # numbers with the baseline fields and deltas None.
        baseline_per_op = {"SET": {"count": 50, "ops_per_sec": 4_000,
                                   "p99_ms": 0.2}}
        comparison = compare_results(
            [_result_with_ops()],
            _baseline_doc(per_op=baseline_per_op),
            _workload_dict(_workload()), "prev.json")
        per_op = comparison["entries"][0]["per_op"]
        self.assertAlmostEqual(
            per_op[0]["ops_sec_delta_pct"], 25.0)
        self.assertAlmostEqual(per_op[0]["p50_ms"], 0.1)
        # The inline baseline carries no p50, like a history
        # record: the field is None, not invented.
        self.assertIsNone(per_op[0]["baseline_p50_ms"])
        self.assertIsNone(per_op[1]["baseline_ops_per_sec"])
        self.assertIsNone(per_op[1]["baseline_p99_ms"])
        self.assertIsNone(per_op[1]["ops_sec_delta_pct"])
        self.assertIsNone(per_op[1]["p99_delta_pct"])
        self.assertAlmostEqual(per_op[1]["ops_per_sec"], 5_000)
        self.assertAlmostEqual(per_op[1]["p99_ms"], 0.2)

    def test_baseline_without_per_op_keeps_current_numbers(self):
        # A report written before per-op stats existed carries
        # no per_op: the rows still list this run's numbers, with
        # the baseline fields and deltas None, not invented.
        comparison = compare_results(
            [_result_with_ops()], _baseline_doc(),
            _workload_dict(_workload()), "prev.json")
        per_op = comparison["entries"][0]["per_op"]
        self.assertEqual([row["op"] for row in per_op],
                         ["SET", "GET"])
        for row in per_op:
            self.assertIsNone(row["baseline_ops_per_sec"])
            self.assertIsNone(row["baseline_p99_ms"])
            self.assertIsNone(row["ops_sec_delta_pct"])
            self.assertIsNone(row["p99_delta_pct"])

    def test_error_only_op_carries_null_p99_and_error_count(self):
        # A current run whose SETs all failed carries SET in the
        # delta rows with 0 ops/sec, a null p99 and a null p99
        # delta — there is no latency to compare — while its
        # ops/sec delta still compares (0 against the baseline's
        # rate) and both sides' error counts still show.
        current = {
            "SET": {"count": 0, "ops_per_sec": 0.0, "mean_ms": None,
                    "p50_ms": None, "p95_ms": None, "p99_ms": None,
                    "min_ms": None, "max_ms": None, "errors": 50},
            "GET": {"count": 50, "ops_per_sec": 5_000,
                    "mean_ms": 0.2, "p50_ms": 0.2, "p95_ms": 0.2,
                    "p99_ms": 0.2, "min_ms": 0.2, "max_ms": 0.2,
                    "errors": 0},
        }
        rows = _per_op_deltas(
            current, _per_op_or_none(_baseline_per_op_with_errors()))
        set_row, get_row = rows
        self.assertEqual(set_row["op"], "SET")
        self.assertEqual(set_row["ops"], 0)
        self.assertEqual(set_row["ops_per_sec"], 0.0)
        self.assertEqual(set_row["baseline_ops_per_sec"], 4_000)
        self.assertAlmostEqual(set_row["ops_sec_delta_pct"], -100.0)
        self.assertIsNone(set_row["p50_ms"])
        self.assertIsNone(set_row["p99_ms"])
        self.assertEqual(set_row["baseline_p99_ms"], 0.2)
        self.assertIsNone(set_row["p99_delta_pct"])
        self.assertEqual(set_row["errors"], 50)
        self.assertEqual(set_row["baseline_errors"], 1)
        self.assertAlmostEqual(get_row["p99_delta_pct"], 100.0)

    def test_error_only_baseline_op_has_null_p99_delta(self):
        # The baseline's SETs all failed too: its p99 is null,
        # so the current run's SET p99 delta is null as well,
        # while the ops/sec delta still compares.
        baseline = {
            "SET": {"count": 0, "ops_per_sec": 0.0, "mean_ms": None,
                    "p50_ms": None, "p95_ms": None, "p99_ms": None,
                    "min_ms": None, "max_ms": None, "errors": 50},
            "GET": {"count": 50, "ops_per_sec": 5_000,
                    "p50_ms": 0.1, "p95_ms": 0.1, "p99_ms": 0.1,
                    "errors": 0},
        }
        rows = _per_op_deltas(_result_with_ops().per_op_summary,
                              _per_op_or_none(baseline))
        set_row = rows[0]
        self.assertEqual(set_row["ops_per_sec"], 5_000)
        self.assertEqual(set_row["baseline_ops_per_sec"], 0.0)
        self.assertIsNone(set_row["ops_sec_delta_pct"])
        self.assertAlmostEqual(set_row["p99_ms"], 0.1)
        self.assertIsNone(set_row["baseline_p99_ms"])
        self.assertIsNone(set_row["p99_delta_pct"])
        self.assertEqual(set_row["baseline_errors"], 50)

    def test_per_op_or_none_accepts_null_p99(self):
        # A per-op mapping with a null p99 (an error-only op,
        # records since 0.94.0) is usable: the whole mapping
        # must not be dropped because one op has no latencies.
        mapping = {
            "SET": {"count": 0, "ops_per_sec": 0.0, "p99_ms": None,
                    "errors": 50},
            "GET": {"count": 50, "ops_per_sec": 5_000,
                    "p99_ms": 0.2, "errors": 0},
        }
        self.assertIs(_per_op_or_none(mapping), mapping)
        # A non-null p99 that is not a number still invalidates
        # the mapping, and so does a missing ops/sec.
        self.assertIsNone(_per_op_or_none({
            "SET": {"ops_per_sec": 0.0, "p99_ms": "fast"}}))
        self.assertIsNone(_per_op_or_none({
            "SET": {"p99_ms": 0.2}}))

    def test_entries_carry_per_op_errors(self):
        # Current run: SET failed twice, GET once; baseline:
        # SET failed once, GET never — the rows carry each
        # side's per-op error count, so the JSON shows whether
        # the op that got slower also started failing.
        comparison = compare_results(
            [_result_with_op_errors()],
            _baseline_doc(ops_per_sec=8_000, p99_ms=0.12,
                          per_op=_baseline_per_op_with_errors()),
            _workload_dict(_workload()), "prev.json")
        per_op = comparison["entries"][0]["per_op"]
        self.assertEqual(per_op[0]["errors"], 2)
        self.assertEqual(per_op[0]["baseline_errors"], 1)
        self.assertEqual(per_op[1]["errors"], 1)
        self.assertEqual(per_op[1]["baseline_errors"], 0)

    def test_baseline_without_per_op_errors_has_none(self):
        # A baseline written before 0.92.0 carries no per-op
        # "errors" key: the field is None, not invented as 0 —
        # the count is unknown, not zero.
        comparison = compare_results(
            [_result_with_op_errors()],
            _baseline_doc(ops_per_sec=8_000, p99_ms=0.12,
                          per_op=_baseline_per_op()),
            _workload_dict(_workload()), "prev.json")
        per_op = comparison["entries"][0]["per_op"]
        self.assertEqual(per_op[0]["errors"], 2)
        self.assertIsNone(per_op[0]["baseline_errors"])
        self.assertEqual(per_op[1]["errors"], 1)
        self.assertIsNone(per_op[1]["baseline_errors"])

    def test_op_missing_from_baseline_has_no_baseline_errors(self):
        # The baseline ran SET only: GET's baseline errors are
        # None, like its other baseline fields.
        baseline_per_op = {"SET": {"count": 50, "ops_per_sec": 4_000,
                                   "p99_ms": 0.2, "errors": 1}}
        comparison = compare_results(
            [_result_with_op_errors()],
            _baseline_doc(per_op=baseline_per_op),
            _workload_dict(_workload()), "prev.json")
        per_op = comparison["entries"][0]["per_op"]
        self.assertEqual(per_op[0]["baseline_errors"], 1)
        self.assertIsNone(per_op[1]["baseline_errors"])
        self.assertIsNone(per_op[1]["baseline_ops_per_sec"])

    def test_entries_carry_best_worst(self):
        # Same numbers as test_entries_carry_per_op_deltas: SET
        # +25.0% ops/sec and -50.0% p99, GET +0.0% and +100.0% —
        # so SET is best on both measures and GET worst on both.
        comparison = compare_results(
            [_result_with_ops()],
            _baseline_doc(ops_per_sec=8_000, p99_ms=0.12,
                          per_op=_baseline_per_op(),
                          histograms_by_op=_baseline_histograms()),
            _workload_dict(_workload()), "prev.json")
        best_worst = comparison["entries"][0]["best_worst"]
        self.assertEqual(best_worst["best_by_ops_sec"]["op"], "SET")
        self.assertAlmostEqual(
            best_worst["best_by_ops_sec"]["ops_sec_delta_pct"], 25.0)
        self.assertEqual(best_worst["worst_by_ops_sec"]["op"], "GET")
        self.assertAlmostEqual(
            best_worst["worst_by_ops_sec"]["ops_sec_delta_pct"], 0.0)
        self.assertEqual(best_worst["best_by_p99"]["op"], "SET")
        self.assertAlmostEqual(
            best_worst["best_by_p99"]["p99_delta_pct"], -50.0)
        self.assertEqual(best_worst["worst_by_p99"]["op"], "GET")
        self.assertAlmostEqual(
            best_worst["worst_by_p99"]["p99_delta_pct"], 100.0)
        self.assertEqual(best_worst["notes"], [])
        # Each pick carries its op's latency histogram from both
        # runs: SET ran at 0.1 ms in both, so its two shapes
        # match; GET ran at 0.2 ms now and 0.4 ms before, so its
        # two shapes differ — the test can tell them apart.
        self.assertEqual(
            best_worst["best_by_ops_sec"]["histogram"],
            histogram([100_000] * 50))
        self.assertEqual(
            best_worst["best_by_ops_sec"]["baseline_histogram"],
            histogram([100_000] * 50))
        self.assertEqual(
            best_worst["worst_by_p99"]["histogram"],
            histogram([200_000] * 50))
        self.assertEqual(
            best_worst["worst_by_p99"]["baseline_histogram"],
            histogram([400_000] * 50))
        # The picked ops' per-op histogram comparison table:
        # SET ran at 0.1 ms in both runs, so its p50/p99 are
        # unchanged and its buckets did not move; GET ran at
        # 0.2 ms now and 0.4 ms before, so its p99 doubled and
        # its whole share moved from the <= 0.5 ms bucket to
        # the <= 0.25 ms bucket.
        histogram_comparison = best_worst["histogram_comparison"]
        self.assertEqual(histogram_comparison["from"], "prev")
        self.assertEqual(histogram_comparison["to"], "now")
        self.assertEqual(histogram_comparison["notes"], [])
        rows = histogram_comparison["rows"]
        self.assertEqual([row["op"] for row in rows],
                         ["SET", "GET"])
        set_row, get_row = rows
        self.assertAlmostEqual(set_row["p50_from_ms"], 0.2)
        self.assertAlmostEqual(set_row["p50_to_ms"], 0.1)
        self.assertAlmostEqual(set_row["p99_from_ms"], 0.2)
        self.assertAlmostEqual(set_row["p99_to_ms"], 0.1)
        self.assertAlmostEqual(set_row["p99_change_pct"], -50.0)
        self.assertAlmostEqual(set_row["bucket_drift_pp"], 0.0)
        self.assertEqual(set_row["bucket_drift_bucket"], "<= 0.1 ms")
        self.assertAlmostEqual(get_row["p50_from_ms"], 0.1)
        self.assertAlmostEqual(get_row["p50_to_ms"], 0.2)
        self.assertAlmostEqual(get_row["p99_from_ms"], 0.1)
        self.assertAlmostEqual(get_row["p99_to_ms"], 0.2)
        self.assertAlmostEqual(get_row["p99_change_pct"], 100.0)
        self.assertAlmostEqual(get_row["bucket_drift_pp"], 100.0)
        self.assertEqual(get_row["bucket_drift_bucket"], "<= 0.25 ms")

    def test_best_worst_histogram_comparison_without_baseline_histograms(
            self):
        # A baseline with per-op stats but no histograms — a
        # report written before 0.32.0, or a history baseline —
        # still picks best/worst ops, but there is no histogram
        # comparison table: a note names the reason instead.
        comparison = compare_results(
            [_result_with_ops()],
            _baseline_doc(ops_per_sec=8_000, p99_ms=0.12,
                          per_op=_baseline_per_op()),
            _workload_dict(_workload()), "prev.json")
        histogram_comparison = (
            comparison["entries"][0]["best_worst"]
            ["histogram_comparison"])
        self.assertEqual(histogram_comparison["from"], "prev")
        self.assertEqual(histogram_comparison["to"], "now")
        self.assertIsNone(histogram_comparison["rows"])
        self.assertEqual(histogram_comparison["notes"], [
            "The baseline run carries no per-op histograms, so "
            "there is no histogram comparison for the best/worst "
            "ops."])

    def test_best_worst_histogram_comparison_without_baseline_per_op(
            self):
        # A baseline with no per-op stats has no best/worst
        # picks and no histogram comparison table either.
        comparison = compare_results(
            [_result_with_ops()], _baseline_doc(),
            _workload_dict(_workload()), "prev.json")
        histogram_comparison = (
            comparison["entries"][0]["best_worst"]
            ["histogram_comparison"])
        self.assertIsNone(histogram_comparison["rows"])
        self.assertEqual(histogram_comparison["notes"], [
            "The baseline carries no per-operation stats, so "
            "there is no histogram comparison for the best/worst "
            "ops."])

    def test_best_worst_histogram_comparison_baseline_without_p50(
            self):
        # A baseline whose per-op stats carry no p50 — a history
        # record carries only ops/sec and p99 — still gets a
        # table: the previous p50 reads as None, and the p99
        # change and drift still compute from the histograms.
        baseline_per_op = {
            "SET": {"count": 50, "ops_per_sec": 4_000,
                    "p99_ms": 0.2},
            "GET": {"count": 50, "ops_per_sec": 5_000,
                    "p99_ms": 0.1},
        }
        comparison = compare_results(
            [_result_with_ops()],
            _baseline_doc(ops_per_sec=8_000, p99_ms=0.12,
                          per_op=baseline_per_op,
                          histograms_by_op=_baseline_histograms()),
            _workload_dict(_workload()), "prev.json")
        histogram_comparison = (
            comparison["entries"][0]["best_worst"]
            ["histogram_comparison"])
        self.assertEqual(histogram_comparison["notes"], [])
        rows = histogram_comparison["rows"]
        self.assertEqual([row["op"] for row in rows],
                         ["SET", "GET"])
        self.assertIsNone(rows[0]["p50_from_ms"])
        self.assertAlmostEqual(rows[0]["p50_to_ms"], 0.1)
        self.assertAlmostEqual(rows[0]["p99_change_pct"], -50.0)
        self.assertIsNone(rows[1]["p50_from_ms"])
        self.assertAlmostEqual(rows[1]["p50_to_ms"], 0.2)
        self.assertAlmostEqual(rows[1]["p99_change_pct"], 100.0)

    def test_entries_carry_per_op_histogram_comparison(self):
        # The same fixture as test_entries_carry_best_worst:
        # SET +25.0% ops/sec and -50.0% p99, GET +0.0% and
        # +100.0% — so the all-ops table carries one row per op
        # that ran, with the same numbers as the per-op delta
        # table and the best/worst comparison's rows for those
        # ops, and the bucket drift from both runs' histograms.
        comparison = compare_results(
            [_result_with_ops()],
            _baseline_doc(ops_per_sec=8_000, p99_ms=0.12,
                          per_op=_baseline_per_op(),
                          histograms_by_op=_baseline_histograms()),
            _workload_dict(_workload()), "prev.json")
        per_op_comparison = (
            comparison["entries"][0]["per_op_histogram_comparison"])
        self.assertEqual(per_op_comparison["from"], "prev")
        self.assertEqual(per_op_comparison["to"], "now")
        self.assertEqual(per_op_comparison["notes"], [])
        rows = per_op_comparison["rows"]
        self.assertEqual([row["op"] for row in rows],
                         ["SET", "GET"])
        set_row, get_row = rows
        self.assertAlmostEqual(set_row["p50_from_ms"], 0.2)
        self.assertAlmostEqual(set_row["p50_to_ms"], 0.1)
        self.assertAlmostEqual(set_row["p99_from_ms"], 0.2)
        self.assertAlmostEqual(set_row["p99_to_ms"], 0.1)
        self.assertAlmostEqual(set_row["p99_change_pct"], -50.0)
        self.assertAlmostEqual(set_row["bucket_drift_pp"], 0.0)
        self.assertEqual(set_row["bucket_drift_bucket"], "<= 0.1 ms")
        self.assertAlmostEqual(get_row["p50_from_ms"], 0.1)
        self.assertAlmostEqual(get_row["p50_to_ms"], 0.2)
        self.assertAlmostEqual(get_row["p99_from_ms"], 0.1)
        self.assertAlmostEqual(get_row["p99_to_ms"], 0.2)
        self.assertAlmostEqual(get_row["p99_change_pct"], 100.0)
        self.assertAlmostEqual(get_row["bucket_drift_pp"], 100.0)
        self.assertEqual(get_row["bucket_drift_bucket"], "<= 0.25 ms")

    def test_histogram_comparison_rows_carry_per_op_error_counts(self):
        # The current run failed 2 SETs and 1 GET, the baseline
        # 1 SET and no GETs: both histogram comparison tables —
        # the all-ops table and the best/worst picks' table —
        # carry each side's count on the row, so a shape move
        # that came with failures reads as one, and the
        # Markdown tables show an Errors column per side.
        comparison = compare_results(
            [_result_with_op_errors()],
            _baseline_doc(ops_per_sec=8_000, p99_ms=0.12,
                          per_op=_baseline_per_op_with_errors(),
                          histograms_by_op=_baseline_histograms()),
            _workload_dict(_workload()), "prev.json")
        entry = comparison["entries"][0]
        rows = {row["op"]: row for row in
                entry["per_op_histogram_comparison"]["rows"]}
        self.assertEqual(rows["SET"]["errors_to"], 2)
        self.assertEqual(rows["SET"]["errors_from"], 1)
        self.assertEqual(rows["GET"]["errors_to"], 1)
        self.assertEqual(rows["GET"]["errors_from"], 0)
        best_worst_rows = {row["op"]: row for row in
                           entry["best_worst"]["histogram_comparison"]
                           ["rows"]}
        self.assertEqual(best_worst_rows["SET"]["errors_to"], 2)
        self.assertEqual(best_worst_rows["SET"]["errors_from"], 1)
        self.assertEqual(best_worst_rows["GET"]["errors_to"], 1)
        self.assertEqual(best_worst_rows["GET"]["errors_from"], 0)
        text = render_markdown(
            [_result_with_op_errors()], _workload(), "kvbench",
            comparison)
        self.assertIn("| Errors prev | Errors now |", text)
        self.assertIn("| SET | 0.200 | 0.100 | 0.200 | 0.100 | "
                      "-50.0% | +0.0 pp (<= 0.1 ms) | 1 | 2 |", text)
        self.assertIn("| GET | 0.100 | 0.200 | 0.100 | 0.200 | "
                      "+100.0% | +100.0 pp (<= 0.25 ms) | 0 | 1 |",
                      text)

    def test_histogram_comparison_rows_with_missing_baseline_errors(
            self):
        # The baseline carries no per-op error counts — a report
        # written before 0.92.0: the rows read None on that side
        # instead of claiming 0 errors, while the current run
        # records 0 for an op that never failed — and the
        # Markdown tables show an Errors column per side anyway,
        # with n/a where the count is unknown.
        comparison = compare_results(
            [_result_with_ops()],
            _baseline_doc(ops_per_sec=8_000, p99_ms=0.12,
                          per_op=_baseline_per_op(),
                          histograms_by_op=_baseline_histograms()),
            _workload_dict(_workload()), "prev.json")
        entry = comparison["entries"][0]
        for row in entry["per_op_histogram_comparison"]["rows"]:
            self.assertEqual(row["errors_to"], 0)
            self.assertIsNone(row["errors_from"])
        for row in entry["best_worst"]["histogram_comparison"]["rows"]:
            self.assertEqual(row["errors_to"], 0)
            self.assertIsNone(row["errors_from"])
        text = render_markdown(
            [_result_with_ops()], _workload(), "kvbench", comparison)
        self.assertIn("| Errors prev | Errors now |", text)
        self.assertIn("| SET | 0.200 | 0.100 | 0.200 | 0.100 | "
                      "-50.0% | +0.0 pp (<= 0.1 ms) | n/a | 0 |", text)

    def test_histogram_comparison_table_without_error_counts(
            self):
        # Rows that carry no per-op error counts at all — both
        # sides recorded before counts existed: the shared
        # table helper renders no Errors columns for them,
        # instead of a bare n/a column.
        from kvbench.report import _histogram_comparison_table_lines
        rows = [{
            "op": "SET",
            "p50_from_ms": 0.2,
            "p50_to_ms": 0.1,
            "p99_from_ms": 0.2,
            "p99_to_ms": 0.1,
            "p99_change_pct": -50.0,
            "bucket_drift_pp": 0.0,
            "bucket_drift_bucket": "<= 0.1 ms",
        }]
        lines = _histogram_comparison_table_lines(
            "#### per-op histogram comparison", "prev", "now", rows)
        text = "\n".join(lines)
        self.assertNotIn("Errors", text)
        self.assertIn(
            "| SET | 0.200 | 0.100 | 0.200 | 0.100 | -50.0% | "
            "+0.0 pp (<= 0.1 ms) |",
            text)

    def test_per_op_histogram_comparison_without_baseline_histograms(
            self):
        # A baseline with per-op stats but no histograms — a
        # report written before 0.32.0, or a history baseline —
        # still gets per-op deltas, but there is no per-op
        # histogram comparison table: a note names the reason
        # instead.
        comparison = compare_results(
            [_result_with_ops()],
            _baseline_doc(ops_per_sec=8_000, p99_ms=0.12,
                          per_op=_baseline_per_op()),
            _workload_dict(_workload()), "prev.json")
        per_op_comparison = (
            comparison["entries"][0]["per_op_histogram_comparison"])
        self.assertEqual(per_op_comparison["from"], "prev")
        self.assertEqual(per_op_comparison["to"], "now")
        self.assertIsNone(per_op_comparison["rows"])
        self.assertEqual(per_op_comparison["notes"], [
            "The baseline run carries no per-op histograms, so "
            "there is no per-op histogram comparison."])

    def test_per_op_histogram_comparison_without_baseline_per_op(
            self):
        # A baseline with no per-op stats has no previous-side
        # percentiles at all, so there is no per-op histogram
        # comparison table even when the current run carries
        # histograms.
        comparison = compare_results(
            [_result_with_ops()], _baseline_doc(),
            _workload_dict(_workload()), "prev.json")
        per_op_comparison = (
            comparison["entries"][0]["per_op_histogram_comparison"])
        self.assertIsNone(per_op_comparison["rows"])
        self.assertEqual(per_op_comparison["notes"], [
            "The baseline carries no per-operation stats, so "
            "there is no per-op histogram comparison."])

    def test_per_op_histogram_comparison_baseline_without_p50(
            self):
        # A baseline whose per-op stats carry no p50 — a history
        # record carries only ops/sec and p99 — still gets a
        # table: the previous p50 reads as None, and the p99
        # change and drift still compute from the histograms.
        baseline_per_op = {
            "SET": {"count": 50, "ops_per_sec": 4_000,
                    "p99_ms": 0.2},
            "GET": {"count": 50, "ops_per_sec": 5_000,
                    "p99_ms": 0.1},
        }
        comparison = compare_results(
            [_result_with_ops()],
            _baseline_doc(ops_per_sec=8_000, p99_ms=0.12,
                          per_op=baseline_per_op,
                          histograms_by_op=_baseline_histograms()),
            _workload_dict(_workload()), "prev.json")
        per_op_comparison = (
            comparison["entries"][0]["per_op_histogram_comparison"])
        self.assertEqual(per_op_comparison["notes"], [])
        rows = per_op_comparison["rows"]
        self.assertEqual([row["op"] for row in rows],
                         ["SET", "GET"])
        self.assertIsNone(rows[0]["p50_from_ms"])
        self.assertAlmostEqual(rows[0]["p50_to_ms"], 0.1)
        self.assertAlmostEqual(rows[0]["p99_change_pct"], -50.0)
        self.assertIsNone(rows[1]["p50_from_ms"])
        self.assertAlmostEqual(rows[1]["p50_to_ms"], 0.2)
        self.assertAlmostEqual(rows[1]["p99_change_pct"], 100.0)

    def test_best_worst_without_baseline_histograms(self):
        # A baseline with per-op stats but no histograms — a
        # report written before 0.32.0, or a history baseline —
        # still picks best/worst ops, but each pick carries only
        # this run's histogram and None for the baseline's.
        comparison = compare_results(
            [_result_with_ops()],
            _baseline_doc(ops_per_sec=8_000, p99_ms=0.12,
                          per_op=_baseline_per_op()),
            _workload_dict(_workload()), "prev.json")
        best_worst = comparison["entries"][0]["best_worst"]
        self.assertEqual(
            best_worst["best_by_ops_sec"]["histogram"],
            histogram([100_000] * 50))
        self.assertIsNone(
            best_worst["best_by_ops_sec"]["baseline_histogram"])
        self.assertEqual(
            best_worst["worst_by_p99"]["histogram"],
            histogram([200_000] * 50))
        self.assertIsNone(
            best_worst["worst_by_p99"]["baseline_histogram"])

    def test_best_worst_single_op(self):
        # Only SET ran: the best and worst op are the same op,
        # and a note says so instead of a spread.
        result = BenchmarkResult(
            name="cinder (127.0.0.1:6379)",
            ops=50, elapsed_s=0.01, errors=0,
            latencies_ns=[100_000] * 50,
            latencies_by_op={"SET": [100_000] * 50})
        baseline_per_op = {"SET": {"count": 50, "ops_per_sec": 4_000,
                                   "p99_ms": 0.2}}
        comparison = compare_results(
            [result], _baseline_doc(per_op=baseline_per_op),
            _workload_dict(_workload()), "prev.json")
        best_worst = comparison["entries"][0]["best_worst"]
        for key in ("best_by_ops_sec", "worst_by_ops_sec",
                    "best_by_p99", "worst_by_p99"):
            self.assertEqual(best_worst[key]["op"], "SET")
        self.assertEqual(best_worst["notes"], [
            "Only one op ran (SET), so the best and worst op are "
            "the same op."])

    def test_best_worst_identical_runs(self):
        # Every per-op delta is 0.0: the picks are the first op
        # in order, and a note says the runs are identical.
        identical_per_op = {
            "SET": {"count": 50, "ops_per_sec": 5_000, "p99_ms": 0.1},
            "GET": {"count": 50, "ops_per_sec": 5_000, "p99_ms": 0.2},
        }
        comparison = compare_results(
            [_result_with_ops()],
            _baseline_doc(per_op=identical_per_op),
            _workload_dict(_workload()), "prev.json")
        best_worst = comparison["entries"][0]["best_worst"]
        for key in ("best_by_ops_sec", "worst_by_ops_sec",
                    "best_by_p99", "worst_by_p99"):
            self.assertEqual(best_worst[key]["op"], "SET")
        self.assertEqual(best_worst["notes"], [
            "The two runs are identical — every op's ops/sec "
            "and p99 are unchanged, so the best and worst op "
            "are the same."])

    def test_best_worst_without_baseline_per_op(self):
        # A baseline with no per-op stats has no best or worst
        # op, and a note says why.
        comparison = compare_results(
            [_result_with_ops()], _baseline_doc(),
            _workload_dict(_workload()), "prev.json")
        best_worst = comparison["entries"][0]["best_worst"]
        for key in ("best_by_ops_sec", "worst_by_ops_sec",
                    "best_by_p99", "worst_by_p99"):
            self.assertIsNone(best_worst[key])
        self.assertEqual(best_worst["notes"], [
            "The baseline carries no per-operation stats, so "
            "there is no best or worst op."])

    def test_best_worst_op_missing_from_baseline(self):
        # The baseline ran SET only: the picks cover SET alone,
        # and a note names GET as left out.
        baseline_per_op = {"SET": {"count": 50, "ops_per_sec": 4_000,
                                   "p99_ms": 0.2}}
        comparison = compare_results(
            [_result_with_ops()],
            _baseline_doc(per_op=baseline_per_op),
            _workload_dict(_workload()), "prev.json")
        best_worst = comparison["entries"][0]["best_worst"]
        for key in ("best_by_ops_sec", "worst_by_ops_sec",
                    "best_by_p99", "worst_by_p99"):
            self.assertEqual(best_worst[key]["op"], "SET")
        self.assertEqual(best_worst["notes"], [
            "GET never ran in the baseline run, so it is not "
            "part of the best/worst picks."])

    def test_malformed_baseline_per_op_is_ignored(self):
        # A hand-made baseline file may carry anything: a shape
        # the comparison cannot read reads as no baseline per-op
        # stats instead of crashing the report.
        for bad in ({"SET": {"ops_per_sec": "fast"}},
                    {"SET": {"p99_ms": 0.2}},
                    {"SET": "not a dict"},
                    ["SET"], "per-op"):
            doc = _baseline_doc(per_op=bad)
            comparison = compare_results(
                [_result_with_ops()], doc,
                _workload_dict(_workload()), "prev.json")
            per_op = comparison["entries"][0]["per_op"]
            self.assertTrue(all(
                row["baseline_ops_per_sec"] is None
                and row["ops_sec_delta_pct"] is None
                for row in per_op))

    def test_faster_run(self):
        # 100 ops at 100us each over 0.01 s: 10,000 ops/sec, p99 0.1 ms.
        # Baseline: 8,000 ops/sec, p99 0.12 ms.
        comparison = compare_results(
            [_result()], _baseline_doc(ops_per_sec=8_000, p99_ms=0.12),
            _workload_dict(_workload()), "prev.json")
        entry = comparison["entries"][0]
        self.assertEqual(entry["name"], "cinder (127.0.0.1:6379)")
        self.assertAlmostEqual(entry["ops_sec_delta_pct"], 25.0)
        self.assertAlmostEqual(entry["p99_delta_pct"], -16.666666, places=4)
        self.assertEqual(entry["verdict"], "faster")
        self.assertFalse(entry["regression"])
        self.assertEqual(comparison["regressions"], 0)
        self.assertTrue(comparison["workload_matches"])
        self.assertEqual(comparison["workload_differences"], [])
        self.assertEqual(comparison["unmatched_baseline"], [])
        self.assertEqual(comparison["unmatched_current"], [])
        self.assertIsNone(comparison["threshold_pct"])

    def test_slower_run(self):
        comparison = compare_results(
            [_result()], _baseline_doc(ops_per_sec=12_000, p99_ms=0.08),
            _workload_dict(_workload()), "prev.json")
        entry = comparison["entries"][0]
        self.assertAlmostEqual(entry["ops_sec_delta_pct"], -16.666666,
                               places=4)
        self.assertAlmostEqual(entry["p99_delta_pct"], 25.0)
        self.assertEqual(entry["verdict"], "slower")
        self.assertFalse(entry["regression"])

    def test_about_the_same_within_one_percent(self):
        comparison = compare_results(
            [_result()], _baseline_doc(ops_per_sec=10_050, p99_ms=0.1005),
            _workload_dict(_workload()), "prev.json")
        entry = comparison["entries"][0]
        self.assertEqual(entry["verdict"], "about the same")
        self.assertFalse(entry["regression"])

    def test_regression_on_ops_sec_drop_past_threshold(self):
        comparison = compare_results(
            [_result()], _baseline_doc(ops_per_sec=12_000, p99_ms=0.1),
            _workload_dict(_workload()), "prev.json",
            threshold_pct=5.0)
        entry = comparison["entries"][0]
        self.assertTrue(entry["regression"])
        self.assertEqual(entry["verdict"], "regression")
        self.assertEqual(comparison["regressions"], 1)
        self.assertEqual(comparison["threshold_pct"], 5.0)

    def test_regression_on_p99_rise_past_threshold(self):
        # Ops/sec identical; p99 up 20% beats the 5% threshold.
        comparison = compare_results(
            [_result()], _baseline_doc(ops_per_sec=10_000, p99_ms=0.08),
            _workload_dict(_workload()), "prev.json",
            threshold_pct=5.0)
        entry = comparison["entries"][0]
        self.assertTrue(entry["regression"])
        self.assertEqual(entry["verdict"], "regression")

    def test_within_threshold_is_not_a_regression(self):
        comparison = compare_results(
            [_result()], _baseline_doc(ops_per_sec=10_400, p99_ms=0.098),
            _workload_dict(_workload()), "prev.json",
            threshold_pct=5.0)
        entry = comparison["entries"][0]
        self.assertFalse(entry["regression"])
        self.assertEqual(entry["verdict"], "slower")
        self.assertEqual(comparison["regressions"], 0)

    def test_unmatched_backends_are_listed(self):
        doc = _baseline_doc()
        doc["results"].append(_baseline_doc(
            name="baseline (dict)", ops_per_sec=50_000)["results"][0])
        comparison = compare_results(
            [_result()], doc, _workload_dict(_workload()), "prev.json")
        self.assertEqual(len(comparison["entries"]), 1)
        self.assertEqual(comparison["unmatched_baseline"],
                         ["baseline (dict)"])
        self.assertEqual(comparison["unmatched_current"], [])
        # The other way round: a current backend missing from the file.
        comparison = compare_results(
            [_result(), _result(name="baseline (dict)")],
            _baseline_doc(), _workload_dict(_workload()), "prev.json")
        self.assertEqual(len(comparison["entries"]), 1)
        self.assertEqual(comparison["unmatched_current"],
                         ["baseline (dict)"])

    def test_workload_differences_flagged(self):
        other = _workload_dict(
            Workload(ops=100, clients=4, keys=10, value_size=8))
        comparison = compare_results(
            [_result()], _baseline_doc(), other, "prev.json")
        self.assertFalse(comparison["workload_matches"])
        self.assertEqual(comparison["workload_differences"], ["clients"])

    def test_zero_baseline_ops_has_no_delta(self):
        comparison = compare_results(
            [_result()], _baseline_doc(ops_per_sec=0, p99_ms=0.0),
            _workload_dict(_workload()), "prev.json")
        entry = comparison["entries"][0]
        self.assertIsNone(entry["ops_sec_delta_pct"])
        self.assertIsNone(entry["p99_delta_pct"])
        self.assertEqual(entry["verdict"], "about the same")
        self.assertFalse(entry["regression"])

    def test_format_verdict(self):
        comparison = compare_results(
            [_result()], _baseline_doc(ops_per_sec=8_000, p99_ms=0.12),
            _workload_dict(_workload()), "prev.json")
        self.assertEqual(
            format_verdict(comparison["entries"][0]),
            "cinder (127.0.0.1:6379): faster — ops/sec +25.0%, "
            "p99 -16.7%, errors now 0, prev 0")
        regressed = compare_results(
            [_result()], _baseline_doc(ops_per_sec=12_000, p99_ms=0.1),
            _workload_dict(_workload()), "prev.json",
            threshold_pct=5.0)
        self.assertEqual(
            format_verdict(regressed["entries"][0], 5.0),
            "cinder (127.0.0.1:6379): regression — ops/sec -16.7%, "
            "errors now 0, prev 0 (beyond the 5% threshold)")

    def test_format_verdict_carries_total_errors(self):
        # The CLI verdict line carries each side's total error
        # count — the same errors / baseline_errors totals the
        # Markdown main table and the JSON entry carry — so a
        # terminal-only run that got faster while failing more
        # does not read as a pure win there. Counts are grouped
        # like the Markdown table's.
        result = _result()
        result.errors = 1_234
        comparison = compare_results(
            [result],
            _baseline_doc(ops_per_sec=8_000, p99_ms=0.12, errors=5),
            _workload_dict(_workload()), "prev.json")
        self.assertEqual(
            format_verdict(comparison["entries"][0]),
            "cinder (127.0.0.1:6379): faster — ops/sec +25.0%, "
            "p99 -16.7%, errors now 1,234, prev 5")
        # The regression line carries them too, before the
        # threshold note.
        regressed = compare_results(
            [result],
            _baseline_doc(ops_per_sec=12_000, p99_ms=0.1, errors=5),
            _workload_dict(_workload()), "prev.json",
            threshold_pct=5.0)
        self.assertEqual(
            format_verdict(regressed["entries"][0], 5.0),
            "cinder (127.0.0.1:6379): regression — ops/sec -16.7%, "
            "errors now 1,234, prev 5 (beyond the 5% threshold)")

    def test_format_verdict_missing_errors_is_na(self):
        # A side with no numeric total — a baseline recorded
        # before error tracking, or a hand-made count that is
        # not a number (a bool included) — reads n/a on that
        # side, not a fabricated 0, while this run's total
        # still shows. An entry built before the totals were
        # kept, carrying neither field, reads n/a on both.
        for baseline_errors in (None, "many", True):
            result = _result()
            result.errors = 7
            comparison = compare_results(
                [result],
                _baseline_doc(ops_per_sec=8_000, p99_ms=0.12,
                              errors=baseline_errors),
                _workload_dict(_workload()), "prev.json")
            self.assertEqual(
                format_verdict(comparison["entries"][0]),
                "cinder (127.0.0.1:6379): faster — ops/sec +25.0%, "
                "p99 -16.7%, errors now 7, prev n/a")
        comparison = compare_results(
            [_result()], _baseline_doc(ops_per_sec=8_000, p99_ms=0.12),
            _workload_dict(_workload()), "prev.json")
        entry = comparison["entries"][0]
        del entry["errors"]
        del entry["baseline_errors"]
        self.assertEqual(
            format_verdict(entry),
            "cinder (127.0.0.1:6379): faster — ops/sec +25.0%, "
            "p99 -16.7%, errors now n/a, prev n/a")
        # A non-numeric current count reads n/a the same way,
        # and formatting leaves the entry untouched.
        entry["errors"] = "many"
        entry["baseline_errors"] = False
        self.assertIn("errors now n/a, prev n/a",
                      format_verdict(entry))
        self.assertEqual(entry["errors"], "many")
        self.assertIs(entry["baseline_errors"], False)


class TestWorkloadDifferences(unittest.TestCase):
    def test_identical_workloads(self):
        self.assertEqual(
            workload_differences(_workload_dict(_workload()),
                                 _workload_dict(_workload())), [])

    def test_missing_baseline_workload(self):
        differences = workload_differences(
            _workload_dict(_workload()), None)
        self.assertIn("clients", differences)
        self.assertIn("ops", differences)


class TestComparisonInReports(unittest.TestCase):
    def _comparison(self, **kwargs):
        return compare_results(
            [_result()],
            _baseline_doc(**kwargs),
            _workload_dict(_workload()), "prev.json")

    def test_markdown_per_op_histograms(self):
        comparison = compare_results(
            [_result_with_ops()],
            _baseline_doc(ops_per_sec=8_000, p99_ms=0.12,
                          histograms_by_op=_baseline_histograms()),
            _workload_dict(_workload()), "prev.json")
        text = render_markdown([_result_with_ops()], _workload(),
                               "kvbench", comparison)
        # One block per run, drawn by the shared helper: the
        # current run's SETs land in the 0.1 ms bucket, the
        # baseline run's GETs in the 0.5 ms bucket.
        self.assertIn(
            "#### cinder (127.0.0.1:6379) — per-op latency histogram "
            "(now)", text)
        self.assertIn(
            "#### cinder (127.0.0.1:6379) — per-op latency histogram "
            "(prev)", text)
        self.assertIn("SET (50 ops)", text)
        self.assertIn("- <= 0.1 ms: 50 (100.0%)", text)
        self.assertIn("GET (50 ops)", text)
        self.assertIn("- <= 0.5 ms: 50 (100.0%)", text)
        self.assertIn("per-operation latency histograms", text)

    def test_markdown_baseline_without_histograms_notes_it(self):
        comparison = compare_results(
            [_result_with_ops()], _baseline_doc(),
            _workload_dict(_workload()), "prev.json")
        text = render_markdown([_result_with_ops()], _workload(),
                               "kvbench", comparison)
        self.assertIn(
            "#### cinder (127.0.0.1:6379) — per-op latency histogram "
            "(now)", text)
        self.assertNotIn("per-op latency histogram (prev)", text)
        self.assertIn("the baseline report carries no per-op "
                      "histograms", text)

    def test_markdown_history_baseline_notes_it(self):
        # A history baseline carries no per-op histograms either,
        # and the note names the history file as the reason.
        comparison = compare_results(
            [_result_with_ops()], _baseline_doc(),
            _workload_dict(_workload()),
            "history.jsonl (history run -1)", source="history")
        text = render_markdown([_result_with_ops()], _workload(),
                               "kvbench", comparison)
        self.assertIn(
            "#### cinder (127.0.0.1:6379) — per-op latency histogram "
            "(now)", text)
        self.assertNotIn("per-op latency histogram (prev)", text)
        self.assertIn("the history file carries no per-op "
                      "histograms", text)

    def test_markdown_per_op_delta_table(self):
        comparison = compare_results(
            [_result_with_ops()],
            _baseline_doc(ops_per_sec=8_000, p99_ms=0.12,
                          per_op=_baseline_per_op()),
            _workload_dict(_workload()), "prev.json")
        text = render_markdown([_result_with_ops()], _workload(),
                               "kvbench", comparison)
        self.assertIn(
            "#### cinder (127.0.0.1:6379) — per-op p99 / ops-sec "
            "deltas", text)
        self.assertIn(
            "| Op | Ops/sec now | Ops/sec prev | Ops/sec Δ | "
            "p99 now (ms) | p99 prev (ms) | p99 Δ | Errors now | "
            "Errors prev |", text)
        # SET: 5,000 now vs 4,000 prev (+25.0%), p99 0.100 vs
        # 0.200 (-50.0%); GET: 5,000 vs 5,000 (+0.0%), p99 0.200
        # vs 0.100 (+100.0%). Neither run recorded per-op errors
        # here — this run had none, the baseline fixture carries
        # no "errors" key — so the current side reads 0 and the
        # baseline side n/a.
        self.assertIn(
            "| SET | 5,000 | 4,000 | +25.0% | 0.100 | 0.200 | "
            "-50.0% | 0 | n/a |", text)
        self.assertIn(
            "| GET | 5,000 | 5,000 | +0.0% | 0.200 | 0.100 | "
            "+100.0% | 0 | n/a |", text)
        self.assertIn("per-operation p99 / ops-sec delta table", text)

    def test_markdown_per_op_delta_table_shows_errors(self):
        # Both sides recorded per-op errors: SET failed twice
        # now and once before, GET once now and never before —
        # the Errors columns show each side's count, so a
        # comparison shows whether the op that got slower also
        # started failing.
        comparison = compare_results(
            [_result_with_op_errors()],
            _baseline_doc(ops_per_sec=8_000, p99_ms=0.12,
                          per_op=_baseline_per_op_with_errors()),
            _workload_dict(_workload()), "prev.json")
        text = render_markdown([_result_with_op_errors()],
                               _workload(), "kvbench", comparison)
        self.assertIn(
            "| Op | Ops/sec now | Ops/sec prev | Ops/sec Δ | "
            "p99 now (ms) | p99 prev (ms) | p99 Δ | Errors now | "
            "Errors prev |", text)
        self.assertIn(
            "| SET | 5,000 | 4,000 | +25.0% | 0.100 | 0.200 | "
            "-50.0% | 2 | 1 |", text)
        self.assertIn(
            "| GET | 5,000 | 5,000 | +0.0% | 0.200 | 0.100 | "
            "+100.0% | 1 | 0 |", text)

    def test_per_op_delta_table_without_error_counts_has_no_errors_columns(self):
        # Rows that carry no error counts — sweep-step rows,
        # whose numbers come from histogram buckets — render
        # exactly as before, with no Errors columns.
        lines = _per_op_delta_table_lines(
            "per-op p99 / ops-sec deltas",
            [{"op": "SET", "ops": 50, "ops_per_sec": 5_000,
              "baseline_ops_per_sec": 4_000,
              "ops_sec_delta_pct": 25.0, "p50_ms": 0.1,
              "baseline_p50_ms": 0.2, "p99_ms": 0.1,
              "baseline_p99_ms": 0.2, "p99_delta_pct": -50.0}])
        text = "\n".join(lines)
        self.assertNotIn("Errors", text)
        self.assertIn(
            "| SET | 5,000 | 4,000 | +25.0% | 0.100 | 0.200 | "
            "-50.0% |", text)

    def test_json_carries_per_op_errors(self):
        # The JSON report carries the same error counts as the
        # Markdown table — one field per side on each per-op
        # row — so a script reading the report sees what the
        # table shows.
        parsed = json.loads(render_json(
            [_result_with_op_errors()], _workload(), "kvbench",
            compare_results(
                [_result_with_op_errors()],
                _baseline_doc(ops_per_sec=8_000, p99_ms=0.12,
                              per_op=_baseline_per_op_with_errors()),
                _workload_dict(_workload()), "prev.json")))
        per_op = parsed["comparison"]["entries"][0]["per_op"]
        self.assertEqual(per_op[0]["errors"], 2)
        self.assertEqual(per_op[0]["baseline_errors"], 1)
        self.assertEqual(per_op[1]["errors"], 1)
        self.assertEqual(per_op[1]["baseline_errors"], 0)

    def test_markdown_sweep_comparison_table(self):
        result = _result_with_ops()
        result.sweep = [
            {"keys": 100, "ops": 100, "ops_per_sec": 12_000,
             "mean_ms": 0.10, "p99_ms": 0.10},
            {"keys": 1000, "ops": 100, "ops_per_sec": 9_000,
             "mean_ms": 0.15, "p99_ms": 0.15},
        ]
        comparison = compare_results(
            [result],
            _baseline_doc(ops_per_sec=8_000, p99_ms=0.12,
                          sweeps={"keyspace_sweep": [
                              {"keys": 100, "ops": 100,
                               "ops_per_sec": 10_000, "p99_ms": 0.12},
                              {"keys": 1000, "ops": 100,
                               "ops_per_sec": 9_000, "p99_ms": 0.15},
                          ]}),
            _workload_dict(_workload()), "prev.json")
        text = render_markdown([result], _workload(),
                               "kvbench", comparison)
        self.assertIn(
            "#### cinder (127.0.0.1:6379) — Keyspace sweep vs "
            "previous run", text)
        self.assertIn(
            "| Step | Ops/sec now | Ops/sec prev | Ops/sec Δ | "
            "p99 now (ms) | p99 prev (ms) | p99 Δ | "
            "Errors now | Errors prev |", text)
        # 100 keys: 12,000 now vs 10,000 prev (+20.0%), p99
        # 0.100 vs 0.120 (-16.7%); 1000 keys unchanged.
        self.assertIn(
            "| 100 keys | 12,000 | 10,000 | +20.0% | 0.100 | 0.120 | "
            "-16.7% | n/a | n/a |", text)
        self.assertIn(
            "| 1,000 keys | 9,000 | 9,000 | +0.0% | 0.150 | 0.150 | "
            "+0.0% | n/a | n/a |", text)

    def test_sweep_comparison_carries_total_errors(self):
        # Each sweep-step comparison row carries each side's
        # total error count (its per-op counts summed) under
        # "errors"/"baseline_errors", and the Markdown table
        # shows them as Errors now/prev columns, so a step that
        # got faster than the baseline while failing more does
        # not read as a pure win. An empty count mapping reads
        # 0; a side with no counts (recorded before 0.95.0) or
        # counts that are not all numbers reads n/a (null in
        # JSON), not a fabricated 0; a step the baseline never
        # ran keeps its current total with baseline n/a.
        result = _result_with_ops()
        result.sweep = [
            {"keys": 100, "ops": 100, "ops_per_sec": 12_000,
             "mean_ms": 0.10, "p99_ms": 0.10,
             "errors_by_op": {"SET": 3, "GET": 2}},
            {"keys": 1000, "ops": 100, "ops_per_sec": 9_000,
             "mean_ms": 0.15, "p99_ms": 0.15,
             "errors_by_op": {}},
            {"keys": 10000, "ops": 100, "ops_per_sec": 8_000,
             "mean_ms": 0.20, "p99_ms": 0.20,
             "errors_by_op": {"SET": 1_234}},
        ]
        comparison = compare_results(
            [result],
            _baseline_doc(ops_per_sec=8_000, p99_ms=0.12,
                          sweeps={"keyspace_sweep": [
                              {"keys": 100, "ops": 100,
                               "ops_per_sec": 10_000, "p99_ms": 0.12,
                               "errors_by_op": {"SET": 1}},
                              {"keys": 1000, "ops": 100,
                               "ops_per_sec": 9_000, "p99_ms": 0.15,
                               "errors_by_op": {"SET": "many"}},
                          ]}),
            _workload_dict(_workload()), "prev.json")
        rows = comparison["entries"][0]["sweeps"]["keyspace"]["rows"]
        self.assertEqual(
            [(row["errors"], row["baseline_errors"]) for row in rows],
            [(5, 1), (0, None), (1_234, None)])
        text = render_markdown([result], _workload(),
                               "kvbench", comparison)
        self.assertIn(
            "| 100 keys | 12,000 | 10,000 | +20.0% | 0.100 | 0.120 | "
            "-16.7% | 5 | 1 |", text)
        self.assertIn(
            "| 1,000 keys | 9,000 | 9,000 | +0.0% | 0.150 | 0.150 | "
            "+0.0% | 0 | n/a |", text)
        self.assertIn("| 1,234 | n/a |", text)
        parsed = json.loads(render_json(
            [result], _workload(), "kvbench", comparison))
        json_rows = (parsed["comparison"]["entries"][0]
                     ["sweeps"]["keyspace"]["rows"])
        self.assertEqual(
            [(row["errors"], row["baseline_errors"])
             for row in json_rows],
            [(5, 1), (0, None), (1_234, None)])

    def test_markdown_sweep_baseline_without_sweep_notes_it(self):
        result = _result_with_ops()
        result.sweep = [{"keys": 100, "ops": 100,
                         "ops_per_sec": 12_000, "mean_ms": 0.10,
                         "p99_ms": 0.10}]
        comparison = compare_results(
            [result], _baseline_doc(),
            _workload_dict(_workload()), "prev.json")
        text = render_markdown([result], _workload(),
                               "kvbench", comparison)
        self.assertNotIn("Keyspace sweep vs previous run", text)
        self.assertIn("the baseline run ran no sweep of this kind",
                      text)

    def test_markdown_no_sweep_has_no_sweep_table(self):
        # A run that swept nothing renders no sweep section at
        # all, so the comparison reads exactly as before.
        comparison = self._comparison()
        text = render_markdown([_result()], _workload(),
                               "kvbench", comparison)
        self.assertNotIn("vs previous run", text)

    def test_markdown_baseline_without_per_op_notes_it(self):
        comparison = compare_results(
            [_result_with_ops()], _baseline_doc(),
            _workload_dict(_workload()), "prev.json")
        text = render_markdown([_result_with_ops()], _workload(),
                               "kvbench", comparison)
        # The table still lists this run's per-op numbers, with
        # n/a where the baseline has none, and a note says why.
        # This run had no per-op errors, so its Errors column
        # reads 0; the baseline carries no per-op stats at all,
        # so its side reads n/a.
        self.assertIn(
            "#### cinder (127.0.0.1:6379) — per-op p99 / ops-sec "
            "deltas", text)
        self.assertIn("| SET | 5,000 | n/a | n/a | 0.100 | n/a | n/a | "
                      "0 | n/a |",
                      text)
        self.assertIn("the baseline report carries no per-operation "
                      "stats", text)

    def test_markdown_history_baseline_without_per_op_notes_it(self):
        comparison = compare_results(
            [_result_with_ops()], _baseline_doc(),
            _workload_dict(_workload()),
            "history.jsonl (history run -1)", source="history")
        text = render_markdown([_result_with_ops()], _workload(),
                               "kvbench", comparison)
        self.assertIn("the history file carries no per-operation "
                      "stats", text)

    def test_json_carries_per_op_deltas(self):
        parsed = json.loads(render_json(
            [_result_with_ops()], _workload(), "kvbench",
            compare_results(
                [_result_with_ops()],
                _baseline_doc(ops_per_sec=8_000, p99_ms=0.12,
                              per_op=_baseline_per_op()),
                _workload_dict(_workload()), "prev.json")))
        per_op = parsed["comparison"]["entries"][0]["per_op"]
        self.assertEqual([row["op"] for row in per_op],
                         ["SET", "GET"])
        self.assertAlmostEqual(per_op[0]["ops_sec_delta_pct"], 25.0)
        self.assertAlmostEqual(per_op[0]["p99_delta_pct"], -50.0)
        self.assertAlmostEqual(per_op[1]["ops_sec_delta_pct"], 0.0)
        self.assertAlmostEqual(per_op[1]["p99_delta_pct"], 100.0)

    def test_markdown_best_worst_section(self):
        comparison = compare_results(
            [_result_with_ops()],
            _baseline_doc(ops_per_sec=8_000, p99_ms=0.12,
                          per_op=_baseline_per_op(),
                          histograms_by_op=_baseline_histograms()),
            _workload_dict(_workload()), "prev.json")
        text = render_markdown([_result_with_ops()], _workload(),
                               "kvbench", comparison)
        # SET: +25.0% ops/sec, -50.0% p99; GET: +0.0%, +100.0% —
        # so SET is best on both measures and GET worst on both.
        self.assertIn(
            "#### cinder (127.0.0.1:6379) — best/worst op vs "
            "previous run", text)
        self.assertIn("| Ops/sec Δ | SET (+25.0%) | GET (+0.0%) |", text)
        self.assertIn("| p99 Δ | SET (-50.0%) | GET (+100.0%) |", text)
        # Each best/worst op's latency histogram from both runs,
        # drawn under the table: SET is best on both measures
        # and GET worst on both, so each op renders once, with
        # a now block and a prev block.
        for op in ("SET", "GET"):
            self.assertIn(
                f"##### cinder (127.0.0.1:6379) — {op} latency "
                "histogram (now)", text)
            self.assertIn(
                f"##### cinder (127.0.0.1:6379) — {op} latency "
                "histogram (prev)", text)
        self.assertEqual(
            text.count("— SET latency histogram (now)"), 1)
        self.assertEqual(
            text.count("— GET latency histogram (now)"), 1)
        # The picked ops' per-op histogram comparison table,
        # under the histogram blocks: SET unchanged, GET's p99
        # doubled with its whole share moving buckets.
        self.assertIn(
            "##### cinder (127.0.0.1:6379) — best/worst op "
            "histogram comparison", text)
        self.assertIn(
            "| Op | p50 prev (ms) | p50 now (ms) | p99 prev (ms) | "
            "p99 now (ms) | p99 change | Bucket drift |", text)
        self.assertIn(
            "| SET | 0.200 | 0.100 | 0.200 | 0.100 | -50.0% | "
            "+0.0 pp (<= 0.1 ms) |", text)
        self.assertIn(
            "| GET | 0.100 | 0.200 | 0.100 | 0.200 | +100.0% | "
            "+100.0 pp (<= 0.25 ms) |", text)

    def test_markdown_best_worst_histogram_comparison_no_baseline_hists(
            self):
        # A baseline with per-op stats but no histograms renders
        # no comparison table: a note names the reason instead.
        comparison = compare_results(
            [_result_with_ops()],
            _baseline_doc(ops_per_sec=8_000, p99_ms=0.12,
                          per_op=_baseline_per_op()),
            _workload_dict(_workload()), "prev.json")
        text = render_markdown([_result_with_ops()], _workload(),
                               "kvbench", comparison)
        self.assertNotIn("best/worst op histogram comparison", text)
        self.assertIn(
            "The baseline run carries no per-op histograms, so "
            "there is no histogram comparison for the best/worst "
            "ops.", text)

    def test_markdown_per_op_histogram_comparison(self):
        # The all-ops histogram comparison table renders under
        # the per-op delta table, before the best/worst section:
        # one row per op that ran, with the same numbers the
        # best/worst table shows for those ops.
        comparison = compare_results(
            [_result_with_ops()],
            _baseline_doc(ops_per_sec=8_000, p99_ms=0.12,
                          per_op=_baseline_per_op(),
                          histograms_by_op=_baseline_histograms()),
            _workload_dict(_workload()), "prev.json")
        text = render_markdown([_result_with_ops()], _workload(),
                               "kvbench", comparison)
        self.assertIn(
            "#### cinder (127.0.0.1:6379) — per-op histogram "
            "comparison", text)
        self.assertIn(
            "| Op | p50 prev (ms) | p50 now (ms) | p99 prev (ms) | "
            "p99 now (ms) | p99 change | Bucket drift |", text)
        self.assertIn(
            "| SET | 0.200 | 0.100 | 0.200 | 0.100 | -50.0% | "
            "+0.0 pp (<= 0.1 ms) |", text)
        self.assertIn(
            "| GET | 0.100 | 0.200 | 0.100 | 0.200 | +100.0% | "
            "+100.0 pp (<= 0.25 ms) |", text)
        # It sits between the per-op delta table and the
        # best/worst section, so a reader meets the all-ops
        # numbers before the picks.
        self.assertLess(
            text.index("— per-op histogram comparison"),
            text.index("— best/worst op vs previous run"))
        self.assertLess(
            text.index("— per-op p99 / ops-sec deltas"),
            text.index("— per-op histogram comparison"))

    def test_markdown_per_op_histogram_comparison_no_baseline_hists(
            self):
        # A baseline with per-op stats but no histograms renders
        # no all-ops comparison table: a note names the reason
        # instead, and the best/worst section still renders its
        # own note.
        comparison = compare_results(
            [_result_with_ops()],
            _baseline_doc(ops_per_sec=8_000, p99_ms=0.12,
                          per_op=_baseline_per_op()),
            _workload_dict(_workload()), "prev.json")
        text = render_markdown([_result_with_ops()], _workload(),
                               "kvbench", comparison)
        self.assertNotIn("— per-op histogram comparison", text)
        self.assertIn(
            "The baseline run carries no per-op histograms, so "
            "there is no per-op histogram comparison.", text)

    def test_markdown_best_worst_without_baseline_histograms(self):
        # A baseline with per-op stats but no histograms renders
        # only this run's shape for each best/worst op — no prev
        # block, and no crash on the missing shape.
        comparison = compare_results(
            [_result_with_ops()],
            _baseline_doc(ops_per_sec=8_000, p99_ms=0.12,
                          per_op=_baseline_per_op()),
            _workload_dict(_workload()), "prev.json")
        text = render_markdown([_result_with_ops()], _workload(),
                               "kvbench", comparison)
        self.assertIn(
            "##### cinder (127.0.0.1:6379) — SET latency "
            "histogram (now)", text)
        self.assertIn(
            "##### cinder (127.0.0.1:6379) — GET latency "
            "histogram (now)", text)
        self.assertNotIn("latency histogram (prev)", text)

    def test_markdown_best_worst_identical_runs_notes_it(self):
        identical_per_op = {
            "SET": {"count": 50, "ops_per_sec": 5_000, "p99_ms": 0.1},
            "GET": {"count": 50, "ops_per_sec": 5_000, "p99_ms": 0.2},
        }
        comparison = compare_results(
            [_result_with_ops()],
            _baseline_doc(per_op=identical_per_op),
            _workload_dict(_workload()), "prev.json")
        text = render_markdown([_result_with_ops()], _workload(),
                               "kvbench", comparison)
        self.assertIn(
            "#### cinder (127.0.0.1:6379) — best/worst op vs "
            "previous run", text)
        self.assertIn("The two runs are identical", text)

    def test_markdown_best_worst_without_baseline_per_op_notes_it(self):
        comparison = compare_results(
            [_result_with_ops()], _baseline_doc(),
            _workload_dict(_workload()), "prev.json")
        text = render_markdown([_result_with_ops()], _workload(),
                               "kvbench", comparison)
        self.assertIn(
            "#### cinder (127.0.0.1:6379) — best/worst op vs "
            "previous run", text)
        self.assertIn("there is no best or worst op", text)

    def test_json_carries_best_worst(self):
        parsed = json.loads(render_json(
            [_result_with_ops()], _workload(), "kvbench",
            compare_results(
                [_result_with_ops()],
                _baseline_doc(ops_per_sec=8_000, p99_ms=0.12,
                              per_op=_baseline_per_op(),
                              histograms_by_op=_baseline_histograms()),
                _workload_dict(_workload()), "prev.json")))
        best_worst = parsed["comparison"]["entries"][0]["best_worst"]
        # The JSON carries the same picks the Markdown table
        # renders, so the two views cannot disagree.
        self.assertEqual(best_worst["best_by_ops_sec"]["op"], "SET")
        self.assertAlmostEqual(
            best_worst["best_by_ops_sec"]["ops_sec_delta_pct"], 25.0)
        self.assertEqual(best_worst["worst_by_p99"]["op"], "GET")
        self.assertAlmostEqual(
            best_worst["worst_by_p99"]["p99_delta_pct"], 100.0)
        self.assertEqual(best_worst["notes"], [])
        # ... and the same picks' latency histograms from both
        # runs, so a script reading the JSON sees what the
        # Markdown blocks draw.
        self.assertEqual(
            best_worst["best_by_ops_sec"]["histogram"],
            histogram([100_000] * 50))
        self.assertEqual(
            best_worst["best_by_ops_sec"]["baseline_histogram"],
            histogram([100_000] * 50))
        self.assertEqual(
            best_worst["worst_by_p99"]["histogram"],
            histogram([200_000] * 50))
        self.assertEqual(
            best_worst["worst_by_p99"]["baseline_histogram"],
            histogram([400_000] * 50))
        # ... and the same picked ops' histogram comparison
        # table, so a script reading the JSON sees what the
        # Markdown table shows.
        histogram_comparison = best_worst["histogram_comparison"]
        self.assertEqual(histogram_comparison["from"], "prev")
        self.assertEqual(histogram_comparison["to"], "now")
        self.assertEqual(histogram_comparison["notes"], [])
        rows = histogram_comparison["rows"]
        self.assertEqual([row["op"] for row in rows],
                         ["SET", "GET"])
        self.assertAlmostEqual(rows[0]["p99_change_pct"], -50.0)
        self.assertAlmostEqual(rows[0]["bucket_drift_pp"], 0.0)
        self.assertAlmostEqual(rows[1]["p99_change_pct"], 100.0)
        self.assertAlmostEqual(rows[1]["bucket_drift_pp"], 100.0)
        self.assertEqual(rows[1]["bucket_drift_bucket"], "<= 0.25 ms")

    def test_json_carries_per_op_histograms(self):
        parsed = json.loads(render_json(
            [_result_with_ops()], _workload(), "kvbench",
            compare_results(
                [_result_with_ops()],
                _baseline_doc(ops_per_sec=8_000, p99_ms=0.12,
                              histograms_by_op=_baseline_histograms()),
                _workload_dict(_workload()), "prev.json")))
        entry = parsed["comparison"]["entries"][0]
        self.assertEqual(
            entry["histograms_by_op"]["SET"][0],
            {"upper_ms": 0.1, "count": 50})
        self.assertEqual(
            entry["baseline_histograms_by_op"]["GET"][2],
            {"upper_ms": 0.5, "count": 50})

    def test_markdown_section(self):
        text = render_markdown([_result()], _workload(), "kvbench",
                               self._comparison(ops_per_sec=8_000,
                                                p99_ms=0.12))
        self.assertIn("## Comparison with previous run", text)
        self.assertIn("Baseline: `prev.json`", text)
        self.assertIn("Baseline generated: 2026-11-23", text)
        self.assertIn(
            "| Backend | Ops/sec now | Ops/sec prev | Ops/sec Δ | "
            "p99 now (ms) | p99 prev (ms) | p99 Δ | "
            "Errors now | Errors prev | Verdict |", text)
        self.assertIn(
            "| cinder (127.0.0.1:6379) | 10,000 | 8,000 | +25.0% | "
            "0.100 | 0.120 | -16.7% | 0 | 0 | faster |", text)
        self.assertIn("compares this run against an earlier JSON report",
                      text)

    def test_main_comparison_carries_total_errors(self):
        # The main comparison table carries Errors now/prev
        # columns with each side's total error count, and the
        # JSON entry the same totals under "errors" /
        # "baseline_errors", so a backend that got faster than
        # the baseline while failing more does not read as a
        # pure win at the top level.
        result = _result()
        result.errors = 1_234
        comparison = compare_results(
            [result],
            _baseline_doc(ops_per_sec=8_000, p99_ms=0.12, errors=5),
            _workload_dict(_workload()), "prev.json")
        entry = comparison["entries"][0]
        self.assertEqual(
            (entry["errors"], entry["baseline_errors"]), (1_234, 5))
        text = render_markdown([result], _workload(), "kvbench",
                               comparison)
        self.assertIn(
            "| cinder (127.0.0.1:6379) | 10,000 | 8,000 | +25.0% | "
            "0.100 | 0.120 | -16.7% | 1,234 | 5 | faster |", text)
        parsed = json.loads(render_json(
            [result], _workload(), "kvbench", comparison))
        json_entry = parsed["comparison"]["entries"][0]
        self.assertEqual(
            (json_entry["errors"], json_entry["baseline_errors"]),
            (1_234, 5))

    def test_main_comparison_missing_baseline_errors_is_na(self):
        # A baseline with no numeric total — recorded before
        # error tracking, or a hand-made count that is not a
        # number (a bool included) — reads n/a in Markdown and
        # null in JSON, not a fabricated 0, while this run's
        # total still shows. An entry built before 0.107.0,
        # carrying neither field, renders n/a on both sides.
        for baseline_errors in (None, "many", True):
            result = _result()
            result.errors = 7
            comparison = compare_results(
                [result],
                _baseline_doc(ops_per_sec=8_000, p99_ms=0.12,
                              errors=baseline_errors),
                _workload_dict(_workload()), "prev.json")
            self.assertIsNone(
                comparison["entries"][0]["baseline_errors"])
            text = render_markdown([result], _workload(),
                                   "kvbench", comparison)
            self.assertIn("| -16.7% | 7 | n/a | faster |", text)
            parsed = json.loads(render_json(
                [result], _workload(), "kvbench", comparison))
            self.assertIsNone(
                parsed["comparison"]["entries"][0]
                ["baseline_errors"])
        comparison = self._comparison(ops_per_sec=8_000, p99_ms=0.12)
        del comparison["entries"][0]["errors"]
        del comparison["entries"][0]["baseline_errors"]
        text = render_markdown([_result()], _workload(), "kvbench",
                               comparison)
        self.assertIn("| -16.7% | n/a | n/a | faster |", text)

    def test_markdown_workload_warning(self):
        comparison = compare_results(
            [_result()], _baseline_doc(),
            _workload_dict(Workload(ops=100, clients=4, keys=10)),
            "prev.json")
        text = render_markdown([_result()], _workload(), "kvbench",
                               comparison)
        self.assertIn("workload differs from the baseline run", text)
        self.assertIn("clients", text)

    def test_markdown_regression_gate_lines(self):
        comparison = compare_results(
            [_result()], _baseline_doc(ops_per_sec=12_000, p99_ms=0.1),
            _workload_dict(_workload()), "prev.json", threshold_pct=5.0)
        text = render_markdown([_result()], _workload(), "kvbench",
                               comparison)
        self.assertIn("1 backend(s) regressed beyond the 5% threshold",
                      text)
        self.assertIn("| regression |", text)

    def test_json_carries_comparison(self):
        parsed = json.loads(render_json(
            [_result()], _workload(), "kvbench",
            self._comparison(ops_per_sec=8_000, p99_ms=0.12)))
        comparison = parsed["comparison"]
        self.assertEqual(comparison["file"], "prev.json")
        self.assertTrue(comparison["workload_matches"])
        self.assertEqual(len(comparison["entries"]), 1)
        self.assertAlmostEqual(
            comparison["entries"][0]["ops_sec_delta_pct"], 25.0)
        self.assertEqual(comparison["entries"][0]["verdict"], "faster")

    def test_markdown_notes_name_history_baseline(self):
        comparison = compare_results(
            [_result()], _baseline_doc(ops_per_sec=8_000, p99_ms=0.12),
            _workload_dict(_workload()),
            "history.jsonl (history run -1)", source="history")
        text = render_markdown([_result()], _workload(), "kvbench",
                               comparison)
        self.assertIn("a run recorded in the history file", text)
        self.assertIn("Baseline: `history.jsonl (history run -1)`",
                      text)

    def test_no_comparison_omits_section_and_key(self):
        text = render_markdown([_result()], _workload(), "kvbench")
        self.assertNotIn("## Comparison with previous run", text)
        parsed = json.loads(render_json([_result()], _workload(),
                                        "kvbench"))
        self.assertNotIn("comparison", parsed)


class TestCompareFileCli(unittest.TestCase):
    def setUp(self):
        self.server = _start_server()
        self.port = self.server.server_address[1]

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def _argv(self, extra):
        return ["--host", "127.0.0.1", "--port", str(self.port)] + extra

    def _run_baseline(self, tmp):
        """Run a benchmark against the fake server and return its
        JSON path."""
        out = os.path.join(tmp, "base.md")
        code = main(self._argv(["--ops", "100", "--clients", "1",
                                "--output", out]))
        self.assertEqual(code, 0)
        return os.path.join(tmp, "base.json")

    def test_compare_file_end_to_end(self):
        with tempfile.TemporaryDirectory() as tmp:
            baseline_json = self._run_baseline(tmp)
            out = os.path.join(tmp, "run.md")
            code = main(self._argv(["--ops", "100", "--clients", "1",
                                    "--output", out,
                                    "--compare-file", baseline_json]))
            self.assertEqual(code, 0)
            with open(out, encoding="utf-8") as f:
                text = f.read()
            self.assertIn("## Comparison with previous run", text)
            parsed = json.loads(open(os.path.join(tmp, "run.json"),
                                     encoding="utf-8").read())
            self.assertIn("comparison", parsed)
            self.assertEqual(len(parsed["comparison"]["entries"]), 1)
            self.assertEqual(
                parsed["comparison"]["entries"][0]["name"],
                f"cinder (127.0.0.1:{self.port})")

    def test_compare_file_reports_per_op_histograms(self):
        with tempfile.TemporaryDirectory() as tmp:
            baseline_json = self._run_baseline(tmp)
            out = os.path.join(tmp, "run.md")
            code = main(self._argv(["--ops", "100", "--clients", "1",
                                    "--output", out,
                                    "--compare-file", baseline_json]))
            self.assertEqual(code, 0)
            with open(out, encoding="utf-8") as f:
                text = f.read()
            name = f"cinder (127.0.0.1:{self.port})"
            self.assertIn(
                f"#### {name} — per-op latency histogram (now)", text)
            self.assertIn(
                f"#### {name} — per-op latency histogram (prev)", text)
            parsed = json.loads(open(os.path.join(tmp, "run.json"),
                                     encoding="utf-8").read())
            entry = parsed["comparison"]["entries"][0]
            # Both runs measured real ops against the fake server,
            # so both histograms carry the ops that ran, and the
            # bucket counts add up to the op count.
            self.assertIn("SET", entry["histograms_by_op"])
            self.assertIn("GET", entry["histograms_by_op"])
            self.assertIn("SET", entry["baseline_histograms_by_op"])
            self.assertIn("GET", entry["baseline_histograms_by_op"])
            for key in ("histograms_by_op",
                        "baseline_histograms_by_op"):
                total = sum(
                    bucket["count"]
                    for buckets in entry[key].values()
                    for bucket in buckets)
                self.assertEqual(total, 100)

    def test_compare_file_sweep_steps(self):
        # Both runs sweep the keyspace, so the comparison
        # carries a per-step table: each step's ops/sec and p99
        # against the same step in the baseline run, in both
        # reports — and the standalone export carries it too,
        # since it writes the same comparison dict.
        with tempfile.TemporaryDirectory() as tmp:
            base_out = os.path.join(tmp, "base.md")
            code = main(self._argv(["--ops", "100", "--clients", "1",
                                    "--sweep-keyspace", "10,100",
                                    "--output", base_out]))
            self.assertEqual(code, 0)
            baseline_json = os.path.join(tmp, "base.json")
            out = os.path.join(tmp, "run.md")
            export = os.path.join(tmp, "comparison.json")
            code = main(self._argv(["--ops", "100", "--clients", "1",
                                    "--sweep-keyspace", "10,100",
                                    "--output", out,
                                    "--compare-file", baseline_json,
                                    "--compare-file-json", export]))
            self.assertEqual(code, 0)
            with open(out, encoding="utf-8") as f:
                text = f.read()
            name = f"cinder (127.0.0.1:{self.port})"
            self.assertIn(
                f"#### {name} — Keyspace sweep vs previous run", text)
            self.assertIn("| 10 keys |", text)
            self.assertIn("| 100 keys |", text)
            parsed = json.loads(open(os.path.join(tmp, "run.json"),
                                     encoding="utf-8").read())
            sweeps = parsed["comparison"]["entries"][0]["sweeps"]
            self.assertEqual(
                [row["step"]
                 for row in sweeps["keyspace"]["rows"]],
                [10, 100])
            for row in sweeps["keyspace"]["rows"]:
                self.assertIsNotNone(row["baseline_ops_per_sec"])
                self.assertIsNotNone(row["ops_sec_delta_pct"])
                self.assertIsNotNone(row["baseline_p99_ms"])
                self.assertIsNotNone(row["p99_delta_pct"])
            with open(export, encoding="utf-8") as f:
                exported = json.load(f)
            self.assertEqual(exported, parsed["comparison"])

    def test_compare_file_json_end_to_end(self):
        with tempfile.TemporaryDirectory() as tmp:
            baseline_json = self._run_baseline(tmp)
            out = os.path.join(tmp, "run.md")
            export = os.path.join(tmp, "nested", "comparison.json")
            code = main(self._argv(["--ops", "100", "--clients", "1",
                                    "--output", out,
                                    "--compare-file", baseline_json,
                                    "--compare-file-json", export]))
            self.assertEqual(code, 0)
            with open(export, encoding="utf-8") as f:
                exported = json.load(f)
            parsed = json.loads(open(os.path.join(tmp, "run.json"),
                                     encoding="utf-8").read())
            # The export is the exact comparison the JSON report
            # carries, so the two cannot disagree.
            self.assertEqual(exported, parsed["comparison"])
            self.assertEqual(exported["source"], "report")
            self.assertEqual(len(exported["entries"]), 1)
            # The export carries the best/worst op section too,
            # since it writes the same comparison dict.
            best_worst = exported["entries"][0]["best_worst"]
            self.assertEqual(
                set(best_worst),
                {"best_by_ops_sec", "worst_by_ops_sec",
                 "best_by_p99", "worst_by_p99", "notes",
                 "histogram_comparison"})
            self.assertIsNotNone(best_worst["best_by_ops_sec"])
            self.assertIsNotNone(best_worst["worst_by_p99"])
            # ... and the picked ops' histogram comparison
            # table, since it is part of the same dict.
            histogram_comparison = best_worst["histogram_comparison"]
            self.assertEqual(histogram_comparison["from"], "prev")
            self.assertEqual(histogram_comparison["to"], "now")
            self.assertIsNotNone(histogram_comparison["rows"])

    def test_compare_file_json_without_compare_file(self):
        code = main(self._argv(["--ops", "10",
                                "--compare-file-json",
                                "comparison.json"]))
        self.assertEqual(code, 2)

    def test_regression_threshold_exits_3(self):
        with tempfile.TemporaryDirectory() as tmp:
            # A baseline with absurdly fast numbers, so the real run
            # always regresses past the threshold.
            baseline_json = os.path.join(tmp, "fast.json")
            doc = _baseline_doc(
                name=f"cinder (127.0.0.1:{self.port})",
                ops_per_sec=10**9, p99_ms=0.0001)
            with open(baseline_json, "w", encoding="utf-8") as f:
                json.dump(doc, f)
            out = os.path.join(tmp, "run.md")
            code = main(self._argv(["--ops", "100", "--clients", "1",
                                    "--output", out,
                                    "--compare-file", baseline_json,
                                    "--regression-threshold", "5"]))
            self.assertEqual(code, 3)
            # The reports are still written, so the regression is
            # visible in them even though the exit code failed.
            with open(out, encoding="utf-8") as f:
                text = f.read()
            self.assertIn("## Comparison with previous run", text)
            self.assertIn("regression", text)

    def test_threshold_without_compare_file_is_an_error(self):
        code = main(self._argv(["--ops", "10",
                                "--regression-threshold", "5"]))
        self.assertEqual(code, 2)

    def test_negative_threshold_is_an_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            baseline_json = self._run_baseline(tmp)
            code = main(self._argv(["--ops", "10",
                                    "--compare-file", baseline_json,
                                    "--regression-threshold", "-1"]))
            self.assertEqual(code, 2)

    def test_missing_compare_file_fails_fast(self):
        # No benchmark runs: the bad path is caught before any work.
        code = main(self._argv(["--ops", "10",
                                "--compare-file",
                                "/nonexistent/prev.json"]))
        self.assertEqual(code, 1)


class TestCompareHistoryCli(unittest.TestCase):
    def setUp(self):
        self.server = _start_server()
        self.port = self.server.server_address[1]

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def _argv(self, extra):
        return ["--host", "127.0.0.1", "--port", str(self.port)] + extra

    def _run_baseline(self, tmp):
        """Run a benchmark against the fake server and return its
        JSON path."""
        out = os.path.join(tmp, "base.md")
        code = main(self._argv(["--ops", "100", "--clients", "1",
                                "--output", out]))
        self.assertEqual(code, 0)
        return os.path.join(tmp, "base.json")

    def _run_with_history(self, tmp):
        """Run a benchmark that records itself in a history file,
        and return the history path."""
        history = os.path.join(tmp, "history.jsonl")
        code = main(self._argv(["--ops", "100", "--clients", "1",
                                "--output", os.path.join(tmp, "base.md"),
                                "--history", "--history-file", history]))
        self.assertEqual(code, 0)
        return history

    def test_compare_history_end_to_end(self):
        with tempfile.TemporaryDirectory() as tmp:
            history = self._run_with_history(tmp)
            out = os.path.join(tmp, "run.md")
            code = main(self._argv(["--ops", "100", "--clients", "1",
                                    "--output", out,
                                    "--compare-history", "-1",
                                    "--history-file", history]))
            self.assertEqual(code, 0)
            with open(out, encoding="utf-8") as f:
                text = f.read()
            self.assertIn("## Comparison with previous run", text)
            self.assertIn("history run -1", text)
            self.assertIn("a run recorded in the history file", text)
            parsed = json.loads(open(os.path.join(tmp, "run.json"),
                                     encoding="utf-8").read())
            comparison = parsed["comparison"]
            self.assertEqual(comparison["source"], "history")
            self.assertEqual(len(comparison["entries"]), 1)
            self.assertEqual(
                comparison["entries"][0]["name"],
                f"cinder (127.0.0.1:{self.port})")

    def test_compare_history_uses_recorded_per_op_histograms(self):
        # A run recorded with --history carries per-op
        # histograms, so comparing against it draws the
        # baseline's shapes: the (prev) histogram blocks, the
        # best/worst picks' baseline shapes, and the per-op
        # histogram comparison table with real bucket drift.
        with tempfile.TemporaryDirectory() as tmp:
            history = self._run_with_history(tmp)
            out = os.path.join(tmp, "run.md")
            code = main(self._argv(["--ops", "100", "--clients", "1",
                                    "--output", out,
                                    "--compare-history", "-1",
                                    "--history-file", history]))
            self.assertEqual(code, 0)
            with open(out, encoding="utf-8") as f:
                text = f.read()
            self.assertIn("per-op latency histogram (prev)", text)
            self.assertIn("per-op histogram comparison", text)
            self.assertNotIn("carries no per-op histograms", text)
            parsed = json.loads(open(os.path.join(tmp, "run.json"),
                                     encoding="utf-8").read())
            entry = parsed["comparison"]["entries"][0]
            self.assertIsNotNone(entry["baseline_histograms_by_op"])
            # The baseline's per-op histograms cover the same
            # ops this run measured.
            self.assertEqual(
                sorted(entry["baseline_histograms_by_op"]),
                sorted(parsed["results"][0]["histograms_by_op"]))
            self.assertIsNotNone(
                entry["per_op_histogram_comparison"]["rows"])
            self.assertEqual(
                entry["per_op_histogram_comparison"]["notes"], [])
            self.assertIsNotNone(
                entry["best_worst"]["best_by_ops_sec"]
                ["baseline_histogram"])

    def test_compare_history_json_end_to_end(self):
        with tempfile.TemporaryDirectory() as tmp:
            history = self._run_with_history(tmp)
            out = os.path.join(tmp, "run.md")
            export = os.path.join(tmp, "nested", "comparison.json")
            code = main(self._argv(["--ops", "100", "--clients", "1",
                                    "--output", out,
                                    "--compare-history", "-1",
                                    "--compare-history-json", export,
                                    "--history-file", history]))
            self.assertEqual(code, 0)
            with open(export, encoding="utf-8") as f:
                exported = json.load(f)
            parsed = json.loads(open(os.path.join(tmp, "run.json"),
                                     encoding="utf-8").read())
            # The export is the exact comparison the JSON report
            # carries, so the two cannot disagree.
            self.assertEqual(exported, parsed["comparison"])
            self.assertEqual(exported["source"], "history")
            self.assertEqual(len(exported["entries"]), 1)

    def test_compare_history_json_without_compare_history(self):
        code = main(self._argv(["--ops", "10",
                                "--compare-history-json",
                                "comparison.json"]))
        self.assertEqual(code, 2)

    def test_compare_history_by_timestamp(self):
        with tempfile.TemporaryDirectory() as tmp:
            history = self._run_with_history(tmp)
            out = os.path.join(tmp, "run.md")
            code = main(self._argv(["--ops", "100", "--clients", "1",
                                    "--output", out,
                                    "--compare-history", "2999-01-01T00:00:00Z",
                                    "--history-file", history]))
            self.assertEqual(code, 0)
            with open(out, encoding="utf-8") as f:
                text = f.read()
            self.assertIn("## Comparison with previous run", text)

    def test_regression_threshold_exits_3_against_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            history = os.path.join(tmp, "history.jsonl")
            record = {
                "tool": "kvbench", "version": "0.19.0",
                "timestamp": "2026-11-23T00:00:00+00:00",
                "command": "kvbench --ops 100 --clients 1",
                "backend": f"cinder (127.0.0.1:{self.port})",
                "ops": 100, "elapsed_s": 0.01,
                "ops_per_sec": 10**9, "mean_ms": 0.0001,
                "p50_ms": 0.0001, "p95_ms": 0.0001,
                "p99_ms": 0.0001, "errors": 0,
                "workload": _workload_dict(_workload()),
            }
            with open(history, "w", encoding="utf-8") as f:
                f.write(json.dumps(record) + "\n")
            out = os.path.join(tmp, "run.md")
            code = main(self._argv(["--ops", "100", "--clients", "1",
                                    "--output", out,
                                    "--compare-history", "-1",
                                    "--history-file", history,
                                    "--regression-threshold", "5"]))
            self.assertEqual(code, 3)

    def test_compare_file_and_compare_history_conflict(self):
        with tempfile.TemporaryDirectory() as tmp:
            baseline_json = self._run_baseline(tmp)
            code = main(self._argv(["--ops", "10",
                                    "--compare-file", baseline_json,
                                    "--compare-history", "-1"]))
            self.assertEqual(code, 2)

    def test_threshold_works_with_compare_history(self):
        # --regression-threshold without --compare-file is fine
        # when --compare-history supplies the baseline. The
        # threshold is deliberately huge: two live runs against
        # the fake server jitter well past 5%, and this test only
        # checks the flag combination is accepted, not the gate.
        with tempfile.TemporaryDirectory() as tmp:
            history = self._run_with_history(tmp)
            code = main(self._argv(["--ops", "100", "--clients", "1",
                                    "--output", os.path.join(tmp, "r.md"),
                                    "--compare-history", "-1",
                                    "--history-file", history,
                                    "--regression-threshold", "1000"]))
            self.assertEqual(code, 0)

    def test_missing_history_file_fails_fast(self):
        code = main(self._argv(["--ops", "10",
                                "--compare-history", "-1",
                                "--history-file",
                                "/nonexistent/history.jsonl"]))
        self.assertEqual(code, 1)

    def test_bad_selector_fails_fast(self):
        with tempfile.TemporaryDirectory() as tmp:
            history = self._run_with_history(tmp)
            code = main(self._argv(["--ops", "10",
                                    "--compare-history", "yesterday",
                                    "--history-file", history]))
            self.assertEqual(code, 1)

    def _write_history_records(self, tmp, records):
        """Write history records (dicts) to a temp history file."""
        history = os.path.join(tmp, "history.jsonl")
        with open(history, "w", encoding="utf-8") as f:
            for record in records:
                f.write(json.dumps(record) + "\n")
        return history

    def _history_record(self, ops_per_sec, p99_ms, timestamp,
                        workload):
        return {
            "tool": "kvbench", "version": "0.20.0",
            "timestamp": timestamp,
            "command": "kvbench --ops 100 --clients 1",
            "backend": f"cinder (127.0.0.1:{self.port})",
            "ops": 100, "elapsed_s": 0.01,
            "ops_per_sec": ops_per_sec, "mean_ms": p99_ms,
            "p50_ms": p99_ms, "p95_ms": p99_ms,
            "p99_ms": p99_ms, "errors": 0,
            "workload": workload,
        }

    def test_compare_same_workload_picks_matching_run(self):
        # The newest recorded run used 2 clients; this run uses
        # 1, so with the filter the baseline is the older
        # 1-client run at 8,000 ops/sec — not the newest run.
        with tempfile.TemporaryDirectory() as tmp:
            matching = _workload_dict(Workload(ops=100, clients=1))
            other = _workload_dict(Workload(ops=100, clients=2))
            history = self._write_history_records(tmp, [
                self._history_record(
                    8_000, 0.12, "2026-11-21T10:00:00+00:00", matching),
                self._history_record(
                    10**9, 0.0001, "2026-11-23T10:00:00+00:00", other),
            ])
            out = os.path.join(tmp, "run.md")
            code = main(self._argv(["--ops", "100", "--clients", "1",
                                    "--mix", "50:40:10:5",
                                    "--output", out,
                                    "--compare-history", "-1",
                                    "--compare-same-workload",
                                    "--history-file", history]))
            self.assertEqual(code, 0)
            with open(out, encoding="utf-8") as f:
                text = f.read()
            self.assertIn("## Comparison with previous run", text)
            self.assertIn("same workload", text)
            parsed = json.loads(open(os.path.join(tmp, "run.json"),
                                     encoding="utf-8").read())
            comparison = parsed["comparison"]
            self.assertTrue(comparison["workload_matches"])
            self.assertEqual(
                comparison["entries"][0]["baseline_ops_per_sec"],
                8_000)

    def test_compare_same_workload_off_picks_newest_run(self):
        # Same history, no filter: the newest run wins even
        # though its workload differs, and the report warns.
        with tempfile.TemporaryDirectory() as tmp:
            matching = _workload_dict(Workload(ops=100, clients=1))
            other = _workload_dict(Workload(ops=100, clients=2))
            history = self._write_history_records(tmp, [
                self._history_record(
                    8_000, 0.12, "2026-11-21T10:00:00+00:00", matching),
                self._history_record(
                    10**9, 0.0001, "2026-11-23T10:00:00+00:00", other),
            ])
            out = os.path.join(tmp, "run.md")
            code = main(self._argv(["--ops", "100", "--clients", "1",
                                    "--output", out,
                                    "--compare-history", "-1",
                                    "--history-file", history]))
            self.assertEqual(code, 0)
            parsed = json.loads(open(os.path.join(tmp, "run.json"),
                                     encoding="utf-8").read())
            comparison = parsed["comparison"]
            self.assertFalse(comparison["workload_matches"])
            self.assertEqual(
                comparison["entries"][0]["baseline_ops_per_sec"],
                10**9)

    def test_compare_same_workload_without_compare_history(self):
        code = main(self._argv(["--ops", "10",
                                "--compare-same-workload"]))
        self.assertEqual(code, 2)

    def test_compare_same_workload_no_matching_run_fails_fast(self):
        # The history holds only a 2-client run; this run uses 1
        # client, so there is no same-workload baseline and the
        # run fails before any benchmark starts.
        with tempfile.TemporaryDirectory() as tmp:
            other = _workload_dict(Workload(ops=100, clients=2))
            history = self._write_history_records(tmp, [
                self._history_record(
                    10**9, 0.0001, "2026-11-23T10:00:00+00:00", other),
            ])
            code = main(self._argv(["--ops", "10",
                                    "--compare-history", "-1",
                                    "--compare-same-workload",
                                    "--history-file", history]))
            self.assertEqual(code, 1)


if __name__ == "__main__":
    unittest.main()
