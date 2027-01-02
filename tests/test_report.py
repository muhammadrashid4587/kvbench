"""Tests for kvbench.report Markdown and JSON output."""

import csv
import io
import json
import math
import unittest

from kvbench import __version__
from kvbench.bench import BenchmarkResult, Workload
from kvbench.cli import json_path_for
from kvbench.report import render_csv, render_json, render_markdown, \
    to_json_dict, write_csv


def _workload():
    return Workload(ops=100, clients=2, keys=10, value_size=8,
                    set_weight=50, get_weight=40, incr_weight=10)


def _result():
    return BenchmarkResult(
        name="cinder (127.0.0.1:6379)",
        ops=100,
        elapsed_s=0.01,
        errors=0,
        latencies_ns=[100_000] * 100,
    )


def _result_with_per_op():
    return BenchmarkResult(
        name="cinder (127.0.0.1:6379)",
        ops=100,
        elapsed_s=0.01,
        errors=0,
        latencies_ns=[100_000] * 60 + [200_000] * 40,
        latencies_by_op={
            "SET": [100_000] * 60,
            "GET": [200_000] * 40,
        },
    )


def _result_with_per_key():
    return BenchmarkResult(
        name="cinder (127.0.0.1:6379)",
        ops=100,
        elapsed_s=0.01,
        errors=0,
        latencies_ns=[100_000] * 60 + [200_000] * 40,
        latencies_by_key={
            "kvbench:0": [100_000] * 40,
            "kvbench:1": [200_000] * 30,
            "kvbench:2": [100_000] * 30,
        },
    )


class TestReport(unittest.TestCase):
    def test_report_contains_results(self):
        workload = Workload(ops=100, clients=2, keys=10, value_size=8,
                            set_weight=50, get_weight=40, incr_weight=10)
        result = BenchmarkResult(
            name="cinder (127.0.0.1:6379)",
            ops=100,
            elapsed_s=0.01,
            errors=0,
            latencies_ns=[100_000] * 100,
        )
        text = render_markdown([result], workload,
                               "kvbench --ops 100 --clients 2")
        self.assertIn("# kvbench report", text)
        self.assertIn("cinder (127.0.0.1:6379)", text)
        self.assertIn("| Backend | Ops | Ops/sec |", text)
        self.assertIn("10,000", text)  # 100 ops / 0.01 s
        self.assertIn("0.100", text)  # mean latency ms
        self.assertIn("Total ops: 100", text)
        self.assertIn("Clients (threads): 2", text)
        self.assertIn("kvbench --ops 100 --clients 2", text)
        self.assertIn("machine-dependent", text)
        self.assertIn("baseline (dict)", text)  # the notes mention it

    def test_histogram_in_markdown(self):
        workload = _workload()
        result = _result()
        text = render_markdown([result], workload, "kvbench")
        self.assertIn("## Latency histograms", text)
        self.assertIn("Latency histogram — cinder (127.0.0.1:6379)", text)
        self.assertIn("<= 0.1 ms: 100 (100.0%)", text)

    def test_histogram_in_json(self):
        parsed = json.loads(render_json([_result()], _workload(),
                                        "kvbench"))
        hist = parsed["results"][0]["histogram"]
        self.assertEqual(hist, [{"upper_ms": 0.1, "count": 100}])

    def test_per_op_histograms_in_json(self):
        parsed = json.loads(render_json([_result_with_per_op()],
                                        _workload(), "kvbench"))
        per_op = parsed["results"][0]["histograms_by_op"]
        # Same log-spaced buckets as the overall histogram, per op:
        # SET at 0.1 ms, GET at 0.2 ms (<= 0.25 ms bucket). Leading
        # empty buckets are kept, like the overall histogram.
        self.assertEqual(per_op["SET"], [{"upper_ms": 0.1, "count": 60}])
        self.assertEqual(per_op["GET"],
                         [{"upper_ms": 0.1, "count": 0},
                          {"upper_ms": 0.25, "count": 40}])
        self.assertNotIn("INCR", per_op)  # never ran: left out
        self.assertNotIn("DEL", per_op)
        # The overall histogram is unchanged by the per-op split.
        self.assertEqual(parsed["results"][0]["histogram"],
                         [{"upper_ms": 0.1, "count": 60},
                          {"upper_ms": 0.25, "count": 40}])

    def test_per_op_histograms_in_markdown(self):
        text = render_markdown([_result_with_per_op()], _workload(),
                               "kvbench")
        self.assertIn("## Per-operation latency histograms", text)
        self.assertIn(
            "Per-operation latency histogram — cinder (127.0.0.1:6379)",
            text)
        self.assertIn("SET (60 ops)", text)
        self.assertIn("<= 0.1 ms: 60 (100.0%)", text)
        self.assertIn("GET (40 ops)", text)
        self.assertIn("<= 0.25 ms: 40 (100.0%)", text)
        self.assertNotIn("INCR (", text)
        self.assertIn("per operation", text)
        self.assertIn("histograms_by_op", text)

    def test_per_op_histograms_absent_without_split(self):
        # Results built without per-op latencies (e.g. older callers)
        # render no per-op histogram section and an empty split in
        # JSON; the overall histogram is still there.
        parsed = json.loads(render_json([_result()], _workload(),
                                        "kvbench"))
        self.assertEqual(parsed["results"][0]["histograms_by_op"], {})
        self.assertEqual(parsed["results"][0]["histogram"],
                         [{"upper_ms": 0.1, "count": 100}])
        text = render_markdown([_result()], _workload(), "kvbench")
        self.assertNotIn("## Per-operation latency histograms", text)

    def test_error_sample_listed(self):
        workload = Workload(ops=10, clients=1, keys=5)
        result = BenchmarkResult(
            name="cinder", ops=10, elapsed_s=0.01, errors=2,
            error_sample="ConnectionError: refused",
            latencies_ns=[100_000] * 8,
        )
        text = render_markdown([result], workload, "kvbench")
        self.assertIn("First error from cinder: ConnectionError: refused",
                      text)
        self.assertIn("| 2 |", text)

    def test_json_round_trip(self):
        doc = to_json_dict([_result()], _workload(),
                           "kvbench --ops 100 --clients 2")
        text = render_json([_result()], _workload(),
                           "kvbench --ops 100 --clients 2")
        parsed = json.loads(text)
        # to_json_dict and render_json run at different moments, so the
        # generated timestamp legitimately differs; compare the rest.
        self.assertIn("generated", parsed)
        parsed.pop("generated")
        doc.pop("generated")
        self.assertEqual(parsed, doc)
        self.assertEqual(parsed["tool"], "kvbench")
        self.assertEqual(parsed["version"], __version__)
        self.assertEqual(parsed["command"], "kvbench --ops 100 --clients 2")
        self.assertEqual(parsed["workload"]["ops"], 100)
        self.assertEqual(parsed["workload"]["clients"], 2)
        self.assertEqual(parsed["workload"]["keys"], 10)
        self.assertEqual(parsed["workload"]["value_size"], 8)
        self.assertEqual(parsed["workload"]["mix"],
                         {"set": 50, "get": 40, "incr": 10, "del": 5})
        self.assertEqual(parsed["workload"]["seed"], 1234)
        self.assertEqual(parsed["workload"]["pipeline"], 1)
        row = parsed["results"][0]
        self.assertEqual(row["name"], "cinder (127.0.0.1:6379)")
        self.assertEqual(row["ops"], 100)
        self.assertAlmostEqual(row["ops_per_sec"], 10_000)
        self.assertEqual(row["errors"], 0)
        self.assertEqual(row["error_sample"], "")
        self.assertEqual(row["summary"]["count"], 100)
        self.assertAlmostEqual(row["summary"]["mean_ms"], 0.1)
        self.assertAlmostEqual(row["summary"]["p50_ms"], 0.1)
        self.assertAlmostEqual(row["summary"]["p95_ms"], 0.1)
        self.assertAlmostEqual(row["summary"]["p99_ms"], 0.1)

    def test_json_error_sample(self):
        result = BenchmarkResult(
            name="cinder", ops=10, elapsed_s=0.01, errors=2,
            error_sample="ConnectionError: refused",
            latencies_ns=[100_000] * 8,
        )
        parsed = json.loads(render_json([result], _workload(), "kvbench"))
        self.assertEqual(parsed["results"][0]["errors"], 2)
        self.assertEqual(parsed["results"][0]["error_sample"],
                         "ConnectionError: refused")

    def test_pipeline_in_reports(self):
        workload = Workload(ops=100, clients=2, keys=10, value_size=8,
                            pipeline=10)
        text = render_markdown([_result()], workload, "kvbench")
        self.assertIn("Pipeline depth: 10 command(s) per round trip", text)
        self.assertIn("amortized per-op", text)
        parsed = json.loads(render_json([_result()], workload, "kvbench"))
        self.assertEqual(parsed["workload"]["pipeline"], 10)

    def test_zipfian_in_reports(self):
        workload = Workload(ops=100, clients=2, keys=1000, value_size=8,
                            distribution="zipfian", zipf_skew=1.0)
        result = BenchmarkResult(
            name="cinder", ops=100, elapsed_s=1.0, errors=0,
            latencies_ns=[100_000] * 100, hot_ops=39)
        text = render_markdown([result], workload, "kvbench")
        self.assertIn("Key distribution: zipfian (skew 1", text)
        self.assertIn("hottest 1% of keys take ~39% of ops", text)
        self.assertIn("Hot-set hit rate on cinder: 39.0%", text)
        parsed = json.loads(render_json([result], workload, "kvbench"))
        self.assertEqual(parsed["workload"]["distribution"], "zipfian")
        self.assertEqual(parsed["workload"]["zipf_skew"], 1.0)
        self.assertAlmostEqual(parsed["results"][0]["hot_hit_rate"], 0.39)

    def test_uniform_distribution_in_reports(self):
        workload = _workload()
        text = render_markdown([_result()], workload, "kvbench")
        self.assertIn("Key distribution: uniform", text)
        self.assertNotIn("Hot-set hit rate", text)
        parsed = json.loads(render_json([_result()], workload, "kvbench"))
        self.assertEqual(parsed["workload"]["distribution"], "uniform")
        self.assertIsNone(parsed["workload"]["zipf_skew"])
        self.assertEqual(parsed["results"][0]["hot_hit_rate"], 0.0)

    def test_time_series_in_reports(self):
        workload = _workload()
        result = BenchmarkResult(
            name="cinder", ops=3, elapsed_s=2.5, errors=0,
            latencies_ns=[1_000_000, 2_000_000, 4_000_000],
            times_s=[0.2, 0.9, 2.3],
        )
        parsed = json.loads(render_json([result], workload, "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(len(series), 3)
        self.assertEqual(series[0]["ops"], 2)
        self.assertAlmostEqual(series[0]["mean_ms"], 1.5)
        self.assertEqual(series[1]["ops"], 0)  # empty second kept
        self.assertEqual(series[2]["ops"], 1)
        self.assertEqual([b["p99_ms"] for b in series],
                         [2.0, 0.0, 4.0])
        # Built without error times (old data): null in JSON and
        # n/a in Markdown, not a fabricated 0.
        self.assertEqual([b["errors"] for b in series],
                         [None, None, None])
        self.assertEqual([b["errors_by_op"] for b in series],
                         [None, None, None])
        self.assertEqual([b["errors_by_client"] for b in series],
                         [None, None, None])
        text = render_markdown([result], workload, "kvbench")
        self.assertIn("## Latency over time", text)
        self.assertIn("Latency over time — cinder", text)
        self.assertIn("| Second | Ops | Mean (ms) | Max (ms) | "
                      "Errors |", text)
        self.assertIn("| 0 | 2 | 1.500 | 2.000 | n/a |", text)
        self.assertIn("| 1 | 0 | 0.000 | 0.000 | n/a |", text)
        self.assertIn("a second with 0 ops marks a stall", text)

    def test_time_series_errors_in_reports(self):
        # Per-second errors bucket by completion second next to
        # the successful ops, in JSON and Markdown alike —
        # including a stall second that was also a failure
        # second — and sum to the run total, as in the CSV.
        result = BenchmarkResult(
            name="cinder", ops=6, elapsed_s=2.5, errors=3,
            latencies_ns=[1_000_000, 2_000_000, 4_000_000],
            times_s=[0.2, 0.9, 2.3],
            error_times_s=[0.5, 1.1, 1.8],
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["errors"] for b in series], [1, 2, 0])
        self.assertEqual(sum(b["errors"] for b in series), 3)
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn("| 0 | 2 | 1.500 | 2.000 | 1 |", text)
        self.assertIn("| 1 | 0 | 0.000 | 0.000 | 2 |", text)
        self.assertIn("| 2 | 1 | 4.000 | 4.000 | 0 |", text)

    def test_time_series_errors_zero_when_recorded_none(self):
        # A recorded run with no failures reads a real 0, told
        # apart from old data's null/n/a.
        result = BenchmarkResult(
            name="cinder", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        self.assertEqual(
            parsed["results"][0]["time_series"][0]["errors"], 0)
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn("| 0 | 1 | 1.000 | 1.000 | 0 |", text)

    def test_time_series_errors_after_last_success_and_all_failure(self):
        # Errors past the last successful op extend the buckets
        # instead of being dropped; a run where nothing succeeded
        # still shows its failure seconds in both reports.
        late = BenchmarkResult(
            name="cinder", ops=3, elapsed_s=3.5, errors=2,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[2.2, 2.9],
        )
        parsed = json.loads(render_json([late], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(
            [(b["second"], b["ops"], b["errors"]) for b in series],
            [(0, 1, 0), (1, 0, 0), (2, 0, 2)])
        text = render_markdown([late], _workload(), "kvbench")
        self.assertIn("| 2 | 0 | 0.000 | 0.000 | 2 |", text)
        dead = BenchmarkResult(
            name="dead", ops=2, elapsed_s=1.5, errors=2,
            error_times_s=[0.3, 1.4],
        )
        parsed = json.loads(render_json([dead], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(
            [(b["second"], b["ops"], b["errors"]) for b in series],
            [(0, 0, 1), (1, 0, 1)])
        text = render_markdown([dead], _workload(), "kvbench")
        self.assertIn("Latency over time — dead", text)
        self.assertIn("| 1 | 0 | 0.000 | 0.000 | 1 |", text)

    def test_time_series_errors_null_for_unusable_times(self):
        result = BenchmarkResult(
            name="cinder", ops=1, elapsed_s=0.5, errors=1,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=["soon"],
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        self.assertIsNone(
            parsed["results"][0]["time_series"][0]["errors"])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn("| 0 | 1 | 1.000 | 1.000 | n/a |", text)

    def test_time_series_per_op_errors_in_reports(self):
        # Per-op per-second errors split each second's failures
        # by op in JSON and Markdown alike: second 0 lost a SET
        # only, second 1 (a stall) lost a SET and a GET, and
        # the split sums to the second's total.
        result = BenchmarkResult(
            name="cinder", ops=6, elapsed_s=2.5, errors=3,
            latencies_ns=[1_000_000, 2_000_000, 4_000_000],
            times_s=[0.2, 0.9, 2.3],
            times_by_op={"SET": [0.2, 2.3], "GET": [0.9]},
            error_times_s=[0.5, 1.1, 1.8],
            error_times_by_op={"SET": [0.5, 1.1], "GET": [1.8]},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(
            [b["errors_by_op"] for b in series],
            [{"SET": 1, "GET": 0}, {"SET": 1, "GET": 1},
             {"SET": 0, "GET": 0}])
        for bucket in series:
            self.assertEqual(
                sum(bucket["errors_by_op"].values()),
                bucket["errors"])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn("| Second | Ops | Mean (ms) | Max (ms) | "
                      "Errors | SET errors | GET errors |", text)
        self.assertIn("| 0 | 2 | 1.500 | 2.000 | 1 | 1 | 0 |",
                      text)
        self.assertIn("| 1 | 0 | 0.000 | 0.000 | 2 | 1 | 1 |",
                      text)
        self.assertIn("| 2 | 1 | 4.000 | 4.000 | 0 | 0 | 0 |",
                      text)

    def test_time_series_per_op_errors_zero_and_unknown(self):
        # A recorded clean run reads a real 0 per op; a result
        # that kept total error times but not per-op ones keeps
        # its totals and reads null/n/a for the split.
        clean = BenchmarkResult(
            name="cinder", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            times_by_op={"SET": [0.1]},
            error_times_s=[], error_times_by_op={},
        )
        parsed = json.loads(render_json([clean], _workload(),
                                        "kvbench"))
        bucket = parsed["results"][0]["time_series"][0]
        self.assertEqual(bucket["errors_by_op"], {})
        text = render_markdown([clean], _workload(), "kvbench")
        self.assertIn("| 0 | 1 | 1.000 | 1.000 | 0 | 0 |", text)
        old = BenchmarkResult(
            name="cinder", ops=2, elapsed_s=0.5, errors=1,
            latencies_ns=[1_000_000], times_s=[0.1],
            times_by_op={"SET": [0.1]},
            error_times_s=[0.2],
        )
        parsed = json.loads(render_json([old], _workload(),
                                        "kvbench"))
        bucket = parsed["results"][0]["time_series"][0]
        self.assertEqual(bucket["errors"], 1)
        self.assertIsNone(bucket["errors_by_op"])
        text = render_markdown([old], _workload(), "kvbench")
        self.assertIn("| 0 | 1 | 1.000 | 1.000 | 1 | n/a |", text)
        # Unusable hand-made per-op times read the same way.
        bad = BenchmarkResult(
            name="cinder", ops=2, elapsed_s=0.5, errors=1,
            latencies_ns=[1_000_000], times_s=[0.1],
            times_by_op={"SET": [0.1]},
            error_times_s=[0.2],
            error_times_by_op={"SET": ["soon"]},
        )
        parsed = json.loads(render_json([bad], _workload(),
                                        "kvbench"))
        self.assertIsNone(
            parsed["results"][0]["time_series"][0]["errors_by_op"])
        text = render_markdown([bad], _workload(), "kvbench")
        self.assertIn("| 0 | 1 | 1.000 | 1.000 | 1 | n/a |", text)

    def test_time_series_per_op_errors_all_failure_op(self):
        # An op that failed every attempt has no successful
        # times, but its failure seconds still show, by op —
        # including past the last successful op.
        result = BenchmarkResult(
            name="cinder", ops=3, elapsed_s=3.5, errors=2,
            latencies_ns=[1_000_000], times_s=[0.1],
            times_by_op={"GET": [0.1]},
            error_times_s=[2.2, 2.9],
            error_times_by_op={"SET": [2.2, 2.9]},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(series[2]["errors_by_op"], {"SET": 2})
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn("Errors | SET errors | GET errors |", text)
        self.assertIn("| 2 | 0 | 0.000 | 0.000 | 2 | 2 | 0 |",
                      text)

    def test_time_series_per_client_errors_in_reports(self):
        # Per-client per-second errors split each second's
        # failures by client in JSON and Markdown alike:
        # second 0 lost client 0 only, second 1 (a stall) lost
        # both, and the split sums to the second's total.
        result = BenchmarkResult(
            name="cinder", ops=6, elapsed_s=2.5, errors=3,
            latencies_ns=[1_000_000, 2_000_000, 4_000_000],
            times_s=[0.2, 0.9, 2.3],
            latencies_by_client={0: [1_000_000, 4_000_000],
                                 1: [2_000_000]},
            error_times_s=[0.5, 1.1, 1.8],
            error_times_by_client={0: [0.5, 1.1], 1: [1.8]},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(
            [b["errors_by_client"] for b in series],
            [{"0": 1, "1": 0}, {"0": 1, "1": 1},
             {"0": 0, "1": 0}])
        for bucket in series:
            self.assertEqual(
                sum(bucket["errors_by_client"].values()),
                bucket["errors"])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn("Errors | Client 0 errors | "
                      "Client 1 errors |", text)
        self.assertIn("| 0 | 2 | 1.500 | 2.000 | 1 | 1 | 0 |",
                      text)
        self.assertIn("| 1 | 0 | 0.000 | 0.000 | 2 | 1 | 1 |",
                      text)
        self.assertIn("| 2 | 1 | 4.000 | 4.000 | 0 | 0 | 0 |",
                      text)

    def test_time_series_per_client_errors_zero_and_unknown(self):
        # A recorded clean run reads a real 0 per client; a
        # result that kept total error times but not per-client
        # ones keeps its totals and reads null/n/a for the split.
        clean = BenchmarkResult(
            name="cinder", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            latencies_by_client={0: [1_000_000], 1: []},
            error_times_s=[], error_times_by_client={0: [], 1: []},
        )
        parsed = json.loads(render_json([clean], _workload(),
                                        "kvbench"))
        bucket = parsed["results"][0]["time_series"][0]
        self.assertEqual(bucket["errors_by_client"],
                         {"0": 0, "1": 0})
        text = render_markdown([clean], _workload(), "kvbench")
        self.assertIn(
            "| 0 | 1 | 1.000 | 1.000 | 0 | 0 | 0 |", text)
        old = BenchmarkResult(
            name="cinder", ops=2, elapsed_s=0.5, errors=1,
            latencies_ns=[1_000_000], times_s=[0.1],
            latencies_by_client={0: [1_000_000]},
            error_times_s=[0.2],
        )
        parsed = json.loads(render_json([old], _workload(),
                                        "kvbench"))
        bucket = parsed["results"][0]["time_series"][0]
        self.assertEqual(bucket["errors"], 1)
        self.assertIsNone(bucket["errors_by_client"])
        text = render_markdown([old], _workload(), "kvbench")
        self.assertIn("| 0 | 1 | 1.000 | 1.000 | 1 | n/a |", text)
        # Unusable hand-made per-client times read the same way.
        bad = BenchmarkResult(
            name="cinder", ops=2, elapsed_s=0.5, errors=1,
            latencies_ns=[1_000_000], times_s=[0.1],
            latencies_by_client={0: [1_000_000]},
            error_times_s=[0.2],
            error_times_by_client={0: ["soon"]},
        )
        parsed = json.loads(render_json([bad], _workload(),
                                        "kvbench"))
        self.assertIsNone(
            parsed["results"][0]["time_series"][0]
            ["errors_by_client"])
        text = render_markdown([bad], _workload(), "kvbench")
        self.assertIn("| 0 | 1 | 1.000 | 1.000 | 1 | n/a |", text)

    def test_time_series_per_client_errors_all_failure_client(self):
        # A client that failed every attempt has no successful
        # latencies, but its failure seconds still show, by
        # client — including past the last successful op.
        result = BenchmarkResult(
            name="cinder", ops=3, elapsed_s=3.5, errors=2,
            latencies_ns=[1_000_000], times_s=[0.1],
            latencies_by_client={0: [1_000_000], 1: []},
            error_times_s=[2.2, 2.9],
            error_times_by_client={0: [], 1: [2.2, 2.9]},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(series[2]["errors_by_client"],
                         {"0": 0, "1": 2})
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn("Errors | Client 0 errors | "
                      "Client 1 errors |", text)
        self.assertIn("| 2 | 0 | 0.000 | 0.000 | 2 | 0 | 2 |",
                      text)

    def test_time_series_per_client_ops_in_reports(self):
        # Per-client per-second op counts split each second's
        # successful ops by client in JSON and Markdown alike:
        # both clients complete in second 0, neither in the
        # stall second 1, only client 0 in second 2, and the
        # split sums to the second's Ops.
        result = BenchmarkResult(
            name="cinder", ops=6, elapsed_s=2.5, errors=3,
            latencies_ns=[1_000_000, 2_000_000, 4_000_000],
            times_s=[0.2, 0.9, 2.3],
            latencies_by_client={0: [1_000_000, 4_000_000],
                                 1: [2_000_000]},
            times_by_client={0: [0.2, 2.3], 1: [0.9]},
            error_times_s=[0.5, 1.1, 1.8],
            error_times_by_client={0: [0.5, 1.1], 1: [1.8]},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(
            [b["ops_by_client"] for b in series],
            [{"0": 1, "1": 1}, {"0": 0, "1": 0},
             {"0": 1, "1": 0}])
        for bucket in series:
            self.assertEqual(
                sum(bucket["ops_by_client"].values()),
                bucket["ops"])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn("Client 0 errors | Client 1 errors | "
                      "Client 0 ops | Client 1 ops |", text)
        self.assertIn(
            "| 0 | 2 | 1.500 | 2.000 | 1 | 1 | 0 | 1 | 1 |",
            text)
        self.assertIn(
            "| 1 | 0 | 0.000 | 0.000 | 2 | 1 | 1 | 0 | 0 |",
            text)
        self.assertIn(
            "| 2 | 1 | 4.000 | 4.000 | 0 | 0 | 0 | 1 | 0 |",
            text)

    def test_time_series_per_client_ops_zero_and_unknown(self):
        # A recorded client that completed nothing reads a real
        # 0; a result that kept per-client error times but not
        # completion times keeps its error split and reads
        # null/n/a for the op split.
        clean = BenchmarkResult(
            name="cinder", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            latencies_by_client={0: [1_000_000], 1: []},
            times_by_client={0: [0.1], 1: []},
            error_times_s=[], error_times_by_client={0: [], 1: []},
        )
        parsed = json.loads(render_json([clean], _workload(),
                                        "kvbench"))
        bucket = parsed["results"][0]["time_series"][0]
        self.assertEqual(bucket["ops_by_client"],
                         {"0": 1, "1": 0})
        text = render_markdown([clean], _workload(), "kvbench")
        self.assertIn(
            "| 0 | 1 | 1.000 | 1.000 | 0 | 0 | 0 | 1 | 0 |",
            text)
        old = BenchmarkResult(
            name="cinder", ops=2, elapsed_s=0.5, errors=1,
            latencies_ns=[1_000_000], times_s=[0.1],
            latencies_by_client={0: [1_000_000]},
            error_times_s=[0.2],
            error_times_by_client={0: [0.2]},
        )
        parsed = json.loads(render_json([old], _workload(),
                                        "kvbench"))
        bucket = parsed["results"][0]["time_series"][0]
        self.assertEqual(bucket["errors_by_client"], {"0": 1})
        self.assertIsNone(bucket["ops_by_client"])
        text = render_markdown([old], _workload(), "kvbench")
        self.assertIn(
            "| 0 | 1 | 1.000 | 1.000 | 1 | 1 | n/a |", text)
        # Unusable hand-made per-client times read the same way.
        bad = BenchmarkResult(
            name="cinder", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            latencies_by_client={0: [1_000_000]},
            times_by_client={0: ["soon"]},
            error_times_s=[], error_times_by_client={0: []},
        )
        parsed = json.loads(render_json([bad], _workload(),
                                        "kvbench"))
        self.assertIsNone(
            parsed["results"][0]["time_series"][0]
            ["ops_by_client"])
        text = render_markdown([bad], _workload(), "kvbench")
        self.assertIn(
            "| 0 | 1 | 1.000 | 1.000 | 0 | 0 | n/a |", text)

    def test_time_series_per_client_ops_all_failure_client(self):
        # A client that failed every attempt still gets its ops
        # column, reading a real 0 in its failure seconds —
        # including past the last successful op.
        result = BenchmarkResult(
            name="cinder", ops=3, elapsed_s=3.5, errors=2,
            latencies_ns=[1_000_000], times_s=[0.1],
            latencies_by_client={0: [1_000_000], 1: []},
            times_by_client={0: [0.1], 1: []},
            error_times_s=[2.2, 2.9],
            error_times_by_client={0: [], 1: [2.2, 2.9]},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(series[0]["ops_by_client"],
                         {"0": 1, "1": 0})
        self.assertEqual(series[2]["ops_by_client"],
                         {"0": 0, "1": 0})
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn("Client 0 ops | Client 1 ops |", text)
        self.assertIn(
            "| 2 | 0 | 0.000 | 0.000 | 2 | 0 | 2 | 0 | 0 |",
            text)

    def test_time_series_per_op_ops_in_reports(self):
        # Per-op per-second op counts split each second's
        # successful ops by op in JSON and Markdown alike: both
        # ops complete in second 0, neither in the stall second
        # 1, only SET in second 2, and the split sums to the
        # second's Ops. The op columns follow the client ones.
        result = BenchmarkResult(
            name="cinder", ops=6, elapsed_s=2.5, errors=3,
            latencies_ns=[1_000_000, 2_000_000, 4_000_000],
            times_s=[0.2, 0.9, 2.3],
            times_by_op={"SET": [0.2, 2.3], "GET": [0.9]},
            error_times_s=[0.5, 1.1, 1.8],
            error_times_by_op={"SET": [0.5, 1.1], "GET": [1.8]},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(
            [b["ops_by_op"] for b in series],
            [{"SET": 1, "GET": 1}, {"SET": 0, "GET": 0},
             {"SET": 1, "GET": 0}])
        for bucket in series:
            self.assertEqual(
                sum(bucket["ops_by_op"].values()), bucket["ops"])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn("SET errors | GET errors | "
                      "SET ops | GET ops |", text)
        self.assertIn(
            "| 0 | 2 | 1.500 | 2.000 | 1 | 1 | 0 | 1 | 1 |",
            text)
        self.assertIn(
            "| 1 | 0 | 0.000 | 0.000 | 2 | 1 | 1 | 0 | 0 |",
            text)
        self.assertIn(
            "| 2 | 1 | 4.000 | 4.000 | 0 | 0 | 0 | 1 | 0 |",
            text)

    def test_time_series_per_op_ops_zero_and_unknown(self):
        # A recorded op that completed nothing reads a real 0;
        # a result that kept per-op error times but not
        # completion times keeps its error split and reads
        # null/n/a for the op split.
        clean = BenchmarkResult(
            name="cinder", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            times_by_op={"SET": [0.1], "GET": []},
            error_times_s=[], error_times_by_op={},
        )
        parsed = json.loads(render_json([clean], _workload(),
                                        "kvbench"))
        bucket = parsed["results"][0]["time_series"][0]
        self.assertEqual(bucket["ops_by_op"],
                         {"SET": 1, "GET": 0})
        text = render_markdown([clean], _workload(), "kvbench")
        self.assertIn(
            "| 0 | 1 | 1.000 | 1.000 | 0 | 0 | 0 | 1 | 0 |",
            text)
        old = BenchmarkResult(
            name="cinder", ops=2, elapsed_s=0.5, errors=1,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[0.2],
            error_times_by_op={"SET": [0.2]},
        )
        parsed = json.loads(render_json([old], _workload(),
                                        "kvbench"))
        bucket = parsed["results"][0]["time_series"][0]
        self.assertEqual(bucket["errors_by_op"], {"SET": 1})
        self.assertIsNone(bucket["ops_by_op"])
        text = render_markdown([old], _workload(), "kvbench")
        self.assertIn(
            "| 0 | 1 | 1.000 | 1.000 | 1 | 1 | n/a |", text)
        # Unusable hand-made per-op times read the same way.
        bad = BenchmarkResult(
            name="cinder", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            times_by_op={"SET": ["soon"]},
            error_times_s=[], error_times_by_op={},
        )
        parsed = json.loads(render_json([bad], _workload(),
                                        "kvbench"))
        self.assertIsNone(
            parsed["results"][0]["time_series"][0]["ops_by_op"])
        text = render_markdown([bad], _workload(), "kvbench")
        self.assertIn(
            "| 0 | 1 | 1.000 | 1.000 | 0 | 0 | n/a |", text)

    def test_time_series_per_op_ops_all_failure_op(self):
        # An op that failed every attempt still gets its ops
        # column, reading a real 0 in its failure seconds —
        # including past the last successful op.
        result = BenchmarkResult(
            name="cinder", ops=3, elapsed_s=3.5, errors=2,
            latencies_ns=[1_000_000], times_s=[0.1],
            times_by_op={"GET": [0.1]},
            error_times_s=[2.2, 2.9],
            error_times_by_op={"SET": [2.2, 2.9]},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(series[0]["ops_by_op"], {"GET": 1})
        self.assertEqual(series[2]["ops_by_op"], {"GET": 0})
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn("SET ops | GET ops |", text)
        self.assertIn(
            "| 2 | 0 | 0.000 | 0.000 | 2 | 2 | 0 | 0 | 0 |",
            text)

    def test_time_series_per_op_mean_in_reports(self):
        # Per-op per-second mean latency splits each second's
        # overall mean by op in JSON and Markdown alike: SET
        # (1 ms) and GET (3 ms) in second 0, neither in the
        # stall second 1 (n/a, not 0.000), only SET (4 ms) in
        # second 2. The mean columns follow the op columns, and
        # weighting each mean by its count reproduces the
        # second's overall mean.
        result = BenchmarkResult(
            name="cinder", ops=6, elapsed_s=2.5, errors=3,
            latencies_ns=[1_000_000, 3_000_000, 4_000_000],
            times_s=[0.2, 0.9, 2.3],
            times_by_op={"SET": [0.2, 2.3], "GET": [0.9]},
            latencies_by_op={"SET": [1_000_000, 4_000_000],
                             "GET": [3_000_000]},
            error_times_s=[0.5, 1.1, 1.8],
            error_times_by_op={"SET": [0.5, 1.1], "GET": [1.8]},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(
            [b["mean_ms_by_op"] for b in series],
            [{"SET": 1.0, "GET": 3.0},
             {"SET": None, "GET": None},
             {"SET": 4.0, "GET": None}])
        for bucket in series:
            if bucket["ops"]:
                weighted = sum(
                    bucket["mean_ms_by_op"][op]
                    * bucket["ops_by_op"][op]
                    for op in bucket["ops_by_op"]
                    if bucket["ops_by_op"][op])
                self.assertAlmostEqual(
                    weighted / bucket["ops"], bucket["mean_ms"])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn("SET ops | GET ops | "
                      "SET mean (ms) | GET mean (ms) |", text)
        self.assertIn(
            "| 0 | 2 | 2.000 | 3.000 | 1 | 1 | 0 | 1 | 1 | "
            "1.000 | 3.000 |", text)
        self.assertIn(
            "| 1 | 0 | 0.000 | 0.000 | 2 | 1 | 1 | 0 | 0 | "
            "n/a | n/a |", text)
        self.assertIn(
            "| 2 | 1 | 4.000 | 4.000 | 0 | 0 | 0 | 1 | 0 | "
            "4.000 | n/a |", text)

    def test_time_series_per_op_mean_unknown_and_misaligned(self):
        # A result built before per-op completion times were
        # kept, and one whose per-op latencies do not line up
        # with its per-op times, read null/n/a for the means
        # while their other splits still show.
        old = BenchmarkResult(
            name="cinder", ops=2, elapsed_s=0.5, errors=1,
            latencies_ns=[1_000_000], times_s=[0.1],
            latencies_by_op={"SET": [1_000_000]},
            error_times_s=[0.2],
            error_times_by_op={"SET": [0.2]},
        )
        misaligned = BenchmarkResult(
            name="cinder", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            times_by_op={"SET": [0.1, 0.2]},
            latencies_by_op={"SET": [1_000_000]},
            error_times_s=[], error_times_by_op={},
        )
        for result in (old, misaligned):
            parsed = json.loads(render_json(
                [result], _workload(), "kvbench"))
            bucket = parsed["results"][0]["time_series"][0]
            self.assertIsNone(bucket["mean_ms_by_op"])
            text = render_markdown([result], _workload(),
                                   "kvbench")
            self.assertIn("SET mean (ms) |", text)
            self.assertIn("| n/a |", text)
        # The misaligned result still shows its op counts.
        parsed = json.loads(render_json(
            [misaligned], _workload(), "kvbench"))
        self.assertEqual(
            parsed["results"][0]["time_series"][0]["ops_by_op"],
            {"SET": 2})

    def test_time_series_per_op_mean_all_failure_op(self):
        # An op that failed every attempt still gets its mean
        # column, reading n/a (no completions, no mean) in its
        # failure seconds — including past the last successful
        # op, where the op that did run reads n/a too.
        result = BenchmarkResult(
            name="cinder", ops=3, elapsed_s=3.5, errors=2,
            latencies_ns=[1_000_000], times_s=[0.1],
            times_by_op={"GET": [0.1]},
            latencies_by_op={"GET": [1_000_000]},
            error_times_s=[2.2, 2.9],
            error_times_by_op={"SET": [2.2, 2.9]},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(series[0]["mean_ms_by_op"],
                         {"GET": 1.0})
        self.assertEqual(series[2]["mean_ms_by_op"],
                         {"GET": None})
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn("SET mean (ms) | GET mean (ms) |", text)
        self.assertIn(
            "| 0 | 1 | 1.000 | 1.000 | 0 | 0 | 0 | 0 | 1 | "
            "n/a | 1.000 |", text)
        self.assertIn(
            "| 2 | 0 | 0.000 | 0.000 | 2 | 2 | 0 | 0 | 0 | "
            "n/a | n/a |", text)


    def test_time_series_per_client_mean_in_reports(self):
        # Per-client per-second mean latency splits each
        # second's overall mean by client in JSON and Markdown
        # alike: client 0 (1 ms) and client 1 (3 ms) in second
        # 0, neither in the stall second 1 (n/a, not 0.000),
        # only client 0 (4 ms) in second 2. The client mean
        # columns follow the op mean columns, and weighting
        # each mean by its count reproduces the second's
        # overall mean.
        result = BenchmarkResult(
            name="cinder", ops=6, elapsed_s=2.5, errors=3,
            latencies_ns=[1_000_000, 3_000_000, 4_000_000],
            times_s=[0.2, 0.9, 2.3],
            times_by_op={"SET": [0.2, 2.3], "GET": [0.9]},
            latencies_by_op={"SET": [1_000_000, 4_000_000],
                             "GET": [3_000_000]},
            times_by_client={0: [0.2, 2.3], 1: [0.9]},
            latencies_by_client={0: [1_000_000, 4_000_000],
                                 1: [3_000_000]},
            error_times_s=[0.5, 1.1, 1.8],
            error_times_by_op={"SET": [0.5, 1.1], "GET": [1.8]},
            error_times_by_client={0: [0.5, 1.1], 1: [1.8]},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(
            [b["mean_ms_by_client"] for b in series],
            [{"0": 1.0, "1": 3.0},
             {"0": None, "1": None},
             {"0": 4.0, "1": None}])
        for bucket in series:
            if bucket["ops"]:
                weighted = sum(
                    bucket["mean_ms_by_client"][c]
                    * bucket["ops_by_client"][c]
                    for c in bucket["ops_by_client"]
                    if bucket["ops_by_client"][c])
                self.assertAlmostEqual(
                    weighted / bucket["ops"], bucket["mean_ms"])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn("SET mean (ms) | GET mean (ms) | "
                      "Client 0 mean (ms) | "
                      "Client 1 mean (ms) |", text)
        self.assertIn(
            "| 0 | 2 | 2.000 | 3.000 | 1 | 1 | 0 | 1 | 0 | "
            "1 | 1 | 1 | 1 | 1.000 | 3.000 | 1.000 | 3.000 |",
            text)
        self.assertIn(
            "| 1 | 0 | 0.000 | 0.000 | 2 | 1 | 1 | 1 | 1 | "
            "0 | 0 | 0 | 0 | n/a | n/a | n/a | n/a |", text)
        self.assertIn(
            "| 2 | 1 | 4.000 | 4.000 | 0 | 0 | 0 | 0 | 0 | "
            "1 | 0 | 1 | 0 | 4.000 | n/a | 4.000 | n/a |", text)

    def test_time_series_per_client_mean_unknown_misaligned(self):
        # A result built before per-client completion times
        # were kept, and one whose per-client latencies do not
        # line up with its per-client times, read null/n/a for
        # the means while their other splits still show.
        old = BenchmarkResult(
            name="cinder", ops=2, elapsed_s=0.5, errors=1,
            latencies_ns=[1_000_000], times_s=[0.1],
            latencies_by_client={0: [1_000_000]},
            error_times_s=[0.2],
            error_times_by_client={0: [0.2]},
        )
        misaligned = BenchmarkResult(
            name="cinder", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            times_by_client={0: [0.1, 0.2]},
            latencies_by_client={0: [1_000_000]},
            error_times_s=[], error_times_by_client={},
        )
        for result in (old, misaligned):
            parsed = json.loads(render_json(
                [result], _workload(), "kvbench"))
            bucket = parsed["results"][0]["time_series"][0]
            self.assertIsNone(bucket["mean_ms_by_client"])
            text = render_markdown([result], _workload(),
                                   "kvbench")
            self.assertIn("Client 0 mean (ms) |", text)
            self.assertIn("| n/a |", text)
        # The misaligned result still shows its op counts.
        parsed = json.loads(render_json(
            [misaligned], _workload(), "kvbench"))
        self.assertEqual(
            parsed["results"][0]["time_series"][0]
            ["ops_by_client"], {"0": 2})

    def test_time_series_per_client_mean_all_failure_client(self):
        # A client that failed every attempt still gets its
        # mean column, reading n/a (no completions, no mean)
        # in its failure seconds — including past the last
        # successful op, where the client that did run reads
        # n/a too.
        result = BenchmarkResult(
            name="cinder", ops=3, elapsed_s=3.5, errors=2,
            latencies_ns=[1_000_000], times_s=[0.1],
            times_by_client={1: [0.1]},
            latencies_by_client={1: [1_000_000]},
            error_times_s=[2.2, 2.9],
            error_times_by_client={0: [2.2, 2.9]},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(series[0]["mean_ms_by_client"],
                         {"1": 1.0})
        self.assertEqual(series[2]["mean_ms_by_client"],
                         {"1": None})
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn("Client 0 mean (ms) | "
                      "Client 1 mean (ms) |", text)
        self.assertIn(
            "| 0 | 1 | 1.000 | 1.000 | 0 | 0 | 0 | 0 | 1 | "
            "n/a | 1.000 |", text)
        self.assertIn(
            "| 2 | 0 | 0.000 | 0.000 | 2 | 2 | 0 | 0 | 0 | "
            "n/a | n/a |", text)

    def test_time_series_per_op_max_in_reports(self):
        # Per-op per-second max latency splits each second's
        # overall max by op in JSON and Markdown alike: SETs
        # of 1 ms and 5 ms and a 3 ms GET in second 0 (SET
        # max 5.000, not its 3.000 mean), neither in the stall
        # second 1 (n/a, not 0.000), only SET (4 ms) in
        # second 2. The max columns follow the mean columns,
        # and the largest per-op max is the second's Max.
        result = BenchmarkResult(
            name="cinder", ops=7, elapsed_s=2.5, errors=3,
            latencies_ns=[1_000_000, 5_000_000, 3_000_000,
                          4_000_000],
            times_s=[0.2, 0.4, 0.9, 2.3],
            times_by_op={"SET": [0.2, 0.4, 2.3], "GET": [0.9]},
            latencies_by_op={"SET": [1_000_000, 5_000_000,
                                     4_000_000],
                             "GET": [3_000_000]},
            error_times_s=[0.5, 1.1, 1.8],
            error_times_by_op={"SET": [0.5, 1.1], "GET": [1.8]},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(
            [b["max_ms_by_op"] for b in series],
            [{"SET": 5.0, "GET": 3.0},
             {"SET": None, "GET": None},
             {"SET": 4.0, "GET": None}])
        for bucket in series:
            if bucket["ops"]:
                self.assertAlmostEqual(
                    max(v for v in bucket["max_ms_by_op"].values()
                        if v is not None),
                    bucket["max_ms"])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn("SET mean (ms) | GET mean (ms) | "
                      "SET max (ms) | GET max (ms) |", text)
        self.assertIn(
            "| 0 | 3 | 3.000 | 5.000 | 1 | 1 | 0 | 2 | 1 | "
            "3.000 | 3.000 | 5.000 | 3.000 |", text)
        self.assertIn(
            "| 1 | 0 | 0.000 | 0.000 | 2 | 1 | 1 | 0 | 0 | "
            "n/a | n/a | n/a | n/a |", text)
        self.assertIn(
            "| 2 | 1 | 4.000 | 4.000 | 0 | 0 | 0 | 1 | 0 | "
            "4.000 | n/a | 4.000 | n/a |", text)

    def test_time_series_per_op_max_unknown_and_misaligned(self):
        # A result built before per-op completion times were
        # kept, and one whose per-op latencies do not line up
        # with its per-op times, read null/n/a for the maxima
        # while their other splits still show.
        old = BenchmarkResult(
            name="cinder", ops=2, elapsed_s=0.5, errors=1,
            latencies_ns=[1_000_000], times_s=[0.1],
            latencies_by_op={"SET": [1_000_000]},
            error_times_s=[0.2],
            error_times_by_op={"SET": [0.2]},
        )
        misaligned = BenchmarkResult(
            name="cinder", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            times_by_op={"SET": [0.1, 0.2]},
            latencies_by_op={"SET": [1_000_000]},
            error_times_s=[], error_times_by_op={},
        )
        for result in (old, misaligned):
            parsed = json.loads(render_json(
                [result], _workload(), "kvbench"))
            bucket = parsed["results"][0]["time_series"][0]
            self.assertIsNone(bucket["max_ms_by_op"])
            text = render_markdown([result], _workload(),
                                   "kvbench")
            self.assertIn("SET max (ms) |", text)
            self.assertIn("| n/a |", text)
        # The misaligned result still shows its op counts.
        parsed = json.loads(render_json(
            [misaligned], _workload(), "kvbench"))
        self.assertEqual(
            parsed["results"][0]["time_series"][0]["ops_by_op"],
            {"SET": 2})

    def test_time_series_per_op_max_all_failure_op(self):
        # An op that failed every attempt still gets its max
        # column, reading n/a (no completions, no max) in its
        # failure seconds — including past the last successful
        # op, where the op that did run reads n/a too.
        result = BenchmarkResult(
            name="cinder", ops=3, elapsed_s=3.5, errors=2,
            latencies_ns=[1_000_000], times_s=[0.1],
            times_by_op={"GET": [0.1]},
            latencies_by_op={"GET": [1_000_000]},
            error_times_s=[2.2, 2.9],
            error_times_by_op={"SET": [2.2, 2.9]},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(series[0]["max_ms_by_op"],
                         {"GET": 1.0})
        self.assertEqual(series[2]["max_ms_by_op"],
                         {"GET": None})
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn("SET max (ms) | GET max (ms) |", text)
        self.assertIn(
            "| 0 | 1 | 1.000 | 1.000 | 0 | 0 | 0 | 0 | 1 | "
            "n/a | 1.000 | n/a | 1.000 |", text)
        self.assertIn(
            "| 2 | 0 | 0.000 | 0.000 | 2 | 2 | 0 | 0 | 0 | "
            "n/a | n/a | n/a | n/a |", text)

    def test_time_series_per_client_max_in_reports(self):
        # Per-client per-second max latency splits each
        # second's overall max by client in JSON and Markdown
        # alike: client 0 (1 ms and 5 ms) and client 1 (3 ms)
        # in second 0 (client 0 max 5.000, not its 3.000
        # mean), neither in the stall second 1 (n/a, not
        # 0.000), only client 0 (4 ms) in second 2. The
        # client max columns follow the op max columns, and
        # the largest per-client max is the second's Max.
        result = BenchmarkResult(
            name="cinder", ops=7, elapsed_s=2.5, errors=3,
            latencies_ns=[1_000_000, 5_000_000, 3_000_000,
                          4_000_000],
            times_s=[0.2, 0.4, 0.9, 2.3],
            times_by_op={"SET": [0.2, 0.4, 2.3], "GET": [0.9]},
            latencies_by_op={"SET": [1_000_000, 5_000_000,
                                     4_000_000],
                             "GET": [3_000_000]},
            times_by_client={0: [0.2, 0.4, 2.3], 1: [0.9]},
            latencies_by_client={0: [1_000_000, 5_000_000,
                                     4_000_000],
                                 1: [3_000_000]},
            error_times_s=[0.5, 1.1, 1.8],
            error_times_by_op={"SET": [0.5, 1.1], "GET": [1.8]},
            error_times_by_client={0: [0.5, 1.1], 1: [1.8]},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(
            [b["max_ms_by_client"] for b in series],
            [{"0": 5.0, "1": 3.0},
             {"0": None, "1": None},
             {"0": 4.0, "1": None}])
        for bucket in series:
            if bucket["ops"]:
                self.assertAlmostEqual(
                    max(v for v in
                        bucket["max_ms_by_client"].values()
                        if v is not None),
                    bucket["max_ms"])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn("SET max (ms) | GET max (ms) | "
                      "Client 0 max (ms) | "
                      "Client 1 max (ms) |", text)
        self.assertIn(
            "| 0 | 3 | 3.000 | 5.000 | 1 | 1 | 0 | 1 | 0 | "
            "2 | 1 | 2 | 1 | 3.000 | 3.000 | 3.000 | 3.000 | "
            "5.000 | 3.000 | 5.000 | 3.000 |", text)
        self.assertIn(
            "| 1 | 0 | 0.000 | 0.000 | 2 | 1 | 1 | 1 | 1 | "
            "0 | 0 | 0 | 0 | n/a | n/a | n/a | n/a | "
            "n/a | n/a | n/a | n/a |", text)
        self.assertIn(
            "| 2 | 1 | 4.000 | 4.000 | 0 | 0 | 0 | 0 | 0 | "
            "1 | 0 | 1 | 0 | 4.000 | n/a | 4.000 | n/a | "
            "4.000 | n/a | 4.000 | n/a |", text)

    def test_time_series_per_client_max_unknown_misaligned(self):
        # A result built before per-client completion times
        # were kept, and one whose per-client latencies do not
        # line up with its per-client times, read null/n/a for
        # the maxima while their other splits still show.
        old = BenchmarkResult(
            name="cinder", ops=2, elapsed_s=0.5, errors=1,
            latencies_ns=[1_000_000], times_s=[0.1],
            latencies_by_client={0: [1_000_000]},
            error_times_s=[0.2],
            error_times_by_client={0: [0.2]},
        )
        misaligned = BenchmarkResult(
            name="cinder", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            times_by_client={0: [0.1, 0.2]},
            latencies_by_client={0: [1_000_000]},
            error_times_s=[], error_times_by_client={},
        )
        for result in (old, misaligned):
            parsed = json.loads(render_json(
                [result], _workload(), "kvbench"))
            bucket = parsed["results"][0]["time_series"][0]
            self.assertIsNone(bucket["max_ms_by_client"])
            text = render_markdown([result], _workload(),
                                   "kvbench")
            self.assertIn("Client 0 max (ms) |", text)
            self.assertIn("| n/a |", text)
        # The misaligned result still shows its op counts.
        parsed = json.loads(render_json(
            [misaligned], _workload(), "kvbench"))
        self.assertEqual(
            parsed["results"][0]["time_series"][0]
            ["ops_by_client"], {"0": 2})

    def test_time_series_per_client_max_all_failure_client(self):
        # A client that failed every attempt still gets its
        # max column, reading n/a (no completions, no max) in
        # its failure seconds — including past the last
        # successful op, where the client that did run reads
        # n/a too.
        result = BenchmarkResult(
            name="cinder", ops=3, elapsed_s=3.5, errors=2,
            latencies_ns=[1_000_000], times_s=[0.1],
            times_by_client={1: [0.1]},
            latencies_by_client={1: [1_000_000]},
            error_times_s=[2.2, 2.9],
            error_times_by_client={0: [2.2, 2.9]},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(series[0]["max_ms_by_client"],
                         {"1": 1.0})
        self.assertEqual(series[2]["max_ms_by_client"],
                         {"1": None})
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn("Client 0 max (ms) | "
                      "Client 1 max (ms) |", text)
        self.assertIn(
            "| 0 | 1 | 1.000 | 1.000 | 0 | 0 | 0 | 0 | 1 | "
            "n/a | 1.000 | n/a | 1.000 |", text)
        self.assertIn(
            "| 2 | 0 | 0.000 | 0.000 | 2 | 2 | 0 | 0 | 0 | "
            "n/a | n/a | n/a | n/a |", text)

    def test_time_series_per_op_p99_in_reports(self):
        # Per-op per-second p99 splits each second's tail by
        # op in JSON and Markdown alike: second 0 SETs are 99
        # at 1 ms plus one 100 ms outlier (p99 1.000, max
        # 100.000) while GETs are 100 at 10 ms (broadly slow,
        # p99 10.000), neither in the stall second 1 (n/a,
        # not 0.000), only SET (4 ms) in second 2. The per-op
        # p99 columns follow the overall p99 column.
        result = BenchmarkResult(
            name="cinder", ops=201, elapsed_s=2.5, errors=0,
            latencies_ns=([1_000_000] * 99 + [100_000_000]
                          + [10_000_000] * 100 + [4_000_000]),
            times_s=[0.1] * 200 + [2.3],
            times_by_op={"SET": [0.1] * 100 + [2.3],
                         "GET": [0.5] * 100},
            latencies_by_op={
                "SET": [1_000_000] * 99 + [100_000_000,
                                           4_000_000],
                "GET": [10_000_000] * 100},
            error_times_s=[], error_times_by_op={},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(
            [b["p99_ms_by_op"] for b in series],
            [{"SET": 1.0, "GET": 10.0},
             {"SET": None, "GET": None},
             {"SET": 4.0, "GET": None}])
        for bucket in series:
            for op, p99 in bucket["p99_ms_by_op"].items():
                if p99 is not None:
                    self.assertLessEqual(
                        p99, bucket["max_ms_by_op"][op])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn("p99 (ms) | SET p99 (ms) | "
                      "GET p99 (ms) |", text)
        self.assertIn("| 10.000 | 1.000 | 10.000 |", text)
        self.assertIn("| 0.000 | n/a | n/a |", text)
        self.assertIn("| 4.000 | 4.000 | n/a |", text)

    def test_time_series_per_op_p99_unknown_and_misaligned(self):
        old = BenchmarkResult(
            name="cinder", ops=2, elapsed_s=0.5, errors=1,
            latencies_ns=[1_000_000], times_s=[0.1],
            latencies_by_op={"SET": [1_000_000]},
            error_times_s=[0.2],
            error_times_by_op={"SET": [0.2]},
        )
        misaligned = BenchmarkResult(
            name="cinder", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            times_by_op={"SET": [0.1, 0.2]},
            latencies_by_op={"SET": [1_000_000]},
            error_times_s=[], error_times_by_op={},
        )
        for result in (old, misaligned):
            parsed = json.loads(render_json(
                [result], _workload(), "kvbench"))
            bucket = parsed["results"][0]["time_series"][0]
            self.assertIsNone(bucket["p99_ms_by_op"])
            text = render_markdown([result], _workload(),
                                   "kvbench")
            self.assertIn("SET p99 (ms) |", text)
            self.assertIn("| n/a |", text)
        parsed = json.loads(render_json(
            [misaligned], _workload(), "kvbench"))
        self.assertEqual(
            parsed["results"][0]["time_series"][0]["ops_by_op"],
            {"SET": 2})

    def test_time_series_per_op_p99_all_failure_op(self):
        result = BenchmarkResult(
            name="cinder", ops=3, elapsed_s=3.5, errors=2,
            latencies_ns=[1_000_000], times_s=[0.1],
            times_by_op={"GET": [0.1]},
            latencies_by_op={"GET": [1_000_000]},
            error_times_s=[2.2, 2.9],
            error_times_by_op={"SET": [2.2, 2.9]},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(series[0]["p99_ms_by_op"],
                         {"GET": 1.0})
        self.assertEqual(series[2]["p99_ms_by_op"],
                         {"GET": None})
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn("SET p99 (ms) | GET p99 (ms) |", text)
        self.assertIn("| 1.000 | n/a | 1.000 |", text)
        self.assertIn("| 0.000 | n/a | n/a |", text)

    def test_time_series_per_op_p95_in_reports(self):
        # Per-op per-second p95 splits each second's shape
        # by op in JSON and Markdown alike: second 0 SETs
        # are 96 at 1 ms, 3 at 10 ms plus one 100 ms
        # outlier (p95 1.000, p99 10.000) while GETs are
        # 100 at 10 ms (broadly slow, p95 10.000), neither
        # in the stall second 1 (n/a, not 0.000), only SET
        # (4 ms) in second 2. The per-op p95 columns follow
        # the overall p95 column.
        result = BenchmarkResult(
            name="cinder", ops=201, elapsed_s=2.5, errors=0,
            latencies_ns=([1_000_000] * 96 + [10_000_000] * 3
                          + [100_000_000]
                          + [10_000_000] * 100 + [4_000_000]),
            times_s=[0.1] * 200 + [2.3],
            times_by_op={"SET": [0.1] * 100 + [2.3],
                         "GET": [0.5] * 100},
            latencies_by_op={
                "SET": [1_000_000] * 96 + [10_000_000] * 3
                       + [100_000_000, 4_000_000],
                "GET": [10_000_000] * 100},
            error_times_s=[], error_times_by_op={},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(
            [b["p95_ms_by_op"] for b in series],
            [{"SET": 1.0, "GET": 10.0},
             {"SET": None, "GET": None},
             {"SET": 4.0, "GET": None}])
        for bucket in series:
            for op, p95 in bucket["p95_ms_by_op"].items():
                if p95 is not None:
                    self.assertLessEqual(
                        p95, bucket["p99_ms_by_op"][op])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn("p95 (ms) | SET p95 (ms) | "
                      "GET p95 (ms) |", text)
        self.assertIn("| 1.000 | 10.000 |", text)
        self.assertIn("| 0.000 | n/a | n/a |", text)
        self.assertIn("| 4.000 | 4.000 | n/a |", text)

    def test_time_series_per_op_p95_unknown_and_all_failure(self):
        old = BenchmarkResult(
            name="cinder", ops=2, elapsed_s=0.5, errors=1,
            latencies_ns=[1_000_000], times_s=[0.1],
            latencies_by_op={"SET": [1_000_000]},
            error_times_s=[0.2],
            error_times_by_op={"SET": [0.2]},
        )
        misaligned = BenchmarkResult(
            name="cinder", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            times_by_op={"SET": [0.1, 0.2]},
            latencies_by_op={"SET": [1_000_000]},
            error_times_s=[], error_times_by_op={},
        )
        for result in (old, misaligned):
            parsed = json.loads(render_json(
                [result], _workload(), "kvbench"))
            bucket = parsed["results"][0]["time_series"][0]
            self.assertIsNone(bucket["p95_ms_by_op"])
            text = render_markdown([result], _workload(),
                                   "kvbench")
            self.assertIn("SET p95 (ms) |", text)
        dead = BenchmarkResult(
            name="cinder", ops=3, elapsed_s=3.5, errors=2,
            latencies_ns=[1_000_000], times_s=[0.1],
            times_by_op={"GET": [0.1]},
            latencies_by_op={"GET": [1_000_000]},
            error_times_s=[2.2, 2.9],
            error_times_by_op={"SET": [2.2, 2.9]},
        )
        parsed = json.loads(render_json([dead], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(series[0]["p95_ms_by_op"],
                         {"GET": 1.0})
        self.assertEqual(series[2]["p95_ms_by_op"],
                         {"GET": None})
        text = render_markdown([dead], _workload(), "kvbench")
        self.assertIn("SET p95 (ms) | GET p95 (ms) |", text)
        self.assertIn("| 0.000 | n/a | n/a |", text)

    def test_time_series_per_op_p50_in_reports(self):
        # Per-op per-second p50 splits each second's
        # typical op by op in JSON and Markdown alike:
        # second 0 SETs are 50 at 1 ms, 49 at 10 ms plus
        # one 100 ms outlier (p50 1.000, p95 10.000) while
        # GETs are 100 at 10 ms (typical op slow too, p50
        # 10.000), neither in the stall second 1 (n/a, not
        # 0.000), only SET (4 ms) in second 2. The per-op
        # p50 columns follow the overall p50 column.
        result = BenchmarkResult(
            name="cinder", ops=201, elapsed_s=2.5, errors=0,
            latencies_ns=([1_000_000] * 50 + [10_000_000] * 49
                          + [100_000_000]
                          + [10_000_000] * 100 + [4_000_000]),
            times_s=[0.1] * 200 + [2.3],
            times_by_op={"SET": [0.1] * 100 + [2.3],
                         "GET": [0.5] * 100},
            latencies_by_op={
                "SET": [1_000_000] * 50 + [10_000_000] * 49
                       + [100_000_000, 4_000_000],
                "GET": [10_000_000] * 100},
            error_times_s=[], error_times_by_op={},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(
            [b["p50_ms_by_op"] for b in series],
            [{"SET": 1.0, "GET": 10.0},
             {"SET": None, "GET": None},
             {"SET": 4.0, "GET": None}])
        for bucket in series:
            for op, p50 in bucket["p50_ms_by_op"].items():
                if p50 is not None:
                    self.assertLessEqual(
                        p50, bucket["p95_ms_by_op"][op])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn("p50 (ms) | SET p50 (ms) | "
                      "GET p50 (ms) |", text)
        self.assertIn("| 1.000 | 10.000 |", text)
        self.assertIn("| 0.000 | n/a | n/a |", text)
        self.assertIn("| 4.000 | 4.000 | n/a |", text)

    def test_time_series_per_op_p50_unknown_and_all_failure(self):
        old = BenchmarkResult(
            name="cinder", ops=2, elapsed_s=0.5, errors=1,
            latencies_ns=[1_000_000], times_s=[0.1],
            latencies_by_op={"SET": [1_000_000]},
            error_times_s=[0.2],
            error_times_by_op={"SET": [0.2]},
        )
        misaligned = BenchmarkResult(
            name="cinder", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            times_by_op={"SET": [0.1, 0.2]},
            latencies_by_op={"SET": [1_000_000]},
            error_times_s=[], error_times_by_op={},
        )
        for result in (old, misaligned):
            parsed = json.loads(render_json(
                [result], _workload(), "kvbench"))
            bucket = parsed["results"][0]["time_series"][0]
            self.assertIsNone(bucket["p50_ms_by_op"])
            text = render_markdown([result], _workload(),
                                   "kvbench")
            self.assertIn("SET p50 (ms) |", text)
        dead = BenchmarkResult(
            name="cinder", ops=3, elapsed_s=3.5, errors=2,
            latencies_ns=[1_000_000], times_s=[0.1],
            times_by_op={"GET": [0.1]},
            latencies_by_op={"GET": [1_000_000]},
            error_times_s=[2.2, 2.9],
            error_times_by_op={"SET": [2.2, 2.9]},
        )
        parsed = json.loads(render_json([dead], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(series[0]["p50_ms_by_op"],
                         {"GET": 1.0})
        self.assertEqual(series[2]["p50_ms_by_op"],
                         {"GET": None})
        text = render_markdown([dead], _workload(), "kvbench")
        self.assertIn("SET p50 (ms) | GET p50 (ms) |", text)
        self.assertIn("| 0.000 | n/a | n/a |", text)

    def test_time_series_per_client_p99_in_reports(self):
        # Per-client per-second p99 splits each second's
        # tail by client in JSON and Markdown alike: client
        # 0 in second 0 is 99 at 1 ms plus one 100 ms
        # outlier (p99 1.000, max 100.000) while client 1 is
        # 100 at 10 ms (broadly slow, p99 10.000), neither
        # in the stall second 1 (n/a, not 0.000), only
        # client 0 (4 ms) in second 2. The per-client p99
        # columns follow the per-op p99 columns.
        result = BenchmarkResult(
            name="cinder", ops=201, elapsed_s=2.5, errors=0,
            latencies_ns=([1_000_000] * 99 + [100_000_000]
                          + [10_000_000] * 100 + [4_000_000]),
            times_s=[0.1] * 200 + [2.3],
            times_by_client={0: [0.1] * 100 + [2.3],
                             1: [0.5] * 100},
            latencies_by_client={
                0: [1_000_000] * 99 + [100_000_000,
                                       4_000_000],
                1: [10_000_000] * 100},
            error_times_s=[], error_times_by_client={},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(
            [b["p99_ms_by_client"] for b in series],
            [{"0": 1.0, "1": 10.0},
             {"0": None, "1": None},
             {"0": 4.0, "1": None}])
        for bucket in series:
            for client, p99 in \
                    bucket["p99_ms_by_client"].items():
                if p99 is not None:
                    self.assertLessEqual(
                        p99, bucket["max_ms_by_client"][client])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn("Client 0 p99 (ms) | "
                      "Client 1 p99 (ms) |", text)
        self.assertIn("| 1.000 | 10.000 |", text)
        self.assertIn("| n/a | n/a |", text)
        self.assertIn("| 4.000 | n/a |", text)

    def test_time_series_per_client_p99_unknown_misaligned(self):
        old = BenchmarkResult(
            name="cinder", ops=2, elapsed_s=0.5, errors=1,
            latencies_ns=[1_000_000], times_s=[0.1],
            latencies_by_client={0: [1_000_000]},
            error_times_s=[0.2],
            error_times_by_client={0: [0.2]},
        )
        misaligned = BenchmarkResult(
            name="cinder", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            times_by_client={0: [0.1, 0.2]},
            latencies_by_client={0: [1_000_000]},
            error_times_s=[], error_times_by_client={},
        )
        for result in (old, misaligned):
            parsed = json.loads(render_json(
                [result], _workload(), "kvbench"))
            bucket = parsed["results"][0]["time_series"][0]
            self.assertIsNone(bucket["p99_ms_by_client"])
            text = render_markdown([result], _workload(),
                                   "kvbench")
            self.assertIn("Client 0 p99 (ms) |", text)
            self.assertIn("| n/a |", text)
        parsed = json.loads(render_json(
            [misaligned], _workload(), "kvbench"))
        self.assertEqual(
            parsed["results"][0]["time_series"][0]
            ["ops_by_client"], {"0": 2})

    def test_time_series_per_client_p99_all_failure_client(self):
        result = BenchmarkResult(
            name="cinder", ops=3, elapsed_s=3.5, errors=2,
            latencies_ns=[1_000_000], times_s=[0.1],
            times_by_client={1: [0.1]},
            latencies_by_client={1: [1_000_000]},
            error_times_s=[2.2, 2.9],
            error_times_by_client={0: [2.2, 2.9]},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(series[0]["p99_ms_by_client"],
                         {"1": 1.0})
        self.assertEqual(series[2]["p99_ms_by_client"],
                         {"1": None})
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn("Client 0 p99 (ms) | "
                      "Client 1 p99 (ms) |", text)
        self.assertIn("| n/a | 1.000 |", text)
        self.assertIn("| 0.000 | n/a | n/a |", text)

    def test_time_series_per_client_p95_in_reports(self):
        # Per-client per-second p95 splits each second's
        # shape by client in JSON and Markdown alike:
        # client 0 in second 0 is 96 at 1 ms, 3 at 10 ms
        # plus one 100 ms outlier (p95 1.000, p99 10.000)
        # while client 1 is 100 at 10 ms (broadly slow,
        # p95 10.000), neither in the stall second 1 (n/a,
        # not 0.000), only client 0 (4 ms) in second 2.
        # The per-client p95 columns follow the per-op p95
        # columns.
        result = BenchmarkResult(
            name="cinder", ops=201, elapsed_s=2.5, errors=0,
            latencies_ns=([1_000_000] * 96 + [10_000_000] * 3
                          + [100_000_000]
                          + [10_000_000] * 100 + [4_000_000]),
            times_s=[0.1] * 200 + [2.3],
            times_by_client={0: [0.1] * 100 + [2.3],
                             1: [0.5] * 100},
            latencies_by_client={
                0: [1_000_000] * 96 + [10_000_000] * 3
                   + [100_000_000, 4_000_000],
                1: [10_000_000] * 100},
            error_times_s=[], error_times_by_client={},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(
            [b["p95_ms_by_client"] for b in series],
            [{"0": 1.0, "1": 10.0},
             {"0": None, "1": None},
             {"0": 4.0, "1": None}])
        for bucket in series:
            for client, p95 in \
                    bucket["p95_ms_by_client"].items():
                if p95 is not None:
                    self.assertLessEqual(
                        p95, bucket["p99_ms_by_client"][client])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn("Client 0 p95 (ms) | "
                      "Client 1 p95 (ms) |", text)
        self.assertIn("| 1.000 | 10.000 |", text)
        self.assertIn("| n/a | n/a |", text)
        self.assertIn("| 4.000 | n/a |", text)

    def test_time_series_per_client_p95_unknown_all_failure(self):
        old = BenchmarkResult(
            name="cinder", ops=2, elapsed_s=0.5, errors=1,
            latencies_ns=[1_000_000], times_s=[0.1],
            latencies_by_client={0: [1_000_000]},
            error_times_s=[0.2],
            error_times_by_client={0: [0.2]},
        )
        misaligned = BenchmarkResult(
            name="cinder", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            times_by_client={0: [0.1, 0.2]},
            latencies_by_client={0: [1_000_000]},
            error_times_s=[], error_times_by_client={},
        )
        for result in (old, misaligned):
            parsed = json.loads(render_json(
                [result], _workload(), "kvbench"))
            bucket = parsed["results"][0]["time_series"][0]
            self.assertIsNone(bucket["p95_ms_by_client"])
            text = render_markdown([result], _workload(),
                                   "kvbench")
            self.assertIn("Client 0 p95 (ms) |", text)
        dead = BenchmarkResult(
            name="cinder", ops=3, elapsed_s=3.5, errors=2,
            latencies_ns=[1_000_000], times_s=[0.1],
            times_by_client={1: [0.1]},
            latencies_by_client={1: [1_000_000]},
            error_times_s=[2.2, 2.9],
            error_times_by_client={0: [2.2, 2.9]},
        )
        parsed = json.loads(render_json([dead], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(series[0]["p95_ms_by_client"],
                         {"1": 1.0})
        self.assertEqual(series[2]["p95_ms_by_client"],
                         {"1": None})
        text = render_markdown([dead], _workload(), "kvbench")
        self.assertIn("Client 0 p95 (ms) | "
                      "Client 1 p95 (ms) |", text)
        self.assertIn("| n/a | 1.000 |", text)
        self.assertIn("| 0.000 | n/a | n/a |", text)

    def test_time_series_per_client_p50_in_reports(self):
        # Per-client per-second p50 splits each second's
        # typical op by client in JSON and Markdown alike:
        # client 0 in second 0 is 50 at 1 ms, 49 at 10 ms
        # plus one 100 ms outlier (p50 1.000, p95 10.000)
        # while client 1 is 100 at 10 ms (typical op slow
        # too, p50 10.000), neither in the stall second 1
        # (n/a, not 0.000), only client 0 (4 ms) in
        # second 2. The per-client p50 columns follow the
        # per-op p50 columns.
        result = BenchmarkResult(
            name="cinder", ops=201, elapsed_s=2.5, errors=0,
            latencies_ns=([1_000_000] * 50 + [10_000_000] * 49
                          + [100_000_000]
                          + [10_000_000] * 100 + [4_000_000]),
            times_s=[0.1] * 200 + [2.3],
            times_by_client={0: [0.1] * 100 + [2.3],
                             1: [0.5] * 100},
            latencies_by_client={
                0: [1_000_000] * 50 + [10_000_000] * 49
                   + [100_000_000, 4_000_000],
                1: [10_000_000] * 100},
            error_times_s=[], error_times_by_client={},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(
            [b["p50_ms_by_client"] for b in series],
            [{"0": 1.0, "1": 10.0},
             {"0": None, "1": None},
             {"0": 4.0, "1": None}])
        for bucket in series:
            for client, p50 in \
                    bucket["p50_ms_by_client"].items():
                if p50 is not None:
                    self.assertLessEqual(
                        p50, bucket["p95_ms_by_client"][client])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn("Client 0 p50 (ms) | "
                      "Client 1 p50 (ms) |", text)
        self.assertIn("| 1.000 | 10.000 |", text)
        self.assertIn("| n/a | n/a |", text)
        self.assertIn("| 4.000 | n/a |", text)

    def test_time_series_per_client_p50_unknown_all_failure(self):
        old = BenchmarkResult(
            name="cinder", ops=2, elapsed_s=0.5, errors=1,
            latencies_ns=[1_000_000], times_s=[0.1],
            latencies_by_client={0: [1_000_000]},
            error_times_s=[0.2],
            error_times_by_client={0: [0.2]},
        )
        misaligned = BenchmarkResult(
            name="cinder", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            times_by_client={0: [0.1, 0.2]},
            latencies_by_client={0: [1_000_000]},
            error_times_s=[], error_times_by_client={},
        )
        for result in (old, misaligned):
            parsed = json.loads(render_json(
                [result], _workload(), "kvbench"))
            bucket = parsed["results"][0]["time_series"][0]
            self.assertIsNone(bucket["p50_ms_by_client"])
            text = render_markdown([result], _workload(),
                                   "kvbench")
            self.assertIn("Client 0 p50 (ms) |", text)
        dead = BenchmarkResult(
            name="cinder", ops=3, elapsed_s=3.5, errors=2,
            latencies_ns=[1_000_000], times_s=[0.1],
            times_by_client={1: [0.1]},
            latencies_by_client={1: [1_000_000]},
            error_times_s=[2.2, 2.9],
            error_times_by_client={0: [2.2, 2.9]},
        )
        parsed = json.loads(render_json([dead], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(series[0]["p50_ms_by_client"],
                         {"1": 1.0})
        self.assertEqual(series[2]["p50_ms_by_client"],
                         {"1": None})
        text = render_markdown([dead], _workload(), "kvbench")
        self.assertIn("Client 0 p50 (ms) | "
                      "Client 1 p50 (ms) |", text)
        self.assertIn("| n/a | 1.000 |", text)
        self.assertIn("| 0.000 | n/a | n/a |", text)

    def test_time_series_p99_in_reports(self):
        # Overall per-second p99 splits one outlier from a
        # broadly slow second in JSON and Markdown alike:
        # second 0 has 99 ops at 1 ms and one 100 ms outlier
        # (p99 1.000, max 100.000), second 1 is a stall
        # (p99 0.000, like mean/max), second 2 has 100 ops at
        # 10 ms (p99 and max both 10.000). The p99 column is
        # appended last, after any per-op/per-client columns.
        result = BenchmarkResult(
            name="cinder", ops=200, elapsed_s=2.5, errors=0,
            latencies_ns=([1_000_000] * 99 + [100_000_000]
                          + [10_000_000] * 100),
            times_s=[0.1] * 100 + [2.1] * 100,
            error_times_s=[],
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["p99_ms"] for b in series],
                         [1.0, 0.0, 10.0])
        self.assertEqual([b["max_ms"] for b in series],
                         [100.0, 0.0, 10.0])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn("| Second | Ops | Mean (ms) | Max (ms) | "
                      "Errors | p99 (ms) |", text)
        self.assertIn("| 0 | 100 | 1.990 | 100.000 | 0 | "
                      "1.000 |", text)
        self.assertIn("| 1 | 0 | 0.000 | 0.000 | 0 | "
                      "0.000 |", text)
        self.assertIn("| 2 | 100 | 10.000 | 10.000 | 0 | "
                      "10.000 |", text)
        # Error-only seconds past the last successful op (and
        # an all-failure run) read p99 0.0/0.000, like mean/max.
        dead = BenchmarkResult(
            name="dead", ops=2, elapsed_s=2.5, errors=2,
            error_times_s=[0.3, 2.2],
        )
        parsed = json.loads(render_json([dead], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["p99_ms"] for b in series],
                         [0.0, 0.0, 0.0])
        text = render_markdown([dead], _workload(), "kvbench")
        self.assertIn("| 2 | 0 | 0.000 | 0.000 | 1 | "
                      "0.000 |", text)

    def test_time_series_p95_in_reports(self):
        # Overall per-second p95 shows the shape between the
        # mean and the p99 in JSON and Markdown alike:
        # second 0 has 95 ops at 1 ms, 4 at 10 ms and one
        # 100 ms outlier (p95 1.000, p99 10.000), second 1
        # is a stall (p95 0.000, like mean/max/p99), second
        # 2 has 100 ops at 10 ms (p95, p99 and max all
        # 10.000). The p95 column is appended last, after
        # any per-op/per-client p99 columns.
        result = BenchmarkResult(
            name="cinder", ops=200, elapsed_s=2.5, errors=0,
            latencies_ns=([1_000_000] * 95 + [10_000_000] * 4
                          + [100_000_000]
                          + [10_000_000] * 100),
            times_s=[0.1] * 100 + [2.1] * 100,
            error_times_s=[],
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["p95_ms"] for b in series],
                         [1.0, 0.0, 10.0])
        self.assertEqual([b["p99_ms"] for b in series],
                         [10.0, 0.0, 10.0])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn("| Second | Ops | Mean (ms) | Max (ms) | "
                      "Errors | p99 (ms) | p95 (ms) |", text)
        self.assertIn("| 0 | 100 | 2.350 | 100.000 | 0 | "
                      "10.000 | 1.000 |", text)
        self.assertIn("| 1 | 0 | 0.000 | 0.000 | 0 | "
                      "0.000 | 0.000 |", text)
        self.assertIn("| 2 | 100 | 10.000 | 10.000 | 0 | "
                      "10.000 | 10.000 |", text)
        # Error-only seconds past the last successful op (and
        # an all-failure run) read p95 0.0/0.000, like
        # mean/max/p99.
        dead = BenchmarkResult(
            name="dead", ops=2, elapsed_s=2.5, errors=2,
            error_times_s=[0.3, 2.2],
        )
        parsed = json.loads(render_json([dead], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["p95_ms"] for b in series],
                         [0.0, 0.0, 0.0])
        text = render_markdown([dead], _workload(), "kvbench")
        self.assertIn("| 2 | 0 | 0.000 | 0.000 | 1 | "
                      "0.000 | 0.000 |", text)

    def test_time_series_p50_in_reports(self):
        # Overall per-second p50 shows the typical op apart
        # from the tail in JSON and Markdown alike: second
        # 0 has 50 ops at 1 ms, 49 at 10 ms and one 100 ms
        # outlier (p50 1.000, p95/p99 10.000), second 1 is
        # a stall (p50 0.000, like mean/max/p99/p95),
        # second 2 has 100 ops at 10 ms (p50, p95, p99 and
        # max all 10.000). The p50 column is appended last,
        # after any per-op/per-client p95 columns.
        result = BenchmarkResult(
            name="cinder", ops=200, elapsed_s=2.5, errors=0,
            latencies_ns=([1_000_000] * 50 + [10_000_000] * 49
                          + [100_000_000]
                          + [10_000_000] * 100),
            times_s=[0.1] * 100 + [2.1] * 100,
            error_times_s=[],
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["p50_ms"] for b in series],
                         [1.0, 0.0, 10.0])
        self.assertEqual([b["p95_ms"] for b in series],
                         [10.0, 0.0, 10.0])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn("| Second | Ops | Mean (ms) | Max (ms) | "
                      "Errors | p99 (ms) | p95 (ms) | "
                      "p50 (ms) |", text)
        self.assertIn("| 0 | 100 | 6.400 | 100.000 | 0 | "
                      "10.000 | 10.000 | 1.000 |", text)
        self.assertIn("| 1 | 0 | 0.000 | 0.000 | 0 | "
                      "0.000 | 0.000 | 0.000 |", text)
        self.assertIn("| 2 | 100 | 10.000 | 10.000 | 0 | "
                      "10.000 | 10.000 | 10.000 |", text)
        # Error-only seconds past the last successful op
        # (and an all-failure run) read p50 0.0/0.000, like
        # mean/max/p99/p95.
        dead = BenchmarkResult(
            name="dead", ops=2, elapsed_s=2.5, errors=2,
            error_times_s=[0.3, 2.2],
        )
        parsed = json.loads(render_json([dead], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["p50_ms"] for b in series],
                         [0.0, 0.0, 0.0])
        text = render_markdown([dead], _workload(), "kvbench")
        self.assertIn("| 2 | 0 | 0.000 | 0.000 | 1 | "
                      "0.000 | 0.000 | 0.000 |", text)

    def test_time_series_empty_without_times(self):
        # Results built without times (e.g. older callers) render no
        # time-series section and an empty series in JSON.
        parsed = json.loads(render_json([_result()], _workload(),
                                        "kvbench"))
        self.assertEqual(parsed["results"][0]["time_series"], [])
        text = render_markdown([_result()], _workload(), "kvbench")
        self.assertNotIn("## Latency over time", text)

    def test_csv_rows_from_time_series(self):
        result = BenchmarkResult(
            name="cinder", ops=3, elapsed_s=2.5, errors=0,
            latencies_ns=[1_000_000, 2_000_000, 4_000_000],
            times_s=[0.2, 0.9, 2.3],
        )
        rows = list(csv.DictReader(io.StringIO(render_csv([result]))))
        self.assertEqual(len(rows), 3)
        # Each row covers one second, so ops_per_sec is the ops in
        # that second; mean/max are the per-second latencies.
        self.assertEqual(rows[0]["backend"], "cinder")
        self.assertEqual(rows[0]["second"], "0")
        self.assertEqual(rows[0]["ops"], "2")
        self.assertEqual(rows[0]["ops_per_sec"], "2")
        self.assertEqual(rows[0]["mean_ms"], "1.500")
        self.assertEqual(rows[0]["max_ms"], "2.000")
        self.assertEqual(rows[0]["p99_ms"], "2.000")
        self.assertEqual(rows[0]["p95_ms"], "2.000")
        self.assertEqual(rows[0]["p50_ms"], "1.000")
        self.assertEqual(rows[0]["min_ms"], "1.000")
        # The empty second is kept: a stall shows up as a 0-op row.
        self.assertEqual(rows[1]["second"], "1")
        self.assertEqual(rows[1]["ops"], "0")
        self.assertEqual(rows[1]["ops_per_sec"], "0")
        self.assertEqual(rows[1]["mean_ms"], "0.000")
        self.assertEqual(rows[1]["p99_ms"], "0.000")
        self.assertEqual(rows[1]["p95_ms"], "0.000")
        self.assertEqual(rows[1]["p50_ms"], "0.000")
        self.assertEqual(rows[1]["min_ms"], "0.000")
        self.assertEqual(rows[2]["second"], "2")
        self.assertEqual(rows[2]["ops"], "1")

    def test_csv_header_and_multiple_backends(self):
        first = BenchmarkResult(
            name="cinder", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
        )
        second = BenchmarkResult(
            name="baseline (dict)", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[500_000], times_s=[0.1],
        )
        text = render_csv([first, second])
        self.assertTrue(text.startswith(
            "backend,second,ops,ops_per_sec,mean_ms,max_ms,"
            "errors,p99_ms,p95_ms,p50_ms,min_ms,spread_ms,stddev_ms,p90_ms,p75_ms,p25_ms,p10_ms,p5_ms,p1_ms,p99_9_ms,p99_99_ms,p99_999_ms,iqr_ms,mad_ms,geomean_ms,harmonic_ms,rms_ms,trimean_ms,midhinge_ms,midrange_ms\r\n"))
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual(len(rows), 2)
        # Built without error times (old data): n/a, not 0.
        self.assertEqual([r["errors"] for r in rows], ["n/a", "n/a"])
        self.assertEqual(rows[0]["backend"], "cinder")
        self.assertEqual(rows[1]["backend"], "baseline (dict)")
        self.assertEqual(rows[1]["mean_ms"], "0.500")

    def test_csv_header_only_without_times(self):
        # Results built without completion times have no series, so
        # the CSV is just the header — it still parses cleanly.
        rows = list(csv.DictReader(io.StringIO(render_csv([_result()]))))
        self.assertEqual(rows, [])

    def test_csv_per_op_columns(self):
        # A result with per-op completion times gains one column per
        # op that ran, carrying that op's ops in each second; the
        # per-op counts add up to the overall ops in every row.
        result = BenchmarkResult(
            name="cinder", ops=3, elapsed_s=2.5, errors=0,
            latencies_ns=[1_000_000, 2_000_000, 4_000_000],
            times_s=[0.2, 0.9, 2.3],
            times_by_op={"SET": [0.2, 2.3], "GET": [0.9]},
        )
        rows = list(csv.DictReader(io.StringIO(render_csv([result]))))
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0]["set_ops"], "1")
        self.assertEqual(rows[0]["get_ops"], "1")
        self.assertEqual(rows[1]["set_ops"], "0")
        self.assertEqual(rows[1]["get_ops"], "0")
        self.assertEqual(rows[2]["set_ops"], "1")
        self.assertEqual(rows[2]["get_ops"], "0")
        for row in rows:
            self.assertEqual(
                int(row["set_ops"]) + int(row["get_ops"]),
                int(row["ops"]))

    def test_csv_per_op_columns_union_across_backends(self):
        # The columns are the union of ops across results, in
        # SET/GET/INCR/DEL order; a backend built before per-op
        # completion times were kept reads n/a there, not a
        # fabricated 0.
        with_times = BenchmarkResult(
            name="cinder", ops=2, elapsed_s=1.0, errors=0,
            latencies_ns=[1_000_000, 1_000_000],
            times_s=[0.1, 0.2],
            times_by_op={"SET": [0.1], "GET": [0.2]},
        )
        without_times = BenchmarkResult(
            name="baseline (dict)", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[500_000], times_s=[0.1],
        )
        text = render_csv([with_times, without_times])
        self.assertTrue(text.startswith(
            "backend,second,ops,ops_per_sec,mean_ms,max_ms,"
            "set_ops,get_ops,errors,set_errors,get_errors,"
            "set_mean_ms,get_mean_ms,"
            "set_max_ms,get_max_ms,p99_ms,set_p99_ms,get_p99_ms,p95_ms,set_p95_ms,get_p95_ms,p50_ms,set_p50_ms,get_p50_ms,min_ms,set_min_ms,get_min_ms,spread_ms,set_spread_ms,get_spread_ms,stddev_ms,set_stddev_ms,get_stddev_ms,p90_ms,set_p90_ms,get_p90_ms,p75_ms,set_p75_ms,get_p75_ms,p25_ms,set_p25_ms,get_p25_ms,p10_ms,set_p10_ms,get_p10_ms,p5_ms,set_p5_ms,get_p5_ms,p1_ms,set_p1_ms,get_p1_ms,p99_9_ms,set_p99_9_ms,get_p99_9_ms,p99_99_ms,set_p99_99_ms,get_p99_99_ms,p99_999_ms,set_p99_999_ms,get_p99_999_ms,iqr_ms,set_iqr_ms,get_iqr_ms,mad_ms,set_mad_ms,get_mad_ms,geomean_ms,set_geomean_ms,get_geomean_ms,harmonic_ms,set_harmonic_ms,get_harmonic_ms,rms_ms,set_rms_ms,get_rms_ms,trimean_ms,set_trimean_ms,get_trimean_ms,midhinge_ms,set_midhinge_ms,get_midhinge_ms,midrange_ms,set_midrange_ms,get_midrange_ms\r\n"))
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1]["set_ops"], "n/a")
        self.assertEqual(rows[1]["get_ops"], "n/a")
        # Neither result kept per-op error times: n/a, not 0.
        self.assertEqual(rows[0]["set_errors"], "n/a")
        self.assertEqual(rows[1]["get_errors"], "n/a")

    def test_csv_errors_per_second(self):
        # Errors bucket by their completion second next to the
        # successful ops, including a stall second that was also
        # a failure second; the counts sum to the run total.
        result = BenchmarkResult(
            name="cinder", ops=6, elapsed_s=2.5, errors=3,
            latencies_ns=[1_000_000, 2_000_000, 4_000_000],
            times_s=[0.2, 0.9, 2.3],
            error_times_s=[0.5, 1.1, 1.8],
        )
        rows = list(csv.DictReader(io.StringIO(render_csv([result]))))
        self.assertEqual([r["errors"] for r in rows], ["1", "2", "0"])
        self.assertEqual(rows[1]["ops"], "0")  # stall + failures
        self.assertEqual(sum(int(r["errors"]) for r in rows), 3)

    def test_csv_errors_zero_when_recorded_none(self):
        # A recorded run with no failures reads a real 0, told
        # apart from old data's n/a.
        result = BenchmarkResult(
            name="cinder", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
        )
        rows = list(csv.DictReader(io.StringIO(render_csv([result]))))
        self.assertEqual(rows[0]["errors"], "0")

    def test_csv_errors_na_for_old_data_mixed_backends(self):
        # One backend recorded error times, the other predates
        # them: counts for the first, n/a for the second.
        recorded = BenchmarkResult(
            name="cinder", ops=2, elapsed_s=0.5, errors=1,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[0.2],
        )
        old = BenchmarkResult(
            name="baseline (dict)", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[500_000], times_s=[0.1],
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([recorded, old]))))
        self.assertEqual(rows[0]["errors"], "1")
        self.assertEqual(rows[1]["errors"], "n/a")

    def test_csv_errors_after_last_success_and_all_failure(self):
        # Errors past the last successful op extend the rows
        # instead of being dropped; a run where nothing succeeded
        # still shows its failure seconds.
        late = BenchmarkResult(
            name="cinder", ops=3, elapsed_s=3.5, errors=2,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[2.2, 2.9],
        )
        rows = list(csv.DictReader(io.StringIO(render_csv([late]))))
        self.assertEqual(
            [(r["second"], r["ops"], r["errors"]) for r in rows],
            [("0", "1", "0"), ("1", "0", "0"), ("2", "0", "2")])
        dead = BenchmarkResult(
            name="dead", ops=2, elapsed_s=1.5, errors=2,
            error_times_s=[0.3, 1.4],
        )
        rows = list(csv.DictReader(io.StringIO(render_csv([dead]))))
        self.assertEqual(
            [(r["second"], r["ops"], r["mean_ms"], r["errors"])
             for r in rows],
            [("0", "0", "0.000", "1"), ("1", "0", "0.000", "1")])

    def test_csv_errors_na_for_unusable_times(self):
        result = BenchmarkResult(
            name="cinder", ops=1, elapsed_s=0.5, errors=1,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=["soon"],
        )
        rows = list(csv.DictReader(io.StringIO(render_csv([result]))))
        self.assertEqual(rows[0]["errors"], "n/a")

    def test_csv_per_op_errors_per_second(self):
        # Per-op error columns follow the total: each op's
        # failures in the second, next to its op count, summing
        # to the row's errors.
        result = BenchmarkResult(
            name="cinder", ops=6, elapsed_s=2.5, errors=3,
            latencies_ns=[1_000_000, 2_000_000, 4_000_000],
            times_s=[0.2, 0.9, 2.3],
            times_by_op={"SET": [0.2, 2.3], "GET": [0.9]},
            error_times_s=[0.5, 1.1, 1.8],
            error_times_by_op={"SET": [0.5, 1.1], "GET": [1.8]},
        )
        text = render_csv([result])
        self.assertTrue(text.startswith(
            "backend,second,ops,ops_per_sec,mean_ms,max_ms,"
            "set_ops,get_ops,errors,set_errors,get_errors,"
            "set_mean_ms,get_mean_ms,"
            "set_max_ms,get_max_ms,p99_ms,set_p99_ms,get_p99_ms,p95_ms,set_p95_ms,get_p95_ms,p50_ms,set_p50_ms,get_p50_ms,min_ms,set_min_ms,get_min_ms,spread_ms,set_spread_ms,get_spread_ms,stddev_ms,set_stddev_ms,get_stddev_ms,p90_ms,set_p90_ms,get_p90_ms,p75_ms,set_p75_ms,get_p75_ms,p25_ms,set_p25_ms,get_p25_ms,p10_ms,set_p10_ms,get_p10_ms,p5_ms,set_p5_ms,get_p5_ms,p1_ms,set_p1_ms,get_p1_ms,p99_9_ms,set_p99_9_ms,get_p99_9_ms,p99_99_ms,set_p99_99_ms,get_p99_99_ms,p99_999_ms,set_p99_999_ms,get_p99_999_ms,iqr_ms,set_iqr_ms,get_iqr_ms,mad_ms,set_mad_ms,get_mad_ms,geomean_ms,set_geomean_ms,get_geomean_ms,harmonic_ms,set_harmonic_ms,get_harmonic_ms,rms_ms,set_rms_ms,get_rms_ms,trimean_ms,set_trimean_ms,get_trimean_ms,midhinge_ms,set_midhinge_ms,get_midhinge_ms,midrange_ms,set_midrange_ms,get_midrange_ms\r\n"))
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual([r["set_errors"] for r in rows],
                         ["1", "1", "0"])
        self.assertEqual([r["get_errors"] for r in rows],
                         ["0", "1", "0"])
        for row in rows:
            self.assertEqual(
                int(row["set_errors"]) + int(row["get_errors"]),
                int(row["errors"]))

    def test_csv_per_op_errors_zero_na_and_all_failure(self):
        # Recorded clean reads 0 per op; a backend built before
        # per-op error times reads n/a; an op that only ever
        # failed still gets its column.
        clean = BenchmarkResult(
            name="cinder", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            times_by_op={"SET": [0.1]},
            error_times_s=[], error_times_by_op={},
        )
        old = BenchmarkResult(
            name="baseline (dict)", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[500_000], times_s=[0.1],
            times_by_op={"SET": [0.1]},
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([clean, old]))))
        self.assertEqual(rows[0]["set_errors"], "0")
        self.assertEqual(rows[1]["set_errors"], "n/a")
        dead = BenchmarkResult(
            name="dead", ops=2, elapsed_s=1.5, errors=2,
            error_times_s=[0.3, 1.4],
            error_times_by_op={"SET": [0.3, 1.4]},
        )
        rows = list(csv.DictReader(io.StringIO(render_csv([dead]))))
        self.assertEqual(
            [(r["second"], r["errors"], r["set_errors"])
             for r in rows],
            [("0", "1", "1"), ("1", "1", "1")])

    def test_csv_per_client_errors_per_second(self):
        # Per-client error columns follow the per-op ones: each
        # client's failures in the second, summing to the row's
        # errors.
        result = BenchmarkResult(
            name="cinder", ops=6, elapsed_s=2.5, errors=3,
            latencies_ns=[1_000_000, 2_000_000, 4_000_000],
            times_s=[0.2, 0.9, 2.3],
            times_by_op={"SET": [0.2, 2.3], "GET": [0.9]},
            latencies_by_client={0: [1_000_000, 4_000_000],
                                 1: [2_000_000]},
            error_times_s=[0.5, 1.1, 1.8],
            error_times_by_op={"SET": [0.5, 1.1], "GET": [1.8]},
            error_times_by_client={0: [0.5, 1.1], 1: [1.8]},
        )
        text = render_csv([result])
        self.assertTrue(text.startswith(
            "backend,second,ops,ops_per_sec,mean_ms,max_ms,"
            "set_ops,get_ops,errors,set_errors,get_errors,"
            "client_0_errors,client_1_errors,"
            "client_0_ops,client_1_ops,"
            "set_mean_ms,get_mean_ms,"
            "client_0_mean_ms,client_1_mean_ms,"
            "set_max_ms,get_max_ms,"
            "client_0_max_ms,client_1_max_ms,p99_ms,set_p99_ms,get_p99_ms,client_0_p99_ms,client_1_p99_ms,p95_ms,set_p95_ms,get_p95_ms,client_0_p95_ms,client_1_p95_ms,p50_ms,set_p50_ms,get_p50_ms,client_0_p50_ms,client_1_p50_ms,min_ms,set_min_ms,get_min_ms,client_0_min_ms,client_1_min_ms,spread_ms,set_spread_ms,get_spread_ms,client_0_spread_ms,client_1_spread_ms,stddev_ms,set_stddev_ms,get_stddev_ms,client_0_stddev_ms,client_1_stddev_ms,p90_ms,set_p90_ms,get_p90_ms,client_0_p90_ms,client_1_p90_ms,p75_ms,set_p75_ms,get_p75_ms,client_0_p75_ms,client_1_p75_ms,p25_ms,set_p25_ms,get_p25_ms,client_0_p25_ms,client_1_p25_ms,p10_ms,set_p10_ms,get_p10_ms,client_0_p10_ms,client_1_p10_ms,p5_ms,set_p5_ms,get_p5_ms,client_0_p5_ms,client_1_p5_ms,p1_ms,set_p1_ms,get_p1_ms,client_0_p1_ms,client_1_p1_ms,p99_9_ms,set_p99_9_ms,get_p99_9_ms,client_0_p99_9_ms,client_1_p99_9_ms,p99_99_ms,set_p99_99_ms,get_p99_99_ms,client_0_p99_99_ms,client_1_p99_99_ms,p99_999_ms,set_p99_999_ms,get_p99_999_ms,client_0_p99_999_ms,client_1_p99_999_ms,iqr_ms,set_iqr_ms,get_iqr_ms,client_0_iqr_ms,client_1_iqr_ms,mad_ms,set_mad_ms,get_mad_ms,client_0_mad_ms,client_1_mad_ms,geomean_ms,set_geomean_ms,get_geomean_ms,client_0_geomean_ms,client_1_geomean_ms,harmonic_ms,set_harmonic_ms,get_harmonic_ms,client_0_harmonic_ms,client_1_harmonic_ms,rms_ms,set_rms_ms,get_rms_ms,client_0_rms_ms,client_1_rms_ms,trimean_ms,set_trimean_ms,get_trimean_ms,client_0_trimean_ms,client_1_trimean_ms,midhinge_ms,set_midhinge_ms,get_midhinge_ms,client_0_midhinge_ms,client_1_midhinge_ms,midrange_ms,set_midrange_ms,get_midrange_ms,client_0_midrange_ms,client_1_midrange_ms\r\n"))
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual([r["client_0_errors"] for r in rows],
                         ["1", "1", "0"])
        self.assertEqual([r["client_1_errors"] for r in rows],
                         ["0", "1", "0"])
        for row in rows:
            self.assertEqual(
                int(row["client_0_errors"])
                + int(row["client_1_errors"]),
                int(row["errors"]))

    def test_csv_per_client_errors_zero_na_and_all_failure(self):
        # Recorded clean reads 0 per client; a backend built
        # before per-client error times reads n/a; a client
        # that only ever failed still gets its column.
        clean = BenchmarkResult(
            name="cinder", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            latencies_by_client={0: [1_000_000], 1: []},
            error_times_s=[], error_times_by_client={0: [], 1: []},
        )
        old = BenchmarkResult(
            name="baseline (dict)", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[500_000], times_s=[0.1],
            latencies_by_client={0: [500_000]},
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([clean, old]))))
        self.assertEqual(rows[0]["client_0_errors"], "0")
        self.assertEqual(rows[0]["client_1_errors"], "0")
        self.assertEqual(rows[1]["client_0_errors"], "n/a")
        self.assertEqual(rows[1]["client_1_errors"], "n/a")
        dead = BenchmarkResult(
            name="dead", ops=2, elapsed_s=1.5, errors=2,
            error_times_s=[0.3, 1.4],
            error_times_by_client={0: [0.3], 1: [1.4]},
        )
        rows = list(csv.DictReader(io.StringIO(render_csv([dead]))))
        self.assertEqual(
            [(r["second"], r["errors"], r["client_0_errors"],
              r["client_1_errors"]) for r in rows],
            [("0", "1", "1", "0"), ("1", "1", "0", "1")])

    def test_csv_per_client_ops_per_second(self):
        # Per-client op columns follow the per-client error
        # ones: each client's successful ops in the second,
        # summing to the row's ops.
        result = BenchmarkResult(
            name="cinder", ops=6, elapsed_s=2.5, errors=3,
            latencies_ns=[1_000_000, 2_000_000, 4_000_000],
            times_s=[0.2, 0.9, 2.3],
            times_by_op={"SET": [0.2, 2.3], "GET": [0.9]},
            latencies_by_client={0: [1_000_000, 4_000_000],
                                 1: [2_000_000]},
            times_by_client={0: [0.2, 2.3], 1: [0.9]},
            error_times_s=[0.5, 1.1, 1.8],
            error_times_by_op={"SET": [0.5, 1.1], "GET": [1.8]},
            error_times_by_client={0: [0.5, 1.1], 1: [1.8]},
        )
        text = render_csv([result])
        self.assertTrue(text.startswith(
            "backend,second,ops,ops_per_sec,mean_ms,max_ms,"
            "set_ops,get_ops,errors,set_errors,get_errors,"
            "client_0_errors,client_1_errors,"
            "client_0_ops,client_1_ops,"
            "set_mean_ms,get_mean_ms,"
            "client_0_mean_ms,client_1_mean_ms,"
            "set_max_ms,get_max_ms,"
            "client_0_max_ms,client_1_max_ms,p99_ms,set_p99_ms,get_p99_ms,client_0_p99_ms,client_1_p99_ms,p95_ms,set_p95_ms,get_p95_ms,client_0_p95_ms,client_1_p95_ms,p50_ms,set_p50_ms,get_p50_ms,client_0_p50_ms,client_1_p50_ms,min_ms,set_min_ms,get_min_ms,client_0_min_ms,client_1_min_ms,spread_ms,set_spread_ms,get_spread_ms,client_0_spread_ms,client_1_spread_ms,stddev_ms,set_stddev_ms,get_stddev_ms,client_0_stddev_ms,client_1_stddev_ms,p90_ms,set_p90_ms,get_p90_ms,client_0_p90_ms,client_1_p90_ms,p75_ms,set_p75_ms,get_p75_ms,client_0_p75_ms,client_1_p75_ms,p25_ms,set_p25_ms,get_p25_ms,client_0_p25_ms,client_1_p25_ms,p10_ms,set_p10_ms,get_p10_ms,client_0_p10_ms,client_1_p10_ms,p5_ms,set_p5_ms,get_p5_ms,client_0_p5_ms,client_1_p5_ms,p1_ms,set_p1_ms,get_p1_ms,client_0_p1_ms,client_1_p1_ms,p99_9_ms,set_p99_9_ms,get_p99_9_ms,client_0_p99_9_ms,client_1_p99_9_ms,p99_99_ms,set_p99_99_ms,get_p99_99_ms,client_0_p99_99_ms,client_1_p99_99_ms,p99_999_ms,set_p99_999_ms,get_p99_999_ms,client_0_p99_999_ms,client_1_p99_999_ms,iqr_ms,set_iqr_ms,get_iqr_ms,client_0_iqr_ms,client_1_iqr_ms,mad_ms,set_mad_ms,get_mad_ms,client_0_mad_ms,client_1_mad_ms,geomean_ms,set_geomean_ms,get_geomean_ms,client_0_geomean_ms,client_1_geomean_ms,harmonic_ms,set_harmonic_ms,get_harmonic_ms,client_0_harmonic_ms,client_1_harmonic_ms,rms_ms,set_rms_ms,get_rms_ms,client_0_rms_ms,client_1_rms_ms,trimean_ms,set_trimean_ms,get_trimean_ms,client_0_trimean_ms,client_1_trimean_ms,midhinge_ms,set_midhinge_ms,get_midhinge_ms,client_0_midhinge_ms,client_1_midhinge_ms,midrange_ms,set_midrange_ms,get_midrange_ms,client_0_midrange_ms,client_1_midrange_ms\r\n"))
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual([r["client_0_ops"] for r in rows],
                         ["1", "0", "1"])
        self.assertEqual([r["client_1_ops"] for r in rows],
                         ["1", "0", "0"])
        for row in rows:
            self.assertEqual(
                int(row["client_0_ops"])
                + int(row["client_1_ops"]),
                int(row["ops"]))

    def test_csv_per_client_ops_zero_na_and_all_failure(self):
        # Recorded reads each client's real count (0 for one
        # that completed nothing); a backend built before
        # per-client completion times reads n/a; a client that
        # only ever failed still gets its column, reading 0.
        clean = BenchmarkResult(
            name="cinder", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            latencies_by_client={0: [1_000_000], 1: []},
            times_by_client={0: [0.1], 1: []},
            error_times_s=[], error_times_by_client={0: [], 1: []},
        )
        old = BenchmarkResult(
            name="baseline (dict)", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[500_000], times_s=[0.1],
            latencies_by_client={0: [500_000]},
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([clean, old]))))
        self.assertEqual(rows[0]["client_0_ops"], "1")
        self.assertEqual(rows[0]["client_1_ops"], "0")
        self.assertEqual(rows[1]["client_0_ops"], "n/a")
        self.assertEqual(rows[1]["client_1_ops"], "n/a")
        dead = BenchmarkResult(
            name="dead", ops=2, elapsed_s=1.5, errors=2,
            times_by_client={0: [], 1: []},
            error_times_s=[0.3, 1.4],
            error_times_by_client={0: [0.3], 1: [1.4]},
        )
        rows = list(csv.DictReader(io.StringIO(render_csv([dead]))))
        self.assertEqual(
            [(r["second"], r["ops"], r["client_0_ops"],
              r["client_1_ops"]) for r in rows],
            [("0", "0", "0", "0"), ("1", "0", "0", "0")])

    def test_csv_per_op_ops_zero_na_and_all_failure(self):
        # Recorded reads each op's real count (0 for one that
        # completed nothing); a backend built before per-op
        # completion times reads n/a; an op that only ever
        # failed still gets its set_ops column, reading 0.
        clean = BenchmarkResult(
            name="cinder", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            times_by_op={"SET": [0.1], "GET": []},
            error_times_s=[], error_times_by_op={},
        )
        old = BenchmarkResult(
            name="baseline (dict)", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[500_000], times_s=[0.1],
            error_times_by_op={"SET": [0.1]},
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([clean, old]))))
        self.assertEqual(rows[0]["set_ops"], "1")
        self.assertEqual(rows[0]["get_ops"], "0")
        self.assertEqual(rows[1]["set_ops"], "n/a")
        self.assertEqual(rows[1]["get_ops"], "n/a")
        dead = BenchmarkResult(
            name="dead", ops=2, elapsed_s=1.5, errors=2,
            times_by_op={},
            error_times_s=[0.3, 1.4],
            error_times_by_op={"SET": [0.3, 1.4]},
        )
        text = render_csv([dead])
        self.assertTrue(text.startswith(
            "backend,second,ops,ops_per_sec,mean_ms,max_ms,"
            "set_ops,errors,set_errors,set_mean_ms,"
            "set_max_ms,p99_ms,set_p99_ms,p95_ms,set_p95_ms,p50_ms,set_p50_ms,min_ms,set_min_ms,spread_ms,set_spread_ms,stddev_ms,set_stddev_ms,p90_ms,set_p90_ms,p75_ms,set_p75_ms,p25_ms,set_p25_ms,p10_ms,set_p10_ms,p5_ms,set_p5_ms,p1_ms,set_p1_ms,p99_9_ms,set_p99_9_ms,p99_99_ms,set_p99_99_ms,p99_999_ms,set_p99_999_ms,iqr_ms,set_iqr_ms,mad_ms,set_mad_ms,geomean_ms,set_geomean_ms,harmonic_ms,set_harmonic_ms,rms_ms,set_rms_ms,trimean_ms,set_trimean_ms,midhinge_ms,set_midhinge_ms,midrange_ms,set_midrange_ms\r\n"))
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual(
            [(r["second"], r["ops"], r["set_ops"],
              r["set_errors"]) for r in rows],
            [("0", "0", "0", "1"), ("1", "0", "0", "1")])

    def test_csv_per_op_mean_per_second(self):
        # The set_mean_ms-style columns carry each op's mean
        # latency in the second, after the client columns so
        # existing positions do not move: weighting by the
        # *_ops counts reproduces mean_ms, an op that completed
        # nothing reads n/a (not 0.000), and a backend built
        # before per-op times — or with latencies that do not
        # line up with them — reads n/a there.
        result = BenchmarkResult(
            name="cinder", ops=3, elapsed_s=2.5, errors=0,
            latencies_ns=[1_000_000, 3_000_000, 4_000_000],
            times_s=[0.2, 0.9, 2.3],
            times_by_op={"SET": [0.2, 2.3], "GET": [0.9]},
            latencies_by_op={"SET": [1_000_000, 4_000_000],
                             "GET": [3_000_000]},
            error_times_s=[], error_times_by_op={},
        )
        old = BenchmarkResult(
            name="baseline (dict)", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[500_000], times_s=[0.1],
            error_times_by_op={"SET": [0.1]},
        )
        misaligned = BenchmarkResult(
            name="misaligned", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[500_000], times_s=[0.1],
            times_by_op={"SET": [0.1, 0.2]},
            latencies_by_op={"SET": [500_000]},
        )
        text = render_csv([result, old, misaligned])
        self.assertTrue(text.startswith(
            "backend,second,ops,ops_per_sec,mean_ms,max_ms,"
            "set_ops,get_ops,errors,set_errors,get_errors,"
            "set_mean_ms,get_mean_ms,"
            "set_max_ms,get_max_ms,p99_ms,set_p99_ms,get_p99_ms,p95_ms,set_p95_ms,get_p95_ms,p50_ms,set_p50_ms,get_p50_ms,min_ms,set_min_ms,get_min_ms,spread_ms,set_spread_ms,get_spread_ms,stddev_ms,set_stddev_ms,get_stddev_ms,p90_ms,set_p90_ms,get_p90_ms,p75_ms,set_p75_ms,get_p75_ms,p25_ms,set_p25_ms,get_p25_ms,p10_ms,set_p10_ms,get_p10_ms,p5_ms,set_p5_ms,get_p5_ms,p1_ms,set_p1_ms,get_p1_ms,p99_9_ms,set_p99_9_ms,get_p99_9_ms,p99_99_ms,set_p99_99_ms,get_p99_99_ms,p99_999_ms,set_p99_999_ms,get_p99_999_ms,iqr_ms,set_iqr_ms,get_iqr_ms,mad_ms,set_mad_ms,get_mad_ms,geomean_ms,set_geomean_ms,get_geomean_ms,harmonic_ms,set_harmonic_ms,get_harmonic_ms,rms_ms,set_rms_ms,get_rms_ms,trimean_ms,set_trimean_ms,get_trimean_ms,midhinge_ms,set_midhinge_ms,get_midhinge_ms,midrange_ms,set_midrange_ms,get_midrange_ms\r\n"))
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual(
            [(r["set_mean_ms"], r["get_mean_ms"])
             for r in rows[:3]],
            [("1.000", "3.000"), ("n/a", "n/a"),
             ("4.000", "n/a")])
        for row in rows[:3]:
            if int(row["ops"]):
                weighted = sum(
                    float(row[f"{op}_mean_ms"])
                    * int(row[f"{op}_ops"])
                    for op in ("set", "get")
                    if int(row[f"{op}_ops"]))
                self.assertAlmostEqual(
                    weighted / int(row["ops"]),
                    float(row["mean_ms"]))
        self.assertEqual(
            [(r["set_mean_ms"], r["get_mean_ms"])
             for r in rows[3:]],
            [("n/a", "n/a"), ("n/a", "n/a")])


    def test_csv_per_client_mean_per_second(self):
        # The client_*_mean_ms columns carry each client's
        # mean latency in the second, after the per-op mean
        # columns so existing positions do not move: weighting
        # by the client_*_ops counts reproduces mean_ms, a
        # client that completed nothing reads n/a (not 0.000),
        # and a backend built before per-client times — or
        # with latencies that do not line up with them — reads
        # n/a there.
        result = BenchmarkResult(
            name="cinder", ops=3, elapsed_s=2.5, errors=0,
            latencies_ns=[1_000_000, 3_000_000, 4_000_000],
            times_s=[0.2, 0.9, 2.3],
            times_by_op={"SET": [0.2, 2.3], "GET": [0.9]},
            latencies_by_op={"SET": [1_000_000, 4_000_000],
                             "GET": [3_000_000]},
            times_by_client={0: [0.2, 2.3], 1: [0.9]},
            latencies_by_client={0: [1_000_000, 4_000_000],
                                 1: [3_000_000]},
            error_times_s=[], error_times_by_op={},
            error_times_by_client={0: [], 1: []},
        )
        old = BenchmarkResult(
            name="baseline (dict)", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[500_000], times_s=[0.1],
            latencies_by_client={0: [500_000]},
            error_times_by_client={0: [0.1]},
        )
        misaligned = BenchmarkResult(
            name="misaligned", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[500_000], times_s=[0.1],
            times_by_client={0: [0.1, 0.2]},
            latencies_by_client={0: [500_000]},
        )
        text = render_csv([result, old, misaligned])
        self.assertTrue(text.startswith(
            "backend,second,ops,ops_per_sec,mean_ms,max_ms,"
            "set_ops,get_ops,errors,set_errors,get_errors,"
            "client_0_errors,client_1_errors,"
            "client_0_ops,client_1_ops,"
            "set_mean_ms,get_mean_ms,"
            "client_0_mean_ms,client_1_mean_ms,"
            "set_max_ms,get_max_ms,"
            "client_0_max_ms,client_1_max_ms,p99_ms,set_p99_ms,get_p99_ms,client_0_p99_ms,client_1_p99_ms,p95_ms,set_p95_ms,get_p95_ms,client_0_p95_ms,client_1_p95_ms,p50_ms,set_p50_ms,get_p50_ms,client_0_p50_ms,client_1_p50_ms,min_ms,set_min_ms,get_min_ms,client_0_min_ms,client_1_min_ms,spread_ms,set_spread_ms,get_spread_ms,client_0_spread_ms,client_1_spread_ms,stddev_ms,set_stddev_ms,get_stddev_ms,client_0_stddev_ms,client_1_stddev_ms,p90_ms,set_p90_ms,get_p90_ms,client_0_p90_ms,client_1_p90_ms,p75_ms,set_p75_ms,get_p75_ms,client_0_p75_ms,client_1_p75_ms,p25_ms,set_p25_ms,get_p25_ms,client_0_p25_ms,client_1_p25_ms,p10_ms,set_p10_ms,get_p10_ms,client_0_p10_ms,client_1_p10_ms,p5_ms,set_p5_ms,get_p5_ms,client_0_p5_ms,client_1_p5_ms,p1_ms,set_p1_ms,get_p1_ms,client_0_p1_ms,client_1_p1_ms,p99_9_ms,set_p99_9_ms,get_p99_9_ms,client_0_p99_9_ms,client_1_p99_9_ms,p99_99_ms,set_p99_99_ms,get_p99_99_ms,client_0_p99_99_ms,client_1_p99_99_ms,p99_999_ms,set_p99_999_ms,get_p99_999_ms,client_0_p99_999_ms,client_1_p99_999_ms,iqr_ms,set_iqr_ms,get_iqr_ms,client_0_iqr_ms,client_1_iqr_ms,mad_ms,set_mad_ms,get_mad_ms,client_0_mad_ms,client_1_mad_ms,geomean_ms,set_geomean_ms,get_geomean_ms,client_0_geomean_ms,client_1_geomean_ms,harmonic_ms,set_harmonic_ms,get_harmonic_ms,client_0_harmonic_ms,client_1_harmonic_ms,rms_ms,set_rms_ms,get_rms_ms,client_0_rms_ms,client_1_rms_ms,trimean_ms,set_trimean_ms,get_trimean_ms,client_0_trimean_ms,client_1_trimean_ms,midhinge_ms,set_midhinge_ms,get_midhinge_ms,client_0_midhinge_ms,client_1_midhinge_ms,midrange_ms,set_midrange_ms,get_midrange_ms,client_0_midrange_ms,client_1_midrange_ms\r\n"))
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual(
            [(r["client_0_mean_ms"], r["client_1_mean_ms"])
             for r in rows[:3]],
            [("1.000", "3.000"), ("n/a", "n/a"),
             ("4.000", "n/a")])
        for row in rows[:3]:
            if int(row["ops"]):
                weighted = sum(
                    float(row[f"client_{c}_mean_ms"])
                    * int(row[f"client_{c}_ops"])
                    for c in (0, 1)
                    if int(row[f"client_{c}_ops"]))
                self.assertAlmostEqual(
                    weighted / int(row["ops"]),
                    float(row["mean_ms"]))
        self.assertEqual(
            [(r["client_0_mean_ms"], r["client_1_mean_ms"])
             for r in rows[3:]],
            [("n/a", "n/a"), ("n/a", "n/a")])

    def test_csv_per_op_max_per_second(self):
        # The set_max_ms-style columns carry each op's max
        # latency in the second, after the client mean columns
        # so existing positions do not move: the largest
        # per-op max reproduces max_ms, an op that completed
        # nothing reads n/a (not 0.000), and a backend built
        # before per-op times — or with latencies that do not
        # line up with them — reads n/a there.
        result = BenchmarkResult(
            name="cinder", ops=4, elapsed_s=2.5, errors=0,
            latencies_ns=[1_000_000, 5_000_000, 3_000_000,
                          4_000_000],
            times_s=[0.2, 0.4, 0.9, 2.3],
            times_by_op={"SET": [0.2, 0.4, 2.3], "GET": [0.9]},
            latencies_by_op={"SET": [1_000_000, 5_000_000,
                                     4_000_000],
                             "GET": [3_000_000]},
            times_by_client={0: [0.2, 0.4, 2.3], 1: [0.9]},
            latencies_by_client={0: [1_000_000, 5_000_000,
                                     4_000_000],
                                 1: [3_000_000]},
            error_times_s=[], error_times_by_op={},
            error_times_by_client={0: [], 1: []},
        )
        old = BenchmarkResult(
            name="baseline (dict)", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[500_000], times_s=[0.1],
            error_times_by_op={"SET": [0.1]},
        )
        misaligned = BenchmarkResult(
            name="misaligned", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[500_000], times_s=[0.1],
            times_by_op={"SET": [0.1, 0.2]},
            latencies_by_op={"SET": [500_000]},
        )
        text = render_csv([result, old, misaligned])
        self.assertTrue(text.startswith(
            "backend,second,ops,ops_per_sec,mean_ms,max_ms,"
            "set_ops,get_ops,errors,set_errors,get_errors,"
            "client_0_errors,client_1_errors,"
            "client_0_ops,client_1_ops,"
            "set_mean_ms,get_mean_ms,"
            "client_0_mean_ms,client_1_mean_ms,"
            "set_max_ms,get_max_ms,"
            "client_0_max_ms,client_1_max_ms,p99_ms,set_p99_ms,get_p99_ms,client_0_p99_ms,client_1_p99_ms,p95_ms,set_p95_ms,get_p95_ms,client_0_p95_ms,client_1_p95_ms,p50_ms,set_p50_ms,get_p50_ms,client_0_p50_ms,client_1_p50_ms,min_ms,set_min_ms,get_min_ms,client_0_min_ms,client_1_min_ms,spread_ms,set_spread_ms,get_spread_ms,client_0_spread_ms,client_1_spread_ms,stddev_ms,set_stddev_ms,get_stddev_ms,client_0_stddev_ms,client_1_stddev_ms,p90_ms,set_p90_ms,get_p90_ms,client_0_p90_ms,client_1_p90_ms,p75_ms,set_p75_ms,get_p75_ms,client_0_p75_ms,client_1_p75_ms,p25_ms,set_p25_ms,get_p25_ms,client_0_p25_ms,client_1_p25_ms,p10_ms,set_p10_ms,get_p10_ms,client_0_p10_ms,client_1_p10_ms,p5_ms,set_p5_ms,get_p5_ms,client_0_p5_ms,client_1_p5_ms,p1_ms,set_p1_ms,get_p1_ms,client_0_p1_ms,client_1_p1_ms,p99_9_ms,set_p99_9_ms,get_p99_9_ms,client_0_p99_9_ms,client_1_p99_9_ms,p99_99_ms,set_p99_99_ms,get_p99_99_ms,client_0_p99_99_ms,client_1_p99_99_ms,p99_999_ms,set_p99_999_ms,get_p99_999_ms,client_0_p99_999_ms,client_1_p99_999_ms,iqr_ms,set_iqr_ms,get_iqr_ms,client_0_iqr_ms,client_1_iqr_ms,mad_ms,set_mad_ms,get_mad_ms,client_0_mad_ms,client_1_mad_ms,geomean_ms,set_geomean_ms,get_geomean_ms,client_0_geomean_ms,client_1_geomean_ms,harmonic_ms,set_harmonic_ms,get_harmonic_ms,client_0_harmonic_ms,client_1_harmonic_ms,rms_ms,set_rms_ms,get_rms_ms,client_0_rms_ms,client_1_rms_ms,trimean_ms,set_trimean_ms,get_trimean_ms,client_0_trimean_ms,client_1_trimean_ms,midhinge_ms,set_midhinge_ms,get_midhinge_ms,client_0_midhinge_ms,client_1_midhinge_ms,midrange_ms,set_midrange_ms,get_midrange_ms,client_0_midrange_ms,client_1_midrange_ms\r\n"))
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual(
            [(r["set_max_ms"], r["get_max_ms"])
             for r in rows[:3]],
            [("5.000", "3.000"), ("n/a", "n/a"),
             ("4.000", "n/a")])
        for row in rows[:3]:
            if int(row["ops"]):
                self.assertAlmostEqual(
                    max(float(row[f"{op}_max_ms"])
                        for op in ("set", "get")
                        if int(row[f"{op}_ops"])),
                    float(row["max_ms"]))
        self.assertEqual(
            [(r["set_max_ms"], r["get_max_ms"])
             for r in rows[3:]],
            [("n/a", "n/a"), ("n/a", "n/a")])
        # An op that failed every attempt reads n/a in its
        # failure seconds, not 0.000.
        dead = BenchmarkResult(
            name="dead", ops=2, elapsed_s=1.5, errors=2,
            times_by_op={},
            error_times_s=[0.3, 1.4],
            error_times_by_op={"SET": [0.3, 1.4]},
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([dead]))))
        self.assertEqual([r["set_max_ms"] for r in rows],
                         ["n/a", "n/a"])

    def test_csv_per_client_max_per_second(self):
        # The client_*_max_ms columns carry each client's max
        # latency in the second, after the per-op max columns
        # so existing positions do not move: the largest
        # per-client max reproduces max_ms, a client that
        # completed nothing reads n/a (not 0.000), and a
        # backend built before per-client times — or with
        # latencies that do not line up with them — reads n/a
        # there.
        result = BenchmarkResult(
            name="cinder", ops=4, elapsed_s=2.5, errors=0,
            latencies_ns=[1_000_000, 5_000_000, 3_000_000,
                          4_000_000],
            times_s=[0.2, 0.4, 0.9, 2.3],
            times_by_op={"SET": [0.2, 0.4, 2.3], "GET": [0.9]},
            latencies_by_op={"SET": [1_000_000, 5_000_000,
                                     4_000_000],
                             "GET": [3_000_000]},
            times_by_client={0: [0.2, 0.4, 2.3], 1: [0.9]},
            latencies_by_client={0: [1_000_000, 5_000_000,
                                     4_000_000],
                                 1: [3_000_000]},
            error_times_s=[], error_times_by_op={},
            error_times_by_client={0: [], 1: []},
        )
        old = BenchmarkResult(
            name="baseline (dict)", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[500_000], times_s=[0.1],
            latencies_by_client={0: [500_000]},
            error_times_by_client={0: [0.1]},
        )
        misaligned = BenchmarkResult(
            name="misaligned", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[500_000], times_s=[0.1],
            times_by_client={0: [0.1, 0.2]},
            latencies_by_client={0: [500_000]},
        )
        text = render_csv([result, old, misaligned])
        self.assertTrue(text.startswith(
            "backend,second,ops,ops_per_sec,mean_ms,max_ms,"
            "set_ops,get_ops,errors,set_errors,get_errors,"
            "client_0_errors,client_1_errors,"
            "client_0_ops,client_1_ops,"
            "set_mean_ms,get_mean_ms,"
            "client_0_mean_ms,client_1_mean_ms,"
            "set_max_ms,get_max_ms,"
            "client_0_max_ms,client_1_max_ms,p99_ms,set_p99_ms,get_p99_ms,client_0_p99_ms,client_1_p99_ms,p95_ms,set_p95_ms,get_p95_ms,client_0_p95_ms,client_1_p95_ms,p50_ms,set_p50_ms,get_p50_ms,client_0_p50_ms,client_1_p50_ms,min_ms,set_min_ms,get_min_ms,client_0_min_ms,client_1_min_ms,spread_ms,set_spread_ms,get_spread_ms,client_0_spread_ms,client_1_spread_ms,stddev_ms,set_stddev_ms,get_stddev_ms,client_0_stddev_ms,client_1_stddev_ms,p90_ms,set_p90_ms,get_p90_ms,client_0_p90_ms,client_1_p90_ms,p75_ms,set_p75_ms,get_p75_ms,client_0_p75_ms,client_1_p75_ms,p25_ms,set_p25_ms,get_p25_ms,client_0_p25_ms,client_1_p25_ms,p10_ms,set_p10_ms,get_p10_ms,client_0_p10_ms,client_1_p10_ms,p5_ms,set_p5_ms,get_p5_ms,client_0_p5_ms,client_1_p5_ms,p1_ms,set_p1_ms,get_p1_ms,client_0_p1_ms,client_1_p1_ms,p99_9_ms,set_p99_9_ms,get_p99_9_ms,client_0_p99_9_ms,client_1_p99_9_ms,p99_99_ms,set_p99_99_ms,get_p99_99_ms,client_0_p99_99_ms,client_1_p99_99_ms,p99_999_ms,set_p99_999_ms,get_p99_999_ms,client_0_p99_999_ms,client_1_p99_999_ms,iqr_ms,set_iqr_ms,get_iqr_ms,client_0_iqr_ms,client_1_iqr_ms,mad_ms,set_mad_ms,get_mad_ms,client_0_mad_ms,client_1_mad_ms,geomean_ms,set_geomean_ms,get_geomean_ms,client_0_geomean_ms,client_1_geomean_ms,harmonic_ms,set_harmonic_ms,get_harmonic_ms,client_0_harmonic_ms,client_1_harmonic_ms,rms_ms,set_rms_ms,get_rms_ms,client_0_rms_ms,client_1_rms_ms,trimean_ms,set_trimean_ms,get_trimean_ms,client_0_trimean_ms,client_1_trimean_ms,midhinge_ms,set_midhinge_ms,get_midhinge_ms,client_0_midhinge_ms,client_1_midhinge_ms,midrange_ms,set_midrange_ms,get_midrange_ms,client_0_midrange_ms,client_1_midrange_ms\r\n"))
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual(
            [(r["client_0_max_ms"], r["client_1_max_ms"])
             for r in rows[:3]],
            [("5.000", "3.000"), ("n/a", "n/a"),
             ("4.000", "n/a")])
        for row in rows[:3]:
            if int(row["ops"]):
                self.assertAlmostEqual(
                    max(float(row[f"client_{c}_max_ms"])
                        for c in (0, 1)
                        if int(row[f"client_{c}_ops"])),
                    float(row["max_ms"]))
        self.assertEqual(
            [(r["client_0_max_ms"], r["client_1_max_ms"])
             for r in rows[3:]],
            [("n/a", "n/a"), ("n/a", "n/a")])
        # A client that failed every attempt reads n/a in its
        # failure seconds, not 0.000.
        dead = BenchmarkResult(
            name="dead", ops=2, elapsed_s=1.5, errors=2,
            times_by_client={},
            error_times_s=[0.3, 1.4],
            error_times_by_client={0: [0.3, 1.4]},
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([dead]))))
        self.assertEqual([r["client_0_max_ms"] for r in rows],
                         ["n/a", "n/a"])

    def test_csv_per_op_p99_per_second(self):
        # The set_p99_ms-style columns are appended after
        # p99_ms, so existing positions do not move: second
        # 0 SET p99 1.000 (one 100 ms outlier among 99 at
        # 1 ms) against GET p99 10.000 (broadly slow), the
        # stall second n/a for both, second 2 only SET.
        result = BenchmarkResult(
            name="cinder", ops=201, elapsed_s=2.5, errors=0,
            latencies_ns=([1_000_000] * 99 + [100_000_000]
                          + [10_000_000] * 100 + [4_000_000]),
            times_s=[0.1] * 200 + [2.3],
            times_by_op={"SET": [0.1] * 100 + [2.3],
                         "GET": [0.5] * 100},
            latencies_by_op={
                "SET": [1_000_000] * 99 + [100_000_000,
                                           4_000_000],
                "GET": [10_000_000] * 100},
            error_times_s=[], error_times_by_op={},
        )
        text = render_csv([result])
        header = text.splitlines()[0]
        self.assertTrue(header.endswith(
            "p99_ms,set_p99_ms,get_p99_ms,p95_ms,set_p95_ms,get_p95_ms,p50_ms,set_p50_ms,get_p50_ms,min_ms,set_min_ms,get_min_ms,spread_ms,set_spread_ms,get_spread_ms,stddev_ms,set_stddev_ms,get_stddev_ms,p90_ms,set_p90_ms,get_p90_ms,p75_ms,set_p75_ms,get_p75_ms,p25_ms,set_p25_ms,get_p25_ms,p10_ms,set_p10_ms,get_p10_ms,p5_ms,set_p5_ms,get_p5_ms,p1_ms,set_p1_ms,get_p1_ms,p99_9_ms,set_p99_9_ms,get_p99_9_ms,p99_99_ms,set_p99_99_ms,get_p99_99_ms,p99_999_ms,set_p99_999_ms,get_p99_999_ms,iqr_ms,set_iqr_ms,get_iqr_ms,mad_ms,set_mad_ms,get_mad_ms,geomean_ms,set_geomean_ms,get_geomean_ms,harmonic_ms,set_harmonic_ms,get_harmonic_ms,rms_ms,set_rms_ms,get_rms_ms,trimean_ms,set_trimean_ms,get_trimean_ms,midhinge_ms,set_midhinge_ms,get_midhinge_ms,midrange_ms,set_midrange_ms,get_midrange_ms"), header)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual(
            [(r["set_p99_ms"], r["get_p99_ms"]) for r in rows],
            [("1.000", "10.000"), ("n/a", "n/a"),
             ("4.000", "n/a")])
        # Unknown/misaligned per-op data and an all-failure
        # op read n/a there, not a fabricated 0.000.
        old = BenchmarkResult(
            name="cinder", ops=2, elapsed_s=0.5, errors=1,
            latencies_ns=[1_000_000], times_s=[0.1],
            latencies_by_op={"SET": [1_000_000]},
            error_times_s=[0.2],
            error_times_by_op={"SET": [0.2]},
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([old]))))
        self.assertEqual([r["set_p99_ms"] for r in rows],
                         ["n/a"])
        dead = BenchmarkResult(
            name="dead", ops=2, elapsed_s=1.5, errors=2,
            error_times_s=[0.3, 1.4],
            error_times_by_op={"SET": [0.3, 1.4]},
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([dead]))))
        self.assertEqual([r["set_p99_ms"] for r in rows],
                         ["n/a", "n/a"])

    def test_csv_per_op_p95_per_second(self):
        # The set_p95_ms-style columns are appended after
        # p95_ms, so existing positions do not move: second
        # 0 SET p95 1.000 (96 at 1 ms, 3 at 10 ms, one
        # 100 ms outlier) against GET p95 10.000 (broadly
        # slow), the stall second n/a for both, second 2
        # only SET.
        result = BenchmarkResult(
            name="cinder", ops=201, elapsed_s=2.5, errors=0,
            latencies_ns=([1_000_000] * 96 + [10_000_000] * 3
                          + [100_000_000]
                          + [10_000_000] * 100 + [4_000_000]),
            times_s=[0.1] * 200 + [2.3],
            times_by_op={"SET": [0.1] * 100 + [2.3],
                         "GET": [0.5] * 100},
            latencies_by_op={
                "SET": [1_000_000] * 96 + [10_000_000] * 3
                       + [100_000_000, 4_000_000],
                "GET": [10_000_000] * 100},
            error_times_s=[], error_times_by_op={},
        )
        text = render_csv([result])
        header = text.splitlines()[0]
        self.assertTrue(header.endswith(
            "p95_ms,set_p95_ms,get_p95_ms,p50_ms,set_p50_ms,get_p50_ms,min_ms,set_min_ms,get_min_ms,spread_ms,set_spread_ms,get_spread_ms,stddev_ms,set_stddev_ms,get_stddev_ms,p90_ms,set_p90_ms,get_p90_ms,p75_ms,set_p75_ms,get_p75_ms,p25_ms,set_p25_ms,get_p25_ms,p10_ms,set_p10_ms,get_p10_ms,p5_ms,set_p5_ms,get_p5_ms,p1_ms,set_p1_ms,get_p1_ms,p99_9_ms,set_p99_9_ms,get_p99_9_ms,p99_99_ms,set_p99_99_ms,get_p99_99_ms,p99_999_ms,set_p99_999_ms,get_p99_999_ms,iqr_ms,set_iqr_ms,get_iqr_ms,mad_ms,set_mad_ms,get_mad_ms,geomean_ms,set_geomean_ms,get_geomean_ms,harmonic_ms,set_harmonic_ms,get_harmonic_ms,rms_ms,set_rms_ms,get_rms_ms,trimean_ms,set_trimean_ms,get_trimean_ms,midhinge_ms,set_midhinge_ms,get_midhinge_ms,midrange_ms,set_midrange_ms,get_midrange_ms"), header)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual(
            [(r["set_p95_ms"], r["get_p95_ms"]) for r in rows],
            [("1.000", "10.000"), ("n/a", "n/a"),
             ("4.000", "n/a")])
        # Unknown/misaligned per-op data and an all-failure
        # op read n/a there, not a fabricated 0.000.
        old = BenchmarkResult(
            name="cinder", ops=2, elapsed_s=0.5, errors=1,
            latencies_ns=[1_000_000], times_s=[0.1],
            latencies_by_op={"SET": [1_000_000]},
            error_times_s=[0.2],
            error_times_by_op={"SET": [0.2]},
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([old]))))
        self.assertEqual([r["set_p95_ms"] for r in rows],
                         ["n/a"])
        dead = BenchmarkResult(
            name="dead", ops=2, elapsed_s=1.5, errors=2,
            error_times_s=[0.3, 1.4],
            error_times_by_op={"SET": [0.3, 1.4]},
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([dead]))))
        self.assertEqual([r["set_p95_ms"] for r in rows],
                         ["n/a", "n/a"])

    def test_csv_per_op_p50_per_second(self):
        # The set_p50_ms-style columns are appended after
        # p50_ms, so existing positions do not move: second
        # 0 SET p50 1.000 (50 at 1 ms, 49 at 10 ms, one
        # 100 ms outlier) against GET p50 10.000 (typical
        # op slow too), the stall second n/a for both,
        # second 2 only SET.
        result = BenchmarkResult(
            name="cinder", ops=201, elapsed_s=2.5, errors=0,
            latencies_ns=([1_000_000] * 50 + [10_000_000] * 49
                          + [100_000_000]
                          + [10_000_000] * 100 + [4_000_000]),
            times_s=[0.1] * 200 + [2.3],
            times_by_op={"SET": [0.1] * 100 + [2.3],
                         "GET": [0.5] * 100},
            latencies_by_op={
                "SET": [1_000_000] * 50 + [10_000_000] * 49
                       + [100_000_000, 4_000_000],
                "GET": [10_000_000] * 100},
            error_times_s=[], error_times_by_op={},
        )
        text = render_csv([result])
        header = text.splitlines()[0]
        self.assertTrue(header.endswith(
            "p50_ms,set_p50_ms,get_p50_ms,min_ms,set_min_ms,get_min_ms,spread_ms,set_spread_ms,get_spread_ms,stddev_ms,set_stddev_ms,get_stddev_ms,p90_ms,set_p90_ms,get_p90_ms,p75_ms,set_p75_ms,get_p75_ms,p25_ms,set_p25_ms,get_p25_ms,p10_ms,set_p10_ms,get_p10_ms,p5_ms,set_p5_ms,get_p5_ms,p1_ms,set_p1_ms,get_p1_ms,p99_9_ms,set_p99_9_ms,get_p99_9_ms,p99_99_ms,set_p99_99_ms,get_p99_99_ms,p99_999_ms,set_p99_999_ms,get_p99_999_ms,iqr_ms,set_iqr_ms,get_iqr_ms,mad_ms,set_mad_ms,get_mad_ms,geomean_ms,set_geomean_ms,get_geomean_ms,harmonic_ms,set_harmonic_ms,get_harmonic_ms,rms_ms,set_rms_ms,get_rms_ms,trimean_ms,set_trimean_ms,get_trimean_ms,midhinge_ms,set_midhinge_ms,get_midhinge_ms,midrange_ms,set_midrange_ms,get_midrange_ms"), header)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual(
            [(r["set_p50_ms"], r["get_p50_ms"]) for r in rows],
            [("1.000", "10.000"), ("n/a", "n/a"),
             ("4.000", "n/a")])
        # Unknown/misaligned per-op data and an all-failure
        # op read n/a there, not a fabricated 0.000.
        old = BenchmarkResult(
            name="cinder", ops=2, elapsed_s=0.5, errors=1,
            latencies_ns=[1_000_000], times_s=[0.1],
            latencies_by_op={"SET": [1_000_000]},
            error_times_s=[0.2],
            error_times_by_op={"SET": [0.2]},
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([old]))))
        self.assertEqual([r["set_p50_ms"] for r in rows],
                         ["n/a"])
        dead = BenchmarkResult(
            name="dead", ops=2, elapsed_s=1.5, errors=2,
            error_times_s=[0.3, 1.4],
            error_times_by_op={"SET": [0.3, 1.4]},
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([dead]))))
        self.assertEqual([r["set_p50_ms"] for r in rows],
                         ["n/a", "n/a"])

    def test_csv_per_client_p99_per_second(self):
        # The client_*_p99_ms columns are appended after
        # the per-op p99 columns, so existing positions do
        # not move: second 0 client 0 p99 1.000 (one 100 ms
        # outlier among 99 at 1 ms) against client 1 p99
        # 10.000 (broadly slow), the stall second n/a for
        # both, second 2 only client 0.
        result = BenchmarkResult(
            name="cinder", ops=201, elapsed_s=2.5, errors=0,
            latencies_ns=([1_000_000] * 99 + [100_000_000]
                          + [10_000_000] * 100 + [4_000_000]),
            times_s=[0.1] * 200 + [2.3],
            times_by_client={0: [0.1] * 100 + [2.3],
                             1: [0.5] * 100},
            latencies_by_client={
                0: [1_000_000] * 99 + [100_000_000,
                                       4_000_000],
                1: [10_000_000] * 100},
            error_times_s=[], error_times_by_client={},
        )
        text = render_csv([result])
        header = text.splitlines()[0]
        self.assertTrue(header.endswith(
            "p99_ms,client_0_p99_ms,client_1_p99_ms,p95_ms,client_0_p95_ms,client_1_p95_ms,p50_ms,client_0_p50_ms,client_1_p50_ms,min_ms,client_0_min_ms,client_1_min_ms,spread_ms,client_0_spread_ms,client_1_spread_ms,stddev_ms,client_0_stddev_ms,client_1_stddev_ms,p90_ms,client_0_p90_ms,client_1_p90_ms,p75_ms,client_0_p75_ms,client_1_p75_ms,p25_ms,client_0_p25_ms,client_1_p25_ms,p10_ms,client_0_p10_ms,client_1_p10_ms,p5_ms,client_0_p5_ms,client_1_p5_ms,p1_ms,client_0_p1_ms,client_1_p1_ms,p99_9_ms,client_0_p99_9_ms,client_1_p99_9_ms,p99_99_ms,client_0_p99_99_ms,client_1_p99_99_ms,p99_999_ms,client_0_p99_999_ms,client_1_p99_999_ms,iqr_ms,client_0_iqr_ms,client_1_iqr_ms,mad_ms,client_0_mad_ms,client_1_mad_ms,geomean_ms,client_0_geomean_ms,client_1_geomean_ms,harmonic_ms,client_0_harmonic_ms,client_1_harmonic_ms,rms_ms,client_0_rms_ms,client_1_rms_ms,trimean_ms,client_0_trimean_ms,client_1_trimean_ms,midhinge_ms,client_0_midhinge_ms,client_1_midhinge_ms,midrange_ms,client_0_midrange_ms,client_1_midrange_ms"), header)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual(
            [(r["client_0_p99_ms"], r["client_1_p99_ms"])
             for r in rows],
            [("1.000", "10.000"), ("n/a", "n/a"),
             ("4.000", "n/a")])
        # Unknown/misaligned per-client data and an
        # all-failure client read n/a there, not 0.000.
        old = BenchmarkResult(
            name="cinder", ops=2, elapsed_s=0.5, errors=1,
            latencies_ns=[1_000_000], times_s=[0.1],
            latencies_by_client={0: [1_000_000]},
            error_times_s=[0.2],
            error_times_by_client={0: [0.2]},
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([old]))))
        self.assertEqual([r["client_0_p99_ms"] for r in rows],
                         ["n/a"])
        dead = BenchmarkResult(
            name="dead", ops=2, elapsed_s=1.5, errors=2,
            error_times_s=[0.3, 1.4],
            error_times_by_client={0: [0.3, 1.4]},
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([dead]))))
        self.assertEqual([r["client_0_p99_ms"] for r in rows],
                         ["n/a", "n/a"])

    def test_csv_per_client_p95_per_second(self):
        # The client_*_p95_ms columns are appended after
        # the per-op p95 columns, so existing positions do
        # not move: second 0 client 0 p95 1.000 (96 at
        # 1 ms, 3 at 10 ms, one 100 ms outlier) against
        # client 1 p95 10.000 (broadly slow), the stall
        # second n/a for both, second 2 only client 0.
        result = BenchmarkResult(
            name="cinder", ops=201, elapsed_s=2.5, errors=0,
            latencies_ns=([1_000_000] * 96 + [10_000_000] * 3
                          + [100_000_000]
                          + [10_000_000] * 100 + [4_000_000]),
            times_s=[0.1] * 200 + [2.3],
            times_by_client={0: [0.1] * 100 + [2.3],
                             1: [0.5] * 100},
            latencies_by_client={
                0: [1_000_000] * 96 + [10_000_000] * 3
                   + [100_000_000, 4_000_000],
                1: [10_000_000] * 100},
            error_times_s=[], error_times_by_client={},
        )
        text = render_csv([result])
        header = text.splitlines()[0]
        self.assertTrue(header.endswith(
            "p95_ms,client_0_p95_ms,client_1_p95_ms,p50_ms,client_0_p50_ms,client_1_p50_ms,min_ms,client_0_min_ms,client_1_min_ms,spread_ms,client_0_spread_ms,client_1_spread_ms,stddev_ms,client_0_stddev_ms,client_1_stddev_ms,p90_ms,client_0_p90_ms,client_1_p90_ms,p75_ms,client_0_p75_ms,client_1_p75_ms,p25_ms,client_0_p25_ms,client_1_p25_ms,p10_ms,client_0_p10_ms,client_1_p10_ms,p5_ms,client_0_p5_ms,client_1_p5_ms,p1_ms,client_0_p1_ms,client_1_p1_ms,p99_9_ms,client_0_p99_9_ms,client_1_p99_9_ms,p99_99_ms,client_0_p99_99_ms,client_1_p99_99_ms,p99_999_ms,client_0_p99_999_ms,client_1_p99_999_ms,iqr_ms,client_0_iqr_ms,client_1_iqr_ms,mad_ms,client_0_mad_ms,client_1_mad_ms,geomean_ms,client_0_geomean_ms,client_1_geomean_ms,harmonic_ms,client_0_harmonic_ms,client_1_harmonic_ms,rms_ms,client_0_rms_ms,client_1_rms_ms,trimean_ms,client_0_trimean_ms,client_1_trimean_ms,midhinge_ms,client_0_midhinge_ms,client_1_midhinge_ms,midrange_ms,client_0_midrange_ms,client_1_midrange_ms"), header)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual(
            [(r["client_0_p95_ms"], r["client_1_p95_ms"])
             for r in rows],
            [("1.000", "10.000"), ("n/a", "n/a"),
             ("4.000", "n/a")])
        # Unknown/misaligned per-client data and an
        # all-failure client read n/a there, not 0.000.
        old = BenchmarkResult(
            name="cinder", ops=2, elapsed_s=0.5, errors=1,
            latencies_ns=[1_000_000], times_s=[0.1],
            latencies_by_client={0: [1_000_000]},
            error_times_s=[0.2],
            error_times_by_client={0: [0.2]},
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([old]))))
        self.assertEqual([r["client_0_p95_ms"] for r in rows],
                         ["n/a"])
        dead = BenchmarkResult(
            name="dead", ops=2, elapsed_s=1.5, errors=2,
            error_times_s=[0.3, 1.4],
            error_times_by_client={0: [0.3, 1.4]},
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([dead]))))
        self.assertEqual([r["client_0_p95_ms"] for r in rows],
                         ["n/a", "n/a"])

    def test_csv_per_client_p50_per_second(self):
        # The client_*_p50_ms columns are appended after
        # the per-op p50 columns, so existing positions do
        # not move: second 0 client 0 p50 1.000 (50 at
        # 1 ms, 49 at 10 ms, one 100 ms outlier) against
        # client 1 p50 10.000 (typical op slow too), the
        # stall second n/a for both, second 2 only
        # client 0.
        result = BenchmarkResult(
            name="cinder", ops=201, elapsed_s=2.5, errors=0,
            latencies_ns=([1_000_000] * 50 + [10_000_000] * 49
                          + [100_000_000]
                          + [10_000_000] * 100 + [4_000_000]),
            times_s=[0.1] * 200 + [2.3],
            times_by_client={0: [0.1] * 100 + [2.3],
                             1: [0.5] * 100},
            latencies_by_client={
                0: [1_000_000] * 50 + [10_000_000] * 49
                   + [100_000_000, 4_000_000],
                1: [10_000_000] * 100},
            error_times_s=[], error_times_by_client={},
        )
        text = render_csv([result])
        header = text.splitlines()[0]
        self.assertTrue(header.endswith(
            "p50_ms,client_0_p50_ms,client_1_p50_ms,min_ms,client_0_min_ms,client_1_min_ms,spread_ms,client_0_spread_ms,client_1_spread_ms,stddev_ms,client_0_stddev_ms,client_1_stddev_ms,p90_ms,client_0_p90_ms,client_1_p90_ms,p75_ms,client_0_p75_ms,client_1_p75_ms,p25_ms,client_0_p25_ms,client_1_p25_ms,p10_ms,client_0_p10_ms,client_1_p10_ms,p5_ms,client_0_p5_ms,client_1_p5_ms,p1_ms,client_0_p1_ms,client_1_p1_ms,p99_9_ms,client_0_p99_9_ms,client_1_p99_9_ms,p99_99_ms,client_0_p99_99_ms,client_1_p99_99_ms,p99_999_ms,client_0_p99_999_ms,client_1_p99_999_ms,iqr_ms,client_0_iqr_ms,client_1_iqr_ms,mad_ms,client_0_mad_ms,client_1_mad_ms,geomean_ms,client_0_geomean_ms,client_1_geomean_ms,harmonic_ms,client_0_harmonic_ms,client_1_harmonic_ms,rms_ms,client_0_rms_ms,client_1_rms_ms,trimean_ms,client_0_trimean_ms,client_1_trimean_ms,midhinge_ms,client_0_midhinge_ms,client_1_midhinge_ms,midrange_ms,client_0_midrange_ms,client_1_midrange_ms"), header)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual(
            [(r["client_0_p50_ms"], r["client_1_p50_ms"])
             for r in rows],
            [("1.000", "10.000"), ("n/a", "n/a"),
             ("4.000", "n/a")])
        # Unknown/misaligned per-client data and an
        # all-failure client read n/a there, not 0.000.
        old = BenchmarkResult(
            name="cinder", ops=2, elapsed_s=0.5, errors=1,
            latencies_ns=[1_000_000], times_s=[0.1],
            latencies_by_client={0: [1_000_000]},
            error_times_s=[0.2],
            error_times_by_client={0: [0.2]},
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([old]))))
        self.assertEqual([r["client_0_p50_ms"] for r in rows],
                         ["n/a"])
        dead = BenchmarkResult(
            name="dead", ops=2, elapsed_s=1.5, errors=2,
            error_times_s=[0.3, 1.4],
            error_times_by_client={0: [0.3, 1.4]},
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([dead]))))
        self.assertEqual([r["client_0_p50_ms"] for r in rows],
                         ["n/a", "n/a"])

    def test_csv_p99_per_second(self):
        # The p99_ms column is appended after the
        # per-client max columns, so existing positions do
        # not move: second 0's single 100 ms outlier among
        # 99 ops at 1 ms reads p99 1.000 against max 100.000,
        # the stall second reads 0.000 like mean/max, and the
        # broadly slow second 2 reads p99 = max = 10.000.
        result = BenchmarkResult(
            name="cinder", ops=200, elapsed_s=2.5, errors=0,
            latencies_ns=([1_000_000] * 99 + [100_000_000]
                          + [10_000_000] * 100),
            times_s=[0.1] * 100 + [2.1] * 100,
            times_by_client={0: [0.1] * 100 + [2.1] * 100},
            latencies_by_client={
                0: ([1_000_000] * 99 + [100_000_000]
                    + [10_000_000] * 100)},
            error_times_s=[],
            error_times_by_client={0: []},
        )
        text = render_csv([result])
        header = text.splitlines()[0]
        self.assertTrue(header.endswith(
            "client_0_max_ms,p99_ms,client_0_p99_ms,p95_ms,client_0_p95_ms,p50_ms,client_0_p50_ms,min_ms,client_0_min_ms,spread_ms,client_0_spread_ms,stddev_ms,client_0_stddev_ms,p90_ms,client_0_p90_ms,p75_ms,client_0_p75_ms,p25_ms,client_0_p25_ms,p10_ms,client_0_p10_ms,p5_ms,client_0_p5_ms,p1_ms,client_0_p1_ms,p99_9_ms,client_0_p99_9_ms,p99_99_ms,client_0_p99_99_ms,p99_999_ms,client_0_p99_999_ms,iqr_ms,client_0_iqr_ms,mad_ms,client_0_mad_ms,geomean_ms,client_0_geomean_ms,harmonic_ms,client_0_harmonic_ms,rms_ms,client_0_rms_ms,trimean_ms,client_0_trimean_ms,midhinge_ms,client_0_midhinge_ms,midrange_ms,client_0_midrange_ms"), header)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual([r["p99_ms"] for r in rows],
                         ["1.000", "0.000", "10.000"])
        self.assertEqual([r["max_ms"] for r in rows],
                         ["100.000", "0.000", "10.000"])
        # An all-failure run's error-only seconds read
        # p99 0.000, like mean_ms/max_ms.
        dead = BenchmarkResult(
            name="dead", ops=2, elapsed_s=1.5, errors=2,
            error_times_s=[0.3, 1.4],
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([dead]))))
        self.assertEqual([r["p99_ms"] for r in rows],
                         ["0.000", "0.000"])

    def test_csv_p95_per_second(self):
        # The p95_ms column is appended last, after the
        # per-client p99 columns, so existing positions do
        # not move: second 0's thin tail (95 ops at 1 ms,
        # 4 at 10 ms, one 100 ms outlier) reads p95 1.000
        # against p99 10.000, the stall second reads 0.000
        # like mean/max/p99, and the broadly slow second 2
        # reads p95 = p99 = max = 10.000.
        result = BenchmarkResult(
            name="cinder", ops=200, elapsed_s=2.5, errors=0,
            latencies_ns=([1_000_000] * 95 + [10_000_000] * 4
                          + [100_000_000]
                          + [10_000_000] * 100),
            times_s=[0.1] * 100 + [2.1] * 100,
            times_by_client={0: [0.1] * 100 + [2.1] * 100},
            latencies_by_client={
                0: ([1_000_000] * 95 + [10_000_000] * 4
                    + [100_000_000] + [10_000_000] * 100)},
            error_times_s=[],
            error_times_by_client={0: []},
        )
        text = render_csv([result])
        header = text.splitlines()[0]
        self.assertTrue(header.endswith(
            "client_0_p99_ms,p95_ms,client_0_p95_ms,p50_ms,client_0_p50_ms,min_ms,client_0_min_ms,spread_ms,client_0_spread_ms,stddev_ms,client_0_stddev_ms,p90_ms,client_0_p90_ms,p75_ms,client_0_p75_ms,p25_ms,client_0_p25_ms,p10_ms,client_0_p10_ms,p5_ms,client_0_p5_ms,p1_ms,client_0_p1_ms,p99_9_ms,client_0_p99_9_ms,p99_99_ms,client_0_p99_99_ms,p99_999_ms,client_0_p99_999_ms,iqr_ms,client_0_iqr_ms,mad_ms,client_0_mad_ms,geomean_ms,client_0_geomean_ms,harmonic_ms,client_0_harmonic_ms,rms_ms,client_0_rms_ms,trimean_ms,client_0_trimean_ms,midhinge_ms,client_0_midhinge_ms,midrange_ms,client_0_midrange_ms"), header)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual([r["p95_ms"] for r in rows],
                         ["1.000", "0.000", "10.000"])
        self.assertEqual([r["p99_ms"] for r in rows],
                         ["10.000", "0.000", "10.000"])
        # An all-failure run's error-only seconds read
        # p95 0.000, like mean_ms/max_ms/p99_ms.
        dead = BenchmarkResult(
            name="dead", ops=2, elapsed_s=1.5, errors=2,
            error_times_s=[0.3, 1.4],
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([dead]))))
        self.assertEqual([r["p95_ms"] for r in rows],
                         ["0.000", "0.000"])

    def test_csv_p50_per_second(self):
        # The p50_ms column is appended last, after the
        # per-client p95 columns, so existing positions do
        # not move: second 0's heavy tail (50 ops at 1 ms,
        # 49 at 10 ms, one 100 ms outlier) reads p50 1.000
        # against p95 10.000, the stall second reads 0.000
        # like mean/max/p99/p95, and the broadly slow
        # second 2 reads p50 = p95 = p99 = max = 10.000.
        result = BenchmarkResult(
            name="cinder", ops=200, elapsed_s=2.5, errors=0,
            latencies_ns=([1_000_000] * 50 + [10_000_000] * 49
                          + [100_000_000]
                          + [10_000_000] * 100),
            times_s=[0.1] * 100 + [2.1] * 100,
            times_by_client={0: [0.1] * 100 + [2.1] * 100},
            latencies_by_client={
                0: ([1_000_000] * 50 + [10_000_000] * 49
                    + [100_000_000] + [10_000_000] * 100)},
            error_times_s=[],
            error_times_by_client={0: []},
        )
        text = render_csv([result])
        header = text.splitlines()[0]
        self.assertTrue(header.endswith(
            "client_0_p99_ms,p95_ms,client_0_p95_ms,p50_ms,client_0_p50_ms,min_ms,client_0_min_ms,spread_ms,client_0_spread_ms,stddev_ms,client_0_stddev_ms,p90_ms,client_0_p90_ms,p75_ms,client_0_p75_ms,p25_ms,client_0_p25_ms,p10_ms,client_0_p10_ms,p5_ms,client_0_p5_ms,p1_ms,client_0_p1_ms,p99_9_ms,client_0_p99_9_ms,p99_99_ms,client_0_p99_99_ms,p99_999_ms,client_0_p99_999_ms,iqr_ms,client_0_iqr_ms,mad_ms,client_0_mad_ms,geomean_ms,client_0_geomean_ms,harmonic_ms,client_0_harmonic_ms,rms_ms,client_0_rms_ms,trimean_ms,client_0_trimean_ms,midhinge_ms,client_0_midhinge_ms,midrange_ms,client_0_midrange_ms"),
            header)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual([r["p50_ms"] for r in rows],
                         ["1.000", "0.000", "10.000"])
        self.assertEqual([r["p95_ms"] for r in rows],
                         ["10.000", "0.000", "10.000"])
        # An all-failure run's error-only seconds read
        # p50 0.000, like mean_ms/max_ms/p99_ms/p95_ms.
        dead = BenchmarkResult(
            name="dead", ops=2, elapsed_s=1.5, errors=2,
            error_times_s=[0.3, 1.4],
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([dead]))))
        self.assertEqual([r["p50_ms"] for r in rows],
                         ["0.000", "0.000"])

    def test_time_series_min_in_reports(self):
        # Overall per-second min shows the fastest op apart
        # from the typical op and the tail in JSON and
        # Markdown alike: second 0 has one 0.5 ms op, 49 at
        # 1 ms, 49 at 10 ms and one 100 ms outlier (min
        # 0.500, p50 1.000), second 1 is a stall (min
        # 0.000, like mean/max/p99/p95/p50), second 2 has
        # 100 ops at 10 ms (min, p50, p95, p99 and max all
        # 10.000). The min column is appended after any
        # per-op/per-client p50 columns, before any
        # per-op min columns.
        result = BenchmarkResult(
            name="cinder", ops=200, elapsed_s=2.5, errors=0,
            latencies_ns=([500_000] + [1_000_000] * 49
                          + [10_000_000] * 49
                          + [100_000_000]
                          + [10_000_000] * 100),
            times_s=[0.1] * 100 + [2.1] * 100,
            error_times_s=[],
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["min_ms"] for b in series],
                         [0.5, 0.0, 10.0])
        self.assertEqual([b["p50_ms"] for b in series],
                         [1.0, 0.0, 10.0])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn("| Second | Ops | Mean (ms) | Max (ms) | "
                      "Errors | p99 (ms) | p95 (ms) | "
                      "p50 (ms) | min (ms) |", text)
        self.assertIn("| 1 | 0 | 0.000 | 0.000 | 0 | "
                      "0.000 | 0.000 | 0.000 | 0.000 |", text)
        self.assertIn("| 2 | 100 | 10.000 | 10.000 | 0 | "
                      "10.000 | 10.000 | 10.000 | 10.000 |", text)
        # Error-only seconds past the last successful op
        # (and an all-failure run) read min 0.0/0.000, like
        # mean/max/p99/p95/p50.
        dead = BenchmarkResult(
            name="dead", ops=2, elapsed_s=2.5, errors=2,
            error_times_s=[0.3, 2.2],
        )
        parsed = json.loads(render_json([dead], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["min_ms"] for b in series],
                         [0.0, 0.0, 0.0])
        text = render_markdown([dead], _workload(), "kvbench")
        self.assertIn("| 2 | 0 | 0.000 | 0.000 | 1 | "
                      "0.000 | 0.000 | 0.000 | 0.000 |", text)

    def test_csv_min_per_second(self):
        # The min_ms column is appended after the
        # per-client p50 columns (before any per-op min
        # columns), so existing positions do
        # not move: second 0's fastest op (0.500) reads
        # apart from its p50 (1.000), the stall second
        # reads 0.000 like mean/max/p99/p95/p50, and the
        # broadly slow second 2 reads min = p50 = p95 =
        # p99 = max = 10.000.
        result = BenchmarkResult(
            name="cinder", ops=200, elapsed_s=2.5, errors=0,
            latencies_ns=([500_000] + [1_000_000] * 49
                          + [10_000_000] * 49
                          + [100_000_000]
                          + [10_000_000] * 100),
            times_s=[0.1] * 100 + [2.1] * 100,
            times_by_client={0: [0.1] * 100 + [2.1] * 100},
            latencies_by_client={
                0: ([500_000] + [1_000_000] * 49
                    + [10_000_000] * 49 + [100_000_000]
                    + [10_000_000] * 100)},
            error_times_s=[],
            error_times_by_client={0: []},
        )
        text = render_csv([result])
        header = text.splitlines()[0]
        self.assertTrue(header.endswith(
            "p50_ms,client_0_p50_ms,min_ms,client_0_min_ms,spread_ms,client_0_spread_ms,stddev_ms,client_0_stddev_ms,p90_ms,client_0_p90_ms,p75_ms,client_0_p75_ms,p25_ms,client_0_p25_ms,p10_ms,client_0_p10_ms,p5_ms,client_0_p5_ms,p1_ms,client_0_p1_ms,p99_9_ms,client_0_p99_9_ms,p99_99_ms,client_0_p99_99_ms,p99_999_ms,client_0_p99_999_ms,iqr_ms,client_0_iqr_ms,mad_ms,client_0_mad_ms,geomean_ms,client_0_geomean_ms,harmonic_ms,client_0_harmonic_ms,rms_ms,client_0_rms_ms,trimean_ms,client_0_trimean_ms,midhinge_ms,client_0_midhinge_ms,midrange_ms,client_0_midrange_ms"),
            header)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual([r["min_ms"] for r in rows],
                         ["0.500", "0.000", "10.000"])
        self.assertEqual([r["p50_ms"] for r in rows],
                         ["1.000", "0.000", "10.000"])
        # An all-failure run's error-only seconds read
        # min 0.000, like mean_ms/max_ms/p99_ms/p95_ms/p50_ms.
        dead = BenchmarkResult(
            name="dead", ops=2, elapsed_s=1.5, errors=2,
            error_times_s=[0.3, 1.4],
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([dead]))))
        self.assertEqual([r["min_ms"] for r in rows],
                         ["0.000", "0.000"])

    def test_time_series_spread_in_reports(self):
        # Overall per-second spread (max minus min) in
        # JSON and Markdown alike: second 0 runs 0.5 ms to
        # a 100 ms outlier (spread 99.500), the stall
        # second 1 reads 0.0/0.000 like
        # mean/max/p99/p95/p50/min, and broadly slow
        # second 2 (100 ops at 10 ms) reads spread 0.000
        # despite its high floor. The spread column is
        # appended after the min columns.
        result = BenchmarkResult(
            name="cinder", ops=200, elapsed_s=2.5, errors=0,
            latencies_ns=([500_000] + [1_000_000] * 49
                          + [10_000_000] * 49
                          + [100_000_000]
                          + [10_000_000] * 100),
            times_s=[0.1] * 100 + [2.1] * 100,
            error_times_s=[],
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["spread_ms"] for b in series],
                         [99.5, 0.0, 0.0])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn("min (ms) | spread (ms) |", text)
        self.assertIn("| 0 | 100 |", text)
        self.assertIn("99.500 |", text)
        # Error-only seconds past the last successful op
        # (and an all-failure run) read spread 0.0/0.000.
        dead = BenchmarkResult(
            name="dead", ops=2, elapsed_s=2.5, errors=2,
            error_times_s=[0.3, 2.2],
        )
        parsed = json.loads(render_json([dead], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["spread_ms"] for b in series],
                         [0.0, 0.0, 0.0])
        text = render_markdown([dead], _workload(), "kvbench")
        self.assertIn("| 2 | 0 | 0.000 | 0.000 | 1 | "
                      "0.000 | 0.000 | 0.000 | 0.000 | "
                      "0.000 |", text)

    def test_csv_spread_per_second(self):
        # The spread_ms column is appended after the
        # per-client min columns, so existing positions do
        # not move: second 0 spreads 0.500 to 100.000
        # (99.500), the stall second reads 0.000, and the
        # broadly slow second 2 reads 0.000.
        result = BenchmarkResult(
            name="cinder", ops=200, elapsed_s=2.5, errors=0,
            latencies_ns=([500_000] + [1_000_000] * 49
                          + [10_000_000] * 49
                          + [100_000_000]
                          + [10_000_000] * 100),
            times_s=[0.1] * 100 + [2.1] * 100,
            times_by_client={0: [0.1] * 100 + [2.1] * 100},
            latencies_by_client={
                0: ([500_000] + [1_000_000] * 49
                    + [10_000_000] * 49 + [100_000_000]
                    + [10_000_000] * 100)},
            error_times_s=[],
            error_times_by_client={0: []},
        )
        text = render_csv([result])
        header = text.splitlines()[0]
        self.assertTrue(header.endswith(
            "min_ms,client_0_min_ms,spread_ms,client_0_spread_ms,stddev_ms,client_0_stddev_ms,p90_ms,client_0_p90_ms,p75_ms,client_0_p75_ms,p25_ms,client_0_p25_ms,p10_ms,client_0_p10_ms,p5_ms,client_0_p5_ms,p1_ms,client_0_p1_ms,p99_9_ms,client_0_p99_9_ms,p99_99_ms,client_0_p99_99_ms,p99_999_ms,client_0_p99_999_ms,iqr_ms,client_0_iqr_ms,mad_ms,client_0_mad_ms,geomean_ms,client_0_geomean_ms,harmonic_ms,client_0_harmonic_ms,rms_ms,client_0_rms_ms,trimean_ms,client_0_trimean_ms,midhinge_ms,client_0_midhinge_ms,midrange_ms,client_0_midrange_ms"), header)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual([r["spread_ms"] for r in rows],
                         ["99.500", "0.000", "0.000"])
        dead = BenchmarkResult(
            name="dead", ops=2, elapsed_s=1.5, errors=2,
            error_times_s=[0.3, 1.4],
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([dead]))))
        self.assertEqual([r["spread_ms"] for r in rows],
                         ["0.000", "0.000"])

    def test_time_series_stddev_in_reports(self):
        # Overall per-second stddev (population standard
        # deviation around that second's mean) in JSON and
        # Markdown alike: second 0 is 50 ops at 1 ms and
        # 50 at 11 ms (scattered, stddev 5.000), the stall
        # second 1 reads 0.0/0.000 like
        # mean/max/p99/p95/p50/min/spread, and second 2 is
        # 99 ops at 1 ms plus one 11 ms outlier — the same
        # spread as second 0 but stddev 0.995, so scatter
        # reads apart from a single outlier. The stddev
        # column is appended after the spread columns.
        result = BenchmarkResult(
            name="cinder", ops=200, elapsed_s=2.5, errors=0,
            latencies_ns=([1_000_000] * 50
                          + [11_000_000] * 50
                          + [1_000_000] * 99
                          + [11_000_000]),
            times_s=[0.1] * 100 + [2.1] * 100,
            error_times_s=[],
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertAlmostEqual(series[0]["stddev_ms"], 5.0)
        self.assertEqual(series[1]["stddev_ms"], 0.0)
        self.assertAlmostEqual(series[2]["stddev_ms"],
                               0.99498743710662)
        self.assertEqual([b["spread_ms"] for b in series],
                         [10.0, 0.0, 10.0])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn("spread (ms) | stddev (ms) |", text)
        self.assertIn("5.000 |", text)
        self.assertIn("0.995 |", text)
        # Error-only seconds past the last successful op
        # (and an all-failure run) read stddev 0.0/0.000.
        dead = BenchmarkResult(
            name="dead", ops=2, elapsed_s=2.5, errors=2,
            error_times_s=[0.3, 2.2],
        )
        parsed = json.loads(render_json([dead], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["stddev_ms"] for b in series],
                         [0.0, 0.0, 0.0])
        text = render_markdown([dead], _workload(), "kvbench")
        self.assertIn("stddev (ms) |", text)

    def test_csv_stddev_per_second(self):
        # The stddev_ms column is appended after the
        # per-client spread columns, so existing positions
        # do not move: the scattered second 0 reads 5.000,
        # the stall second 0.000, and the outlier second 2
        # (same spread) 0.995.
        latencies = ([1_000_000] * 50 + [11_000_000] * 50
                     + [1_000_000] * 99 + [11_000_000])
        result = BenchmarkResult(
            name="cinder", ops=200, elapsed_s=2.5, errors=0,
            latencies_ns=latencies,
            times_s=[0.1] * 100 + [2.1] * 100,
            times_by_client={0: [0.1] * 100 + [2.1] * 100},
            latencies_by_client={0: latencies},
            error_times_s=[],
            error_times_by_client={0: []},
        )
        text = render_csv([result])
        header = text.splitlines()[0]
        self.assertTrue(header.endswith(
            "spread_ms,client_0_spread_ms,stddev_ms,client_0_stddev_ms,p90_ms,client_0_p90_ms,p75_ms,client_0_p75_ms,p25_ms,client_0_p25_ms,p10_ms,client_0_p10_ms,p5_ms,client_0_p5_ms,p1_ms,client_0_p1_ms,p99_9_ms,client_0_p99_9_ms,p99_99_ms,client_0_p99_99_ms,p99_999_ms,client_0_p99_999_ms,iqr_ms,client_0_iqr_ms,mad_ms,client_0_mad_ms,geomean_ms,client_0_geomean_ms,harmonic_ms,client_0_harmonic_ms,rms_ms,client_0_rms_ms,trimean_ms,client_0_trimean_ms,midhinge_ms,client_0_midhinge_ms,midrange_ms,client_0_midrange_ms"), header)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual([r["stddev_ms"] for r in rows],
                         ["5.000", "0.000", "0.995"])
        self.assertEqual([r["spread_ms"] for r in rows],
                         ["10.000", "0.000", "10.000"])
        dead = BenchmarkResult(
            name="dead", ops=2, elapsed_s=1.5, errors=2,
            error_times_s=[0.3, 1.4],
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([dead]))))
        self.assertEqual([r["stddev_ms"] for r in rows],
                         ["0.000", "0.000"])


    def test_time_series_p90_in_reports(self):
        # Overall per-second p90 (nearest-rank) in JSON and
        # Markdown alike: second 0 is 80 ops at 1 ms, 10 at
        # 5 ms and 10 at 10 ms (p50 1.000, p90 5.000, p95
        # 10.000), the stall second 1 reads 0.0/0.000 like
        # mean/max/p99/p95/p50/min/spread/stddev, and second
        # 2 is broadly slow at 10 ms throughout. The p90
        # column is appended after the per-client stddev
        # columns.
        result = BenchmarkResult(
            name="cinder", ops=200, elapsed_s=2.5, errors=0,
            latencies_ns=([1_000_000] * 80
                          + [5_000_000] * 10
                          + [10_000_000] * 10
                          + [10_000_000] * 100),
            times_s=[0.1] * 100 + [2.1] * 100,
            error_times_s=[],
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["p90_ms"] for b in series],
                         [5.0, 0.0, 10.0])
        self.assertEqual([b["p50_ms"] for b in series],
                         [1.0, 0.0, 10.0])
        self.assertEqual([b["p95_ms"] for b in series],
                         [10.0, 0.0, 10.0])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn("stddev (ms) | p90 (ms) |", text)
        self.assertIn("5.000 |", text)
        # Error-only seconds past the last successful op
        # (and an all-failure run) read p90 0.0/0.000.
        dead = BenchmarkResult(
            name="dead", ops=2, elapsed_s=2.5, errors=2,
            error_times_s=[0.3, 2.2],
        )
        parsed = json.loads(render_json([dead], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["p90_ms"] for b in series],
                         [0.0, 0.0, 0.0])
        text = render_markdown([dead], _workload(), "kvbench")
        self.assertIn("p90 (ms) |", text)
        # A bucket built before p90 was kept cannot derive
        # it where max differs from min (null/n/a, not a
        # fabricated 0); where max equals min every sample
        # is that value, so the p90 is exactly it.
        legacy_buckets = [
            {"second": 0, "ops": 2, "mean_ms": 1.5,
             "max_ms": 2.0, "p99_ms": 2.0, "p95_ms": 2.0,
             "p50_ms": 1.0, "min_ms": 1.0, "spread_ms": 1.0,
             "stddev_ms": 0.5},
            {"second": 1, "ops": 1, "mean_ms": 4.0,
             "max_ms": 4.0, "p99_ms": 4.0, "p95_ms": 4.0,
             "p50_ms": 4.0, "min_ms": 4.0, "spread_ms": 0.0,
             "stddev_ms": 0.0},
        ]
        legacy_cls = type(
            "LegacyResult", (BenchmarkResult,),
            {"time_series": property(
                lambda self: [dict(b) for b in legacy_buckets])})
        legacy = legacy_cls(
            name="legacy", ops=3, elapsed_s=1.5, errors=0,
            latencies_ns=[1_000_000, 2_000_000, 4_000_000],
            times_s=[0.1, 0.2, 1.1], error_times_s=[])
        parsed = json.loads(render_json([legacy], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["p90_ms"] for b in series],
                         [None, 4.0])
        rows = list(csv.DictReader(
            io.StringIO(render_csv([legacy]))))
        self.assertEqual([r["p90_ms"] for r in rows],
                         ["n/a", "4.000"])
        text = render_markdown([legacy], _workload(), "kvbench")
        self.assertIn("n/a |", text)

    def test_csv_p90_per_second(self):
        # The p90_ms column is appended after the per-client
        # stddev columns, so existing positions do not move:
        # second 0 (80 at 1 ms, 10 at 5 ms, 10 at 10 ms)
        # reads 5.000, the stall second 0.000, and the
        # broadly slow second 2 10.000.
        latencies = ([1_000_000] * 80 + [5_000_000] * 10
                     + [10_000_000] * 10 + [10_000_000] * 100)
        result = BenchmarkResult(
            name="cinder", ops=200, elapsed_s=2.5, errors=0,
            latencies_ns=latencies,
            times_s=[0.1] * 100 + [2.1] * 100,
            times_by_client={0: [0.1] * 100 + [2.1] * 100},
            latencies_by_client={0: latencies},
            error_times_s=[],
            error_times_by_client={0: []},
        )
        text = render_csv([result])
        header = text.splitlines()[0]
        self.assertTrue(header.endswith(
            "stddev_ms,client_0_stddev_ms,p90_ms,client_0_p90_ms,p75_ms,client_0_p75_ms,p25_ms,client_0_p25_ms,p10_ms,client_0_p10_ms,p5_ms,client_0_p5_ms,p1_ms,client_0_p1_ms,p99_9_ms,client_0_p99_9_ms,p99_99_ms,client_0_p99_99_ms,p99_999_ms,client_0_p99_999_ms,iqr_ms,client_0_iqr_ms,mad_ms,client_0_mad_ms,geomean_ms,client_0_geomean_ms,harmonic_ms,client_0_harmonic_ms,rms_ms,client_0_rms_ms,trimean_ms,client_0_trimean_ms,midhinge_ms,client_0_midhinge_ms,midrange_ms,client_0_midrange_ms"), header)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual([r["p90_ms"] for r in rows],
                         ["5.000", "0.000", "10.000"])
        self.assertEqual([r["p95_ms"] for r in rows],
                         ["10.000", "0.000", "10.000"])
        dead = BenchmarkResult(
            name="dead", ops=2, elapsed_s=1.5, errors=2,
            error_times_s=[0.3, 1.4],
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([dead]))))
        self.assertEqual([r["p90_ms"] for r in rows],
                         ["0.000", "0.000"])

    def test_time_series_p75_in_reports(self):
        # Overall per-second p75 (nearest-rank) in JSON
        # and Markdown alike: second 0 is 60 ops at 1 ms,
        # 20 at 5 ms, 10 at 10 ms and 10 at 20 ms (p50
        # 1.000, p75 5.000, p90 10.000), the stall second
        # 1 reads 0.0/0.000 like
        # mean/max/p99/p95/p50/min/spread/stddev/p90, and
        # second 2 is broadly slow at 10 ms throughout.
        # The p75 column is appended after the per-client
        # p90 columns.
        result = BenchmarkResult(
            name="cinder", ops=200, elapsed_s=2.5, errors=0,
            latencies_ns=([1_000_000] * 60
                          + [5_000_000] * 20
                          + [10_000_000] * 10
                          + [20_000_000] * 10
                          + [10_000_000] * 100),
            times_s=[0.1] * 100 + [2.1] * 100,
            error_times_s=[],
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["p75_ms"] for b in series],
                         [5.0, 0.0, 10.0])
        self.assertEqual([b["p50_ms"] for b in series],
                         [1.0, 0.0, 10.0])
        self.assertEqual([b["p90_ms"] for b in series],
                         [10.0, 0.0, 10.0])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn("p75 (ms) |", text)
        self.assertTrue(
            [line for line in text.splitlines()
             if line.startswith("| Second")][0]
            .endswith("p75 (ms) | p25 (ms) | p10 (ms) | p5 (ms) | p1 (ms) | p99.9 (ms) | p99.99 (ms) | p99.999 (ms) | IQR (ms) | MAD (ms) | geomean (ms) | harmonic (ms) | rms (ms) | trimean (ms) | midhinge (ms) | midrange (ms) |"))
        # Error-only seconds past the last successful op
        # (and an all-failure run) read p75 0.0/0.000.
        dead = BenchmarkResult(
            name="dead", ops=2, elapsed_s=2.5, errors=2,
            error_times_s=[0.3, 2.2],
        )
        parsed = json.loads(render_json([dead], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["p75_ms"] for b in series],
                         [0.0, 0.0, 0.0])
        text = render_markdown([dead], _workload(), "kvbench")
        self.assertIn("p75 (ms) |", text)
        # A bucket built before p75 was kept cannot derive
        # it where max differs from min (null/n/a, not a
        # fabricated 0); where max equals min every sample
        # is that value, so the p75 is exactly it.
        legacy_buckets = [
            {"second": 0, "ops": 2, "mean_ms": 1.5,
             "max_ms": 2.0, "p99_ms": 2.0, "p95_ms": 2.0,
             "p50_ms": 1.0, "min_ms": 1.0, "spread_ms": 1.0,
             "stddev_ms": 0.5, "p90_ms": 2.0},
            {"second": 1, "ops": 1, "mean_ms": 4.0,
             "max_ms": 4.0, "p99_ms": 4.0, "p95_ms": 4.0,
             "p50_ms": 4.0, "min_ms": 4.0, "spread_ms": 0.0,
             "stddev_ms": 0.0, "p90_ms": 4.0},
        ]
        legacy_cls = type(
            "LegacyResult", (BenchmarkResult,),
            {"time_series": property(
                lambda self: [dict(b) for b in legacy_buckets])})
        legacy = legacy_cls(
            name="legacy", ops=3, elapsed_s=1.5, errors=0,
            latencies_ns=[1_000_000, 2_000_000, 4_000_000],
            times_s=[0.1, 0.2, 1.1], error_times_s=[])
        parsed = json.loads(render_json([legacy], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["p75_ms"] for b in series],
                         [None, 4.0])
        rows = list(csv.DictReader(
            io.StringIO(render_csv([legacy]))))
        self.assertEqual([r["p75_ms"] for r in rows],
                         ["n/a", "4.000"])
        text = render_markdown([legacy], _workload(), "kvbench")
        self.assertIn("n/a |", text)

    def test_csv_p75_per_second(self):
        # The p75_ms column is appended after the
        # per-client p90 columns, so existing positions do
        # not move: second 0 (60 at 1 ms, 20 at 5 ms, 10
        # at 10 ms, 10 at 20 ms) reads 5.000, the stall
        # second 0.000, and the broadly slow second 2
        # 10.000.
        latencies = ([1_000_000] * 60 + [5_000_000] * 20
                     + [10_000_000] * 10 + [20_000_000] * 10
                     + [10_000_000] * 100)
        result = BenchmarkResult(
            name="cinder", ops=200, elapsed_s=2.5, errors=0,
            latencies_ns=latencies,
            times_s=[0.1] * 100 + [2.1] * 100,
            times_by_client={0: [0.1] * 100 + [2.1] * 100},
            latencies_by_client={0: latencies},
            error_times_s=[],
            error_times_by_client={0: []},
        )
        text = render_csv([result])
        header = text.splitlines()[0]
        self.assertTrue(header.endswith(
            "p90_ms,client_0_p90_ms,p75_ms,client_0_p75_ms,p25_ms,client_0_p25_ms,p10_ms,client_0_p10_ms,p5_ms,client_0_p5_ms,p1_ms,client_0_p1_ms,p99_9_ms,client_0_p99_9_ms,p99_99_ms,client_0_p99_99_ms,p99_999_ms,client_0_p99_999_ms,iqr_ms,client_0_iqr_ms,mad_ms,client_0_mad_ms,geomean_ms,client_0_geomean_ms,harmonic_ms,client_0_harmonic_ms,rms_ms,client_0_rms_ms,trimean_ms,client_0_trimean_ms,midhinge_ms,client_0_midhinge_ms,midrange_ms,client_0_midrange_ms"), header)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual([r["p75_ms"] for r in rows],
                         ["5.000", "0.000", "10.000"])
        self.assertEqual([r["p90_ms"] for r in rows],
                         ["10.000", "0.000", "10.000"])
        dead = BenchmarkResult(
            name="dead", ops=2, elapsed_s=1.5, errors=2,
            error_times_s=[0.3, 1.4],
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([dead]))))
        self.assertEqual([r["p75_ms"] for r in rows],
                         ["0.000", "0.000"])

    def test_time_series_p25_in_reports(self):
        # Overall per-second p25 (nearest-rank) in JSON
        # and Markdown alike: second 0 is 10 ops at 1 ms,
        # 20 at 5 ms and 70 at 10 ms (min 1.000, p25
        # 5.000, p50 10.000), the stall second 1 reads
        # 0.0/0.000 like
        # mean/max/p99/p95/p50/min/spread/stddev/p90/p75,
        # and second 2 is broadly slow at 10 ms
        # throughout. The p25 column is appended after
        # the per-client p75 columns.
        result = BenchmarkResult(
            name="cinder", ops=200, elapsed_s=2.5, errors=0,
            latencies_ns=([1_000_000] * 10
                          + [5_000_000] * 20
                          + [10_000_000] * 70
                          + [10_000_000] * 100),
            times_s=[0.1] * 100 + [2.1] * 100,
            error_times_s=[],
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["p25_ms"] for b in series],
                         [5.0, 0.0, 10.0])
        self.assertEqual([b["min_ms"] for b in series],
                         [1.0, 0.0, 10.0])
        self.assertEqual([b["p50_ms"] for b in series],
                         [10.0, 0.0, 10.0])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn("p25 (ms) |", text)
        self.assertTrue(
            [line for line in text.splitlines()
             if line.startswith("| Second")][0]
            .endswith("p25 (ms) | p10 (ms) | p5 (ms) | p1 (ms) | p99.9 (ms) | p99.99 (ms) | p99.999 (ms) | IQR (ms) | MAD (ms) | geomean (ms) | harmonic (ms) | rms (ms) | trimean (ms) | midhinge (ms) | midrange (ms) |"))
        # Error-only seconds past the last successful op
        # (and an all-failure run) read p25 0.0/0.000.
        dead = BenchmarkResult(
            name="dead", ops=2, elapsed_s=2.5, errors=2,
            error_times_s=[0.3, 2.2],
        )
        parsed = json.loads(render_json([dead], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["p25_ms"] for b in series],
                         [0.0, 0.0, 0.0])
        text = render_markdown([dead], _workload(), "kvbench")
        self.assertIn("p25 (ms) |", text)
        # A bucket built before p25 was kept cannot derive
        # it where max differs from min (null/n/a, not a
        # fabricated 0); where max equals min every sample
        # is that value, so the p25 is exactly it.
        legacy_buckets = [
            {"second": 0, "ops": 2, "mean_ms": 1.5,
             "max_ms": 2.0, "p99_ms": 2.0, "p95_ms": 2.0,
             "p50_ms": 1.0, "min_ms": 1.0, "spread_ms": 1.0,
             "stddev_ms": 0.5, "p90_ms": 2.0,
             "p75_ms": 2.0},
            {"second": 1, "ops": 1, "mean_ms": 4.0,
             "max_ms": 4.0, "p99_ms": 4.0, "p95_ms": 4.0,
             "p50_ms": 4.0, "min_ms": 4.0, "spread_ms": 0.0,
             "stddev_ms": 0.0, "p90_ms": 4.0,
             "p75_ms": 4.0},
        ]
        legacy_cls = type(
            "LegacyResult", (BenchmarkResult,),
            {"time_series": property(
                lambda self: [dict(b) for b in legacy_buckets])})
        legacy = legacy_cls(
            name="legacy", ops=3, elapsed_s=1.5, errors=0,
            latencies_ns=[1_000_000, 2_000_000, 4_000_000],
            times_s=[0.1, 0.2, 1.1], error_times_s=[])
        parsed = json.loads(render_json([legacy], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["p25_ms"] for b in series],
                         [None, 4.0])
        rows = list(csv.DictReader(
            io.StringIO(render_csv([legacy]))))
        self.assertEqual([r["p25_ms"] for r in rows],
                         ["n/a", "4.000"])
        text = render_markdown([legacy], _workload(), "kvbench")
        self.assertIn("n/a |", text)

    def test_csv_p25_per_second(self):
        # The p25_ms column is appended after the
        # per-client p75 columns, so existing positions do
        # not move: second 0 (10 at 1 ms, 20 at 5 ms, 70
        # at 10 ms) reads 5.000, the stall second 0.000,
        # and the broadly slow second 2 10.000.
        latencies = ([1_000_000] * 10 + [5_000_000] * 20
                     + [10_000_000] * 70
                     + [10_000_000] * 100)
        result = BenchmarkResult(
            name="cinder", ops=200, elapsed_s=2.5, errors=0,
            latencies_ns=latencies,
            times_s=[0.1] * 100 + [2.1] * 100,
            times_by_client={0: [0.1] * 100 + [2.1] * 100},
            latencies_by_client={0: latencies},
            error_times_s=[],
            error_times_by_client={0: []},
        )
        text = render_csv([result])
        header = text.splitlines()[0]
        self.assertTrue(header.endswith(
            "p75_ms,client_0_p75_ms,p25_ms,client_0_p25_ms,p10_ms,client_0_p10_ms,p5_ms,client_0_p5_ms,p1_ms,client_0_p1_ms,p99_9_ms,client_0_p99_9_ms,p99_99_ms,client_0_p99_99_ms,p99_999_ms,client_0_p99_999_ms,iqr_ms,client_0_iqr_ms,mad_ms,client_0_mad_ms,geomean_ms,client_0_geomean_ms,harmonic_ms,client_0_harmonic_ms,rms_ms,client_0_rms_ms,trimean_ms,client_0_trimean_ms,midhinge_ms,client_0_midhinge_ms,midrange_ms,client_0_midrange_ms"), header)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual([r["p25_ms"] for r in rows],
                         ["5.000", "0.000", "10.000"])
        self.assertEqual([r["p50_ms"] for r in rows],
                         ["10.000", "0.000", "10.000"])
        dead = BenchmarkResult(
            name="dead", ops=2, elapsed_s=1.5, errors=2,
            error_times_s=[0.3, 1.4],
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([dead]))))
        self.assertEqual([r["p25_ms"] for r in rows],
                         ["0.000", "0.000"])

    def test_time_series_per_op_p25_in_reports(self):
        # Per-op per-second p25 splits each second's shape
        # between the min and the p50 by op in JSON and
        # Markdown alike: second 0 SETs are 10 at 1 ms, 20
        # at 5 ms and 70 at 10 ms (p25 5.000) while GETs
        # are 100 at 2 ms (p25 2.000), neither in the stall
        # second 1 (n/a, not 0.000), only SET (4 ms, p25
        # 4.000) in second 2. The per-op p25 columns follow
        # the overall p25 column. A result built before
        # per-op completion times were kept reads null/n/a.
        result = BenchmarkResult(
            name="cinder", ops=201, elapsed_s=2.5, errors=0,
            latencies_ns=([1_000_000] * 10
                          + [5_000_000] * 20
                          + [10_000_000] * 70
                          + [2_000_000] * 100 + [4_000_000]),
            times_s=[0.1] * 200 + [2.3],
            times_by_op={"SET": [0.1] * 100 + [2.3],
                         "GET": [0.5] * 100},
            latencies_by_op={
                "SET": [1_000_000] * 10 + [5_000_000] * 20
                       + [10_000_000] * 70 + [4_000_000],
                "GET": [2_000_000] * 100},
            error_times_s=[],
            error_times_by_op={"SET": [], "GET": []},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["p25_ms_by_op"] for b in series],
                         [{"SET": 5.0, "GET": 2.0},
                          {"SET": None, "GET": None},
                          {"SET": 4.0, "GET": None}])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn(
            "p25 (ms) | SET p25 (ms) | GET p25 (ms) |", text)
        self.assertTrue(
            [line for line in text.splitlines()
             if line.startswith("| Second")][0]
            .endswith("GET p25 (ms) | p10 (ms) | SET p10 (ms) | GET p10 (ms) | p5 (ms) | SET p5 (ms) | GET p5 (ms) | p1 (ms) | SET p1 (ms) | GET p1 (ms) | p99.9 (ms) | SET p99.9 (ms) | GET p99.9 (ms) | p99.99 (ms) | SET p99.99 (ms) | GET p99.99 (ms) | p99.999 (ms) | SET p99.999 (ms) | GET p99.999 (ms) | IQR (ms) | SET IQR (ms) | GET IQR (ms) | MAD (ms) | SET MAD (ms) | GET MAD (ms) | geomean (ms) | SET geomean (ms) | GET geomean (ms) | harmonic (ms) | SET harmonic (ms) | GET harmonic (ms) | rms (ms) | SET rms (ms) | GET rms (ms) | trimean (ms) | SET trimean (ms) | GET trimean (ms) | midhinge (ms) | SET midhinge (ms) | GET midhinge (ms) | midrange (ms) | SET midrange (ms) | GET midrange (ms) |"))
        self.assertIn("5.000 | 2.000 |", text)
        legacy = BenchmarkResult(
            name="legacy", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
        )
        parsed = json.loads(render_json([legacy], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["p25_ms_by_op"] for b in series],
                         [None])

    def test_csv_per_op_p25_per_second(self):
        # The set_p25_ms/get_p25_ms columns are appended
        # after the overall p25_ms column, so existing
        # positions do not move; an op that completed
        # nothing that second reads n/a, as does a result
        # built before per-op completion times were kept.
        result = BenchmarkResult(
            name="cinder", ops=201, elapsed_s=2.5, errors=0,
            latencies_ns=([1_000_000] * 10
                          + [5_000_000] * 20
                          + [10_000_000] * 70
                          + [2_000_000] * 100 + [4_000_000]),
            times_s=[0.1] * 200 + [2.3],
            times_by_op={"SET": [0.1] * 100 + [2.3],
                         "GET": [0.5] * 100},
            latencies_by_op={
                "SET": [1_000_000] * 10 + [5_000_000] * 20
                       + [10_000_000] * 70 + [4_000_000],
                "GET": [2_000_000] * 100},
            error_times_s=[],
            error_times_by_op={"SET": [], "GET": []},
        )
        text = render_csv([result])
        header = text.splitlines()[0]
        self.assertTrue(header.endswith(
            "p25_ms,set_p25_ms,get_p25_ms,p10_ms,set_p10_ms,get_p10_ms,p5_ms,set_p5_ms,get_p5_ms,p1_ms,set_p1_ms,get_p1_ms,p99_9_ms,set_p99_9_ms,get_p99_9_ms,p99_99_ms,set_p99_99_ms,get_p99_99_ms,p99_999_ms,set_p99_999_ms,get_p99_999_ms,iqr_ms,set_iqr_ms,get_iqr_ms,mad_ms,set_mad_ms,get_mad_ms,geomean_ms,set_geomean_ms,get_geomean_ms,harmonic_ms,set_harmonic_ms,get_harmonic_ms,rms_ms,set_rms_ms,get_rms_ms,trimean_ms,set_trimean_ms,get_trimean_ms,midhinge_ms,set_midhinge_ms,get_midhinge_ms,midrange_ms,set_midrange_ms,get_midrange_ms"), header)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual([r["set_p25_ms"] for r in rows],
                         ["5.000", "n/a", "4.000"])
        self.assertEqual([r["get_p25_ms"] for r in rows],
                         ["2.000", "n/a", "n/a"])
        legacy = BenchmarkResult(
            name="legacy", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
            error_times_by_op={"SET": []},
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([legacy]))))
        self.assertEqual([r["set_p25_ms"] for r in rows],
                         ["n/a"])

    def test_time_series_per_op_p90_in_reports(self):
        # Per-op per-second p90 splits each second's shape
        # between the p50 and the p95 by op in JSON and
        # Markdown alike: second 0 SETs are 80 at 1 ms, 10
        # at 5 ms and 10 at 10 ms (p90 5.000) while GETs are
        # 100 at 2 ms (p90 2.000), neither in the stall
        # second 1 (n/a, not 0.000), only SET (4 ms, p90
        # 4.000) in second 2. The per-op p90 columns follow
        # the overall p90 column. A result built before
        # per-op completion times were kept reads null/n/a.
        result = BenchmarkResult(
            name="cinder", ops=201, elapsed_s=2.5, errors=0,
            latencies_ns=([1_000_000] * 80
                          + [5_000_000] * 10
                          + [10_000_000] * 10
                          + [2_000_000] * 100 + [4_000_000]),
            times_s=[0.1] * 200 + [2.3],
            times_by_op={"SET": [0.1] * 100 + [2.3],
                         "GET": [0.5] * 100},
            latencies_by_op={
                "SET": [1_000_000] * 80 + [5_000_000] * 10
                       + [10_000_000] * 10 + [4_000_000],
                "GET": [2_000_000] * 100},
            error_times_s=[],
            error_times_by_op={"SET": [], "GET": []},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["p90_ms_by_op"] for b in series],
                         [{"SET": 5.0, "GET": 2.0},
                          {"SET": None, "GET": None},
                          {"SET": 4.0, "GET": None}])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn("p90 (ms) | SET p90 (ms) | GET p90 (ms) |",
                      text)
        self.assertIn("5.000 | 2.000 |", text)
        legacy = BenchmarkResult(
            name="legacy", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
        )
        parsed = json.loads(render_json([legacy], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["p90_ms_by_op"] for b in series],
                         [None])

    def test_csv_per_op_p90_per_second(self):
        # The set_p90_ms/get_p90_ms columns are appended
        # after the overall p90_ms column, so existing
        # positions do not move; an op that completed
        # nothing that second reads n/a, as does a result
        # built before per-op completion times were kept.
        result = BenchmarkResult(
            name="cinder", ops=201, elapsed_s=2.5, errors=0,
            latencies_ns=([1_000_000] * 80
                          + [5_000_000] * 10
                          + [10_000_000] * 10
                          + [2_000_000] * 100 + [4_000_000]),
            times_s=[0.1] * 200 + [2.3],
            times_by_op={"SET": [0.1] * 100 + [2.3],
                         "GET": [0.5] * 100},
            latencies_by_op={
                "SET": [1_000_000] * 80 + [5_000_000] * 10
                       + [10_000_000] * 10 + [4_000_000],
                "GET": [2_000_000] * 100},
            error_times_s=[],
            error_times_by_op={"SET": [], "GET": []},
        )
        text = render_csv([result])
        header = text.splitlines()[0]
        self.assertTrue(header.endswith(
            "p90_ms,set_p90_ms,get_p90_ms,p75_ms,set_p75_ms,get_p75_ms,p25_ms,set_p25_ms,get_p25_ms,p10_ms,set_p10_ms,get_p10_ms,p5_ms,set_p5_ms,get_p5_ms,p1_ms,set_p1_ms,get_p1_ms,p99_9_ms,set_p99_9_ms,get_p99_9_ms,p99_99_ms,set_p99_99_ms,get_p99_99_ms,p99_999_ms,set_p99_999_ms,get_p99_999_ms,iqr_ms,set_iqr_ms,get_iqr_ms,mad_ms,set_mad_ms,get_mad_ms,geomean_ms,set_geomean_ms,get_geomean_ms,harmonic_ms,set_harmonic_ms,get_harmonic_ms,rms_ms,set_rms_ms,get_rms_ms,trimean_ms,set_trimean_ms,get_trimean_ms,midhinge_ms,set_midhinge_ms,get_midhinge_ms,midrange_ms,set_midrange_ms,get_midrange_ms"), header)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual([r["set_p90_ms"] for r in rows],
                         ["5.000", "n/a", "4.000"])
        self.assertEqual([r["get_p90_ms"] for r in rows],
                         ["2.000", "n/a", "n/a"])
        legacy = BenchmarkResult(
            name="legacy", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
            error_times_by_op={"SET": []},
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([legacy]))))
        self.assertEqual([r["set_p90_ms"] for r in rows],
                         ["n/a"])

    def test_time_series_per_client_p90_in_reports(self):
        # Per-client per-second p90 splits each second's
        # shape between the p50 and the p95 by client in
        # JSON and Markdown alike: second 0 client 0 is 80
        # at 1 ms, 10 at 5 ms and 10 at 10 ms (p90 5.000)
        # while client 1 is 100 at 2 ms (p90 2.000),
        # neither in the stall second 1 (n/a, not 0.000),
        # only client 0 (4 ms, p90 4.000) in second 2. The
        # per-client p90 columns follow the per-op p90
        # columns. A result built before per-client
        # completion times were kept reads null/n/a.
        result = BenchmarkResult(
            name="cinder", ops=201, elapsed_s=2.5, errors=0,
            latencies_ns=([1_000_000] * 80
                          + [5_000_000] * 10
                          + [10_000_000] * 10
                          + [2_000_000] * 100 + [4_000_000]),
            times_s=[0.1] * 200 + [2.3],
            times_by_client={0: [0.1] * 100 + [2.3],
                             1: [0.5] * 100},
            latencies_by_client={
                0: [1_000_000] * 80 + [5_000_000] * 10
                   + [10_000_000] * 10 + [4_000_000],
                1: [2_000_000] * 100},
            error_times_s=[],
            error_times_by_client={0: [], 1: []},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["p90_ms_by_client"] for b in series],
                         [{"0": 5.0, "1": 2.0},
                          {"0": None, "1": None},
                          {"0": 4.0, "1": None}])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn(
            "Client 0 p90 (ms) | Client 1 p90 (ms) |", text)
        self.assertIn("5.000 | 2.000 |", text)
        legacy = BenchmarkResult(
            name="legacy", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
        )
        parsed = json.loads(render_json([legacy], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["p90_ms_by_client"] for b in series],
                         [None])

    def test_csv_per_client_p90_per_second(self):
        # The client_0_p90_ms/client_1_p90_ms columns are
        # appended after the per-op p90 columns, so
        # existing positions do not move; a client that
        # completed nothing that second reads n/a, as does
        # a result built before per-client completion
        # times were kept.
        result = BenchmarkResult(
            name="cinder", ops=201, elapsed_s=2.5, errors=0,
            latencies_ns=([1_000_000] * 80
                          + [5_000_000] * 10
                          + [10_000_000] * 10
                          + [2_000_000] * 100 + [4_000_000]),
            times_s=[0.1] * 200 + [2.3],
            times_by_client={0: [0.1] * 100 + [2.3],
                             1: [0.5] * 100},
            latencies_by_client={
                0: [1_000_000] * 80 + [5_000_000] * 10
                   + [10_000_000] * 10 + [4_000_000],
                1: [2_000_000] * 100},
            error_times_s=[],
            error_times_by_client={0: [], 1: []},
        )
        text = render_csv([result])
        header = text.splitlines()[0]
        self.assertTrue(header.endswith(
            "p90_ms,client_0_p90_ms,client_1_p90_ms,p75_ms,client_0_p75_ms,client_1_p75_ms,p25_ms,client_0_p25_ms,client_1_p25_ms,p10_ms,client_0_p10_ms,client_1_p10_ms,p5_ms,client_0_p5_ms,client_1_p5_ms,p1_ms,client_0_p1_ms,client_1_p1_ms,p99_9_ms,client_0_p99_9_ms,client_1_p99_9_ms,p99_99_ms,client_0_p99_99_ms,client_1_p99_99_ms,p99_999_ms,client_0_p99_999_ms,client_1_p99_999_ms,iqr_ms,client_0_iqr_ms,client_1_iqr_ms,mad_ms,client_0_mad_ms,client_1_mad_ms,geomean_ms,client_0_geomean_ms,client_1_geomean_ms,harmonic_ms,client_0_harmonic_ms,client_1_harmonic_ms,rms_ms,client_0_rms_ms,client_1_rms_ms,trimean_ms,client_0_trimean_ms,client_1_trimean_ms,midhinge_ms,client_0_midhinge_ms,client_1_midhinge_ms,midrange_ms,client_0_midrange_ms,client_1_midrange_ms"), header)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual([r["client_0_p90_ms"] for r in rows],
                         ["5.000", "n/a", "4.000"])
        self.assertEqual([r["client_1_p90_ms"] for r in rows],
                         ["2.000", "n/a", "n/a"])
        legacy = BenchmarkResult(
            name="legacy", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
            error_times_by_client={0: []},
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([legacy]))))
        self.assertEqual([r["client_0_p90_ms"] for r in rows],
                         ["n/a"])

    def test_time_series_per_op_p75_in_reports(self):
        # Per-op per-second p75 splits each second's shape
        # between the p50 and the p90 by op in JSON and
        # Markdown alike: second 0 SETs are 60 at 1 ms, 20
        # at 5 ms, 10 at 10 ms and 10 at 20 ms (p75 5.000)
        # while GETs are 100 at 2 ms (p75 2.000), neither
        # in the stall second 1 (n/a, not 0.000), only SET
        # (4 ms, p75 4.000) in second 2. The per-op p75
        # columns follow the overall p75 column. A result
        # built before per-op completion times were kept
        # reads null/n/a.
        result = BenchmarkResult(
            name="cinder", ops=201, elapsed_s=2.5, errors=0,
            latencies_ns=([1_000_000] * 60
                          + [5_000_000] * 20
                          + [10_000_000] * 10
                          + [20_000_000] * 10
                          + [2_000_000] * 100 + [4_000_000]),
            times_s=[0.1] * 200 + [2.3],
            times_by_op={"SET": [0.1] * 100 + [2.3],
                         "GET": [0.5] * 100},
            latencies_by_op={
                "SET": [1_000_000] * 60 + [5_000_000] * 20
                       + [10_000_000] * 10
                       + [20_000_000] * 10 + [4_000_000],
                "GET": [2_000_000] * 100},
            error_times_s=[],
            error_times_by_op={"SET": [], "GET": []},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["p75_ms_by_op"] for b in series],
                         [{"SET": 5.0, "GET": 2.0},
                          {"SET": None, "GET": None},
                          {"SET": 4.0, "GET": None}])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn(
            "p75 (ms) | SET p75 (ms) | GET p75 (ms) |", text)
        self.assertTrue(
            [line for line in text.splitlines()
             if line.startswith("| Second")][0]
            .endswith("GET p75 (ms) | p25 (ms) | SET p25 (ms) | GET p25 (ms) | p10 (ms) | SET p10 (ms) | GET p10 (ms) | p5 (ms) | SET p5 (ms) | GET p5 (ms) | p1 (ms) | SET p1 (ms) | GET p1 (ms) | p99.9 (ms) | SET p99.9 (ms) | GET p99.9 (ms) | p99.99 (ms) | SET p99.99 (ms) | GET p99.99 (ms) | p99.999 (ms) | SET p99.999 (ms) | GET p99.999 (ms) | IQR (ms) | SET IQR (ms) | GET IQR (ms) | MAD (ms) | SET MAD (ms) | GET MAD (ms) | geomean (ms) | SET geomean (ms) | GET geomean (ms) | harmonic (ms) | SET harmonic (ms) | GET harmonic (ms) | rms (ms) | SET rms (ms) | GET rms (ms) | trimean (ms) | SET trimean (ms) | GET trimean (ms) | midhinge (ms) | SET midhinge (ms) | GET midhinge (ms) | midrange (ms) | SET midrange (ms) | GET midrange (ms) |"))
        self.assertIn("5.000 | 2.000 |", text)
        legacy = BenchmarkResult(
            name="legacy", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
        )
        parsed = json.loads(render_json([legacy], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["p75_ms_by_op"] for b in series],
                         [None])

    def test_csv_per_op_p75_per_second(self):
        # The set_p75_ms/get_p75_ms columns are appended
        # after the overall p75_ms column, so existing
        # positions do not move; an op that completed
        # nothing that second reads n/a, as does a result
        # built before per-op completion times were kept.
        result = BenchmarkResult(
            name="cinder", ops=201, elapsed_s=2.5, errors=0,
            latencies_ns=([1_000_000] * 60
                          + [5_000_000] * 20
                          + [10_000_000] * 10
                          + [20_000_000] * 10
                          + [2_000_000] * 100 + [4_000_000]),
            times_s=[0.1] * 200 + [2.3],
            times_by_op={"SET": [0.1] * 100 + [2.3],
                         "GET": [0.5] * 100},
            latencies_by_op={
                "SET": [1_000_000] * 60 + [5_000_000] * 20
                       + [10_000_000] * 10
                       + [20_000_000] * 10 + [4_000_000],
                "GET": [2_000_000] * 100},
            error_times_s=[],
            error_times_by_op={"SET": [], "GET": []},
        )
        text = render_csv([result])
        header = text.splitlines()[0]
        self.assertTrue(header.endswith(
            "p75_ms,set_p75_ms,get_p75_ms,p25_ms,set_p25_ms,get_p25_ms,p10_ms,set_p10_ms,get_p10_ms,p5_ms,set_p5_ms,get_p5_ms,p1_ms,set_p1_ms,get_p1_ms,p99_9_ms,set_p99_9_ms,get_p99_9_ms,p99_99_ms,set_p99_99_ms,get_p99_99_ms,p99_999_ms,set_p99_999_ms,get_p99_999_ms,iqr_ms,set_iqr_ms,get_iqr_ms,mad_ms,set_mad_ms,get_mad_ms,geomean_ms,set_geomean_ms,get_geomean_ms,harmonic_ms,set_harmonic_ms,get_harmonic_ms,rms_ms,set_rms_ms,get_rms_ms,trimean_ms,set_trimean_ms,get_trimean_ms,midhinge_ms,set_midhinge_ms,get_midhinge_ms,midrange_ms,set_midrange_ms,get_midrange_ms"), header)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual([r["set_p75_ms"] for r in rows],
                         ["5.000", "n/a", "4.000"])
        self.assertEqual([r["get_p75_ms"] for r in rows],
                         ["2.000", "n/a", "n/a"])
        legacy = BenchmarkResult(
            name="legacy", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
            error_times_by_op={"SET": []},
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([legacy]))))
        self.assertEqual([r["set_p75_ms"] for r in rows],
                         ["n/a"])

    def test_time_series_per_client_p75_in_reports(self):
        # Per-client per-second p75 splits each second's
        # shape between the p50 and the p90 by client in
        # JSON and Markdown alike: second 0 client 0 is 60
        # at 1 ms, 20 at 5 ms, 10 at 10 ms and 10 at 20 ms
        # (p75 5.000) while client 1 is 100 at 2 ms (p75
        # 2.000), neither in the stall second 1 (n/a, not
        # 0.000), only client 0 (4 ms, p75 4.000) in second
        # 2. The per-client p75 columns follow the per-op
        # p75 columns. A result built before per-client
        # completion times were kept reads null/n/a.
        result = BenchmarkResult(
            name="cinder", ops=201, elapsed_s=2.5, errors=0,
            latencies_ns=([1_000_000] * 60
                          + [5_000_000] * 20
                          + [10_000_000] * 10
                          + [20_000_000] * 10
                          + [2_000_000] * 100 + [4_000_000]),
            times_s=[0.1] * 200 + [2.3],
            times_by_client={0: [0.1] * 100 + [2.3],
                             1: [0.5] * 100},
            latencies_by_client={
                0: [1_000_000] * 60 + [5_000_000] * 20
                   + [10_000_000] * 10 + [20_000_000] * 10
                   + [4_000_000],
                1: [2_000_000] * 100},
            error_times_s=[],
            error_times_by_client={0: [], 1: []},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["p75_ms_by_client"] for b in series],
                         [{"0": 5.0, "1": 2.0},
                          {"0": None, "1": None},
                          {"0": 4.0, "1": None}])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn(
            "Client 0 p75 (ms) | Client 1 p75 (ms) |", text)
        self.assertTrue(
            [line for line in text.splitlines()
             if line.startswith("| Second")][0]
            .endswith("Client 1 p75 (ms) | p25 (ms) | "
                      "Client 0 p25 (ms) | "
                      "Client 1 p25 (ms) | p10 (ms) | "
                      "Client 0 p10 (ms) | "
                      "Client 1 p10 (ms) | p5 (ms) | "
                      "Client 0 p5 (ms) | "
                      "Client 1 p5 (ms) | p1 (ms) | "
                      "Client 0 p1 (ms) | Client 1 p1 (ms) | p99.9 (ms) | Client 0 p99.9 (ms) | Client 1 p99.9 (ms) | p99.99 (ms) | Client 0 p99.99 (ms) | Client 1 p99.99 (ms) | p99.999 (ms) | Client 0 p99.999 (ms) | Client 1 p99.999 (ms) | IQR (ms) | Client 0 IQR (ms) | Client 1 IQR (ms) | MAD (ms) | Client 0 MAD (ms) | Client 1 MAD (ms) | geomean (ms) | Client 0 geomean (ms) | Client 1 geomean (ms) | harmonic (ms) | Client 0 harmonic (ms) | Client 1 harmonic (ms) | rms (ms) | Client 0 rms (ms) | Client 1 rms (ms) | trimean (ms) | Client 0 trimean (ms) | Client 1 trimean (ms) | midhinge (ms) | Client 0 midhinge (ms) | Client 1 midhinge (ms) | midrange (ms) | Client 0 midrange (ms) | Client 1 midrange (ms) |"))
        self.assertIn("5.000 | 2.000 |", text)
        legacy = BenchmarkResult(
            name="legacy", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
        )
        parsed = json.loads(render_json([legacy], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["p75_ms_by_client"] for b in series],
                         [None])

    def test_csv_per_client_p75_per_second(self):
        # The client_0_p75_ms/client_1_p75_ms columns are
        # appended after the per-op p75 columns, so
        # existing positions do not move; a client that
        # completed nothing that second reads n/a, as does
        # a result built before per-client completion
        # times were kept.
        result = BenchmarkResult(
            name="cinder", ops=201, elapsed_s=2.5, errors=0,
            latencies_ns=([1_000_000] * 60
                          + [5_000_000] * 20
                          + [10_000_000] * 10
                          + [20_000_000] * 10
                          + [2_000_000] * 100 + [4_000_000]),
            times_s=[0.1] * 200 + [2.3],
            times_by_client={0: [0.1] * 100 + [2.3],
                             1: [0.5] * 100},
            latencies_by_client={
                0: [1_000_000] * 60 + [5_000_000] * 20
                   + [10_000_000] * 10 + [20_000_000] * 10
                   + [4_000_000],
                1: [2_000_000] * 100},
            error_times_s=[],
            error_times_by_client={0: [], 1: []},
        )
        text = render_csv([result])
        header = text.splitlines()[0]
        self.assertTrue(header.endswith(
            "p75_ms,client_0_p75_ms,client_1_p75_ms,p25_ms,client_0_p25_ms,client_1_p25_ms,p10_ms,client_0_p10_ms,client_1_p10_ms,p5_ms,client_0_p5_ms,client_1_p5_ms,p1_ms,client_0_p1_ms,client_1_p1_ms,p99_9_ms,client_0_p99_9_ms,client_1_p99_9_ms,p99_99_ms,client_0_p99_99_ms,client_1_p99_99_ms,p99_999_ms,client_0_p99_999_ms,client_1_p99_999_ms,iqr_ms,client_0_iqr_ms,client_1_iqr_ms,mad_ms,client_0_mad_ms,client_1_mad_ms,geomean_ms,client_0_geomean_ms,client_1_geomean_ms,harmonic_ms,client_0_harmonic_ms,client_1_harmonic_ms,rms_ms,client_0_rms_ms,client_1_rms_ms,trimean_ms,client_0_trimean_ms,client_1_trimean_ms,midhinge_ms,client_0_midhinge_ms,client_1_midhinge_ms,midrange_ms,client_0_midrange_ms,client_1_midrange_ms"), header)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual([r["client_0_p75_ms"] for r in rows],
                         ["5.000", "n/a", "4.000"])
        self.assertEqual([r["client_1_p75_ms"] for r in rows],
                         ["2.000", "n/a", "n/a"])
        legacy = BenchmarkResult(
            name="legacy", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
            error_times_by_client={0: []},
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([legacy]))))
        self.assertEqual([r["client_0_p75_ms"] for r in rows],
                         ["n/a"])

    def test_time_series_per_client_p25_in_reports(self):
        # Per-client per-second p25 splits each second's
        # shape between the min and the p50 by client in
        # JSON and Markdown alike: second 0 client 0 is 10
        # at 1 ms, 20 at 5 ms and 70 at 10 ms (p25 5.000)
        # while client 1 is 100 at 2 ms (p25 2.000),
        # neither in the stall second 1 (n/a, not 0.000),
        # only client 0 (4 ms, p25 4.000) in second 2. The
        # per-client p25 columns follow the per-op p25
        # columns. A result built before per-client
        # completion times were kept reads null/n/a.
        result = BenchmarkResult(
            name="cinder", ops=201, elapsed_s=2.5, errors=0,
            latencies_ns=([1_000_000] * 10
                          + [5_000_000] * 20
                          + [10_000_000] * 70
                          + [2_000_000] * 100 + [4_000_000]),
            times_s=[0.1] * 200 + [2.3],
            times_by_client={0: [0.1] * 100 + [2.3],
                             1: [0.5] * 100},
            latencies_by_client={
                0: [1_000_000] * 10 + [5_000_000] * 20
                   + [10_000_000] * 70 + [4_000_000],
                1: [2_000_000] * 100},
            error_times_s=[],
            error_times_by_client={0: [], 1: []},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["p25_ms_by_client"] for b in series],
                         [{"0": 5.0, "1": 2.0},
                          {"0": None, "1": None},
                          {"0": 4.0, "1": None}])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn(
            "Client 0 p25 (ms) | Client 1 p25 (ms) |", text)
        self.assertTrue(
            [line for line in text.splitlines()
             if line.startswith("| Second")][0]
            .endswith("Client 1 p25 (ms) | p10 (ms) | "
                      "Client 0 p10 (ms) | "
                      "Client 1 p10 (ms) | p5 (ms) | "
                      "Client 0 p5 (ms) | "
                      "Client 1 p5 (ms) | p1 (ms) | "
                      "Client 0 p1 (ms) | Client 1 p1 (ms) | p99.9 (ms) | Client 0 p99.9 (ms) | Client 1 p99.9 (ms) | p99.99 (ms) | Client 0 p99.99 (ms) | Client 1 p99.99 (ms) | p99.999 (ms) | Client 0 p99.999 (ms) | Client 1 p99.999 (ms) | IQR (ms) | Client 0 IQR (ms) | Client 1 IQR (ms) | MAD (ms) | Client 0 MAD (ms) | Client 1 MAD (ms) | geomean (ms) | Client 0 geomean (ms) | Client 1 geomean (ms) | harmonic (ms) | Client 0 harmonic (ms) | Client 1 harmonic (ms) | rms (ms) | Client 0 rms (ms) | Client 1 rms (ms) | trimean (ms) | Client 0 trimean (ms) | Client 1 trimean (ms) | midhinge (ms) | Client 0 midhinge (ms) | Client 1 midhinge (ms) | midrange (ms) | Client 0 midrange (ms) | Client 1 midrange (ms) |"))
        self.assertIn("5.000 | 2.000 |", text)
        legacy = BenchmarkResult(
            name="legacy", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
        )
        parsed = json.loads(render_json([legacy], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["p25_ms_by_client"] for b in series],
                         [None])

    def test_csv_per_client_p25_per_second(self):
        # The client_0_p25_ms/client_1_p25_ms columns are
        # appended after the per-op p25 columns, so
        # existing positions do not move; a client that
        # completed nothing that second reads n/a, as does
        # a result built before per-client completion
        # times were kept.
        result = BenchmarkResult(
            name="cinder", ops=201, elapsed_s=2.5, errors=0,
            latencies_ns=([1_000_000] * 10
                          + [5_000_000] * 20
                          + [10_000_000] * 70
                          + [2_000_000] * 100 + [4_000_000]),
            times_s=[0.1] * 200 + [2.3],
            times_by_client={0: [0.1] * 100 + [2.3],
                             1: [0.5] * 100},
            latencies_by_client={
                0: [1_000_000] * 10 + [5_000_000] * 20
                   + [10_000_000] * 70 + [4_000_000],
                1: [2_000_000] * 100},
            error_times_s=[],
            error_times_by_client={0: [], 1: []},
        )
        text = render_csv([result])
        header = text.splitlines()[0]
        self.assertTrue(header.endswith(
            "p25_ms,client_0_p25_ms,client_1_p25_ms,p10_ms,client_0_p10_ms,client_1_p10_ms,p5_ms,client_0_p5_ms,client_1_p5_ms,p1_ms,client_0_p1_ms,client_1_p1_ms,p99_9_ms,client_0_p99_9_ms,client_1_p99_9_ms,p99_99_ms,client_0_p99_99_ms,client_1_p99_99_ms,p99_999_ms,client_0_p99_999_ms,client_1_p99_999_ms,iqr_ms,client_0_iqr_ms,client_1_iqr_ms,mad_ms,client_0_mad_ms,client_1_mad_ms,geomean_ms,client_0_geomean_ms,client_1_geomean_ms,harmonic_ms,client_0_harmonic_ms,client_1_harmonic_ms,rms_ms,client_0_rms_ms,client_1_rms_ms,trimean_ms,client_0_trimean_ms,client_1_trimean_ms,midhinge_ms,client_0_midhinge_ms,client_1_midhinge_ms,midrange_ms,client_0_midrange_ms,client_1_midrange_ms"), header)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual([r["client_0_p25_ms"] for r in rows],
                         ["5.000", "n/a", "4.000"])
        self.assertEqual([r["client_1_p25_ms"] for r in rows],
                         ["2.000", "n/a", "n/a"])
        legacy = BenchmarkResult(
            name="legacy", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
            error_times_by_client={0: []},
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([legacy]))))
        self.assertEqual([r["client_0_p25_ms"] for r in rows],
                         ["n/a"])

    def test_time_series_p10_in_reports(self):
        # Overall per-second p10 (nearest-rank) in JSON
        # and Markdown alike: second 0 is 5 ops at 1 ms,
        # 10 at 3 ms and 85 at 10 ms (min 1.000, p10
        # 3.000, p25 10.000), the stall second 1 reads
        # 0.0/0.000 like
        # mean/max/p99/p95/p50/min/spread/stddev/p90/p75/p25,
        # and second 2 is broadly slow at 10 ms
        # throughout. The final p10 column is appended
        # after the per-client p25 columns.
        result = BenchmarkResult(
            name="cinder", ops=200, elapsed_s=2.5, errors=0,
            latencies_ns=([1_000_000] * 5
                          + [3_000_000] * 10
                          + [10_000_000] * 85
                          + [10_000_000] * 100),
            times_s=[0.1] * 100 + [2.1] * 100,
            error_times_s=[],
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["p10_ms"] for b in series],
                         [3.0, 0.0, 10.0])
        self.assertEqual([b["min_ms"] for b in series],
                         [1.0, 0.0, 10.0])
        self.assertEqual([b["p25_ms"] for b in series],
                         [10.0, 0.0, 10.0])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn("p10 (ms) |", text)
        self.assertTrue(
            [line for line in text.splitlines()
             if line.startswith("| Second")][0]
            .endswith("p10 (ms) | p5 (ms) | p1 (ms) | p99.9 (ms) | p99.99 (ms) | p99.999 (ms) | IQR (ms) | MAD (ms) | geomean (ms) | harmonic (ms) | rms (ms) | trimean (ms) | midhinge (ms) | midrange (ms) |"))
        # Error-only seconds past the last successful op
        # (and an all-failure run) read p10 0.0/0.000.
        dead = BenchmarkResult(
            name="dead", ops=2, elapsed_s=2.5, errors=2,
            error_times_s=[0.3, 2.2],
        )
        parsed = json.loads(render_json([dead], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["p10_ms"] for b in series],
                         [0.0, 0.0, 0.0])
        text = render_markdown([dead], _workload(), "kvbench")
        self.assertIn("p10 (ms) |", text)
        # A bucket built before p10 was kept cannot derive
        # it where max differs from min (null/n/a, not a
        # fabricated 0); where max equals min every sample
        # is that value, so the p10 is exactly it.
        legacy_buckets = [
            {"second": 0, "ops": 2, "mean_ms": 1.5,
             "max_ms": 2.0, "p99_ms": 2.0, "p95_ms": 2.0,
             "p50_ms": 1.0, "min_ms": 1.0, "spread_ms": 1.0,
             "stddev_ms": 0.5, "p90_ms": 2.0,
             "p75_ms": 2.0, "p25_ms": 1.0},
            {"second": 1, "ops": 1, "mean_ms": 4.0,
             "max_ms": 4.0, "p99_ms": 4.0, "p95_ms": 4.0,
             "p50_ms": 4.0, "min_ms": 4.0, "spread_ms": 0.0,
             "stddev_ms": 0.0, "p90_ms": 4.0,
             "p75_ms": 4.0, "p25_ms": 4.0},
        ]
        legacy_cls = type(
            "LegacyResult", (BenchmarkResult,),
            {"time_series": property(
                lambda self: [dict(b) for b in legacy_buckets])})
        legacy = legacy_cls(
            name="legacy", ops=3, elapsed_s=1.5, errors=0,
            latencies_ns=[1_000_000, 2_000_000, 4_000_000],
            times_s=[0.1, 0.2, 1.1], error_times_s=[])
        parsed = json.loads(render_json([legacy], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["p10_ms"] for b in series],
                         [None, 4.0])
        rows = list(csv.DictReader(
            io.StringIO(render_csv([legacy]))))
        self.assertEqual([r["p10_ms"] for r in rows],
                         ["n/a", "4.000"])
        text = render_markdown([legacy], _workload(), "kvbench")
        self.assertIn("n/a |", text)

    def test_csv_p10_per_second(self):
        # The final p10_ms column is appended after the
        # per-client p25 columns, so existing positions do
        # not move: second 0 (5 at 1 ms, 10 at 3 ms, 85
        # at 10 ms) reads 3.000, the stall second 0.000,
        # and the broadly slow second 2 10.000.
        latencies = ([1_000_000] * 5 + [3_000_000] * 10
                     + [10_000_000] * 85
                     + [10_000_000] * 100)
        result = BenchmarkResult(
            name="cinder", ops=200, elapsed_s=2.5, errors=0,
            latencies_ns=latencies,
            times_s=[0.1] * 100 + [2.1] * 100,
            times_by_client={0: [0.1] * 100 + [2.1] * 100},
            latencies_by_client={0: latencies},
            error_times_s=[],
            error_times_by_client={0: []},
        )
        text = render_csv([result])
        header = text.splitlines()[0]
        self.assertTrue(header.endswith(
            "p25_ms,client_0_p25_ms,p10_ms,client_0_p10_ms,p5_ms,client_0_p5_ms,p1_ms,client_0_p1_ms,p99_9_ms,client_0_p99_9_ms,p99_99_ms,client_0_p99_99_ms,p99_999_ms,client_0_p99_999_ms,iqr_ms,client_0_iqr_ms,mad_ms,client_0_mad_ms,geomean_ms,client_0_geomean_ms,harmonic_ms,client_0_harmonic_ms,rms_ms,client_0_rms_ms,trimean_ms,client_0_trimean_ms,midhinge_ms,client_0_midhinge_ms,midrange_ms,client_0_midrange_ms"), header)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual([r["p10_ms"] for r in rows],
                         ["3.000", "0.000", "10.000"])
        self.assertEqual([r["p25_ms"] for r in rows],
                         ["10.000", "0.000", "10.000"])
        dead = BenchmarkResult(
            name="dead", ops=2, elapsed_s=1.5, errors=2,
            error_times_s=[0.3, 1.4],
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([dead]))))
        self.assertEqual([r["p10_ms"] for r in rows],
                         ["0.000", "0.000"])

    def test_time_series_per_op_p10_in_reports(self):
        # Per-op per-second p10 splits each second's shape
        # between the min and the p25 by op in JSON and
        # Markdown alike: second 0 SETs are 5 at 1 ms, 10
        # at 3 ms and 85 at 10 ms (p10 3.000) while GETs
        # are 100 at 2 ms (p10 2.000), neither in the stall
        # second 1 (n/a, not 0.000), only SET (4 ms, p10
        # 4.000) in second 2. The per-op p10 columns follow
        # the overall p10 column. A result built before
        # per-op completion times were kept reads null/n/a.
        result = BenchmarkResult(
            name="cinder", ops=201, elapsed_s=2.5, errors=0,
            latencies_ns=([1_000_000] * 5
                          + [3_000_000] * 10
                          + [10_000_000] * 85
                          + [2_000_000] * 100 + [4_000_000]),
            times_s=[0.1] * 200 + [2.3],
            times_by_op={"SET": [0.1] * 100 + [2.3],
                         "GET": [0.5] * 100},
            latencies_by_op={
                "SET": [1_000_000] * 5 + [3_000_000] * 10
                       + [10_000_000] * 85 + [4_000_000],
                "GET": [2_000_000] * 100},
            error_times_s=[],
            error_times_by_op={"SET": [], "GET": []},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["p10_ms_by_op"] for b in series],
                         [{"SET": 3.0, "GET": 2.0},
                          {"SET": None, "GET": None},
                          {"SET": 4.0, "GET": None}])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn(
            "p10 (ms) | SET p10 (ms) | GET p10 (ms) |", text)
        self.assertTrue(
            [line for line in text.splitlines()
             if line.startswith("| Second")][0]
            .endswith("GET p10 (ms) | p5 (ms) | SET p5 (ms) | "
                      "GET p5 (ms) | p1 (ms) | SET p1 (ms) | GET p1 (ms) | p99.9 (ms) | SET p99.9 (ms) | GET p99.9 (ms) | p99.99 (ms) | SET p99.99 (ms) | GET p99.99 (ms) | p99.999 (ms) | SET p99.999 (ms) | GET p99.999 (ms) | IQR (ms) | SET IQR (ms) | GET IQR (ms) | MAD (ms) | SET MAD (ms) | GET MAD (ms) | geomean (ms) | SET geomean (ms) | GET geomean (ms) | harmonic (ms) | SET harmonic (ms) | GET harmonic (ms) | rms (ms) | SET rms (ms) | GET rms (ms) | trimean (ms) | SET trimean (ms) | GET trimean (ms) | midhinge (ms) | SET midhinge (ms) | GET midhinge (ms) | midrange (ms) | SET midrange (ms) | GET midrange (ms) |"))
        self.assertIn("3.000 | 2.000 |", text)
        legacy = BenchmarkResult(
            name="legacy", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
        )
        parsed = json.loads(render_json([legacy], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["p10_ms_by_op"] for b in series],
                         [None])

    def test_csv_per_op_p10_per_second(self):
        # The set_p10_ms/get_p10_ms columns are appended
        # after the overall p10_ms column, so existing
        # positions do not move; an op that completed
        # nothing that second reads n/a, as does a result
        # built before per-op completion times were kept.
        result = BenchmarkResult(
            name="cinder", ops=201, elapsed_s=2.5, errors=0,
            latencies_ns=([1_000_000] * 5
                          + [3_000_000] * 10
                          + [10_000_000] * 85
                          + [2_000_000] * 100 + [4_000_000]),
            times_s=[0.1] * 200 + [2.3],
            times_by_op={"SET": [0.1] * 100 + [2.3],
                         "GET": [0.5] * 100},
            latencies_by_op={
                "SET": [1_000_000] * 5 + [3_000_000] * 10
                       + [10_000_000] * 85 + [4_000_000],
                "GET": [2_000_000] * 100},
            error_times_s=[],
            error_times_by_op={"SET": [], "GET": []},
        )
        text = render_csv([result])
        header = text.splitlines()[0]
        self.assertTrue(header.endswith(
            "p10_ms,set_p10_ms,get_p10_ms,p5_ms,set_p5_ms,get_p5_ms,p1_ms,set_p1_ms,get_p1_ms,p99_9_ms,set_p99_9_ms,get_p99_9_ms,p99_99_ms,set_p99_99_ms,get_p99_99_ms,p99_999_ms,set_p99_999_ms,get_p99_999_ms,iqr_ms,set_iqr_ms,get_iqr_ms,mad_ms,set_mad_ms,get_mad_ms,geomean_ms,set_geomean_ms,get_geomean_ms,harmonic_ms,set_harmonic_ms,get_harmonic_ms,rms_ms,set_rms_ms,get_rms_ms,trimean_ms,set_trimean_ms,get_trimean_ms,midhinge_ms,set_midhinge_ms,get_midhinge_ms,midrange_ms,set_midrange_ms,get_midrange_ms"), header)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual([r["set_p10_ms"] for r in rows],
                         ["3.000", "n/a", "4.000"])
        self.assertEqual([r["get_p10_ms"] for r in rows],
                         ["2.000", "n/a", "n/a"])
        legacy = BenchmarkResult(
            name="legacy", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
            error_times_by_op={"SET": []},
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([legacy]))))
        self.assertEqual([r["set_p10_ms"] for r in rows],
                         ["n/a"])

    def test_time_series_per_client_p10_in_reports(self):
        # Per-client per-second p10 splits each second's
        # shape between the min and the p25 by client in
        # JSON and Markdown alike: second 0 client 0 is 5
        # at 1 ms, 10 at 3 ms and 85 at 10 ms (p10 3.000)
        # while client 1 is 100 at 2 ms (p10 2.000),
        # neither in the stall second 1 (n/a, not 0.000),
        # only client 0 (4 ms, p10 4.000) in second 2. The
        # per-client p10 columns follow the per-op p10
        # columns. A result built before per-client
        # completion times were kept reads null/n/a.
        result = BenchmarkResult(
            name="cinder", ops=201, elapsed_s=2.5, errors=0,
            latencies_ns=([1_000_000] * 5
                          + [3_000_000] * 10
                          + [10_000_000] * 85
                          + [2_000_000] * 100 + [4_000_000]),
            times_s=[0.1] * 200 + [2.3],
            times_by_client={0: [0.1] * 100 + [2.3],
                             1: [0.5] * 100},
            latencies_by_client={
                0: [1_000_000] * 5 + [3_000_000] * 10
                   + [10_000_000] * 85 + [4_000_000],
                1: [2_000_000] * 100},
            error_times_s=[],
            error_times_by_client={0: [], 1: []},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["p10_ms_by_client"] for b in series],
                         [{"0": 3.0, "1": 2.0},
                          {"0": None, "1": None},
                          {"0": 4.0, "1": None}])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn(
            "Client 0 p10 (ms) | Client 1 p10 (ms) |", text)
        self.assertTrue(
            [line for line in text.splitlines()
             if line.startswith("| Second")][0]
            .endswith("p10 (ms) | Client 0 p10 (ms) | "
                      "Client 1 p10 (ms) | p5 (ms) | "
                      "Client 0 p5 (ms) | "
                      "Client 1 p5 (ms) | p1 (ms) | "
                      "Client 0 p1 (ms) | Client 1 p1 (ms) | p99.9 (ms) | Client 0 p99.9 (ms) | Client 1 p99.9 (ms) | p99.99 (ms) | Client 0 p99.99 (ms) | Client 1 p99.99 (ms) | p99.999 (ms) | Client 0 p99.999 (ms) | Client 1 p99.999 (ms) | IQR (ms) | Client 0 IQR (ms) | Client 1 IQR (ms) | MAD (ms) | Client 0 MAD (ms) | Client 1 MAD (ms) | geomean (ms) | Client 0 geomean (ms) | Client 1 geomean (ms) | harmonic (ms) | Client 0 harmonic (ms) | Client 1 harmonic (ms) | rms (ms) | Client 0 rms (ms) | Client 1 rms (ms) | trimean (ms) | Client 0 trimean (ms) | Client 1 trimean (ms) | midhinge (ms) | Client 0 midhinge (ms) | Client 1 midhinge (ms) | midrange (ms) | Client 0 midrange (ms) | Client 1 midrange (ms) |"))
        self.assertIn("3.000 | 2.000 |", text)
        legacy = BenchmarkResult(
            name="legacy", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
        )
        parsed = json.loads(render_json([legacy], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["p10_ms_by_client"] for b in series],
                         [None])

    def test_csv_per_client_p10_per_second(self):
        # The client_0_p10_ms/client_1_p10_ms columns are
        # appended after the per-op p10 columns, so
        # existing positions do not move; a client that
        # completed nothing that second reads n/a, as does
        # a result built before per-client completion
        # times were kept.
        result = BenchmarkResult(
            name="cinder", ops=201, elapsed_s=2.5, errors=0,
            latencies_ns=([1_000_000] * 5
                          + [3_000_000] * 10
                          + [10_000_000] * 85
                          + [2_000_000] * 100 + [4_000_000]),
            times_s=[0.1] * 200 + [2.3],
            times_by_client={0: [0.1] * 100 + [2.3],
                             1: [0.5] * 100},
            latencies_by_client={
                0: [1_000_000] * 5 + [3_000_000] * 10
                   + [10_000_000] * 85 + [4_000_000],
                1: [2_000_000] * 100},
            error_times_s=[],
            error_times_by_client={0: [], 1: []},
        )
        text = render_csv([result])
        header = text.splitlines()[0]
        self.assertTrue(header.endswith(
            "p10_ms,client_0_p10_ms,client_1_p10_ms,p5_ms,client_0_p5_ms,client_1_p5_ms,p1_ms,client_0_p1_ms,client_1_p1_ms,p99_9_ms,client_0_p99_9_ms,client_1_p99_9_ms,p99_99_ms,client_0_p99_99_ms,client_1_p99_99_ms,p99_999_ms,client_0_p99_999_ms,client_1_p99_999_ms,iqr_ms,client_0_iqr_ms,client_1_iqr_ms,mad_ms,client_0_mad_ms,client_1_mad_ms,geomean_ms,client_0_geomean_ms,client_1_geomean_ms,harmonic_ms,client_0_harmonic_ms,client_1_harmonic_ms,rms_ms,client_0_rms_ms,client_1_rms_ms,trimean_ms,client_0_trimean_ms,client_1_trimean_ms,midhinge_ms,client_0_midhinge_ms,client_1_midhinge_ms,midrange_ms,client_0_midrange_ms,client_1_midrange_ms"), header)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual([r["client_0_p10_ms"] for r in rows],
                         ["3.000", "n/a", "4.000"])
        self.assertEqual([r["client_1_p10_ms"] for r in rows],
                         ["2.000", "n/a", "n/a"])
        legacy = BenchmarkResult(
            name="legacy", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
            error_times_by_client={0: []},
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([legacy]))))
        self.assertEqual([r["client_0_p10_ms"] for r in rows],
                         ["n/a"])

    def test_time_series_p5_in_reports(self):
        # Overall per-second p5 (nearest-rank) in JSON
        # and Markdown alike: second 0 is 2 ops at 1 ms,
        # 6 at 2 ms, 10 at 3 ms and 82 at 10 ms (min
        # 1.000, p5 2.000, p10 3.000), the stall second 1
        # reads 0.0/0.000 like
        # mean/max/p99/p95/p50/min/spread/stddev/p90/p75/p25/p10,
        # and second 2 is broadly slow at 10 ms
        # throughout. The final p5 column is appended
        # after the per-client p10 columns.
        result = BenchmarkResult(
            name="cinder", ops=200, elapsed_s=2.5, errors=0,
            latencies_ns=([1_000_000] * 2
                          + [2_000_000] * 6
                          + [3_000_000] * 10
                          + [10_000_000] * 82
                          + [10_000_000] * 100),
            times_s=[0.1] * 100 + [2.1] * 100,
            error_times_s=[],
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["p5_ms"] for b in series],
                         [2.0, 0.0, 10.0])
        self.assertEqual([b["min_ms"] for b in series],
                         [1.0, 0.0, 10.0])
        self.assertEqual([b["p10_ms"] for b in series],
                         [3.0, 0.0, 10.0])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn("p5 (ms) |", text)
        self.assertTrue(
            [line for line in text.splitlines()
             if line.startswith("| Second")][0]
            .endswith("p5 (ms) | p1 (ms) | p99.9 (ms) | p99.99 (ms) | p99.999 (ms) | IQR (ms) | MAD (ms) | geomean (ms) | harmonic (ms) | rms (ms) | trimean (ms) | midhinge (ms) | midrange (ms) |"))
        # Error-only seconds past the last successful op
        # (and an all-failure run) read p5 0.0/0.000.
        dead = BenchmarkResult(
            name="dead", ops=2, elapsed_s=2.5, errors=2,
            error_times_s=[0.3, 2.2],
        )
        parsed = json.loads(render_json([dead], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["p5_ms"] for b in series],
                         [0.0, 0.0, 0.0])
        text = render_markdown([dead], _workload(), "kvbench")
        self.assertIn("p5 (ms) |", text)
        # A bucket built before p5 was kept cannot derive
        # it where max differs from min (null/n/a, not a
        # fabricated 0); where max equals min every sample
        # is that value, so the p5 is exactly it.
        legacy_buckets = [
            {"second": 0, "ops": 2, "mean_ms": 1.5,
             "max_ms": 2.0, "p99_ms": 2.0, "p95_ms": 2.0,
             "p50_ms": 1.0, "min_ms": 1.0, "spread_ms": 1.0,
             "stddev_ms": 0.5, "p90_ms": 2.0,
             "p75_ms": 2.0, "p25_ms": 1.0, "p10_ms": 1.0},
            {"second": 1, "ops": 1, "mean_ms": 4.0,
             "max_ms": 4.0, "p99_ms": 4.0, "p95_ms": 4.0,
             "p50_ms": 4.0, "min_ms": 4.0, "spread_ms": 0.0,
             "stddev_ms": 0.0, "p90_ms": 4.0,
             "p75_ms": 4.0, "p25_ms": 4.0, "p10_ms": 4.0},
        ]
        legacy_cls = type(
            "LegacyResult", (BenchmarkResult,),
            {"time_series": property(
                lambda self: [dict(b) for b in legacy_buckets])})
        legacy = legacy_cls(
            name="legacy", ops=3, elapsed_s=1.5, errors=0,
            latencies_ns=[1_000_000, 2_000_000, 4_000_000],
            times_s=[0.1, 0.2, 1.1], error_times_s=[])
        parsed = json.loads(render_json([legacy], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["p5_ms"] for b in series],
                         [None, 4.0])
        rows = list(csv.DictReader(
            io.StringIO(render_csv([legacy]))))
        self.assertEqual([r["p5_ms"] for r in rows],
                         ["n/a", "4.000"])
        text = render_markdown([legacy], _workload(), "kvbench")
        self.assertIn("n/a |", text)

    def test_csv_p5_per_second(self):
        # The final p5_ms column is appended after the
        # per-client p10 columns, so existing positions do
        # not move: second 0 (2 at 1 ms, 6 at 2 ms, 10
        # at 3 ms, 82 at 10 ms) reads 2.000, the stall
        # second 0.000, and the broadly slow second 2
        # 10.000.
        latencies = ([1_000_000] * 2 + [2_000_000] * 6
                     + [3_000_000] * 10
                     + [10_000_000] * 82
                     + [10_000_000] * 100)
        result = BenchmarkResult(
            name="cinder", ops=200, elapsed_s=2.5, errors=0,
            latencies_ns=latencies,
            times_s=[0.1] * 100 + [2.1] * 100,
            times_by_client={0: [0.1] * 100 + [2.1] * 100},
            latencies_by_client={0: latencies},
            error_times_s=[],
            error_times_by_client={0: []},
        )
        text = render_csv([result])
        header = text.splitlines()[0]
        self.assertTrue(header.endswith(
            "p10_ms,client_0_p10_ms,p5_ms,client_0_p5_ms,p1_ms,client_0_p1_ms,p99_9_ms,client_0_p99_9_ms,p99_99_ms,client_0_p99_99_ms,p99_999_ms,client_0_p99_999_ms,iqr_ms,client_0_iqr_ms,mad_ms,client_0_mad_ms,geomean_ms,client_0_geomean_ms,harmonic_ms,client_0_harmonic_ms,rms_ms,client_0_rms_ms,trimean_ms,client_0_trimean_ms,midhinge_ms,client_0_midhinge_ms,midrange_ms,client_0_midrange_ms"), header)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual([r["p5_ms"] for r in rows],
                         ["2.000", "0.000", "10.000"])
        self.assertEqual([r["p10_ms"] for r in rows],
                         ["3.000", "0.000", "10.000"])
        dead = BenchmarkResult(
            name="dead", ops=2, elapsed_s=1.5, errors=2,
            error_times_s=[0.3, 1.4],
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([dead]))))
        self.assertEqual([r["p5_ms"] for r in rows],
                         ["0.000", "0.000"])

    def test_time_series_p1_in_reports(self):
        # Overall per-second p1 (nearest-rank) in JSON
        # and Markdown alike: second 0 is 1 op at 1 ms,
        # 4 at 2 ms, 10 at 3 ms and 185 at 10 ms (min
        # 1.000, p1 2.000, p5 3.000), the stall second 1
        # reads 0.0/0.000 like
        # mean/max/p99/p95/p50/min/spread/stddev/p90/p75/p25/p10/p5,
        # and second 2 is broadly slow at 10 ms
        # throughout. The final p1 column is appended
        # after the per-client p5 columns.
        result = BenchmarkResult(
            name="cinder", ops=300, elapsed_s=2.5, errors=0,
            latencies_ns=([1_000_000]
                          + [2_000_000] * 4
                          + [3_000_000] * 10
                          + [10_000_000] * 185
                          + [10_000_000] * 100),
            times_s=[0.1] * 200 + [2.1] * 100,
            error_times_s=[],
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["p1_ms"] for b in series],
                         [2.0, 0.0, 10.0])
        self.assertEqual([b["min_ms"] for b in series],
                         [1.0, 0.0, 10.0])
        self.assertEqual([b["p5_ms"] for b in series],
                         [3.0, 0.0, 10.0])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn("p1 (ms) |", text)
        self.assertTrue(
            [line for line in text.splitlines()
             if line.startswith("| Second")][0]
            .endswith("p1 (ms) | p99.9 (ms) | p99.99 (ms) | p99.999 (ms) | IQR (ms) | MAD (ms) | geomean (ms) | harmonic (ms) | rms (ms) | trimean (ms) | midhinge (ms) | midrange (ms) |"))
        # Error-only seconds past the last successful op
        # (and an all-failure run) read p1 0.0/0.000.
        dead = BenchmarkResult(
            name="dead", ops=2, elapsed_s=2.5, errors=2,
            error_times_s=[0.3, 2.2],
        )
        parsed = json.loads(render_json([dead], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["p1_ms"] for b in series],
                         [0.0, 0.0, 0.0])
        text = render_markdown([dead], _workload(), "kvbench")
        self.assertIn("p1 (ms) |", text)
        # A bucket built before p1 was kept cannot derive
        # it where max differs from min (null/n/a, not a
        # fabricated 0); where max equals min every sample
        # is that value, so the p1 is exactly it.
        legacy_buckets = [
            {"second": 0, "ops": 2, "mean_ms": 1.5,
             "max_ms": 2.0, "p99_ms": 2.0, "p95_ms": 2.0,
             "p50_ms": 1.0, "min_ms": 1.0, "spread_ms": 1.0,
             "stddev_ms": 0.5, "p90_ms": 2.0,
             "p75_ms": 2.0, "p25_ms": 1.0, "p10_ms": 1.0,
             "p5_ms": 1.0},
            {"second": 1, "ops": 1, "mean_ms": 4.0,
             "max_ms": 4.0, "p99_ms": 4.0, "p95_ms": 4.0,
             "p50_ms": 4.0, "min_ms": 4.0, "spread_ms": 0.0,
             "stddev_ms": 0.0, "p90_ms": 4.0,
             "p75_ms": 4.0, "p25_ms": 4.0, "p10_ms": 4.0,
             "p5_ms": 4.0},
        ]
        legacy_cls = type(
            "LegacyResult", (BenchmarkResult,),
            {"time_series": property(
                lambda self: [dict(b) for b in legacy_buckets])})
        legacy = legacy_cls(
            name="legacy", ops=3, elapsed_s=1.5, errors=0,
            latencies_ns=[1_000_000, 2_000_000, 4_000_000],
            times_s=[0.1, 0.2, 1.1], error_times_s=[])
        parsed = json.loads(render_json([legacy], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["p1_ms"] for b in series],
                         [None, 4.0])
        rows = list(csv.DictReader(
            io.StringIO(render_csv([legacy]))))
        self.assertEqual([r["p1_ms"] for r in rows],
                         ["n/a", "4.000"])
        text = render_markdown([legacy], _workload(), "kvbench")
        self.assertIn("n/a |", text)

    def test_csv_p1_per_second(self):
        # The final p1_ms column is appended after the
        # per-client p5 columns, so existing positions do
        # not move: second 0 (1 at 1 ms, 4 at 2 ms, 10
        # at 3 ms, 185 at 10 ms) reads 2.000, the stall
        # second 0.000, and the broadly slow second 2
        # 10.000.
        latencies = ([1_000_000] + [2_000_000] * 4
                     + [3_000_000] * 10
                     + [10_000_000] * 185
                     + [10_000_000] * 100)
        result = BenchmarkResult(
            name="cinder", ops=300, elapsed_s=2.5, errors=0,
            latencies_ns=latencies,
            times_s=[0.1] * 200 + [2.1] * 100,
            times_by_client={0: [0.1] * 200 + [2.1] * 100},
            latencies_by_client={0: latencies},
            error_times_s=[],
            error_times_by_client={0: []},
        )
        text = render_csv([result])
        header = text.splitlines()[0]
        self.assertTrue(header.endswith(
            "p5_ms,client_0_p5_ms,p1_ms,client_0_p1_ms,p99_9_ms,client_0_p99_9_ms,p99_99_ms,client_0_p99_99_ms,p99_999_ms,client_0_p99_999_ms,iqr_ms,client_0_iqr_ms,mad_ms,client_0_mad_ms,geomean_ms,client_0_geomean_ms,harmonic_ms,client_0_harmonic_ms,rms_ms,client_0_rms_ms,trimean_ms,client_0_trimean_ms,midhinge_ms,client_0_midhinge_ms,midrange_ms,client_0_midrange_ms"), header)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual([r["p1_ms"] for r in rows],
                         ["2.000", "0.000", "10.000"])
        self.assertEqual([r["p5_ms"] for r in rows],
                         ["3.000", "0.000", "10.000"])
        dead = BenchmarkResult(
            name="dead", ops=2, elapsed_s=1.5, errors=2,
            error_times_s=[0.3, 1.4],
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([dead]))))
        self.assertEqual([r["p1_ms"] for r in rows],
                         ["0.000", "0.000"])

    def test_time_series_p99_9_in_reports(self):
        # Overall per-second p99.9 (nearest-rank) in
        # JSON and Markdown alike: second 0 is 1980 ops
        # at 10 ms, 17 at 20 ms, 2 at 30 ms and one
        # 100 ms outlier (p99 10.000, p99.9 30.000, max
        # 100.000), the stall second 1 reads 0.0/0.000
        # like mean/max/p99/p95/p50/min/spread/stddev/
        # p90/p75/p25/p10/p5/p1, and second 2 is broadly
        # slow at 10 ms throughout. The final p99.9
        # column is appended after the per-client p1
        # columns.
        latencies = ([10_000_000] * 1980
                     + [20_000_000] * 17
                     + [30_000_000] * 2 + [100_000_000]
                     + [10_000_000] * 100)
        result = BenchmarkResult(
            name="cinder", ops=2100, elapsed_s=2.5, errors=0,
            latencies_ns=latencies,
            times_s=[0.1] * 2000 + [2.1] * 100,
            times_by_client={0: [0.1] * 2000 + [2.1] * 100},
            latencies_by_client={0: latencies},
            error_times_s=[],
            error_times_by_client={0: []},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["p99_9_ms"] for b in series],
                         [30.0, 0.0, 10.0])
        self.assertEqual([b["p99_ms"] for b in series],
                         [10.0, 0.0, 10.0])
        self.assertEqual([b["max_ms"] for b in series],
                         [100.0, 0.0, 10.0])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn("p99.9 (ms) | p99.99 (ms) |", text)
        self.assertTrue(
            [line for line in text.splitlines()
             if line.startswith("| Second")][0]
            .endswith("Client 0 p1 (ms) | p99.9 (ms) | Client 0 p99.9 (ms) | p99.99 (ms) | Client 0 p99.99 (ms) | p99.999 (ms) | Client 0 p99.999 (ms) | IQR (ms) | Client 0 IQR (ms) | MAD (ms) | Client 0 MAD (ms) | geomean (ms) | Client 0 geomean (ms) | harmonic (ms) | Client 0 harmonic (ms) | rms (ms) | Client 0 rms (ms) | trimean (ms) | Client 0 trimean (ms) | midhinge (ms) | Client 0 midhinge (ms) | midrange (ms) | Client 0 midrange (ms) |"))
        # Error-only seconds past the last successful op
        # (and an all-failure run) read p99.9 0.0/0.000.
        dead = BenchmarkResult(
            name="dead", ops=2, elapsed_s=2.5, errors=2,
            error_times_s=[0.3, 2.2],
        )
        parsed = json.loads(render_json([dead], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["p99_9_ms"] for b in series],
                         [0.0, 0.0, 0.0])
        text = render_markdown([dead], _workload(), "kvbench")
        self.assertIn("p99.9 (ms) | p99.99 (ms) |", text)
        # A bucket built before p99.9 was kept cannot
        # derive it where max differs from min (null/n/a,
        # not a fabricated 0); where max equals min every
        # sample is that value, so the p99.9 is exactly
        # it.
        legacy_buckets = [
            {"second": 0, "ops": 2, "mean_ms": 1.5,
             "max_ms": 2.0, "p99_ms": 2.0, "p95_ms": 2.0,
             "p50_ms": 1.0, "min_ms": 1.0, "spread_ms": 1.0,
             "stddev_ms": 0.5, "p90_ms": 2.0,
             "p75_ms": 2.0, "p25_ms": 1.0, "p10_ms": 1.0,
             "p5_ms": 1.0, "p1_ms": 1.0},
            {"second": 1, "ops": 1, "mean_ms": 4.0,
             "max_ms": 4.0, "p99_ms": 4.0, "p95_ms": 4.0,
             "p50_ms": 4.0, "min_ms": 4.0, "spread_ms": 0.0,
             "stddev_ms": 0.0, "p90_ms": 4.0,
             "p75_ms": 4.0, "p25_ms": 4.0, "p10_ms": 4.0,
             "p5_ms": 4.0, "p1_ms": 4.0},
        ]
        legacy_cls = type(
            "LegacyResult", (BenchmarkResult,),
            {"time_series": property(
                lambda self: [dict(b) for b in legacy_buckets])})
        legacy = legacy_cls(
            name="legacy", ops=3, elapsed_s=1.5, errors=0,
            latencies_ns=[1_000_000, 2_000_000, 4_000_000],
            times_s=[0.1, 0.2, 1.1], error_times_s=[])
        parsed = json.loads(render_json([legacy], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["p99_9_ms"] for b in series],
                         [None, 4.0])
        rows = list(csv.DictReader(
            io.StringIO(render_csv([legacy]))))
        self.assertEqual([r["p99_9_ms"] for r in rows],
                         ["n/a", "4.000"])
        text = render_markdown([legacy], _workload(), "kvbench")
        self.assertIn("n/a |", text)

    def test_csv_p99_9_per_second(self):
        # The final p99_9_ms column is appended after
        # the per-client p1 columns, so existing
        # positions do not move: second 0 (1980 at
        # 10 ms, 17 at 20 ms, 2 at 30 ms, one at
        # 100 ms) reads 30.000, the stall second 0.000,
        # and the broadly slow second 2 10.000.
        latencies = ([10_000_000] * 1980
                     + [20_000_000] * 17
                     + [30_000_000] * 2 + [100_000_000]
                     + [10_000_000] * 100)
        result = BenchmarkResult(
            name="cinder", ops=2100, elapsed_s=2.5, errors=0,
            latencies_ns=latencies,
            times_s=[0.1] * 2000 + [2.1] * 100,
            times_by_client={0: [0.1] * 2000 + [2.1] * 100},
            latencies_by_client={0: latencies},
            error_times_s=[],
            error_times_by_client={0: []},
        )
        text = render_csv([result])
        header = text.splitlines()[0]
        self.assertTrue(header.endswith(
            "p1_ms,client_0_p1_ms,p99_9_ms,client_0_p99_9_ms,p99_99_ms,client_0_p99_99_ms,p99_999_ms,client_0_p99_999_ms,iqr_ms,client_0_iqr_ms,mad_ms,client_0_mad_ms,geomean_ms,client_0_geomean_ms,harmonic_ms,client_0_harmonic_ms,rms_ms,client_0_rms_ms,trimean_ms,client_0_trimean_ms,midhinge_ms,client_0_midhinge_ms,midrange_ms,client_0_midrange_ms"), header)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual([r["p99_9_ms"] for r in rows],
                         ["30.000", "0.000", "10.000"])
        self.assertEqual([r["p99_ms"] for r in rows],
                         ["10.000", "0.000", "10.000"])
        dead = BenchmarkResult(
            name="dead", ops=2, elapsed_s=1.5, errors=2,
            error_times_s=[0.3, 1.4],
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([dead]))))
        self.assertEqual([r["p99_9_ms"] for r in rows],
                         ["0.000", "0.000"])

    def test_time_series_p99_99_in_reports(self):
        # Overall per-second p99.99 (nearest-rank) in
        # JSON and Markdown alike: second 0 is 19981 ops
        # at 10 ms, 16 at 20 ms, 2 at 30 ms and one
        # 100 ms outlier (p99.9 10.000, p99.99 30.000,
        # max 100.000), the stall second 1 reads
        # 0.0/0.000 like mean/max/p99/p95/p50/min/spread/
        # stddev/p90/p75/p25/p10/p5/p1/p99.9, and second 2
        # is broadly slow at 10 ms throughout. The final
        # p99.99 column is appended after the per-client
        # p99.9 columns.
        latencies = ([10_000_000] * 19981
                     + [20_000_000] * 16
                     + [30_000_000] * 2 + [100_000_000]
                     + [10_000_000] * 100)
        result = BenchmarkResult(
            name="cinder", ops=20100, elapsed_s=2.5, errors=0,
            latencies_ns=latencies,
            times_s=[0.1] * 20000 + [2.1] * 100,
            times_by_client={0: [0.1] * 20000 + [2.1] * 100},
            latencies_by_client={0: latencies},
            error_times_s=[],
            error_times_by_client={0: []},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["p99_99_ms"] for b in series],
                         [30.0, 0.0, 10.0])
        self.assertEqual([b["p99_9_ms"] for b in series],
                         [10.0, 0.0, 10.0])
        self.assertEqual([b["max_ms"] for b in series],
                         [100.0, 0.0, 10.0])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn("p99.99 (ms) |", text)
        self.assertTrue(
            [line for line in text.splitlines()
             if line.startswith("| Second")][0]
            .endswith("Client 0 p99.9 (ms) | p99.99 (ms) | Client 0 p99.99 (ms) | p99.999 (ms) | Client 0 p99.999 (ms) | IQR (ms) | Client 0 IQR (ms) | MAD (ms) | Client 0 MAD (ms) | geomean (ms) | Client 0 geomean (ms) | harmonic (ms) | Client 0 harmonic (ms) | rms (ms) | Client 0 rms (ms) | trimean (ms) | Client 0 trimean (ms) | midhinge (ms) | Client 0 midhinge (ms) | midrange (ms) | Client 0 midrange (ms) |"))
        # Error-only seconds past the last successful op
        # (and an all-failure run) read p99.99 0.0/0.000.
        dead = BenchmarkResult(
            name="dead", ops=2, elapsed_s=2.5, errors=2,
            error_times_s=[0.3, 2.2],
        )
        parsed = json.loads(render_json([dead], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["p99_99_ms"] for b in series],
                         [0.0, 0.0, 0.0])
        text = render_markdown([dead], _workload(), "kvbench")
        self.assertIn("p99.99 (ms) |", text)
        # A bucket built before p99.99 was kept cannot
        # derive it where max differs from min (null/n/a,
        # not a fabricated 0); where max equals min every
        # sample is that value, so the p99.99 is exactly
        # it.
        legacy_buckets = [
            {"second": 0, "ops": 2, "mean_ms": 1.5,
             "max_ms": 2.0, "p99_ms": 2.0, "p95_ms": 2.0,
             "p50_ms": 1.0, "min_ms": 1.0, "spread_ms": 1.0,
             "stddev_ms": 0.5, "p90_ms": 2.0,
             "p75_ms": 2.0, "p25_ms": 1.0, "p10_ms": 1.0,
             "p5_ms": 1.0, "p1_ms": 1.0, "p99_9_ms": 2.0},
            {"second": 1, "ops": 1, "mean_ms": 4.0,
             "max_ms": 4.0, "p99_ms": 4.0, "p95_ms": 4.0,
             "p50_ms": 4.0, "min_ms": 4.0, "spread_ms": 0.0,
             "stddev_ms": 0.0, "p90_ms": 4.0,
             "p75_ms": 4.0, "p25_ms": 4.0, "p10_ms": 4.0,
             "p5_ms": 4.0, "p1_ms": 4.0, "p99_9_ms": 4.0},
        ]
        legacy_cls = type(
            "LegacyResult", (BenchmarkResult,),
            {"time_series": property(
                lambda self: [dict(b) for b in legacy_buckets])})
        legacy = legacy_cls(
            name="legacy", ops=3, elapsed_s=1.5, errors=0,
            latencies_ns=[1_000_000, 2_000_000, 4_000_000],
            times_s=[0.1, 0.2, 1.1], error_times_s=[])
        parsed = json.loads(render_json([legacy], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["p99_99_ms"] for b in series],
                         [None, 4.0])
        rows = list(csv.DictReader(
            io.StringIO(render_csv([legacy]))))
        self.assertEqual([r["p99_99_ms"] for r in rows],
                         ["n/a", "4.000"])
        text = render_markdown([legacy], _workload(), "kvbench")
        self.assertIn("n/a |", text)

    def test_csv_p99_99_per_second(self):
        # The final p99_99_ms column is appended after
        # the per-client p99.9 columns, so existing
        # positions do not move: second 0 (19981 at
        # 10 ms, 16 at 20 ms, 2 at 30 ms, one at
        # 100 ms) reads 30.000, the stall second 0.000,
        # and the broadly slow second 2 10.000.
        latencies = ([10_000_000] * 19981
                     + [20_000_000] * 16
                     + [30_000_000] * 2 + [100_000_000]
                     + [10_000_000] * 100)
        result = BenchmarkResult(
            name="cinder", ops=20100, elapsed_s=2.5, errors=0,
            latencies_ns=latencies,
            times_s=[0.1] * 20000 + [2.1] * 100,
            times_by_client={0: [0.1] * 20000 + [2.1] * 100},
            latencies_by_client={0: latencies},
            error_times_s=[],
            error_times_by_client={0: []},
        )
        text = render_csv([result])
        header = text.splitlines()[0]
        self.assertTrue(header.endswith(
            "p99_9_ms,client_0_p99_9_ms,p99_99_ms,client_0_p99_99_ms,p99_999_ms,client_0_p99_999_ms,iqr_ms,client_0_iqr_ms,mad_ms,client_0_mad_ms,geomean_ms,client_0_geomean_ms,harmonic_ms,client_0_harmonic_ms,rms_ms,client_0_rms_ms,trimean_ms,client_0_trimean_ms,midhinge_ms,client_0_midhinge_ms,midrange_ms,client_0_midrange_ms"), header)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual([r["p99_99_ms"] for r in rows],
                         ["30.000", "0.000", "10.000"])
        self.assertEqual([r["p99_9_ms"] for r in rows],
                         ["10.000", "0.000", "10.000"])
        dead = BenchmarkResult(
            name="dead", ops=2, elapsed_s=1.5, errors=2,
            error_times_s=[0.3, 1.4],
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([dead]))))
        self.assertEqual([r["p99_99_ms"] for r in rows],
                         ["0.000", "0.000"])

    def test_time_series_p99_999_in_reports(self):
        # Overall per-second p99.999 (nearest-rank) in
        # JSON and Markdown alike: second 0 is 99989 ops
        # at 10 ms, 9 at 20 ms, 1 at 30 ms and one
        # 100 ms outlier (p99.99 20.000, p99.999 30.000,
        # max 100.000), the stall second 1 reads
        # 0.0/0.000 like mean/max/p99/p95/p50/min/spread/
        # stddev/p90/p75/p25/p10/p5/p1/p99.9/p99.99, and
        # second 2 is broadly slow at 10 ms throughout.
        # The final p99.999 column is appended after the
        # per-client p99.99 columns.
        latencies = ([10_000_000] * 99989
                     + [20_000_000] * 9
                     + [30_000_000] + [100_000_000]
                     + [10_000_000] * 100)
        result = BenchmarkResult(
            name="cinder", ops=100100, elapsed_s=2.5, errors=0,
            latencies_ns=latencies,
            times_s=[0.1] * 100000 + [2.1] * 100,
            times_by_client={0: [0.1] * 100000 + [2.1] * 100},
            latencies_by_client={0: latencies},
            error_times_s=[],
            error_times_by_client={0: []},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["p99_999_ms"] for b in series],
                         [30.0, 0.0, 10.0])
        self.assertEqual([b["p99_99_ms"] for b in series],
                         [20.0, 0.0, 10.0])
        self.assertEqual([b["max_ms"] for b in series],
                         [100.0, 0.0, 10.0])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn("p99.999 (ms) |", text)
        self.assertTrue(
            [line for line in text.splitlines()
             if line.startswith("| Second")][0]
            .endswith("Client 0 p99.99 (ms) | p99.999 (ms) | Client 0 p99.999 (ms) | IQR (ms) | Client 0 IQR (ms) | MAD (ms) | Client 0 MAD (ms) | geomean (ms) | Client 0 geomean (ms) | harmonic (ms) | Client 0 harmonic (ms) | rms (ms) | Client 0 rms (ms) | trimean (ms) | Client 0 trimean (ms) | midhinge (ms) | Client 0 midhinge (ms) | midrange (ms) | Client 0 midrange (ms) |"))
        # Error-only seconds past the last successful op
        # (and an all-failure run) read p99.999 0.0/0.000.
        dead = BenchmarkResult(
            name="dead", ops=2, elapsed_s=2.5, errors=2,
            error_times_s=[0.3, 2.2],
        )
        parsed = json.loads(render_json([dead], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["p99_999_ms"] for b in series],
                         [0.0, 0.0, 0.0])
        text = render_markdown([dead], _workload(), "kvbench")
        self.assertIn("p99.999 (ms) |", text)
        # A bucket built before p99.999 was kept cannot
        # derive it where max differs from min (null/n/a,
        # not a fabricated 0); where max equals min every
        # sample is that value, so the p99.999 is exactly
        # it.
        legacy_buckets = [
            {"second": 0, "ops": 2, "mean_ms": 1.5,
             "max_ms": 2.0, "p99_ms": 2.0, "p95_ms": 2.0,
             "p50_ms": 1.0, "min_ms": 1.0, "spread_ms": 1.0,
             "stddev_ms": 0.5, "p90_ms": 2.0,
             "p75_ms": 2.0, "p25_ms": 1.0, "p10_ms": 1.0,
             "p5_ms": 1.0, "p1_ms": 1.0, "p99_9_ms": 2.0,
             "p99_99_ms": 2.0},
            {"second": 1, "ops": 1, "mean_ms": 4.0,
             "max_ms": 4.0, "p99_ms": 4.0, "p95_ms": 4.0,
             "p50_ms": 4.0, "min_ms": 4.0, "spread_ms": 0.0,
             "stddev_ms": 0.0, "p90_ms": 4.0,
             "p75_ms": 4.0, "p25_ms": 4.0, "p10_ms": 4.0,
             "p5_ms": 4.0, "p1_ms": 4.0, "p99_9_ms": 4.0,
             "p99_99_ms": 4.0},
        ]
        legacy_cls = type(
            "LegacyResult", (BenchmarkResult,),
            {"time_series": property(
                lambda self: [dict(b) for b in legacy_buckets])})
        legacy = legacy_cls(
            name="legacy", ops=3, elapsed_s=1.5, errors=0,
            latencies_ns=[1_000_000, 2_000_000, 4_000_000],
            times_s=[0.1, 0.2, 1.1], error_times_s=[])
        parsed = json.loads(render_json([legacy], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["p99_999_ms"] for b in series],
                         [None, 4.0])
        rows = list(csv.DictReader(
            io.StringIO(render_csv([legacy]))))
        self.assertEqual([r["p99_999_ms"] for r in rows],
                         ["n/a", "4.000"])
        text = render_markdown([legacy], _workload(), "kvbench")
        self.assertIn("n/a |", text)

    def test_csv_p99_999_per_second(self):
        # The final p99_999_ms column is appended after
        # the per-client p99.99 columns, so existing
        # positions do not move: second 0 (99989 at
        # 10 ms, 9 at 20 ms, 1 at 30 ms, one at
        # 100 ms) reads 30.000, the stall second 0.000,
        # and the broadly slow second 2 10.000.
        latencies = ([10_000_000] * 99989
                     + [20_000_000] * 9
                     + [30_000_000] + [100_000_000]
                     + [10_000_000] * 100)
        result = BenchmarkResult(
            name="cinder", ops=100100, elapsed_s=2.5, errors=0,
            latencies_ns=latencies,
            times_s=[0.1] * 100000 + [2.1] * 100,
            times_by_client={0: [0.1] * 100000 + [2.1] * 100},
            latencies_by_client={0: latencies},
            error_times_s=[],
            error_times_by_client={0: []},
        )
        text = render_csv([result])
        header = text.splitlines()[0]
        self.assertTrue(header.endswith(
            "p99_99_ms,client_0_p99_99_ms,p99_999_ms,client_0_p99_999_ms,iqr_ms,client_0_iqr_ms,mad_ms,client_0_mad_ms,geomean_ms,client_0_geomean_ms,harmonic_ms,client_0_harmonic_ms,rms_ms,client_0_rms_ms,trimean_ms,client_0_trimean_ms,midhinge_ms,client_0_midhinge_ms,midrange_ms,client_0_midrange_ms"), header)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual([r["p99_999_ms"] for r in rows],
                         ["30.000", "0.000", "10.000"])
        self.assertEqual([r["p99_99_ms"] for r in rows],
                         ["20.000", "0.000", "10.000"])
        dead = BenchmarkResult(
            name="dead", ops=2, elapsed_s=1.5, errors=2,
            error_times_s=[0.3, 1.4],
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([dead]))))
        self.assertEqual([r["p99_999_ms"] for r in rows],
                         ["0.000", "0.000"])

    def test_time_series_iqr_in_reports(self):
        # Overall per-second interquartile range (p75
        # minus p25) in JSON and Markdown alike: second
        # 0 is 1..100 ms (p25 25.000, p75 75.000, iqr
        # 50.000, spread 99.000), the stall second 1
        # reads 0.0/0.000 like mean/max and the
        # percentiles, and second 2 is 99 ops at 10 ms
        # plus one 100 ms outlier (spread 90.000, iqr
        # 0.000). The final IQR column is appended after
        # the per-client p99.999 columns.
        latencies = ([i * 1_000_000 for i in range(1, 101)]
                     + [10_000_000] * 99 + [100_000_000])
        result = BenchmarkResult(
            name="cinder", ops=200, elapsed_s=2.5, errors=0,
            latencies_ns=latencies,
            times_s=[0.1] * 100 + [2.1] * 100,
            times_by_client={0: [0.1] * 100 + [2.1] * 100},
            latencies_by_client={0: latencies},
            error_times_s=[],
            error_times_by_client={0: []},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["iqr_ms"] for b in series],
                         [50.0, 0.0, 0.0])
        self.assertEqual([b["spread_ms"] for b in series],
                         [99.0, 0.0, 90.0])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn("IQR (ms) |", text)
        self.assertTrue(
            [line for line in text.splitlines()
             if line.startswith("| Second")][0]
            .endswith("Client 0 p99.999 (ms) | IQR (ms) | Client 0 IQR (ms) | MAD (ms) | Client 0 MAD (ms) | geomean (ms) | Client 0 geomean (ms) | harmonic (ms) | Client 0 harmonic (ms) | rms (ms) | Client 0 rms (ms) | trimean (ms) | Client 0 trimean (ms) | midhinge (ms) | Client 0 midhinge (ms) | midrange (ms) | Client 0 midrange (ms) |"))
        # Error-only seconds past the last successful op
        # (and an all-failure run) read iqr 0.0/0.000.
        dead = BenchmarkResult(
            name="dead", ops=2, elapsed_s=2.5, errors=2,
            error_times_s=[0.3, 2.2],
        )
        parsed = json.loads(render_json([dead], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["iqr_ms"] for b in series],
                         [0.0, 0.0, 0.0])
        # A bucket built before iqr was kept derives it
        # from its p75/p25 where both were kept; where
        # p75/p25 were not kept and max differs from min
        # it cannot be derived (null/n/a, not a
        # fabricated 0); where max equals min every
        # sample is that value, so the iqr is exactly 0.
        legacy_buckets = [
            {"second": 0, "ops": 2, "mean_ms": 1.5,
             "max_ms": 2.0, "p99_ms": 2.0, "p95_ms": 2.0,
             "p50_ms": 1.0, "min_ms": 1.0, "spread_ms": 1.0,
             "stddev_ms": 0.5, "p90_ms": 2.0,
             "p75_ms": 2.0, "p25_ms": 1.0, "p10_ms": 1.0,
             "p5_ms": 1.0, "p1_ms": 1.0, "p99_9_ms": 2.0,
             "p99_99_ms": 2.0, "p99_999_ms": 2.0},
            {"second": 1, "ops": 2, "mean_ms": 1.5,
             "max_ms": 2.0, "p99_ms": 2.0, "p95_ms": 2.0,
             "p50_ms": 1.0, "min_ms": 1.0},
            {"second": 2, "ops": 1, "mean_ms": 4.0,
             "max_ms": 4.0, "p99_ms": 4.0, "p95_ms": 4.0,
             "p50_ms": 4.0, "min_ms": 4.0},
        ]
        legacy_cls = type(
            "LegacyResult", (BenchmarkResult,),
            {"time_series": property(
                lambda self: [dict(b) for b in legacy_buckets])})
        legacy = legacy_cls(
            name="legacy", ops=5, elapsed_s=2.5, errors=0,
            latencies_ns=[1_000_000, 2_000_000, 1_000_000,
                          2_000_000, 4_000_000],
            times_s=[0.1, 0.2, 1.1, 1.2, 2.1],
            error_times_s=[])
        parsed = json.loads(render_json([legacy], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["iqr_ms"] for b in series],
                         [1.0, None, 0.0])
        rows = list(csv.DictReader(
            io.StringIO(render_csv([legacy]))))
        self.assertEqual([r["iqr_ms"] for r in rows],
                         ["1.000", "n/a", "0.000"])
        text = render_markdown([legacy], _workload(), "kvbench")
        self.assertIn("n/a |", text)

    def test_csv_iqr_per_second(self):
        # The final iqr_ms column is appended after the
        # per-client p99.999 columns, so existing
        # positions do not move: second 0 (1..100 ms)
        # reads 50.000, the stall second 0.000, and
        # second 2 (99 at 10 ms, one at 100 ms) 0.000
        # despite its 90.000 spread.
        latencies = ([i * 1_000_000 for i in range(1, 101)]
                     + [10_000_000] * 99 + [100_000_000])
        result = BenchmarkResult(
            name="cinder", ops=200, elapsed_s=2.5, errors=0,
            latencies_ns=latencies,
            times_s=[0.1] * 100 + [2.1] * 100,
            times_by_client={0: [0.1] * 100 + [2.1] * 100},
            latencies_by_client={0: latencies},
            error_times_s=[],
            error_times_by_client={0: []},
        )
        text = render_csv([result])
        header = text.splitlines()[0]
        self.assertTrue(header.endswith(
            "p99_999_ms,client_0_p99_999_ms,iqr_ms,client_0_iqr_ms,mad_ms,client_0_mad_ms,geomean_ms,client_0_geomean_ms,harmonic_ms,client_0_harmonic_ms,rms_ms,client_0_rms_ms,trimean_ms,client_0_trimean_ms,midhinge_ms,client_0_midhinge_ms,midrange_ms,client_0_midrange_ms"), header)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual([r["iqr_ms"] for r in rows],
                         ["50.000", "0.000", "0.000"])
        self.assertEqual([r["spread_ms"] for r in rows],
                         ["99.000", "0.000", "90.000"])
        dead = BenchmarkResult(
            name="dead", ops=2, elapsed_s=1.5, errors=2,
            error_times_s=[0.3, 1.4],
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([dead]))))
        self.assertEqual([r["iqr_ms"] for r in rows],
                         ["0.000", "0.000"])

    def test_time_series_per_op_iqr_in_reports(self):
        # Per-op per-second IQR splits each second's
        # middle-half width by op in JSON and Markdown
        # alike: second 0 SETs are 1..100 ms (p25 25.000,
        # p75 75.000, IQR 50.000) while GETs are 99 at
        # 10 ms plus one 100 ms outlier (IQR 0.000 despite
        # the 90.000 spread), neither in the stall second
        # 1 (n/a, not 0.000), only SET (4 ms, IQR 0.000)
        # in second 2. The per-op IQR columns follow the
        # overall IQR column. A result built before
        # per-op completion times were kept reads
        # null/n/a.
        result = BenchmarkResult(
            name="cinder", ops=201, elapsed_s=2.5, errors=0,
            latencies_ns=([i * 1_000_000 for i in range(1, 101)]
                          + [10_000_000] * 99 + [100_000_000]
                          + [4_000_000]),
            times_s=[0.1] * 200 + [2.3],
            times_by_op={"SET": [0.1] * 100 + [2.3],
                         "GET": [0.5] * 100},
            latencies_by_op={
                "SET": [i * 1_000_000 for i in range(1, 101)]
                       + [4_000_000],
                "GET": [10_000_000] * 99 + [100_000_000]},
            error_times_s=[],
            error_times_by_op={"SET": [], "GET": []},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["iqr_ms_by_op"] for b in series],
                         [{"SET": 50.0, "GET": 0.0},
                          {"SET": None, "GET": None},
                          {"SET": 0.0, "GET": None}])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn("IQR (ms) | SET IQR (ms) | GET IQR (ms) |",
                      text)
        self.assertTrue(
            [line for line in text.splitlines()
             if line.startswith("| Second")][0]
            .endswith("IQR (ms) | SET IQR (ms) | GET IQR (ms) | MAD (ms) | SET MAD (ms) | GET MAD (ms) | geomean (ms) | SET geomean (ms) | GET geomean (ms) | harmonic (ms) | SET harmonic (ms) | GET harmonic (ms) | rms (ms) | SET rms (ms) | GET rms (ms) | trimean (ms) | SET trimean (ms) | GET trimean (ms) | midhinge (ms) | SET midhinge (ms) | GET midhinge (ms) | midrange (ms) | SET midrange (ms) | GET midrange (ms) |"))
        legacy = BenchmarkResult(
            name="legacy", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
        )
        parsed = json.loads(render_json([legacy], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["iqr_ms_by_op"] for b in series],
                         [None])

    def test_csv_per_op_iqr_per_second(self):
        # The set_iqr_ms/get_iqr_ms columns are appended
        # after the overall iqr_ms column, so existing
        # positions do not move; an op that completed
        # nothing that second reads n/a, as does a result
        # built before per-op completion times were kept.
        result = BenchmarkResult(
            name="cinder", ops=201, elapsed_s=2.5, errors=0,
            latencies_ns=([i * 1_000_000 for i in range(1, 101)]
                          + [10_000_000] * 99 + [100_000_000]
                          + [4_000_000]),
            times_s=[0.1] * 200 + [2.3],
            times_by_op={"SET": [0.1] * 100 + [2.3],
                         "GET": [0.5] * 100},
            latencies_by_op={
                "SET": [i * 1_000_000 for i in range(1, 101)]
                       + [4_000_000],
                "GET": [10_000_000] * 99 + [100_000_000]},
            error_times_s=[],
            error_times_by_op={"SET": [], "GET": []},
        )
        text = render_csv([result])
        header = text.splitlines()[0]
        self.assertTrue(header.endswith(
            "iqr_ms,set_iqr_ms,get_iqr_ms,mad_ms,set_mad_ms,get_mad_ms,geomean_ms,set_geomean_ms,get_geomean_ms,harmonic_ms,set_harmonic_ms,get_harmonic_ms,rms_ms,set_rms_ms,get_rms_ms,trimean_ms,set_trimean_ms,get_trimean_ms,midhinge_ms,set_midhinge_ms,get_midhinge_ms,midrange_ms,set_midrange_ms,get_midrange_ms"), header)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual([r["set_iqr_ms"] for r in rows],
                         ["50.000", "n/a", "0.000"])
        self.assertEqual([r["get_iqr_ms"] for r in rows],
                         ["0.000", "n/a", "n/a"])
        legacy = BenchmarkResult(
            name="legacy", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
            error_times_by_op={"SET": []},
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([legacy]))))
        self.assertEqual([r["set_iqr_ms"] for r in rows],
                         ["n/a"])

    def test_time_series_per_client_iqr_in_reports(self):
        # Per-client per-second IQR splits each second's
        # middle-half width by client in JSON and Markdown
        # alike: second 0 client 0 is 1..100 ms (p25
        # 25.000, p75 75.000, IQR 50.000) while client 1 is
        # 99 at 10 ms plus one 100 ms outlier (IQR 0.000
        # despite the 90.000 spread), neither in the stall
        # second 1 (n/a, not 0.000), only client 0 (4 ms,
        # IQR 0.000) in second 2. The per-client IQR
        # columns follow the per-op IQR columns. A result
        # built before per-client completion times were
        # kept reads null/n/a.
        result = BenchmarkResult(
            name="cinder", ops=201, elapsed_s=2.5, errors=0,
            latencies_ns=([i * 1_000_000 for i in range(1, 101)]
                          + [10_000_000] * 99 + [100_000_000]
                          + [4_000_000]),
            times_s=[0.1] * 200 + [2.3],
            times_by_client={0: [0.1] * 100 + [2.3],
                             1: [0.5] * 100},
            latencies_by_client={
                0: [i * 1_000_000 for i in range(1, 101)]
                   + [4_000_000],
                1: [10_000_000] * 99 + [100_000_000]},
            error_times_s=[],
            error_times_by_client={0: [], 1: []},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["iqr_ms_by_client"] for b in series],
                         [{"0": 50.0, "1": 0.0},
                          {"0": None, "1": None},
                          {"0": 0.0, "1": None}])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn(
            "Client 0 IQR (ms) | Client 1 IQR (ms) |", text)
        self.assertTrue(
            [line for line in text.splitlines()
             if line.startswith("| Second")][0]
            .endswith("Client 0 IQR (ms) | Client 1 IQR (ms) | MAD (ms) | Client 0 MAD (ms) | Client 1 MAD (ms) | geomean (ms) | Client 0 geomean (ms) | Client 1 geomean (ms) | harmonic (ms) | Client 0 harmonic (ms) | Client 1 harmonic (ms) | rms (ms) | Client 0 rms (ms) | Client 1 rms (ms) | trimean (ms) | Client 0 trimean (ms) | Client 1 trimean (ms) | midhinge (ms) | Client 0 midhinge (ms) | Client 1 midhinge (ms) | midrange (ms) | Client 0 midrange (ms) | Client 1 midrange (ms) |"))
        legacy = BenchmarkResult(
            name="legacy", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
        )
        parsed = json.loads(render_json([legacy], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["iqr_ms_by_client"] for b in series],
                         [None])

    def test_csv_per_client_iqr_per_second(self):
        # The client_0_iqr_ms/client_1_iqr_ms columns are
        # appended after the per-op iqr columns, so
        # existing positions do not move; a client that
        # completed nothing that second reads n/a, as does
        # a result built before per-client completion times
        # were kept.
        result = BenchmarkResult(
            name="cinder", ops=201, elapsed_s=2.5, errors=0,
            latencies_ns=([i * 1_000_000 for i in range(1, 101)]
                          + [10_000_000] * 99 + [100_000_000]
                          + [4_000_000]),
            times_s=[0.1] * 200 + [2.3],
            times_by_client={0: [0.1] * 100 + [2.3],
                             1: [0.5] * 100},
            latencies_by_client={
                0: [i * 1_000_000 for i in range(1, 101)]
                   + [4_000_000],
                1: [10_000_000] * 99 + [100_000_000]},
            error_times_s=[],
            error_times_by_client={0: [], 1: []},
        )
        text = render_csv([result])
        header = text.splitlines()[0]
        self.assertTrue(header.endswith(
            "client_0_iqr_ms,client_1_iqr_ms,mad_ms,client_0_mad_ms,client_1_mad_ms,geomean_ms,client_0_geomean_ms,client_1_geomean_ms,harmonic_ms,client_0_harmonic_ms,client_1_harmonic_ms,rms_ms,client_0_rms_ms,client_1_rms_ms,trimean_ms,client_0_trimean_ms,client_1_trimean_ms,midhinge_ms,client_0_midhinge_ms,client_1_midhinge_ms,midrange_ms,client_0_midrange_ms,client_1_midrange_ms"), header)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual([r["client_0_iqr_ms"] for r in rows],
                         ["50.000", "n/a", "0.000"])
        self.assertEqual([r["client_1_iqr_ms"] for r in rows],
                         ["0.000", "n/a", "n/a"])
        legacy = BenchmarkResult(
            name="legacy", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
            error_times_by_client={0: []},
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([legacy]))))
        self.assertEqual([r["client_0_iqr_ms"] for r in rows],
                         ["n/a"])

    def test_time_series_mad_in_reports(self):
        # Overall per-second median absolute deviation
        # (median of |latency - p50|) in JSON and
        # Markdown alike: second 0 is 1..100 ms (p50
        # 50.000, mad 25.000), the stall second 1 reads
        # 0.0/0.000 like mean/max and the percentiles,
        # and second 2 is 99 ops at 10 ms plus one
        # 100 ms outlier (stddev inflated, mad 0.000).
        # The final MAD column is appended after the
        # per-client IQR columns.
        latencies = ([i * 1_000_000 for i in range(1, 101)]
                     + [10_000_000] * 99 + [100_000_000])
        result = BenchmarkResult(
            name="cinder", ops=200, elapsed_s=2.5, errors=0,
            latencies_ns=latencies,
            times_s=[0.1] * 100 + [2.1] * 100,
            times_by_client={0: [0.1] * 100 + [2.1] * 100},
            latencies_by_client={0: latencies},
            error_times_s=[],
            error_times_by_client={0: []},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["mad_ms"] for b in series],
                         [25.0, 0.0, 0.0])
        self.assertGreater(series[2]["stddev_ms"], 0.0)
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn("MAD (ms) |", text)
        self.assertTrue(
            [line for line in text.splitlines()
             if line.startswith("| Second")][0]
            .endswith("Client 0 IQR (ms) | MAD (ms) | Client 0 MAD (ms) | geomean (ms) | Client 0 geomean (ms) | harmonic (ms) | Client 0 harmonic (ms) | rms (ms) | Client 0 rms (ms) | trimean (ms) | Client 0 trimean (ms) | midhinge (ms) | Client 0 midhinge (ms) | midrange (ms) | Client 0 midrange (ms) |"))
        # Error-only seconds past the last successful op
        # (and an all-failure run) read mad 0.0/0.000.
        dead = BenchmarkResult(
            name="dead", ops=2, elapsed_s=2.5, errors=2,
            error_times_s=[0.3, 2.2],
        )
        parsed = json.loads(render_json([dead], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["mad_ms"] for b in series],
                         [0.0, 0.0, 0.0])
        # A bucket built before mad was kept cannot derive
        # it where max differs from min (null/n/a, not a
        # fabricated 0); where max equals min every
        # sample is that value, so the mad is exactly 0.
        legacy_buckets = [
            {"second": 0, "ops": 2, "mean_ms": 1.5,
             "max_ms": 2.0, "p99_ms": 2.0, "p95_ms": 2.0,
             "p50_ms": 1.0, "min_ms": 1.0, "spread_ms": 1.0,
             "stddev_ms": 0.5, "p90_ms": 2.0,
             "p75_ms": 2.0, "p25_ms": 1.0, "p10_ms": 1.0,
             "p5_ms": 1.0, "p1_ms": 1.0, "p99_9_ms": 2.0,
             "p99_99_ms": 2.0, "p99_999_ms": 2.0,
             "iqr_ms": 1.0},
            {"second": 1, "ops": 1, "mean_ms": 4.0,
             "max_ms": 4.0, "p99_ms": 4.0, "p95_ms": 4.0,
             "p50_ms": 4.0, "min_ms": 4.0},
        ]
        legacy_cls = type(
            "LegacyResult", (BenchmarkResult,),
            {"time_series": property(
                lambda self: [dict(b) for b in legacy_buckets])})
        legacy = legacy_cls(
            name="legacy", ops=3, elapsed_s=1.5, errors=0,
            latencies_ns=[1_000_000, 2_000_000, 4_000_000],
            times_s=[0.1, 0.2, 1.1],
            error_times_s=[])
        parsed = json.loads(render_json([legacy], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["mad_ms"] for b in series],
                         [None, 0.0])
        rows = list(csv.DictReader(
            io.StringIO(render_csv([legacy]))))
        self.assertEqual([r["mad_ms"] for r in rows],
                         ["n/a", "0.000"])
        text = render_markdown([legacy], _workload(), "kvbench")
        self.assertIn("n/a |", text)

    def test_csv_mad_per_second(self):
        # The final mad_ms column is appended after the
        # per-client iqr columns, so existing positions
        # do not move: second 0 (1..100 ms) reads 25.000,
        # the stall second 0.000, and second 2 (99 at
        # 10 ms, one at 100 ms) 0.000 despite its
        # inflated stddev.
        latencies = ([i * 1_000_000 for i in range(1, 101)]
                     + [10_000_000] * 99 + [100_000_000])
        result = BenchmarkResult(
            name="cinder", ops=200, elapsed_s=2.5, errors=0,
            latencies_ns=latencies,
            times_s=[0.1] * 100 + [2.1] * 100,
            times_by_client={0: [0.1] * 100 + [2.1] * 100},
            latencies_by_client={0: latencies},
            error_times_s=[],
            error_times_by_client={0: []},
        )
        text = render_csv([result])
        header = text.splitlines()[0]
        self.assertTrue(header.endswith(
            "client_0_iqr_ms,mad_ms,client_0_mad_ms,geomean_ms,client_0_geomean_ms,harmonic_ms,client_0_harmonic_ms,rms_ms,client_0_rms_ms,trimean_ms,client_0_trimean_ms,midhinge_ms,client_0_midhinge_ms,midrange_ms,client_0_midrange_ms"), header)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual([r["mad_ms"] for r in rows],
                         ["25.000", "0.000", "0.000"])
        dead = BenchmarkResult(
            name="dead", ops=2, elapsed_s=1.5, errors=2,
            error_times_s=[0.3, 1.4],
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([dead]))))
        self.assertEqual([r["mad_ms"] for r in rows],
                         ["0.000", "0.000"])

    def test_time_series_per_op_mad_in_reports(self):
        # Per-op per-second MAD splits each second's
        # robust spread by op in JSON and Markdown alike:
        # second 0 SETs are 1..100 ms (p50 50.000, MAD
        # 25.000) while GETs are 99 at 10 ms plus one
        # 100 ms outlier (MAD 0.000 despite the 90.000
        # spread), neither in the stall second 1 (n/a,
        # not 0.000), only SET (4 ms, MAD 0.000) in
        # second 2. The per-op MAD columns follow the
        # overall MAD column. A result built before
        # per-op completion times were kept reads
        # null/n/a.
        result = BenchmarkResult(
            name="cinder", ops=201, elapsed_s=2.5, errors=0,
            latencies_ns=([i * 1_000_000 for i in range(1, 101)]
                          + [10_000_000] * 99 + [100_000_000]
                          + [4_000_000]),
            times_s=[0.1] * 200 + [2.3],
            times_by_op={"SET": [0.1] * 100 + [2.3],
                         "GET": [0.5] * 100},
            latencies_by_op={
                "SET": [i * 1_000_000 for i in range(1, 101)]
                       + [4_000_000],
                "GET": [10_000_000] * 99 + [100_000_000]},
            error_times_s=[],
            error_times_by_op={"SET": [], "GET": []},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["mad_ms_by_op"] for b in series],
                         [{"SET": 25.0, "GET": 0.0},
                          {"SET": None, "GET": None},
                          {"SET": 0.0, "GET": None}])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn("MAD (ms) | SET MAD (ms) | GET MAD (ms) |",
                      text)
        self.assertTrue(
            [line for line in text.splitlines()
             if line.startswith("| Second")][0]
            .endswith("MAD (ms) | SET MAD (ms) | GET MAD (ms) | geomean (ms) | SET geomean (ms) | GET geomean (ms) | harmonic (ms) | SET harmonic (ms) | GET harmonic (ms) | rms (ms) | SET rms (ms) | GET rms (ms) | trimean (ms) | SET trimean (ms) | GET trimean (ms) | midhinge (ms) | SET midhinge (ms) | GET midhinge (ms) | midrange (ms) | SET midrange (ms) | GET midrange (ms) |"))
        legacy = BenchmarkResult(
            name="legacy", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
        )
        parsed = json.loads(render_json([legacy], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["mad_ms_by_op"] for b in series],
                         [None])

    def test_csv_per_op_mad_per_second(self):
        # The set_mad_ms/get_mad_ms columns are appended
        # after the overall mad_ms column, so existing
        # positions do not move; an op that completed
        # nothing that second reads n/a, as does a result
        # built before per-op completion times were kept.
        result = BenchmarkResult(
            name="cinder", ops=201, elapsed_s=2.5, errors=0,
            latencies_ns=([i * 1_000_000 for i in range(1, 101)]
                          + [10_000_000] * 99 + [100_000_000]
                          + [4_000_000]),
            times_s=[0.1] * 200 + [2.3],
            times_by_op={"SET": [0.1] * 100 + [2.3],
                         "GET": [0.5] * 100},
            latencies_by_op={
                "SET": [i * 1_000_000 for i in range(1, 101)]
                       + [4_000_000],
                "GET": [10_000_000] * 99 + [100_000_000]},
            error_times_s=[],
            error_times_by_op={"SET": [], "GET": []},
        )
        text = render_csv([result])
        header = text.splitlines()[0]
        self.assertTrue(header.endswith(
            "mad_ms,set_mad_ms,get_mad_ms,geomean_ms,set_geomean_ms,get_geomean_ms,harmonic_ms,set_harmonic_ms,get_harmonic_ms,rms_ms,set_rms_ms,get_rms_ms,trimean_ms,set_trimean_ms,get_trimean_ms,midhinge_ms,set_midhinge_ms,get_midhinge_ms,midrange_ms,set_midrange_ms,get_midrange_ms"), header)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual([r["set_mad_ms"] for r in rows],
                         ["25.000", "n/a", "0.000"])
        self.assertEqual([r["get_mad_ms"] for r in rows],
                         ["0.000", "n/a", "n/a"])
        legacy = BenchmarkResult(
            name="legacy", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
            error_times_by_op={"SET": []},
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([legacy]))))
        self.assertEqual([r["set_mad_ms"] for r in rows],
                         ["n/a"])

    def test_time_series_per_client_mad_in_reports(self):
        # Per-client per-second MAD splits each second's
        # robust spread by client in JSON and Markdown
        # alike: second 0 client 0 is 1..100 ms (p50
        # 50.000, MAD 25.000) while client 1 is 99 at
        # 10 ms plus one 100 ms outlier (MAD 0.000 despite
        # the 90.000 spread), neither in the stall second
        # 1 (n/a, not 0.000), only client 0 (4 ms, MAD
        # 0.000) in second 2. The per-client MAD columns
        # follow the per-op MAD columns. A result built
        # before per-client completion times were kept
        # reads null/n/a.
        result = BenchmarkResult(
            name="cinder", ops=201, elapsed_s=2.5, errors=0,
            latencies_ns=([i * 1_000_000 for i in range(1, 101)]
                          + [10_000_000] * 99 + [100_000_000]
                          + [4_000_000]),
            times_s=[0.1] * 200 + [2.3],
            times_by_client={0: [0.1] * 100 + [2.3],
                             1: [0.5] * 100},
            latencies_by_client={
                0: [i * 1_000_000 for i in range(1, 101)]
                   + [4_000_000],
                1: [10_000_000] * 99 + [100_000_000]},
            error_times_s=[],
            error_times_by_client={0: [], 1: []},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["mad_ms_by_client"] for b in series],
                         [{"0": 25.0, "1": 0.0},
                          {"0": None, "1": None},
                          {"0": 0.0, "1": None}])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn(
            "Client 0 MAD (ms) | Client 1 MAD (ms) |", text)
        self.assertTrue(
            [line for line in text.splitlines()
             if line.startswith("| Second")][0]
            .endswith("MAD (ms) | Client 0 MAD (ms) | "
                      "Client 1 MAD (ms) | geomean (ms) | "
                      "Client 0 geomean (ms) | "
                      "Client 1 geomean (ms) | harmonic (ms) | Client 0 harmonic (ms) | Client 1 harmonic (ms) | rms (ms) | Client 0 rms (ms) | Client 1 rms (ms) | trimean (ms) | Client 0 trimean (ms) | Client 1 trimean (ms) | midhinge (ms) | Client 0 midhinge (ms) | Client 1 midhinge (ms) | midrange (ms) | Client 0 midrange (ms) | Client 1 midrange (ms) |"))
        legacy = BenchmarkResult(
            name="legacy", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
        )
        parsed = json.loads(render_json([legacy], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["mad_ms_by_client"] for b in series],
                         [None])

    def test_csv_per_client_mad_per_second(self):
        # The client_0_mad_ms/client_1_mad_ms columns are
        # appended after the per-op mad columns, so
        # existing positions do not move; a client that
        # completed nothing that second reads n/a, as does
        # a result built before per-client completion times
        # were kept.
        result = BenchmarkResult(
            name="cinder", ops=201, elapsed_s=2.5, errors=0,
            latencies_ns=([i * 1_000_000 for i in range(1, 101)]
                          + [10_000_000] * 99 + [100_000_000]
                          + [4_000_000]),
            times_s=[0.1] * 200 + [2.3],
            times_by_client={0: [0.1] * 100 + [2.3],
                             1: [0.5] * 100},
            latencies_by_client={
                0: [i * 1_000_000 for i in range(1, 101)]
                   + [4_000_000],
                1: [10_000_000] * 99 + [100_000_000]},
            error_times_s=[],
            error_times_by_client={0: [], 1: []},
        )
        text = render_csv([result])
        header = text.splitlines()[0]
        self.assertTrue(header.endswith(
            "mad_ms,client_0_mad_ms,client_1_mad_ms,geomean_ms,client_0_geomean_ms,client_1_geomean_ms,harmonic_ms,client_0_harmonic_ms,client_1_harmonic_ms,rms_ms,client_0_rms_ms,client_1_rms_ms,trimean_ms,client_0_trimean_ms,client_1_trimean_ms,midhinge_ms,client_0_midhinge_ms,client_1_midhinge_ms,midrange_ms,client_0_midrange_ms,client_1_midrange_ms"), header)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual([r["client_0_mad_ms"] for r in rows],
                         ["25.000", "n/a", "0.000"])
        self.assertEqual([r["client_1_mad_ms"] for r in rows],
                         ["0.000", "n/a", "n/a"])
        legacy = BenchmarkResult(
            name="legacy", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
            error_times_by_client={0: []},
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([legacy]))))
        self.assertEqual([r["client_0_mad_ms"] for r in rows],
                         ["n/a"])

    def test_time_series_geomean_in_reports(self):
        # Overall per-second geometric mean latency (exp
        # of the mean of the log latencies) in JSON and
        # Markdown alike: second 0 is 1 ms and 4 ms
        # (geomean 2.000, apart from the 2.500 mean), the
        # stall second 1 reads 0.0/0.000 like mean/max
        # and the percentiles, and second 2 is 2 ms and
        # 8 ms (geomean 4.000, apart from the 5.000
        # mean). The final geomean column is appended
        # after the per-client MAD columns.
        latencies = [1_000_000, 4_000_000,
                     2_000_000, 8_000_000]
        result = BenchmarkResult(
            name="cinder", ops=4, elapsed_s=2.5, errors=0,
            latencies_ns=latencies,
            times_s=[0.1, 0.2, 2.1, 2.2],
            times_by_client={0: [0.1, 0.2, 2.1, 2.2]},
            latencies_by_client={0: latencies},
            error_times_s=[],
            error_times_by_client={0: []},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["geomean_ms"] for b in series],
                         [2.0, 0.0, 4.0])
        self.assertEqual([b["mean_ms"] for b in series],
                         [2.5, 0.0, 5.0])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn("geomean (ms) |", text)
        self.assertTrue(
            [line for line in text.splitlines()
             if line.startswith("| Second")][0]
            .endswith("Client 0 MAD (ms) | geomean (ms) | Client 0 geomean (ms) | harmonic (ms) | Client 0 harmonic (ms) | rms (ms) | Client 0 rms (ms) | trimean (ms) | Client 0 trimean (ms) | midhinge (ms) | Client 0 midhinge (ms) | midrange (ms) | Client 0 midrange (ms) |"))
        # Error-only seconds past the last successful op
        # (and an all-failure run) read geomean 0.0/0.000.
        dead = BenchmarkResult(
            name="dead", ops=2, elapsed_s=2.5, errors=2,
            error_times_s=[0.3, 2.2],
        )
        parsed = json.loads(render_json([dead], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["geomean_ms"] for b in series],
                         [0.0, 0.0, 0.0])
        # A bucket built before geomean was kept cannot
        # derive it where max differs from min (null/n/a,
        # not a fabricated 0); where max equals min every
        # sample is that value, so the geomean is exactly
        # it.
        legacy_buckets = [
            {"second": 0, "ops": 2, "mean_ms": 2.5,
             "max_ms": 4.0, "p99_ms": 4.0, "p95_ms": 4.0,
             "p50_ms": 1.0, "min_ms": 1.0, "spread_ms": 3.0,
             "stddev_ms": 1.5, "p90_ms": 4.0,
             "p75_ms": 4.0, "p25_ms": 1.0, "p10_ms": 1.0,
             "p5_ms": 1.0, "p1_ms": 1.0, "p99_9_ms": 4.0,
             "p99_99_ms": 4.0, "p99_999_ms": 4.0,
             "iqr_ms": 3.0, "mad_ms": 1.5},
            {"second": 1, "ops": 1, "mean_ms": 4.0,
             "max_ms": 4.0, "p99_ms": 4.0, "p95_ms": 4.0,
             "p50_ms": 4.0, "min_ms": 4.0},
        ]
        legacy_cls = type(
            "LegacyResult", (BenchmarkResult,),
            {"time_series": property(
                lambda self: [dict(b) for b in legacy_buckets])})
        legacy = legacy_cls(
            name="legacy", ops=3, elapsed_s=1.5, errors=0,
            latencies_ns=[1_000_000, 4_000_000, 4_000_000],
            times_s=[0.1, 0.2, 1.1],
            error_times_s=[])
        parsed = json.loads(render_json([legacy], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["geomean_ms"] for b in series],
                         [None, 4.0])
        rows = list(csv.DictReader(
            io.StringIO(render_csv([legacy]))))
        self.assertEqual([r["geomean_ms"] for r in rows],
                         ["n/a", "4.000"])
        text = render_markdown([legacy], _workload(), "kvbench")
        self.assertIn("n/a |", text)

    def test_csv_geomean_per_second(self):
        # The final geomean_ms column is appended after
        # the per-client mad columns, so existing
        # positions do not move: second 0 (1 ms and 4 ms)
        # reads 2.000, the stall second 0.000, and
        # second 2 (2 ms and 8 ms) 4.000, each apart
        # from that second's arithmetic mean.
        latencies = [1_000_000, 4_000_000,
                     2_000_000, 8_000_000]
        result = BenchmarkResult(
            name="cinder", ops=4, elapsed_s=2.5, errors=0,
            latencies_ns=latencies,
            times_s=[0.1, 0.2, 2.1, 2.2],
            times_by_client={0: [0.1, 0.2, 2.1, 2.2]},
            latencies_by_client={0: latencies},
            error_times_s=[],
            error_times_by_client={0: []},
        )
        text = render_csv([result])
        header = text.splitlines()[0]
        self.assertTrue(header.endswith(
            "client_0_mad_ms,geomean_ms,client_0_geomean_ms,harmonic_ms,client_0_harmonic_ms,rms_ms,client_0_rms_ms,trimean_ms,client_0_trimean_ms,midhinge_ms,client_0_midhinge_ms,midrange_ms,client_0_midrange_ms"), header)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual([r["geomean_ms"] for r in rows],
                         ["2.000", "0.000", "4.000"])
        self.assertEqual([r["mean_ms"] for r in rows],
                         ["2.500", "0.000", "5.000"])
        dead = BenchmarkResult(
            name="dead", ops=2, elapsed_s=1.5, errors=2,
            error_times_s=[0.3, 1.4],
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([dead]))))
        self.assertEqual([r["geomean_ms"] for r in rows],
                         ["0.000", "0.000"])

    def test_time_series_per_op_geomean_in_reports(self):
        # Per-op per-second geomean splits each second's
        # multiplicative centre by op in JSON and Markdown
        # alike: second 0 SETs are 1 ms and 4 ms
        # (geomean 2.000, apart from the 2.500 mean) while
        # GETs are 2 ms and 8 ms (geomean 4.000), neither
        # in the stall second 1 (n/a, not 0.000), only SET
        # (4 ms, geomean 4.000) in second 2. The per-op
        # geomean columns follow the overall geomean
        # column. A result built before per-op completion
        # times were kept reads null/n/a.
        result = BenchmarkResult(
            name="cinder", ops=5, elapsed_s=2.5, errors=0,
            latencies_ns=[1_000_000, 4_000_000, 2_000_000,
                          8_000_000, 4_000_000],
            times_s=[0.1, 0.2, 0.5, 0.6, 2.3],
            times_by_op={"SET": [0.1, 0.2, 2.3],
                         "GET": [0.5, 0.6]},
            latencies_by_op={
                "SET": [1_000_000, 4_000_000, 4_000_000],
                "GET": [2_000_000, 8_000_000]},
            error_times_s=[],
            error_times_by_op={"SET": [], "GET": []},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(
            [b["geomean_ms_by_op"] for b in series],
            [{"SET": 2.0, "GET": 4.0},
             {"SET": None, "GET": None},
             {"SET": 4.0, "GET": None}])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn(
            "geomean (ms) | SET geomean (ms) | "
            "GET geomean (ms) |", text)
        self.assertTrue(
            [line for line in text.splitlines()
             if line.startswith("| Second")][0]
            .endswith("geomean (ms) | SET geomean (ms) | "
                      "GET geomean (ms) | harmonic (ms) | "
                      "SET harmonic (ms) | "
                      "GET harmonic (ms) | rms (ms) | SET rms (ms) | GET rms (ms) | trimean (ms) | SET trimean (ms) | GET trimean (ms) | midhinge (ms) | SET midhinge (ms) | GET midhinge (ms) | midrange (ms) | SET midrange (ms) | GET midrange (ms) |"))
        legacy = BenchmarkResult(
            name="legacy", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
        )
        parsed = json.loads(render_json([legacy], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["geomean_ms_by_op"] for b in series],
                         [None])

    def test_csv_per_op_geomean_per_second(self):
        # The set_geomean_ms/get_geomean_ms columns are
        # appended after the overall geomean_ms column, so
        # existing positions do not move; an op that
        # completed nothing that second reads n/a, as does
        # a result built before per-op completion times
        # were kept.
        result = BenchmarkResult(
            name="cinder", ops=5, elapsed_s=2.5, errors=0,
            latencies_ns=[1_000_000, 4_000_000, 2_000_000,
                          8_000_000, 4_000_000],
            times_s=[0.1, 0.2, 0.5, 0.6, 2.3],
            times_by_op={"SET": [0.1, 0.2, 2.3],
                         "GET": [0.5, 0.6]},
            latencies_by_op={
                "SET": [1_000_000, 4_000_000, 4_000_000],
                "GET": [2_000_000, 8_000_000]},
            error_times_s=[],
            error_times_by_op={"SET": [], "GET": []},
        )
        text = render_csv([result])
        header = text.splitlines()[0]
        self.assertTrue(header.endswith(
            "geomean_ms,set_geomean_ms,get_geomean_ms,"
            "harmonic_ms,set_harmonic_ms,get_harmonic_ms,rms_ms,set_rms_ms,get_rms_ms,trimean_ms,set_trimean_ms,get_trimean_ms,midhinge_ms,set_midhinge_ms,get_midhinge_ms,midrange_ms,set_midrange_ms,get_midrange_ms"),
            header)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual([r["set_geomean_ms"] for r in rows],
                         ["2.000", "n/a", "4.000"])
        self.assertEqual([r["get_geomean_ms"] for r in rows],
                         ["4.000", "n/a", "n/a"])
        legacy = BenchmarkResult(
            name="legacy", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
            error_times_by_op={"SET": []},
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([legacy]))))
        self.assertEqual([r["set_geomean_ms"] for r in rows],
                         ["n/a"])

    def test_time_series_per_client_geomean_in_reports(self):
        # Per-client per-second geomean splits each
        # second's multiplicative centre by client in JSON
        # and Markdown alike: second 0 client 0 is 1 ms
        # and 4 ms (geomean 2.000, apart from the 2.500
        # mean) while client 1 is 2 ms and 8 ms (geomean
        # 4.000), neither in the stall second 1 (n/a, not
        # 0.000), only client 0 (4 ms, geomean 4.000) in
        # second 2. The per-client geomean columns follow
        # the per-op geomean columns. A result built
        # before per-client completion times were kept
        # reads null/n/a.
        result = BenchmarkResult(
            name="cinder", ops=5, elapsed_s=2.5, errors=0,
            latencies_ns=[1_000_000, 4_000_000, 2_000_000,
                          8_000_000, 4_000_000],
            times_s=[0.1, 0.2, 0.5, 0.6, 2.3],
            times_by_client={0: [0.1, 0.2, 2.3],
                             1: [0.5, 0.6]},
            latencies_by_client={
                0: [1_000_000, 4_000_000, 4_000_000],
                1: [2_000_000, 8_000_000]},
            error_times_s=[],
            error_times_by_client={0: [], 1: []},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(
            [b["geomean_ms_by_client"] for b in series],
            [{"0": 2.0, "1": 4.0},
             {"0": None, "1": None},
             {"0": 4.0, "1": None}])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn(
            "geomean (ms) | Client 0 geomean (ms) | "
            "Client 1 geomean (ms) |", text)
        self.assertTrue(
            [line for line in text.splitlines()
             if line.startswith("| Second")][0]
            .endswith("geomean (ms) | "
                      "Client 0 geomean (ms) | "
                      "Client 1 geomean (ms) | harmonic (ms) | Client 0 harmonic (ms) | Client 1 harmonic (ms) | rms (ms) | Client 0 rms (ms) | Client 1 rms (ms) | trimean (ms) | Client 0 trimean (ms) | Client 1 trimean (ms) | midhinge (ms) | Client 0 midhinge (ms) | Client 1 midhinge (ms) | midrange (ms) | Client 0 midrange (ms) | Client 1 midrange (ms) |"))
        legacy = BenchmarkResult(
            name="legacy", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
        )
        parsed = json.loads(render_json([legacy], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(
            [b["geomean_ms_by_client"] for b in series],
            [None])

    def test_csv_per_client_geomean_per_second(self):
        # The client_0_geomean_ms/client_1_geomean_ms
        # columns are appended after the per-op geomean
        # columns, so existing positions do not move; a
        # client that completed nothing that second reads
        # n/a, as does a result built before per-client
        # completion times were kept.
        result = BenchmarkResult(
            name="cinder", ops=5, elapsed_s=2.5, errors=0,
            latencies_ns=[1_000_000, 4_000_000, 2_000_000,
                          8_000_000, 4_000_000],
            times_s=[0.1, 0.2, 0.5, 0.6, 2.3],
            times_by_client={0: [0.1, 0.2, 2.3],
                             1: [0.5, 0.6]},
            latencies_by_client={
                0: [1_000_000, 4_000_000, 4_000_000],
                1: [2_000_000, 8_000_000]},
            error_times_s=[],
            error_times_by_client={0: [], 1: []},
        )
        text = render_csv([result])
        header = text.splitlines()[0]
        self.assertTrue(header.endswith(
            "geomean_ms,client_0_geomean_ms,"
            "client_1_geomean_ms,harmonic_ms,client_0_harmonic_ms,client_1_harmonic_ms,rms_ms,client_0_rms_ms,client_1_rms_ms,trimean_ms,client_0_trimean_ms,client_1_trimean_ms,midhinge_ms,client_0_midhinge_ms,client_1_midhinge_ms,midrange_ms,client_0_midrange_ms,client_1_midrange_ms"), header)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual(
            [r["client_0_geomean_ms"] for r in rows],
            ["2.000", "n/a", "4.000"])
        self.assertEqual(
            [r["client_1_geomean_ms"] for r in rows],
            ["4.000", "n/a", "n/a"])
        legacy = BenchmarkResult(
            name="legacy", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
            error_times_by_client={0: []},
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([legacy]))))
        self.assertEqual(
            [r["client_0_geomean_ms"] for r in rows],
            ["n/a"])

    def test_time_series_harmonic_in_reports(self):
        # Overall per-second harmonic mean latency (the
        # reciprocal of the mean of the reciprocal
        # latencies) in JSON and Markdown alike: second 0
        # is 1 ms and 4 ms (harmonic 1.600, below the
        # 2.000 geomean and 2.500 mean), the stall second
        # 1 reads 0.0/0.000 like mean/max, and second 2
        # is 2 ms and 8 ms (harmonic 3.200). The final
        # harmonic column is appended after the
        # per-client geomean columns. A zero sample makes
        # a reciprocal infinite, so harmonic reads 0.0.
        latencies = [1_000_000, 4_000_000,
                     2_000_000, 8_000_000]
        result = BenchmarkResult(
            name="cinder", ops=4, elapsed_s=2.5, errors=0,
            latencies_ns=latencies,
            times_s=[0.1, 0.2, 2.1, 2.2],
            times_by_client={0: [0.1, 0.2, 2.1, 2.2]},
            latencies_by_client={0: latencies},
            error_times_s=[],
            error_times_by_client={0: []},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["harmonic_ms"] for b in series],
                         [1.6, 0.0, 3.2])
        self.assertEqual([b["geomean_ms"] for b in series],
                         [2.0, 0.0, 4.0])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn("harmonic (ms) |", text)
        self.assertTrue(
            [line for line in text.splitlines()
             if line.startswith("| Second")][0]
            .endswith("Client 0 geomean (ms) | harmonic (ms) | Client 0 harmonic (ms) | rms (ms) | Client 0 rms (ms) | trimean (ms) | Client 0 trimean (ms) | midhinge (ms) | Client 0 midhinge (ms) | midrange (ms) | Client 0 midrange (ms) |"))
        zero = BenchmarkResult(
            name="zero", ops=2, elapsed_s=0.5, errors=0,
            latencies_ns=[0, 4_000_000], times_s=[0.1, 0.2],
            error_times_s=[])
        parsed = json.loads(render_json([zero], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["harmonic_ms"] for b in series],
                         [0.0])
        # Error-only seconds past the last successful op
        # (and an all-failure run) read harmonic 0.0/0.000.
        dead = BenchmarkResult(
            name="dead", ops=2, elapsed_s=2.5, errors=2,
            error_times_s=[0.3, 2.2],
        )
        parsed = json.loads(render_json([dead], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["harmonic_ms"] for b in series],
                         [0.0, 0.0, 0.0])
        # A bucket built before harmonic was kept cannot
        # derive it where max differs from min (null/n/a,
        # not a fabricated 0); where max equals min every
        # sample is that value, so the harmonic mean is
        # exactly it.
        legacy_buckets = [
            {"second": 0, "ops": 2, "mean_ms": 2.5,
             "max_ms": 4.0, "p99_ms": 4.0, "p95_ms": 4.0,
             "p50_ms": 1.0, "min_ms": 1.0, "spread_ms": 3.0,
             "stddev_ms": 1.5, "p90_ms": 4.0,
             "p75_ms": 4.0, "p25_ms": 1.0, "p10_ms": 1.0,
             "p5_ms": 1.0, "p1_ms": 1.0, "p99_9_ms": 4.0,
             "p99_99_ms": 4.0, "p99_999_ms": 4.0,
             "iqr_ms": 3.0, "mad_ms": 1.5,
             "geomean_ms": 2.0},
            {"second": 1, "ops": 1, "mean_ms": 4.0,
             "max_ms": 4.0, "p99_ms": 4.0, "p95_ms": 4.0,
             "p50_ms": 4.0, "min_ms": 4.0},
        ]
        legacy_cls = type(
            "LegacyResult", (BenchmarkResult,),
            {"time_series": property(
                lambda self: [dict(b) for b in legacy_buckets])})
        legacy = legacy_cls(
            name="legacy", ops=3, elapsed_s=1.5, errors=0,
            latencies_ns=[1_000_000, 4_000_000, 4_000_000],
            times_s=[0.1, 0.2, 1.1],
            error_times_s=[])
        parsed = json.loads(render_json([legacy], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["harmonic_ms"] for b in series],
                         [None, 4.0])
        rows = list(csv.DictReader(
            io.StringIO(render_csv([legacy]))))
        self.assertEqual([r["harmonic_ms"] for r in rows],
                         ["n/a", "4.000"])
        text = render_markdown([legacy], _workload(), "kvbench")
        self.assertIn("n/a |", text)

    def test_csv_harmonic_per_second(self):
        # The final harmonic_ms column is appended after
        # the per-client geomean columns, so existing
        # positions do not move: second 0 (1 ms and 4 ms)
        # reads 1.600, the stall second 0.000, and
        # second 2 (2 ms and 8 ms) 3.200, each below that
        # second's geometric and arithmetic means.
        latencies = [1_000_000, 4_000_000,
                     2_000_000, 8_000_000]
        result = BenchmarkResult(
            name="cinder", ops=4, elapsed_s=2.5, errors=0,
            latencies_ns=latencies,
            times_s=[0.1, 0.2, 2.1, 2.2],
            times_by_client={0: [0.1, 0.2, 2.1, 2.2]},
            latencies_by_client={0: latencies},
            error_times_s=[],
            error_times_by_client={0: []},
        )
        text = render_csv([result])
        header = text.splitlines()[0]
        self.assertTrue(header.endswith(
            "client_0_geomean_ms,harmonic_ms,client_0_harmonic_ms,rms_ms,client_0_rms_ms,trimean_ms,client_0_trimean_ms,midhinge_ms,client_0_midhinge_ms,midrange_ms,client_0_midrange_ms"), header)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual([r["harmonic_ms"] for r in rows],
                         ["1.600", "0.000", "3.200"])
        self.assertEqual([r["geomean_ms"] for r in rows],
                         ["2.000", "0.000", "4.000"])
        dead = BenchmarkResult(
            name="dead", ops=2, elapsed_s=1.5, errors=2,
            error_times_s=[0.3, 1.4],
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([dead]))))
        self.assertEqual([r["harmonic_ms"] for r in rows],
                         ["0.000", "0.000"])

    def test_time_series_per_op_harmonic_in_reports(self):
        # Per-op per-second harmonic mean splits each
        # second's fastest-weighted centre by op in JSON
        # and Markdown alike: second 0 SETs are 1 ms and
        # 4 ms (harmonic 1.600, below the 2.000 geomean)
        # while GETs are 2 ms and 8 ms (harmonic 3.200),
        # neither in the stall second 1 (n/a, not 0.000),
        # only SET (4 ms, harmonic 4.000) in second 2.
        # The per-op harmonic columns follow the overall
        # harmonic column. A result built before per-op
        # completion times were kept reads null/n/a, and a
        # zero sample reads 0.0 for that op.
        result = BenchmarkResult(
            name="cinder", ops=5, elapsed_s=2.5, errors=0,
            latencies_ns=[1_000_000, 4_000_000, 2_000_000,
                          8_000_000, 4_000_000],
            times_s=[0.1, 0.2, 0.5, 0.6, 2.3],
            times_by_op={"SET": [0.1, 0.2, 2.3],
                         "GET": [0.5, 0.6]},
            latencies_by_op={
                "SET": [1_000_000, 4_000_000, 4_000_000],
                "GET": [2_000_000, 8_000_000]},
            error_times_s=[],
            error_times_by_op={"SET": [], "GET": []},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(
            [b["harmonic_ms_by_op"] for b in series],
            [{"SET": 1.6, "GET": 3.2},
             {"SET": None, "GET": None},
             {"SET": 4.0, "GET": None}])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn(
            "harmonic (ms) | SET harmonic (ms) | "
            "GET harmonic (ms) |", text)
        self.assertTrue(
            [line for line in text.splitlines()
             if line.startswith("| Second")][0]
            .endswith("harmonic (ms) | SET harmonic (ms) | "
                      "GET harmonic (ms) | rms (ms) | SET rms (ms) | GET rms (ms) | trimean (ms) | SET trimean (ms) | GET trimean (ms) | midhinge (ms) | SET midhinge (ms) | GET midhinge (ms) | midrange (ms) | SET midrange (ms) | GET midrange (ms) |"))
        zero = BenchmarkResult(
            name="zero", ops=2, elapsed_s=0.5, errors=0,
            latencies_ns=[0, 4_000_000], times_s=[0.1, 0.2],
            times_by_op={"SET": [0.1, 0.2]},
            latencies_by_op={"SET": [0, 4_000_000]},
            error_times_s=[],
            error_times_by_op={"SET": []},
        )
        parsed = json.loads(render_json([zero], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["harmonic_ms_by_op"] for b in series],
                         [{"SET": 0.0}])
        legacy = BenchmarkResult(
            name="legacy", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
        )
        parsed = json.loads(render_json([legacy], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["harmonic_ms_by_op"] for b in series],
                         [None])

    def test_csv_per_op_harmonic_per_second(self):
        # The set_harmonic_ms/get_harmonic_ms columns are
        # appended after the overall harmonic_ms column,
        # so existing positions do not move; an op that
        # completed nothing that second reads n/a, as
        # does a result built before per-op completion
        # times were kept.
        result = BenchmarkResult(
            name="cinder", ops=5, elapsed_s=2.5, errors=0,
            latencies_ns=[1_000_000, 4_000_000, 2_000_000,
                          8_000_000, 4_000_000],
            times_s=[0.1, 0.2, 0.5, 0.6, 2.3],
            times_by_op={"SET": [0.1, 0.2, 2.3],
                         "GET": [0.5, 0.6]},
            latencies_by_op={
                "SET": [1_000_000, 4_000_000, 4_000_000],
                "GET": [2_000_000, 8_000_000]},
            error_times_s=[],
            error_times_by_op={"SET": [], "GET": []},
        )
        text = render_csv([result])
        header = text.splitlines()[0]
        self.assertTrue(header.endswith(
            "harmonic_ms,set_harmonic_ms,get_harmonic_ms,rms_ms,set_rms_ms,get_rms_ms,trimean_ms,set_trimean_ms,get_trimean_ms,midhinge_ms,set_midhinge_ms,get_midhinge_ms,midrange_ms,set_midrange_ms,get_midrange_ms"),
            header)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual([r["set_harmonic_ms"] for r in rows],
                         ["1.600", "n/a", "4.000"])
        self.assertEqual([r["get_harmonic_ms"] for r in rows],
                         ["3.200", "n/a", "n/a"])
        legacy = BenchmarkResult(
            name="legacy", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
            error_times_by_op={"SET": []},
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([legacy]))))
        self.assertEqual([r["set_harmonic_ms"] for r in rows],
                         ["n/a"])

    def test_time_series_per_client_harmonic_in_reports(self):
        # Per-client per-second harmonic mean splits each
        # second's fastest-weighted centre by client in
        # JSON and Markdown alike: second 0 client 0 is
        # 1 ms and 4 ms (harmonic 1.600, below the 2.000
        # geomean) while client 1 is 2 ms and 8 ms
        # (harmonic 3.200), neither in the stall second 1
        # (n/a, not 0.000), only client 0 (4 ms, harmonic
        # 4.000) in second 2. The per-client harmonic
        # columns follow the per-op harmonic columns. A
        # result built before per-client completion times
        # were kept reads null/n/a, and a zero sample
        # reads 0.0 for that client.
        result = BenchmarkResult(
            name="cinder", ops=5, elapsed_s=2.5, errors=0,
            latencies_ns=[1_000_000, 4_000_000, 2_000_000,
                          8_000_000, 4_000_000],
            times_s=[0.1, 0.2, 0.5, 0.6, 2.3],
            times_by_client={0: [0.1, 0.2, 2.3],
                             1: [0.5, 0.6]},
            latencies_by_client={
                0: [1_000_000, 4_000_000, 4_000_000],
                1: [2_000_000, 8_000_000]},
            error_times_s=[],
            error_times_by_client={0: [], 1: []},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(
            [b["harmonic_ms_by_client"] for b in series],
            [{"0": 1.6, "1": 3.2},
             {"0": None, "1": None},
             {"0": 4.0, "1": None}])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn(
            "harmonic (ms) | Client 0 harmonic (ms) | "
            "Client 1 harmonic (ms) |", text)
        self.assertTrue(
            [line for line in text.splitlines()
             if line.startswith("| Second")][0]
            .endswith("harmonic (ms) | "
                      "Client 0 harmonic (ms) | "
                      "Client 1 harmonic (ms) | rms (ms) | Client 0 rms (ms) | Client 1 rms (ms) | trimean (ms) | Client 0 trimean (ms) | Client 1 trimean (ms) | midhinge (ms) | Client 0 midhinge (ms) | Client 1 midhinge (ms) | midrange (ms) | Client 0 midrange (ms) | Client 1 midrange (ms) |"))
        zero = BenchmarkResult(
            name="zero", ops=2, elapsed_s=0.5, errors=0,
            latencies_ns=[0, 4_000_000], times_s=[0.1, 0.2],
            times_by_client={0: [0.1, 0.2]},
            latencies_by_client={0: [0, 4_000_000]},
            error_times_s=[],
            error_times_by_client={0: []},
        )
        parsed = json.loads(render_json([zero], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(
            [b["harmonic_ms_by_client"] for b in series],
            [{"0": 0.0}])
        legacy = BenchmarkResult(
            name="legacy", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
        )
        parsed = json.loads(render_json([legacy], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(
            [b["harmonic_ms_by_client"] for b in series],
            [None])

    def test_csv_per_client_harmonic_per_second(self):
        # The client_0_harmonic_ms/client_1_harmonic_ms
        # columns are appended after the per-op harmonic
        # columns, so existing positions do not move; a
        # client that completed nothing that second reads
        # n/a, as does a result built before per-client
        # completion times were kept.
        result = BenchmarkResult(
            name="cinder", ops=5, elapsed_s=2.5, errors=0,
            latencies_ns=[1_000_000, 4_000_000, 2_000_000,
                          8_000_000, 4_000_000],
            times_s=[0.1, 0.2, 0.5, 0.6, 2.3],
            times_by_client={0: [0.1, 0.2, 2.3],
                             1: [0.5, 0.6]},
            latencies_by_client={
                0: [1_000_000, 4_000_000, 4_000_000],
                1: [2_000_000, 8_000_000]},
            error_times_s=[],
            error_times_by_client={0: [], 1: []},
        )
        text = render_csv([result])
        header = text.splitlines()[0]
        self.assertTrue(header.endswith(
            "harmonic_ms,client_0_harmonic_ms,"
            "client_1_harmonic_ms,rms_ms,client_0_rms_ms,client_1_rms_ms,trimean_ms,client_0_trimean_ms,client_1_trimean_ms,midhinge_ms,client_0_midhinge_ms,client_1_midhinge_ms,midrange_ms,client_0_midrange_ms,client_1_midrange_ms"), header)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual(
            [r["client_0_harmonic_ms"] for r in rows],
            ["1.600", "n/a", "4.000"])
        self.assertEqual(
            [r["client_1_harmonic_ms"] for r in rows],
            ["3.200", "n/a", "n/a"])
        legacy = BenchmarkResult(
            name="legacy", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
            error_times_by_client={0: []},
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([legacy]))))
        self.assertEqual(
            [r["client_0_harmonic_ms"] for r in rows],
            ["n/a"])

    def test_time_series_rms_in_reports(self):
        # Overall per-second RMS (quadratic mean) latency
        # (the square root of the mean of the squared
        # latencies) in JSON and Markdown alike: second 0
        # is 1 ms and 4 ms (rms sqrt(8.5) = 2.915, above
        # the 2.500 mean, 2.000 geomean and 1.600
        # harmonic), the stall second 1 reads 0.0/0.000
        # like mean/max, and second 2 is 2 ms and 8 ms
        # (rms sqrt(34) = 5.831). The final rms column is
        # appended after the per-client harmonic columns.
        # A zero sample contributes nothing to the sum of
        # squares, so [0, 4] reads sqrt(8), not 0.0.
        latencies = [1_000_000, 4_000_000,
                     2_000_000, 8_000_000]
        result = BenchmarkResult(
            name="cinder", ops=4, elapsed_s=2.5, errors=0,
            latencies_ns=latencies,
            times_s=[0.1, 0.2, 2.1, 2.2],
            times_by_client={0: [0.1, 0.2, 2.1, 2.2]},
            latencies_by_client={0: latencies},
            error_times_s=[],
            error_times_by_client={0: []},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["rms_ms"] for b in series],
                         [math.sqrt(8.5), 0.0, math.sqrt(34.0)])
        self.assertEqual([b["harmonic_ms"] for b in series],
                         [1.6, 0.0, 3.2])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn("rms (ms) |", text)
        self.assertTrue(
            [line for line in text.splitlines()
             if line.startswith("| Second")][0]
            .endswith("Client 0 harmonic (ms) | rms (ms) | Client 0 rms (ms) | trimean (ms) | Client 0 trimean (ms) | midhinge (ms) | Client 0 midhinge (ms) | midrange (ms) | Client 0 midrange (ms) |"))
        zero = BenchmarkResult(
            name="zero", ops=2, elapsed_s=0.5, errors=0,
            latencies_ns=[0, 4_000_000], times_s=[0.1, 0.2],
            error_times_s=[])
        parsed = json.loads(render_json([zero], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["rms_ms"] for b in series],
                         [math.sqrt(8.0)])
        # Error-only seconds past the last successful op
        # (and an all-failure run) read rms 0.0/0.000.
        dead = BenchmarkResult(
            name="dead", ops=2, elapsed_s=2.5, errors=2,
            error_times_s=[0.3, 2.2],
        )
        parsed = json.loads(render_json([dead], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["rms_ms"] for b in series],
                         [0.0, 0.0, 0.0])
        # A bucket built before rms was kept cannot
        # derive it where max differs from min (null/n/a,
        # not a fabricated 0); where max equals min every
        # sample is that value, so the root mean square
        # is exactly it.
        legacy_buckets = [
            {"second": 0, "ops": 2, "mean_ms": 2.5,
             "max_ms": 4.0, "p99_ms": 4.0, "p95_ms": 4.0,
             "p50_ms": 1.0, "min_ms": 1.0, "spread_ms": 3.0,
             "stddev_ms": 1.5, "p90_ms": 4.0,
             "p75_ms": 4.0, "p25_ms": 1.0, "p10_ms": 1.0,
             "p5_ms": 1.0, "p1_ms": 1.0, "p99_9_ms": 4.0,
             "p99_99_ms": 4.0, "p99_999_ms": 4.0,
             "iqr_ms": 3.0, "mad_ms": 1.5,
             "geomean_ms": 2.0, "harmonic_ms": 1.6},
            {"second": 1, "ops": 1, "mean_ms": 4.0,
             "max_ms": 4.0, "p99_ms": 4.0, "p95_ms": 4.0,
             "p50_ms": 4.0, "min_ms": 4.0},
        ]
        legacy_cls = type(
            "LegacyResult", (BenchmarkResult,),
            {"time_series": property(
                lambda self: [dict(b) for b in legacy_buckets])})
        legacy = legacy_cls(
            name="legacy", ops=3, elapsed_s=1.5, errors=0,
            latencies_ns=[1_000_000, 4_000_000, 4_000_000],
            times_s=[0.1, 0.2, 1.1],
            error_times_s=[])
        parsed = json.loads(render_json([legacy], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["rms_ms"] for b in series],
                         [None, 4.0])
        rows = list(csv.DictReader(
            io.StringIO(render_csv([legacy]))))
        self.assertEqual([r["rms_ms"] for r in rows],
                         ["n/a", "4.000"])
        text = render_markdown([legacy], _workload(), "kvbench")
        self.assertIn("n/a |", text)

    def test_csv_rms_per_second(self):
        # The final rms_ms column is appended after the
        # per-client harmonic columns, so existing
        # positions do not move: second 0 (1 ms and 4 ms)
        # reads 2.915, the stall second 0.000, and
        # second 2 (2 ms and 8 ms) 5.831, each above that
        # second's arithmetic, geometric and harmonic
        # means.
        latencies = [1_000_000, 4_000_000,
                     2_000_000, 8_000_000]
        result = BenchmarkResult(
            name="cinder", ops=4, elapsed_s=2.5, errors=0,
            latencies_ns=latencies,
            times_s=[0.1, 0.2, 2.1, 2.2],
            times_by_client={0: [0.1, 0.2, 2.1, 2.2]},
            latencies_by_client={0: latencies},
            error_times_s=[],
            error_times_by_client={0: []},
        )
        text = render_csv([result])
        header = text.splitlines()[0]
        self.assertTrue(header.endswith(
            "client_0_harmonic_ms,rms_ms,client_0_rms_ms,trimean_ms,client_0_trimean_ms,midhinge_ms,client_0_midhinge_ms,midrange_ms,client_0_midrange_ms"), header)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual([r["rms_ms"] for r in rows],
                         ["2.915", "0.000", "5.831"])
        self.assertEqual([r["harmonic_ms"] for r in rows],
                         ["1.600", "0.000", "3.200"])
        dead = BenchmarkResult(
            name="dead", ops=2, elapsed_s=1.5, errors=2,
            error_times_s=[0.3, 1.4],
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([dead]))))
        self.assertEqual([r["rms_ms"] for r in rows],
                         ["0.000", "0.000"])

    def test_time_series_per_op_rms_in_reports(self):
        # Per-op per-second RMS splits each second's
        # slowest-weighted centre by op in JSON and
        # Markdown alike: second 0 SETs are 1 ms and 4 ms
        # (rms sqrt(8.5) = 2.915, above the 2.500 mean)
        # while GETs are 2 ms and 8 ms (rms sqrt(34) =
        # 5.831), neither in the stall second 1 (n/a, not
        # 0.000), only SET (4 ms, rms 4.000) in second 2.
        # The per-op rms columns follow the overall rms
        # column. A result built before per-op completion
        # times were kept reads null/n/a, and a zero sample
        # contributes nothing to that op's sum of squares.
        result = BenchmarkResult(
            name="cinder", ops=5, elapsed_s=2.5, errors=0,
            latencies_ns=[1_000_000, 4_000_000, 2_000_000,
                          8_000_000, 4_000_000],
            times_s=[0.1, 0.2, 0.5, 0.6, 2.3],
            times_by_op={"SET": [0.1, 0.2, 2.3],
                         "GET": [0.5, 0.6]},
            latencies_by_op={
                "SET": [1_000_000, 4_000_000, 4_000_000],
                "GET": [2_000_000, 8_000_000]},
            error_times_s=[],
            error_times_by_op={"SET": [], "GET": []},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(
            [b["rms_ms_by_op"] for b in series],
            [{"SET": math.sqrt(8.5), "GET": math.sqrt(34.0)},
             {"SET": None, "GET": None},
             {"SET": 4.0, "GET": None}])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn(
            "rms (ms) | SET rms (ms) | GET rms (ms) |", text)
        self.assertTrue(
            [line for line in text.splitlines()
             if line.startswith("| Second")][0]
            .endswith("rms (ms) | SET rms (ms) | "
                      "GET rms (ms) | trimean (ms) | SET trimean (ms) | "
                      "GET trimean (ms) | midhinge (ms) | SET midhinge (ms) | GET midhinge (ms) | midrange (ms) | SET midrange (ms) | GET midrange (ms) |"))
        zero = BenchmarkResult(
            name="zero", ops=2, elapsed_s=0.5, errors=0,
            latencies_ns=[0, 4_000_000], times_s=[0.1, 0.2],
            times_by_op={"SET": [0.1, 0.2]},
            latencies_by_op={"SET": [0, 4_000_000]},
            error_times_s=[],
            error_times_by_op={"SET": []},
        )
        parsed = json.loads(render_json([zero], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["rms_ms_by_op"] for b in series],
                         [{"SET": math.sqrt(8.0)}])
        legacy = BenchmarkResult(
            name="legacy", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
        )
        parsed = json.loads(render_json([legacy], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["rms_ms_by_op"] for b in series],
                         [None])

    def test_csv_per_op_rms_per_second(self):
        # The set_rms_ms/get_rms_ms columns are appended
        # after the overall rms_ms column, so existing
        # positions do not move; an op that completed
        # nothing that second reads n/a, as does a result
        # built before per-op completion times were kept.
        result = BenchmarkResult(
            name="cinder", ops=5, elapsed_s=2.5, errors=0,
            latencies_ns=[1_000_000, 4_000_000, 2_000_000,
                          8_000_000, 4_000_000],
            times_s=[0.1, 0.2, 0.5, 0.6, 2.3],
            times_by_op={"SET": [0.1, 0.2, 2.3],
                         "GET": [0.5, 0.6]},
            latencies_by_op={
                "SET": [1_000_000, 4_000_000, 4_000_000],
                "GET": [2_000_000, 8_000_000]},
            error_times_s=[],
            error_times_by_op={"SET": [], "GET": []},
        )
        text = render_csv([result])
        header = text.splitlines()[0]
        self.assertTrue(header.endswith(
            "rms_ms,set_rms_ms,get_rms_ms,trimean_ms,set_trimean_ms,get_trimean_ms,midhinge_ms,set_midhinge_ms,get_midhinge_ms,midrange_ms,set_midrange_ms,get_midrange_ms"), header)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual([r["set_rms_ms"] for r in rows],
                         ["2.915", "n/a", "4.000"])
        self.assertEqual([r["get_rms_ms"] for r in rows],
                         ["5.831", "n/a", "n/a"])
        legacy = BenchmarkResult(
            name="legacy", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
            error_times_by_op={"SET": []},
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([legacy]))))
        self.assertEqual([r["set_rms_ms"] for r in rows],
                         ["n/a"])

    def test_time_series_per_client_rms_in_reports(self):
        # Per-client per-second RMS splits each second's
        # slowest-weighted centre by client in JSON and
        # Markdown alike: second 0 client 0 is 1 ms and
        # 4 ms (rms sqrt(8.5) = 2.915, above the 2.500
        # mean) while client 1 is 2 ms and 8 ms (rms
        # sqrt(34) = 5.831), neither in the stall second
        # 1 (n/a, not 0.000), only client 0 (4 ms, rms
        # 4.000) in second 2. The per-client rms columns
        # follow the per-op rms columns. A result built
        # before per-client completion times were kept
        # reads null/n/a, and a zero sample contributes
        # nothing to that client's sum of squares.
        result = BenchmarkResult(
            name="cinder", ops=5, elapsed_s=2.5, errors=0,
            latencies_ns=[1_000_000, 4_000_000, 2_000_000,
                          8_000_000, 4_000_000],
            times_s=[0.1, 0.2, 0.5, 0.6, 2.3],
            times_by_client={0: [0.1, 0.2, 2.3],
                             1: [0.5, 0.6]},
            latencies_by_client={
                0: [1_000_000, 4_000_000, 4_000_000],
                1: [2_000_000, 8_000_000]},
            error_times_s=[],
            error_times_by_client={0: [], 1: []},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(
            [b["rms_ms_by_client"] for b in series],
            [{"0": math.sqrt(8.5), "1": math.sqrt(34.0)},
             {"0": None, "1": None},
             {"0": 4.0, "1": None}])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn(
            "rms (ms) | Client 0 rms (ms) | "
            "Client 1 rms (ms) |", text)
        self.assertTrue(
            [line for line in text.splitlines()
             if line.startswith("| Second")][0]
            .endswith("rms (ms) | Client 0 rms (ms) | "
                      "Client 1 rms (ms) | trimean (ms) | Client 0 trimean (ms) | Client 1 trimean (ms) | midhinge (ms) | Client 0 midhinge (ms) | Client 1 midhinge (ms) | midrange (ms) | Client 0 midrange (ms) | Client 1 midrange (ms) |"))
        zero = BenchmarkResult(
            name="zero", ops=2, elapsed_s=0.5, errors=0,
            latencies_ns=[0, 4_000_000], times_s=[0.1, 0.2],
            times_by_client={0: [0.1, 0.2]},
            latencies_by_client={0: [0, 4_000_000]},
            error_times_s=[],
            error_times_by_client={0: []},
        )
        parsed = json.loads(render_json([zero], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(
            [b["rms_ms_by_client"] for b in series],
            [{"0": math.sqrt(8.0)}])
        legacy = BenchmarkResult(
            name="legacy", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
        )
        parsed = json.loads(render_json([legacy], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(
            [b["rms_ms_by_client"] for b in series],
            [None])

    def test_csv_per_client_rms_per_second(self):
        # The client_0_rms_ms/client_1_rms_ms columns are
        # appended after the per-op rms columns, so
        # existing positions do not move; a client that
        # completed nothing that second reads n/a, as
        # does a result built before per-client
        # completion times were kept.
        result = BenchmarkResult(
            name="cinder", ops=5, elapsed_s=2.5, errors=0,
            latencies_ns=[1_000_000, 4_000_000, 2_000_000,
                          8_000_000, 4_000_000],
            times_s=[0.1, 0.2, 0.5, 0.6, 2.3],
            times_by_client={0: [0.1, 0.2, 2.3],
                             1: [0.5, 0.6]},
            latencies_by_client={
                0: [1_000_000, 4_000_000, 4_000_000],
                1: [2_000_000, 8_000_000]},
            error_times_s=[],
            error_times_by_client={0: [], 1: []},
        )
        text = render_csv([result])
        header = text.splitlines()[0]
        self.assertTrue(header.endswith(
            "rms_ms,client_0_rms_ms,client_1_rms_ms,trimean_ms,client_0_trimean_ms,client_1_trimean_ms,midhinge_ms,client_0_midhinge_ms,client_1_midhinge_ms,midrange_ms,client_0_midrange_ms,client_1_midrange_ms"),
            header)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual([r["client_0_rms_ms"] for r in rows],
                         ["2.915", "n/a", "4.000"])
        self.assertEqual([r["client_1_rms_ms"] for r in rows],
                         ["5.831", "n/a", "n/a"])
        legacy = BenchmarkResult(
            name="legacy", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
            error_times_by_client={0: []},
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([legacy]))))
        self.assertEqual(
            [r["client_0_rms_ms"] for r in rows], ["n/a"])

    def test_time_series_trimean_in_reports(self):
        # Overall per-second trimean latency
        # ((p25 + 2*p50 + p75) / 4 over the nearest-rank
        # quartiles) in JSON and Markdown alike: second
        # 0 is 1, 2, 3 ms and a 100 ms outlier (quartiles
        # 1, 2, 3, trimean 2.000, far below the 26.500
        # mean), the stall second 1 reads 0.0/0.000 like
        # mean/max, and second 2 is 2, 4, 6, 8 ms
        # (quartiles 2, 4, 6, trimean 4.000). The final
        # trimean column is appended after the per-client
        # rms columns.
        latencies = [1_000_000, 2_000_000, 3_000_000,
                     100_000_000, 2_000_000, 4_000_000,
                     6_000_000, 8_000_000]
        result = BenchmarkResult(
            name="cinder", ops=8, elapsed_s=2.5, errors=0,
            latencies_ns=latencies,
            times_s=[0.1, 0.2, 0.3, 0.4,
                     2.1, 2.2, 2.3, 2.4],
            times_by_client={0: [0.1, 0.2, 0.3, 0.4,
                                 2.1, 2.2, 2.3, 2.4]},
            latencies_by_client={0: latencies},
            error_times_s=[],
            error_times_by_client={0: []},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["trimean_ms"] for b in series],
                         [2.0, 0.0, 4.0])
        self.assertLess(series[0]["trimean_ms"],
                        series[0]["mean_ms"])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn("trimean (ms) |", text)
        self.assertTrue(
            [line for line in text.splitlines()
             if line.startswith("| Second")][0]
            .endswith("Client 0 rms (ms) | trimean (ms) | Client 0 trimean (ms) | midhinge (ms) | Client 0 midhinge (ms) | midrange (ms) | Client 0 midrange (ms) |"))
        # Error-only seconds past the last successful op
        # (and an all-failure run) read trimean 0.0/0.000.
        dead = BenchmarkResult(
            name="dead", ops=2, elapsed_s=2.5, errors=2,
            error_times_s=[0.3, 2.2],
        )
        parsed = json.loads(render_json([dead], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["trimean_ms"] for b in series],
                         [0.0, 0.0, 0.0])
        # A bucket built before trimean was kept derives
        # it from its p25, p50 and p75 where all three
        # were kept; where a quartile cannot be derived
        # (built before p25/p75 were kept, max differing
        # from min) it reads null/n/a, not a fabricated
        # 0; where max equals min every sample is that
        # value, so the trimean is exactly it.
        legacy_buckets = [
            {"second": 0, "ops": 4, "mean_ms": 26.5,
             "max_ms": 100.0, "p99_ms": 100.0,
             "p95_ms": 100.0, "p50_ms": 2.0,
             "min_ms": 1.0, "spread_ms": 99.0,
             "stddev_ms": 42.5, "p90_ms": 100.0,
             "p75_ms": 3.0, "p25_ms": 1.0, "p10_ms": 1.0,
             "p5_ms": 1.0, "p1_ms": 1.0,
             "p99_9_ms": 100.0, "p99_99_ms": 100.0,
             "p99_999_ms": 100.0, "iqr_ms": 2.0,
             "mad_ms": 1.0, "geomean_ms": 4.95,
             "harmonic_ms": 1.78, "rms_ms": 50.07},
            {"second": 1, "ops": 2, "mean_ms": 2.5,
             "max_ms": 4.0, "p99_ms": 4.0, "p95_ms": 4.0,
             "p50_ms": 1.0, "min_ms": 1.0},
            {"second": 2, "ops": 1, "mean_ms": 4.0,
             "max_ms": 4.0, "p99_ms": 4.0, "p95_ms": 4.0,
             "p50_ms": 4.0, "min_ms": 4.0},
        ]
        legacy_cls = type(
            "LegacyResult", (BenchmarkResult,),
            {"time_series": property(
                lambda self: [dict(b) for b in legacy_buckets])})
        legacy = legacy_cls(
            name="legacy", ops=7, elapsed_s=2.5, errors=0,
            latencies_ns=[1_000_000, 2_000_000, 3_000_000,
                          100_000_000, 1_000_000,
                          4_000_000, 4_000_000],
            times_s=[0.1, 0.2, 0.3, 0.4, 1.1, 1.2, 2.1],
            error_times_s=[])
        parsed = json.loads(render_json([legacy], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["trimean_ms"] for b in series],
                         [2.0, None, 4.0])
        rows = list(csv.DictReader(
            io.StringIO(render_csv([legacy]))))
        self.assertEqual([r["trimean_ms"] for r in rows],
                         ["2.000", "n/a", "4.000"])
        text = render_markdown([legacy], _workload(), "kvbench")
        self.assertIn("n/a |", text)

    def test_csv_trimean_per_second(self):
        # The final trimean_ms column is appended after
        # the per-client rms columns, so existing
        # positions do not move: second 0 (1, 2, 3 ms and
        # a 100 ms outlier) reads 2.000, the stall second
        # 0.000, and second 2 (2, 4, 6, 8 ms) 4.000.
        latencies = [1_000_000, 2_000_000, 3_000_000,
                     100_000_000, 2_000_000, 4_000_000,
                     6_000_000, 8_000_000]
        result = BenchmarkResult(
            name="cinder", ops=8, elapsed_s=2.5, errors=0,
            latencies_ns=latencies,
            times_s=[0.1, 0.2, 0.3, 0.4,
                     2.1, 2.2, 2.3, 2.4],
            times_by_client={0: [0.1, 0.2, 0.3, 0.4,
                                 2.1, 2.2, 2.3, 2.4]},
            latencies_by_client={0: latencies},
            error_times_s=[],
            error_times_by_client={0: []},
        )
        text = render_csv([result])
        header = text.splitlines()[0]
        self.assertTrue(header.endswith(
            "rms_ms,client_0_rms_ms,trimean_ms,client_0_trimean_ms,midhinge_ms,client_0_midhinge_ms,midrange_ms,client_0_midrange_ms"), header)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual([r["trimean_ms"] for r in rows],
                         ["2.000", "0.000", "4.000"])
        self.assertEqual([r["mean_ms"] for r in rows],
                         ["26.500", "0.000", "5.000"])
        dead = BenchmarkResult(
            name="dead", ops=2, elapsed_s=1.5, errors=2,
            error_times_s=[0.3, 1.4],
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([dead]))))
        self.assertEqual([r["trimean_ms"] for r in rows],
                         ["0.000", "0.000"])

    def test_time_series_midhinge_in_reports(self):
        # Overall per-second midhinge latency
        # ((p25 + p75) / 2 over the nearest-rank
        # quartiles) in JSON and Markdown alike: second
        # 0 is 1, 2, 3 ms and a 100 ms outlier
        # (quartiles 1 and 3, midhinge 2.000, far below
        # the 26.500 mean), the stall second 1 reads
        # 0.0/0.000 like mean/max, and second 2 is
        # 2, 4, 6, 8 ms (quartiles 2 and 6, midhinge
        # 4.000). The midhinge column is appended
        # after the per-client trimean columns.
        latencies = [1_000_000, 2_000_000, 3_000_000,
                     100_000_000, 2_000_000, 4_000_000,
                     6_000_000, 8_000_000]
        result = BenchmarkResult(
            name="cinder", ops=8, elapsed_s=2.5, errors=0,
            latencies_ns=latencies,
            times_s=[0.1, 0.2, 0.3, 0.4,
                     2.1, 2.2, 2.3, 2.4],
            times_by_client={0: [0.1, 0.2, 0.3, 0.4,
                                 2.1, 2.2, 2.3, 2.4]},
            latencies_by_client={0: latencies},
            error_times_s=[],
            error_times_by_client={0: []},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["midhinge_ms"] for b in series],
                         [2.0, 0.0, 4.0])
        self.assertLess(series[0]["midhinge_ms"],
                        series[0]["mean_ms"])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn("midhinge (ms) |", text)
        self.assertTrue(
            [line for line in text.splitlines()
             if line.startswith("| Second")][0]
            .endswith("Client 0 trimean (ms) | "
                      "midhinge (ms) | Client 0 midhinge (ms) | midrange (ms) | Client 0 midrange (ms) |"))
        # Error-only seconds past the last successful op
        # (and an all-failure run) read midhinge
        # 0.0/0.000.
        dead = BenchmarkResult(
            name="dead", ops=2, elapsed_s=2.5, errors=2,
            error_times_s=[0.3, 2.2],
        )
        parsed = json.loads(render_json([dead], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["midhinge_ms"] for b in series],
                         [0.0, 0.0, 0.0])
        # A bucket built before midhinge was kept
        # derives it from its p25 and p75 where both
        # were kept; where a quartile cannot be derived
        # (built before p25/p75 were kept, max differing
        # from min) it reads null/n/a, not a fabricated
        # 0; where max equals min every sample is that
        # value, so the midhinge is exactly it.
        legacy_buckets = [
            {"second": 0, "ops": 4, "mean_ms": 26.5,
             "max_ms": 100.0, "p99_ms": 100.0,
             "p95_ms": 100.0, "p50_ms": 2.0,
             "min_ms": 1.0, "spread_ms": 99.0,
             "stddev_ms": 42.5, "p90_ms": 100.0,
             "p75_ms": 3.0, "p25_ms": 1.0, "p10_ms": 1.0,
             "p5_ms": 1.0, "p1_ms": 1.0,
             "p99_9_ms": 100.0, "p99_99_ms": 100.0,
             "p99_999_ms": 100.0, "iqr_ms": 2.0,
             "mad_ms": 1.0, "geomean_ms": 4.95,
             "harmonic_ms": 1.78, "rms_ms": 50.07,
             "trimean_ms": 2.0},
            {"second": 1, "ops": 2, "mean_ms": 2.5,
             "max_ms": 4.0, "p99_ms": 4.0, "p95_ms": 4.0,
             "p50_ms": 1.0, "min_ms": 1.0},
            {"second": 2, "ops": 1, "mean_ms": 4.0,
             "max_ms": 4.0, "p99_ms": 4.0, "p95_ms": 4.0,
             "p50_ms": 4.0, "min_ms": 4.0},
        ]
        legacy_cls = type(
            "LegacyResult", (BenchmarkResult,),
            {"time_series": property(
                lambda self: [dict(b) for b in legacy_buckets])})
        legacy = legacy_cls(
            name="legacy", ops=7, elapsed_s=2.5, errors=0,
            latencies_ns=[1_000_000, 2_000_000, 3_000_000,
                          100_000_000, 1_000_000,
                          4_000_000, 4_000_000],
            times_s=[0.1, 0.2, 0.3, 0.4, 1.1, 1.2, 2.1],
            error_times_s=[])
        parsed = json.loads(render_json([legacy], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["midhinge_ms"] for b in series],
                         [2.0, None, 4.0])
        rows = list(csv.DictReader(
            io.StringIO(render_csv([legacy]))))
        self.assertEqual([r["midhinge_ms"] for r in rows],
                         ["2.000", "n/a", "4.000"])
        text = render_markdown([legacy], _workload(), "kvbench")
        self.assertIn("n/a |", text)

    def test_csv_midhinge_per_second(self):
        # The midhinge_ms column is appended after
        # the per-client trimean columns, so existing
        # positions do not move: second 0 (1, 2, 3 ms
        # and a 100 ms outlier) reads 2.000, the stall
        # second 0.000, and second 2 (2, 4, 6, 8 ms)
        # 4.000.
        latencies = [1_000_000, 2_000_000, 3_000_000,
                     100_000_000, 2_000_000, 4_000_000,
                     6_000_000, 8_000_000]
        result = BenchmarkResult(
            name="cinder", ops=8, elapsed_s=2.5, errors=0,
            latencies_ns=latencies,
            times_s=[0.1, 0.2, 0.3, 0.4,
                     2.1, 2.2, 2.3, 2.4],
            times_by_client={0: [0.1, 0.2, 0.3, 0.4,
                                 2.1, 2.2, 2.3, 2.4]},
            latencies_by_client={0: latencies},
            error_times_s=[],
            error_times_by_client={0: []},
        )
        text = render_csv([result])
        header = text.splitlines()[0]
        self.assertTrue(header.endswith(
            "trimean_ms,client_0_trimean_ms,midhinge_ms,client_0_midhinge_ms,midrange_ms,client_0_midrange_ms"),
            header)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual([r["midhinge_ms"] for r in rows],
                         ["2.000", "0.000", "4.000"])
        self.assertEqual([r["mean_ms"] for r in rows],
                         ["26.500", "0.000", "5.000"])
        dead = BenchmarkResult(
            name="dead", ops=2, elapsed_s=1.5, errors=2,
            error_times_s=[0.3, 1.4],
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([dead]))))
        self.assertEqual([r["midhinge_ms"] for r in rows],
                         ["0.000", "0.000"])

    def test_time_series_per_op_trimean_in_reports(self):
        # Per-op per-second trimean splits each second's
        # robust centre by op in JSON and Markdown alike:
        # second 0 SETs are 1, 2, 3 ms and a 100 ms
        # outlier (trimean 2.000, far below the 26.500
        # mean) while GETs are 2, 4, 6, 8 ms (trimean
        # 4.000), neither in the stall second 1 (n/a, not
        # 0.000), only SET (4 ms, trimean 4.000) in
        # second 2. The per-op trimean columns follow the
        # overall trimean column. A result built before
        # per-op completion times were kept reads
        # null/n/a, and a zero sample is a real quartile
        # sample ([0, 4 ms] trimean 1.000).
        result = BenchmarkResult(
            name="cinder", ops=9, elapsed_s=2.5, errors=0,
            latencies_ns=[1_000_000, 2_000_000, 3_000_000,
                          100_000_000, 2_000_000, 4_000_000,
                          6_000_000, 8_000_000, 4_000_000],
            times_s=[0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7,
                     0.8, 2.3],
            times_by_op={"SET": [0.1, 0.2, 0.3, 0.4, 2.3],
                         "GET": [0.5, 0.6, 0.7, 0.8]},
            latencies_by_op={
                "SET": [1_000_000, 2_000_000, 3_000_000,
                        100_000_000, 4_000_000],
                "GET": [2_000_000, 4_000_000, 6_000_000,
                        8_000_000]},
            error_times_s=[],
            error_times_by_op={"SET": [], "GET": []},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(
            [b["trimean_ms_by_op"] for b in series],
            [{"SET": 2.0, "GET": 4.0},
             {"SET": None, "GET": None},
             {"SET": 4.0, "GET": None}])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn(
            "trimean (ms) | SET trimean (ms) | "
            "GET trimean (ms) |", text)
        self.assertTrue(
            [line for line in text.splitlines()
             if line.startswith("| Second")][0]
            .endswith("trimean (ms) | SET trimean (ms) | "
                      "GET trimean (ms) | midhinge (ms) | SET midhinge (ms) | GET midhinge (ms) | midrange (ms) | SET midrange (ms) | GET midrange (ms) |"))
        zero = BenchmarkResult(
            name="zero", ops=2, elapsed_s=0.5, errors=0,
            latencies_ns=[0, 4_000_000], times_s=[0.1, 0.2],
            times_by_op={"SET": [0.1, 0.2]},
            latencies_by_op={"SET": [0, 4_000_000]},
            error_times_s=[],
            error_times_by_op={"SET": []},
        )
        parsed = json.loads(render_json([zero], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(
            [b["trimean_ms_by_op"] for b in series],
            [{"SET": 1.0}])
        legacy = BenchmarkResult(
            name="legacy", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
        )
        parsed = json.loads(render_json([legacy], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(
            [b["trimean_ms_by_op"] for b in series], [None])

    def test_csv_per_op_trimean_per_second(self):
        # The set_trimean_ms/get_trimean_ms columns are
        # appended after the overall trimean_ms column,
        # so existing positions do not move; an op that
        # completed nothing that second reads n/a, as
        # does a result built before per-op completion
        # times were kept.
        result = BenchmarkResult(
            name="cinder", ops=9, elapsed_s=2.5, errors=0,
            latencies_ns=[1_000_000, 2_000_000, 3_000_000,
                          100_000_000, 2_000_000, 4_000_000,
                          6_000_000, 8_000_000, 4_000_000],
            times_s=[0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7,
                     0.8, 2.3],
            times_by_op={"SET": [0.1, 0.2, 0.3, 0.4, 2.3],
                         "GET": [0.5, 0.6, 0.7, 0.8]},
            latencies_by_op={
                "SET": [1_000_000, 2_000_000, 3_000_000,
                        100_000_000, 4_000_000],
                "GET": [2_000_000, 4_000_000, 6_000_000,
                        8_000_000]},
            error_times_s=[],
            error_times_by_op={"SET": [], "GET": []},
        )
        text = render_csv([result])
        header = text.splitlines()[0]
        self.assertTrue(header.endswith(
            "trimean_ms,set_trimean_ms,get_trimean_ms,midhinge_ms,set_midhinge_ms,get_midhinge_ms,midrange_ms,set_midrange_ms,get_midrange_ms"),
            header)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual([r["set_trimean_ms"] for r in rows],
                         ["2.000", "n/a", "4.000"])
        self.assertEqual([r["get_trimean_ms"] for r in rows],
                         ["4.000", "n/a", "n/a"])
        legacy = BenchmarkResult(
            name="legacy", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
            error_times_by_op={"SET": []},
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([legacy]))))
        self.assertEqual([r["set_trimean_ms"] for r in rows],
                         ["n/a"])


    def test_time_series_per_op_midhinge_in_reports(self):
        # Per-op per-second midhinge splits each second's
        # robust centre by op in JSON and Markdown alike:
        # second 0 SETs are 1, 2, 3 ms and a 100 ms
        # outlier (midhinge 2.000, far below the 26.500
        # mean) while GETs are 2, 4, 6, 8 ms (midhinge
        # 4.000), neither in the stall second 1 (n/a, not
        # 0.000), only SET (4 ms, midhinge 4.000) in
        # second 2. The per-op midhinge columns follow
        # the overall midhinge column. A result built
        # before per-op completion times were kept reads
        # null/n/a, and a zero sample is a real quartile
        # sample ([0, 4 ms] midhinge 2.000).
        result = BenchmarkResult(
            name="cinder", ops=9, elapsed_s=2.5, errors=0,
            latencies_ns=[1_000_000, 2_000_000, 3_000_000,
                          100_000_000, 2_000_000, 4_000_000,
                          6_000_000, 8_000_000, 4_000_000],
            times_s=[0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7,
                     0.8, 2.3],
            times_by_op={"SET": [0.1, 0.2, 0.3, 0.4, 2.3],
                         "GET": [0.5, 0.6, 0.7, 0.8]},
            latencies_by_op={
                "SET": [1_000_000, 2_000_000, 3_000_000,
                        100_000_000, 4_000_000],
                "GET": [2_000_000, 4_000_000, 6_000_000,
                        8_000_000]},
            error_times_s=[],
            error_times_by_op={"SET": [], "GET": []},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(
            [b["midhinge_ms_by_op"] for b in series],
            [{"SET": 2.0, "GET": 4.0},
             {"SET": None, "GET": None},
             {"SET": 4.0, "GET": None}])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn(
            "midhinge (ms) | SET midhinge (ms) | "
            "GET midhinge (ms) |", text)
        self.assertTrue(
            [line for line in text.splitlines()
             if line.startswith("| Second")][0]
            .endswith("midhinge (ms) | SET midhinge (ms) | "
                      "GET midhinge (ms) | midrange (ms) | SET midrange (ms) | GET midrange (ms) |"))
        zero = BenchmarkResult(
            name="zero", ops=2, elapsed_s=0.5, errors=0,
            latencies_ns=[0, 4_000_000], times_s=[0.1, 0.2],
            times_by_op={"SET": [0.1, 0.2]},
            latencies_by_op={"SET": [0, 4_000_000]},
            error_times_s=[],
            error_times_by_op={"SET": []},
        )
        parsed = json.loads(render_json([zero], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(
            [b["midhinge_ms_by_op"] for b in series],
            [{"SET": 2.0}])
        legacy = BenchmarkResult(
            name="legacy", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
        )
        parsed = json.loads(render_json([legacy], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(
            [b["midhinge_ms_by_op"] for b in series], [None])

    def test_csv_per_op_midhinge_per_second(self):
        # The set_midhinge_ms/get_midhinge_ms columns are
        # appended after the overall midhinge_ms column,
        # so existing positions do not move; an op that
        # completed nothing that second reads n/a, as
        # does a result built before per-op completion
        # times were kept.
        result = BenchmarkResult(
            name="cinder", ops=9, elapsed_s=2.5, errors=0,
            latencies_ns=[1_000_000, 2_000_000, 3_000_000,
                          100_000_000, 2_000_000, 4_000_000,
                          6_000_000, 8_000_000, 4_000_000],
            times_s=[0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7,
                     0.8, 2.3],
            times_by_op={"SET": [0.1, 0.2, 0.3, 0.4, 2.3],
                         "GET": [0.5, 0.6, 0.7, 0.8]},
            latencies_by_op={
                "SET": [1_000_000, 2_000_000, 3_000_000,
                        100_000_000, 4_000_000],
                "GET": [2_000_000, 4_000_000, 6_000_000,
                        8_000_000]},
            error_times_s=[],
            error_times_by_op={"SET": [], "GET": []},
        )
        text = render_csv([result])
        header = text.splitlines()[0]
        self.assertTrue(header.endswith(
            "midhinge_ms,set_midhinge_ms,get_midhinge_ms,midrange_ms,set_midrange_ms,get_midrange_ms"),
            header)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual([r["set_midhinge_ms"] for r in rows],
                         ["2.000", "n/a", "4.000"])
        self.assertEqual([r["get_midhinge_ms"] for r in rows],
                         ["4.000", "n/a", "n/a"])
        legacy = BenchmarkResult(
            name="legacy", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
            error_times_by_op={"SET": []},
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([legacy]))))
        self.assertEqual([r["set_midhinge_ms"] for r in rows],
                         ["n/a"])

    def test_time_series_per_client_trimean_in_reports(self):
        # Per-client per-second trimean splits each
        # second's robust centre by client in JSON and
        # Markdown alike: second 0 client 0 is 1, 2, 3 ms
        # and a 100 ms outlier (trimean 2.000, far below
        # the 26.500 mean) while client 1 is 2, 4, 6, 8
        # ms (trimean 4.000), neither in the stall second
        # 1 (n/a, not 0.000), only client 0 (4 ms,
        # trimean 4.000) in second 2. The per-client
        # trimean columns follow the per-op trimean
        # columns. A result built before per-client
        # completion times were kept reads null/n/a, and
        # a zero sample is a real quartile sample
        # ([0, 4 ms] trimean 1.000).
        result = BenchmarkResult(
            name="cinder", ops=9, elapsed_s=2.5, errors=0,
            latencies_ns=[1_000_000, 2_000_000, 3_000_000,
                          100_000_000, 2_000_000, 4_000_000,
                          6_000_000, 8_000_000, 4_000_000],
            times_s=[0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7,
                     0.8, 2.3],
            times_by_client={0: [0.1, 0.2, 0.3, 0.4, 2.3],
                             1: [0.5, 0.6, 0.7, 0.8]},
            latencies_by_client={
                0: [1_000_000, 2_000_000, 3_000_000,
                    100_000_000, 4_000_000],
                1: [2_000_000, 4_000_000, 6_000_000,
                    8_000_000]},
            error_times_s=[],
            error_times_by_client={0: [], 1: []},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(
            [b["trimean_ms_by_client"] for b in series],
            [{"0": 2.0, "1": 4.0},
             {"0": None, "1": None},
             {"0": 4.0, "1": None}])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn(
            "trimean (ms) | Client 0 trimean (ms) | "
            "Client 1 trimean (ms) |", text)
        self.assertTrue(
            [line for line in text.splitlines()
             if line.startswith("| Second")][0]
            .endswith("trimean (ms) | Client 0 trimean (ms) | "
                      "Client 1 trimean (ms) | midhinge (ms) | Client 0 midhinge (ms) | Client 1 midhinge (ms) | midrange (ms) | Client 0 midrange (ms) | Client 1 midrange (ms) |"))
        zero = BenchmarkResult(
            name="zero", ops=2, elapsed_s=0.5, errors=0,
            latencies_ns=[0, 4_000_000], times_s=[0.1, 0.2],
            times_by_client={0: [0.1, 0.2]},
            latencies_by_client={0: [0, 4_000_000]},
            error_times_s=[],
            error_times_by_client={0: []},
        )
        parsed = json.loads(render_json([zero], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(
            [b["trimean_ms_by_client"] for b in series],
            [{"0": 1.0}])
        legacy = BenchmarkResult(
            name="legacy", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
        )
        parsed = json.loads(render_json([legacy], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(
            [b["trimean_ms_by_client"] for b in series],
            [None])

    def test_csv_per_client_trimean_per_second(self):
        # The client_0_trimean_ms/client_1_trimean_ms
        # columns are appended after the per-op trimean
        # columns, so existing positions do not move; a
        # client that completed nothing that second reads
        # n/a, as does a result built before per-client
        # completion times were kept.
        result = BenchmarkResult(
            name="cinder", ops=9, elapsed_s=2.5, errors=0,
            latencies_ns=[1_000_000, 2_000_000, 3_000_000,
                          100_000_000, 2_000_000, 4_000_000,
                          6_000_000, 8_000_000, 4_000_000],
            times_s=[0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7,
                     0.8, 2.3],
            times_by_client={0: [0.1, 0.2, 0.3, 0.4, 2.3],
                             1: [0.5, 0.6, 0.7, 0.8]},
            latencies_by_client={
                0: [1_000_000, 2_000_000, 3_000_000,
                    100_000_000, 4_000_000],
                1: [2_000_000, 4_000_000, 6_000_000,
                    8_000_000]},
            error_times_s=[],
            error_times_by_client={0: [], 1: []},
        )
        text = render_csv([result])
        header = text.splitlines()[0]
        self.assertTrue(header.endswith(
            "trimean_ms,client_0_trimean_ms,"
            "client_1_trimean_ms,midhinge_ms,client_0_midhinge_ms,client_1_midhinge_ms,midrange_ms,client_0_midrange_ms,client_1_midrange_ms"),
            header)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual([r["client_0_trimean_ms"] for r in rows],
                         ["2.000", "n/a", "4.000"])
        self.assertEqual([r["client_1_trimean_ms"] for r in rows],
                         ["4.000", "n/a", "n/a"])
        legacy = BenchmarkResult(
            name="legacy", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
            error_times_by_client={0: []},
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([legacy]))))
        self.assertEqual(
            [r["client_0_trimean_ms"] for r in rows], ["n/a"])

    def test_time_series_per_client_midhinge_in_reports(self):
        # Per-client per-second midhinge splits each
        # second's robust centre by client in JSON and
        # Markdown alike: second 0 client 0 is 1, 2, 3 ms
        # and a 100 ms outlier (midhinge 2.000, far below
        # the 26.500 mean) while client 1 is 2, 4, 6, 8
        # ms (midhinge 4.000), neither in the stall second
        # 1 (n/a, not 0.000), only client 0 (4 ms,
        # midhinge 4.000) in second 2. The per-client
        # midhinge columns follow the per-op midhinge
        # columns. A result built before per-client
        # completion times were kept reads null/n/a, and
        # a zero sample is a real quartile sample
        # ([0, 4 ms] midhinge 2.000).
        result = BenchmarkResult(
            name="cinder", ops=9, elapsed_s=2.5, errors=0,
            latencies_ns=[1_000_000, 2_000_000, 3_000_000,
                          100_000_000, 2_000_000, 4_000_000,
                          6_000_000, 8_000_000, 4_000_000],
            times_s=[0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7,
                     0.8, 2.3],
            times_by_client={0: [0.1, 0.2, 0.3, 0.4, 2.3],
                             1: [0.5, 0.6, 0.7, 0.8]},
            latencies_by_client={
                0: [1_000_000, 2_000_000, 3_000_000,
                    100_000_000, 4_000_000],
                1: [2_000_000, 4_000_000, 6_000_000,
                    8_000_000]},
            error_times_s=[],
            error_times_by_client={0: [], 1: []},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(
            [b["midhinge_ms_by_client"] for b in series],
            [{"0": 2.0, "1": 4.0},
             {"0": None, "1": None},
             {"0": 4.0, "1": None}])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn(
            "midhinge (ms) | Client 0 midhinge (ms) | "
            "Client 1 midhinge (ms) |", text)
        self.assertTrue(
            [line for line in text.splitlines()
             if line.startswith("| Second")][0]
            .endswith("midhinge (ms) | Client 0 midhinge (ms) | "
                      "Client 1 midhinge (ms) | midrange (ms) | Client 0 midrange (ms) | Client 1 midrange (ms) |"))
        zero = BenchmarkResult(
            name="zero", ops=2, elapsed_s=0.5, errors=0,
            latencies_ns=[0, 4_000_000], times_s=[0.1, 0.2],
            times_by_client={0: [0.1, 0.2]},
            latencies_by_client={0: [0, 4_000_000]},
            error_times_s=[],
            error_times_by_client={0: []},
        )
        parsed = json.loads(render_json([zero], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(
            [b["midhinge_ms_by_client"] for b in series],
            [{"0": 2.0}])
        legacy = BenchmarkResult(
            name="legacy", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
        )
        parsed = json.loads(render_json([legacy], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(
            [b["midhinge_ms_by_client"] for b in series],
            [None])

    def test_csv_per_client_midhinge_per_second(self):
        # The client_0_midhinge_ms/client_1_midhinge_ms
        # columns are appended after the per-op midhinge
        # columns, so existing positions do not move; a
        # client that completed nothing that second reads
        # n/a, as does a result built before per-client
        # completion times were kept.
        result = BenchmarkResult(
            name="cinder", ops=9, elapsed_s=2.5, errors=0,
            latencies_ns=[1_000_000, 2_000_000, 3_000_000,
                          100_000_000, 2_000_000, 4_000_000,
                          6_000_000, 8_000_000, 4_000_000],
            times_s=[0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7,
                     0.8, 2.3],
            times_by_client={0: [0.1, 0.2, 0.3, 0.4, 2.3],
                             1: [0.5, 0.6, 0.7, 0.8]},
            latencies_by_client={
                0: [1_000_000, 2_000_000, 3_000_000,
                    100_000_000, 4_000_000],
                1: [2_000_000, 4_000_000, 6_000_000,
                    8_000_000]},
            error_times_s=[],
            error_times_by_client={0: [], 1: []},
        )
        text = render_csv([result])
        header = text.splitlines()[0]
        self.assertTrue(header.endswith(
            "midhinge_ms,client_0_midhinge_ms,"
            "client_1_midhinge_ms,midrange_ms,client_0_midrange_ms,client_1_midrange_ms"),
            header)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual(
            [r["client_0_midhinge_ms"] for r in rows],
            ["2.000", "n/a", "4.000"])
        self.assertEqual(
            [r["client_1_midhinge_ms"] for r in rows],
            ["4.000", "n/a", "n/a"])
        legacy = BenchmarkResult(
            name="legacy", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
            error_times_by_client={0: []},
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([legacy]))))
        self.assertEqual(
            [r["client_0_midhinge_ms"] for r in rows], ["n/a"])

    def test_time_series_midrange_in_reports(self):
        # Overall per-second midrange latency
        # ((min + max) / 2) in JSON and Markdown alike:
        # second 0 is 1, 2, 3 ms and a 100 ms outlier
        # (midrange 50.500, above the 26.500 mean and
        # far above the 2.000 midhinge), the stall
        # second 1 reads 0.0/0.000 like mean/max, and
        # second 2 is 2, 4, 6, 8 ms (midrange 5.000).
        # The midrange column is appended after the
        # per-client midhinge columns.
        latencies = [1_000_000, 2_000_000, 3_000_000,
                     100_000_000, 2_000_000, 4_000_000,
                     6_000_000, 8_000_000]
        result = BenchmarkResult(
            name="cinder", ops=8, elapsed_s=2.5, errors=0,
            latencies_ns=latencies,
            times_s=[0.1, 0.2, 0.3, 0.4,
                     2.1, 2.2, 2.3, 2.4],
            times_by_client={0: [0.1, 0.2, 0.3, 0.4,
                                 2.1, 2.2, 2.3, 2.4]},
            latencies_by_client={0: latencies},
            error_times_s=[],
            error_times_by_client={0: []},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["midrange_ms"] for b in series],
                         [50.5, 0.0, 5.0])
        self.assertGreater(series[0]["midrange_ms"],
                           series[0]["mean_ms"])
        self.assertGreater(series[0]["midrange_ms"],
                           series[0]["midhinge_ms"])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn("midrange (ms) |", text)
        self.assertTrue(
            [line for line in text.splitlines()
             if line.startswith("| Second")][0]
            .endswith("Client 0 midhinge (ms) | "
                      "midrange (ms) | Client 0 midrange (ms) |"))
        # Error-only seconds past the last successful op
        # (and an all-failure run) read midrange
        # 0.0/0.000.
        dead = BenchmarkResult(
            name="dead", ops=2, elapsed_s=2.5, errors=2,
            error_times_s=[0.3, 2.2],
        )
        parsed = json.loads(render_json([dead], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["midrange_ms"] for b in series],
                         [0.0, 0.0, 0.0])
        # A bucket built before midrange was kept
        # derives it from its min and max where both
        # were kept; where min is unknown it reads
        # null/n/a, not a fabricated 0; where max
        # equals min the midrange is exactly it.
        legacy_buckets = [
            {"second": 0, "ops": 4, "mean_ms": 26.5,
             "max_ms": 100.0, "p99_ms": 100.0,
             "p95_ms": 100.0, "p50_ms": 2.0,
             "min_ms": 1.0, "spread_ms": 99.0,
             "stddev_ms": 42.5, "p90_ms": 100.0,
             "p75_ms": 3.0, "p25_ms": 1.0, "p10_ms": 1.0,
             "p5_ms": 1.0, "p1_ms": 1.0,
             "p99_9_ms": 100.0, "p99_99_ms": 100.0,
             "p99_999_ms": 100.0, "iqr_ms": 2.0,
             "mad_ms": 1.0, "geomean_ms": 4.95,
             "harmonic_ms": 1.78, "rms_ms": 50.07,
             "trimean_ms": 2.0, "midhinge_ms": 2.0},
            {"second": 1, "ops": 2, "mean_ms": 2.5,
             "max_ms": 4.0, "p99_ms": 4.0, "p95_ms": 4.0,
             "p50_ms": 1.0, "min_ms": None,
             "spread_ms": 3.0, "stddev_ms": 1.5,
             "p90_ms": 4.0, "p75_ms": 4.0, "p25_ms": 1.0,
             "p10_ms": 1.0, "p5_ms": 1.0, "p1_ms": 1.0,
             "p99_9_ms": 4.0, "p99_99_ms": 4.0,
             "p99_999_ms": 4.0, "iqr_ms": 3.0,
             "mad_ms": 0.0, "geomean_ms": 2.0,
             "harmonic_ms": 1.6, "rms_ms": 2.92,
             "trimean_ms": 2.25, "midhinge_ms": 2.5},
            {"second": 2, "ops": 1, "mean_ms": 4.0,
             "max_ms": 4.0, "p99_ms": 4.0, "p95_ms": 4.0,
             "p50_ms": 4.0, "min_ms": 4.0},
        ]
        legacy_cls = type(
            "LegacyResult", (BenchmarkResult,),
            {"time_series": property(
                lambda self: [dict(b) for b in legacy_buckets])})
        legacy = legacy_cls(
            name="legacy", ops=7, elapsed_s=2.5, errors=0,
            latencies_ns=[1_000_000, 2_000_000, 3_000_000,
                          100_000_000, 1_000_000,
                          4_000_000, 4_000_000],
            times_s=[0.1, 0.2, 0.3, 0.4, 1.1, 1.2, 2.1],
            error_times_s=[])
        parsed = json.loads(render_json([legacy], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["midrange_ms"] for b in series],
                         [50.5, None, 4.0])

    def test_csv_midrange_per_second(self):
        # The midrange_ms column is appended after
        # the per-client midhinge columns, so existing
        # positions do not move: second 0 (1, 2, 3 ms
        # and a 100 ms outlier) reads 50.500, the stall
        # second 0.000, and second 2 (2, 4, 6, 8 ms)
        # 5.000.
        latencies = [1_000_000, 2_000_000, 3_000_000,
                     100_000_000, 2_000_000, 4_000_000,
                     6_000_000, 8_000_000]
        result = BenchmarkResult(
            name="cinder", ops=8, elapsed_s=2.5, errors=0,
            latencies_ns=latencies,
            times_s=[0.1, 0.2, 0.3, 0.4,
                     2.1, 2.2, 2.3, 2.4],
            times_by_client={0: [0.1, 0.2, 0.3, 0.4,
                                 2.1, 2.2, 2.3, 2.4]},
            latencies_by_client={0: latencies},
            error_times_s=[],
            error_times_by_client={0: []},
        )
        text = render_csv([result])
        header = text.splitlines()[0]
        self.assertTrue(header.endswith(
            "midhinge_ms,client_0_midhinge_ms,midrange_ms,client_0_midrange_ms"),
            header)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual([r["midrange_ms"] for r in rows],
                         ["50.500", "0.000", "5.000"])
        self.assertEqual([r["mean_ms"] for r in rows],
                         ["26.500", "0.000", "5.000"])
        dead = BenchmarkResult(
            name="dead", ops=2, elapsed_s=1.5, errors=2,
            error_times_s=[0.3, 1.4],
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([dead]))))
        self.assertEqual([r["midrange_ms"] for r in rows],
                         ["0.000", "0.000"])

    def test_time_series_per_op_midrange_in_reports(self):
        # Per-op per-second midrange splits each second's
        # centre of extremes by op in JSON and Markdown
        # alike: second 0 SETs are 1, 2, 3 ms and a
        # 100 ms outlier (midrange 50.500, far above the
        # 2.000 midhinge) while GETs are 2, 4, 6, 8 ms
        # (midrange 5.000), neither in the stall second
        # 1 (n/a, not 0.000), only SET (4 ms, midrange
        # 4.000) in second 2. The per-op midrange columns
        # follow the overall midrange column. A result
        # built before per-op completion times were kept
        # reads null/n/a, and a zero sample is a real
        # extreme sample ([0, 4 ms] midrange 2.000).
        result = BenchmarkResult(
            name="cinder", ops=9, elapsed_s=2.5, errors=0,
            latencies_ns=[1_000_000, 2_000_000, 3_000_000,
                          100_000_000, 2_000_000, 4_000_000,
                          6_000_000, 8_000_000, 4_000_000],
            times_s=[0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7,
                     0.8, 2.3],
            times_by_op={"SET": [0.1, 0.2, 0.3, 0.4, 2.3],
                         "GET": [0.5, 0.6, 0.7, 0.8]},
            latencies_by_op={
                "SET": [1_000_000, 2_000_000, 3_000_000,
                        100_000_000, 4_000_000],
                "GET": [2_000_000, 4_000_000, 6_000_000,
                        8_000_000]},
            error_times_s=[],
            error_times_by_op={"SET": [], "GET": []},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(
            [b["midrange_ms_by_op"] for b in series],
            [{"SET": 50.5, "GET": 5.0},
             {"SET": None, "GET": None},
             {"SET": 4.0, "GET": None}])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn(
            "midrange (ms) | SET midrange (ms) | "
            "GET midrange (ms) |", text)
        self.assertTrue(
            [line for line in text.splitlines()
             if line.startswith("| Second")][0]
            .endswith("midrange (ms) | SET midrange (ms) | "
                      "GET midrange (ms) |"))
        zero = BenchmarkResult(
            name="zero", ops=2, elapsed_s=0.5, errors=0,
            latencies_ns=[0, 4_000_000], times_s=[0.1, 0.2],
            times_by_op={"SET": [0.1, 0.2]},
            latencies_by_op={"SET": [0, 4_000_000]},
            error_times_s=[],
            error_times_by_op={"SET": []},
        )
        parsed = json.loads(render_json([zero], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(
            [b["midrange_ms_by_op"] for b in series],
            [{"SET": 2.0}])
        legacy = BenchmarkResult(
            name="legacy", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
        )
        parsed = json.loads(render_json([legacy], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(
            [b["midrange_ms_by_op"] for b in series], [None])

    def test_csv_per_op_midrange_per_second(self):
        # The set_midrange_ms/get_midrange_ms columns are
        # appended after the overall midrange_ms column,
        # so existing positions do not move; an op that
        # completed nothing that second reads n/a, as
        # does a result built before per-op completion
        # times were kept.
        result = BenchmarkResult(
            name="cinder", ops=9, elapsed_s=2.5, errors=0,
            latencies_ns=[1_000_000, 2_000_000, 3_000_000,
                          100_000_000, 2_000_000, 4_000_000,
                          6_000_000, 8_000_000, 4_000_000],
            times_s=[0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7,
                     0.8, 2.3],
            times_by_op={"SET": [0.1, 0.2, 0.3, 0.4, 2.3],
                         "GET": [0.5, 0.6, 0.7, 0.8]},
            latencies_by_op={
                "SET": [1_000_000, 2_000_000, 3_000_000,
                        100_000_000, 4_000_000],
                "GET": [2_000_000, 4_000_000, 6_000_000,
                        8_000_000]},
            error_times_s=[],
            error_times_by_op={"SET": [], "GET": []},
        )
        text = render_csv([result])
        header = text.splitlines()[0]
        self.assertTrue(header.endswith(
            "midrange_ms,set_midrange_ms,get_midrange_ms"),
            header)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual([r["set_midrange_ms"] for r in rows],
                         ["50.500", "n/a", "4.000"])
        self.assertEqual([r["get_midrange_ms"] for r in rows],
                         ["5.000", "n/a", "n/a"])
        legacy = BenchmarkResult(
            name="legacy", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
            error_times_by_op={"SET": []},
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([legacy]))))
        self.assertEqual([r["set_midrange_ms"] for r in rows],
                         ["n/a"])

    def test_time_series_per_client_midrange_in_reports(self):
        # Per-client per-second midrange splits each
        # second's centre of extremes by client in JSON
        # and Markdown alike: second 0 client 0 is 1, 2,
        # 3 ms and a 100 ms outlier (midrange 50.500,
        # far above the 2.000 midhinge) while client 1
        # is 2, 4, 6, 8 ms (midrange 5.000), neither in
        # the stall second 1 (n/a, not 0.000), only
        # client 0 (4 ms, midrange 4.000) in second 2.
        # The per-client midrange columns follow the
        # per-op midrange columns. A result built before
        # per-client completion times were kept reads
        # null/n/a, and a zero sample is a real extreme
        # sample ([0, 4 ms] midrange 2.000).
        result = BenchmarkResult(
            name="cinder", ops=9, elapsed_s=2.5, errors=0,
            latencies_ns=[1_000_000, 2_000_000, 3_000_000,
                          100_000_000, 2_000_000, 4_000_000,
                          6_000_000, 8_000_000, 4_000_000],
            times_s=[0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7,
                     0.8, 2.3],
            times_by_client={0: [0.1, 0.2, 0.3, 0.4, 2.3],
                             1: [0.5, 0.6, 0.7, 0.8]},
            latencies_by_client={
                0: [1_000_000, 2_000_000, 3_000_000,
                    100_000_000, 4_000_000],
                1: [2_000_000, 4_000_000, 6_000_000,
                    8_000_000]},
            error_times_s=[],
            error_times_by_client={0: [], 1: []},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(
            [b["midrange_ms_by_client"] for b in series],
            [{"0": 50.5, "1": 5.0},
             {"0": None, "1": None},
             {"0": 4.0, "1": None}])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn(
            "midrange (ms) | Client 0 midrange (ms) | "
            "Client 1 midrange (ms) |", text)
        self.assertTrue(
            [line for line in text.splitlines()
             if line.startswith("| Second")][0]
            .endswith("midrange (ms) | Client 0 midrange (ms) | "
                      "Client 1 midrange (ms) |"))
        zero = BenchmarkResult(
            name="zero", ops=2, elapsed_s=0.5, errors=0,
            latencies_ns=[0, 4_000_000], times_s=[0.1, 0.2],
            times_by_client={0: [0.1, 0.2]},
            latencies_by_client={0: [0, 4_000_000]},
            error_times_s=[],
            error_times_by_client={0: []},
        )
        parsed = json.loads(render_json([zero], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(
            [b["midrange_ms_by_client"] for b in series],
            [{"0": 2.0}])
        legacy = BenchmarkResult(
            name="legacy", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
        )
        parsed = json.loads(render_json([legacy], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(
            [b["midrange_ms_by_client"] for b in series],
            [None])

    def test_csv_per_client_midrange_per_second(self):
        # The client_0_midrange_ms/client_1_midrange_ms
        # columns are appended after the per-op midrange
        # columns, so existing positions do not move; a
        # client that completed nothing that second reads
        # n/a, as does a result built before per-client
        # completion times were kept.
        result = BenchmarkResult(
            name="cinder", ops=9, elapsed_s=2.5, errors=0,
            latencies_ns=[1_000_000, 2_000_000, 3_000_000,
                          100_000_000, 2_000_000, 4_000_000,
                          6_000_000, 8_000_000, 4_000_000],
            times_s=[0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7,
                     0.8, 2.3],
            times_by_client={0: [0.1, 0.2, 0.3, 0.4, 2.3],
                             1: [0.5, 0.6, 0.7, 0.8]},
            latencies_by_client={
                0: [1_000_000, 2_000_000, 3_000_000,
                    100_000_000, 4_000_000],
                1: [2_000_000, 4_000_000, 6_000_000,
                    8_000_000]},
            error_times_s=[],
            error_times_by_client={0: [], 1: []},
        )
        text = render_csv([result])
        header = text.splitlines()[0]
        self.assertTrue(header.endswith(
            "midrange_ms,client_0_midrange_ms,"
            "client_1_midrange_ms"),
            header)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual(
            [r["client_0_midrange_ms"] for r in rows],
            ["50.500", "n/a", "4.000"])
        self.assertEqual(
            [r["client_1_midrange_ms"] for r in rows],
            ["5.000", "n/a", "n/a"])
        legacy = BenchmarkResult(
            name="legacy", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
            error_times_by_client={0: []},
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([legacy]))))
        self.assertEqual(
            [r["client_0_midrange_ms"] for r in rows], ["n/a"])

    def test_time_series_per_op_p5_in_reports(self):
        # Per-op per-second p5 splits each second's shape
        # between the min and the p10 by op in JSON and
        # Markdown alike: second 0 SETs are 2 at 1 ms, 6
        # at 2 ms, 10 at 3 ms and 82 at 10 ms (p5 2.000,
        # p10 3.000) while GETs are 100 at 2 ms (p5
        # 2.000), neither in the stall second 1 (n/a, not
        # 0.000), only SET (4 ms, p5 4.000) in second 2.
        # The per-op p5 columns follow the overall p5
        # column. A result built before per-op completion
        # times were kept reads null/n/a.
        result = BenchmarkResult(
            name="cinder", ops=201, elapsed_s=2.5, errors=0,
            latencies_ns=([1_000_000] * 2
                          + [2_000_000] * 6
                          + [3_000_000] * 10
                          + [10_000_000] * 82
                          + [2_000_000] * 100 + [4_000_000]),
            times_s=[0.1] * 200 + [2.3],
            times_by_op={"SET": [0.1] * 100 + [2.3],
                         "GET": [0.5] * 100},
            latencies_by_op={
                "SET": [1_000_000] * 2 + [2_000_000] * 6
                       + [3_000_000] * 10
                       + [10_000_000] * 82 + [4_000_000],
                "GET": [2_000_000] * 100},
            error_times_s=[],
            error_times_by_op={"SET": [], "GET": []},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["p5_ms_by_op"] for b in series],
                         [{"SET": 2.0, "GET": 2.0},
                          {"SET": None, "GET": None},
                          {"SET": 4.0, "GET": None}])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn(
            "p5 (ms) | SET p5 (ms) | GET p5 (ms) |", text)
        self.assertTrue(
            [line for line in text.splitlines()
             if line.startswith("| Second")][0]
            .endswith("p5 (ms) | SET p5 (ms) | GET p5 (ms) | p1 (ms) | SET p1 (ms) | GET p1 (ms) | p99.9 (ms) | SET p99.9 (ms) | GET p99.9 (ms) | p99.99 (ms) | SET p99.99 (ms) | GET p99.99 (ms) | p99.999 (ms) | SET p99.999 (ms) | GET p99.999 (ms) | IQR (ms) | SET IQR (ms) | GET IQR (ms) | MAD (ms) | SET MAD (ms) | GET MAD (ms) | geomean (ms) | SET geomean (ms) | GET geomean (ms) | harmonic (ms) | SET harmonic (ms) | GET harmonic (ms) | rms (ms) | SET rms (ms) | GET rms (ms) | trimean (ms) | SET trimean (ms) | GET trimean (ms) | midhinge (ms) | SET midhinge (ms) | GET midhinge (ms) | midrange (ms) | SET midrange (ms) | GET midrange (ms) |"))
        legacy = BenchmarkResult(
            name="legacy", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
        )
        parsed = json.loads(render_json([legacy], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["p5_ms_by_op"] for b in series],
                         [None])

    def test_csv_per_op_p5_per_second(self):
        # The set_p5_ms/get_p5_ms columns are appended
        # after the overall p5_ms column, so existing
        # positions do not move; an op that completed
        # nothing that second reads n/a, as does a result
        # built before per-op completion times were kept.
        result = BenchmarkResult(
            name="cinder", ops=201, elapsed_s=2.5, errors=0,
            latencies_ns=([1_000_000] * 2
                          + [2_000_000] * 6
                          + [3_000_000] * 10
                          + [10_000_000] * 82
                          + [2_000_000] * 100 + [4_000_000]),
            times_s=[0.1] * 200 + [2.3],
            times_by_op={"SET": [0.1] * 100 + [2.3],
                         "GET": [0.5] * 100},
            latencies_by_op={
                "SET": [1_000_000] * 2 + [2_000_000] * 6
                       + [3_000_000] * 10
                       + [10_000_000] * 82 + [4_000_000],
                "GET": [2_000_000] * 100},
            error_times_s=[],
            error_times_by_op={"SET": [], "GET": []},
        )
        text = render_csv([result])
        header = text.splitlines()[0]
        self.assertTrue(header.endswith(
            "p5_ms,set_p5_ms,get_p5_ms,p1_ms,set_p1_ms,get_p1_ms,p99_9_ms,set_p99_9_ms,get_p99_9_ms,p99_99_ms,set_p99_99_ms,get_p99_99_ms,p99_999_ms,set_p99_999_ms,get_p99_999_ms,iqr_ms,set_iqr_ms,get_iqr_ms,mad_ms,set_mad_ms,get_mad_ms,geomean_ms,set_geomean_ms,get_geomean_ms,harmonic_ms,set_harmonic_ms,get_harmonic_ms,rms_ms,set_rms_ms,get_rms_ms,trimean_ms,set_trimean_ms,get_trimean_ms,midhinge_ms,set_midhinge_ms,get_midhinge_ms,midrange_ms,set_midrange_ms,get_midrange_ms"), header)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual([r["set_p5_ms"] for r in rows],
                         ["2.000", "n/a", "4.000"])
        self.assertEqual([r["get_p5_ms"] for r in rows],
                         ["2.000", "n/a", "n/a"])
        legacy = BenchmarkResult(
            name="legacy", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
            error_times_by_op={"SET": []},
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([legacy]))))
        self.assertEqual([r["set_p5_ms"] for r in rows],
                         ["n/a"])
    def test_time_series_per_op_p1_in_reports(self):
        # Per-op per-second p1 splits each second's shape
        # between the min and the p5 by op in JSON and
        # Markdown alike: second 0 SETs are 2 at 1 ms, 6
        # at 2 ms, 10 at 3 ms and 82 at 10 ms (p1 1.000,
        # p5 2.000) while GETs are 100 at 2 ms (p1
        # 2.000), neither in the stall second 1 (n/a, not
        # 0.000), only SET (4 ms, p1 4.000) in second 2.
        # The per-op p1 columns follow the overall p1
        # column. A result built before per-op completion
        # times were kept reads null/n/a.
        result = BenchmarkResult(
            name="cinder", ops=201, elapsed_s=2.5, errors=0,
            latencies_ns=([1_000_000] * 2
                          + [2_000_000] * 6
                          + [3_000_000] * 10
                          + [10_000_000] * 82
                          + [2_000_000] * 100 + [4_000_000]),
            times_s=[0.1] * 200 + [2.3],
            times_by_op={"SET": [0.1] * 100 + [2.3],
                         "GET": [0.5] * 100},
            latencies_by_op={
                "SET": [1_000_000] * 2 + [2_000_000] * 6
                       + [3_000_000] * 10
                       + [10_000_000] * 82 + [4_000_000],
                "GET": [2_000_000] * 100},
            error_times_s=[],
            error_times_by_op={"SET": [], "GET": []},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["p1_ms_by_op"] for b in series],
                         [{"SET": 1.0, "GET": 2.0},
                          {"SET": None, "GET": None},
                          {"SET": 4.0, "GET": None}])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn(
            "p1 (ms) | SET p1 (ms) | GET p1 (ms) |", text)
        self.assertTrue(
            [line for line in text.splitlines()
             if line.startswith("| Second")][0]
            .endswith("p1 (ms) | SET p1 (ms) | GET p1 (ms) | p99.9 (ms) | SET p99.9 (ms) | GET p99.9 (ms) | p99.99 (ms) | SET p99.99 (ms) | GET p99.99 (ms) | p99.999 (ms) | SET p99.999 (ms) | GET p99.999 (ms) | IQR (ms) | SET IQR (ms) | GET IQR (ms) | MAD (ms) | SET MAD (ms) | GET MAD (ms) | geomean (ms) | SET geomean (ms) | GET geomean (ms) | harmonic (ms) | SET harmonic (ms) | GET harmonic (ms) | rms (ms) | SET rms (ms) | GET rms (ms) | trimean (ms) | SET trimean (ms) | GET trimean (ms) | midhinge (ms) | SET midhinge (ms) | GET midhinge (ms) | midrange (ms) | SET midrange (ms) | GET midrange (ms) |"))
        legacy = BenchmarkResult(
            name="legacy", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
        )
        parsed = json.loads(render_json([legacy], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["p1_ms_by_op"] for b in series],
                         [None])

    def test_csv_per_op_p1_per_second(self):
        # The set_p1_ms/get_p1_ms columns are appended
        # after the overall p1_ms column, so existing
        # positions do not move; an op that completed
        # nothing that second reads n/a, as does a result
        # built before per-op completion times were kept.
        result = BenchmarkResult(
            name="cinder", ops=201, elapsed_s=2.5, errors=0,
            latencies_ns=([1_000_000] * 2
                          + [2_000_000] * 6
                          + [3_000_000] * 10
                          + [10_000_000] * 82
                          + [2_000_000] * 100 + [4_000_000]),
            times_s=[0.1] * 200 + [2.3],
            times_by_op={"SET": [0.1] * 100 + [2.3],
                         "GET": [0.5] * 100},
            latencies_by_op={
                "SET": [1_000_000] * 2 + [2_000_000] * 6
                       + [3_000_000] * 10
                       + [10_000_000] * 82 + [4_000_000],
                "GET": [2_000_000] * 100},
            error_times_s=[],
            error_times_by_op={"SET": [], "GET": []},
        )
        text = render_csv([result])
        header = text.splitlines()[0]
        self.assertTrue(header.endswith(
            "p1_ms,set_p1_ms,get_p1_ms,p99_9_ms,set_p99_9_ms,get_p99_9_ms,p99_99_ms,set_p99_99_ms,get_p99_99_ms,p99_999_ms,set_p99_999_ms,get_p99_999_ms,iqr_ms,set_iqr_ms,get_iqr_ms,mad_ms,set_mad_ms,get_mad_ms,geomean_ms,set_geomean_ms,get_geomean_ms,harmonic_ms,set_harmonic_ms,get_harmonic_ms,rms_ms,set_rms_ms,get_rms_ms,trimean_ms,set_trimean_ms,get_trimean_ms,midhinge_ms,set_midhinge_ms,get_midhinge_ms,midrange_ms,set_midrange_ms,get_midrange_ms"), header)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual([r["set_p1_ms"] for r in rows],
                         ["1.000", "n/a", "4.000"])
        self.assertEqual([r["get_p1_ms"] for r in rows],
                         ["2.000", "n/a", "n/a"])
        legacy = BenchmarkResult(
            name="legacy", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
            error_times_by_op={"SET": []},
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([legacy]))))
        self.assertEqual([r["set_p1_ms"] for r in rows],
                         ["n/a"])

    def test_time_series_per_op_p99_9_in_reports(self):
        # Per-op per-second p99.9 splits each second's
        # shape between the p99 and the max by op in JSON
        # and Markdown alike: second 0 SETs are 1980 at
        # 1 ms, 17 at 10 ms, 2 at 30 ms and one 100 ms
        # outlier (p99 1.000, p99.9 30.000, max
        # 100.000) while GETs are 2000 at 2 ms (p99.9
        # 2.000), neither in the
        # stall second 1 (n/a, not 0.000), only SET
        # (4 ms, p99.9 4.000) in second 2. The per-op
        # p99.9 columns follow the overall p99.9 column.
        # A result built before per-op completion times
        # were kept reads null/n/a.
        result = BenchmarkResult(
            name="cinder", ops=4001, elapsed_s=2.5, errors=0,
            latencies_ns=([1_000_000] * 1980
                          + [10_000_000] * 17
                          + [30_000_000] * 2 + [100_000_000]
                          + [2_000_000] * 2000 + [4_000_000]),
            times_s=[0.1] * 4000 + [2.3],
            times_by_op={"SET": [0.1] * 2000 + [2.3],
                         "GET": [0.5] * 2000},
            latencies_by_op={
                "SET": [1_000_000] * 1980 + [10_000_000] * 17
                       + [30_000_000] * 2 + [100_000_000]
                       + [4_000_000],
                "GET": [2_000_000] * 2000},
            error_times_s=[],
            error_times_by_op={"SET": [], "GET": []},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["p99_9_ms_by_op"] for b in series],
                         [{"SET": 30.0, "GET": 2.0},
                          {"SET": None, "GET": None},
                          {"SET": 4.0, "GET": None}])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn(
            "p99.9 (ms) | SET p99.9 (ms) | GET p99.9 (ms) | p99.99 (ms) | SET p99.99 (ms) | GET p99.99 (ms) |",
            text)
        self.assertTrue(
            [line for line in text.splitlines()
             if line.startswith("| Second")][0]
            .endswith("p99.9 (ms) | SET p99.9 (ms) | GET p99.9 (ms) | p99.99 (ms) | SET p99.99 (ms) | GET p99.99 (ms) | p99.999 (ms) | SET p99.999 (ms) | GET p99.999 (ms) | IQR (ms) | SET IQR (ms) | GET IQR (ms) | MAD (ms) | SET MAD (ms) | GET MAD (ms) | geomean (ms) | SET geomean (ms) | GET geomean (ms) | harmonic (ms) | SET harmonic (ms) | GET harmonic (ms) | rms (ms) | SET rms (ms) | GET rms (ms) | trimean (ms) | SET trimean (ms) | GET trimean (ms) | midhinge (ms) | SET midhinge (ms) | GET midhinge (ms) | midrange (ms) | SET midrange (ms) | GET midrange (ms) |"))
        legacy = BenchmarkResult(
            name="legacy", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
        )
        parsed = json.loads(render_json([legacy], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["p99_9_ms_by_op"] for b in series],
                         [None])

    def test_csv_per_op_p99_9_per_second(self):
        # The set_p99_9_ms/get_p99_9_ms columns are
        # appended after the overall p99_9_ms column, so
        # existing positions do not move; an op that
        # completed nothing that second reads n/a, as
        # does a result built before per-op completion
        # times were kept.
        result = BenchmarkResult(
            name="cinder", ops=4001, elapsed_s=2.5, errors=0,
            latencies_ns=([1_000_000] * 1980
                          + [10_000_000] * 17
                          + [30_000_000] * 2 + [100_000_000]
                          + [2_000_000] * 2000 + [4_000_000]),
            times_s=[0.1] * 4000 + [2.3],
            times_by_op={"SET": [0.1] * 2000 + [2.3],
                         "GET": [0.5] * 2000},
            latencies_by_op={
                "SET": [1_000_000] * 1980 + [10_000_000] * 17
                       + [30_000_000] * 2 + [100_000_000]
                       + [4_000_000],
                "GET": [2_000_000] * 2000},
            error_times_s=[],
            error_times_by_op={"SET": [], "GET": []},
        )
        text = render_csv([result])
        header = text.splitlines()[0]
        self.assertTrue(header.endswith(
            "p99_9_ms,set_p99_9_ms,get_p99_9_ms,p99_99_ms,set_p99_99_ms,get_p99_99_ms,p99_999_ms,set_p99_999_ms,get_p99_999_ms,iqr_ms,set_iqr_ms,get_iqr_ms,mad_ms,set_mad_ms,get_mad_ms,geomean_ms,set_geomean_ms,get_geomean_ms,harmonic_ms,set_harmonic_ms,get_harmonic_ms,rms_ms,set_rms_ms,get_rms_ms,trimean_ms,set_trimean_ms,get_trimean_ms,midhinge_ms,set_midhinge_ms,get_midhinge_ms,midrange_ms,set_midrange_ms,get_midrange_ms"), header)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual([r["set_p99_9_ms"] for r in rows],
                         ["30.000", "n/a", "4.000"])
        self.assertEqual([r["get_p99_9_ms"] for r in rows],
                         ["2.000", "n/a", "n/a"])
        legacy = BenchmarkResult(
            name="legacy", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
            error_times_by_op={"SET": []},
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([legacy]))))
        self.assertEqual([r["set_p99_9_ms"] for r in rows],
                         ["n/a"])

    def test_time_series_per_op_p99_99_in_reports(self):
        # Per-op per-second p99.99 splits each second's
        # shape between the p99.9 and the max by op in JSON
        # and Markdown alike: second 0 SETs are 19981 at
        # 1 ms, 16 at 10 ms, 2 at 30 ms and one 100 ms
        # outlier (p99.9 1.000, p99.99 30.000, max
        # 100.000) while GETs are 20000 at 2 ms (p99.99
        # 2.000), neither in the stall second 1 (n/a, not
        # 0.000), only SET (4 ms, p99.99 4.000) in second
        # 2. The per-op p99.99 columns follow the overall
        # p99.99 column. A result built before per-op
        # completion times were kept reads null/n/a.
        result = BenchmarkResult(
            name="cinder", ops=40001, elapsed_s=2.5, errors=0,
            latencies_ns=([1_000_000] * 19981
                          + [10_000_000] * 16
                          + [30_000_000] * 2 + [100_000_000]
                          + [2_000_000] * 20000 + [4_000_000]),
            times_s=[0.1] * 40000 + [2.3],
            times_by_op={"SET": [0.1] * 20000 + [2.3],
                         "GET": [0.5] * 20000},
            latencies_by_op={
                "SET": [1_000_000] * 19981 + [10_000_000] * 16
                       + [30_000_000] * 2 + [100_000_000]
                       + [4_000_000],
                "GET": [2_000_000] * 20000},
            error_times_s=[],
            error_times_by_op={"SET": [], "GET": []},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["p99_99_ms_by_op"] for b in series],
                         [{"SET": 30.0, "GET": 2.0},
                          {"SET": None, "GET": None},
                          {"SET": 4.0, "GET": None}])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn(
            "p99.99 (ms) | SET p99.99 (ms) | GET p99.99 (ms) |",
            text)
        self.assertTrue(
            [line for line in text.splitlines()
             if line.startswith("| Second")][0]
            .endswith("p99.99 (ms) | SET p99.99 (ms) | GET p99.99 (ms) | p99.999 (ms) | SET p99.999 (ms) | GET p99.999 (ms) | IQR (ms) | SET IQR (ms) | GET IQR (ms) | MAD (ms) | SET MAD (ms) | GET MAD (ms) | geomean (ms) | SET geomean (ms) | GET geomean (ms) | harmonic (ms) | SET harmonic (ms) | GET harmonic (ms) | rms (ms) | SET rms (ms) | GET rms (ms) | trimean (ms) | SET trimean (ms) | GET trimean (ms) | midhinge (ms) | SET midhinge (ms) | GET midhinge (ms) | midrange (ms) | SET midrange (ms) | GET midrange (ms) |"))
        legacy = BenchmarkResult(
            name="legacy", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
        )
        parsed = json.loads(render_json([legacy], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["p99_99_ms_by_op"] for b in series],
                         [None])

    def test_csv_per_op_p99_99_per_second(self):
        # The set_p99_99_ms/get_p99_99_ms columns are
        # appended after the overall p99_99_ms column, so
        # existing positions do not move; an op that
        # completed nothing that second reads n/a, as
        # does a result built before per-op completion
        # times were kept.
        result = BenchmarkResult(
            name="cinder", ops=40001, elapsed_s=2.5, errors=0,
            latencies_ns=([1_000_000] * 19981
                          + [10_000_000] * 16
                          + [30_000_000] * 2 + [100_000_000]
                          + [2_000_000] * 20000 + [4_000_000]),
            times_s=[0.1] * 40000 + [2.3],
            times_by_op={"SET": [0.1] * 20000 + [2.3],
                         "GET": [0.5] * 20000},
            latencies_by_op={
                "SET": [1_000_000] * 19981 + [10_000_000] * 16
                       + [30_000_000] * 2 + [100_000_000]
                       + [4_000_000],
                "GET": [2_000_000] * 20000},
            error_times_s=[],
            error_times_by_op={"SET": [], "GET": []},
        )
        text = render_csv([result])
        header = text.splitlines()[0]
        self.assertTrue(header.endswith(
            "p99_99_ms,set_p99_99_ms,get_p99_99_ms,p99_999_ms,set_p99_999_ms,get_p99_999_ms,iqr_ms,set_iqr_ms,get_iqr_ms,mad_ms,set_mad_ms,get_mad_ms,geomean_ms,set_geomean_ms,get_geomean_ms,harmonic_ms,set_harmonic_ms,get_harmonic_ms,rms_ms,set_rms_ms,get_rms_ms,trimean_ms,set_trimean_ms,get_trimean_ms,midhinge_ms,set_midhinge_ms,get_midhinge_ms,midrange_ms,set_midrange_ms,get_midrange_ms"), header)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual([r["set_p99_99_ms"] for r in rows],
                         ["30.000", "n/a", "4.000"])
        self.assertEqual([r["get_p99_99_ms"] for r in rows],
                         ["2.000", "n/a", "n/a"])
        legacy = BenchmarkResult(
            name="legacy", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
            error_times_by_op={"SET": []},
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([legacy]))))
        self.assertEqual([r["set_p99_99_ms"] for r in rows],
                         ["n/a"])

    def test_time_series_per_op_p99_999_in_reports(self):
        # Per-op per-second p99.999 splits each second's
        # shape between the p99.99 and the max by op in JSON
        # and Markdown alike: second 0 SETs are 99980 at
        # 1 ms, 10 at 10 ms, 9 at 30 ms and one 100 ms
        # outlier (p99.99 10.000, p99.999 30.000, max
        # 100.000) while GETs are 100 at 2 ms (p99.999
        # 2.000), neither in the stall second 1 (n/a, not
        # 0.000), only SET (4 ms, p99.999 4.000) in second
        # 2. The per-op p99.999 columns follow the overall
        # p99.999 column. A result built before per-op
        # completion times were kept reads null/n/a.
        result = BenchmarkResult(
            name="cinder", ops=100101, elapsed_s=2.5, errors=0,
            latencies_ns=([1_000_000] * 99980
                          + [10_000_000] * 10
                          + [30_000_000] * 9 + [100_000_000]
                          + [2_000_000] * 100 + [4_000_000]),
            times_s=[0.1] * 100100 + [2.3],
            times_by_op={"SET": [0.1] * 100000 + [2.3],
                         "GET": [0.5] * 100},
            latencies_by_op={
                "SET": [1_000_000] * 99980 + [10_000_000] * 10
                       + [30_000_000] * 9 + [100_000_000]
                       + [4_000_000],
                "GET": [2_000_000] * 100},
            error_times_s=[],
            error_times_by_op={"SET": [], "GET": []},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["p99_999_ms_by_op"] for b in series],
                         [{"SET": 30.0, "GET": 2.0},
                          {"SET": None, "GET": None},
                          {"SET": 4.0, "GET": None}])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn(
            "p99.999 (ms) | SET p99.999 (ms) | GET p99.999 (ms) |",
            text)
        self.assertTrue(
            [line for line in text.splitlines()
             if line.startswith("| Second")][0]
            .endswith("p99.999 (ms) | SET p99.999 (ms) | GET p99.999 (ms) | IQR (ms) | SET IQR (ms) | GET IQR (ms) | MAD (ms) | SET MAD (ms) | GET MAD (ms) | geomean (ms) | SET geomean (ms) | GET geomean (ms) | harmonic (ms) | SET harmonic (ms) | GET harmonic (ms) | rms (ms) | SET rms (ms) | GET rms (ms) | trimean (ms) | SET trimean (ms) | GET trimean (ms) | midhinge (ms) | SET midhinge (ms) | GET midhinge (ms) | midrange (ms) | SET midrange (ms) | GET midrange (ms) |"))
        legacy = BenchmarkResult(
            name="legacy", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
        )
        parsed = json.loads(render_json([legacy], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["p99_999_ms_by_op"] for b in series],
                         [None])

    def test_csv_per_op_p99_999_per_second(self):
        # The set_p99_999_ms/get_p99_999_ms columns are
        # appended after the overall p99_999_ms column, so
        # existing positions do not move; an op that
        # completed nothing that second reads n/a, as
        # does a result built before per-op completion
        # times were kept.
        result = BenchmarkResult(
            name="cinder", ops=100101, elapsed_s=2.5, errors=0,
            latencies_ns=([1_000_000] * 99980
                          + [10_000_000] * 10
                          + [30_000_000] * 9 + [100_000_000]
                          + [2_000_000] * 100 + [4_000_000]),
            times_s=[0.1] * 100100 + [2.3],
            times_by_op={"SET": [0.1] * 100000 + [2.3],
                         "GET": [0.5] * 100},
            latencies_by_op={
                "SET": [1_000_000] * 99980 + [10_000_000] * 10
                       + [30_000_000] * 9 + [100_000_000]
                       + [4_000_000],
                "GET": [2_000_000] * 100},
            error_times_s=[],
            error_times_by_op={"SET": [], "GET": []},
        )
        text = render_csv([result])
        header = text.splitlines()[0]
        self.assertTrue(header.endswith(
            "p99_999_ms,set_p99_999_ms,get_p99_999_ms,iqr_ms,set_iqr_ms,get_iqr_ms,mad_ms,set_mad_ms,get_mad_ms,geomean_ms,set_geomean_ms,get_geomean_ms,harmonic_ms,set_harmonic_ms,get_harmonic_ms,rms_ms,set_rms_ms,get_rms_ms,trimean_ms,set_trimean_ms,get_trimean_ms,midhinge_ms,set_midhinge_ms,get_midhinge_ms,midrange_ms,set_midrange_ms,get_midrange_ms"), header)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual([r["set_p99_999_ms"] for r in rows],
                         ["30.000", "n/a", "4.000"])
        self.assertEqual([r["get_p99_999_ms"] for r in rows],
                         ["2.000", "n/a", "n/a"])
        legacy = BenchmarkResult(
            name="legacy", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
            error_times_by_op={"SET": []},
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([legacy]))))
        self.assertEqual([r["set_p99_999_ms"] for r in rows],
                         ["n/a"])

    def test_time_series_per_client_p99_99_in_reports(self):
        # Per-client per-second p99.99 splits each second's
        # shape between the p99.9 and the max by client in
        # JSON and Markdown alike: second 0 client 0 is
        # 19981 at 1 ms, 16 at 10 ms, 2 at 30 ms and one
        # 100 ms outlier (p99.9 1.000, p99.99 30.000, max
        # 100.000) while client 1 is 20000 at 2 ms (p99.99
        # 2.000), neither in the stall second 1 (n/a, not
        # 0.000), only client 0 (4 ms, p99.99 4.000) in
        # second 2. The per-client p99.99 columns follow
        # the per-op p99.99 columns. A result built before
        # per-client completion times were kept reads
        # null/n/a.
        result = BenchmarkResult(
            name="cinder", ops=40001, elapsed_s=2.5, errors=0,
            latencies_ns=([1_000_000] * 19981
                          + [10_000_000] * 16
                          + [30_000_000] * 2 + [100_000_000]
                          + [2_000_000] * 20000 + [4_000_000]),
            times_s=[0.1] * 40000 + [2.3],
            times_by_client={0: [0.1] * 20000 + [2.3],
                             1: [0.5] * 20000},
            latencies_by_client={
                0: [1_000_000] * 19981 + [10_000_000] * 16
                   + [30_000_000] * 2 + [100_000_000]
                   + [4_000_000],
                1: [2_000_000] * 20000},
            error_times_s=[],
            error_times_by_client={0: [], 1: []},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(
            [b["p99_99_ms_by_client"] for b in series],
            [{"0": 30.0, "1": 2.0},
             {"0": None, "1": None},
             {"0": 4.0, "1": None}])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn(
            "p99.99 (ms) | Client 0 p99.99 (ms) | Client 1 p99.99 (ms) |",
            text)
        self.assertTrue(
            [line for line in text.splitlines()
             if line.startswith("| Second")][0]
            .endswith(
                "p99.99 (ms) | Client 0 p99.99 (ms) | Client 1 p99.99 (ms) | p99.999 (ms) | Client 0 p99.999 (ms) | Client 1 p99.999 (ms) | IQR (ms) | Client 0 IQR (ms) | Client 1 IQR (ms) | MAD (ms) | Client 0 MAD (ms) | Client 1 MAD (ms) | geomean (ms) | Client 0 geomean (ms) | Client 1 geomean (ms) | harmonic (ms) | Client 0 harmonic (ms) | Client 1 harmonic (ms) | rms (ms) | Client 0 rms (ms) | Client 1 rms (ms) | trimean (ms) | Client 0 trimean (ms) | Client 1 trimean (ms) | midhinge (ms) | Client 0 midhinge (ms) | Client 1 midhinge (ms) | midrange (ms) | Client 0 midrange (ms) | Client 1 midrange (ms) |"))
        legacy = BenchmarkResult(
            name="legacy", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
        )
        parsed = json.loads(render_json([legacy], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(
            [b["p99_99_ms_by_client"] for b in series],
            [None])

    def test_csv_per_client_p99_99_per_second(self):
        # The client_0_p99_99_ms/client_1_p99_99_ms columns
        # are appended after the per-op p99.99 columns, so
        # existing positions do not move; a client that
        # completed nothing that second reads n/a, as
        # does a result built before per-client completion
        # times were kept.
        result = BenchmarkResult(
            name="cinder", ops=40001, elapsed_s=2.5, errors=0,
            latencies_ns=([1_000_000] * 19981
                          + [10_000_000] * 16
                          + [30_000_000] * 2 + [100_000_000]
                          + [2_000_000] * 20000 + [4_000_000]),
            times_s=[0.1] * 40000 + [2.3],
            times_by_client={0: [0.1] * 20000 + [2.3],
                             1: [0.5] * 20000},
            latencies_by_client={
                0: [1_000_000] * 19981 + [10_000_000] * 16
                   + [30_000_000] * 2 + [100_000_000]
                   + [4_000_000],
                1: [2_000_000] * 20000},
            error_times_s=[],
            error_times_by_client={0: [], 1: []},
        )
        text = render_csv([result])
        header = text.splitlines()[0]
        self.assertTrue(header.endswith(
            "p99_99_ms,client_0_p99_99_ms,client_1_p99_99_ms,p99_999_ms,client_0_p99_999_ms,client_1_p99_999_ms,iqr_ms,client_0_iqr_ms,client_1_iqr_ms,mad_ms,client_0_mad_ms,client_1_mad_ms,geomean_ms,client_0_geomean_ms,client_1_geomean_ms,harmonic_ms,client_0_harmonic_ms,client_1_harmonic_ms,rms_ms,client_0_rms_ms,client_1_rms_ms,trimean_ms,client_0_trimean_ms,client_1_trimean_ms,midhinge_ms,client_0_midhinge_ms,client_1_midhinge_ms,midrange_ms,client_0_midrange_ms,client_1_midrange_ms"),
            header)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual(
            [r["client_0_p99_99_ms"] for r in rows],
            ["30.000", "n/a", "4.000"])
        self.assertEqual(
            [r["client_1_p99_99_ms"] for r in rows],
            ["2.000", "n/a", "n/a"])
        legacy = BenchmarkResult(
            name="legacy", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
            error_times_by_client={0: []},
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([legacy]))))
        self.assertEqual(
            [r["client_0_p99_99_ms"] for r in rows], ["n/a"])

    def test_time_series_per_client_p99_999_in_reports(self):
        # Per-client per-second p99.999 splits each
        # second's shape between the p99.99 and the max
        # by client in JSON and Markdown alike: second 0
        # client 0 is 99980 at 1 ms, 10 at 10 ms, 9 at
        # 30 ms and one 100 ms outlier (p99.99 10.000,
        # p99.999 30.000, max 100.000) while client 1 is
        # 100 at 2 ms (p99.999 2.000), neither in the
        # stall second 1 (n/a, not 0.000), only client 0
        # (4 ms, p99.999 4.000) in second 2. The
        # per-client p99.999 columns follow the per-op
        # p99.999 columns. A result built before
        # per-client completion times were kept reads
        # null/n/a.
        result = BenchmarkResult(
            name="cinder", ops=100101, elapsed_s=2.5, errors=0,
            latencies_ns=([1_000_000] * 99980
                          + [10_000_000] * 10
                          + [30_000_000] * 9 + [100_000_000]
                          + [2_000_000] * 100 + [4_000_000]),
            times_s=[0.1] * 100100 + [2.3],
            times_by_client={0: [0.1] * 100000 + [2.3],
                             1: [0.5] * 100},
            latencies_by_client={
                0: [1_000_000] * 99980 + [10_000_000] * 10
                   + [30_000_000] * 9 + [100_000_000]
                   + [4_000_000],
                1: [2_000_000] * 100},
            error_times_s=[],
            error_times_by_client={0: [], 1: []},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(
            [b["p99_999_ms_by_client"] for b in series],
            [{"0": 30.0, "1": 2.0},
             {"0": None, "1": None},
             {"0": 4.0, "1": None}])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn(
            "Client 0 p99.999 (ms) | Client 1 p99.999 (ms) |",
            text)
        self.assertTrue(
            [line for line in text.splitlines()
             if line.startswith("| Second")][0]
            .endswith(
                "Client 0 p99.999 (ms) | Client 1 p99.999 (ms) | IQR (ms) | Client 0 IQR (ms) | Client 1 IQR (ms) | MAD (ms) | Client 0 MAD (ms) | Client 1 MAD (ms) | geomean (ms) | Client 0 geomean (ms) | Client 1 geomean (ms) | harmonic (ms) | Client 0 harmonic (ms) | Client 1 harmonic (ms) | rms (ms) | Client 0 rms (ms) | Client 1 rms (ms) | trimean (ms) | Client 0 trimean (ms) | Client 1 trimean (ms) | midhinge (ms) | Client 0 midhinge (ms) | Client 1 midhinge (ms) | midrange (ms) | Client 0 midrange (ms) | Client 1 midrange (ms) |"))
        legacy = BenchmarkResult(
            name="legacy", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
        )
        parsed = json.loads(render_json([legacy], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(
            [b["p99_999_ms_by_client"] for b in series],
            [None])

    def test_csv_per_client_p99_999_per_second(self):
        # The client_0_p99_999_ms/client_1_p99_999_ms
        # columns are appended after the per-op p99.999
        # columns, so existing positions do not move; a
        # client that completed nothing that second reads
        # n/a, as does a result built before per-client
        # completion times were kept.
        result = BenchmarkResult(
            name="cinder", ops=100101, elapsed_s=2.5, errors=0,
            latencies_ns=([1_000_000] * 99980
                          + [10_000_000] * 10
                          + [30_000_000] * 9 + [100_000_000]
                          + [2_000_000] * 100 + [4_000_000]),
            times_s=[0.1] * 100100 + [2.3],
            times_by_client={0: [0.1] * 100000 + [2.3],
                             1: [0.5] * 100},
            latencies_by_client={
                0: [1_000_000] * 99980 + [10_000_000] * 10
                   + [30_000_000] * 9 + [100_000_000]
                   + [4_000_000],
                1: [2_000_000] * 100},
            error_times_s=[],
            error_times_by_client={0: [], 1: []},
        )
        text = render_csv([result])
        header = text.splitlines()[0]
        self.assertTrue(header.endswith(
            "client_0_p99_999_ms,client_1_p99_999_ms,iqr_ms,client_0_iqr_ms,client_1_iqr_ms,mad_ms,client_0_mad_ms,client_1_mad_ms,geomean_ms,client_0_geomean_ms,client_1_geomean_ms,harmonic_ms,client_0_harmonic_ms,client_1_harmonic_ms,rms_ms,client_0_rms_ms,client_1_rms_ms,trimean_ms,client_0_trimean_ms,client_1_trimean_ms,midhinge_ms,client_0_midhinge_ms,client_1_midhinge_ms,midrange_ms,client_0_midrange_ms,client_1_midrange_ms"),
            header)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual(
            [r["client_0_p99_999_ms"] for r in rows],
            ["30.000", "n/a", "4.000"])
        self.assertEqual(
            [r["client_1_p99_999_ms"] for r in rows],
            ["2.000", "n/a", "n/a"])
        legacy = BenchmarkResult(
            name="legacy", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
            error_times_by_client={0: []},
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([legacy]))))
        self.assertEqual(
            [r["client_0_p99_999_ms"] for r in rows], ["n/a"])

    def test_time_series_per_client_p99_9_in_reports(self):
        # Per-client per-second p99.9 splits each second's
        # shape between the p99 and the max by client in
        # JSON and Markdown alike: second 0 client 0 is
        # 1980 at 1 ms, 17 at 10 ms, 2 at 30 ms and one
        # 100 ms outlier (p99 1.000, p99.9 30.000, max
        # 100.000) while client 1 is 2000 at 2 ms (p99.9
        # 2.000), neither in the stall second 1 (n/a, not
        # 0.000), only client 0 (4 ms, p99.9 4.000) in
        # second 2. The per-client p99.9 columns follow
        # the per-op p99.9 columns. A result built before
        # per-client completion times were kept reads
        # null/n/a.
        result = BenchmarkResult(
            name="cinder", ops=4001, elapsed_s=2.5, errors=0,
            latencies_ns=([1_000_000] * 1980
                          + [10_000_000] * 17
                          + [30_000_000] * 2 + [100_000_000]
                          + [2_000_000] * 2000 + [4_000_000]),
            times_s=[0.1] * 4000 + [2.3],
            times_by_client={0: [0.1] * 2000 + [2.3],
                             1: [0.5] * 2000},
            latencies_by_client={
                0: [1_000_000] * 1980 + [10_000_000] * 17
                   + [30_000_000] * 2 + [100_000_000]
                   + [4_000_000],
                1: [2_000_000] * 2000},
            error_times_s=[],
            error_times_by_client={0: [], 1: []},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(
            [b["p99_9_ms_by_client"] for b in series],
            [{"0": 30.0, "1": 2.0},
             {"0": None, "1": None},
             {"0": 4.0, "1": None}])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn(
            "Client 0 p99.9 (ms) | Client 1 p99.9 (ms) | p99.99 (ms) | Client 0 p99.99 (ms) | Client 1 p99.99 (ms) |",
            text)
        self.assertTrue(
            [line for line in text.splitlines()
             if line.startswith("| Second")][0]
            .endswith(
                "Client 0 p99.9 (ms) | Client 1 p99.9 (ms) | p99.99 (ms) | Client 0 p99.99 (ms) | Client 1 p99.99 (ms) | p99.999 (ms) | Client 0 p99.999 (ms) | Client 1 p99.999 (ms) | IQR (ms) | Client 0 IQR (ms) | Client 1 IQR (ms) | MAD (ms) | Client 0 MAD (ms) | Client 1 MAD (ms) | geomean (ms) | Client 0 geomean (ms) | Client 1 geomean (ms) | harmonic (ms) | Client 0 harmonic (ms) | Client 1 harmonic (ms) | rms (ms) | Client 0 rms (ms) | Client 1 rms (ms) | trimean (ms) | Client 0 trimean (ms) | Client 1 trimean (ms) | midhinge (ms) | Client 0 midhinge (ms) | Client 1 midhinge (ms) | midrange (ms) | Client 0 midrange (ms) | Client 1 midrange (ms) |"))
        legacy = BenchmarkResult(
            name="legacy", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
        )
        parsed = json.loads(render_json([legacy], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(
            [b["p99_9_ms_by_client"] for b in series],
            [None])

    def test_csv_per_client_p99_9_per_second(self):
        # The client_0_p99_9_ms/client_1_p99_9_ms columns
        # are appended after the per-op p99.9 columns, so
        # existing positions do not move; a client that
        # completed nothing that second reads n/a, as
        # does a result built before per-client completion
        # times were kept.
        result = BenchmarkResult(
            name="cinder", ops=4001, elapsed_s=2.5, errors=0,
            latencies_ns=([1_000_000] * 1980
                          + [10_000_000] * 17
                          + [30_000_000] * 2 + [100_000_000]
                          + [2_000_000] * 2000 + [4_000_000]),
            times_s=[0.1] * 4000 + [2.3],
            times_by_client={0: [0.1] * 2000 + [2.3],
                             1: [0.5] * 2000},
            latencies_by_client={
                0: [1_000_000] * 1980 + [10_000_000] * 17
                   + [30_000_000] * 2 + [100_000_000]
                   + [4_000_000],
                1: [2_000_000] * 2000},
            error_times_s=[],
            error_times_by_client={0: [], 1: []},
        )
        text = render_csv([result])
        header = text.splitlines()[0]
        self.assertTrue(header.endswith(
            "p99_9_ms,client_0_p99_9_ms,client_1_p99_9_ms,p99_99_ms,client_0_p99_99_ms,client_1_p99_99_ms,p99_999_ms,client_0_p99_999_ms,client_1_p99_999_ms,iqr_ms,client_0_iqr_ms,client_1_iqr_ms,mad_ms,client_0_mad_ms,client_1_mad_ms,geomean_ms,client_0_geomean_ms,client_1_geomean_ms,harmonic_ms,client_0_harmonic_ms,client_1_harmonic_ms,rms_ms,client_0_rms_ms,client_1_rms_ms,trimean_ms,client_0_trimean_ms,client_1_trimean_ms,midhinge_ms,client_0_midhinge_ms,client_1_midhinge_ms,midrange_ms,client_0_midrange_ms,client_1_midrange_ms"),
            header)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual(
            [r["client_0_p99_9_ms"] for r in rows],
            ["30.000", "n/a", "4.000"])
        self.assertEqual(
            [r["client_1_p99_9_ms"] for r in rows],
            ["2.000", "n/a", "n/a"])
        legacy = BenchmarkResult(
            name="legacy", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
            error_times_by_client={0: []},
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([legacy]))))
        self.assertEqual(
            [r["client_0_p99_9_ms"] for r in rows], ["n/a"])

    def test_time_series_per_client_p5_in_reports(self):
        # Per-client per-second p5 splits each second's
        # shape between the min and the p10 by client in
        # JSON and Markdown alike: second 0 client 0 is 2
        # at 1 ms, 6 at 2 ms, 10 at 3 ms and 82 at 10 ms
        # (p5 2.000, p10 3.000) while client 1 is 100 at
        # 2 ms (p5 2.000), neither in the stall second 1
        # (n/a, not 0.000), only client 0 (4 ms, p5 4.000)
        # in second 2. The per-client p5 columns follow
        # the per-op p5 columns. A result built before
        # per-client completion times were kept reads
        # null/n/a.
        result = BenchmarkResult(
            name="cinder", ops=201, elapsed_s=2.5, errors=0,
            latencies_ns=([1_000_000] * 2
                          + [2_000_000] * 6
                          + [3_000_000] * 10
                          + [10_000_000] * 82
                          + [2_000_000] * 100 + [4_000_000]),
            times_s=[0.1] * 200 + [2.3],
            times_by_client={0: [0.1] * 100 + [2.3],
                             1: [0.5] * 100},
            latencies_by_client={
                0: [1_000_000] * 2 + [2_000_000] * 6
                   + [3_000_000] * 10
                   + [10_000_000] * 82 + [4_000_000],
                1: [2_000_000] * 100},
            error_times_s=[],
            error_times_by_client={0: [], 1: []},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["p5_ms_by_client"] for b in series],
                         [{"0": 2.0, "1": 2.0},
                          {"0": None, "1": None},
                          {"0": 4.0, "1": None}])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn(
            "Client 0 p5 (ms) | Client 1 p5 (ms) |", text)
        self.assertTrue(
            [line for line in text.splitlines()
             if line.startswith("| Second")][0]
            .endswith("p5 (ms) | Client 0 p5 (ms) | "
                      "Client 1 p5 (ms) | p1 (ms) | "
                      "Client 0 p1 (ms) | Client 1 p1 (ms) | p99.9 (ms) | Client 0 p99.9 (ms) | Client 1 p99.9 (ms) | p99.99 (ms) | Client 0 p99.99 (ms) | Client 1 p99.99 (ms) | p99.999 (ms) | Client 0 p99.999 (ms) | Client 1 p99.999 (ms) | IQR (ms) | Client 0 IQR (ms) | Client 1 IQR (ms) | MAD (ms) | Client 0 MAD (ms) | Client 1 MAD (ms) | geomean (ms) | Client 0 geomean (ms) | Client 1 geomean (ms) | harmonic (ms) | Client 0 harmonic (ms) | Client 1 harmonic (ms) | rms (ms) | Client 0 rms (ms) | Client 1 rms (ms) | trimean (ms) | Client 0 trimean (ms) | Client 1 trimean (ms) | midhinge (ms) | Client 0 midhinge (ms) | Client 1 midhinge (ms) | midrange (ms) | Client 0 midrange (ms) | Client 1 midrange (ms) |"))
        self.assertIn("2.000 | 2.000 |", text)
        legacy = BenchmarkResult(
            name="legacy", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
        )
        parsed = json.loads(render_json([legacy], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["p5_ms_by_client"] for b in series],
                         [None])

    def test_csv_per_client_p5_per_second(self):
        # The client_0_p5_ms/client_1_p5_ms columns are
        # appended after the per-op p5 columns, so
        # existing positions do not move; a client that
        # completed nothing that second reads n/a, as does
        # a result built before per-client completion
        # times were kept.
        result = BenchmarkResult(
            name="cinder", ops=201, elapsed_s=2.5, errors=0,
            latencies_ns=([1_000_000] * 2
                          + [2_000_000] * 6
                          + [3_000_000] * 10
                          + [10_000_000] * 82
                          + [2_000_000] * 100 + [4_000_000]),
            times_s=[0.1] * 200 + [2.3],
            times_by_client={0: [0.1] * 100 + [2.3],
                             1: [0.5] * 100},
            latencies_by_client={
                0: [1_000_000] * 2 + [2_000_000] * 6
                   + [3_000_000] * 10
                   + [10_000_000] * 82 + [4_000_000],
                1: [2_000_000] * 100},
            error_times_s=[],
            error_times_by_client={0: [], 1: []},
        )
        text = render_csv([result])
        header = text.splitlines()[0]
        self.assertTrue(header.endswith(
            "p5_ms,client_0_p5_ms,client_1_p5_ms,p1_ms,client_0_p1_ms,client_1_p1_ms,p99_9_ms,client_0_p99_9_ms,client_1_p99_9_ms,p99_99_ms,client_0_p99_99_ms,client_1_p99_99_ms,p99_999_ms,client_0_p99_999_ms,client_1_p99_999_ms,iqr_ms,client_0_iqr_ms,client_1_iqr_ms,mad_ms,client_0_mad_ms,client_1_mad_ms,geomean_ms,client_0_geomean_ms,client_1_geomean_ms,harmonic_ms,client_0_harmonic_ms,client_1_harmonic_ms,rms_ms,client_0_rms_ms,client_1_rms_ms,trimean_ms,client_0_trimean_ms,client_1_trimean_ms,midhinge_ms,client_0_midhinge_ms,client_1_midhinge_ms,midrange_ms,client_0_midrange_ms,client_1_midrange_ms"), header)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual([r["client_0_p5_ms"] for r in rows],
                         ["2.000", "n/a", "4.000"])
        self.assertEqual([r["client_1_p5_ms"] for r in rows],
                         ["2.000", "n/a", "n/a"])
        legacy = BenchmarkResult(
            name="legacy", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
            error_times_by_client={0: []},
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([legacy]))))
        self.assertEqual([r["client_0_p5_ms"] for r in rows],
                         ["n/a"])

    def test_time_series_per_client_p1_in_reports(self):
        # Per-client per-second p1 splits each second's
        # shape between the min and the p5 by client in
        # JSON and Markdown alike: second 0 client 0 is 2
        # at 1 ms, 6 at 2 ms, 10 at 3 ms and 82 at 10 ms
        # (p1 1.000, p5 2.000) while client 1 is 100 at
        # 2 ms (p1 2.000), neither in the stall second 1
        # (n/a, not 0.000), only client 0 (4 ms, p1 4.000)
        # in second 2. The per-client p1 columns follow
        # the per-op p1 columns. A result built before
        # per-client completion times were kept reads
        # null/n/a.
        result = BenchmarkResult(
            name="cinder", ops=201, elapsed_s=2.5, errors=0,
            latencies_ns=([1_000_000] * 2
                          + [2_000_000] * 6
                          + [3_000_000] * 10
                          + [10_000_000] * 82
                          + [2_000_000] * 100 + [4_000_000]),
            times_s=[0.1] * 200 + [2.3],
            times_by_client={0: [0.1] * 100 + [2.3],
                             1: [0.5] * 100},
            latencies_by_client={
                0: [1_000_000] * 2 + [2_000_000] * 6
                   + [3_000_000] * 10
                   + [10_000_000] * 82 + [4_000_000],
                1: [2_000_000] * 100},
            error_times_s=[],
            error_times_by_client={0: [], 1: []},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["p1_ms_by_client"] for b in series],
                         [{"0": 1.0, "1": 2.0},
                          {"0": None, "1": None},
                          {"0": 4.0, "1": None}])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn(
            "Client 0 p1 (ms) | Client 1 p1 (ms) |", text)
        self.assertTrue(
            [line for line in text.splitlines()
             if line.startswith("| Second")][0]
            .endswith("p1 (ms) | Client 0 p1 (ms) | "
                      "Client 1 p1 (ms) | p99.9 (ms) | Client 0 p99.9 (ms) | Client 1 p99.9 (ms) | p99.99 (ms) | Client 0 p99.99 (ms) | Client 1 p99.99 (ms) | p99.999 (ms) | Client 0 p99.999 (ms) | Client 1 p99.999 (ms) | IQR (ms) | Client 0 IQR (ms) | Client 1 IQR (ms) | MAD (ms) | Client 0 MAD (ms) | Client 1 MAD (ms) | geomean (ms) | Client 0 geomean (ms) | Client 1 geomean (ms) | harmonic (ms) | Client 0 harmonic (ms) | Client 1 harmonic (ms) | rms (ms) | Client 0 rms (ms) | Client 1 rms (ms) | trimean (ms) | Client 0 trimean (ms) | Client 1 trimean (ms) | midhinge (ms) | Client 0 midhinge (ms) | Client 1 midhinge (ms) | midrange (ms) | Client 0 midrange (ms) | Client 1 midrange (ms) |"))
        self.assertIn("1.000 | 2.000 |", text)
        legacy = BenchmarkResult(
            name="legacy", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
        )
        parsed = json.loads(render_json([legacy], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual([b["p1_ms_by_client"] for b in series],
                         [None])

    def test_csv_per_client_p1_per_second(self):
        # The client_0_p1_ms/client_1_p1_ms columns are
        # appended after the per-op p1 columns, so
        # existing positions do not move; a client that
        # completed nothing that second reads n/a, as does
        # a result built before per-client completion
        # times were kept.
        result = BenchmarkResult(
            name="cinder", ops=201, elapsed_s=2.5, errors=0,
            latencies_ns=([1_000_000] * 2
                          + [2_000_000] * 6
                          + [3_000_000] * 10
                          + [10_000_000] * 82
                          + [2_000_000] * 100 + [4_000_000]),
            times_s=[0.1] * 200 + [2.3],
            times_by_client={0: [0.1] * 100 + [2.3],
                             1: [0.5] * 100},
            latencies_by_client={
                0: [1_000_000] * 2 + [2_000_000] * 6
                   + [3_000_000] * 10
                   + [10_000_000] * 82 + [4_000_000],
                1: [2_000_000] * 100},
            error_times_s=[],
            error_times_by_client={0: [], 1: []},
        )
        text = render_csv([result])
        header = text.splitlines()[0]
        self.assertTrue(header.endswith(
            "p1_ms,client_0_p1_ms,client_1_p1_ms,p99_9_ms,client_0_p99_9_ms,client_1_p99_9_ms,p99_99_ms,client_0_p99_99_ms,client_1_p99_99_ms,p99_999_ms,client_0_p99_999_ms,client_1_p99_999_ms,iqr_ms,client_0_iqr_ms,client_1_iqr_ms,mad_ms,client_0_mad_ms,client_1_mad_ms,geomean_ms,client_0_geomean_ms,client_1_geomean_ms,harmonic_ms,client_0_harmonic_ms,client_1_harmonic_ms,rms_ms,client_0_rms_ms,client_1_rms_ms,trimean_ms,client_0_trimean_ms,client_1_trimean_ms,midhinge_ms,client_0_midhinge_ms,client_1_midhinge_ms,midrange_ms,client_0_midrange_ms,client_1_midrange_ms"), header)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual([r["client_0_p1_ms"] for r in rows],
                         ["1.000", "n/a", "4.000"])
        self.assertEqual([r["client_1_p1_ms"] for r in rows],
                         ["2.000", "n/a", "n/a"])
        legacy = BenchmarkResult(
            name="legacy", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            error_times_s=[],
            error_times_by_client={0: []},
        )
        rows = list(csv.DictReader(
            io.StringIO(render_csv([legacy]))))
        self.assertEqual([r["client_0_p1_ms"] for r in rows],
                         ["n/a"])

    def test_time_series_per_op_stddev_in_reports(self):
        # Per-op per-second stddev splits each second's
        # scatter by op in JSON and Markdown alike: second
        # 0 SETs are 50 at 1 ms and 50 at 11 ms (scattered,
        # stddev 5.000) while GETs are 99 at 1 ms plus one
        # 11 ms outlier (same spread, stddev 0.995),
        # neither in the stall second 1 (n/a, not 0.000),
        # only SET (4 ms, stddev 0.000) in second 2. The
        # per-op stddev columns follow the overall stddev
        # column.
        result = BenchmarkResult(
            name="cinder", ops=201, elapsed_s=2.5, errors=0,
            latencies_ns=([1_000_000] * 50
                          + [11_000_000] * 50
                          + [1_000_000] * 99
                          + [11_000_000] + [4_000_000]),
            times_s=[0.1] * 200 + [2.3],
            times_by_op={"SET": [0.1] * 100 + [2.3],
                         "GET": [0.5] * 100},
            latencies_by_op={
                "SET": [1_000_000] * 50 + [11_000_000] * 50
                       + [4_000_000],
                "GET": [1_000_000] * 99 + [11_000_000]},
            error_times_s=[], error_times_by_op={},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertAlmostEqual(
            series[0]["stddev_ms_by_op"]["SET"], 5.0)
        self.assertAlmostEqual(
            series[0]["stddev_ms_by_op"]["GET"],
            0.99498743710662)
        self.assertEqual(series[1]["stddev_ms_by_op"],
                         {"SET": None, "GET": None})
        self.assertEqual(series[2]["stddev_ms_by_op"],
                         {"SET": 0.0, "GET": None})
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn("stddev (ms) | SET stddev (ms) | "
                      "GET stddev (ms) |", text)
        self.assertIn("5.000 | 0.995 |", text)
        # Unknown/misaligned per-op data and an all-failure
        # op read null/n/a there, not a fabricated 0.000.
        old = BenchmarkResult(
            name="cinder", ops=2, elapsed_s=0.5, errors=1,
            latencies_ns=[1_000_000], times_s=[0.1],
            latencies_by_op={"SET": [1_000_000]},
            error_times_s=[0.2],
            error_times_by_op={"SET": [0.2]},
        )
        parsed = json.loads(render_json([old], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertIsNone(series[0]["stddev_ms_by_op"])
        text = render_markdown([old], _workload(), "kvbench")
        self.assertIn("SET stddev (ms) |", text)

    def test_csv_per_op_stddev_per_second(self):
        # The set_stddev_ms/get_stddev_ms columns are
        # appended after stddev_ms, so existing positions
        # do not move: second 0's scattered SET stddev
        # (5.000) reads apart from GET's outlier 0.995, the
        # stall second reads n/a per op (not 0.000), and
        # second 2 reads only SET.
        result = BenchmarkResult(
            name="cinder", ops=201, elapsed_s=2.5, errors=0,
            latencies_ns=([1_000_000] * 50
                          + [11_000_000] * 50
                          + [1_000_000] * 99
                          + [11_000_000] + [4_000_000]),
            times_s=[0.1] * 200 + [2.3],
            times_by_op={"SET": [0.1] * 100 + [2.3],
                         "GET": [0.5] * 100},
            latencies_by_op={
                "SET": [1_000_000] * 50 + [11_000_000] * 50
                       + [4_000_000],
                "GET": [1_000_000] * 99 + [11_000_000]},
            error_times_s=[], error_times_by_op={},
        )
        text = render_csv([result])
        header = text.splitlines()[0]
        self.assertTrue(header.endswith(
            "spread_ms,set_spread_ms,get_spread_ms,stddev_ms,"
            "set_stddev_ms,get_stddev_ms,p90_ms,set_p90_ms,get_p90_ms,p75_ms,set_p75_ms,get_p75_ms,p25_ms,set_p25_ms,get_p25_ms,p10_ms,set_p10_ms,get_p10_ms,p5_ms,set_p5_ms,get_p5_ms,p1_ms,set_p1_ms,get_p1_ms,p99_9_ms,set_p99_9_ms,get_p99_9_ms,p99_99_ms,set_p99_99_ms,get_p99_99_ms,p99_999_ms,set_p99_999_ms,get_p99_999_ms,iqr_ms,set_iqr_ms,get_iqr_ms,mad_ms,set_mad_ms,get_mad_ms,geomean_ms,set_geomean_ms,get_geomean_ms,harmonic_ms,set_harmonic_ms,get_harmonic_ms,rms_ms,set_rms_ms,get_rms_ms,trimean_ms,set_trimean_ms,get_trimean_ms,midhinge_ms,set_midhinge_ms,get_midhinge_ms,midrange_ms,set_midrange_ms,get_midrange_ms"), header)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual([r["set_stddev_ms"] for r in rows],
                         ["5.000", "n/a", "0.000"])
        self.assertEqual([r["get_stddev_ms"] for r in rows],
                         ["0.995", "n/a", "n/a"])


    def test_time_series_per_client_stddev_in_reports(self):
        # Per-client per-second stddev splits each second's
        # scatter by client in JSON and Markdown alike:
        # second 0 client 0 is 50 at 1 ms and 50 at 11 ms
        # (scattered, stddev 5.000) while client 1 is 99 at
        # 1 ms plus one 11 ms outlier (same spread, stddev
        # 0.995), neither in the stall second 1 (n/a, not
        # 0.000), only client 0 (4 ms, stddev 0.000) in
        # second 2. The per-client stddev columns follow
        # the per-op stddev columns, and each stddev is at
        # most half that client's spread.
        result = BenchmarkResult(
            name="cinder", ops=201, elapsed_s=2.5, errors=0,
            latencies_ns=([1_000_000] * 50
                          + [11_000_000] * 50
                          + [1_000_000] * 99
                          + [11_000_000] + [4_000_000]),
            times_s=[0.1] * 200 + [2.3],
            times_by_client={0: [0.1] * 100 + [2.3],
                             1: [0.5] * 100},
            latencies_by_client={
                0: [1_000_000] * 50 + [11_000_000] * 50
                   + [4_000_000],
                1: [1_000_000] * 99 + [11_000_000]},
            error_times_s=[], error_times_by_client={},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertAlmostEqual(
            series[0]["stddev_ms_by_client"]["0"], 5.0)
        self.assertAlmostEqual(
            series[0]["stddev_ms_by_client"]["1"],
            0.99498743710662)
        self.assertEqual(series[1]["stddev_ms_by_client"],
                         {"0": None, "1": None})
        self.assertEqual(series[2]["stddev_ms_by_client"],
                         {"0": 0.0, "1": None})
        for bucket in series:
            for client, stddev in \
                    bucket["stddev_ms_by_client"].items():
                if stddev is not None:
                    self.assertLessEqual(
                        stddev,
                        bucket["spread_ms_by_client"][client]
                        / 2 + 1e-9)
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn("Client 0 stddev (ms) | "
                      "Client 1 stddev (ms) |", text)
        self.assertIn("5.000 | 0.995 |", text)

    def test_time_series_per_client_stddev_unknown(self):
        old = BenchmarkResult(
            name="cinder", ops=2, elapsed_s=0.5, errors=1,
            latencies_ns=[1_000_000], times_s=[0.1],
            latencies_by_client={0: [1_000_000]},
            error_times_s=[0.2],
            error_times_by_client={0: [0.2]},
        )
        misaligned = BenchmarkResult(
            name="cinder", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            times_by_client={0: [0.1, 0.2]},
            latencies_by_client={0: [1_000_000]},
            error_times_s=[], error_times_by_client={},
        )
        for result in (old, misaligned):
            parsed = json.loads(render_json(
                [result], _workload(), "kvbench"))
            bucket = parsed["results"][0]["time_series"][0]
            self.assertIsNone(bucket["stddev_ms_by_client"])
            text = render_markdown([result], _workload(),
                                   "kvbench")
            self.assertIn("Client 0 stddev (ms) |", text)
            rows = list(csv.DictReader(
                io.StringIO(render_csv([result]))))
            self.assertEqual(rows[0]["client_0_stddev_ms"],
                             "n/a")
        dead = BenchmarkResult(
            name="cinder", ops=3, elapsed_s=3.5, errors=2,
            latencies_ns=[1_000_000], times_s=[0.1],
            times_by_client={1: [0.1]},
            latencies_by_client={1: [1_000_000]},
            error_times_s=[2.2, 2.9],
            error_times_by_client={0: [2.2, 2.9]},
        )
        parsed = json.loads(render_json([dead], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(series[0]["stddev_ms_by_client"],
                         {"1": 0.0})
        self.assertEqual(series[2]["stddev_ms_by_client"],
                         {"1": None})
        text = render_markdown([dead], _workload(), "kvbench")
        self.assertIn("Client 0 stddev (ms) | "
                      "Client 1 stddev (ms) |", text)
        self.assertIn("| 0.000 | n/a | n/a |", text)

    def test_csv_per_client_stddev_per_second(self):
        # The client_0_stddev_ms/client_1_stddev_ms columns
        # are appended after the per-op stddev columns, so
        # existing positions do not move: second 0's
        # scattered client 0 stddev (5.000) reads apart
        # from client 1's outlier 0.995, the stall second
        # reads n/a per client (not 0.000), and second 2
        # reads only client 0.
        result = BenchmarkResult(
            name="cinder", ops=201, elapsed_s=2.5, errors=0,
            latencies_ns=([1_000_000] * 50
                          + [11_000_000] * 50
                          + [1_000_000] * 99
                          + [11_000_000] + [4_000_000]),
            times_s=[0.1] * 200 + [2.3],
            times_by_client={0: [0.1] * 100 + [2.3],
                             1: [0.5] * 100},
            latencies_by_client={
                0: [1_000_000] * 50 + [11_000_000] * 50
                   + [4_000_000],
                1: [1_000_000] * 99 + [11_000_000]},
            error_times_s=[], error_times_by_client={},
        )
        text = render_csv([result])
        header = text.splitlines()[0]
        self.assertTrue(header.endswith(
            "stddev_ms,client_0_stddev_ms,"
            "client_1_stddev_ms,p90_ms,client_0_p90_ms,client_1_p90_ms,p75_ms,client_0_p75_ms,client_1_p75_ms,p25_ms,client_0_p25_ms,client_1_p25_ms,p10_ms,client_0_p10_ms,client_1_p10_ms,p5_ms,client_0_p5_ms,client_1_p5_ms,p1_ms,client_0_p1_ms,client_1_p1_ms,p99_9_ms,client_0_p99_9_ms,client_1_p99_9_ms,p99_99_ms,client_0_p99_99_ms,client_1_p99_99_ms,p99_999_ms,client_0_p99_999_ms,client_1_p99_999_ms,iqr_ms,client_0_iqr_ms,client_1_iqr_ms,mad_ms,client_0_mad_ms,client_1_mad_ms,geomean_ms,client_0_geomean_ms,client_1_geomean_ms,harmonic_ms,client_0_harmonic_ms,client_1_harmonic_ms,rms_ms,client_0_rms_ms,client_1_rms_ms,trimean_ms,client_0_trimean_ms,client_1_trimean_ms,midhinge_ms,client_0_midhinge_ms,client_1_midhinge_ms,midrange_ms,client_0_midrange_ms,client_1_midrange_ms"), header)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual([r["client_0_stddev_ms"] for r in rows],
                         ["5.000", "n/a", "0.000"])
        self.assertEqual([r["client_1_stddev_ms"] for r in rows],
                         ["0.995", "n/a", "n/a"])

    def test_time_series_per_op_min_in_reports(self):
        # Per-op per-second min splits each second's floor
        # by op in JSON and Markdown alike: second 0 SETs
        # are one 0.5 ms op, 49 at 1 ms, 49 at 10 ms plus
        # one 100 ms outlier (min 0.500, p50 1.000) while
        # GETs are 100 at 10 ms (floor slow too, min
        # 10.000), neither in the stall second 1 (n/a, not
        # 0.000), only SET (4 ms) in second 2. The per-op
        # min columns follow the overall min column, and
        # the smallest per-op min is the overall min.
        result = BenchmarkResult(
            name="cinder", ops=201, elapsed_s=2.5, errors=0,
            latencies_ns=([500_000] + [1_000_000] * 49
                          + [10_000_000] * 49
                          + [100_000_000]
                          + [10_000_000] * 100 + [4_000_000]),
            times_s=[0.1] * 200 + [2.3],
            times_by_op={"SET": [0.1] * 100 + [2.3],
                         "GET": [0.5] * 100},
            latencies_by_op={
                "SET": [500_000] + [1_000_000] * 49
                       + [10_000_000] * 49
                       + [100_000_000, 4_000_000],
                "GET": [10_000_000] * 100},
            error_times_s=[], error_times_by_op={},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(
            [b["min_ms_by_op"] for b in series],
            [{"SET": 0.5, "GET": 10.0},
             {"SET": None, "GET": None},
             {"SET": 4.0, "GET": None}])
        for bucket in series:
            present = [v for v in bucket["min_ms_by_op"].values()
                       if v is not None]
            if present:
                self.assertEqual(min(present), bucket["min_ms"])
            for op, minimum in bucket["min_ms_by_op"].items():
                if minimum is not None:
                    self.assertLessEqual(
                        minimum, bucket["p50_ms_by_op"][op])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn("min (ms) | SET min (ms) | "
                      "GET min (ms) |", text)
        self.assertIn("| 0.500 | 0.500 | 10.000 |", text)
        self.assertIn("| 0.000 | n/a | n/a |", text)
        self.assertIn("| 4.000 | 4.000 | n/a |", text)

    def test_time_series_per_op_min_unknown_and_all_failure(self):
        old = BenchmarkResult(
            name="cinder", ops=2, elapsed_s=0.5, errors=1,
            latencies_ns=[1_000_000], times_s=[0.1],
            latencies_by_op={"SET": [1_000_000]},
            error_times_s=[0.2],
            error_times_by_op={"SET": [0.2]},
        )
        misaligned = BenchmarkResult(
            name="cinder", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            times_by_op={"SET": [0.1, 0.2]},
            latencies_by_op={"SET": [1_000_000]},
            error_times_s=[], error_times_by_op={},
        )
        for result in (old, misaligned):
            parsed = json.loads(render_json(
                [result], _workload(), "kvbench"))
            bucket = parsed["results"][0]["time_series"][0]
            self.assertIsNone(bucket["min_ms_by_op"])
            text = render_markdown([result], _workload(),
                                   "kvbench")
            self.assertIn("SET min (ms) |", text)
            rows = list(csv.DictReader(
                io.StringIO(render_csv([result]))))
            self.assertEqual(rows[0]["set_min_ms"], "n/a")
        dead = BenchmarkResult(
            name="cinder", ops=3, elapsed_s=3.5, errors=2,
            latencies_ns=[1_000_000], times_s=[0.1],
            times_by_op={"GET": [0.1]},
            latencies_by_op={"GET": [1_000_000]},
            error_times_s=[2.2, 2.9],
            error_times_by_op={"SET": [2.2, 2.9]},
        )
        parsed = json.loads(render_json([dead], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(series[0]["min_ms_by_op"],
                         {"GET": 1.0})
        self.assertEqual(series[2]["min_ms_by_op"],
                         {"GET": None})
        text = render_markdown([dead], _workload(), "kvbench")
        self.assertIn("SET min (ms) | GET min (ms) |", text)
        self.assertIn("| 0.000 | n/a | n/a |", text)

    def test_csv_per_op_min_per_second(self):
        # The set_min_ms/get_min_ms columns are appended
        # after min_ms, so existing positions do not move:
        # second 0's SET floor (0.500) reads apart from
        # GET's (10.000) and the smallest is min_ms, the
        # stall second reads n/a per op (not 0.000), and
        # second 2 reads only SET.
        result = BenchmarkResult(
            name="cinder", ops=201, elapsed_s=2.5, errors=0,
            latencies_ns=([500_000] + [1_000_000] * 49
                          + [10_000_000] * 49
                          + [100_000_000]
                          + [10_000_000] * 100 + [4_000_000]),
            times_s=[0.1] * 200 + [2.3],
            times_by_op={"SET": [0.1] * 100 + [2.3],
                         "GET": [0.5] * 100},
            latencies_by_op={
                "SET": [500_000] + [1_000_000] * 49
                       + [10_000_000] * 49
                       + [100_000_000, 4_000_000],
                "GET": [10_000_000] * 100},
            error_times_s=[], error_times_by_op={},
        )
        text = render_csv([result])
        header = text.splitlines()[0]
        self.assertTrue(header.endswith(
            "min_ms,set_min_ms,get_min_ms,spread_ms,set_spread_ms,get_spread_ms,stddev_ms,set_stddev_ms,get_stddev_ms,p90_ms,set_p90_ms,get_p90_ms,p75_ms,set_p75_ms,get_p75_ms,p25_ms,set_p25_ms,get_p25_ms,p10_ms,set_p10_ms,get_p10_ms,p5_ms,set_p5_ms,get_p5_ms,p1_ms,set_p1_ms,get_p1_ms,p99_9_ms,set_p99_9_ms,get_p99_9_ms,p99_99_ms,set_p99_99_ms,get_p99_99_ms,p99_999_ms,set_p99_999_ms,get_p99_999_ms,iqr_ms,set_iqr_ms,get_iqr_ms,mad_ms,set_mad_ms,get_mad_ms,geomean_ms,set_geomean_ms,get_geomean_ms,harmonic_ms,set_harmonic_ms,get_harmonic_ms,rms_ms,set_rms_ms,get_rms_ms,trimean_ms,set_trimean_ms,get_trimean_ms,midhinge_ms,set_midhinge_ms,get_midhinge_ms,midrange_ms,set_midrange_ms,get_midrange_ms"), header)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual([r["set_min_ms"] for r in rows],
                         ["0.500", "n/a", "4.000"])
        self.assertEqual([r["get_min_ms"] for r in rows],
                         ["10.000", "n/a", "n/a"])
        self.assertEqual([r["min_ms"] for r in rows],
                         ["0.500", "0.000", "4.000"])

    def test_time_series_per_client_min_in_reports(self):
        # Per-client per-second min splits each second's
        # floor by client in JSON and Markdown alike:
        # client 0 in second 0 is one 0.5 ms op, 49 at
        # 1 ms, 49 at 10 ms plus one 100 ms outlier (min
        # 0.500, p50 1.000) while client 1 is 100 at 10 ms
        # (floor slow too, min 10.000), neither in the
        # stall second 1 (n/a, not 0.000), only client 0
        # (4 ms) in second 2. The per-client min columns
        # follow the per-op min columns, and the smallest
        # per-client min is the overall min.
        result = BenchmarkResult(
            name="cinder", ops=201, elapsed_s=2.5, errors=0,
            latencies_ns=([500_000] + [1_000_000] * 49
                          + [10_000_000] * 49
                          + [100_000_000]
                          + [10_000_000] * 100 + [4_000_000]),
            times_s=[0.1] * 200 + [2.3],
            times_by_client={0: [0.1] * 100 + [2.3],
                             1: [0.5] * 100},
            latencies_by_client={
                0: [500_000] + [1_000_000] * 49
                   + [10_000_000] * 49
                   + [100_000_000, 4_000_000],
                1: [10_000_000] * 100},
            error_times_s=[], error_times_by_client={},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(
            [b["min_ms_by_client"] for b in series],
            [{"0": 0.5, "1": 10.0},
             {"0": None, "1": None},
             {"0": 4.0, "1": None}])
        for bucket in series:
            present = [v for v in
                       bucket["min_ms_by_client"].values()
                       if v is not None]
            if present:
                self.assertEqual(min(present), bucket["min_ms"])
            for client, minimum in \
                    bucket["min_ms_by_client"].items():
                if minimum is not None:
                    self.assertLessEqual(
                        minimum,
                        bucket["p50_ms_by_client"][client])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn("Client 0 min (ms) | "
                      "Client 1 min (ms) |", text)
        self.assertIn("| 0.500 | 10.000 |", text)
        self.assertIn("| n/a | n/a |", text)
        self.assertIn("| 4.000 | n/a |", text)

    def test_time_series_per_client_min_unknown_all_failure(self):
        old = BenchmarkResult(
            name="cinder", ops=2, elapsed_s=0.5, errors=1,
            latencies_ns=[1_000_000], times_s=[0.1],
            latencies_by_client={0: [1_000_000]},
            error_times_s=[0.2],
            error_times_by_client={0: [0.2]},
        )
        misaligned = BenchmarkResult(
            name="cinder", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            times_by_client={0: [0.1, 0.2]},
            latencies_by_client={0: [1_000_000]},
            error_times_s=[], error_times_by_client={},
        )
        for result in (old, misaligned):
            parsed = json.loads(render_json(
                [result], _workload(), "kvbench"))
            bucket = parsed["results"][0]["time_series"][0]
            self.assertIsNone(bucket["min_ms_by_client"])
            text = render_markdown([result], _workload(),
                                   "kvbench")
            self.assertIn("Client 0 min (ms) |", text)
            rows = list(csv.DictReader(
                io.StringIO(render_csv([result]))))
            self.assertEqual(rows[0]["client_0_min_ms"], "n/a")
        dead = BenchmarkResult(
            name="cinder", ops=3, elapsed_s=3.5, errors=2,
            latencies_ns=[1_000_000], times_s=[0.1],
            times_by_client={1: [0.1]},
            latencies_by_client={1: [1_000_000]},
            error_times_s=[2.2, 2.9],
            error_times_by_client={0: [2.2, 2.9]},
        )
        parsed = json.loads(render_json([dead], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(series[0]["min_ms_by_client"],
                         {"1": 1.0})
        self.assertEqual(series[2]["min_ms_by_client"],
                         {"1": None})
        text = render_markdown([dead], _workload(), "kvbench")
        self.assertIn("Client 0 min (ms) | "
                      "Client 1 min (ms) |", text)
        self.assertIn("| n/a | 1.000 |", text)
        self.assertIn("| 0.000 | n/a | n/a |", text)

    def test_csv_per_client_min_per_second(self):
        # The client_0_min_ms/client_1_min_ms columns are
        # appended after the per-op min columns, so
        # existing positions do not move: second 0's
        # client 0 floor (0.500) reads apart from client
        # 1's (10.000) and the smallest is min_ms, the
        # stall second reads n/a per client (not 0.000),
        # and second 2 reads only client 0.
        result = BenchmarkResult(
            name="cinder", ops=201, elapsed_s=2.5, errors=0,
            latencies_ns=([500_000] + [1_000_000] * 49
                          + [10_000_000] * 49
                          + [100_000_000]
                          + [10_000_000] * 100 + [4_000_000]),
            times_s=[0.1] * 200 + [2.3],
            times_by_client={0: [0.1] * 100 + [2.3],
                             1: [0.5] * 100},
            latencies_by_client={
                0: [500_000] + [1_000_000] * 49
                   + [10_000_000] * 49
                   + [100_000_000, 4_000_000],
                1: [10_000_000] * 100},
            error_times_s=[], error_times_by_client={},
        )
        text = render_csv([result])
        header = text.splitlines()[0]
        self.assertTrue(header.endswith(
            "min_ms,client_0_min_ms,client_1_min_ms,spread_ms,client_0_spread_ms,client_1_spread_ms,stddev_ms,client_0_stddev_ms,client_1_stddev_ms,p90_ms,client_0_p90_ms,client_1_p90_ms,p75_ms,client_0_p75_ms,client_1_p75_ms,p25_ms,client_0_p25_ms,client_1_p25_ms,p10_ms,client_0_p10_ms,client_1_p10_ms,p5_ms,client_0_p5_ms,client_1_p5_ms,p1_ms,client_0_p1_ms,client_1_p1_ms,p99_9_ms,client_0_p99_9_ms,client_1_p99_9_ms,p99_99_ms,client_0_p99_99_ms,client_1_p99_99_ms,p99_999_ms,client_0_p99_999_ms,client_1_p99_999_ms,iqr_ms,client_0_iqr_ms,client_1_iqr_ms,mad_ms,client_0_mad_ms,client_1_mad_ms,geomean_ms,client_0_geomean_ms,client_1_geomean_ms,harmonic_ms,client_0_harmonic_ms,client_1_harmonic_ms,rms_ms,client_0_rms_ms,client_1_rms_ms,trimean_ms,client_0_trimean_ms,client_1_trimean_ms,midhinge_ms,client_0_midhinge_ms,client_1_midhinge_ms,midrange_ms,client_0_midrange_ms,client_1_midrange_ms"), header)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual([r["client_0_min_ms"] for r in rows],
                         ["0.500", "n/a", "4.000"])
        self.assertEqual([r["client_1_min_ms"] for r in rows],
                         ["10.000", "n/a", "n/a"])
        self.assertEqual([r["min_ms"] for r in rows],
                         ["0.500", "0.000", "4.000"])

    def test_time_series_per_op_spread_in_reports(self):
        # Per-op per-second spread splits each second's
        # widening by op in JSON and Markdown alike:
        # second 0 SETs run 0.5 ms to a 100 ms outlier
        # (spread 99.500) while GETs are 100 at 10 ms
        # (tight, spread 0.000 despite the high floor),
        # neither in the stall second 1 (n/a, not 0.000),
        # only a lone SET (4 ms, spread 0.000) in second
        # 2. The per-op spread columns follow the overall
        # spread column, and each is that op's max minus
        # its min.
        result = BenchmarkResult(
            name="cinder", ops=201, elapsed_s=2.5, errors=0,
            latencies_ns=([500_000] + [1_000_000] * 49
                          + [10_000_000] * 49
                          + [100_000_000]
                          + [10_000_000] * 100 + [4_000_000]),
            times_s=[0.1] * 200 + [2.3],
            times_by_op={"SET": [0.1] * 100 + [2.3],
                         "GET": [0.5] * 100},
            latencies_by_op={
                "SET": [500_000] + [1_000_000] * 49
                       + [10_000_000] * 49
                       + [100_000_000, 4_000_000],
                "GET": [10_000_000] * 100},
            error_times_s=[], error_times_by_op={},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(
            [b["spread_ms_by_op"] for b in series],
            [{"SET": 99.5, "GET": 0.0},
             {"SET": None, "GET": None},
             {"SET": 0.0, "GET": None}])
        for bucket in series:
            for op, spread in bucket["spread_ms_by_op"].items():
                if spread is not None:
                    self.assertAlmostEqual(
                        spread,
                        bucket["max_ms_by_op"][op]
                        - bucket["min_ms_by_op"][op])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn("spread (ms) | SET spread (ms) | "
                      "GET spread (ms) |", text)
        self.assertIn("| 99.500 | 99.500 | 0.000 |", text)
        self.assertIn("| 0.000 | n/a | n/a |", text)
        self.assertIn("| 0.000 | 0.000 | n/a |", text)

    def test_time_series_per_op_spread_unknown_all_failure(self):
        old = BenchmarkResult(
            name="cinder", ops=2, elapsed_s=0.5, errors=1,
            latencies_ns=[1_000_000], times_s=[0.1],
            latencies_by_op={"SET": [1_000_000]},
            error_times_s=[0.2],
            error_times_by_op={"SET": [0.2]},
        )
        misaligned = BenchmarkResult(
            name="cinder", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            times_by_op={"SET": [0.1, 0.2]},
            latencies_by_op={"SET": [1_000_000]},
            error_times_s=[], error_times_by_op={},
        )
        for result in (old, misaligned):
            parsed = json.loads(render_json(
                [result], _workload(), "kvbench"))
            bucket = parsed["results"][0]["time_series"][0]
            self.assertIsNone(bucket["spread_ms_by_op"])
            text = render_markdown([result], _workload(),
                                   "kvbench")
            self.assertIn("SET spread (ms) |", text)
            rows = list(csv.DictReader(
                io.StringIO(render_csv([result]))))
            self.assertEqual(rows[0]["set_spread_ms"], "n/a")
        dead = BenchmarkResult(
            name="cinder", ops=3, elapsed_s=3.5, errors=2,
            latencies_ns=[1_000_000], times_s=[0.1],
            times_by_op={"GET": [0.1]},
            latencies_by_op={"GET": [1_000_000]},
            error_times_s=[2.2, 2.9],
            error_times_by_op={"SET": [2.2, 2.9]},
        )
        parsed = json.loads(render_json([dead], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(series[0]["spread_ms_by_op"],
                         {"GET": 0.0})
        self.assertEqual(series[2]["spread_ms_by_op"],
                         {"GET": None})
        text = render_markdown([dead], _workload(), "kvbench")
        self.assertIn("SET spread (ms) | GET spread (ms) |",
                      text)
        self.assertIn("| 0.000 | n/a | n/a |", text)

    def test_csv_per_op_spread_per_second(self):
        # The set_spread_ms/get_spread_ms columns are
        # appended after spread_ms, so existing positions
        # do not move: second 0's SET spread (99.500)
        # reads apart from GET's tight 0.000, the stall
        # second reads n/a per op (not 0.000), and second
        # 2 reads only SET.
        result = BenchmarkResult(
            name="cinder", ops=201, elapsed_s=2.5, errors=0,
            latencies_ns=([500_000] + [1_000_000] * 49
                          + [10_000_000] * 49
                          + [100_000_000]
                          + [10_000_000] * 100 + [4_000_000]),
            times_s=[0.1] * 200 + [2.3],
            times_by_op={"SET": [0.1] * 100 + [2.3],
                         "GET": [0.5] * 100},
            latencies_by_op={
                "SET": [500_000] + [1_000_000] * 49
                       + [10_000_000] * 49
                       + [100_000_000, 4_000_000],
                "GET": [10_000_000] * 100},
            error_times_s=[], error_times_by_op={},
        )
        text = render_csv([result])
        header = text.splitlines()[0]
        self.assertTrue(header.endswith(
            "spread_ms,set_spread_ms,get_spread_ms,stddev_ms,set_stddev_ms,get_stddev_ms,p90_ms,set_p90_ms,get_p90_ms,p75_ms,set_p75_ms,get_p75_ms,p25_ms,set_p25_ms,get_p25_ms,p10_ms,set_p10_ms,get_p10_ms,p5_ms,set_p5_ms,get_p5_ms,p1_ms,set_p1_ms,get_p1_ms,p99_9_ms,set_p99_9_ms,get_p99_9_ms,p99_99_ms,set_p99_99_ms,get_p99_99_ms,p99_999_ms,set_p99_999_ms,get_p99_999_ms,iqr_ms,set_iqr_ms,get_iqr_ms,mad_ms,set_mad_ms,get_mad_ms,geomean_ms,set_geomean_ms,get_geomean_ms,harmonic_ms,set_harmonic_ms,get_harmonic_ms,rms_ms,set_rms_ms,get_rms_ms,trimean_ms,set_trimean_ms,get_trimean_ms,midhinge_ms,set_midhinge_ms,get_midhinge_ms,midrange_ms,set_midrange_ms,get_midrange_ms"), header)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual([r["set_spread_ms"] for r in rows],
                         ["99.500", "n/a", "0.000"])
        self.assertEqual([r["get_spread_ms"] for r in rows],
                         ["0.000", "n/a", "n/a"])
        self.assertEqual([r["spread_ms"] for r in rows],
                         ["99.500", "0.000", "0.000"])

    def test_time_series_per_client_spread_in_reports(self):
        # Per-client per-second spread splits each second's
        # widening by client in JSON and Markdown alike:
        # second 0 client 0 runs 0.5 ms to a 100 ms outlier
        # (spread 99.500) while client 1 is 100 at 10 ms
        # (tight, spread 0.000 despite the high floor),
        # neither in the stall second 1 (n/a, not 0.000),
        # only a lone client-0 op (4 ms, spread 0.000) in
        # second 2. The per-client spread columns follow
        # the overall spread column, and each is that
        # client's max minus its min.
        result = BenchmarkResult(
            name="cinder", ops=201, elapsed_s=2.5, errors=0,
            latencies_ns=([500_000] + [1_000_000] * 49
                          + [10_000_000] * 49
                          + [100_000_000]
                          + [10_000_000] * 100 + [4_000_000]),
            times_s=[0.1] * 200 + [2.3],
            times_by_client={0: [0.1] * 100 + [2.3],
                             1: [0.5] * 100},
            latencies_by_client={
                0: [500_000] + [1_000_000] * 49
                   + [10_000_000] * 49
                   + [100_000_000, 4_000_000],
                1: [10_000_000] * 100},
            error_times_s=[], error_times_by_client={},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(
            [b["spread_ms_by_client"] for b in series],
            [{"0": 99.5, "1": 0.0},
             {"0": None, "1": None},
             {"0": 0.0, "1": None}])
        for bucket in series:
            for client, spread in \
                    bucket["spread_ms_by_client"].items():
                if spread is not None:
                    self.assertAlmostEqual(
                        spread,
                        bucket["max_ms_by_client"][client]
                        - bucket["min_ms_by_client"][client])
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn("spread (ms) | Client 0 spread (ms) | "
                      "Client 1 spread (ms) |", text)
        self.assertIn("| 99.500 | 99.500 | 0.000 |", text)
        self.assertIn("| 0.000 | n/a | n/a |", text)
        self.assertIn("| 0.000 | 0.000 | n/a |", text)

    def test_time_series_per_client_spread_unknown(self):
        old = BenchmarkResult(
            name="cinder", ops=2, elapsed_s=0.5, errors=1,
            latencies_ns=[1_000_000], times_s=[0.1],
            latencies_by_client={0: [1_000_000]},
            error_times_s=[0.2],
            error_times_by_client={0: [0.2]},
        )
        misaligned = BenchmarkResult(
            name="cinder", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
            times_by_client={0: [0.1, 0.2]},
            latencies_by_client={0: [1_000_000]},
            error_times_s=[], error_times_by_client={},
        )
        for result in (old, misaligned):
            parsed = json.loads(render_json(
                [result], _workload(), "kvbench"))
            bucket = parsed["results"][0]["time_series"][0]
            self.assertIsNone(bucket["spread_ms_by_client"])
            text = render_markdown([result], _workload(),
                                   "kvbench")
            self.assertIn("Client 0 spread (ms) |", text)
            rows = list(csv.DictReader(
                io.StringIO(render_csv([result]))))
            self.assertEqual(rows[0]["client_0_spread_ms"],
                             "n/a")
        dead = BenchmarkResult(
            name="cinder", ops=3, elapsed_s=3.5, errors=2,
            latencies_ns=[1_000_000], times_s=[0.1],
            times_by_client={1: [0.1]},
            latencies_by_client={1: [1_000_000]},
            error_times_s=[2.2, 2.9],
            error_times_by_client={0: [2.2, 2.9]},
        )
        parsed = json.loads(render_json([dead], _workload(),
                                        "kvbench"))
        series = parsed["results"][0]["time_series"]
        self.assertEqual(series[0]["spread_ms_by_client"],
                         {"1": 0.0})
        self.assertEqual(series[2]["spread_ms_by_client"],
                         {"1": None})
        text = render_markdown([dead], _workload(), "kvbench")
        self.assertIn("Client 0 spread (ms) | "
                      "Client 1 spread (ms) |", text)
        self.assertIn("| 0.000 | n/a | n/a |", text)

    def test_csv_per_client_spread_per_second(self):
        # The client_0_spread_ms/client_1_spread_ms columns
        # are appended after the per-op spread columns, so
        # existing positions do not move: second 0's
        # client 0 spread (99.500) reads apart from client
        # 1's tight 0.000, the stall second reads n/a per
        # client (not 0.000), and second 2 reads only
        # client 0.
        result = BenchmarkResult(
            name="cinder", ops=201, elapsed_s=2.5, errors=0,
            latencies_ns=([500_000] + [1_000_000] * 49
                          + [10_000_000] * 49
                          + [100_000_000]
                          + [10_000_000] * 100 + [4_000_000]),
            times_s=[0.1] * 200 + [2.3],
            times_by_client={0: [0.1] * 100 + [2.3],
                             1: [0.5] * 100},
            latencies_by_client={
                0: [500_000] + [1_000_000] * 49
                   + [10_000_000] * 49
                   + [100_000_000, 4_000_000],
                1: [10_000_000] * 100},
            error_times_s=[], error_times_by_client={},
        )
        text = render_csv([result])
        header = text.splitlines()[0]
        self.assertTrue(header.endswith(
            "spread_ms,client_0_spread_ms,"
            "client_1_spread_ms,stddev_ms,client_0_stddev_ms,client_1_stddev_ms,p90_ms,client_0_p90_ms,client_1_p90_ms,p75_ms,client_0_p75_ms,client_1_p75_ms,p25_ms,client_0_p25_ms,client_1_p25_ms,p10_ms,client_0_p10_ms,client_1_p10_ms,p5_ms,client_0_p5_ms,client_1_p5_ms,p1_ms,client_0_p1_ms,client_1_p1_ms,p99_9_ms,client_0_p99_9_ms,client_1_p99_9_ms,p99_99_ms,client_0_p99_99_ms,client_1_p99_99_ms,p99_999_ms,client_0_p99_999_ms,client_1_p99_999_ms,iqr_ms,client_0_iqr_ms,client_1_iqr_ms,mad_ms,client_0_mad_ms,client_1_mad_ms,geomean_ms,client_0_geomean_ms,client_1_geomean_ms,harmonic_ms,client_0_harmonic_ms,client_1_harmonic_ms,rms_ms,client_0_rms_ms,client_1_rms_ms,trimean_ms,client_0_trimean_ms,client_1_trimean_ms,midhinge_ms,client_0_midhinge_ms,client_1_midhinge_ms,midrange_ms,client_0_midrange_ms,client_1_midrange_ms"), header)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual([r["client_0_spread_ms"] for r in rows],
                         ["99.500", "n/a", "0.000"])
        self.assertEqual([r["client_1_spread_ms"] for r in rows],
                         ["0.000", "n/a", "n/a"])
        self.assertEqual([r["spread_ms"] for r in rows],
                         ["99.500", "0.000", "0.000"])

    def test_write_csv_round_trip(self):
        import os
        import tempfile
        result = BenchmarkResult(
            name="cinder", ops=1, elapsed_s=0.5, errors=0,
            latencies_ns=[1_000_000], times_s=[0.1],
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "timeseries.csv")
            self.assertEqual(write_csv([result], path),
                             render_csv([result]))
            with open(path, encoding="utf-8", newline="") as f:
                rows = list(csv.DictReader(f))
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["backend"], "cinder")

    def test_per_op_in_json(self):
        parsed = json.loads(render_json([_result_with_per_op()],
                                        _workload(), "kvbench"))
        per_op = parsed["results"][0]["per_op"]
        self.assertEqual(per_op["SET"]["count"], 60)
        self.assertAlmostEqual(per_op["SET"]["mean_ms"], 0.1)
        self.assertAlmostEqual(per_op["SET"]["ops_per_sec"], 6_000)
        self.assertEqual(per_op["GET"]["count"], 40)
        self.assertAlmostEqual(per_op["GET"]["mean_ms"], 0.2)
        self.assertAlmostEqual(per_op["GET"]["ops_per_sec"], 4_000)
        self.assertNotIn("INCR", per_op)  # never ran: left out

    def test_per_op_in_markdown(self):
        text = render_markdown([_result_with_per_op()], _workload(),
                               "kvbench")
        self.assertIn("## Per-operation stats", text)
        self.assertIn(
            "Per-operation stats — cinder (127.0.0.1:6379)", text)
        self.assertIn("| Op | Ops | Ops/sec | Mean (ms) | p50 (ms) | "
                      "p95 (ms) | p99 (ms) | Errors |", text)
        self.assertIn("| SET | 60 | 6,000 | 0.100 |", text)
        self.assertIn("| GET | 40 | 4,000 | 0.200 |", text)
        self.assertNotIn("| INCR |", text)

    def test_per_op_errors_in_json_and_markdown(self):
        # A result whose SETs failed 3 times carries the count on
        # the SET entry in JSON and in the per-op table's Errors
        # column, with 0 on the op that never failed — so a run
        # with errors shows which op failed.
        result = BenchmarkResult(
            name="cinder (127.0.0.1:6379)",
            ops=100,
            elapsed_s=0.01,
            errors=3,
            latencies_ns=[100_000] * 60 + [200_000] * 40,
            latencies_by_op={
                "SET": [100_000] * 60,
                "GET": [200_000] * 40,
            },
            errors_by_op={"SET": 3},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        per_op = parsed["results"][0]["per_op"]
        self.assertEqual(per_op["SET"]["errors"], 3)
        self.assertEqual(per_op["GET"]["errors"], 0)
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn("| SET | 60 | 6,000 | 0.100 | 0.100 | 0.100 | "
                      "0.100 | 3 |", text)
        self.assertIn("| GET | 40 | 4,000 | 0.200 | 0.200 | 0.200 | "
                      "0.200 | 0 |", text)

    def test_error_only_op_in_json_and_markdown(self):
        # A result whose SETs all failed carries SET in the
        # per-op split with 0 ops, 0 ops/sec, null latencies and
        # the failed attempts — in JSON as nulls, in the Markdown
        # table as "-" cells with the error count — so the run
        # still names the op that failed instead of only the
        # run's total.
        result = BenchmarkResult(
            name="cinder (127.0.0.1:6379)",
            ops=80,
            elapsed_s=0.01,
            errors=40,
            latencies_ns=[200_000] * 40,
            latencies_by_op={"GET": [200_000] * 40},
            errors_by_op={"SET": 40},
        )
        parsed = json.loads(render_json([result], _workload(),
                                        "kvbench"))
        per_op = parsed["results"][0]["per_op"]
        self.assertEqual(per_op["SET"]["count"], 0)
        self.assertEqual(per_op["SET"]["ops_per_sec"], 0.0)
        for field in ("mean_ms", "p50_ms", "p95_ms", "p99_ms",
                      "min_ms", "max_ms"):
            self.assertIsNone(per_op["SET"][field])
        self.assertEqual(per_op["SET"]["errors"], 40)
        text = render_markdown([result], _workload(), "kvbench")
        self.assertIn("| SET | 0 | 0 | - | - | - | - | 40 |", text)
        self.assertIn("| GET | 40 | 4,000 | 0.200 | 0.200 | 0.200 | "
                      "0.200 | 0 |", text)

    def test_repeat_spread_without_per_op_p99_renders(self):
        # A repeated run whose SET failed every attempt in every
        # run carries no p99 spread for SET: the spread table
        # still renders its ops/sec row and skips the p99 row
        # instead of crashing on the missing figure.
        from kvbench.report import _repeat_spread_lines
        from kvbench.stats import spread_summary

        result = BenchmarkResult(
            name="cinder (127.0.0.1:6379)",
            ops=80,
            elapsed_s=0.01,
            errors=40,
            latencies_ns=[200_000] * 40,
            latencies_by_op={"GET": [200_000] * 40},
            errors_by_op={"SET": 40},
        )
        result.repeat_spread = {
            "overall": {
                "ops_per_sec": spread_summary([8_000.0, 8_000.0]),
                "p99_ms": spread_summary([0.2, 0.2]),
            },
            "per_op": {
                "GET": {
                    "ops_per_sec": spread_summary([4_000.0, 4_000.0]),
                    "p99_ms": spread_summary([0.2, 0.2]),
                },
                "SET": {
                    "ops_per_sec": spread_summary([0.0, 0.0]),
                },
            },
        }
        text = "\n".join(_repeat_spread_lines(result))
        self.assertIn("| SET ops/sec | 0 | 0 | 0 | 0 |", text)
        self.assertNotIn("| SET p99 (ms) |", text)
        self.assertIn("| GET p99 (ms) | 0.200 |", text)

    def test_per_op_absent_without_split(self):
        # Results built without per-op latencies (e.g. older callers)
        # render no per-op section and an empty split in JSON.
        parsed = json.loads(render_json([_result()], _workload(),
                                        "kvbench"))
        self.assertEqual(parsed["results"][0]["per_op"], {})
        text = render_markdown([_result()], _workload(), "kvbench")
        self.assertNotIn("## Per-operation stats", text)

    def test_hot_keys_in_json(self):
        parsed = json.loads(render_json([_result_with_per_key()],
                                        _workload(), "kvbench"))
        self.assertEqual(parsed["workload"]["hot_keys"], 5)
        hot = parsed["results"][0]["hot_keys"]
        self.assertEqual(len(hot), 3)
        # Ordered by access count: kvbench:0 (40) first, then the
        # two 30-op keys in key order.
        self.assertEqual(hot[0]["key"], "kvbench:0")
        self.assertEqual(hot[0]["count"], 40)
        self.assertAlmostEqual(hot[0]["mean_ms"], 0.1)
        self.assertEqual(hot[1]["key"], "kvbench:1")
        self.assertAlmostEqual(hot[1]["mean_ms"], 0.2)
        self.assertEqual(hot[2]["key"], "kvbench:2")

    def test_hot_keys_in_markdown(self):
        text = render_markdown([_result_with_per_key()], _workload(),
                               "kvbench")
        self.assertIn("## Per-key latency (hottest keys)", text)
        self.assertIn(
            "Per-key latency — cinder (127.0.0.1:6379)", text)
        self.assertIn(
            "| Key | Ops | Mean (ms) | p50 (ms) | p95 (ms) | p99 (ms) |",
            text)
        self.assertIn("| `kvbench:0` | 40 | 0.100 |", text)
        self.assertIn("| `kvbench:1` | 30 | 0.200 |", text)
        self.assertIn("hottest keys by access count", text)

    def test_hot_keys_absent_without_per_key_data(self):
        # Results built without per-key latencies (e.g. older callers
        # or --hot-keys 0) render no per-key section and an empty
        # list in JSON.
        parsed = json.loads(render_json([_result()], _workload(),
                                        "kvbench"))
        self.assertEqual(parsed["results"][0]["hot_keys"], [])
        text = render_markdown([_result()], _workload(), "kvbench")
        self.assertNotIn("## Per-key latency", text)
        self.assertNotIn("hottest keys by access count", text)

    def test_hot_keys_zero_omits_section(self):
        workload = Workload(ops=100, clients=2, keys=10, value_size=8,
                            hot_keys=0)
        parsed = json.loads(render_json([_result_with_per_key()],
                                        workload, "kvbench"))
        self.assertEqual(parsed["workload"]["hot_keys"], 0)
        self.assertEqual(parsed["results"][0]["hot_keys"], [])
        text = render_markdown([_result_with_per_key()], workload,
                               "kvbench")
        self.assertNotIn("## Per-key latency", text)

    def test_hot_keys_top_n_respected(self):
        workload = Workload(ops=100, clients=2, keys=10, value_size=8,
                            hot_keys=2)
        parsed = json.loads(render_json([_result_with_per_key()],
                                        workload, "kvbench"))
        hot = parsed["results"][0]["hot_keys"]
        self.assertEqual(len(hot), 2)
        self.assertEqual(hot[0]["key"], "kvbench:0")
        text = render_markdown([_result_with_per_key()], workload,
                               "kvbench")
        self.assertIn("| `kvbench:0` | 40 |", text)
        self.assertNotIn("`kvbench:2`", text)

    def test_mix_label_in_reports(self):
        workload = Workload(ops=100, clients=2, keys=10, value_size=8,
                            set_weight=15, get_weight=80, incr_weight=5,
                            mix_label="read-heavy")
        text = render_markdown([_result()], workload, "kvbench")
        self.assertIn("Mix: SET 15 / GET 80 / INCR 5 / DEL 5 (read-heavy)",
                      text)
        parsed = json.loads(render_json([_result()], workload, "kvbench"))
        self.assertEqual(parsed["workload"]["mix_label"], "read-heavy")
        # No label for an explicit weight string.
        parsed_plain = json.loads(render_json([_result()], _workload(),
                                              "kvbench"))
        self.assertIsNone(parsed_plain["workload"]["mix_label"])

    def test_warmup_in_reports(self):
        workload = Workload(ops=100, clients=2, keys=10, value_size=8,
                            warmup_s=2)
        result = BenchmarkResult(
            name="cinder", ops=100, elapsed_s=0.01, errors=0,
            latencies_ns=[100_000] * 100, warmup_ops=1234)
        text = render_markdown([result], workload, "kvbench")
        self.assertIn("Warmup: 2s", text)
        self.assertIn("Warmup ops on cinder: 1234", text)
        self.assertIn("excluded from the results", text)
        parsed = json.loads(render_json([result], workload, "kvbench"))
        self.assertEqual(parsed["workload"]["warmup_s"], 2)
        self.assertEqual(parsed["results"][0]["warmup_ops"], 1234)

    def test_no_warmup_omits_warmup_lines(self):
        workload = _workload()
        text = render_markdown([_result()], workload, "kvbench")
        self.assertNotIn("Warmup:", text)
        self.assertNotIn("Warmup ops on", text)
        parsed = json.loads(render_json([_result()], workload, "kvbench"))
        self.assertEqual(parsed["workload"]["warmup_s"], 0.0)
        self.assertEqual(parsed["results"][0]["warmup_ops"], 0)

    def test_sweep_in_markdown_and_json(self):
        workload = Workload(ops=100, clients=2, keys=10, value_size=8,
                            sweep_keyspace=[10, 100])
        result = BenchmarkResult(
            name="cinder", ops=100, elapsed_s=0.01, errors=0,
            latencies_ns=[100_000] * 100,
            sweep=[
                {"keys": 10, "ops": 100, "ops_per_sec": 10_000,
                 "mean_ms": 0.1, "p99_ms": 0.12,
                 "histograms_by_op": {
                     "SET": [{"upper_ms": 0.1, "count": 60}],
                     "GET": [{"upper_ms": 0.1, "count": 0},
                             {"upper_ms": 0.25, "count": 40}],
                 }},
                {"keys": 100, "ops": 100, "ops_per_sec": 9_000,
                 "mean_ms": 0.11, "p99_ms": 0.15,
                 "histograms_by_op": {
                     "SET": [{"upper_ms": 0.1, "count": 50}],
                     "GET": [{"upper_ms": 0.1, "count": 0},
                             {"upper_ms": 0.25, "count": 50}],
                 }},
            ],
        )
        text = render_markdown([result], workload, "kvbench")
        self.assertIn("Keyspace sweep: 10, 100 keys", text)
        self.assertIn("## Keyspace sweep", text)
        self.assertIn("Keyspace sweep — cinder", text)
        self.assertIn("| Keys | Ops | Ops/sec | Mean (ms) | p99 (ms) | Errors |",
                      text)
        self.assertIn("| 10 | 100 | 10,000 | 0.100 | 0.120 | n/a |", text)
        self.assertIn("| 100 | 100 | 9,000 | 0.110 | 0.150 | n/a |", text)
        self.assertIn("how keyspace size affects throughput", text)
        # Each swept size gets its own per-op histograms, in the
        # same format as the main run's, so a size where one op
        # type slows down names the op.
        self.assertIn("#### 10 keys — per-op latency histogram", text)
        self.assertIn("#### 100 keys — per-op latency histogram", text)
        self.assertIn("SET (60 ops)", text)
        self.assertIn("GET (40 ops)", text)
        self.assertIn("<= 0.25 ms: 40 (100.0%)", text)
        self.assertIn("SET (50 ops)", text)
        self.assertIn("GET (50 ops)", text)
        self.assertIn("keyspace_sweep[].histograms_by_op", text)
        parsed = json.loads(render_json([result], workload, "kvbench"))
        self.assertEqual(parsed["workload"]["sweep_keyspace"], [10, 100])
        sweep = parsed["results"][0]["keyspace_sweep"]
        self.assertEqual(len(sweep), 2)
        self.assertEqual(sweep[0]["keys"], 10)
        self.assertAlmostEqual(sweep[0]["ops_per_sec"], 10_000)
        self.assertAlmostEqual(sweep[0]["p99_ms"], 0.12)
        self.assertEqual(sweep[0]["histograms_by_op"]["SET"],
                         [{"upper_ms": 0.1, "count": 60}])
        self.assertEqual(sweep[0]["histograms_by_op"]["GET"],
                         [{"upper_ms": 0.1, "count": 0},
                          {"upper_ms": 0.25, "count": 40}])
        self.assertEqual(sweep[1]["keys"], 100)
        self.assertEqual(sweep[1]["histograms_by_op"]["SET"],
                         [{"upper_ms": 0.1, "count": 50}])

    def test_sweep_without_histograms_renders_table_only(self):
        # Entries from before 0.33.0 carry no histograms_by_op:
        # the table still renders and no per-step histogram block
        # is invented.
        workload = Workload(ops=100, clients=2, keys=10, value_size=8,
                            sweep_keyspace=[10, 100])
        result = BenchmarkResult(
            name="cinder", ops=100, elapsed_s=0.01, errors=0,
            latencies_ns=[100_000] * 100,
            sweep=[
                {"keys": 10, "ops": 100, "ops_per_sec": 10_000,
                 "mean_ms": 0.1, "p99_ms": 0.12},
                {"keys": 100, "ops": 100, "ops_per_sec": 9_000,
                 "mean_ms": 0.11, "p99_ms": 0.15},
            ],
        )
        text = render_markdown([result], workload, "kvbench")
        self.assertIn("| 10 | 100 | 10,000 | 0.100 | 0.120 | n/a |", text)
        self.assertNotIn("— per-op latency histogram", text)
        parsed = json.loads(render_json([result], workload, "kvbench"))
        sweep = parsed["results"][0]["keyspace_sweep"]
        self.assertNotIn("histograms_by_op", sweep[0])
        self.assertNotIn("histograms_by_op", sweep[1])

    def test_sweep_summary_tables_carry_total_errors(self):
        # Every sweep summary table shows the step's total error
        # count (its per-op counts summed) and the JSON step
        # carries the same total under "errors", so a step that
        # got faster while failing more does not read as a pure
        # win. An empty count mapping reads 0; a step with no
        # counts (recorded before 0.95.0) or counts that are not
        # all numbers reads n/a (null in JSON), not a fabricated
        # 0, and rendering leaves the result's entries untouched.
        workload = Workload(
            ops=100, clients=2, keys=10, value_size=8,
            sweep_keyspace=[10], sweep_clients=[1],
            sweep_value_size=[8], sweep_pipeline=[1],
            sweep_mix=[(50, 50)])
        base = {"ops": 100, "ops_per_sec": 10_000,
                "mean_ms": 0.1, "p99_ms": 0.12}
        result = BenchmarkResult(
            name="cinder", ops=100, elapsed_s=0.01, errors=0,
            latencies_ns=[100_000] * 100,
            sweep=[dict(base, keys=10,
                        errors_by_op={"SET": 3, "GET": 2})],
            client_sweep=[dict(base, clients=1, errors_by_op={})],
            value_sweep=[dict(base, value_size=8)],
            pipeline_sweep=[dict(base, pipeline=1,
                                 errors_by_op={"SET": "many"})],
            mix_sweep=[dict(base, mix="50:50",
                            errors_by_op={"GET": 1_234})],
        )
        text = render_markdown([result], workload, "kvbench")
        self.assertIn("| 10 | 100 | 10,000 | 0.100 | 0.120 | 5 |",
                      text)
        self.assertIn("| 1 | 100 | 10,000 | 0.100 | 0.120 | 0 |",
                      text)
        self.assertIn("| 8 | 100 | 10,000 | 0.100 | 0.120 | n/a |",
                      text)
        # Pipeline row: same numbers, malformed counts -> n/a.
        self.assertEqual(
            text.count("| 1 | 100 | 10,000 | 0.100 | 0.120 | n/a |"),
            1)
        self.assertIn(
            "| 50:50 | 100 | 10,000 | 0.100 | 0.120 | 1,234 |", text)
        parsed = json.loads(render_json([result], workload, "kvbench"))
        entry = parsed["results"][0]
        self.assertEqual(entry["keyspace_sweep"][0]["errors"], 5)
        self.assertEqual(entry["client_sweep"][0]["errors"], 0)
        self.assertIsNone(entry["value_size_sweep"][0]["errors"])
        self.assertIsNone(entry["pipeline_sweep"][0]["errors"])
        self.assertEqual(entry["mix_sweep"][0]["errors"], 1_234)
        for entries in (result.sweep, result.client_sweep,
                        result.value_sweep, result.pipeline_sweep,
                        result.mix_sweep):
            self.assertNotIn("errors", entries[0])

    def test_no_sweep_omits_section(self):
        workload = _workload()
        text = render_markdown([_result()], workload, "kvbench")
        self.assertNotIn("## Keyspace sweep", text)
        self.assertNotIn("Keyspace sweep:", text)
        self.assertNotIn("how keyspace size affects throughput", text)
        parsed = json.loads(render_json([_result()], workload, "kvbench"))
        self.assertIsNone(parsed["workload"]["sweep_keyspace"])
        self.assertEqual(parsed["results"][0]["keyspace_sweep"], [])

    def test_client_sweep_in_markdown_and_json(self):
        workload = Workload(ops=100, clients=2, keys=10, value_size=8,
                            sweep_clients=[1, 4])
        result = BenchmarkResult(
            name="cinder", ops=100, elapsed_s=0.01, errors=0,
            latencies_ns=[100_000] * 100,
            client_sweep=[
                {"clients": 1, "ops": 100, "ops_per_sec": 8_000,
                 "mean_ms": 0.12, "p99_ms": 0.15,
                 "histograms_by_op": {
                     "SET": [{"upper_ms": 0.1, "count": 60}],
                     "GET": [{"upper_ms": 0.1, "count": 0},
                             {"upper_ms": 0.25, "count": 40}],
                 }},
                {"clients": 4, "ops": 100, "ops_per_sec": 10_000,
                 "mean_ms": 0.1, "p99_ms": 0.12,
                 "histograms_by_op": {
                     "SET": [{"upper_ms": 0.1, "count": 50}],
                     "GET": [{"upper_ms": 0.1, "count": 0},
                             {"upper_ms": 0.25, "count": 50}],
                 }},
            ],
        )
        text = render_markdown([result], workload, "kvbench")
        self.assertIn("Client sweep: 1, 4 clients", text)
        self.assertIn("## Client sweep", text)
        self.assertIn("Client sweep — cinder", text)
        self.assertIn("| Clients | Ops | Ops/sec | Mean (ms) | p99 (ms) | Errors |",
                      text)
        self.assertIn("| 1 | 100 | 8,000 | 0.120 | 0.150 | n/a |", text)
        self.assertIn("| 4 | 100 | 10,000 | 0.100 | 0.120 | n/a |", text)
        self.assertIn("how concurrency affects throughput", text)
        self.assertIn("#### 1 clients — per-op latency histogram", text)
        self.assertIn("#### 4 clients — per-op latency histogram", text)
        self.assertIn("SET (60 ops)", text)
        self.assertIn("client_sweep[].histograms_by_op", text)
        parsed = json.loads(render_json([result], workload, "kvbench"))
        self.assertEqual(parsed["workload"]["sweep_clients"], [1, 4])
        sweep = parsed["results"][0]["client_sweep"]
        self.assertEqual(len(sweep), 2)
        self.assertEqual(sweep[0]["clients"], 1)
        self.assertAlmostEqual(sweep[0]["ops_per_sec"], 8_000)
        self.assertAlmostEqual(sweep[0]["p99_ms"], 0.15)
        self.assertEqual(sweep[0]["histograms_by_op"]["SET"],
                         [{"upper_ms": 0.1, "count": 60}])
        self.assertEqual(sweep[1]["clients"], 4)

    def test_no_client_sweep_omits_section(self):
        workload = _workload()
        text = render_markdown([_result()], workload, "kvbench")
        self.assertNotIn("## Client sweep", text)
        self.assertNotIn("Client sweep:", text)
        self.assertNotIn("how concurrency affects throughput", text)
        parsed = json.loads(render_json([_result()], workload, "kvbench"))
        self.assertIsNone(parsed["workload"]["sweep_clients"])
        self.assertEqual(parsed["results"][0]["client_sweep"], [])

    def test_value_size_sweep_in_markdown_and_json(self):
        workload = Workload(ops=100, clients=2, keys=10, value_size=8,
                            sweep_value_size=[8, 64])
        result = BenchmarkResult(
            name="cinder", ops=100, elapsed_s=0.01, errors=0,
            latencies_ns=[100_000] * 100,
            value_sweep=[
                {"value_size": 8, "ops": 100, "ops_per_sec": 10_000,
                 "mean_ms": 0.1, "p99_ms": 0.12,
                 "histograms_by_op": {
                     "SET": [{"upper_ms": 0.1, "count": 60}],
                     "GET": [{"upper_ms": 0.1, "count": 0},
                             {"upper_ms": 0.25, "count": 40}],
                 }},
                {"value_size": 64, "ops": 100, "ops_per_sec": 9_000,
                 "mean_ms": 0.11, "p99_ms": 0.15,
                 "histograms_by_op": {
                     "SET": [{"upper_ms": 0.1, "count": 50}],
                     "GET": [{"upper_ms": 0.1, "count": 0},
                             {"upper_ms": 0.25, "count": 50}],
                 }},
            ],
        )
        text = render_markdown([result], workload, "kvbench")
        self.assertIn("Value size sweep: 8, 64 bytes", text)
        self.assertIn("## Value size sweep", text)
        self.assertIn("Value size sweep — cinder", text)
        self.assertIn("| Value size (bytes) | Ops | Ops/sec | "
                      "Mean (ms) | p99 (ms) | Errors |", text)
        self.assertIn("| 8 | 100 | 10,000 | 0.100 | 0.120 | n/a |", text)
        self.assertIn("| 64 | 100 | 9,000 | 0.110 | 0.150 | n/a |", text)
        self.assertIn("how value size affects throughput", text)
        self.assertIn("#### 8 byte values — per-op latency histogram",
                      text)
        self.assertIn("#### 64 byte values — per-op latency histogram",
                      text)
        self.assertIn("SET (60 ops)", text)
        self.assertIn("value_size_sweep[].histograms_by_op", text)
        parsed = json.loads(render_json([result], workload, "kvbench"))
        self.assertEqual(parsed["workload"]["sweep_value_size"], [8, 64])
        sweep = parsed["results"][0]["value_size_sweep"]
        self.assertEqual(len(sweep), 2)
        self.assertEqual(sweep[0]["value_size"], 8)
        self.assertAlmostEqual(sweep[0]["ops_per_sec"], 10_000)
        self.assertAlmostEqual(sweep[0]["p99_ms"], 0.12)
        self.assertEqual(sweep[0]["histograms_by_op"]["SET"],
                         [{"upper_ms": 0.1, "count": 60}])
        self.assertEqual(sweep[1]["value_size"], 64)

    def test_no_value_size_sweep_omits_section(self):
        workload = _workload()
        text = render_markdown([_result()], workload, "kvbench")
        self.assertNotIn("## Value size sweep", text)
        self.assertNotIn("Value size sweep:", text)
        self.assertNotIn("how value size affects throughput", text)
        parsed = json.loads(render_json([_result()], workload, "kvbench"))
        self.assertIsNone(parsed["workload"]["sweep_value_size"])
        self.assertEqual(parsed["results"][0]["value_size_sweep"], [])

    def test_pipeline_sweep_in_markdown_and_json(self):
        workload = Workload(ops=100, clients=2, keys=10, value_size=8,
                            sweep_pipeline=[1, 5])
        result = BenchmarkResult(
            name="cinder", ops=100, elapsed_s=0.01, errors=0,
            latencies_ns=[100_000] * 100,
            pipeline_sweep=[
                {"pipeline": 1, "ops": 100, "ops_per_sec": 8_000,
                 "mean_ms": 0.12, "p99_ms": 0.15,
                 "histograms_by_op": {
                     "SET": [{"upper_ms": 0.1, "count": 60}],
                     "GET": [{"upper_ms": 0.1, "count": 0},
                             {"upper_ms": 0.25, "count": 40}],
                 }},
                {"pipeline": 5, "ops": 100, "ops_per_sec": 12_000,
                 "mean_ms": 0.08, "p99_ms": 0.10,
                 "histograms_by_op": {
                     "SET": [{"upper_ms": 0.1, "count": 50}],
                     "GET": [{"upper_ms": 0.1, "count": 0},
                             {"upper_ms": 0.25, "count": 50}],
                 }},
            ],
        )
        text = render_markdown([result], workload, "kvbench")
        self.assertIn("Pipeline sweep: 1, 5 commands", text)
        self.assertIn("## Pipeline sweep", text)
        self.assertIn("Pipeline sweep — cinder", text)
        self.assertIn("| Pipeline depth | Ops | Ops/sec | Mean (ms) | "
                      "p99 (ms) | Errors |", text)
        self.assertIn("| 1 | 100 | 8,000 | 0.120 | 0.150 | n/a |", text)
        self.assertIn("| 5 | 100 | 12,000 | 0.080 | 0.100 | n/a |", text)
        self.assertIn("how pipelining affects throughput", text)
        self.assertIn("#### 1 commands — per-op latency histogram",
                      text)
        self.assertIn("#### 5 commands — per-op latency histogram",
                      text)
        self.assertIn("SET (60 ops)", text)
        self.assertIn("pipeline_sweep[].histograms_by_op", text)
        parsed = json.loads(render_json([result], workload, "kvbench"))
        self.assertEqual(parsed["workload"]["sweep_pipeline"], [1, 5])
        sweep = parsed["results"][0]["pipeline_sweep"]
        self.assertEqual(len(sweep), 2)
        self.assertEqual(sweep[0]["pipeline"], 1)
        self.assertAlmostEqual(sweep[0]["ops_per_sec"], 8_000)
        self.assertAlmostEqual(sweep[0]["p99_ms"], 0.15)
        self.assertEqual(sweep[0]["histograms_by_op"]["SET"],
                         [{"upper_ms": 0.1, "count": 60}])
        self.assertEqual(sweep[1]["pipeline"], 5)

    def test_no_pipeline_sweep_omits_section(self):
        workload = _workload()
        text = render_markdown([_result()], workload, "kvbench")
        self.assertNotIn("## Pipeline sweep", text)
        self.assertNotIn("Pipeline sweep:", text)
        self.assertNotIn("how pipelining affects throughput", text)
        parsed = json.loads(render_json([_result()], workload, "kvbench"))
        self.assertIsNone(parsed["workload"]["sweep_pipeline"])
        self.assertEqual(parsed["results"][0]["pipeline_sweep"], [])

    def test_mix_sweep_in_markdown_and_json(self):
        workload = Workload(ops=100, clients=2, keys=10, value_size=8,
                            sweep_mix=[(100, 0), (50, 50), (0, 100)])
        result = BenchmarkResult(
            name="cinder", ops=100, elapsed_s=0.01, errors=0,
            latencies_ns=[100_000] * 100,
            mix_sweep=[
                {"mix": "100:0", "ops": 100, "ops_per_sec": 9_000,
                 "mean_ms": 0.11, "p99_ms": 0.14,
                 "histograms_by_op": {
                     "GET": [{"upper_ms": 0.1, "count": 100}],
                 }},
                {"mix": "50:50", "ops": 100, "ops_per_sec": 8_000,
                 "mean_ms": 0.12, "p99_ms": 0.15,
                 "histograms_by_op": {
                     "SET": [{"upper_ms": 0.1, "count": 50}],
                     "GET": [{"upper_ms": 0.1, "count": 0},
                             {"upper_ms": 0.25, "count": 50}],
                 }},
                {"mix": "0:100", "ops": 100, "ops_per_sec": 7_000,
                 "mean_ms": 0.13, "p99_ms": 0.16,
                 "histograms_by_op": {
                     "SET": [{"upper_ms": 0.1, "count": 100}],
                 }},
            ],
        )
        text = render_markdown([result], workload, "kvbench")
        self.assertIn("Mix sweep: 100:0, 50:50, 0:100 read:write", text)
        self.assertIn("## Mix sweep", text)
        self.assertIn("Mix sweep — cinder", text)
        self.assertIn("| Mix (read:write) | Ops | Ops/sec | Mean (ms) | "
                      "p99 (ms) | Errors |", text)
        self.assertIn("| 100:0 | 100 | 9,000 | 0.110 | 0.140 | n/a |", text)
        self.assertIn("| 50:50 | 100 | 8,000 | 0.120 | 0.150 | n/a |", text)
        self.assertIn("| 0:100 | 100 | 7,000 | 0.130 | 0.160 | n/a |", text)
        self.assertIn(
            "how the read:write mix affects throughput", text)
        self.assertIn("#### mix 100:0 — per-op latency histogram",
                      text)
        self.assertIn("#### mix 50:50 — per-op latency histogram",
                      text)
        self.assertIn("GET (100 ops)", text)
        self.assertIn("mix_sweep[].histograms_by_op", text)
        parsed = json.loads(render_json([result], workload, "kvbench"))
        self.assertEqual(parsed["workload"]["sweep_mix"],
                         ["100:0", "50:50", "0:100"])
        sweep = parsed["results"][0]["mix_sweep"]
        self.assertEqual(len(sweep), 3)
        self.assertEqual(sweep[0]["mix"], "100:0")
        self.assertAlmostEqual(sweep[0]["ops_per_sec"], 9_000)
        self.assertAlmostEqual(sweep[0]["p99_ms"], 0.14)
        self.assertEqual(sweep[0]["histograms_by_op"]["GET"],
                         [{"upper_ms": 0.1, "count": 100}])
        self.assertEqual(sweep[2]["mix"], "0:100")

    def test_no_mix_sweep_omits_section(self):
        workload = _workload()
        text = render_markdown([_result()], workload, "kvbench")
        self.assertNotIn("## Mix sweep", text)
        self.assertNotIn("Mix sweep:", text)
        self.assertNotIn(
            "how the read:write mix affects throughput", text)
        parsed = json.loads(render_json([_result()], workload, "kvbench"))
        self.assertIsNone(parsed["workload"]["sweep_mix"])
        self.assertEqual(parsed["results"][0]["mix_sweep"], [])

    def test_json_path_for(self):
        self.assertEqual(json_path_for("report.md", None), "report.json")
        self.assertEqual(json_path_for("out/run.md", None), "out/run.json")
        self.assertEqual(json_path_for("report", None), "report.json")
        self.assertEqual(json_path_for("report.md", "custom.json"),
                         "custom.json")


class TestDurationReports(unittest.TestCase):
    def test_duration_in_markdown(self):
        workload = Workload(clients=2, keys=10, value_size=8,
                            duration_s=10)
        result = BenchmarkResult(
            name="cinder (127.0.0.1:6379)",
            ops=52341,
            elapsed_s=10.02,
            errors=0,
            latencies_ns=[100_000] * 100,
        )
        text = render_markdown([result], workload, "kvbench --duration 10s")
        self.assertIn("Duration: 10s", text)
        self.assertNotIn("Total ops:", text)
        self.assertIn("In duration mode the run stops after the "
                      "requested", text)
        # Throughput over the elapsed time is in the results table.
        self.assertIn("5,224", text)  # 52341 / 10.02 ops/sec

    def test_duration_in_json(self):
        workload = Workload(clients=2, keys=10, value_size=8,
                            duration_s=90)
        parsed = json.loads(render_json([_result()], workload, "kvbench"))
        self.assertEqual(parsed["workload"]["duration_s"], 90)
        self.assertIsNone(parsed["workload"]["ops"])
        row = parsed["results"][0]
        self.assertEqual(row["ops"], 100)
        self.assertAlmostEqual(row["ops_per_sec"], 10_000)

    def test_ops_mode_has_no_duration(self):
        parsed = json.loads(render_json([_result()], _workload(),
                                        "kvbench"))
        self.assertIsNone(parsed["workload"]["duration_s"])
        self.assertEqual(parsed["workload"]["ops"], 100)
        text = render_markdown([_result()], _workload(), "kvbench")
        self.assertIn("Total ops: 100", text)
        self.assertNotIn("In duration mode", text)


if __name__ == "__main__":
    unittest.main()
