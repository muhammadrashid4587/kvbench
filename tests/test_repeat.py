"""Tests for --repeat N: run the benchmark N times and report the
median ops/sec and p99 over the N runs.

The reported ops/sec and p99 (overall and per operation) are the
medians over the per-run values, the per-run values are recorded in
the JSON report under ``results[].repeat.runs``, and a single run
(``--repeat 1`` or no flag) keeps the old JSON shape exactly — no
``repeat`` key anywhere.
"""

import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO

from kvbench.bench import (DictClient, Workload, run_repeated_workload,
                           run_workload)
from kvbench.cli import build_parser, main
from kvbench.history import build_record
from kvbench.report import (_fastest_slowest_comparison_lines,
                            _fastest_slowest_histogram_comparison,
                            _histogram_comparison_rows_from,
                            _histograms_or_none,
                            _per_op_delta_table_lines,
                            _per_op_fastest_slowest_histogram_comparison,
                            _repeat_fastest_slowest_histogram_comparison,
                            _repeat_per_op_deltas,
                            render_json, render_markdown, to_json_dict)
from kvbench.stats import HISTOGRAM_EDGES_MS, histogram, median, \
    spread_summary

try:
    from test_cli import _start_server
except ModuleNotFoundError:  # pragma: no cover - import fallback
    # The fake RESP server lives in test_cli; when this module is
    # loaded outside `discover -s tests` (which puts the tests dir
    # on sys.path), add the tests dir so the import still resolves.
    import sys

    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from test_cli import _start_server


def _median_of(values):
    ordered = sorted(values)
    n = len(ordered)
    mid = n // 2
    if n % 2:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2


class TestMedian(unittest.TestCase):
    def test_odd_count_is_the_middle_value(self):
        self.assertEqual(median([3, 1, 2]), 2)

    def test_even_count_is_the_mean_of_the_middle_two(self):
        self.assertEqual(median([1, 2, 3, 4]), 2.5)

    def test_single_value_is_itself(self):
        self.assertEqual(median([7]), 7)

    def test_empty_raises(self):
        with self.assertRaises(ValueError):
            median([])


class TestRepeatValidation(unittest.TestCase):
    def test_workload_rejects_zero_repeat(self):
        with self.assertRaises(ValueError):
            Workload(repeat=0)

    def test_workload_rejects_negative_repeat(self):
        with self.assertRaises(ValueError):
            Workload(repeat=-2)

    def test_parser_accepts_repeat(self):
        self.assertEqual(
            build_parser().parse_args(["--repeat", "3"]).repeat, 3)

    def test_non_positive_repeat_exits_2_before_any_benchmark(self):
        # The validation runs before any server is contacted, so no
        # fake server is needed: 0 and -1 both fail fast.
        self.assertEqual(main(["--repeat", "0", "--ops", "10"]), 2)
        self.assertEqual(main(["--repeat", "-1", "--ops", "10"]), 2)

    def test_non_integer_repeat_exits_2(self):
        with self.assertRaises(SystemExit):
            build_parser().parse_args(["--repeat", "abc"])


class TestRepeatedWorkload(unittest.TestCase):
    def test_medians_come_from_the_per_run_values(self):
        workload = Workload(ops=200, clients=2)
        result = run_repeated_workload(DictClient, workload,
                                       "baseline (dict)", 3)
        self.assertEqual(len(result.repeat_runs), 3)
        self.assertEqual([entry["run"] for entry in result.repeat_runs],
                         [1, 2, 3])
        runs = result.repeat_runs
        self.assertEqual(
            result.ops_per_sec,
            _median_of([entry["ops_per_sec"] for entry in runs]))
        self.assertEqual(
            result.summary["p99_ms"],
            _median_of([entry["p99_ms"] for entry in runs]))
        for op in ("SET", "GET", "INCR"):
            self.assertEqual(
                result.per_op_summary[op]["ops_per_sec"],
                _median_of([entry["per_op"][op]["ops_per_sec"]
                            for entry in runs]))
            self.assertEqual(
                result.per_op_summary[op]["p99_ms"],
                _median_of([entry["per_op"][op]["p99_ms"]
                            for entry in runs]))

    def test_representative_run_carries_real_latencies(self):
        workload = Workload(ops=200, clients=2)
        result = run_repeated_workload(DictClient, workload,
                                       "baseline (dict)", 3)
        # Mean, p50 and the histogram come from the representative
        # (median) run's own latencies, not from the medians.
        self.assertGreater(result.summary["count"], 0)
        self.assertGreater(result.summary["mean_ms"], 0.0)
        self.assertTrue(result.histogram)

    def test_repeat_one_is_a_single_run(self):
        workload = Workload(ops=200, clients=2)
        result = run_repeated_workload(DictClient, workload,
                                       "baseline (dict)", 1)
        self.assertEqual(len(result.repeat_runs), 1)
        self.assertEqual(result.ops_per_sec,
                         result.repeat_runs[0]["ops_per_sec"])
        self.assertEqual(result.summary["p99_ms"],
                         result.repeat_runs[0]["p99_ms"])

    def test_each_run_carries_per_op_histograms(self):
        workload = Workload(ops=200, clients=2)
        result = run_repeated_workload(DictClient, workload,
                                       "baseline (dict)", 3)
        for entry in result.repeat_runs:
            per_op = entry["histograms_by_op"]
            # The same ops that ran, with the same log-spaced
            # buckets as the main run's histograms_by_op.
            self.assertEqual(set(per_op), set(entry["per_op"]))
            for op, buckets in per_op.items():
                self.assertEqual(
                    sum(b["count"] for b in buckets),
                    entry["per_op"][op]["ops"])
                # The bucket edges are the same fixed log-spaced
                # edges as the main run's histogram, whatever the
                # samples — a prefix of HISTOGRAM_EDGES_MS, with
                # an overflow bucket (upper None) when a sample
                # passed the largest edge. histogram() drops empty
                # trailing buckets, and each repeat run measured
                # its own latencies, so a run's edges are compared
                # against the fixed edge list — not against the
                # median run's edges, which a slower repeat run
                # can exceed.
                uppers = [b["upper_ms"] for b in buckets]
                fixed = list(HISTOGRAM_EDGES_MS)
                if uppers and uppers[-1] is None:
                    self.assertEqual(uppers[:-1],
                                     fixed[:len(uppers) - 1])
                else:
                    self.assertEqual(uppers, fixed[:len(uppers)])
                self.assertTrue(all(b["count"] >= 0 for b in buckets))

    def test_repeat_histograms_render_in_markdown_and_json(self):
        workload = Workload(ops=200, clients=2, repeat=3)
        result = run_repeated_workload(DictClient, workload,
                                       "baseline (dict)", 3)
        text = render_markdown([result], workload, "kvbench")
        self.assertIn("#### Run 1 — per-op latency histogram", text)
        self.assertIn("#### Run 3 — per-op latency histogram", text)
        self.assertIn("SET (", text)
        parsed = json.loads(render_json([result], workload, "kvbench"))
        runs = parsed["results"][0]["repeat"]["runs"]
        self.assertEqual(len(runs), 3)
        for entry in runs:
            self.assertEqual(set(entry["histograms_by_op"]),
                             set(entry["per_op"]))
            for op, buckets in entry["histograms_by_op"].items():
                self.assertEqual(sum(b["count"] for b in buckets),
                                 entry["per_op"][op]["ops"])

    def test_repeat_without_histograms_renders_table_only(self):
        # Entries recorded before 0.34.0 carry no
        # histograms_by_op: the table still renders and no
        # per-run histogram block is invented.
        workload = Workload(ops=200, clients=2, repeat=3)
        result = run_repeated_workload(DictClient, workload,
                                       "baseline (dict)", 3)
        for entry in result.repeat_runs:
            del entry["histograms_by_op"]
        text = render_markdown([result], workload, "kvbench")
        self.assertIn("Repeat runs", text)
        self.assertIn("Median of 3 runs", text)
        self.assertNotIn("— per-op latency histogram", text)
        parsed = json.loads(render_json([result], workload, "kvbench"))
        for entry in parsed["results"][0]["repeat"]["runs"]:
            self.assertNotIn("histograms_by_op", entry)

    def test_repeat_zero_raises(self):
        with self.assertRaises(ValueError):
            run_repeated_workload(DictClient, Workload(ops=10),
                                  "baseline (dict)", 0)

    def test_history_record_uses_the_medians(self):
        workload = Workload(ops=200, clients=2)
        result = run_repeated_workload(DictClient, workload,
                                       "baseline (dict)", 3)
        record = build_record(result, workload, "kvbench --repeat 3")
        self.assertEqual(record["ops_per_sec"], result.ops_per_sec)
        self.assertEqual(record["p99_ms"], result.summary["p99_ms"])


