"""Tests for the kvbench workload runner and dict baseline."""

import time
import unittest

from kvbench.bench import DictClient, DictStore, Workload, \
    format_duration, run_client_sweep, run_keyspace_sweep, \
    run_repeated_workload, run_value_size_sweep, run_workload


class TestDictBaseline(unittest.TestCase):
    def test_set_get_incr_del(self):
        store = DictStore()
        self.assertEqual(store.command("SET", "k", "v"), "OK")
        self.assertEqual(store.command("GET", "k"), "v")
        self.assertIsNone(store.command("GET", "missing"))
        self.assertEqual(store.command("INCR", "n"), 1)
        self.assertEqual(store.command("INCR", "n"), 2)
        # DEL removes the key and reports 1; deleting a missing key
        # reports 0, not an error — the same replies a real server
        # gives, so the runner measures DELs like any other op.
        self.assertEqual(store.command("DEL", "k"), 1)
        self.assertIsNone(store.command("GET", "k"))
        self.assertEqual(store.command("DEL", "k"), 0)
        self.assertEqual(store.command("DEL", "missing"), 0)
        self.assertEqual(store.command("PING"), "PONG")

    def test_baseline_run_completes(self):
        workload = Workload(ops=200, clients=4, keys=20, value_size=8)
        result = run_workload(DictClient, workload, "baseline (dict)")
        self.assertEqual(result.ops, 200)
        self.assertEqual(result.errors, 0)
        self.assertGreater(result.ops_per_sec, 0)
        self.assertEqual(result.summary["count"], 200)
        self.assertGreaterEqual(result.summary["p50_ms"], 0)

    def test_pipelined_run_completes(self):
        workload = Workload(ops=200, clients=4, keys=20, value_size=8,
                            pipeline=10)
        result = run_workload(DictClient, workload, "baseline (dict)")
        self.assertEqual(result.ops, 200)
        self.assertEqual(result.errors, 0)
        self.assertGreater(result.ops_per_sec, 0)
        self.assertEqual(result.summary["count"], 200)

    def test_mix_ratio_honored_within_tolerance(self):
        # A 20:80:0 mix over 5000 ops should land near 20% SET /
        # 80% GET, with no INCRs at all. Tolerance is wide (±5pp)
        # against the ~0.6pp sampling error at this size.
        workload = Workload(ops=5000, clients=4, keys=50, value_size=8,
                            set_weight=20, get_weight=80, incr_weight=0,
                            del_weight=0)
        result = run_workload(DictClient, workload, "baseline (dict)")
        per_op = result.per_op_summary
        self.assertEqual(set(per_op), {"SET", "GET"})
        set_share = per_op["SET"]["count"] / result.ops
        get_share = per_op["GET"]["count"] / result.ops
        self.assertAlmostEqual(set_share, 0.20, delta=0.05)
        self.assertAlmostEqual(get_share, 0.80, delta=0.05)
        self.assertEqual(
            per_op["SET"]["count"] + per_op["GET"]["count"], result.ops)

    def test_per_op_stats_split_latencies(self):
        workload = Workload(ops=2000, clients=4, keys=20, value_size=8,
                            set_weight=50, get_weight=40, incr_weight=10,
                            del_weight=0)
        result = run_workload(DictClient, workload, "baseline (dict)")
        per_op = result.per_op_summary
        self.assertEqual(set(per_op), {"SET", "GET", "INCR"})
        total = sum(s["count"] for s in per_op.values())
        self.assertEqual(total, result.ops)
        self.assertEqual(total, result.summary["count"])
        for op, s in per_op.items():
            self.assertGreater(s["count"], 0)
            self.assertGreater(s["ops_per_sec"], 0)
            self.assertGreaterEqual(s["mean_ms"], 0)
            self.assertGreaterEqual(s["p50_ms"], 0)
            self.assertGreaterEqual(s["p95_ms"], s["p50_ms"])
            self.assertGreaterEqual(s["p99_ms"], s["p95_ms"])
        # Per-op ops/sec adds back up to the overall rate.
        combined = sum(s["ops_per_sec"] for s in per_op.values())
        self.assertAlmostEqual(combined, result.ops_per_sec, delta=1.0)

    def test_per_op_empty_for_unrun_ops(self):
        # A SET-only mix reports SET alone; no empty op rows.
        workload = Workload(ops=200, clients=2, keys=20, value_size=8,
                            set_weight=100, get_weight=0, incr_weight=0,
                            del_weight=0)
        result = run_workload(DictClient, workload, "baseline (dict)")
        self.assertEqual(set(result.per_op_summary), {"SET"})
        self.assertEqual(result.per_op_summary["SET"]["count"], 200)

    def test_pipelined_run_with_uneven_split(self):
        # 203 ops across 4 clients with depth 10 leaves partial batches
        # on every thread; every op must still be counted exactly once.
        workload = Workload(ops=203, clients=4, keys=20, value_size=8,
                            pipeline=10)
        result = run_workload(DictClient, workload, "baseline (dict)")
        self.assertEqual(result.ops, 203)
        self.assertEqual(result.errors, 0)
        self.assertEqual(result.summary["count"], 203)

    def test_pipeline_depth_one_matches_sequential(self):
        workload = Workload(ops=200, clients=4, keys=20, value_size=8,
                            pipeline=1)
        result = run_workload(DictClient, workload, "baseline (dict)")
        self.assertEqual(result.ops, 200)
        self.assertEqual(result.errors, 0)
        self.assertEqual(result.summary["count"], 200)

    def test_dict_client_pipeline_captures_errors(self):
        client = DictClient()
        replies = client.pipeline([
            ("SET", "k", "v"),
            ("BOGUS", "k"),
            ("GET", "k"),
        ])
        self.assertEqual(replies[0], "OK")
        self.assertIsInstance(replies[1], ValueError)
        self.assertEqual(replies[2], "v")

    def test_errors_split_by_op(self):
        # A client that fails every SET (but serves GET/INCR) must
        # record the failures per op, so a per-op error-rate SLO can
        # gate on SET alone. SET attempts are errors, GET/INCR
        # attempts are successes, and the per-op counts add back up
        # to the global error count.
        class FailingSetClient:
            def __init__(self):
                self._inner = DictClient()

            def command(self, *args):
                if args[0] == "SET":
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

        workload = Workload(ops=200, clients=2, keys=20, value_size=8,
                            set_weight=50, get_weight=40, incr_weight=10)
        result = run_workload(FailingSetClient, workload, "flaky")
        self.assertGreater(result.errors, 0)
        self.assertEqual(sum(result.errors_by_op.values()),
                         result.errors)
        self.assertEqual(set(result.errors_by_op), {"SET"})
        attempted_set = (result.per_op_summary.get("SET", {})
                         .get("count", 0) + result.errors_by_op["SET"])
        self.assertGreater(attempted_set, 0)
        self.assertEqual(result.errors, attempted_set)

    def test_per_op_summary_carries_errors(self):
        # A client that fails every other SET (but serves the rest)
        # must carry the failure count on the SET entry of the
        # per-op summary, with 0 on the ops that never failed — so
        # the per-op stats table can show which op failed, not
        # just the run's total error count.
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
                        fail = self._sets % 2 == 0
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

        workload = Workload(ops=200, clients=2, keys=20, value_size=8,
                            set_weight=50, get_weight=40, incr_weight=10)
        result = run_workload(FlakySetClient, workload, "flaky")
        self.assertGreater(result.errors, 0)
        per_op = result.per_op_summary
        self.assertEqual(set(result.errors_by_op), {"SET"})
        self.assertEqual(per_op["SET"]["errors"],
                         result.errors_by_op["SET"])
        self.assertGreater(per_op["SET"]["errors"], 0)
        self.assertEqual(per_op["GET"]["errors"], 0)
        self.assertEqual(per_op["INCR"]["errors"], 0)
        self.assertEqual(
            sum(s["errors"] for s in per_op.values()), result.errors)

    def test_per_op_summary_errors_zero_without_failures(self):
        workload = Workload(ops=200, clients=2, keys=20, value_size=8,
                            set_weight=50, get_weight=40, incr_weight=10)
        result = run_workload(DictClient, workload, "baseline (dict)")
        self.assertEqual(result.errors, 0)
        for entry in result.per_op_summary.values():
            self.assertEqual(entry["errors"], 0)

    def test_per_op_summary_carries_error_only_op(self):
        # A client that fails every SET (but serves GET/INCR)
        # must still list SET in the per-op summary: 0 successful
        # ops, 0 ops/sec, null latencies (n/a, not a measured
        # 0 ms) and the failed attempts as its error count — so
        # a run that fails every SET still says so per-op instead
        # of only in the run's total. SET has no latency shape,
        # so it stays out of the per-op histograms.
        class FailingSetClient:
            def __init__(self):
                self._inner = DictClient()

            def command(self, *args):
                if args[0] == "SET":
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

        workload = Workload(ops=200, clients=2, keys=20, value_size=8,
                            set_weight=50, get_weight=40, incr_weight=10)
        result = run_workload(FailingSetClient, workload, "flaky")
        self.assertGreater(result.errors, 0)
        per_op = result.per_op_summary
        self.assertIn("SET", per_op)
        self.assertEqual(per_op["SET"]["count"], 0)
        self.assertEqual(per_op["SET"]["ops_per_sec"], 0.0)
        for field in ("mean_ms", "p50_ms", "p95_ms", "p99_ms",
                      "min_ms", "max_ms"):
            self.assertIsNone(per_op["SET"][field])
        self.assertEqual(per_op["SET"]["errors"],
                         result.errors_by_op["SET"])
        self.assertGreater(per_op["SET"]["errors"], 0)
        self.assertEqual(
            sum(s["errors"] for s in per_op.values()), result.errors)
        self.assertNotIn("SET", result.per_op_histograms)
        self.assertIn("GET", result.per_op_histograms)

    def test_repeated_run_with_error_only_op(self):
        # The same failing client under --repeat 2: the median
        # p99 for the error-only op is null (no run measured it),
        # the per-run summaries carry null p99s, and the spread
        # carries no p99 for the op — without crashing the
        # median or spread math on a null.
        class FailingSetClient:
            def __init__(self):
                self._inner = DictClient()

            def command(self, *args):
                if args[0] == "SET":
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

        workload = Workload(ops=200, clients=2, keys=20, value_size=8,
                            set_weight=50, get_weight=40, incr_weight=10)
        result = run_repeated_workload(FailingSetClient, workload,
                                       "flaky", 2)
        self.assertEqual(len(result.repeat_runs), 2)
        self.assertIn("SET", result.per_op_summary)
        self.assertIsNone(result.per_op_summary["SET"]["p99_ms"])
        self.assertIsNone(result.median_per_op["SET"]["p99_ms"])
        self.assertEqual(result.median_per_op["SET"]["ops_per_sec"],
                         0.0)
        for run in result.repeat_runs:
            self.assertIsNone(run["per_op"]["SET"]["p99_ms"])
            self.assertIsNone(run["per_op"]["SET"]["p50_ms"])
        self.assertIn("SET", result.repeat_spread["per_op"])
        self.assertNotIn("p99_ms",
                         result.repeat_spread["per_op"]["SET"])

    def test_whole_batch_failure_split_by_op(self):
        # A client whose pipeline raises outright fails every op in
        # the batch; the failures still split by op.
        class DeadClient:
            def command(self, *args):
                raise ConnectionError("gone")

            def pipeline(self, commands):
                raise ConnectionError("gone")

            def close(self):
                pass

        workload = Workload(ops=40, clients=2, keys=20, value_size=8,
                            set_weight=50, get_weight=40, incr_weight=10,
                            del_weight=0, pipeline=4)
        result = run_workload(DeadClient, workload, "dead")
        self.assertEqual(result.errors, 40)
        self.assertEqual(sum(result.errors_by_op.values()), 40)
        self.assertEqual(set(result.errors_by_op),
                         {"SET", "GET", "INCR"})

    def test_error_times_recorded_per_failure(self):
        # Every failed op records a completion time, so the
        # per-second CSV counts sum to the error total; a clean
        # run records an empty list (a real 0), not None (n/a).
        class FailingSetClient:
            def __init__(self):
                self._inner = DictClient()

            def command(self, *args):
                if args[0] == "SET":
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

        workload = Workload(ops=200, clients=2, keys=20, value_size=8,
                            set_weight=50, get_weight=40, incr_weight=10)
        result = run_workload(FailingSetClient, workload, "flaky")
        self.assertGreater(result.errors, 0)
        self.assertEqual(len(result.error_times_s), result.errors)
        self.assertTrue(all(t >= 0 for t in result.error_times_s))
        self.assertEqual(sum(result.error_time_series),
                         result.errors)
        # The same times split by op: only SETs failed, and the
        # per-op per-second counts sum to the total series.
        self.assertEqual(set(result.error_times_by_op), {"SET"})
        self.assertEqual(len(result.error_times_by_op["SET"]),
                         result.errors)
        self.assertEqual(
            [sum(b["errors_by_op"].values())
             for b in result.per_op_error_time_series],
            result.error_time_series)
        # The same times split by client: one entry per client,
        # lengths summing to the total, and the per-client
        # per-second counts summing to the total series.
        self.assertEqual(set(result.error_times_by_client), {0, 1})
        self.assertEqual(
            sum(len(times)
                for times in result.error_times_by_client.values()),
            result.errors)
        self.assertEqual(
            [sum(b["errors_by_client"].values())
             for b in result.per_client_error_time_series],
            result.error_time_series)
        # Successful completion times split by client too: one
        # entry per client, lengths matching each client's
        # latencies and summing to the successful op count, and
        # the per-client per-second counts summing to the
        # overall series.
        self.assertEqual(set(result.times_by_client), {0, 1})
        for client, client_times in result.times_by_client.items():
            self.assertEqual(
                len(client_times),
                len(result.latencies_by_client[client]))
        self.assertEqual(
            sum(len(times)
                for times in result.times_by_client.values()),
            len(result.latencies_ns))
        self.assertEqual(
            [sum(b["ops_by_client"].values())
             for b in result.per_client_time_series],
            [b["ops"] for b in result.time_series])
        # Successful completion times split by op too: SETs all
        # failed, so only the ops that completed are named, and
        # the per-op per-second counts sum to the overall series.
        self.assertNotIn("SET", result.times_by_op)
        self.assertEqual(
            sum(len(times)
                for times in result.times_by_op.values()),
            len(result.latencies_ns))
        self.assertEqual(
            [sum(b["ops_by_op"].values())
             for b in result.per_op_time_series],
            [b["ops"] for b in result.time_series])
        clean = run_workload(DictClient, workload, "baseline (dict)")
        self.assertEqual(clean.errors, 0)
        self.assertEqual(clean.error_times_s, [])
        # A clean run records an empty map (a real 0), not None.
        self.assertEqual(clean.error_times_by_op, {})
        # ... and an empty list per client (a real 0 each).
        self.assertEqual(clean.error_times_by_client, {0: [], 1: []})
        # A clean run still records every client's completions.
        self.assertEqual(set(clean.times_by_client), {0, 1})
        self.assertEqual(
            sum(len(times)
                for times in clean.times_by_client.values()),
            200)

    def test_whole_batch_failure_records_error_times(self):
        class DeadClient:
            def command(self, *args):
                raise ConnectionError("gone")

            def pipeline(self, commands):
                raise ConnectionError("gone")

            def close(self):
                pass

        workload = Workload(ops=40, clients=2, keys=20, value_size=8,
                            pipeline=4)
        result = run_workload(DeadClient, workload, "dead")
        self.assertEqual(result.errors, 40)
        self.assertEqual(len(result.error_times_s), 40)
        self.assertEqual(sum(result.error_time_series), 40)
        # A whole-batch failure stamps every op in the batch, by
        # op too: the per-op times match the per-op counts.
        self.assertEqual(
            {op: len(times)
             for op, times in result.error_times_by_op.items()},
            result.errors_by_op)
        # By client too: each client's whole batches stamp its
        # share, and the shares sum to the total.
        self.assertEqual(set(result.error_times_by_client), {0, 1})
        self.assertEqual(
            sum(len(times)
                for times in result.error_times_by_client.values()),
            40)
        self.assertEqual(
            [sum(b["errors_by_client"].values())
             for b in result.per_client_error_time_series],
            result.error_time_series)
        # Nothing completed, but each client is still recorded
        # (empty, a real 0 ops) rather than unknown.
        self.assertEqual(result.times_by_client, {0: [], 1: []})
        self.assertEqual(
            [b["ops_by_client"]
             for b in result.per_client_time_series],
            [{"0": 0, "1": 0}] * len(result.error_time_series))
        # By op too: an empty map (recorded, a real 0 for every
        # op that failed), not None (unknown), sized to the
        # failure seconds.
        self.assertEqual(result.times_by_op, {})
        self.assertEqual(
            [b["ops_by_op"]
             for b in result.per_op_time_series],
            [{}] * len(result.error_time_series))

    def test_client_factory_failure_surfaces(self):
        # A client that cannot connect used to die silently inside the
        # worker thread and produce a 0-op result; the caller must see
        # the failure instead.
        def failing_factory():
            raise ConnectionError("connection refused")

        workload = Workload(ops=10, clients=2, keys=5)
        with self.assertRaises(ConnectionError):
            run_workload(failing_factory, workload, "unreachable")

    def test_time_series_counts_all_ops(self):
        workload = Workload(ops=200, clients=4, keys=20, value_size=8)
        result = run_workload(DictClient, workload, "baseline (dict)")
        series = result.time_series
        self.assertGreater(len(series), 0)
        self.assertEqual(series[0]["second"], 0)
        self.assertEqual(sum(b["ops"] for b in series), 200)
        self.assertEqual(len(result.times_s), 200)
        # Bucket indices are contiguous from second 0.
        self.assertEqual([b["second"] for b in series],
                         list(range(len(series))))
        # Each bucket's p99/p95/p50 is a real sample that
        # second, so none exceeds that second's max, p95
        # never exceeds p99, and p50 never exceeds p95.
        for bucket in series:
            self.assertGreaterEqual(bucket["p50_ms"], 0.0)
            self.assertLessEqual(bucket["p50_ms"],
                                 bucket["p95_ms"])
            self.assertGreaterEqual(bucket["p95_ms"], 0.0)
            self.assertLessEqual(bucket["p95_ms"],
                                 bucket["p99_ms"])
            self.assertLessEqual(bucket["p99_ms"],
                                 bucket["max_ms"])
        with self.assertRaises(ValueError):
            Workload(ops=0, clients=1, keys=10)
        with self.assertRaises(ValueError):
            Workload(ops=10, clients=1, keys=10,
                     set_weight=0, get_weight=0, incr_weight=0,
                     del_weight=0)
        with self.assertRaises(ValueError):
            Workload(ops=10, clients=1, keys=10, pipeline=0)

    def test_per_op_time_series_counts_all_ops(self):
        # Per-op completion times are recorded alongside the per-op
        # latencies: same ops, same counts per op, and the per-second
        # per-op counts add up to the overall series.
        workload = Workload(ops=200, clients=4, keys=20, value_size=8)
        result = run_workload(DictClient, workload, "baseline (dict)")
        self.assertEqual(set(result.times_by_op),
                         set(result.latencies_by_op))
        for op, op_times in result.times_by_op.items():
            self.assertEqual(len(op_times),
                             len(result.latencies_by_op[op]))
        self.assertEqual(
            sum(len(t) for t in result.times_by_op.values()), 200)
        per_op = result.per_op_time_series
        self.assertEqual(len(per_op), len(result.time_series))
        for bucket, per_op_bucket in zip(result.time_series, per_op):
            self.assertEqual(
                sum(per_op_bucket["ops_by_op"].values()),
                bucket["ops"])
        # The per-op per-second means line up with the counts:
        # weighting each op's mean by its count that second
        # reproduces the overall mean, and an op that completed
        # nothing that second has no mean.
        per_op_mean = result.per_op_mean_time_series
        self.assertEqual(len(per_op_mean), len(result.time_series))
        for bucket, count_bucket, mean_bucket in zip(
                result.time_series, per_op, per_op_mean):
            self.assertEqual(set(mean_bucket["mean_ms_by_op"]),
                             set(count_bucket["ops_by_op"]))
            for op, count in count_bucket["ops_by_op"].items():
                if count == 0:
                    self.assertIsNone(
                        mean_bucket["mean_ms_by_op"][op])
            if bucket["ops"]:
                weighted = sum(
                    mean_bucket["mean_ms_by_op"][op] * count
                    for op, count
                    in count_bucket["ops_by_op"].items() if count)
                self.assertAlmostEqual(
                    weighted / bucket["ops"], bucket["mean_ms"])
        # The per-op per-second maxima line up with the
        # counts too: the largest per-op max that second is
        # the overall max, and an op that completed nothing
        # that second has no max.
        per_op_max = result.per_op_max_time_series
        self.assertEqual(len(per_op_max), len(result.time_series))
        for bucket, count_bucket, max_bucket in zip(
                result.time_series, per_op, per_op_max):
            self.assertEqual(set(max_bucket["max_ms_by_op"]),
                             set(count_bucket["ops_by_op"]))
            for op, count in count_bucket["ops_by_op"].items():
                if count == 0:
                    self.assertIsNone(
                        max_bucket["max_ms_by_op"][op])
            if bucket["ops"]:
                self.assertAlmostEqual(
                    max(v for v in
                        max_bucket["max_ms_by_op"].values()
                        if v is not None),
                    bucket["max_ms"])
        # The per-op per-second p99s line up with the counts
        # too: an op that completed nothing that second has
        # no p99, and a p99 never exceeds that op's max.
        per_op_p99 = result.per_op_p99_time_series
        self.assertEqual(len(per_op_p99), len(result.time_series))
        for count_bucket, max_bucket, p99_bucket in zip(
                per_op, per_op_max, per_op_p99):
            self.assertEqual(set(p99_bucket["p99_ms_by_op"]),
                             set(count_bucket["ops_by_op"]))
            for op, count in count_bucket["ops_by_op"].items():
                if count == 0:
                    self.assertIsNone(
                        p99_bucket["p99_ms_by_op"][op])
                else:
                    self.assertLessEqual(
                        p99_bucket["p99_ms_by_op"][op],
                        max_bucket["max_ms_by_op"][op])
        # The per-op per-second p95s line up with the counts
        # too: an op that completed nothing that second has
        # no p95, and a p95 never exceeds that op's p99.
        per_op_p95 = result.per_op_p95_time_series
        self.assertEqual(len(per_op_p95), len(result.time_series))
        for count_bucket, p99_bucket, p95_bucket in zip(
                per_op, per_op_p99, per_op_p95):
            self.assertEqual(set(p95_bucket["p95_ms_by_op"]),
                             set(count_bucket["ops_by_op"]))
            for op, count in count_bucket["ops_by_op"].items():
                if count == 0:
                    self.assertIsNone(
                        p95_bucket["p95_ms_by_op"][op])
                else:
                    self.assertLessEqual(
                        p95_bucket["p95_ms_by_op"][op],
                        p99_bucket["p99_ms_by_op"][op])
        # The per-op per-second p50s line up with the counts
        # too: an op that completed nothing that second has
        # no p50, and a p50 never exceeds that op's p95.
        per_op_p50 = result.per_op_p50_time_series
        self.assertEqual(len(per_op_p50), len(result.time_series))
        for count_bucket, p95_bucket, p50_bucket in zip(
                per_op, per_op_p95, per_op_p50):
            self.assertEqual(set(p50_bucket["p50_ms_by_op"]),
                             set(count_bucket["ops_by_op"]))
            for op, count in count_bucket["ops_by_op"].items():
                if count == 0:
                    self.assertIsNone(
                        p50_bucket["p50_ms_by_op"][op])
                else:
                    self.assertLessEqual(
                        p50_bucket["p50_ms_by_op"][op],
                        p95_bucket["p95_ms_by_op"][op])
        # The per-op per-second minima line up with the
        # counts too: an op that completed nothing that
        # second has no min, a min never exceeds that op's
        # p50, and the smallest per-op min is the bucket's
        # overall min.
        per_op_min = result.per_op_min_time_series
        self.assertEqual(len(per_op_min), len(result.time_series))
        for bucket, count_bucket, p50_bucket, min_bucket in zip(
                result.time_series, per_op, per_op_p50,
                per_op_min):
            self.assertEqual(set(min_bucket["min_ms_by_op"]),
                             set(count_bucket["ops_by_op"]))
            present = [v for v in
                       min_bucket["min_ms_by_op"].values()
                       if v is not None]
            if present:
                self.assertEqual(min(present), bucket["min_ms"])
            for op, count in count_bucket["ops_by_op"].items():
                if count == 0:
                    self.assertIsNone(
                        min_bucket["min_ms_by_op"][op])
                else:
                    self.assertLessEqual(
                        min_bucket["min_ms_by_op"][op],
                        p50_bucket["p50_ms_by_op"][op])
        # The per-op per-second spreads line up with the
        # counts too: an op that completed nothing that
        # second has no spread, and a spread is that op's
        # max minus its min that second.
        per_op_max = result.per_op_max_time_series
        per_op_spread = result.per_op_spread_time_series
        self.assertEqual(len(per_op_spread),
                         len(result.time_series))
        for count_bucket, max_bucket, min_bucket, \
                spread_bucket in zip(per_op, per_op_max,
                                     per_op_min, per_op_spread):
            self.assertEqual(
                set(spread_bucket["spread_ms_by_op"]),
                set(count_bucket["ops_by_op"]))
            for op, count in count_bucket["ops_by_op"].items():
                if count == 0:
                    self.assertIsNone(
                        spread_bucket["spread_ms_by_op"][op])
                else:
                    self.assertAlmostEqual(
                        spread_bucket["spread_ms_by_op"][op],
                        max_bucket["max_ms_by_op"][op]
                        - min_bucket["min_ms_by_op"][op])
        # The per-op per-second stddevs line up with the
        # counts too: an op that completed nothing that
        # second has no stddev, and a stddev is at most half
        # that op's spread that second (0.0 for a lone op).
        per_op_stddev = result.per_op_stddev_time_series
        self.assertEqual(len(per_op_stddev),
                         len(result.time_series))
        for count_bucket, spread_bucket, stddev_bucket in zip(
                per_op, per_op_spread, per_op_stddev):
            self.assertEqual(
                set(stddev_bucket["stddev_ms_by_op"]),
                set(count_bucket["ops_by_op"]))
            for op, count in count_bucket["ops_by_op"].items():
                if count == 0:
                    self.assertIsNone(
                        stddev_bucket["stddev_ms_by_op"][op])
                else:
                    self.assertGreaterEqual(
                        stddev_bucket["stddev_ms_by_op"][op], 0.0)
                    self.assertLessEqual(
                        stddev_bucket["stddev_ms_by_op"][op],
                        spread_bucket["spread_ms_by_op"][op] / 2
                        + 1e-9)
                    if count == 1:
                        self.assertEqual(
                            stddev_bucket["stddev_ms_by_op"][op],
                            0.0)
        # The per-op per-second p90s line up with the counts
        # too: an op that completed nothing that second has
        # no p90, and a p90 sits between that op's p50 and
        # p95 that second.
        per_op_p90 = result.per_op_p90_time_series
        self.assertEqual(len(per_op_p90),
                         len(result.time_series))
        for count_bucket, p50_bucket, p90_bucket, \
                p95_bucket in zip(per_op, per_op_p50,
                                  per_op_p90, per_op_p95):
            self.assertEqual(
                set(p90_bucket["p90_ms_by_op"]),
                set(count_bucket["ops_by_op"]))
            for op, count in count_bucket["ops_by_op"].items():
                if count == 0:
                    self.assertIsNone(
                        p90_bucket["p90_ms_by_op"][op])
                else:
                    self.assertLessEqual(
                        p50_bucket["p50_ms_by_op"][op],
                        p90_bucket["p90_ms_by_op"][op])
                    self.assertLessEqual(
                        p90_bucket["p90_ms_by_op"][op],
                        p95_bucket["p95_ms_by_op"][op])
        # The per-op per-second p75s line up with the counts
        # too: an op that completed nothing that second has
        # no p75, and a p75 sits between that op's p50 and
        # p90 that second.
        per_op_p75 = result.per_op_p75_time_series
        self.assertEqual(len(per_op_p75),
                         len(result.time_series))
        for count_bucket, p50_bucket, p75_bucket, \
                p90_bucket in zip(per_op, per_op_p50,
                                  per_op_p75, per_op_p90):
            self.assertEqual(
                set(p75_bucket["p75_ms_by_op"]),
                set(count_bucket["ops_by_op"]))
            for op, count in count_bucket["ops_by_op"].items():
                if count == 0:
                    self.assertIsNone(
                        p75_bucket["p75_ms_by_op"][op])
                else:
                    self.assertLessEqual(
                        p50_bucket["p50_ms_by_op"][op],
                        p75_bucket["p75_ms_by_op"][op])
                    self.assertLessEqual(
                        p75_bucket["p75_ms_by_op"][op],
                        p90_bucket["p90_ms_by_op"][op])
        # The per-op per-second p25s line up with the counts
        # too: an op that completed nothing that second has
        # no p25, and a p25 sits between that op's min and
        # p50 that second.
        per_op_p25 = result.per_op_p25_time_series
        self.assertEqual(len(per_op_p25),
                         len(result.time_series))
        per_op_min = result.per_op_min_time_series
        for count_bucket, min_bucket, p25_bucket, \
                p50_bucket in zip(per_op, per_op_min,
                                  per_op_p25, per_op_p50):
            self.assertEqual(
                set(p25_bucket["p25_ms_by_op"]),
                set(count_bucket["ops_by_op"]))
            for op, count in count_bucket["ops_by_op"].items():
                if count == 0:
                    self.assertIsNone(
                        p25_bucket["p25_ms_by_op"][op])
                else:
                    self.assertLessEqual(
                        min_bucket["min_ms_by_op"][op],
                        p25_bucket["p25_ms_by_op"][op])
                    self.assertLessEqual(
                        p25_bucket["p25_ms_by_op"][op],
                        p50_bucket["p50_ms_by_op"][op])
        # The per-op per-second p10s line up with the counts
        # too: an op that completed nothing that second has
        # no p10, and a p10 sits between that op's min and
        # p25 that second.
        per_op_p10 = result.per_op_p10_time_series
        self.assertEqual(len(per_op_p10),
                         len(result.time_series))
        for count_bucket, min_bucket, p10_bucket, \
                p25_bucket in zip(per_op, per_op_min,
                                  per_op_p10, per_op_p25):
            self.assertEqual(
                set(p10_bucket["p10_ms_by_op"]),
                set(count_bucket["ops_by_op"]))
            for op, count in count_bucket["ops_by_op"].items():
                if count == 0:
                    self.assertIsNone(
                        p10_bucket["p10_ms_by_op"][op])
                else:
                    self.assertLessEqual(
                        min_bucket["min_ms_by_op"][op],
                        p10_bucket["p10_ms_by_op"][op])
                    self.assertLessEqual(
                        p10_bucket["p10_ms_by_op"][op],
                        p25_bucket["p25_ms_by_op"][op])
        # The per-op per-second p5s line up with the counts
        # too: an op that completed nothing that second has
        # no p5, and a p5 sits between that op's min and
        # p10 that second.
        per_op_p5 = result.per_op_p5_time_series
        self.assertEqual(len(per_op_p5),
                         len(result.time_series))
        for count_bucket, min_bucket, p5_bucket, \
                p10_bucket in zip(per_op, per_op_min,
                                  per_op_p5, per_op_p10):
            self.assertEqual(
                set(p5_bucket["p5_ms_by_op"]),
                set(count_bucket["ops_by_op"]))
            for op, count in count_bucket["ops_by_op"].items():
                if count == 0:
                    self.assertIsNone(
                        p5_bucket["p5_ms_by_op"][op])
                else:
                    self.assertLessEqual(
                        min_bucket["min_ms_by_op"][op],
                        p5_bucket["p5_ms_by_op"][op])
                    self.assertLessEqual(
                        p5_bucket["p5_ms_by_op"][op],
                        p10_bucket["p10_ms_by_op"][op])
        # The per-op per-second p1s line up with the counts
        # too: an op that completed nothing that second has
        # no p1, and a p1 sits between that op's min and
        # p5 that second.
        per_op_p1 = result.per_op_p1_time_series
        self.assertEqual(len(per_op_p1),
                         len(result.time_series))
        for count_bucket, min_bucket, p1_bucket, \
                p5_bucket in zip(per_op, per_op_min,
                                  per_op_p1, per_op_p5):
            self.assertEqual(
                set(p1_bucket["p1_ms_by_op"]),
                set(count_bucket["ops_by_op"]))
            for op, count in count_bucket["ops_by_op"].items():
                if count == 0:
                    self.assertIsNone(
                        p1_bucket["p1_ms_by_op"][op])
                else:
                    self.assertLessEqual(
                        min_bucket["min_ms_by_op"][op],
                        p1_bucket["p1_ms_by_op"][op])
                    self.assertLessEqual(
                        p1_bucket["p1_ms_by_op"][op],
                        p5_bucket["p5_ms_by_op"][op])
        # The per-op per-second p99.9s line up with the
        # counts too: an op that completed nothing that
        # second has no p99.9, and a p99.9 sits between
        # that op's p99 and max that second.
        per_op_p99_9 = result.per_op_p99_9_time_series
        self.assertEqual(len(per_op_p99_9),
                         len(result.time_series))
        for count_bucket, p99_bucket, p99_9_bucket, \
                max_bucket in zip(per_op, per_op_p99,
                                  per_op_p99_9, per_op_max):
            self.assertEqual(
                set(p99_9_bucket["p99_9_ms_by_op"]),
                set(count_bucket["ops_by_op"]))
            for op, count in count_bucket["ops_by_op"].items():
                if count == 0:
                    self.assertIsNone(
                        p99_9_bucket["p99_9_ms_by_op"][op])
                else:
                    self.assertLessEqual(
                        p99_bucket["p99_ms_by_op"][op],
                        p99_9_bucket["p99_9_ms_by_op"][op])
                    self.assertLessEqual(
                        p99_9_bucket["p99_9_ms_by_op"][op],
                        max_bucket["max_ms_by_op"][op])
        # The per-op per-second p99.99s line up with the
        # counts too: an op that completed nothing that
        # second has no p99.99, and a p99.99 sits between
        # that op's p99.9 and max that second.
        per_op_p99_99 = result.per_op_p99_99_time_series
        self.assertEqual(len(per_op_p99_99),
                         len(result.time_series))
        for count_bucket, p99_9_bucket, p99_99_bucket, \
                max_bucket in zip(per_op, per_op_p99_9,
                                  per_op_p99_99, per_op_max):
            self.assertEqual(
                set(p99_99_bucket["p99_99_ms_by_op"]),
                set(count_bucket["ops_by_op"]))
            for op, count in count_bucket["ops_by_op"].items():
                if count == 0:
                    self.assertIsNone(
                        p99_99_bucket["p99_99_ms_by_op"][op])
                else:
                    self.assertLessEqual(
                        p99_9_bucket["p99_9_ms_by_op"][op],
                        p99_99_bucket["p99_99_ms_by_op"][op])
                    self.assertLessEqual(
                        p99_99_bucket["p99_99_ms_by_op"][op],
                        max_bucket["max_ms_by_op"][op])
        # The per-op per-second p99.999s line up with the
        # counts too: an op that completed nothing that
        # second has no p99.999, and a p99.999 sits between
        # that op's p99.99 and max that second.
        per_op_p99_999 = result.per_op_p99_999_time_series
        self.assertEqual(len(per_op_p99_999),
                         len(result.time_series))
        for count_bucket, p99_99_bucket, p99_999_bucket, \
                max_bucket in zip(per_op, per_op_p99_99,
                                  per_op_p99_999, per_op_max):
            self.assertEqual(
                set(p99_999_bucket["p99_999_ms_by_op"]),
                set(count_bucket["ops_by_op"]))
            for op, count in count_bucket["ops_by_op"].items():
                if count == 0:
                    self.assertIsNone(
                        p99_999_bucket["p99_999_ms_by_op"][op])
                else:
                    self.assertLessEqual(
                        p99_99_bucket["p99_99_ms_by_op"][op],
                        p99_999_bucket["p99_999_ms_by_op"][op])
                    self.assertLessEqual(
                        p99_999_bucket["p99_999_ms_by_op"][op],
                        max_bucket["max_ms_by_op"][op])
        # The per-op per-second IQRs line up with the
        # counts too: an op that completed nothing that
        # second has no IQR, and an IQR is at most that
        # op's spread that second.
        per_op_iqr = result.per_op_iqr_time_series
        per_op_spread = result.per_op_spread_time_series
        self.assertEqual(len(per_op_iqr),
                         len(result.time_series))
        for count_bucket, iqr_bucket, spread_bucket in zip(
                per_op, per_op_iqr, per_op_spread):
            self.assertEqual(
                set(iqr_bucket["iqr_ms_by_op"]),
                set(count_bucket["ops_by_op"]))
            for op, count in count_bucket["ops_by_op"].items():
                if count == 0:
                    self.assertIsNone(
                        iqr_bucket["iqr_ms_by_op"][op])
                else:
                    self.assertGreaterEqual(
                        iqr_bucket["iqr_ms_by_op"][op], 0.0)
                    self.assertLessEqual(
                        iqr_bucket["iqr_ms_by_op"][op],
                        spread_bucket["spread_ms_by_op"][op])
        # The per-op per-second MADs line up with the
        # counts too: an op that completed nothing that
        # second has no MAD, and a MAD is at most that
        # op's spread that second.
        per_op_mad = result.per_op_mad_time_series
        self.assertEqual(len(per_op_mad),
                         len(result.time_series))
        for count_bucket, mad_bucket, spread_bucket in zip(
                per_op, per_op_mad, per_op_spread):
            self.assertEqual(
                set(mad_bucket["mad_ms_by_op"]),
                set(count_bucket["ops_by_op"]))
            for op, count in count_bucket["ops_by_op"].items():
                if count == 0:
                    self.assertIsNone(
                        mad_bucket["mad_ms_by_op"][op])
                else:
                    self.assertGreaterEqual(
                        mad_bucket["mad_ms_by_op"][op], 0.0)
                    self.assertLessEqual(
                        mad_bucket["mad_ms_by_op"][op],
                        spread_bucket["spread_ms_by_op"][op])
        # The per-op per-second geomeans line up with the
        # counts too: an op that completed nothing that
        # second has no geomean, and a geomean is at most
        # that op's mean that second.
        per_op_geomean = result.per_op_geomean_time_series
        per_op_mean = result.per_op_mean_time_series
        self.assertEqual(len(per_op_geomean),
                         len(result.time_series))
        for count_bucket, geomean_bucket, mean_bucket in zip(
                per_op, per_op_geomean, per_op_mean):
            self.assertEqual(
                set(geomean_bucket["geomean_ms_by_op"]),
                set(count_bucket["ops_by_op"]))
            for op, count in count_bucket["ops_by_op"].items():
                if count == 0:
                    self.assertIsNone(
                        geomean_bucket["geomean_ms_by_op"][op])
                else:
                    self.assertGreaterEqual(
                        geomean_bucket["geomean_ms_by_op"][op],
                        0.0)
                    self.assertLessEqual(
                        geomean_bucket["geomean_ms_by_op"][op],
                        mean_bucket["mean_ms_by_op"][op]
                        + 1e-9)
        # The per-op per-second harmonic means line up
        # with the counts too: an op that completed
        # nothing that second has no harmonic mean, and a
        # harmonic mean is at most that op's geomean that
        # second.
        per_op_harmonic = result.per_op_harmonic_time_series
        per_op_geomean = result.per_op_geomean_time_series
        self.assertEqual(len(per_op_harmonic),
                         len(result.time_series))
        for count_bucket, harmonic_bucket, \
                geomean_bucket in zip(
                    per_op, per_op_harmonic, per_op_geomean):
            self.assertEqual(
                set(harmonic_bucket["harmonic_ms_by_op"]),
                set(count_bucket["ops_by_op"]))
            for op, count in count_bucket["ops_by_op"].items():
                if count == 0:
                    self.assertIsNone(
                        harmonic_bucket["harmonic_ms_by_op"][op])
                else:
                    self.assertGreaterEqual(
                        harmonic_bucket["harmonic_ms_by_op"][op],
                        0.0)
                    self.assertLessEqual(
                        harmonic_bucket["harmonic_ms_by_op"][op],
                        geomean_bucket["geomean_ms_by_op"][op]
                        + 1e-9)
        # The per-op per-second root mean squares line up
        # with the counts too: an op that completed
        # nothing that second has no rms, and an rms is at
        # least that op's mean that second.
        per_op_rms = result.per_op_rms_time_series
        per_op_mean = result.per_op_mean_time_series
        self.assertEqual(len(per_op_rms),
                         len(result.time_series))
        for count_bucket, rms_bucket, mean_bucket in zip(
                per_op, per_op_rms, per_op_mean):
            self.assertEqual(
                set(rms_bucket["rms_ms_by_op"]),
                set(count_bucket["ops_by_op"]))
            for op, count in count_bucket["ops_by_op"].items():
                if count == 0:
                    self.assertIsNone(
                        rms_bucket["rms_ms_by_op"][op])
                else:
                    self.assertGreaterEqual(
                        rms_bucket["rms_ms_by_op"][op] + 1e-9,
                        mean_bucket["mean_ms_by_op"][op])
        # The per-op per-second trimeans line up with the
        # counts too: an op that completed nothing that
        # second has no trimean, and a trimean sits
        # between that op's p25 and p75 that second.
        per_op_trimean = result.per_op_trimean_time_series
        per_op_p25 = result.per_op_p25_time_series
        per_op_p75 = result.per_op_p75_time_series
        self.assertEqual(len(per_op_trimean),
                         len(result.time_series))
        for count_bucket, trimean_bucket, p25_bucket, \
                p75_bucket in zip(per_op, per_op_trimean,
                                  per_op_p25, per_op_p75):
            self.assertEqual(
                set(trimean_bucket["trimean_ms_by_op"]),
                set(count_bucket["ops_by_op"]))
            for op, count in count_bucket["ops_by_op"].items():
                if count == 0:
                    self.assertIsNone(
                        trimean_bucket["trimean_ms_by_op"][op])
                else:
                    self.assertGreaterEqual(
                        trimean_bucket["trimean_ms_by_op"][op],
                        p25_bucket["p25_ms_by_op"][op])
                    self.assertLessEqual(
                        trimean_bucket["trimean_ms_by_op"][op],
                        p75_bucket["p75_ms_by_op"][op])
        # The per-op per-second midhinges line up with the
        # counts too: an op that completed nothing that
        # second has no midhinge, and a midhinge sits
        # between that op's p25 and p75 that second.
        per_op_midhinge = result.per_op_midhinge_time_series
        self.assertEqual(len(per_op_midhinge),
                         len(result.time_series))
        for count_bucket, midhinge_bucket, p25_bucket, \
                p75_bucket in zip(per_op, per_op_midhinge,
                                  per_op_p25, per_op_p75):
            self.assertEqual(
                set(midhinge_bucket["midhinge_ms_by_op"]),
                set(count_bucket["ops_by_op"]))
            for op, count in count_bucket["ops_by_op"].items():
                if count == 0:
                    self.assertIsNone(
                        midhinge_bucket["midhinge_ms_by_op"][op])
                else:
                    self.assertGreaterEqual(
                        midhinge_bucket["midhinge_ms_by_op"][op],
                        p25_bucket["p25_ms_by_op"][op])
                    self.assertLessEqual(
                        midhinge_bucket["midhinge_ms_by_op"][op],
                        p75_bucket["p75_ms_by_op"][op])
        # The per-op per-second midranges line up with the
        # counts too: an op that completed nothing that
        # second has no midrange, and a midrange sits
        # between that op's min and max that second.
        per_op_midrange = result.per_op_midrange_time_series
        per_op_min = result.per_op_min_time_series
        per_op_max = result.per_op_max_time_series
        self.assertEqual(len(per_op_midrange),
                         len(result.time_series))
        for count_bucket, midrange_bucket, min_bucket, \
                max_bucket in zip(per_op, per_op_midrange,
                                  per_op_min, per_op_max):
            self.assertEqual(
                set(midrange_bucket["midrange_ms_by_op"]),
                set(count_bucket["ops_by_op"]))
            for op, count in count_bucket["ops_by_op"].items():
                if count == 0:
                    self.assertIsNone(
                        midrange_bucket["midrange_ms_by_op"][op])
                else:
                    self.assertGreaterEqual(
                        midrange_bucket["midrange_ms_by_op"][op],
                        min_bucket["min_ms_by_op"][op])
                    self.assertLessEqual(
                        midrange_bucket["midrange_ms_by_op"][op],
                        max_bucket["max_ms_by_op"][op])
        # The per-client per-second means line up the same way:
        # weighting each client's mean by its count that second
        # reproduces the overall mean, and a client that
        # completed nothing that second has no mean.
        per_client = result.per_client_time_series
        per_client_mean = result.per_client_mean_time_series
        self.assertEqual(len(per_client_mean),
                         len(result.time_series))
        for bucket, count_bucket, mean_bucket in zip(
                result.time_series, per_client, per_client_mean):
            self.assertEqual(
                set(mean_bucket["mean_ms_by_client"]),
                set(count_bucket["ops_by_client"]))
            for client, count in \
                    count_bucket["ops_by_client"].items():
                if count == 0:
                    self.assertIsNone(
                        mean_bucket["mean_ms_by_client"][client])
            if bucket["ops"]:
                weighted = sum(
                    mean_bucket["mean_ms_by_client"][client]
                    * count
                    for client, count
                    in count_bucket["ops_by_client"].items()
                    if count)
                self.assertAlmostEqual(
                    weighted / bucket["ops"], bucket["mean_ms"])
        # The per-client per-second maxima line up too: the
        # largest per-client max that second is the overall
        # max, and a client that completed nothing that
        # second has no max.
        per_client_max = result.per_client_max_time_series
        self.assertEqual(len(per_client_max),
                         len(result.time_series))
        for bucket, count_bucket, max_bucket in zip(
                result.time_series, per_client, per_client_max):
            self.assertEqual(
                set(max_bucket["max_ms_by_client"]),
                set(count_bucket["ops_by_client"]))
            for client, count in \
                    count_bucket["ops_by_client"].items():
                if count == 0:
                    self.assertIsNone(
                        max_bucket["max_ms_by_client"][client])
            if bucket["ops"]:
                self.assertAlmostEqual(
                    max(v for v in
                        max_bucket["max_ms_by_client"].values()
                        if v is not None),
                    bucket["max_ms"])
        # The per-client per-second p99s line up with the
        # counts too: a client that completed nothing that
        # second has no p99, and a p99 never exceeds that
        # client's max.
        per_client_p99 = result.per_client_p99_time_series
        self.assertEqual(len(per_client_p99),
                         len(result.time_series))
        for count_bucket, max_bucket, p99_bucket in zip(
                per_client, per_client_max, per_client_p99):
            self.assertEqual(
                set(p99_bucket["p99_ms_by_client"]),
                set(count_bucket["ops_by_client"]))
            for client, count in \
                    count_bucket["ops_by_client"].items():
                if count == 0:
                    self.assertIsNone(
                        p99_bucket["p99_ms_by_client"][client])
                else:
                    self.assertLessEqual(
                        p99_bucket["p99_ms_by_client"][client],
                        max_bucket["max_ms_by_client"][client])
        # The per-client per-second p95s line up with the
        # counts too: a client that completed nothing that
        # second has no p95, and a p95 never exceeds that
        # client's p99.
        per_client_p95 = result.per_client_p95_time_series
        self.assertEqual(len(per_client_p95),
                         len(result.time_series))
        for count_bucket, p99_bucket, p95_bucket in zip(
                per_client, per_client_p99, per_client_p95):
            self.assertEqual(
                set(p95_bucket["p95_ms_by_client"]),
                set(count_bucket["ops_by_client"]))
            for client, count in \
                    count_bucket["ops_by_client"].items():
                if count == 0:
                    self.assertIsNone(
                        p95_bucket["p95_ms_by_client"][client])
                else:
                    self.assertLessEqual(
                        p95_bucket["p95_ms_by_client"][client],
                        p99_bucket["p99_ms_by_client"][client])
        # The per-client per-second p50s line up with the
        # counts too: a client that completed nothing that
        # second has no p50, and a p50 never exceeds that
        # client's p95.
        per_client_p50 = result.per_client_p50_time_series
        self.assertEqual(len(per_client_p50),
                         len(result.time_series))
        for count_bucket, p95_bucket, p50_bucket in zip(
                per_client, per_client_p95, per_client_p50):
            self.assertEqual(
                set(p50_bucket["p50_ms_by_client"]),
                set(count_bucket["ops_by_client"]))
            for client, count in \
                    count_bucket["ops_by_client"].items():
                if count == 0:
                    self.assertIsNone(
                        p50_bucket["p50_ms_by_client"][client])
                else:
                    self.assertLessEqual(
                        p50_bucket["p50_ms_by_client"][client],
                        p95_bucket["p95_ms_by_client"][client])
        # The per-client per-second minima line up with the
        # counts too: a client that completed nothing that
        # second has no min, a min never exceeds that
        # client's p50, and the smallest per-client min is
        # the bucket's overall min.
        per_client_min = result.per_client_min_time_series
        self.assertEqual(len(per_client_min),
                         len(result.time_series))
        for bucket, count_bucket, p50_bucket, min_bucket in zip(
                result.time_series, per_client, per_client_p50,
                per_client_min):
            self.assertEqual(
                set(min_bucket["min_ms_by_client"]),
                set(count_bucket["ops_by_client"]))
            present = [v for v in
                       min_bucket["min_ms_by_client"].values()
                       if v is not None]
            if present:
                self.assertEqual(min(present), bucket["min_ms"])
            for client, count in \
                    count_bucket["ops_by_client"].items():
                if count == 0:
                    self.assertIsNone(
                        min_bucket["min_ms_by_client"][client])
                else:
                    self.assertLessEqual(
                        min_bucket["min_ms_by_client"][client],
                        p50_bucket["p50_ms_by_client"][client])
        # The per-client per-second spreads line up with
        # the counts too: a client that completed nothing
        # that second has no spread, and a spread is that
        # client's max minus its min that second.
        per_client_max = result.per_client_max_time_series
        per_client_spread = result.per_client_spread_time_series
        self.assertEqual(len(per_client_spread),
                         len(result.time_series))
        for count_bucket, max_bucket, min_bucket, \
                spread_bucket in zip(per_client, per_client_max,
                                     per_client_min,
                                     per_client_spread):
            self.assertEqual(
                set(spread_bucket["spread_ms_by_client"]),
                set(count_bucket["ops_by_client"]))
            for client, count in \
                    count_bucket["ops_by_client"].items():
                if count == 0:
                    self.assertIsNone(
                        spread_bucket["spread_ms_by_client"]
                        [client])
                else:
                    self.assertAlmostEqual(
                        spread_bucket["spread_ms_by_client"]
                        [client],
                        max_bucket["max_ms_by_client"][client]
                        - min_bucket["min_ms_by_client"][client])

        # The per-client per-second stddevs line up with
        # the counts too: a client that completed nothing
        # that second has no stddev, and a stddev is at
        # most half that client's spread that second
        # (0.0 for a lone op).
        per_client_stddev = result.per_client_stddev_time_series
        self.assertEqual(len(per_client_stddev),
                         len(result.time_series))
        for count_bucket, spread_bucket, stddev_bucket in zip(
                per_client, per_client_spread,
                per_client_stddev):
            self.assertEqual(
                set(stddev_bucket["stddev_ms_by_client"]),
                set(count_bucket["ops_by_client"]))
            for client, count in \
                    count_bucket["ops_by_client"].items():
                if count == 0:
                    self.assertIsNone(
                        stddev_bucket["stddev_ms_by_client"]
                        [client])
                else:
                    self.assertGreaterEqual(
                        stddev_bucket["stddev_ms_by_client"]
                        [client], 0.0)
                    self.assertLessEqual(
                        stddev_bucket["stddev_ms_by_client"]
                        [client],
                        spread_bucket["spread_ms_by_client"]
                        [client] / 2 + 1e-9)
                    if count == 1:
                        self.assertEqual(
                            stddev_bucket["stddev_ms_by_client"]
                            [client], 0.0)

        # The per-client per-second p90s line up with the
        # counts too: a client that completed nothing that
        # second has no p90, and a p90 sits between that
        # client's p50 and p95 that second.
        per_client_p90 = result.per_client_p90_time_series
        self.assertEqual(len(per_client_p90),
                         len(result.time_series))
        for count_bucket, p50_bucket, p90_bucket, \
                p95_bucket in zip(per_client, per_client_p50,
                                  per_client_p90, per_client_p95):
            self.assertEqual(
                set(p90_bucket["p90_ms_by_client"]),
                set(count_bucket["ops_by_client"]))
            for client, count in \
                    count_bucket["ops_by_client"].items():
                if count == 0:
                    self.assertIsNone(
                        p90_bucket["p90_ms_by_client"][client])
                else:
                    self.assertLessEqual(
                        p50_bucket["p50_ms_by_client"][client],
                        p90_bucket["p90_ms_by_client"][client])
                    self.assertLessEqual(
                        p90_bucket["p90_ms_by_client"][client],
                        p95_bucket["p95_ms_by_client"][client])
        # The per-client per-second p75s line up with the
        # counts too: a client that completed nothing that
        # second has no p75, and a p75 sits between that
        # client's p50 and p90 that second.
        per_client_p75 = result.per_client_p75_time_series
        self.assertEqual(len(per_client_p75),
                         len(result.time_series))
        for count_bucket, p50_bucket, p75_bucket, \
                p90_bucket in zip(per_client, per_client_p50,
                                  per_client_p75, per_client_p90):
            self.assertEqual(
                set(p75_bucket["p75_ms_by_client"]),
                set(count_bucket["ops_by_client"]))
            for client, count in \
                    count_bucket["ops_by_client"].items():
                if count == 0:
                    self.assertIsNone(
                        p75_bucket["p75_ms_by_client"][client])
                else:
                    self.assertLessEqual(
                        p50_bucket["p50_ms_by_client"][client],
                        p75_bucket["p75_ms_by_client"][client])
                    self.assertLessEqual(
                        p75_bucket["p75_ms_by_client"][client],
                        p90_bucket["p90_ms_by_client"][client])

        # The per-client per-second p25s line up with the
        # counts too: a client that completed nothing that
        # second has no p25, and a p25 sits between that
        # client's min and p50 that second.
        per_client_p25 = result.per_client_p25_time_series
        self.assertEqual(len(per_client_p25),
                         len(result.time_series))
        for count_bucket, min_bucket, p25_bucket, \
                p50_bucket in zip(per_client, per_client_min,
                                  per_client_p25, per_client_p50):
            self.assertEqual(
                set(p25_bucket["p25_ms_by_client"]),
                set(count_bucket["ops_by_client"]))
            for client, count in \
                    count_bucket["ops_by_client"].items():
                if count == 0:
                    self.assertIsNone(
                        p25_bucket["p25_ms_by_client"][client])
                else:
                    self.assertLessEqual(
                        min_bucket["min_ms_by_client"][client],
                        p25_bucket["p25_ms_by_client"][client])
                    self.assertLessEqual(
                        p25_bucket["p25_ms_by_client"][client],
                        p50_bucket["p50_ms_by_client"][client])
        # The per-client per-second p10s line up with the
        # counts too: a client that completed nothing that
        # second has no p10, and a p10 sits between that
        # client's min and p25 that second.
        per_client_p10 = result.per_client_p10_time_series
        self.assertEqual(len(per_client_p10),
                         len(result.time_series))
        for count_bucket, min_bucket, p10_bucket, \
                p25_bucket in zip(per_client, per_client_min,
                                  per_client_p10, per_client_p25):
            self.assertEqual(
                set(p10_bucket["p10_ms_by_client"]),
                set(count_bucket["ops_by_client"]))
            for client, count in \
                    count_bucket["ops_by_client"].items():
                if count == 0:
                    self.assertIsNone(
                        p10_bucket["p10_ms_by_client"][client])
                else:
                    self.assertLessEqual(
                        min_bucket["min_ms_by_client"][client],
                        p10_bucket["p10_ms_by_client"][client])
                    self.assertLessEqual(
                        p10_bucket["p10_ms_by_client"][client],
                        p25_bucket["p25_ms_by_client"][client])
        # The per-client per-second p5s line up with the
        # counts too: a client that completed nothing that
        # second has no p5, and a p5 sits between that
        # client's min and p10 that second.
        per_client_p5 = result.per_client_p5_time_series
        self.assertEqual(len(per_client_p5),
                         len(result.time_series))
        for count_bucket, min_bucket, p5_bucket, \
                p10_bucket in zip(per_client, per_client_min,
                                  per_client_p5, per_client_p10):
            self.assertEqual(
                set(p5_bucket["p5_ms_by_client"]),
                set(count_bucket["ops_by_client"]))
            for client, count in \
                    count_bucket["ops_by_client"].items():
                if count == 0:
                    self.assertIsNone(
                        p5_bucket["p5_ms_by_client"][client])
                else:
                    self.assertLessEqual(
                        min_bucket["min_ms_by_client"][client],
                        p5_bucket["p5_ms_by_client"][client])
                    self.assertLessEqual(
                        p5_bucket["p5_ms_by_client"][client],
                        p10_bucket["p10_ms_by_client"][client])

        # The per-client per-second p1s line up with the
        # counts too: a client that completed nothing that
        # second has no p1, and a p1 sits between that
        # client's min and p5 that second.
        per_client_p1 = result.per_client_p1_time_series
        self.assertEqual(len(per_client_p1),
                         len(result.time_series))
        for count_bucket, min_bucket, p1_bucket, \
                p5_bucket in zip(per_client, per_client_min,
                                  per_client_p1, per_client_p5):
            self.assertEqual(
                set(p1_bucket["p1_ms_by_client"]),
                set(count_bucket["ops_by_client"]))
            for client, count in \
                    count_bucket["ops_by_client"].items():
                if count == 0:
                    self.assertIsNone(
                        p1_bucket["p1_ms_by_client"][client])
                else:
                    self.assertLessEqual(
                        min_bucket["min_ms_by_client"][client],
                        p1_bucket["p1_ms_by_client"][client])
                    self.assertLessEqual(
                        p1_bucket["p1_ms_by_client"][client],
                        p5_bucket["p5_ms_by_client"][client])

        # The per-client per-second p99.9s line up with
        # the counts too: a client that completed nothing
        # that second has no p99.9, and a p99.9 sits
        # between that client's p99 and max that second.
        per_client_p99_9 = result.per_client_p99_9_time_series
        self.assertEqual(len(per_client_p99_9),
                         len(result.time_series))
        for count_bucket, p99_bucket, p99_9_bucket, \
                max_bucket in zip(per_client, per_client_p99,
                                  per_client_p99_9,
                                  per_client_max):
            self.assertEqual(
                set(p99_9_bucket["p99_9_ms_by_client"]),
                set(count_bucket["ops_by_client"]))
            for client, count in \
                    count_bucket["ops_by_client"].items():
                if count == 0:
                    self.assertIsNone(
                        p99_9_bucket["p99_9_ms_by_client"][client])
                else:
                    self.assertLessEqual(
                        p99_bucket["p99_ms_by_client"][client],
                        p99_9_bucket["p99_9_ms_by_client"][client])
                    self.assertLessEqual(
                        p99_9_bucket["p99_9_ms_by_client"][client],
                        max_bucket["max_ms_by_client"][client])

        # The per-client per-second p99.99s line up with
        # the counts too: a client that completed nothing
        # that second has no p99.99, and a p99.99 sits
        # between that client's p99.9 and max that second.
        per_client_p99_99 = result.per_client_p99_99_time_series
        self.assertEqual(len(per_client_p99_99),
                         len(result.time_series))
        for count_bucket, p99_9_bucket, p99_99_bucket, \
                max_bucket in zip(per_client, per_client_p99_9,
                                  per_client_p99_99,
                                  per_client_max):
            self.assertEqual(
                set(p99_99_bucket["p99_99_ms_by_client"]),
                set(count_bucket["ops_by_client"]))
            for client, count in \
                    count_bucket["ops_by_client"].items():
                if count == 0:
                    self.assertIsNone(
                        p99_99_bucket["p99_99_ms_by_client"][client])
                else:
                    self.assertLessEqual(
                        p99_9_bucket["p99_9_ms_by_client"][client],
                        p99_99_bucket["p99_99_ms_by_client"][client])
                    self.assertLessEqual(
                        p99_99_bucket["p99_99_ms_by_client"][client],
                        max_bucket["max_ms_by_client"][client])

        # The per-client per-second p99.999s line up with
        # the counts too: a client that completed nothing
        # that second has no p99.999, and a p99.999 sits
        # between that client's p99.99 and max that second.
        per_client_p99_999 = result.per_client_p99_999_time_series
        self.assertEqual(len(per_client_p99_999),
                         len(result.time_series))
        for count_bucket, p99_99_bucket, p99_999_bucket, \
                max_bucket in zip(per_client, per_client_p99_99,
                                  per_client_p99_999,
                                  per_client_max):
            self.assertEqual(
                set(p99_999_bucket["p99_999_ms_by_client"]),
                set(count_bucket["ops_by_client"]))
            for client, count in \
                    count_bucket["ops_by_client"].items():
                if count == 0:
                    self.assertIsNone(
                        p99_999_bucket["p99_999_ms_by_client"][client])
                else:
                    self.assertLessEqual(
                        p99_99_bucket["p99_99_ms_by_client"][client],
                        p99_999_bucket["p99_999_ms_by_client"][client])
                    self.assertLessEqual(
                        p99_999_bucket["p99_999_ms_by_client"][client],
                        max_bucket["max_ms_by_client"][client])

        # The per-client per-second IQRs line up with the
        # counts too: a client that completed nothing that
        # second has no IQR, and an IQR is at most that
        # client's spread that second.
        per_client_iqr = result.per_client_iqr_time_series
        per_client_spread = result.per_client_spread_time_series
        self.assertEqual(len(per_client_iqr),
                         len(result.time_series))
        for count_bucket, iqr_bucket, spread_bucket in zip(
                per_client, per_client_iqr, per_client_spread):
            self.assertEqual(
                set(iqr_bucket["iqr_ms_by_client"]),
                set(count_bucket["ops_by_client"]))
            for client, count in \
                    count_bucket["ops_by_client"].items():
                if count == 0:
                    self.assertIsNone(
                        iqr_bucket["iqr_ms_by_client"][client])
                else:
                    self.assertGreaterEqual(
                        iqr_bucket["iqr_ms_by_client"][client], 0.0)
                    self.assertLessEqual(
                        iqr_bucket["iqr_ms_by_client"][client],
                        spread_bucket["spread_ms_by_client"][client])

        # The per-client per-second MADs line up with the
        # counts too: a client that completed nothing that
        # second has no MAD, and a MAD is at most that
        # client's spread that second.
        per_client_mad = result.per_client_mad_time_series
        self.assertEqual(len(per_client_mad),
                         len(result.time_series))
        for count_bucket, mad_bucket, spread_bucket in zip(
                per_client, per_client_mad, per_client_spread):
            self.assertEqual(
                set(mad_bucket["mad_ms_by_client"]),
                set(count_bucket["ops_by_client"]))
            for client, count in \
                    count_bucket["ops_by_client"].items():
                if count == 0:
                    self.assertIsNone(
                        mad_bucket["mad_ms_by_client"][client])
                else:
                    self.assertGreaterEqual(
                        mad_bucket["mad_ms_by_client"][client], 0.0)
                    self.assertLessEqual(
                        mad_bucket["mad_ms_by_client"][client],
                        spread_bucket["spread_ms_by_client"][client])

        # The per-client per-second geomeans line up with
        # the counts too: a client that completed nothing
        # that second has no geomean, and a geomean is at
        # most that client's mean that second.
        per_client_geomean = \
            result.per_client_geomean_time_series
        self.assertEqual(len(per_client_geomean),
                         len(result.time_series))
        for count_bucket, geomean_bucket, mean_bucket in zip(
                per_client, per_client_geomean,
                per_client_mean):
            self.assertEqual(
                set(geomean_bucket["geomean_ms_by_client"]),
                set(count_bucket["ops_by_client"]))
            for client, count in \
                    count_bucket["ops_by_client"].items():
                if count == 0:
                    self.assertIsNone(
                        geomean_bucket["geomean_ms_by_client"]
                        [client])
                else:
                    self.assertGreaterEqual(
                        geomean_bucket["geomean_ms_by_client"]
                        [client], 0.0)
                    self.assertLessEqual(
                        geomean_bucket["geomean_ms_by_client"]
                        [client],
                        mean_bucket["mean_ms_by_client"][client]
                        + 1e-9)

        # The per-client per-second harmonic means line
        # up with the counts too: a client that completed
        # nothing that second has no harmonic mean, and
        # a harmonic mean is at most that client's
        # geomean that second.
        per_client_harmonic = \
            result.per_client_harmonic_time_series
        self.assertEqual(len(per_client_harmonic),
                         len(result.time_series))
        for count_bucket, harmonic_bucket, \
                geomean_bucket in zip(
                    per_client, per_client_harmonic,
                    per_client_geomean):
            self.assertEqual(
                set(harmonic_bucket["harmonic_ms_by_client"]),
                set(count_bucket["ops_by_client"]))
            for client, count in \
                    count_bucket["ops_by_client"].items():
                if count == 0:
                    self.assertIsNone(
                        harmonic_bucket["harmonic_ms_by_client"]
                        [client])
                else:
                    self.assertGreaterEqual(
                        harmonic_bucket["harmonic_ms_by_client"]
                        [client], 0.0)
                    self.assertLessEqual(
                        harmonic_bucket["harmonic_ms_by_client"]
                        [client],
                        geomean_bucket["geomean_ms_by_client"]
                        [client] + 1e-9)

        # The per-client per-second root mean squares
        # line up with the counts too: a client that
        # completed nothing that second has no rms, and
        # an rms is at least that client's mean that
        # second.
        per_client_rms = result.per_client_rms_time_series
        self.assertEqual(len(per_client_rms),
                         len(result.time_series))
        for count_bucket, rms_bucket, mean_bucket in zip(
                per_client, per_client_rms,
                per_client_mean):
            self.assertEqual(
                set(rms_bucket["rms_ms_by_client"]),
                set(count_bucket["ops_by_client"]))
            for client, count in \
                    count_bucket["ops_by_client"].items():
                if count == 0:
                    self.assertIsNone(
                        rms_bucket["rms_ms_by_client"][client])
                else:
                    self.assertGreaterEqual(
                        rms_bucket["rms_ms_by_client"][client]
                        + 1e-9,
                        mean_bucket["mean_ms_by_client"]
                        [client])

        # The per-client per-second trimeans line up
        # with the counts too: a client that completed
        # nothing that second has no trimean, and a
        # trimean sits between that client's p25 and
        # p75 that second.
        per_client_trimean = \
            result.per_client_trimean_time_series
        per_client_p25 = result.per_client_p25_time_series
        per_client_p75 = result.per_client_p75_time_series
        self.assertEqual(len(per_client_trimean),
                         len(result.time_series))
        for count_bucket, trimean_bucket, p25_bucket, \
                p75_bucket in zip(per_client,
                                  per_client_trimean,
                                  per_client_p25,
                                  per_client_p75):
            self.assertEqual(
                set(trimean_bucket["trimean_ms_by_client"]),
                set(count_bucket["ops_by_client"]))
            for client, count in \
                    count_bucket["ops_by_client"].items():
                if count == 0:
                    self.assertIsNone(
                        trimean_bucket["trimean_ms_by_client"]
                        [client])
                else:
                    self.assertGreaterEqual(
                        trimean_bucket["trimean_ms_by_client"]
                        [client],
                        p25_bucket["p25_ms_by_client"][client])
                    self.assertLessEqual(
                        trimean_bucket["trimean_ms_by_client"]
                        [client],
                        p75_bucket["p75_ms_by_client"][client])

        # The per-client per-second midhinges line up
        # with the counts too: a client that completed
        # nothing that second has no midhinge, and a
        # midhinge sits between that client's p25 and
        # p75 that second.
        per_client_midhinge = \
            result.per_client_midhinge_time_series
        self.assertEqual(len(per_client_midhinge),
                         len(result.time_series))
        for count_bucket, midhinge_bucket, p25_bucket, \
                p75_bucket in zip(per_client,
                                  per_client_midhinge,
                                  per_client_p25,
                                  per_client_p75):
            self.assertEqual(
                set(midhinge_bucket["midhinge_ms_by_client"]),
                set(count_bucket["ops_by_client"]))
            for client, count in \
                    count_bucket["ops_by_client"].items():
                if count == 0:
                    self.assertIsNone(
                        midhinge_bucket["midhinge_ms_by_client"]
                        [client])
                else:
                    self.assertGreaterEqual(
                        midhinge_bucket["midhinge_ms_by_client"]
                        [client],
                        p25_bucket["p25_ms_by_client"][client])
                    self.assertLessEqual(
                        midhinge_bucket["midhinge_ms_by_client"]
                        [client],
                        p75_bucket["p75_ms_by_client"][client])

        # The per-client per-second midranges line up
        # with the counts too: a client that completed
        # nothing that second has no midrange, and a
        # midrange sits between that client's min and
        # max that second.
        per_client_midrange = \
            result.per_client_midrange_time_series
        self.assertEqual(len(per_client_midrange),
                         len(result.time_series))
        for count_bucket, midrange_bucket, min_bucket, \
                max_bucket in zip(per_client,
                                  per_client_midrange,
                                  per_client_min,
                                  per_client_max):
            self.assertEqual(
                set(midrange_bucket["midrange_ms_by_client"]),
                set(count_bucket["ops_by_client"]))
            for client, count in \
                    count_bucket["ops_by_client"].items():
                if count == 0:
                    self.assertIsNone(
                        midrange_bucket["midrange_ms_by_client"]
                        [client])
                else:
                    self.assertGreaterEqual(
                        midrange_bucket["midrange_ms_by_client"]
                        [client],
                        min_bucket["min_ms_by_client"][client])
                    self.assertLessEqual(
                        midrange_bucket["midrange_ms_by_client"]
                        [client],
                        max_bucket["max_ms_by_client"][client])

    def test_per_op_time_series_read_only_mix(self):
        # A read-only mix records GET times only: no SET column data.
        workload = Workload(ops=100, clients=2, keys=20, value_size=8,
                            set_weight=0, get_weight=100, incr_weight=0,
                            del_weight=0)
        result = run_workload(DictClient, workload, "baseline (dict)")
        self.assertEqual(set(result.times_by_op), {"GET"})
        self.assertEqual(len(result.times_by_op["GET"]), 100)