class TestRepeatFastestSlowestComparison(unittest.TestCase):
    def _result_with_distinct_speeds(self):
        # Three DictClient runs with forced, distinct ops/sec so
        # the fastest/slowest picks are deterministic: run 2 is
        # fastest, run 1 slowest. The per-op figures and
        # histograms stay the runs' own, so the rows stay real.
        workload = Workload(ops=200, clients=2)
        result = run_repeated_workload(DictClient, workload,
                                       "baseline (dict)", 3)
        for entry, ops_per_sec in zip(result.repeat_runs,
                                      (10000.0, 20000.0, 15000.0)):
            entry["ops_per_sec"] = ops_per_sec
        return result

    def test_per_run_per_op_carries_p50(self):
        workload = Workload(ops=200, clients=2)
        result = run_repeated_workload(DictClient, workload,
                                       "baseline (dict)", 3)
        for entry in result.repeat_runs:
            for op, figures in entry["per_op"].items():
                self.assertIn("p50_ms", figures)
                self.assertIsInstance(figures["p50_ms"], float)
                self.assertGreaterEqual(figures["p50_ms"], 0.0)
                self.assertLessEqual(figures["p50_ms"],
                                     figures["p99_ms"])

    def test_comparison_picks_fastest_and_slowest_by_ops_sec(self):
        result = self._result_with_distinct_speeds()
        comparison = _repeat_fastest_slowest_histogram_comparison(result)
        self.assertEqual(comparison["from"], "slowest")
        self.assertEqual(comparison["to"], "fastest")
        self.assertEqual(comparison["fastest_run"], 2)
        self.assertEqual(comparison["slowest_run"], 1)
        self.assertEqual(comparison["notes"], [])
        runs = {entry["run"]: entry for entry in result.repeat_runs}
        overall = comparison["overall"]
        self.assertEqual(overall["p50_slowest_ms"],
                         runs[1]["p50_ms"])
        self.assertEqual(overall["p50_fastest_ms"],
                         runs[2]["p50_ms"])
        self.assertEqual(overall["p99_slowest_ms"],
                         runs[1]["p99_ms"])
        self.assertEqual(overall["p99_fastest_ms"],
                         runs[2]["p99_ms"])
        self.assertAlmostEqual(
            overall["p99_change_pct"],
            (runs[2]["p99_ms"] - runs[1]["p99_ms"])
            / runs[1]["p99_ms"] * 100)
        # One row per op, with the slowest/fastest per-op
        # percentiles straight from the runs' per_op entries.
        rows = {row["op"]: row for row in comparison["rows"]}
        self.assertEqual(set(rows), set(runs[1]["per_op"]))
        for op, row in rows.items():
            self.assertEqual(row["p50_from_ms"],
                             runs[1]["per_op"][op]["p50_ms"])
            self.assertEqual(row["p50_to_ms"],
                             runs[2]["per_op"][op]["p50_ms"])
            self.assertEqual(row["p99_from_ms"],
                             runs[1]["per_op"][op]["p99_ms"])
            self.assertEqual(row["p99_to_ms"],
                             runs[2]["per_op"][op]["p99_ms"])
            self.assertIsNotNone(row["bucket_drift_pp"])
            self.assertIsNotNone(row["bucket_drift_bucket"])

    def test_comparison_rows_agree_with_shared_rows(self):
        # The rows are the shared helper's rows for the same two
        # runs, so the repeat view cannot disagree with the
        # trend/best-worst views — plus each side's per-op error
        # count, from the picked runs' own per-op entries.
        result = self._result_with_distinct_speeds()
        comparison = _repeat_fastest_slowest_histogram_comparison(result)
        runs = {entry["run"]: entry for entry in result.repeat_runs}
        expected = _histogram_comparison_rows_from(
            _histograms_or_none(runs[1]["histograms_by_op"]),
            _histograms_or_none(runs[2]["histograms_by_op"]),
            runs[1]["per_op"], runs[2]["per_op"])
        for row in expected:
            row["errors_from"] = runs[1]["per_op"][row["op"]]["errors"]
            row["errors_to"] = runs[2]["per_op"][row["op"]]["errors"]
        self.assertEqual(comparison["rows"], expected)

    def test_comparison_in_markdown_and_json(self):
        result = self._result_with_distinct_speeds()
        workload = Workload(ops=200, clients=2, repeat=3)
        text = render_markdown([result], workload, "kvbench")
        self.assertIn("### Fastest vs slowest repeat run", text)
        self.assertIn("Fastest run 2 vs slowest run 1", text)
        self.assertIn("p99 slowest (ms)", text)
        self.assertIn("p99 fastest (ms)", text)
        parsed = json.loads(render_json([result], workload, "kvbench"))
        comparison = parsed["results"][0]["repeat"][
            "histogram_comparison"]
        self.assertEqual(comparison["from"], "slowest")
        self.assertEqual(comparison["to"], "fastest")
        self.assertEqual(comparison["fastest_run"], 2)
        self.assertEqual(comparison["slowest_run"], 1)
        self.assertEqual(comparison["notes"], [])
        self.assertTrue(comparison["rows"])
        self.assertIn("overall", comparison)

    def test_comparison_carries_per_op_deltas(self):
        result = self._result_with_distinct_speeds()
        comparison = _repeat_fastest_slowest_histogram_comparison(result)
        runs = {entry["run"]: entry for entry in result.repeat_runs}
        deltas = {row["op"]: row
                  for row in comparison["per_op_deltas"]}
        # One row per op that ran in the fastest run, with the
        # fastest run's numbers as the current side and the
        # slowest run's as the baseline side.
        self.assertEqual(set(deltas), set(runs[2]["per_op"]))
        for op, row in deltas.items():
            fastest = runs[2]["per_op"][op]
            slowest = runs[1]["per_op"][op]
            self.assertEqual(row["ops_per_sec"],
                             fastest["ops_per_sec"])
            self.assertEqual(row["baseline_ops_per_sec"],
                             slowest["ops_per_sec"])
            self.assertAlmostEqual(
                row["ops_sec_delta_pct"],
                (fastest["ops_per_sec"] - slowest["ops_per_sec"])
                / slowest["ops_per_sec"] * 100)
            self.assertEqual(row["p99_ms"], fastest["p99_ms"])
            self.assertEqual(row["baseline_p99_ms"],
                             slowest["p99_ms"])
            self.assertAlmostEqual(
                row["p99_delta_pct"],
                (fastest["p99_ms"] - slowest["p99_ms"])
                / slowest["p99_ms"] * 100)

    def test_per_op_deltas_in_markdown_and_json(self):
        result = self._result_with_distinct_speeds()
        workload = Workload(ops=200, clients=2, repeat=3)
        text = render_markdown([result], workload, "kvbench")
        self.assertIn(
            "#### baseline (dict) — fastest vs slowest repeat run "
            "per-op deltas", text)
        self.assertIn("Ops/sec fastest", text)
        self.assertIn("Ops/sec slowest", text)
        parsed = json.loads(render_json([result], workload, "kvbench"))
        comparison = parsed["results"][0]["repeat"][
            "histogram_comparison"]
        self.assertEqual(
            comparison["per_op_deltas"],
            _repeat_fastest_slowest_histogram_comparison(
                result)["per_op_deltas"])

    def test_single_repeat_run_carries_no_per_op_deltas(self):
        workload = Workload(ops=200, clients=2)
        result = run_repeated_workload(DictClient, workload,
                                       "baseline (dict)", 1)
        comparison = _repeat_fastest_slowest_histogram_comparison(result)
        self.assertIsNone(comparison["per_op_deltas"])
        text = render_markdown([result], workload, "kvbench")
        self.assertNotIn("per-op deltas", text)

    def test_identical_runs_carry_no_per_op_deltas(self):
        result = self._result_with_distinct_speeds()
        for entry in result.repeat_runs:
            entry["ops_per_sec"] = 10000.0
        comparison = _repeat_fastest_slowest_histogram_comparison(result)
        self.assertIsNone(comparison["per_op_deltas"])

    def test_missing_histograms_still_carry_per_op_deltas(self):
        # The delta table needs only the runs' per-op stats, not
        # their histograms, so it is still carried — and rendered
        # — when the histogram comparison is unavailable.
        result = self._result_with_distinct_speeds()
        del result.repeat_runs[1]["histograms_by_op"]
        comparison = _repeat_fastest_slowest_histogram_comparison(result)
        self.assertIsNone(comparison["rows"])
        self.assertTrue(comparison["per_op_deltas"])
        workload = Workload(ops=200, clients=2, repeat=3)
        text = render_markdown([result], workload, "kvbench")
        self.assertIn("per-op deltas", text)
        self.assertIn("carries no per-op histograms", text)

    def test_op_missing_from_slowest_run_has_na_deltas(self):
        result = self._result_with_distinct_speeds()
        del result.repeat_runs[0]["per_op"]["GET"]
        comparison = _repeat_fastest_slowest_histogram_comparison(result)
        deltas = {row["op"]: row
                  for row in comparison["per_op_deltas"]}
        get_row = deltas["GET"]
        self.assertIsNone(get_row["baseline_ops_per_sec"])
        self.assertIsNone(get_row["ops_sec_delta_pct"])
        self.assertIsNone(get_row["baseline_p99_ms"])
        self.assertIsNone(get_row["p99_delta_pct"])
        # The other ops still compare.
        self.assertIsNotNone(deltas["SET"]["ops_sec_delta_pct"])

    def test_single_repeat_run_renders_a_note(self):
        workload = Workload(ops=200, clients=2)
        result = run_repeated_workload(DictClient, workload,
                                       "baseline (dict)", 1)
        comparison = _repeat_fastest_slowest_histogram_comparison(result)
        self.assertIsNone(comparison["rows"])
        self.assertIsNone(comparison["overall"])
        self.assertEqual(comparison["notes"],
                         ["Only one repeat run, so there is no "
                          "fastest-vs-slowest histogram comparison."])
        text = render_markdown([result], workload, "kvbench")
        self.assertIn("Only one repeat run, so there is no "
                      "fastest-vs-slowest histogram comparison.", text)
        parsed = json.loads(render_json([result], workload, "kvbench"))
        # Apart from "per_op" — the per-op comparisons, covered by
        # TestRepeatPerOpFastestSlowestComparison — the JSON
        # comparison is the same dict the shared helper returns.
        self.assertEqual(
            {key: value for key, value in
             parsed["results"][0]["repeat"]["histogram_comparison"]
             .items() if key != "per_op"},
            comparison)

    def test_identical_runs_render_a_note(self):
        result = self._result_with_distinct_speeds()
        result.repeat_runs[1]["ops_per_sec"] = \
            result.repeat_runs[0]["ops_per_sec"]
        result.repeat_runs[2]["ops_per_sec"] = \
            result.repeat_runs[0]["ops_per_sec"]
        comparison = _repeat_fastest_slowest_histogram_comparison(result)
        self.assertIsNone(comparison["rows"])
        self.assertEqual(
            comparison["notes"],
            ["The fastest and slowest repeat runs are the same run, "
             "so there is no fastest-vs-slowest histogram "
             "comparison."])

    def test_missing_histograms_render_a_note(self):
        result = self._result_with_distinct_speeds()
        # The fastest run (run 2) loses its histograms: the note
        # names the run.
        del result.repeat_runs[1]["histograms_by_op"]
        comparison = _repeat_fastest_slowest_histogram_comparison(result)
        self.assertIsNone(comparison["rows"])
        self.assertEqual(
            comparison["notes"],
            ["Repeat run 2 (the fastest run) carries no per-op "
             "histograms, so there is no fastest-vs-slowest "
             "histogram comparison."])

    def test_malformed_histograms_render_a_note(self):
        result = self._result_with_distinct_speeds()
        result.repeat_runs[0]["histograms_by_op"] = {
            "SET": "not a bucket list"}
        comparison = _repeat_fastest_slowest_histogram_comparison(result)
        self.assertIsNone(comparison["rows"])
        self.assertIn("malformed", comparison["notes"][0])
        self.assertIn("Repeat run 1", comparison["notes"][0])

    def test_no_repeat_runs_renders_nothing(self):
        workload = Workload(ops=200, clients=2)
        result = run_workload(DictClient, workload, "baseline (dict)")
        text = render_markdown([result], workload, "kvbench")
        self.assertNotIn("Fastest vs slowest", text)
        parsed = json.loads(render_json([result], workload, "kvbench"))
        self.assertNotIn("repeat", parsed["results"][0])


class TestRepeatPerOpFastestSlowestComparison(unittest.TestCase):
    def _result_with_per_op_speeds(self):
        # Three DictClient runs with forced per-op ops/sec, so
        # the per-op picks are deterministic and differ from the
        # overall picks: overall run 2 is fastest and run 1
        # slowest, but SET is fastest in run 3 and slowest in run
        # 1, while GET is fastest in run 1 and slowest in run 3.
        # The per-op figures and histograms stay the runs' own,
        # so the rows stay real.
        workload = Workload(ops=200, clients=2)
        result = run_repeated_workload(DictClient, workload,
                                       "baseline (dict)", 3)
        per_op_speeds = {
            "SET": (10000.0, 20000.0, 30000.0),
            "GET": (30000.0, 20000.0, 10000.0),
        }
        for entry, ops_per_sec in zip(result.repeat_runs,
                                      (10000.0, 20000.0, 15000.0)):
            entry["ops_per_sec"] = ops_per_sec
        for entry in result.repeat_runs:
            for op, speeds in per_op_speeds.items():
                if op in entry["per_op"]:
                    entry["per_op"][op]["ops_per_sec"] = \
                        speeds[entry["run"] - 1]
        return result

    def test_per_op_picks_by_that_ops_ops_sec(self):
        result = self._result_with_per_op_speeds()
        runs = {entry["run"]: entry for entry in result.repeat_runs}
        # SET's own winner is run 3, its slowest run 1 — not the
        # overall fastest (run 2).
        set_comparison = _per_op_fastest_slowest_histogram_comparison(
            result.repeat_runs, "SET")
        self.assertEqual(set_comparison["op"], "SET")
        self.assertEqual(set_comparison["from"], "slowest")
        self.assertEqual(set_comparison["to"], "fastest")
        self.assertEqual(set_comparison["fastest_run"], 3)
        self.assertEqual(set_comparison["slowest_run"], 1)
        self.assertEqual(set_comparison["notes"], [])
        self.assertEqual(len(set_comparison["rows"]), 1)
        row = set_comparison["rows"][0]
        self.assertEqual(row["op"], "SET")
        self.assertEqual(row["p50_from_ms"],
                         runs[1]["per_op"]["SET"]["p50_ms"])
        self.assertEqual(row["p50_to_ms"],
                         runs[3]["per_op"]["SET"]["p50_ms"])
        self.assertEqual(row["p99_from_ms"],
                         runs[1]["per_op"]["SET"]["p99_ms"])
        self.assertEqual(row["p99_to_ms"],
                         runs[3]["per_op"]["SET"]["p99_ms"])
        self.assertIsNotNone(row["bucket_drift_pp"])
        self.assertIsNotNone(row["bucket_drift_bucket"])
        self.assertEqual(
            set_comparison["fastest_histogram"],
            runs[3]["histograms_by_op"]["SET"])
        self.assertEqual(
            set_comparison["slowest_histogram"],
            runs[1]["histograms_by_op"]["SET"])
        # GET's own winner is run 1, its slowest run 3 — the
        # reverse of SET, and neither is the overall winner.
        get_comparison = _per_op_fastest_slowest_histogram_comparison(
            result.repeat_runs, "GET")
        self.assertEqual(get_comparison["fastest_run"], 1)
        self.assertEqual(get_comparison["slowest_run"], 3)
        self.assertEqual(get_comparison["notes"], [])
        self.assertEqual(len(get_comparison["rows"]), 1)
        self.assertEqual(get_comparison["rows"][0]["op"], "GET")
        self.assertEqual(
            get_comparison["fastest_histogram"],
            runs[1]["histograms_by_op"]["GET"])
        self.assertEqual(
            get_comparison["slowest_histogram"],
            runs[3]["histograms_by_op"]["GET"])

    def test_rows_agree_with_shared_rows(self):
        result = self._result_with_per_op_speeds()
        runs = {entry["run"]: entry for entry in result.repeat_runs}
        for op, fastest_run, slowest_run in (
                ("SET", 3, 1), ("GET", 1, 3)):
            comparison = _per_op_fastest_slowest_histogram_comparison(
                result.repeat_runs, op)
            expected = _histogram_comparison_rows_from(
                {op: _histograms_or_none(
                    runs[slowest_run]["histograms_by_op"])[op]},
                {op: _histograms_or_none(
                    runs[fastest_run]["histograms_by_op"])[op]},
                runs[slowest_run]["per_op"],
                runs[fastest_run]["per_op"])
            # The row also carries each side's error count for
            # the op, from the picked runs' own per-op entries.
            for row in expected:
                row["errors_from"] = runs[slowest_run]["per_op"][
                    row["op"]]["errors"]
                row["errors_to"] = runs[fastest_run]["per_op"][
                    row["op"]]["errors"]
            self.assertEqual(comparison["rows"], expected)

    def test_per_op_comparison_in_markdown_and_json(self):
        result = self._result_with_per_op_speeds()
        workload = Workload(ops=200, clients=2, repeat=3)
        text = render_markdown([result], workload, "kvbench")
        # One per-op section per op that ran, in the main repeat
        # section, with the op's sentence and its table.
        for op in ("SET", "GET", "INCR", "DEL"):
            self.assertIn(
                f"##### baseline (dict) — {op} fastest vs slowest "
                "repeat run", text)
            self.assertIn(
                f"##### baseline (dict) — {op} fastest vs slowest "
                "repeat run histogram comparison", text)
        self.assertIn("Fastest run 3 vs slowest run 1 for SET", text)
        self.assertIn("Fastest run 1 vs slowest run 3 for GET", text)
        # Each per-op section also draws the fastest and slowest
        # runs' histogram blocks for that op alone, next to its
        # table — fastest first, then slowest — from the bucket
        # lists the comparison already carries.
        for op, fastest_run, slowest_run in (
                ("SET", 3, 1), ("GET", 1, 3)):
            self.assertIn(
                f"##### baseline (dict) — {op} fastest repeat run "
                f"(run {fastest_run}) latency histogram", text)
            self.assertIn(
                f"##### baseline (dict) — {op} slowest repeat run "
                f"(run {slowest_run}) latency histogram", text)
        parsed = json.loads(render_json([result], workload, "kvbench"))
        per_op = parsed["results"][0]["repeat"][
            "histogram_comparison"]["per_op"]
        runs = {entry["run"]: entry
                for entry in result.repeat_runs}
        self.assertEqual(set(per_op), set(runs[1]["per_op"]))
        for op, comparison in per_op.items():
            # The JSON per-op comparison is the same dict the
            # Markdown section renders, from the same helper.
            self.assertEqual(
                comparison,
                _per_op_fastest_slowest_histogram_comparison(
                    result.repeat_runs, op))
            self.assertEqual(comparison["notes"], [])
            self.assertEqual(len(comparison["rows"]), 1)
            self.assertEqual(comparison["rows"][0]["op"], op)

    def test_identical_per_op_ops_sec_renders_a_note(self):
        result = self._result_with_per_op_speeds()
        for entry in result.repeat_runs:
            entry["per_op"]["SET"]["ops_per_sec"] = 10000.0
        comparison = _per_op_fastest_slowest_histogram_comparison(
            result.repeat_runs, "SET")
        self.assertIsNone(comparison["rows"])
        self.assertIsNone(comparison["fastest_histogram"])
        self.assertIsNone(comparison["slowest_histogram"])
        self.assertEqual(
            comparison["notes"],
            ["The fastest and slowest repeat runs for SET are the "
             "same run, so there is no fastest-vs-slowest "
             "histogram comparison for SET."])
        workload = Workload(ops=200, clients=2, repeat=3)
        text = render_markdown([result], workload, "kvbench")
        self.assertIn("The fastest and slowest repeat runs for SET "
                      "are the same run, so there is no "
                      "fastest-vs-slowest histogram comparison for "
                      "SET.", text)
        # No comparison table means no histogram blocks for SET
        # either — the note already names the reason.
        self.assertNotIn("SET fastest repeat run", text)
        self.assertNotIn("SET slowest repeat run", text)
        parsed = json.loads(render_json([result], workload, "kvbench"))
        self.assertEqual(
            parsed["results"][0]["repeat"]["histogram_comparison"]
            ["per_op"]["SET"],
            comparison)

    def test_op_in_one_run_only_renders_a_note(self):
        result = self._result_with_per_op_speeds()
        # Only run 1 ran GET: the other runs lose the op.
        for entry in result.repeat_runs[1:]:
            del entry["per_op"]["GET"]
        comparison = _per_op_fastest_slowest_histogram_comparison(
            result.repeat_runs, "GET")
        self.assertIsNone(comparison["rows"])
        self.assertEqual(
            comparison["notes"],
            ["Only one repeat run ran GET, so there is no "
             "fastest-vs-slowest histogram comparison for GET."])

    def test_missing_histogram_for_picked_run_renders_a_note(self):
        result = self._result_with_per_op_speeds()
        # The fastest run for SET (run 3) loses its SET buckets.
        del result.repeat_runs[2]["histograms_by_op"]["SET"]
        comparison = _per_op_fastest_slowest_histogram_comparison(
            result.repeat_runs, "SET")
        self.assertIsNone(comparison["rows"])
        self.assertEqual(
            comparison["notes"],
            ["Repeat run 3 (the fastest run for SET) carries no "
             "histogram for SET, so there is no fastest-vs-slowest "
             "histogram comparison for SET."])
        # The fastest run loses its histograms entirely: same, by
        # the no-per-op-histograms note.
        result = self._result_with_per_op_speeds()
        del result.repeat_runs[2]["histograms_by_op"]
        comparison = _per_op_fastest_slowest_histogram_comparison(
            result.repeat_runs, "SET")
        self.assertIsNone(comparison["rows"])
        self.assertEqual(
            comparison["notes"],
            ["Repeat run 3 (the fastest run for SET) carries no "
             "per-op histograms, so there is no fastest-vs-slowest "
             "histogram comparison for SET."])

    def test_single_repeat_run_per_op_sections_render_notes(self):
        workload = Workload(ops=200, clients=2)
        result = run_repeated_workload(DictClient, workload,
                                       "baseline (dict)", 1)
        text = render_markdown([result], workload, "kvbench")
        self.assertIn("Only one repeat run ran SET, so there is no "
                      "fastest-vs-slowest histogram comparison for "
                      "SET.", text)
        parsed = json.loads(render_json([result], workload, "kvbench"))
        per_op = parsed["results"][0]["repeat"][
            "histogram_comparison"]["per_op"]
        self.assertEqual(set(per_op), set(result.repeat_runs[0]
                                          ["per_op"]))
        for op, comparison in per_op.items():
            self.assertIsNone(comparison["rows"])
            self.assertEqual(
                comparison["notes"],
                [f"Only one repeat run ran {op}, so there is no "
                 "fastest-vs-slowest histogram comparison "
                 f"for {op}."])