class TestDelOp(unittest.TestCase):
    def test_del_in_mix_ratio(self):
        # A 40:40:10:10 mix over 2000 ops should land near 10% DEL,
        # with DEL in the per-op stats like the other ops.
        workload = Workload(ops=2000, clients=4, keys=20, value_size=8,
                            set_weight=40, get_weight=40, incr_weight=10,
                            del_weight=10)
        result = run_workload(DictClient, workload, "baseline (dict)")
        per_op = result.per_op_summary
        self.assertEqual(set(per_op), {"SET", "GET", "INCR", "DEL"})
        del_share = per_op["DEL"]["count"] / result.ops
        self.assertAlmostEqual(del_share, 0.10, delta=0.05)
        self.assertEqual(result.errors, 0)
        total = sum(s["count"] for s in per_op.values())
        self.assertEqual(total, result.ops)

    def test_del_only_mix(self):
        # DELs on keys that were never SET still succeed (the server
        # replies 0), so a DEL-only run has no errors.
        workload = Workload(ops=200, clients=2, keys=20, value_size=8,
                            set_weight=0, get_weight=0, incr_weight=0,
                            del_weight=100)
        result = run_workload(DictClient, workload, "baseline (dict)")
        self.assertEqual(set(result.per_op_summary), {"DEL"})
        self.assertEqual(result.per_op_summary["DEL"]["count"], 200)
        self.assertEqual(result.errors, 0)

    def test_default_mix_includes_del(self):
        # The default mix carries a small DEL share (5 of 100).
        workload = Workload(ops=2000, clients=4, keys=20, value_size=8)
        self.assertEqual(workload.del_weight, 5)
        result = run_workload(DictClient, workload, "baseline (dict)")
        self.assertIn("DEL", result.per_op_summary)
        self.assertGreater(result.per_op_summary["DEL"]["count"], 0)
        self.assertEqual(result.errors, 0)

    def test_del_uses_set_get_keyspace(self):
        # DEL deletes the same "<prefix>:<rank>" keys SET and GET
        # use — not the INCR counter keyspace — so a deleted key is
        # gone for a later GET. Pre-populate the store, run a
        # DEL-only workload, and check every key is gone.
        store = DictStore()
        for rank in range(20):
            store.command("SET", f"kvbench:{rank}", "x" * 8)
        workload = Workload(ops=200, clients=2, keys=20, value_size=8,
                            set_weight=0, get_weight=0, incr_weight=0,
                            del_weight=100)
        result = run_workload(lambda: DictClient(store), workload,
                              "baseline (dict)")
        self.assertEqual(result.errors, 0)
        self.assertEqual(
            sum(1 for rank in range(20)
                if store.command("GET", f"kvbench:{rank}") is not None),
            0)


class TestZipfianDistribution(unittest.TestCase):
    def test_zipfian_run_reports_hot_hit_rate(self):
        # Zipfian with skew 1.0 over 1000 keys: the hottest 1% should
        # take ~39% of ops. 20000 ops give ~0.3pp sampling error, so
        # a ±5pp band is generous.
        workload = Workload(ops=20000, clients=4, keys=1000,
                            value_size=8, distribution="zipfian",
                            zipf_skew=1.0)
        result = run_workload(DictClient, workload, "baseline (dict)")
        self.assertEqual(result.ops, 20000)
        self.assertEqual(result.errors, 0)
        self.assertAlmostEqual(result.hot_hit_rate, 0.39, delta=0.05)
        self.assertEqual(result.hot_ops,
                         round(result.hot_hit_rate * result.ops))

    def test_uniform_run_hot_rate_is_about_one_percent(self):
        # Uniform picking lands ~1% of ops on the hottest 1% of keys.
        workload = Workload(ops=20000, clients=4, keys=1000,
                            value_size=8)
        result = run_workload(DictClient, workload, "baseline (dict)")
        self.assertAlmostEqual(result.hot_hit_rate, 0.01, delta=0.005)

    def test_zipfian_validation(self):
        with self.assertRaises(ValueError):
            Workload(ops=10, clients=1, keys=10,
                     distribution="normal")
        with self.assertRaises(ValueError):
            Workload(ops=10, clients=1, keys=10,
                     distribution="zipfian", zipf_skew=-1.0)