class TestRepeatCli(unittest.TestCase):
    def test_repeat_run_records_per_run_values_in_json(self):
        server = _start_server()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                output = os.path.join(tmp, "report.md")
                out = StringIO()
                with redirect_stdout(out):
                    code = main([
                        "--host", "127.0.0.1",
                        "--port", str(server.server_address[1]),
                        "--ops", "200", "--clients", "2",
                        "--repeat", "3",
                        "--output", output,
                    ])
                self.assertEqual(code, 0)
                stdout = out.getvalue()
                self.assertIn("run 1/3:", stdout)
                self.assertIn("run 3/3:", stdout)
                self.assertIn("median of 3 runs", stdout)
                with open(os.path.join(tmp, "report.json"),
                          encoding="utf-8") as f:
                    doc = json.load(f)
                self.assertEqual(doc["workload"]["repeat"], 3)
                entry = doc["results"][0]
                self.assertEqual(len(entry["repeat"]["runs"]), 3)
                runs = entry["repeat"]["runs"]
                self.assertEqual(
                    entry["ops_per_sec"],
                    _median_of([r["ops_per_sec"] for r in runs]))
                self.assertEqual(
                    entry["summary"]["p99_ms"],
                    _median_of([r["p99_ms"] for r in runs]))
                self.assertEqual(
                    entry["repeat"]["median_ops_per_sec"],
                    entry["ops_per_sec"])
                self.assertEqual(
                    entry["repeat"]["median_p99_ms"],
                    entry["summary"]["p99_ms"])
                # Each run carries its own per-op histograms, in
                # both reports.
                for run in runs:
                    self.assertEqual(set(run["histograms_by_op"]),
                                     set(run["per_op"]))
                    for op, buckets in run["histograms_by_op"].items():
                        self.assertEqual(
                            sum(b["count"] for b in buckets),
                            run["per_op"][op]["ops"])
                with open(output, encoding="utf-8") as f:
                    text = f.read()
                self.assertIn("Repeat runs", text)
                self.assertIn("Median of 3 runs", text)
                self.assertIn("- Repeat: 3 runs", text)
                self.assertIn("#### Run 1 — per-op latency histogram",
                              text)
                self.assertIn("#### Run 3 — per-op latency histogram",
                              text)
        finally:
            server.shutdown()
            server.server_close()