class TestKeyPrefix(unittest.TestCase):
    def test_default_prefix_is_kvbench(self):
        workload = Workload(ops=200, clients=2, keys=20, value_size=8)
        result = run_workload(DictClient, workload, "baseline (dict)")
        self.assertTrue(result.latencies_by_key)
        self.assertTrue(all(key.startswith("kvbench:")
                            for key in result.latencies_by_key))

    def test_custom_prefix_applies_to_all_keys(self):
        # SET/GET keys and INCR counter keys all carry the prefix,
        # so a run against a shared store touches only its own keys.
        workload = Workload(ops=500, clients=2, keys=20, value_size=8,
                            key_prefix="nightly")
        result = run_workload(DictClient, workload, "baseline (dict)")
        keys = set(result.latencies_by_key)
        self.assertTrue(keys)
        self.assertTrue(all(key.startswith("nightly:")
                            for key in keys))
        self.assertTrue(any(key.startswith("nightly:counter:")
                            for key in keys))
        self.assertFalse(any(key.startswith("kvbench:")
                             for key in keys))

    def test_empty_prefix_rejected(self):
        with self.assertRaises(ValueError):
            Workload(ops=10, clients=1, keys=10, key_prefix="")


class TestHotKeyLatency(unittest.TestCase):
    def test_zipfian_hot_key_is_rank_zero(self):
        # Under zipfian the hottest key by access count is rank 0:
        # it takes the largest share of ops, far above the rest.
        workload = Workload(ops=20000, clients=4, keys=1000,
                            value_size=8, distribution="zipfian",
                            zipf_skew=1.0)
        result = run_workload(DictClient, workload, "baseline (dict)")
        hot = result.hot_key_summary()
        self.assertEqual(len(hot), 5)
        self.assertEqual(hot[0]["key"], "kvbench:0")
        # Counts descend by rank; rank 0 alone takes ~13% at skew 1.
        counts = [entry["count"] for entry in hot]
        self.assertEqual(counts, sorted(counts, reverse=True))
        self.assertGreater(hot[0]["count"], 2000)
        for entry in hot:
            self.assertGreater(entry["count"], 0)
            self.assertGreaterEqual(entry["mean_ms"], 0)
            self.assertGreaterEqual(entry["p50_ms"], 0)
            self.assertGreaterEqual(entry["p95_ms"], entry["p50_ms"])
            self.assertGreaterEqual(entry["p99_ms"], entry["p95_ms"])
        # Per-key counts add back up to the total op count.
        total = sum(len(samples)
                    for samples in result.latencies_by_key.values())
        self.assertEqual(total, result.ops)

    def test_hot_key_summary_top_n_and_zero(self):
        workload = Workload(ops=2000, clients=2, keys=20, value_size=8)
        result = run_workload(DictClient, workload, "baseline (dict)")
        self.assertEqual(len(result.hot_key_summary(3)), 3)
        self.assertEqual(result.hot_key_summary(0), [])
        self.assertEqual(len(result.hot_key_summary(100)),
                         min(100, len(result.latencies_by_key)))

    def test_hot_keys_zero_disables_tracking(self):
        workload = Workload(ops=200, clients=2, keys=20, value_size=8,
                            hot_keys=0)
        result = run_workload(DictClient, workload, "baseline (dict)")
        self.assertEqual(result.latencies_by_key, {})
        self.assertEqual(result.hot_key_summary(), [])
        self.assertEqual(result.ops, 200)

    def test_hot_keys_validation(self):
        with self.assertRaises(ValueError):
            Workload(ops=10, clients=1, keys=10, hot_keys=-1)

    def test_warmup_excluded_from_per_key_stats(self):
        # Warmup ops run against the backend but must not land in
        # the per-key stats: counts still add up to the measured ops.
        workload = Workload(ops=200, clients=2, keys=20, value_size=8,
                            warmup_s=0.2)
        result = run_workload(DictClient, workload, "baseline (dict)")
        self.assertGreater(result.warmup_ops, 0)
        total = sum(len(samples)
                    for samples in result.latencies_by_key.values())
        self.assertEqual(total, result.ops)


class TestDurationMode(unittest.TestCase):
    def test_duration_run_stops_near_requested_time(self):
        # A 0.5s run against the fast dict baseline should stop
        # close to the deadline with a real op count and throughput.
        workload = Workload(clients=2, keys=20, value_size=8,
                            duration_s=0.5)
        self.assertEqual(workload.ops, 0)  # no fixed op target
        result = run_workload(DictClient, workload, "baseline (dict)")
        self.assertGreater(result.ops, 0)
        self.assertEqual(result.errors, 0)
        self.assertEqual(result.summary["count"], result.ops)
        self.assertGreater(result.ops_per_sec, 0)
        # Elapsed is measured from thread start to join, so it lands
        # just past the 0.5s deadline (in-flight batch at most).
        self.assertGreaterEqual(result.elapsed_s, 0.4)
        self.assertLess(result.elapsed_s, 2.0)

    def test_duration_run_with_pipeline(self):
        workload = Workload(clients=2, keys=20, value_size=8,
                            duration_s=0.5, pipeline=10)
        result = run_workload(DictClient, workload, "baseline (dict)")
        self.assertGreater(result.ops, 0)
        self.assertEqual(result.errors, 0)
        self.assertGreaterEqual(result.elapsed_s, 0.4)
        self.assertLess(result.elapsed_s, 2.0)

    def test_duration_validation(self):
        with self.assertRaises(ValueError):
            Workload(duration_s=0)
        with self.assertRaises(ValueError):
            Workload(duration_s=-5)
        # Clients and keys still need to be positive in duration mode.
        with self.assertRaises(ValueError):
            Workload(clients=0, duration_s=1)
        with self.assertRaises(ValueError):
            Workload(keys=0, duration_s=1)

    def test_format_duration(self):
        self.assertEqual(format_duration(10), "10s")
        self.assertEqual(format_duration(10.0), "10s")
        self.assertEqual(format_duration(1.5), "1.5s")
        self.assertEqual(format_duration(120), "2m")
        self.assertEqual(format_duration(90), "90s")