class TestSingleRunJsonUnchanged(unittest.TestCase):
    def test_no_repeat_keys_for_a_single_run(self):
        server = _start_server()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                output = os.path.join(tmp, "report.md")
                out = StringIO()
                with redirect_stdout(out):
                    code = main([
                        "--host", "127.0.0.1",
                        "--port", str(server.server_address[1]),
                        "--ops", "200", "--clients", "2",
                        "--output", output,
                    ])
                self.assertEqual(code, 0)
                self.assertNotIn("median of", out.getvalue())
                with open(os.path.join(tmp, "report.json"),
                          encoding="utf-8") as f:
                    doc = json.load(f)
                self.assertNotIn("repeat", doc["workload"])
                self.assertNotIn("repeat", doc["results"][0])
                with open(output, encoding="utf-8") as f:
                    text = f.read()
                self.assertNotIn("Repeat runs", text)
        finally:
            server.shutdown()
            server.server_close()

    def test_explicit_repeat_one_keeps_the_old_shape(self):
        server = _start_server()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                output = os.path.join(tmp, "report.md")
                out = StringIO()
                with redirect_stdout(out):
                    code = main([
                        "--host", "127.0.0.1",
                        "--port", str(server.server_address[1]),
                        "--ops", "200", "--clients", "2",
                        "--repeat", "1",
                        "--output", output,
                    ])
                self.assertEqual(code, 0)
                with open(os.path.join(tmp, "report.json"),
                          encoding="utf-8") as f:
                    doc = json.load(f)
                self.assertNotIn("repeat", doc["workload"])
                self.assertNotIn("repeat", doc["results"][0])
        finally:
            server.shutdown()
            server.server_close()

    def test_to_json_dict_shape_for_a_plain_result(self):
        # A result built the old way (no repeat fields set) renders
        # exactly the old keys, in the old order.
        workload = Workload(ops=200, clients=2)
        result = run_repeated_workload(DictClient, workload,
                                       "baseline (dict)", 1)
        plain = type(result)(
            name=result.name, ops=result.ops,
            elapsed_s=result.elapsed_s, errors=result.errors,
            latencies_ns=list(result.latencies_ns),
            times_s=list(result.times_s),
            latencies_by_op=dict(result.latencies_by_op))
        doc = to_json_dict([plain], workload, "kvbench")
        self.assertNotIn("repeat", doc["workload"])
        self.assertNotIn("repeat", doc["results"][0])