class TestKeyspaceSweep(unittest.TestCase):
    def test_sweep_runs_each_size(self):
        workload = Workload(ops=200, clients=2, keys=10, value_size=8)
        sweep = run_keyspace_sweep(DictClient, workload, [5, 20, 100])
        self.assertEqual([entry["keys"] for entry in sweep], [5, 20, 100])
        for entry in sweep:
            self.assertEqual(entry["ops"], 200)
            self.assertGreater(entry["ops_per_sec"], 0)
            self.assertGreaterEqual(entry["mean_ms"], 0)
            self.assertGreaterEqual(entry["p99_ms"], 0)
            # No p99 >= mean check: with 200 samples the p99 is the
            # second-slowest op, and a single scheduling stall can
            # push the mean above it — the mean is not bounded by
            # the p99 in general.
            # Each step carries per-op latency histograms in the
            # same shape as the main run's histograms_by_op: one
            # log-spaced bucket list per op that ran, and the
            # buckets across ops partition the step's ops.
            per_op = entry["histograms_by_op"]
            self.assertTrue(per_op)
            self.assertTrue(set(per_op) <= {"SET", "GET", "INCR",
                                            "DEL"})
            self.assertEqual(
                sum(sum(b["count"] for b in buckets)
                    for buckets in per_op.values()),
                entry["ops"])
        # The base workload is untouched: the sweep copies it per size.
        self.assertEqual(workload.keys, 10)

    def test_sweep_stops_on_unreachable_backend(self):
        def failing_factory():
            raise ConnectionError("connection refused")

        workload = Workload(ops=10, clients=1, keys=5)
        sweep = run_keyspace_sweep(failing_factory, workload, [5, 10])
        self.assertEqual(sweep, [])

    def test_sweep_validation(self):
        with self.assertRaises(ValueError):
            Workload(ops=10, clients=1, keys=10, sweep_keyspace=[0])
        with self.assertRaises(ValueError):
            Workload(ops=10, clients=1, keys=10, sweep_keyspace=[-5])
        with self.assertRaises(ValueError):
            Workload(ops=10, clients=1, keys=10,
                     sweep_keyspace=[10.5])
        # A valid sweep list is kept as-is.
        workload = Workload(ops=10, clients=1, keys=10,
                            sweep_keyspace=[100, 1000])
        self.assertEqual(workload.sweep_keyspace, [100, 1000])