class TestSpreadSummary(unittest.TestCase):
    def test_known_values(self):
        entry = spread_summary([100, 120, 110])
        self.assertEqual(entry["min"], 100)
        self.assertEqual(entry["median"], 110)
        self.assertEqual(entry["max"], 120)
        self.assertEqual(entry["spread"], 20)
        self.assertAlmostEqual(entry["spread_pct"], 20 / 110 * 100)

    def test_even_count_median_is_the_mean_of_the_middle_two(self):
        entry = spread_summary([10, 30])
        self.assertEqual(entry["median"], 20)
        self.assertEqual(entry["spread"], 20)
        self.assertAlmostEqual(entry["spread_pct"], 100.0)

    def test_identical_values_have_zero_spread(self):
        entry = spread_summary([50, 50, 50])
        self.assertEqual(entry["spread"], 0)
        self.assertEqual(entry["spread_pct"], 0.0)

    def test_zero_median_gives_null_percentage(self):
        # A percentage of a zero median is meaningless: the spread
        # still reports, but the percentage is null, not a
        # division-by-zero number.
        entry = spread_summary([0, 0, 5])
        self.assertEqual(entry["min"], 0)
        self.assertEqual(entry["median"], 0)
        self.assertEqual(entry["max"], 5)
        self.assertEqual(entry["spread"], 5)
        self.assertIsNone(entry["spread_pct"])

    def test_empty_raises(self):
        with self.assertRaises(ValueError):
            spread_summary([])