class TestClientSweep(unittest.TestCase):
    def test_sweep_runs_each_count(self):
        workload = Workload(ops=200, clients=2, keys=10, value_size=8)
        sweep = run_client_sweep(DictClient, workload, [1, 2, 4])
        self.assertEqual([entry["clients"] for entry in sweep], [1, 2, 4])
        for entry in sweep:
            self.assertEqual(entry["ops"], 200)
            self.assertGreater(entry["ops_per_sec"], 0)
            self.assertGreaterEqual(entry["mean_ms"], 0)
            self.assertGreaterEqual(entry["p99_ms"], 0)
            # Each step carries per-op latency histograms in the
            # same shape as the main run's histograms_by_op: one
            # log-spaced bucket list per op that ran, and the
            # buckets across ops partition the step's ops.
            per_op = entry["histograms_by_op"]
            self.assertTrue(per_op)
            self.assertTrue(set(per_op) <= {"SET", "GET", "INCR",
                                            "DEL"})
            self.assertEqual(
                sum(sum(b["count"] for b in buckets)
                    for buckets in per_op.values()),
                entry["ops"])
        # The base workload is untouched: the sweep copies it per count.
        self.assertEqual(workload.clients, 2)

    def test_sweep_step_carries_per_op_errors(self):
        # A step where every SET fails still names SET per-op:
        # the step carries the run's per-op error counts, so the
        # step's per-op tables can show the failed op instead of
        # only the step's total. A clean sweep records an empty
        # map, not a missing key.
        class FailingSetClient:
            def __init__(self):
                self._inner = DictClient()

            def command(self, *args):
                if args[0] == "SET":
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

        workload = Workload(ops=200, clients=2, keys=20, value_size=8,
                            set_weight=50, get_weight=40, incr_weight=10)
        sweep = run_keyspace_sweep(FailingSetClient, workload, [20])
        self.assertEqual(len(sweep), 1)
        self.assertEqual(set(sweep[0]["errors_by_op"]), {"SET"})
        self.assertGreater(sweep[0]["errors_by_op"]["SET"], 0)
        self.assertNotIn("SET", sweep[0]["histograms_by_op"])
        clean = run_keyspace_sweep(DictClient, workload, [20])
        self.assertEqual(clean[0]["errors_by_op"], {})

    def test_sweep_stops_on_unreachable_backend(self):
        def failing_factory():
            raise ConnectionError("connection refused")

        workload = Workload(ops=10, clients=1, keys=5)
        sweep = run_client_sweep(failing_factory, workload, [1, 2])
        self.assertEqual(sweep, [])

    def test_sweep_validation(self):
        with self.assertRaises(ValueError):
            Workload(ops=10, clients=1, keys=10, sweep_clients=[0])
        with self.assertRaises(ValueError):
            Workload(ops=10, clients=1, keys=10, sweep_clients=[-2])
        with self.assertRaises(ValueError):
            Workload(ops=10, clients=1, keys=10,
                     sweep_clients=[1.5])
        # A valid sweep list is kept as-is.
        workload = Workload(ops=10, clients=1, keys=10,
                            sweep_clients=[1, 2, 4])
        self.assertEqual(workload.sweep_clients, [1, 2, 4])