class TestRepeatSpread(unittest.TestCase):
    def test_spread_matches_the_per_run_values(self):
        workload = Workload(ops=200, clients=2)
        result = run_repeated_workload(DictClient, workload,
                                       "baseline (dict)", 3)
        runs = result.repeat_runs
        ops_values = sorted(e["ops_per_sec"] for e in runs)
        overall_ops = result.repeat_spread["overall"]["ops_per_sec"]
        self.assertEqual(overall_ops["min"], ops_values[0])
        self.assertEqual(overall_ops["median"],
                         _median_of(ops_values))
        self.assertEqual(overall_ops["max"], ops_values[-1])
        self.assertEqual(overall_ops["spread"],
                         ops_values[-1] - ops_values[0])
        self.assertAlmostEqual(
            overall_ops["spread_pct"],
            (ops_values[-1] - ops_values[0])
            / _median_of(ops_values) * 100)
        p99_values = sorted(e["p99_ms"] for e in runs)
        overall_p99 = result.repeat_spread["overall"]["p99_ms"]
        self.assertEqual(overall_p99["min"], p99_values[0])
        self.assertEqual(overall_p99["median"], _median_of(p99_values))
        self.assertEqual(overall_p99["max"], p99_values[-1])
        self.assertEqual(overall_p99["spread"],
                         p99_values[-1] - p99_values[0])
        for op in ("SET", "GET", "INCR"):
            op_ops = sorted(e["per_op"][op]["ops_per_sec"]
                            for e in runs)
            entry = result.repeat_spread["per_op"][op]["ops_per_sec"]
            self.assertEqual(entry["min"], op_ops[0])
            self.assertEqual(entry["median"], _median_of(op_ops))
            self.assertEqual(entry["max"], op_ops[-1])
            self.assertEqual(entry["spread"], op_ops[-1] - op_ops[0])
            op_p99 = sorted(e["per_op"][op]["p99_ms"] for e in runs)
            entry = result.repeat_spread["per_op"][op]["p99_ms"]
            self.assertEqual(entry["min"], op_p99[0])
            self.assertEqual(entry["median"], _median_of(op_p99))
            self.assertEqual(entry["max"], op_p99[-1])

    def test_spread_renders_in_json_and_markdown(self):
        workload = Workload(ops=200, clients=2, repeat=3)
        result = run_repeated_workload(DictClient, workload,
                                       "baseline (dict)", 3)
        parsed = json.loads(render_json([result], workload, "kvbench"))
        spread = parsed["results"][0]["repeat"]["spread"]
        self.assertEqual(set(spread), {"overall", "per_op"})
        self.assertEqual(set(spread["overall"]),
                         {"ops_per_sec", "p99_ms"})
        for entry in (spread["overall"]["ops_per_sec"],
                      spread["overall"]["p99_ms"]):
            self.assertEqual(set(entry), {
                "min", "median", "max", "spread", "spread_pct"})
        for op, entry in spread["per_op"].items():
            self.assertEqual(set(entry), {"ops_per_sec", "p99_ms"})
        text = render_markdown([result], workload, "kvbench")
        self.assertIn("Repeat-run spread", text)
        self.assertIn("| ops/sec |", text)
        self.assertIn("| p99 (ms) |", text)
        self.assertIn("| SET ops/sec |", text)
        self.assertIn("| SET p99 (ms) |", text)

    def test_single_run_has_no_spread(self):
        workload = Workload(ops=200, clients=2)
        result = run_repeated_workload(DictClient, workload,
                                       "baseline (dict)", 1)
        self.assertEqual(result.repeat_spread, {})
        parsed = json.loads(render_json([result], workload, "kvbench"))
        self.assertNotIn("spread", parsed["results"][0]["repeat"])
        text = render_markdown([result], workload, "kvbench")
        self.assertNotIn("Repeat-run spread", text)

    def test_zero_median_spread_renders_null_and_n_a(self):
        # A hand-built spread with a zero median: JSON carries
        # null for the percentage and Markdown shows n/a.
        workload = Workload(ops=200, clients=2, repeat=3)
        result = run_repeated_workload(DictClient, workload,
                                       "baseline (dict)", 3)
        result.repeat_spread = {
            "overall": {
                "ops_per_sec": {
                    "min": 0.0, "median": 0.0, "max": 5.0,
                    "spread": 5.0, "spread_pct": None,
                },
                "p99_ms": {
                    "min": 0.1, "median": 0.2, "max": 0.3,
                    "spread": 0.2, "spread_pct": 100.0,
                },
            },
            "per_op": {},
        }
        parsed = json.loads(render_json([result], workload, "kvbench"))
        ops = parsed["results"][0]["repeat"]["spread"]["overall"]
        self.assertIsNone(ops["ops_per_sec"]["spread_pct"])
        self.assertEqual(ops["p99_ms"]["spread_pct"], 100.0)
        text = render_markdown([result], workload, "kvbench")
        self.assertIn("Repeat-run spread", text)
        self.assertIn("n/a", text)


class TestRepeatPerOpErrors(unittest.TestCase):
    def _flaky_workload(self):
        return Workload(ops=200, clients=2, keys=20, value_size=8,
                        set_weight=50, get_weight=40, incr_weight=10)

    def _flaky_client(self, fail_every):
        # A client that fails every SET (fail_every=True) or every
        # other SET (fail_every=False), but serves the rest — so a
        # repeat run has real per-op errors to record.
        import threading

        class FlakySetClient:
            def __init__(self):
                self._inner = DictClient()
                self._lock = threading.Lock()
                self._sets = 0

            def command(self, *args):
                if args[0] == "SET":
                    with self._lock:
                        self._sets += 1
                        fail = (fail_every
                                or self._sets % 2 == 0)
                    if fail:
                        raise RuntimeError("SET rejected")
                return self._inner.command(*args)

            def pipeline(self, commands):
                replies = []
                for cmd in commands:
                    try:
                        replies.append(self.command(*cmd))
                    except Exception as exc:  # noqa: BLE001
                        replies.append(exc)
                return replies

            def close(self):
                pass

        return FlakySetClient

    def test_per_run_summaries_carry_per_op_errors(self):
        # Each repeat run's per-op entries carry that run's own
        # error counts: SET failed in every run, GET/INCR never
        # did, and the per-op counts add back up to the run's
        # total errors.
        result = run_repeated_workload(
            self._flaky_client(fail_every=False),
            self._flaky_workload(), "flaky", 3)
        self.assertEqual(len(result.repeat_runs), 3)
        for run in result.repeat_runs:
            self.assertGreater(run["errors"], 0)
            self.assertGreater(run["per_op"]["SET"]["errors"], 0)
            self.assertEqual(run["per_op"]["GET"]["errors"], 0)
            self.assertEqual(run["per_op"]["INCR"]["errors"], 0)
            self.assertEqual(
                sum(entry["errors"]
                    for entry in run["per_op"].values()),
                run["errors"])

    def test_per_run_summary_carries_error_only_op_errors(self):
        # A client that fails every SET: each run's SET entry
        # carries null latencies and its error count, like the
        # run's own per-op summary.
        result = run_repeated_workload(
            self._flaky_client(fail_every=True),
            self._flaky_workload(), "flaky", 2)
        self.assertEqual(len(result.repeat_runs), 2)
        for run in result.repeat_runs:
            self.assertGreater(run["errors"], 0)
            set_entry = run["per_op"]["SET"]
            self.assertEqual(set_entry["ops"], 0)
            self.assertIsNone(set_entry["p99_ms"])
            self.assertIsNone(set_entry["p50_ms"])
            self.assertEqual(set_entry["errors"], run["errors"])

    def test_per_op_deltas_carry_errors_and_render_error_columns(self):
        # The fastest-vs-slowest per-op delta rows carry each
        # side's error counts, and the Markdown table shows an
        # Errors column per side — so a noisy repeat run shows
        # whether the op that moved also started failing.
        result = run_repeated_workload(
            self._flaky_client(fail_every=False),
            self._flaky_workload(), "flaky", 3)
        comparison = _repeat_fastest_slowest_histogram_comparison(result)
        runs = {entry["run"]: entry for entry in result.repeat_runs}
        fastest = runs[comparison["fastest_run"]]
        slowest = runs[comparison["slowest_run"]]
        deltas = {row["op"]: row
                  for row in comparison["per_op_deltas"]}
        for op, row in deltas.items():
            self.assertEqual(row["errors"],
                             fastest["per_op"][op]["errors"])
            self.assertEqual(row["baseline_errors"],
                             slowest["per_op"][op]["errors"])
        self.assertGreater(deltas["SET"]["errors"], 0)
        workload = Workload(ops=200, clients=2, repeat=3)
        text = render_markdown([result], workload, "kvbench")
        self.assertIn("Errors fastest", text)
        self.assertIn("Errors slowest", text)
        parsed = json.loads(render_json([result], workload, "kvbench"))
        self.assertEqual(
            parsed["results"][0]["repeat"]["histogram_comparison"]
            ["per_op_deltas"],
            comparison["per_op_deltas"])
        # The JSON report's per-run summaries carry the counts
        # too, under each run's per-op entry.
        for run in parsed["results"][0]["repeat"]["runs"]:
            self.assertGreater(run["per_op"]["SET"]["errors"], 0)
            self.assertEqual(run["per_op"]["GET"]["errors"], 0)

    def test_histogram_rows_carry_errors_and_agree_with_delta_table(self):
        # The fastest-vs-slowest histogram comparison rows carry
        # each side's per-op error count — SET failed in both
        # picked runs — from the same per-op entries the delta
        # table reads, so the two tables cannot disagree, and
        # the Markdown histogram table shows an Errors column
        # per side, in the same JSON dict the report carries.
        result = run_repeated_workload(
            self._flaky_client(fail_every=False),
            self._flaky_workload(), "flaky", 3)
        for entry, ops_per_sec in zip(result.repeat_runs,
                                      (10000.0, 20000.0, 15000.0)):
            entry["ops_per_sec"] = ops_per_sec
        comparison = _repeat_fastest_slowest_histogram_comparison(result)
        runs = {entry["run"]: entry for entry in result.repeat_runs}
        fastest = runs[comparison["fastest_run"]]
        slowest = runs[comparison["slowest_run"]]
        deltas = {row["op"]: row
                  for row in comparison["per_op_deltas"]}
        rows = {row["op"]: row for row in comparison["rows"]}
        for op, row in rows.items():
            self.assertEqual(row["errors_from"],
                             slowest["per_op"][op]["errors"])
            self.assertEqual(row["errors_to"],
                             fastest["per_op"][op]["errors"])
            # The same counts the delta table shows for the op.
            self.assertEqual(row["errors_from"],
                             deltas[op]["baseline_errors"])
            self.assertEqual(row["errors_to"], deltas[op]["errors"])
        self.assertGreater(rows["SET"]["errors_from"], 0)
        self.assertGreater(rows["SET"]["errors_to"], 0)
        self.assertEqual(rows["GET"]["errors_from"], 0)
        self.assertEqual(rows["GET"]["errors_to"], 0)
        workload = Workload(ops=200, clients=2, repeat=3)
        text = render_markdown([result], workload, "kvbench")
        self.assertIn("Errors slowest", text)
        self.assertIn("Errors fastest", text)
        parsed = json.loads(render_json([result], workload, "kvbench"))
        self.assertEqual(
            parsed["results"][0]["repeat"]["histogram_comparison"]
            ["rows"],
            comparison["rows"])

    def test_per_op_histogram_rows_carry_errors(self):
        # The per-op fastest-vs-slowest comparison for one op
        # carries that op's error count on each side too — SET
        # failed in both of its picked runs — and the Markdown
        # per-op histogram table shows the Errors columns.
        result = run_repeated_workload(
            self._flaky_client(fail_every=False),
            self._flaky_workload(), "flaky", 3)
        runs = {entry["run"]: entry for entry in result.repeat_runs}
        comparison = _per_op_fastest_slowest_histogram_comparison(
            result.repeat_runs, "SET")
        self.assertEqual(len(comparison["rows"]), 1)
        row = comparison["rows"][0]
        fastest = runs[comparison["fastest_run"]]
        slowest = runs[comparison["slowest_run"]]
        self.assertEqual(row["errors_from"],
                         slowest["per_op"]["SET"]["errors"])
        self.assertEqual(row["errors_to"],
                         fastest["per_op"]["SET"]["errors"])
        self.assertGreater(row["errors_from"], 0)
        self.assertGreater(row["errors_to"], 0)
        workload = Workload(ops=200, clients=2, repeat=3)
        text = render_markdown([result], workload, "kvbench")
        self.assertIn("Errors slowest", text)
        self.assertIn("Errors fastest", text)
        parsed = json.loads(render_json([result], workload, "kvbench"))
        self.assertEqual(
            parsed["results"][0]["repeat"]["histogram_comparison"]
            ["per_op"]["SET"]["rows"],
            comparison["rows"])

    def test_histogram_rows_without_error_counts_read_na(self):
        # Per-run summaries built before 0.96.0 carry no
        # "errors" key: their histogram comparison rows read
        # None on both sides — the count is unknown, not zero
        # — and the Markdown table shows no Errors columns.
        def _run(run, ops_per_sec):
            buckets = [{"upper_ms": 0.1, "count": 90},
                       {"upper_ms": 1.0, "count": 10}]
            return {
                "run": run, "ops_per_sec": ops_per_sec,
                "p50_ms": 0.1, "p99_ms": 0.5,
                "per_op": {
                    "SET": {"ops": 90,
                            "ops_per_sec": ops_per_sec * 0.9,
                            "p50_ms": 0.1, "p99_ms": 0.5},
                    "GET": {"ops": 10,
                            "ops_per_sec": ops_per_sec * 0.1,
                            "p50_ms": 0.1, "p99_ms": 0.4},
                },
                "histograms_by_op": {"SET": buckets, "GET": buckets},
            }

        runs = [_run(1, 10000.0), _run(2, 20000.0)]
        comparison = _fastest_slowest_histogram_comparison(runs)
        self.assertTrue(comparison["rows"])
        for row in comparison["rows"]:
            self.assertIsNone(row["errors_from"])
            self.assertIsNone(row["errors_to"])
        lines = _fastest_slowest_comparison_lines(
            comparison, "### Fastest vs slowest repeat run",
            "#### histogram comparison", "#### per-op deltas")
        self.assertNotIn("Errors", "\n".join(lines))

    def test_per_op_deltas_without_error_counts_render_no_columns(self):
        # A per-run summary built before 0.96.0 carries no
        # "errors" key: its side reads n/a — the count is
        # unknown, not zero — and the table shows no Errors
        # columns at all.
        fastest = {
            "run": 2, "ops_per_sec": 20000.0, "p99_ms": 0.5,
            "per_op": {
                "SET": {"ops": 90, "ops_per_sec": 9000.0,
                        "p50_ms": 0.1, "p99_ms": 0.5},
                "GET": {"ops": 80, "ops_per_sec": 8000.0,
                        "p50_ms": 0.1, "p99_ms": 0.4},
            },
        }
        slowest = {
            "run": 1, "ops_per_sec": 10000.0, "p99_ms": 1.0,
            "per_op": {
                "SET": {"ops": 90, "ops_per_sec": 4500.0,
                        "p50_ms": 0.2, "p99_ms": 1.0},
                "GET": {"ops": 80, "ops_per_sec": 4000.0,
                        "p50_ms": 0.2, "p99_ms": 0.8},
            },
        }
        deltas = _repeat_per_op_deltas(fastest, slowest)
        self.assertEqual(len(deltas), 2)
        for row in deltas:
            self.assertIsNone(row["errors"])
            self.assertIsNone(row["baseline_errors"])
        lines = _per_op_delta_table_lines(
            "per-op deltas", deltas,
            current_label="fastest", baseline_label="slowest")
        self.assertNotIn("Errors", "\n".join(lines))


if __name__ == "__main__":
    unittest.main()