class TestValueSizeSweep(unittest.TestCase):
    def test_sweep_runs_each_size(self):
        workload = Workload(ops=200, clients=2, keys=10, value_size=8)
        sweep = run_value_size_sweep(DictClient, workload, [8, 64, 512])
        self.assertEqual([entry["value_size"] for entry in sweep],
                         [8, 64, 512])
        for entry in sweep:
            self.assertEqual(entry["ops"], 200)
            self.assertGreater(entry["ops_per_sec"], 0)
            self.assertGreaterEqual(entry["mean_ms"], 0)
            self.assertGreaterEqual(entry["p99_ms"], 0)
            # No p99 >= mean check: with 200 samples a single
            # scheduling stall can push the mean above the p99 —
            # see TestKeyspaceSweep.
            # Each step carries per-op latency histograms in the
            # same shape as the main run's histograms_by_op: one
            # log-spaced bucket list per op that ran, and the
            # buckets across ops partition the step's ops.
            per_op = entry["histograms_by_op"]
            self.assertTrue(per_op)
            self.assertTrue(set(per_op) <= {"SET", "GET", "INCR",
                                            "DEL"})
            self.assertEqual(
                sum(sum(b["count"] for b in buckets)
                    for buckets in per_op.values()),
                entry["ops"])
        # The base workload is untouched: the sweep copies it per size.
        self.assertEqual(workload.value_size, 8)

    def test_sweep_stops_on_unreachable_backend(self):
        def failing_factory():
            raise ConnectionError("connection refused")

        workload = Workload(ops=10, clients=1, keys=5)
        sweep = run_value_size_sweep(failing_factory, workload, [8, 64])
        self.assertEqual(sweep, [])

    def test_sweep_validation(self):
        with self.assertRaises(ValueError):
            Workload(ops=10, clients=1, keys=10, sweep_value_size=[0])
        with self.assertRaises(ValueError):
            Workload(ops=10, clients=1, keys=10, sweep_value_size=[-8])
        with self.assertRaises(ValueError):
            Workload(ops=10, clients=1, keys=10,
                     sweep_value_size=[8.5])
        # A valid sweep list is kept as-is.
        workload = Workload(ops=10, clients=1, keys=10,
                            sweep_value_size=[32, 128])
        self.assertEqual(workload.sweep_value_size, [32, 128])


class TestWarmupMode(unittest.TestCase):
    def test_warmup_excluded_from_results(self):
        # A 0.3s warmup runs real ops, but none of them land in the
        # measured result: ops, latencies and elapsed cover the
        # measured phase only.
        workload = Workload(ops=200, clients=2, keys=20, value_size=8,
                            warmup_s=0.3)
        result = run_workload(DictClient, workload, "baseline (dict)")
        self.assertEqual(result.ops, 200)
        self.assertEqual(result.errors, 0)
        self.assertEqual(result.summary["count"], 200)
        self.assertGreater(result.warmup_ops, 0)
        self.assertEqual(result.summary["count"] + result.warmup_ops,
                         result.ops + result.warmup_ops)
        # Elapsed excludes the 0.3s warmup: the measured 200 dict ops
        # finish far faster than the warmup took.
        self.assertLess(result.elapsed_s, 1.0)
        self.assertLess(max(result.times_s), 1.0)
        # Warmup completions are discarded by client too: only
        # the measured 200 are recorded.
        self.assertEqual(
            sum(len(times)
                for times in result.times_by_client.values()),
            200)

    def test_warmup_with_duration_mode(self):
        # In duration mode the duration clock starts after warmup
        # ends, so elapsed is the duration, not duration + warmup.
        workload = Workload(clients=2, keys=20, value_size=8,
                            duration_s=0.5, warmup_s=0.3)
        result = run_workload(DictClient, workload, "baseline (dict)")
        self.assertGreater(result.ops, 0)
        self.assertEqual(result.errors, 0)
        self.assertGreater(result.warmup_ops, 0)
        self.assertGreaterEqual(result.elapsed_s, 0.4)
        self.assertLess(result.elapsed_s, 2.0)

    def test_warmup_keeps_measured_workload_identical(self):
        # The measured phase is re-seeded after warmup, so the same
        # workload draws the same keys and op mix with or without
        # a warmup: per-op counts and hot counts match exactly.
        warmed = Workload(ops=2000, clients=2, keys=20, value_size=8,
                          warmup_s=0.2)
        plain = Workload(ops=2000, clients=2, keys=20, value_size=8)
        warmed_result = run_workload(DictClient, warmed,
                                     "baseline (dict)")
        plain_result = run_workload(DictClient, plain, "baseline (dict)")
        # Latencies differ run to run, but the op counts per type
        # must be identical: the same keys and op mix were drawn.
        warmed_counts = {op: s["count"] for op, s in
                         warmed_result.per_op_summary.items()}
        plain_counts = {op: s["count"] for op, s in
                        plain_result.per_op_summary.items()}
        self.assertEqual(warmed_counts, plain_counts)
        self.assertEqual(warmed_result.hot_ops, plain_result.hot_ops)

    def test_warmup_validation(self):
        with self.assertRaises(ValueError):
            Workload(ops=10, clients=1, keys=10, warmup_s=-1)
        # Zero warmup is the default: no warmup phase at all.
        workload = Workload(ops=10, clients=1, keys=10, warmup_s=0)
        result = run_workload(DictClient, workload, "baseline (dict)")
        self.assertEqual(result.warmup_ops, 0)


if __name__ == "__main__":
    unittest.main()
