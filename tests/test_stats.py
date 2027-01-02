"""Tests for kvbench.stats percentile math."""

import math
import unittest

from kvbench.stats import error_time_series, geometric_mean, \
    harmonic_mean, midhinge, midrange, root_mean_square, \
    trimean, \
    histogram, percentile, \
    per_client_error_time_series, \
    per_client_geomean_time_series, \
    per_client_harmonic_time_series, \
    per_client_iqr_time_series, \
    per_client_mad_time_series, \
    per_client_max_time_series, \
    per_client_mean_time_series, \
    per_client_midhinge_time_series, \
    per_client_midrange_time_series, \
    per_client_min_time_series, \
    per_client_p50_time_series, \
    per_client_p25_time_series, \
    per_client_p10_time_series, \
    per_client_p5_time_series, \
    per_client_p1_time_series, \
    per_client_p99_9_time_series, \
    per_client_p99_99_time_series, \
    per_client_p99_999_time_series, \
    per_client_p75_time_series, \
    per_client_p90_time_series, \
    per_client_p95_time_series, \
    per_client_p99_time_series, \
    per_client_rms_time_series, \
    per_client_spread_time_series, \
    per_client_stddev_time_series, per_client_time_series, \
    per_client_trimean_time_series, \
    per_op_error_time_series, \
    per_op_geomean_time_series, \
    per_op_harmonic_time_series, per_op_iqr_time_series, \
    per_op_mad_time_series, \
    per_op_max_time_series, \
    per_op_mean_time_series, per_op_midhinge_time_series, \
    per_op_midrange_time_series, \
    per_op_min_time_series, \
    per_op_p50_time_series, \
    per_op_p25_time_series, \
    per_op_p10_time_series, \
    per_op_p5_time_series, \
    per_op_p1_time_series, \
    per_op_p99_9_time_series, \
    per_op_p99_99_time_series, \
    per_op_p99_999_time_series, \
    per_op_p75_time_series, \
    per_op_p90_time_series, per_op_p95_time_series, \
    per_op_p99_time_series, \
    per_op_rms_time_series, \
    per_op_spread_time_series, per_op_stddev_time_series, \
    per_op_time_series, per_op_trimean_time_series, \
    summarize, \
    time_series


class TestPercentile(unittest.TestCase):
    def test_known_data(self):
        data = sorted(range(1, 101))  # 1..100
        self.assertEqual(percentile(data, 50), 50)
        self.assertEqual(percentile(data, 95), 95)
        self.assertEqual(percentile(data, 99), 99)
        self.assertEqual(percentile(data, 100), 100)

    def test_single_sample(self):
        self.assertEqual(percentile([7], 50), 7)
        self.assertEqual(percentile([7], 99), 7)

    def test_small_data(self):
        # nearest-rank: ceil(0.5 * 4) - 1 = index 1
        self.assertEqual(percentile([10, 20, 30, 40], 50), 20)
        # ceil(0.95 * 4) - 1 = index 3
        self.assertEqual(percentile([10, 20, 30, 40], 95), 40)

    def test_empty_raises(self):
        with self.assertRaises(ValueError):
            percentile([], 50)

    def test_bad_p_raises(self):
        with self.assertRaises(ValueError):
            percentile([1, 2], 0)
        with self.assertRaises(ValueError):
            percentile([1, 2], 101)


class TestSummarize(unittest.TestCase):
    def test_known_latencies(self):
        # 1..10 ms in ns
        lat = [i * 1_000_000 for i in range(1, 11)]
        s = summarize(lat)
        self.assertEqual(s["count"], 10)
        self.assertAlmostEqual(s["mean_ms"], 5.5)
        self.assertAlmostEqual(s["p50_ms"], 5.0)
        self.assertAlmostEqual(s["p95_ms"], 10.0)
        self.assertAlmostEqual(s["min_ms"], 1.0)
        self.assertAlmostEqual(s["max_ms"], 10.0)

    def test_empty(self):
        s = summarize([])
        self.assertEqual(s["count"], 0)
        self.assertEqual(s["mean_ms"], 0.0)


class TestHistogram(unittest.TestCase):
    def test_known_latencies(self):
        # 0.05, 0.1, 0.2, 0.6, 2.0 ms and one 2000 ms outlier.
        lat = [50_000, 100_000, 200_000, 600_000, 2_000_000,
               2_000_000_000]
        buckets = histogram(lat)
        by_upper = {b["upper_ms"]: b["count"] for b in buckets}
        self.assertEqual(by_upper[0.1], 2)   # 0.05 and 0.1 ms
        self.assertEqual(by_upper[0.25], 1)  # 0.2 ms
        self.assertEqual(by_upper[0.5], 0)
        self.assertEqual(by_upper[1], 1)     # 0.6 ms
        self.assertEqual(by_upper[2], 1)     # 2.0 ms, edge inclusive
        self.assertEqual(by_upper[None], 1)  # overflow: 2000 ms
        self.assertEqual(sum(by_upper.values()), 6)

    def test_trailing_empty_buckets_dropped(self):
        # All samples fast: only buckets up to the last non-empty one.
        buckets = histogram([100_000] * 10)
        self.assertEqual(len(buckets), 1)
        self.assertEqual(buckets[0], {"upper_ms": 0.1, "count": 10})

    def test_empty(self):
        self.assertEqual(histogram([]), [])


class TestTimeSeries(unittest.TestCase):
    def test_known_times(self):
        # 1 ms and 2 ms ops in second 0, one 4 ms op in second 2:
        # second 1 is empty and must still appear.
        series = time_series(
            [1_000_000, 2_000_000, 4_000_000], [0.2, 0.9, 2.3])
        self.assertEqual(len(series), 3)
        self.assertEqual(series[0],
                         {"second": 0, "ops": 2, "mean_ms": 1.5,
                          "max_ms": 2.0, "p99_ms": 2.0,
                          "p95_ms": 2.0, "p50_ms": 1.0,
                          "min_ms": 1.0, "spread_ms": 1.0,
                          "stddev_ms": 0.5, "p90_ms": 2.0,
                          "p75_ms": 2.0, "p25_ms": 1.0,
                          "p10_ms": 1.0, "p5_ms": 1.0,
                          "p1_ms": 1.0, "p99_9_ms": 2.0,
                          "p99_99_ms": 2.0,
                          "p99_999_ms": 2.0,
                          "iqr_ms": 1.0, "mad_ms": 0.5,
                          "geomean_ms": 1.414213562373095,
                          "harmonic_ms": 1.3333333333333333,
                          "rms_ms": 1.5811388300841898,
                          "trimean_ms": 1.25,
                          "midhinge_ms": 1.5,
                          "midrange_ms": 1.5})
        self.assertEqual(series[1],
                         {"second": 1, "ops": 0, "mean_ms": 0.0,
                          "max_ms": 0.0, "p99_ms": 0.0,
                          "p95_ms": 0.0, "p50_ms": 0.0,
                          "min_ms": 0.0, "spread_ms": 0.0,
                          "stddev_ms": 0.0, "p90_ms": 0.0,
                          "p75_ms": 0.0, "p25_ms": 0.0,
                          "p10_ms": 0.0, "p5_ms": 0.0,
                          "p1_ms": 0.0, "p99_9_ms": 0.0,
                          "p99_99_ms": 0.0,
                          "p99_999_ms": 0.0,
                          "iqr_ms": 0.0, "mad_ms": 0.0,
                          "geomean_ms": 0.0,
                          "harmonic_ms": 0.0,
                          "rms_ms": 0.0,
                          "trimean_ms": 0.0,
                          "midhinge_ms": 0.0,
                          "midrange_ms": 0.0})
        self.assertEqual(series[2],
                         {"second": 2, "ops": 1, "mean_ms": 4.0,
                          "max_ms": 4.0, "p99_ms": 4.0,
                          "p95_ms": 4.0, "p50_ms": 4.0,
                          "min_ms": 4.0, "spread_ms": 0.0,
                          "stddev_ms": 0.0, "p90_ms": 4.0,
                          "p75_ms": 4.0, "p25_ms": 4.0,
                          "p10_ms": 4.0, "p5_ms": 4.0,
                          "p1_ms": 4.0, "p99_9_ms": 4.0,
                          "p99_99_ms": 4.0,
                          "p99_999_ms": 4.0,
                          "iqr_ms": 0.0, "mad_ms": 0.0,
                          "geomean_ms": 4.0,
                          "harmonic_ms": 4.0,
                          "rms_ms": 4.0,
                          "trimean_ms": 4.0,
                          "midhinge_ms": 4.0,
                          "midrange_ms": 4.0})

    def test_p99_distinguishes_outlier_from_broadly_slow(self):
        # Second 0: 99 ops at 1 ms and one 100 ms outlier —
        # nearest-rank p99 is the 99th of 100 samples, 1 ms,
        # while max is the outlier. Second 2 is broadly slow:
        # 100 ops at 10 ms, so p99 and max agree. The empty
        # second 1 reads p99 0.0, like mean/max.
        series = time_series(
            [1_000_000] * 99 + [100_000_000]
            + [10_000_000] * 100,
            [0.1] * 100 + [2.1] * 100)
        self.assertEqual([b["p99_ms"] for b in series],
                         [1.0, 0.0, 10.0])
        self.assertEqual([b["max_ms"] for b in series],
                         [100.0, 0.0, 10.0])
        for bucket in series:
            self.assertLessEqual(bucket["p99_ms"],
                                 bucket["max_ms"])

    def test_p95_shape_between_mean_and_p99(self):
        # Second 0: 95 ops at 1 ms, 4 at 10 ms and one
        # 100 ms outlier — nearest-rank p95 is the 95th of
        # 100 samples (1 ms) while p99 is the 99th (10 ms),
        # so p95 separates a thin tail from a broad one.
        # Second 2 is broadly slow: 100 ops at 10 ms, so
        # p95, p99 and max agree. The empty second 1 reads
        # p95 0.0, like mean/max/p99.
        series = time_series(
            [1_000_000] * 95 + [10_000_000] * 4
            + [100_000_000] + [10_000_000] * 100,
            [0.1] * 100 + [2.1] * 100)
        self.assertEqual([b["p95_ms"] for b in series],
                         [1.0, 0.0, 10.0])
        self.assertEqual([b["p99_ms"] for b in series],
                         [10.0, 0.0, 10.0])
        for bucket in series:
            self.assertLessEqual(bucket["p95_ms"],
                                 bucket["p99_ms"])

    def test_p50_typical_op_apart_from_tail(self):
        # Second 0: 50 ops at 1 ms, 49 at 10 ms and one
        # 100 ms outlier — nearest-rank p50 is the 50th of
        # 100 samples (1 ms, the typical op) while p95/p99
        # are 10 ms, so a heavy tail does not read as the
        # typical op slowing. Second 2 is broadly slow:
        # 100 ops at 10 ms, so p50, p95, p99 and max agree.
        # The empty second 1 reads p50 0.0, like
        # mean/max/p99/p95.
        series = time_series(
            [1_000_000] * 50 + [10_000_000] * 49
            + [100_000_000] + [10_000_000] * 100,
            [0.1] * 100 + [2.1] * 100)
        self.assertEqual([b["p50_ms"] for b in series],
                         [1.0, 0.0, 10.0])
        self.assertEqual([b["p95_ms"] for b in series],
                         [10.0, 0.0, 10.0])
        for bucket in series:
            self.assertLessEqual(bucket["p50_ms"],
                                 bucket["p95_ms"])

    def test_min_fastest_op_apart_from_typical_and_tail(self):
        # Second 0: one 0.5 ms op, 49 at 1 ms, 49 at 10 ms
        # and one 100 ms outlier — min is the fastest op
        # (0.5 ms) while p50 is 1 ms, so the floor reads
        # apart from the typical op and the tail. Second 2
        # is broadly slow: 100 ops at 10 ms, so min, p50,
        # p95, p99 and max agree. The empty second 1 reads
        # min 0.0, like mean/max/p99/p95/p50.
        series = time_series(
            [500_000] + [1_000_000] * 49 + [10_000_000] * 49
            + [100_000_000] + [10_000_000] * 100,
            [0.1] * 100 + [2.1] * 100)
        self.assertEqual([b["min_ms"] for b in series],
                         [0.5, 0.0, 10.0])
        self.assertEqual([b["p50_ms"] for b in series],
                         [1.0, 0.0, 10.0])
        for bucket in series:
            if bucket["ops"]:
                self.assertLessEqual(bucket["min_ms"],
                                     bucket["p50_ms"])

    def test_spread_max_minus_min_per_second(self):
        # Second 0: one 0.5 ms op, 49 at 1 ms, 49 at
        # 10 ms and one 100 ms outlier — spread is max
        # minus min (99.5 ms), so floor and ceiling pulled
        # apart reads apart from a shifted second. Second 2
        # is broadly slow: 100 ops at 10 ms, so spread is
        # 0.0 despite the high min/p50/max. The empty
        # second 1 reads spread 0.0, like
        # mean/max/p99/p95/p50/min.
        series = time_series(
            [500_000] + [1_000_000] * 49 + [10_000_000] * 49
            + [100_000_000] + [10_000_000] * 100,
            [0.1] * 100 + [2.1] * 100)
        self.assertEqual([b["spread_ms"] for b in series],
                         [99.5, 0.0, 0.0])
        for bucket in series:
            self.assertEqual(
                bucket["spread_ms"],
                bucket["max_ms"] - bucket["min_ms"]
                if bucket["ops"] else 0.0)

    def test_stddev_population_per_second(self):
        # Second 0: 50 ops at 1 ms and 50 at 11 ms —
        # samples scattered around the 6 ms mean, so the
        # population stddev is 5.0 ms. Second 2: 99 ops
        # at 1 ms and one 11 ms outlier — the same spread
        # (10.0 ms) but a far smaller stddev (~0.995 ms),
        # so scatter reads apart from a single outlier
        # stretching the spread. The empty second 1 reads
        # stddev 0.0, like mean/max/p99/p95/p50/min/spread,
        # as does a constant second.
        series = time_series(
            [1_000_000] * 50 + [11_000_000] * 50
            + [1_000_000] * 99 + [11_000_000]
            + [10_000_000] * 100,
            [0.1] * 100 + [2.1] * 100 + [3.1] * 100)
        self.assertEqual([b["spread_ms"] for b in series],
                         [10.0, 0.0, 10.0, 0.0])
        self.assertAlmostEqual(series[0]["stddev_ms"], 5.0)
        self.assertEqual(series[1]["stddev_ms"], 0.0)
        self.assertAlmostEqual(series[2]["stddev_ms"],
                               0.99498743710662)
        self.assertEqual(series[3]["stddev_ms"], 0.0)
        self.assertLess(series[2]["stddev_ms"],
                        series[0]["stddev_ms"])

    def test_p90_shape_between_p50_and_p95(self):
        # Second 0: 80 ops at 1 ms, 10 at 5 ms and 10 at
        # 10 ms — nearest-rank p50 is 1 ms, p90 is the
        # 90th of 100 samples (5 ms) and p95 is 10 ms, so
        # the shape between the typical op and the tail
        # reads per second too. Second 2 is broadly slow:
        # 100 ops at 10 ms, so p50, p90 and p95 agree. The
        # empty second 1 reads p90 0.0, like
        # mean/max/p99/p95/p50/min/spread/stddev.
        series = time_series(
            [1_000_000] * 80 + [5_000_000] * 10
            + [10_000_000] * 10 + [10_000_000] * 100,
            [0.1] * 100 + [2.1] * 100)
        self.assertEqual([b["p90_ms"] for b in series],
                         [5.0, 0.0, 10.0])
        self.assertEqual([b["p50_ms"] for b in series],
                         [1.0, 0.0, 10.0])
        self.assertEqual([b["p95_ms"] for b in series],
                         [10.0, 0.0, 10.0])
        for bucket in series:
            self.assertLessEqual(bucket["p50_ms"],
                                 bucket["p90_ms"])
            self.assertLessEqual(bucket["p90_ms"],
                                 bucket["p95_ms"])

    def test_p75_shape_between_p50_and_p90(self):
        # Second 0: 60 ops at 1 ms, 20 at 5 ms, 10 at
        # 10 ms and 10 at 20 ms — nearest-rank p50 is
        # 1 ms, p75 is the 75th of 100 samples (5 ms),
        # p90 is 10 ms and p95 is 20 ms, so the shape
        # between the typical op and the p90 reads per
        # second too. Second 2 is broadly slow: 100 ops
        # at 10 ms, so p50, p75 and p90 agree. The empty
        # second 1 reads p75 0.0, like
        # mean/max/p99/p95/p50/min/spread/stddev/p90.
        series = time_series(
            [1_000_000] * 60 + [5_000_000] * 20
            + [10_000_000] * 10 + [20_000_000] * 10
            + [10_000_000] * 100,
            [0.1] * 100 + [2.1] * 100)
        self.assertEqual([b["p75_ms"] for b in series],
                         [5.0, 0.0, 10.0])
        self.assertEqual([b["p50_ms"] for b in series],
                         [1.0, 0.0, 10.0])
        self.assertEqual([b["p90_ms"] for b in series],
                         [10.0, 0.0, 10.0])
        for bucket in series:
            self.assertLessEqual(bucket["p50_ms"],
                                 bucket["p75_ms"])
            self.assertLessEqual(bucket["p75_ms"],
                                 bucket["p90_ms"])

    def test_p25_shape_between_min_and_p50(self):
        # Second 0: 10 ops at 1 ms, 20 at 5 ms and 70 at
        # 10 ms — nearest-rank p25 is the 25th of 100
        # samples (5 ms), between min (1 ms) and p50
        # (10 ms), so the shape between the floor and the
        # typical op reads per second too. Second 2 is
        # broadly slow: 100 ops at 10 ms, so min, p25 and
        # p50 agree. The empty second 1 reads p25 0.0,
        # like mean/max/p99/p95/p50/min/spread/stddev/
        # p90/p75.
        series = time_series(
            [1_000_000] * 10 + [5_000_000] * 20
            + [10_000_000] * 70 + [10_000_000] * 100,
            [0.1] * 100 + [2.1] * 100)
        self.assertEqual([b["p25_ms"] for b in series],
                         [5.0, 0.0, 10.0])
        self.assertEqual([b["min_ms"] for b in series],
                         [1.0, 0.0, 10.0])
        self.assertEqual([b["p50_ms"] for b in series],
                         [10.0, 0.0, 10.0])
        for bucket in series:
            self.assertLessEqual(bucket["min_ms"],
                                 bucket["p25_ms"])
            self.assertLessEqual(bucket["p25_ms"],
                                 bucket["p50_ms"])

    def test_p10_shape_between_min_and_p25(self):
        # Second 0: 5 ops at 1 ms, 10 at 3 ms and 85 at
        # 10 ms — nearest-rank p10 is the 10th of 100
        # samples (3 ms), between min (1 ms) and p25
        # (10 ms), so the shape between the floor and
        # the p25 reads per second too. Second 2 is
        # broadly slow: 100 ops at 10 ms, so min, p10
        # and p25 agree. The empty second 1 reads p10
        # 0.0, like mean/max/p99/p95/p50/min/spread/
        # stddev/p90/p75/p25.
        series = time_series(
            [1_000_000] * 5 + [3_000_000] * 10
            + [10_000_000] * 85 + [10_000_000] * 100,
            [0.1] * 100 + [2.1] * 100)
        self.assertEqual([b["p10_ms"] for b in series],
                         [3.0, 0.0, 10.0])
        self.assertEqual([b["min_ms"] for b in series],
                         [1.0, 0.0, 10.0])
        self.assertEqual([b["p25_ms"] for b in series],
                         [10.0, 0.0, 10.0])
        for bucket in series:
            self.assertLessEqual(bucket["min_ms"],
                                 bucket["p10_ms"])
            self.assertLessEqual(bucket["p10_ms"],
                                 bucket["p25_ms"])

    def test_p5_shape_between_min_and_p10(self):
        # Second 0: 2 ops at 1 ms, 6 at 2 ms, 10 at
        # 3 ms and 82 at 10 ms — nearest-rank p5 is the
        # 5th of 100 samples (2 ms), between min (1 ms)
        # and p10 (3 ms), so the shape between the floor
        # and the p10 reads per second too. Second 2 is
        # broadly slow: 100 ops at 10 ms, so min, p5
        # and p10 agree. The empty second 1 reads p5
        # 0.0, like mean/max/p99/p95/p50/min/spread/
        # stddev/p90/p75/p25/p10.
        series = time_series(
            [1_000_000] * 2 + [2_000_000] * 6
            + [3_000_000] * 10 + [10_000_000] * 82
            + [10_000_000] * 100,
            [0.1] * 100 + [2.1] * 100)
        self.assertEqual([b["p5_ms"] for b in series],
                         [2.0, 0.0, 10.0])
        self.assertEqual([b["min_ms"] for b in series],
                         [1.0, 0.0, 10.0])
        self.assertEqual([b["p10_ms"] for b in series],
                         [3.0, 0.0, 10.0])
        for bucket in series:
            self.assertLessEqual(bucket["min_ms"],
                                 bucket["p5_ms"])
            self.assertLessEqual(bucket["p5_ms"],
                                 bucket["p10_ms"])

    def test_p1_shape_between_min_and_p5(self):
        # Second 0: 1 op at 1 ms, 4 at 2 ms, 10 at
        # 3 ms and 185 at 10 ms — nearest-rank p1 is
        # the 2nd of 200 samples (2 ms), between min
        # (1 ms) and p5 (3 ms, the 10th), so the shape
        # between the floor and the p5 reads per second
        # too. Second 2 is broadly slow: 100 ops at
        # 10 ms, so min, p1 and p5 agree. The empty
        # second 1 reads p1 0.0, like mean/max/p99/
        # p95/p50/min/spread/stddev/p90/p75/p25/p10/p5.
        series = time_series(
            [1_000_000] + [2_000_000] * 4
            + [3_000_000] * 10 + [10_000_000] * 185
            + [10_000_000] * 100,
            [0.1] * 200 + [2.1] * 100)
        self.assertEqual([b["p1_ms"] for b in series],
                         [2.0, 0.0, 10.0])
        self.assertEqual([b["min_ms"] for b in series],
                         [1.0, 0.0, 10.0])
        self.assertEqual([b["p5_ms"] for b in series],
                         [3.0, 0.0, 10.0])
        for bucket in series:
            self.assertLessEqual(bucket["min_ms"],
                                 bucket["p1_ms"])
            self.assertLessEqual(bucket["p1_ms"],
                                 bucket["p5_ms"])

    def test_p99_9_shape_between_p99_and_max(self):
        # Second 0: 1980 ops at 10 ms, 17 at 20 ms, 2
        # at 30 ms and one 100 ms outlier — nearest-rank
        # p99 is the 1980th of 2000 samples (10 ms),
        # p99.9 the 1998th (30 ms) and max the outlier,
        # so the shape between the p99 and the max reads
        # per second too. Second 2 is broadly slow: 100
        # ops at 10 ms, so p99, p99.9 and max agree. The
        # empty second 1 reads p99.9 0.0, like
        # mean/max/p99/p95/p50/min/spread/stddev/p90/p75/
        # p25/p10/p5/p1.
        series = time_series(
            [10_000_000] * 1980 + [20_000_000] * 17
            + [30_000_000] * 2 + [100_000_000]
            + [10_000_000] * 100,
            [0.1] * 2000 + [2.1] * 100)
        self.assertEqual([b["p99_9_ms"] for b in series],
                         [30.0, 0.0, 10.0])
        self.assertEqual([b["p99_ms"] for b in series],
                         [10.0, 0.0, 10.0])
        self.assertEqual([b["max_ms"] for b in series],
                         [100.0, 0.0, 10.0])
        for bucket in series:
            self.assertLessEqual(bucket["p99_ms"],
                                 bucket["p99_9_ms"])
            self.assertLessEqual(bucket["p99_9_ms"],
                                 bucket["max_ms"])

    def test_p99_99_shape_between_p99_9_and_max(self):
        # Second 0: 19981 ops at 10 ms, 16 at 20 ms, 2
        # at 30 ms and one 100 ms outlier — nearest-rank
        # p99.9 is the 19981st of 20000 samples (10 ms),
        # p99.99 the 19999th (30 ms) and max the outlier,
        # so the shape between the p99.9 and the max reads
        # per second too. Second 2 is broadly slow: 100
        # ops at 10 ms, so p99.9, p99.99 and max agree.
        # The empty second 1 reads p99.99 0.0, like
        # mean/max/p99/p95/p50/min/spread/stddev/p90/p75/
        # p25/p10/p5/p1/p99.9.
        series = time_series(
            [10_000_000] * 19981 + [20_000_000] * 16
            + [30_000_000] * 2 + [100_000_000]
            + [10_000_000] * 100,
            [0.1] * 20000 + [2.1] * 100)
        self.assertEqual([b["p99_99_ms"] for b in series],
                         [30.0, 0.0, 10.0])
        self.assertEqual([b["p99_9_ms"] for b in series],
                         [10.0, 0.0, 10.0])
        self.assertEqual([b["max_ms"] for b in series],
                         [100.0, 0.0, 10.0])
        for bucket in series:
            self.assertLessEqual(bucket["p99_9_ms"],
                                 bucket["p99_99_ms"])
            self.assertLessEqual(bucket["p99_99_ms"],
                                 bucket["max_ms"])

    def test_p99_999_shape_between_p99_99_and_max(self):
        # Second 0: 99989 ops at 10 ms, 9 at 20 ms, 1
        # at 30 ms and one 100 ms outlier — nearest-rank
        # p99.99 is the 99990th of 100000 samples (20 ms),
        # p99.999 the 99999th (30 ms) and max the outlier,
        # so the shape between the p99.99 and the max
        # reads per second too. Second 2 is broadly slow:
        # 100 ops at 10 ms, so p99.99, p99.999 and max
        # agree. The empty second 1 reads p99.999 0.0,
        # like mean/max/p99/p95/p50/min/spread/stddev/p90/
        # p75/p25/p10/p5/p1/p99.9/p99.99.
        series = time_series(
            [10_000_000] * 99989 + [20_000_000] * 9
            + [30_000_000] + [100_000_000]
            + [10_000_000] * 100,
            [0.1] * 100000 + [2.1] * 100)
        self.assertEqual([b["p99_999_ms"] for b in series],
                         [30.0, 0.0, 10.0])
        self.assertEqual([b["p99_99_ms"] for b in series],
                         [20.0, 0.0, 10.0])
        self.assertEqual([b["max_ms"] for b in series],
                         [100.0, 0.0, 10.0])
        for bucket in series:
            self.assertLessEqual(bucket["p99_99_ms"],
                                 bucket["p99_999_ms"])
            self.assertLessEqual(bucket["p99_999_ms"],
                                 bucket["max_ms"])

    def test_iqr_middle_half_width_per_second(self):
        # Second 0: 1..100 ms, so nearest-rank p25 is
        # 25 ms and p75 is 75 ms — iqr 50 ms, apart from
        # the 99 ms full spread. Second 2: 99 ops at
        # 10 ms and one 100 ms outlier stretches the
        # spread to 90 ms but leaves p25/p75 at 10 ms, so
        # the iqr stays 0.0. The empty second 1 reads iqr
        # 0.0, like mean/max and the percentiles.
        series = time_series(
            [i * 1_000_000 for i in range(1, 101)]
            + [10_000_000] * 99 + [100_000_000],
            [0.1] * 100 + [2.1] * 100)
        self.assertEqual([b["iqr_ms"] for b in series],
                         [50.0, 0.0, 0.0])
        self.assertEqual([b["p75_ms"] for b in series],
                         [75.0, 0.0, 10.0])
        self.assertEqual([b["p25_ms"] for b in series],
                         [25.0, 0.0, 10.0])
        self.assertEqual([b["spread_ms"] for b in series],
                         [99.0, 0.0, 90.0])
        for bucket in series:
            self.assertAlmostEqual(
                bucket["iqr_ms"],
                bucket["p75_ms"] - bucket["p25_ms"])
            self.assertLessEqual(bucket["iqr_ms"],
                                 bucket["spread_ms"])

    def test_mad_robust_spread_per_second(self):
        # Second 0: 1..100 ms, nearest-rank p50 is 50 ms;
        # |latency - 50| runs 49..0,1..50, whose median
        # (mean of the two middle values) is 25 ms.
        # Second 2: 99 ops at 10 ms and one 100 ms outlier
        # inflates the stddev but leaves p50 at 10 ms and
        # 99 of 100 deviations at 0, so the mad stays 0.0.
        # The empty second 1 reads mad 0.0, like mean/max
        # and the percentiles.
        series = time_series(
            [i * 1_000_000 for i in range(1, 101)]
            + [10_000_000] * 99 + [100_000_000],
            [0.1] * 100 + [2.1] * 100)
        self.assertEqual([b["mad_ms"] for b in series],
                         [25.0, 0.0, 0.0])
        self.assertEqual([b["p50_ms"] for b in series],
                         [50.0, 0.0, 10.0])
        self.assertGreater(series[2]["stddev_ms"], 0.0)
        for bucket in series:
            self.assertLessEqual(bucket["mad_ms"],
                                 bucket["spread_ms"])

    def test_geomean_multiplicative_centre_per_second(self):
        # Second 0: 1 ms and 4 ms — geometric mean 2.0,
        # apart from the 2.5 arithmetic mean. Second 2:
        # 2 ms and 8 ms — geometric mean 4.0, apart from
        # the 5.0 mean, so a multiplicative shift reads
        # per second. The empty second 1 reads geomean
        # 0.0, like mean/max and the percentiles. A zero
        # sample makes the product (and geomean) 0.0.
        series = time_series(
            [1_000_000, 4_000_000, 2_000_000, 8_000_000],
            [0.1, 0.2, 2.1, 2.2])
        self.assertEqual([b["geomean_ms"] for b in series],
                         [2.0, 0.0, 4.0])
        self.assertEqual([b["mean_ms"] for b in series],
                         [2.5, 0.0, 5.0])
        for bucket in series:
            if bucket["ops"]:
                self.assertLessEqual(bucket["geomean_ms"],
                                     bucket["mean_ms"])
                self.assertGreaterEqual(bucket["geomean_ms"],
                                        bucket["min_ms"])
                self.assertLessEqual(bucket["geomean_ms"],
                                     bucket["max_ms"])
        zero = time_series([0, 4_000_000], [0.1, 0.2])
        self.assertEqual(zero[0]["geomean_ms"], 0.0)
        self.assertEqual(geometric_mean([1.0, 4.0]), 2.0)
        self.assertEqual(geometric_mean([0.0, 4.0]), 0.0)
        with self.assertRaises(ValueError):
            geometric_mean([])
        with self.assertRaises(ValueError):
            geometric_mean([-1.0, 4.0])

    def test_harmonic_fastest_weighted_centre_per_second(self):
        # Second 0: 1 ms and 4 ms — harmonic mean 1.6,
        # below the 2.0 geometric and 2.5 arithmetic
        # means, weighted toward the fastest op. Second
        # 2: 2 ms and 8 ms — harmonic mean 3.2, apart
        # from the 4.0 geomean and 5.0 mean. The empty
        # second 1 reads harmonic 0.0, like mean/max. A
        # zero sample makes a reciprocal infinite, so
        # the harmonic mean is 0.0 in the limit.
        series = time_series(
            [1_000_000, 4_000_000, 2_000_000, 8_000_000],
            [0.1, 0.2, 2.1, 2.2])
        self.assertEqual([b["harmonic_ms"] for b in series],
                         [1.6, 0.0, 3.2])
        for bucket in series:
            if bucket["ops"]:
                self.assertLessEqual(bucket["harmonic_ms"],
                                     bucket["geomean_ms"])
                self.assertGreaterEqual(bucket["harmonic_ms"],
                                        bucket["min_ms"])
                self.assertLessEqual(bucket["harmonic_ms"],
                                     bucket["max_ms"])
        zero = time_series([0, 4_000_000], [0.1, 0.2])
        self.assertEqual(zero[0]["harmonic_ms"], 0.0)
        self.assertEqual(harmonic_mean([1.0, 4.0]), 1.6)
        self.assertEqual(harmonic_mean([0.0, 4.0]), 0.0)
        self.assertEqual(harmonic_mean([4.0]), 4.0)
        with self.assertRaises(ValueError):
            harmonic_mean([])
        with self.assertRaises(ValueError):
            harmonic_mean([-1.0, 4.0])

    def test_rms_slowest_weighted_centre_per_second(self):
        # Second 0: 1 ms and 4 ms — RMS sqrt(8.5), above
        # the 2.5 arithmetic, 2.0 geometric and 1.6
        # harmonic means, weighted toward the slowest op.
        # Second 2: 2 ms and 8 ms — RMS sqrt(34). The
        # empty second 1 reads rms 0.0, like mean/max. A
        # zero sample contributes nothing to the sum of
        # squares, so [0, 4] reads sqrt(8), not 0.0.
        series = time_series(
            [1_000_000, 4_000_000, 2_000_000, 8_000_000],
            [0.1, 0.2, 2.1, 2.2])
        self.assertEqual([b["rms_ms"] for b in series],
                         [math.sqrt(8.5), 0.0, math.sqrt(34.0)])
        for bucket in series:
            if bucket["ops"]:
                self.assertGreaterEqual(bucket["rms_ms"],
                                        bucket["mean_ms"])
                self.assertGreaterEqual(bucket["rms_ms"],
                                        bucket["geomean_ms"])
                self.assertLessEqual(bucket["rms_ms"],
                                     bucket["max_ms"])
        zero = time_series([0, 4_000_000], [0.1, 0.2])
        self.assertEqual(zero[0]["rms_ms"], math.sqrt(8.0))
        self.assertEqual(root_mean_square([1.0, 4.0]),
                         math.sqrt(8.5))
        self.assertEqual(root_mean_square([0.0, 4.0]),
                         math.sqrt(8.0))
        self.assertEqual(root_mean_square([4.0]), 4.0)
        with self.assertRaises(ValueError):
            root_mean_square([])
        with self.assertRaises(ValueError):
            root_mean_square([-1.0, 4.0])

    def test_trimean_robust_centre_per_second(self):
        # Second 0: 1, 2, 3 ms and a 100 ms outlier —
        # nearest-rank quartiles p25 1, p50 2, p75 3, so
        # the trimean is (1 + 2*2 + 3) / 4 = 2.0, far
        # below the 26.5 arithmetic mean the outlier
        # inflates. Second 2: 2, 4, 6, 8 ms — quartiles
        # 2, 4, 6, trimean (2 + 8 + 6) / 4 = 4.0. The
        # empty second 1 reads trimean 0.0, like
        # mean/max.
        series = time_series(
            [1_000_000, 2_000_000, 3_000_000, 100_000_000,
             2_000_000, 4_000_000, 6_000_000, 8_000_000],
            [0.1, 0.2, 0.3, 0.4, 2.1, 2.2, 2.3, 2.4])
        self.assertEqual([b["trimean_ms"] for b in series],
                         [2.0, 0.0, 4.0])
        for bucket in series:
            if bucket["ops"]:
                self.assertEqual(
                    bucket["trimean_ms"],
                    (bucket["p25_ms"] + 2 * bucket["p50_ms"]
                     + bucket["p75_ms"]) / 4)
                self.assertGreaterEqual(bucket["trimean_ms"],
                                        bucket["p25_ms"])
                self.assertLessEqual(bucket["trimean_ms"],
                                     bucket["p75_ms"])
        self.assertLess(series[0]["trimean_ms"],
                        series[0]["mean_ms"])
        self.assertEqual(trimean([1.0, 2.0, 3.0, 100.0]),
                         2.0)
        self.assertEqual(trimean([4.0]), 4.0)
        self.assertEqual(trimean([0.0, 4.0]), 1.0)
        with self.assertRaises(ValueError):
            trimean([])

    def test_midhinge_robust_centre_per_second(self):
        # Second 0: 1, 2, 3 ms and a 100 ms outlier —
        # nearest-rank quartiles p25 1, p75 3, so the
        # midhinge is (1 + 3) / 2 = 2.0, far below the
        # 26.5 arithmetic mean the outlier inflates.
        # Second 2: 2, 4, 6, 8 ms — quartiles 2 and 6,
        # midhinge (2 + 6) / 2 = 4.0. The empty second
        # 1 reads midhinge 0.0, like mean/max.
        series = time_series(
            [1_000_000, 2_000_000, 3_000_000, 100_000_000,
             2_000_000, 4_000_000, 6_000_000, 8_000_000],
            [0.1, 0.2, 0.3, 0.4, 2.1, 2.2, 2.3, 2.4])
        self.assertEqual([b["midhinge_ms"] for b in series],
                         [2.0, 0.0, 4.0])
        for bucket in series:
            if bucket["ops"]:
                self.assertEqual(
                    bucket["midhinge_ms"],
                    (bucket["p25_ms"]
                     + bucket["p75_ms"]) / 2)
                self.assertGreaterEqual(bucket["midhinge_ms"],
                                        bucket["p25_ms"])
                self.assertLessEqual(bucket["midhinge_ms"],
                                     bucket["p75_ms"])
        self.assertLess(series[0]["midhinge_ms"],
                        series[0]["mean_ms"])
        self.assertEqual(midhinge([1.0, 2.0, 3.0, 100.0]),
                         2.0)
        self.assertEqual(midhinge([4.0]), 4.0)
        # [0, 4] has quartiles 0 and 4, midhinge 2.0 —
        # apart from its trimean of 1.0.
        self.assertEqual(midhinge([0.0, 4.0]), 2.0)
        with self.assertRaises(ValueError):
            midhinge([])

    def test_midrange_centre_of_extremes_per_second(self):
        # Second 0: 1, 2, 3 ms and a 100 ms outlier —
        # midrange (1 + 100) / 2 = 50.5, above the 26.5
        # mean and far above the 2.0 midhinge, since the
        # outlier moves it by half its distance. Second
        # 2: 2, 4, 6, 8 ms — midrange (2 + 8) / 2 = 5.0.
        # The empty second 1 reads midrange 0.0, like
        # mean/max.
        series = time_series(
            [1_000_000, 2_000_000, 3_000_000, 100_000_000,
             2_000_000, 4_000_000, 6_000_000, 8_000_000],
            [0.1, 0.2, 0.3, 0.4, 2.1, 2.2, 2.3, 2.4])
        self.assertEqual([b["midrange_ms"] for b in series],
                         [50.5, 0.0, 5.0])
        for bucket in series:
            if bucket["ops"]:
                self.assertEqual(
                    bucket["midrange_ms"],
                    (bucket["min_ms"]
                     + bucket["max_ms"]) / 2)
                self.assertGreaterEqual(bucket["midrange_ms"],
                                        bucket["min_ms"])
                self.assertLessEqual(bucket["midrange_ms"],
                                     bucket["max_ms"])
        self.assertGreater(series[0]["midrange_ms"],
                           series[0]["mean_ms"])
        self.assertGreater(series[0]["midrange_ms"],
                           series[0]["midhinge_ms"])
        self.assertEqual(midrange([1.0, 2.0, 3.0, 100.0]),
                         50.5)
        self.assertEqual(midrange([4.0]), 4.0)
        self.assertEqual(midrange([0.0, 4.0]), 2.0)
        with self.assertRaises(ValueError):
            midrange([])

    def test_empty(self):
        self.assertEqual(time_series([], []), [])

    def test_mismatched_lengths_raise(self):
        with self.assertRaises(ValueError):
            time_series([1_000_000], [0.1, 0.2])


class TestPerOpTimeSeries(unittest.TestCase):
    def test_known_times(self):
        # SETs in seconds 0 and 2, GETs in second 0 only: every
        # op carries a count in every bucket (a real 0 where it
        # completed nothing — the stall second 1 for both), and
        # the per-op counts sum to the overall per-second ops.
        series = per_op_time_series(
            {"SET": [0.2, 0.9, 2.3], "GET": [0.5]}, 3)
        self.assertEqual(
            [b["ops_by_op"] for b in series],
            [{"SET": 2, "GET": 1}, {"SET": 0, "GET": 0},
             {"SET": 1, "GET": 0}])
        self.assertEqual(
            [sum(b["ops_by_op"].values()) for b in series],
            [b["ops"] for b in time_series(
                [1, 1, 1, 1], [0.2, 0.5, 0.9, 2.3])])

    def test_recorded_no_ops_reads_empty_or_zero(self):
        self.assertEqual(per_op_time_series({}, 2),
                         [{"second": 0, "ops_by_op": {}},
                          {"second": 1, "ops_by_op": {}}])
        self.assertEqual(per_op_time_series({}, 0), [])
        # An op recorded with no completions (every attempt
        # failed) reads a real 0.
        self.assertEqual(per_op_time_series({"SET": []}, 1),
                         [{"second": 0, "ops_by_op": {"SET": 0}}])

    def test_unknown_reads_none_not_zero(self):
        # None = built before completion times were kept by op.
        self.assertIsNone(per_op_time_series(None, 3))

    def test_extends_past_given_seconds(self):
        series = per_op_time_series({"DEL": [4.1]}, 2)
        self.assertEqual(len(series), 5)
        self.assertEqual(series[4]["ops_by_op"], {"DEL": 1})
        self.assertEqual(
            per_op_time_series({"DEL": [0.1]}, 0),
            [{"second": 0, "ops_by_op": {"DEL": 1}}])

    def test_unusable_reads_none(self):
        for bad in ("soon", 3, [0.1], {"SET": "soon"},
                    {"SET": [0.1, "x"]}, {"SET": [float("nan")]},
                    {"SET": [True]}, {"BOGUS": [0.1]},
                    {1: [0.1]}):
            self.assertIsNone(per_op_time_series(bad, 2), bad)


class TestPerOpMeanTimeSeries(unittest.TestCase):
    def test_known_times_and_latencies(self):
        # SETs of 1 ms and 3 ms in second 0 (mean 2.0), a 4 ms
        # SET in second 2; GETs only in second 0. An op that
        # completed nothing in a second reads None, not 0.0, and
        # weighting each mean by its op count reproduces the
        # overall per-second mean.
        series = per_op_mean_time_series(
            {"SET": [0.2, 0.9, 2.3], "GET": [0.5]},
            {"SET": [1_000_000, 3_000_000, 4_000_000],
             "GET": [2_000_000]}, 3)
        self.assertEqual(
            [b["mean_ms_by_op"] for b in series],
            [{"SET": 2.0, "GET": 2.0},
             {"SET": None, "GET": None},
             {"SET": 4.0, "GET": None}])
        counts = per_op_time_series(
            {"SET": [0.2, 0.9, 2.3], "GET": [0.5]}, 3)
        overall = time_series(
            [1_000_000, 2_000_000, 3_000_000, 4_000_000],
            [0.2, 0.5, 0.9, 2.3])
        for bucket, count_bucket, overall_bucket in zip(
                series, counts, overall):
            if overall_bucket["ops"]:
                weighted = sum(
                    bucket["mean_ms_by_op"][op]
                    * count_bucket["ops_by_op"][op]
                    for op in count_bucket["ops_by_op"]
                    if count_bucket["ops_by_op"][op])
                self.assertAlmostEqual(
                    weighted / overall_bucket["ops"],
                    overall_bucket["mean_ms"])

    def test_recorded_no_ops_reads_empty_or_none(self):
        self.assertEqual(per_op_mean_time_series({}, {}, 2),
                         [{"second": 0, "mean_ms_by_op": {}},
                          {"second": 1, "mean_ms_by_op": {}}])
        self.assertEqual(per_op_mean_time_series({}, {}, 0), [])
        # An op recorded with no completions (every attempt
        # failed) has no mean, with or without an empty
        # latencies list.
        self.assertEqual(
            per_op_mean_time_series({"SET": []}, {}, 1),
            [{"second": 0, "mean_ms_by_op": {"SET": None}}])
        self.assertEqual(
            per_op_mean_time_series({"SET": []}, {"SET": []}, 1),
            [{"second": 0, "mean_ms_by_op": {"SET": None}}])

    def test_unknown_or_misaligned_reads_none(self):
        # None = built before completion times were kept by op.
        self.assertIsNone(per_op_mean_time_series(
            None, {"SET": [1_000_000]}, 3))
        self.assertIsNone(per_op_mean_time_series(
            {"SET": [0.1]}, None, 3))
        # Latencies that do not line up with the times: missing,
        # short, long, or samples for an op with no times.
        for latencies in ({}, {"SET": []},
                          {"SET": [1_000_000, 2_000_000]},
                          {"SET": [1_000_000], "GET": [1_000_000]}):
            self.assertIsNone(per_op_mean_time_series(
                {"SET": [0.1]}, latencies, 2), latencies)

    def test_extends_past_given_seconds(self):
        series = per_op_mean_time_series(
            {"DEL": [4.1]}, {"DEL": [2_000_000]}, 2)
        self.assertEqual(len(series), 5)
        self.assertEqual(series[0]["mean_ms_by_op"], {"DEL": None})
        self.assertEqual(series[4]["mean_ms_by_op"], {"DEL": 2.0})

    def test_unusable_reads_none(self):
        for times, latencies in (
                ("soon", {}), ({"SET": "soon"}, {"SET": [1]}),
                ({"SET": [0.1, "x"]}, {"SET": [1, 2]}),
                ({"SET": [float("nan")]}, {"SET": [1]}),
                ({"SET": [True]}, {"SET": [1]}),
                ({"BOGUS": [0.1]}, {"BOGUS": [1]}),
                ({"SET": [0.1]}, {"SET": ["x"]}),
                ({"SET": [0.1]}, {"SET": [float("inf")]}),
                ({"SET": [0.1]}, {"SET": [-1]}),
                ({"SET": [0.1]}, {"SET": [True]}),
                ({"SET": [0.1]}, {"BOGUS": [1]})):
            self.assertIsNone(
                per_op_mean_time_series(times, latencies, 2),
                (times, latencies))


class TestPerOpMaxTimeSeries(unittest.TestCase):
    def test_known_times_and_latencies(self):
        # SETs of 1 ms and 3 ms in second 0 (max 3.0, not the
        # 2.0 mean), a 4 ms SET in second 2; GETs only in
        # second 0. An op that completed nothing in a second
        # reads None, not 0.0, and the largest per-op max
        # reproduces the overall per-second max.
        series = per_op_max_time_series(
            {"SET": [0.2, 0.9, 2.3], "GET": [0.5]},
            {"SET": [1_000_000, 3_000_000, 4_000_000],
             "GET": [2_000_000]}, 3)
        self.assertEqual(
            [b["max_ms_by_op"] for b in series],
            [{"SET": 3.0, "GET": 2.0},
             {"SET": None, "GET": None},
             {"SET": 4.0, "GET": None}])
        overall = time_series(
            [1_000_000, 2_000_000, 3_000_000, 4_000_000],
            [0.2, 0.5, 0.9, 2.3])
        for bucket, overall_bucket in zip(series, overall):
            if overall_bucket["ops"]:
                self.assertAlmostEqual(
                    max(v for v in bucket["max_ms_by_op"].values()
                        if v is not None),
                    overall_bucket["max_ms"])

    def test_recorded_no_ops_reads_empty_or_none(self):
        self.assertEqual(per_op_max_time_series({}, {}, 2),
                         [{"second": 0, "max_ms_by_op": {}},
                          {"second": 1, "max_ms_by_op": {}}])
        self.assertEqual(per_op_max_time_series({}, {}, 0), [])
        # An op recorded with no completions (every attempt
        # failed) has no max, with or without an empty
        # latencies list.
        self.assertEqual(
            per_op_max_time_series({"SET": []}, {}, 1),
            [{"second": 0, "max_ms_by_op": {"SET": None}}])
        self.assertEqual(
            per_op_max_time_series({"SET": []}, {"SET": []}, 1),
            [{"second": 0, "max_ms_by_op": {"SET": None}}])

    def test_unknown_or_misaligned_reads_none(self):
        # None = built before completion times were kept by op.
        self.assertIsNone(per_op_max_time_series(
            None, {"SET": [1_000_000]}, 3))
        self.assertIsNone(per_op_max_time_series(
            {"SET": [0.1]}, None, 3))
        # Latencies that do not line up with the times: missing,
        # short, long, or samples for an op with no times.
        for latencies in ({}, {"SET": []},
                          {"SET": [1_000_000, 2_000_000]},
                          {"SET": [1_000_000], "GET": [1_000_000]}):
            self.assertIsNone(per_op_max_time_series(
                {"SET": [0.1]}, latencies, 2), latencies)

    def test_extends_past_given_seconds(self):
        series = per_op_max_time_series(
            {"DEL": [4.1]}, {"DEL": [2_000_000]}, 2)
        self.assertEqual(len(series), 5)
        self.assertEqual(series[0]["max_ms_by_op"], {"DEL": None})
        self.assertEqual(series[4]["max_ms_by_op"], {"DEL": 2.0})

    def test_unusable_reads_none(self):
        for times, latencies in (
                ("soon", {}), ({"SET": "soon"}, {"SET": [1]}),
                ({"SET": [0.1, "x"]}, {"SET": [1, 2]}),
                ({"SET": [float("nan")]}, {"SET": [1]}),
                ({"SET": [True]}, {"SET": [1]}),
                ({"BOGUS": [0.1]}, {"BOGUS": [1]}),
                ({"SET": [0.1]}, {"SET": ["x"]}),
                ({"SET": [0.1]}, {"SET": [float("inf")]}),
                ({"SET": [0.1]}, {"SET": [-1]}),
                ({"SET": [0.1]}, {"SET": [True]}),
                ({"SET": [0.1]}, {"BOGUS": [1]})):
            self.assertIsNone(
                per_op_max_time_series(times, latencies, 2),
                (times, latencies))


class TestPerOpP99TimeSeries(unittest.TestCase):
    def test_known_times_and_latencies(self):
        # SETs in second 0: 99 at 1 ms and one 100 ms outlier
        # (p99 1.0, not the 100.0 max); GETs in second 0: 100
        # at 10 ms (broadly slow, p99 10.0); a 4 ms SET in
        # second 2. An op that completed nothing in a second
        # reads None, not 0.0, and each per-op p99 is a real
        # sample that second, so it never exceeds that op's
        # per-second max.
        series = per_op_p99_time_series(
            {"SET": [0.1] * 100 + [2.3], "GET": [0.5] * 100},
            {"SET": [1_000_000] * 99 + [100_000_000, 4_000_000],
             "GET": [10_000_000] * 100}, 3)
        self.assertEqual(
            [b["p99_ms_by_op"] for b in series],
            [{"SET": 1.0, "GET": 10.0},
             {"SET": None, "GET": None},
             {"SET": 4.0, "GET": None}])
        maxima = per_op_max_time_series(
            {"SET": [0.1] * 100 + [2.3], "GET": [0.5] * 100},
            {"SET": [1_000_000] * 99 + [100_000_000, 4_000_000],
             "GET": [10_000_000] * 100}, 3)
        for bucket, max_bucket in zip(series, maxima):
            for op, p99 in bucket["p99_ms_by_op"].items():
                if p99 is not None:
                    self.assertLessEqual(
                        p99, max_bucket["max_ms_by_op"][op])

    def test_recorded_no_ops_reads_empty_or_none(self):
        self.assertEqual(per_op_p99_time_series({}, {}, 2),
                         [{"second": 0, "p99_ms_by_op": {}},
                          {"second": 1, "p99_ms_by_op": {}}])
        self.assertEqual(per_op_p99_time_series({}, {}, 0), [])
        self.assertEqual(
            per_op_p99_time_series({"SET": []}, {}, 1),
            [{"second": 0, "p99_ms_by_op": {"SET": None}}])
        self.assertEqual(
            per_op_p99_time_series({"SET": []}, {"SET": []}, 1),
            [{"second": 0, "p99_ms_by_op": {"SET": None}}])

    def test_unknown_or_misaligned_reads_none(self):
        self.assertIsNone(per_op_p99_time_series(
            None, {"SET": [1_000_000]}, 3))
        self.assertIsNone(per_op_p99_time_series(
            {"SET": [0.1]}, None, 3))
        for latencies in ({}, {"SET": []},
                          {"SET": [1_000_000, 2_000_000]},
                          {"SET": [1_000_000], "GET": [1_000_000]}):
            self.assertIsNone(per_op_p99_time_series(
                {"SET": [0.1]}, latencies, 2), latencies)

    def test_extends_past_given_seconds(self):
        series = per_op_p99_time_series(
            {"DEL": [4.1]}, {"DEL": [2_000_000]}, 2)
        self.assertEqual(len(series), 5)
        self.assertEqual(series[0]["p99_ms_by_op"], {"DEL": None})
        self.assertEqual(series[4]["p99_ms_by_op"], {"DEL": 2.0})

    def test_unusable_reads_none(self):
        for times, latencies in (
                ("soon", {}), ({"SET": "soon"}, {"SET": [1]}),
                ({"SET": [0.1, "x"]}, {"SET": [1, 2]}),
                ({"SET": [float("nan")]}, {"SET": [1]}),
                ({"SET": [True]}, {"SET": [1]}),
                ({"BOGUS": [0.1]}, {"BOGUS": [1]}),
                ({"SET": [0.1]}, {"SET": ["x"]}),
                ({"SET": [0.1]}, {"SET": [float("inf")]}),
                ({"SET": [0.1]}, {"SET": [-1]}),
                ({"SET": [0.1]}, {"SET": [True]}),
                ({"SET": [0.1]}, {"BOGUS": [1]})):
            self.assertIsNone(
                per_op_p99_time_series(times, latencies, 2),
                (times, latencies))


class TestPerOpP95TimeSeries(unittest.TestCase):
    def test_known_times_and_latencies(self):
        # SETs in second 0: 96 at 1 ms, 3 at 10 ms and one
        # 100 ms outlier (p95 1.0, p99 10.0, max 100.0);
        # GETs in second 0: 100 at 10 ms (broadly slow,
        # p95 10.0); a 4 ms SET in second 2. An op that
        # completed nothing in a second reads None, not 0.0,
        # and each per-op p95 never exceeds that op's p99.
        times = {"SET": [0.1] * 100 + [2.3], "GET": [0.5] * 100}
        latencies = {
            "SET": [1_000_000] * 96 + [10_000_000] * 3
                   + [100_000_000, 4_000_000],
            "GET": [10_000_000] * 100}
        series = per_op_p95_time_series(times, latencies, 3)
        self.assertEqual(
            [b["p95_ms_by_op"] for b in series],
            [{"SET": 1.0, "GET": 10.0},
             {"SET": None, "GET": None},
             {"SET": 4.0, "GET": None}])
        p99s = per_op_p99_time_series(times, latencies, 3)
        for bucket, p99_bucket in zip(series, p99s):
            for op, p95 in bucket["p95_ms_by_op"].items():
                if p95 is not None:
                    self.assertLessEqual(
                        p95, p99_bucket["p99_ms_by_op"][op])

    def test_recorded_no_ops_reads_empty_or_none(self):
        self.assertEqual(per_op_p95_time_series({}, {}, 2),
                         [{"second": 0, "p95_ms_by_op": {}},
                          {"second": 1, "p95_ms_by_op": {}}])
        self.assertEqual(per_op_p95_time_series({}, {}, 0), [])
        self.assertEqual(
            per_op_p95_time_series({"SET": []}, {}, 1),
            [{"second": 0, "p95_ms_by_op": {"SET": None}}])

    def test_unknown_or_misaligned_reads_none(self):
        self.assertIsNone(per_op_p95_time_series(
            None, {"SET": [1_000_000]}, 3))
        self.assertIsNone(per_op_p95_time_series(
            {"SET": [0.1]}, None, 3))
        for latencies in ({}, {"SET": []},
                          {"SET": [1_000_000, 2_000_000]},
                          {"SET": [1_000_000], "GET": [1_000_000]},
                          {"SET": [-1]}, {"BOGUS": [1]}):
            self.assertIsNone(per_op_p95_time_series(
                {"SET": [0.1]}, latencies, 2), latencies)

    def test_extends_past_given_seconds(self):
        series = per_op_p95_time_series(
            {"DEL": [4.1]}, {"DEL": [2_000_000]}, 2)
        self.assertEqual(len(series), 5)
        self.assertEqual(series[0]["p95_ms_by_op"], {"DEL": None})
        self.assertEqual(series[4]["p95_ms_by_op"], {"DEL": 2.0})

class TestPerOpP50TimeSeries(unittest.TestCase):
    def test_known_times_and_latencies(self):
        # SETs in second 0: 50 at 1 ms, 49 at 10 ms and one
        # 100 ms outlier (p50 1.0, p95 10.0); GETs in second
        # 0: 100 at 10 ms (typical op slow too, p50 10.0);
        # a 4 ms SET in second 2. An op that completed
        # nothing in a second reads None, not 0.0, and each
        # per-op p50 never exceeds that op's p95.
        times = {"SET": [0.1] * 100 + [2.3], "GET": [0.5] * 100}
        latencies = {
            "SET": [1_000_000] * 50 + [10_000_000] * 49
                   + [100_000_000, 4_000_000],
            "GET": [10_000_000] * 100}
        series = per_op_p50_time_series(times, latencies, 3)
        self.assertEqual(
            [b["p50_ms_by_op"] for b in series],
            [{"SET": 1.0, "GET": 10.0},
             {"SET": None, "GET": None},
             {"SET": 4.0, "GET": None}])
        p95s = per_op_p95_time_series(times, latencies, 3)
        for bucket, p95_bucket in zip(series, p95s):
            for op, p50 in bucket["p50_ms_by_op"].items():
                if p50 is not None:
                    self.assertLessEqual(
                        p50, p95_bucket["p95_ms_by_op"][op])

    def test_recorded_no_ops_reads_empty_or_none(self):
        self.assertEqual(per_op_p50_time_series({}, {}, 2),
                         [{"second": 0, "p50_ms_by_op": {}},
                          {"second": 1, "p50_ms_by_op": {}}])
        self.assertEqual(per_op_p50_time_series({}, {}, 0), [])
        self.assertEqual(
            per_op_p50_time_series({"SET": []}, {}, 1),
            [{"second": 0, "p50_ms_by_op": {"SET": None}}])

    def test_unknown_or_misaligned_reads_none(self):
        self.assertIsNone(per_op_p50_time_series(
            None, {"SET": [1_000_000]}, 3))
        self.assertIsNone(per_op_p50_time_series(
            {"SET": [0.1]}, None, 3))
        for latencies in ({}, {"SET": []},
                          {"SET": [1_000_000, 2_000_000]},
                          {"SET": [1_000_000], "GET": [1_000_000]},
                          {"SET": [-1]}, {"BOGUS": [1]}):
            self.assertIsNone(per_op_p50_time_series(
                {"SET": [0.1]}, latencies, 2), latencies)

    def test_extends_past_given_seconds(self):
        series = per_op_p50_time_series(
            {"DEL": [4.1]}, {"DEL": [2_000_000]}, 2)
        self.assertEqual(len(series), 5)
        self.assertEqual(series[0]["p50_ms_by_op"], {"DEL": None})
        self.assertEqual(series[4]["p50_ms_by_op"], {"DEL": 2.0})

class TestPerOpMinTimeSeries(unittest.TestCase):
    def test_known_times_and_latencies(self):
        # SETs in second 0: one 0.5 ms op, 49 at 1 ms, 49
        # at 10 ms and one 100 ms outlier (min 0.5, p50
        # 1.0); GETs in second 0: 100 at 10 ms (floor slow
        # too, min 10.0); a 4 ms SET in second 2. An op
        # that completed nothing in a second reads None,
        # not 0.0, each per-op min never exceeds that op's
        # p50.
        times = {"SET": [0.1] * 100 + [2.3], "GET": [0.5] * 100}
        latencies = {
            "SET": [500_000] + [1_000_000] * 49
                   + [10_000_000] * 49
                   + [100_000_000, 4_000_000],
            "GET": [10_000_000] * 100}
        series = per_op_min_time_series(times, latencies, 3)
        self.assertEqual(
            [b["min_ms_by_op"] for b in series],
            [{"SET": 0.5, "GET": 10.0},
             {"SET": None, "GET": None},
             {"SET": 4.0, "GET": None}])
        p50s = per_op_p50_time_series(times, latencies, 3)
        for bucket, p50_bucket in zip(series, p50s):
            for op, minimum in bucket["min_ms_by_op"].items():
                if minimum is not None:
                    self.assertLessEqual(
                        minimum, p50_bucket["p50_ms_by_op"][op])

    def test_recorded_no_ops_reads_empty_or_none(self):
        self.assertEqual(per_op_min_time_series({}, {}, 2),
                         [{"second": 0, "min_ms_by_op": {}},
                          {"second": 1, "min_ms_by_op": {}}])
        self.assertEqual(per_op_min_time_series({}, {}, 0), [])
        self.assertEqual(
            per_op_min_time_series({"SET": []}, {}, 1),
            [{"second": 0, "min_ms_by_op": {"SET": None}}])

    def test_unknown_or_misaligned_reads_none(self):
        self.assertIsNone(per_op_min_time_series(
            None, {"SET": [1_000_000]}, 3))
        self.assertIsNone(per_op_min_time_series(
            {"SET": [0.1]}, None, 3))
        for latencies in ({}, {"SET": []},
                          {"SET": [1_000_000, 2_000_000]},
                          {"SET": [1_000_000], "GET": [1_000_000]},
                          {"SET": [-1]}, {"BOGUS": [1]}):
            self.assertIsNone(per_op_min_time_series(
                {"SET": [0.1]}, latencies, 2), latencies)

    def test_extends_past_given_seconds(self):
        series = per_op_min_time_series(
            {"DEL": [4.1]}, {"DEL": [2_000_000]}, 2)
        self.assertEqual(len(series), 5)
        self.assertEqual(series[0]["min_ms_by_op"], {"DEL": None})
        self.assertEqual(series[4]["min_ms_by_op"], {"DEL": 2.0})


class TestPerOpSpreadTimeSeries(unittest.TestCase):
    def test_known_times_and_latencies(self):
        # SETs in second 0: one 0.5 ms op, 49 at 1 ms, 49
        # at 10 ms and one 100 ms outlier (spread 99.5);
        # GETs in second 0: 100 at 10 ms (tight, spread
        # 0.0 despite the high floor); a lone 4 ms SET in
        # second 2 (spread 0.0). An op that completed
        # nothing in a second reads None, not 0.0, and each
        # per-op spread is that op's max minus its min.
        times = {"SET": [0.1] * 100 + [2.3], "GET": [0.5] * 100}
        latencies = {
            "SET": [500_000] + [1_000_000] * 49
                   + [10_000_000] * 49
                   + [100_000_000, 4_000_000],
            "GET": [10_000_000] * 100}
        series = per_op_spread_time_series(times, latencies, 3)
        self.assertEqual(
            [b["spread_ms_by_op"] for b in series],
            [{"SET": 99.5, "GET": 0.0},
             {"SET": None, "GET": None},
             {"SET": 0.0, "GET": None}])
        maxima = per_op_max_time_series(times, latencies, 3)
        minima = per_op_min_time_series(times, latencies, 3)
        for bucket, max_bucket, min_bucket in zip(
                series, maxima, minima):
            for op, spread in bucket["spread_ms_by_op"].items():
                if spread is not None:
                    self.assertEqual(
                        spread,
                        max_bucket["max_ms_by_op"][op]
                        - min_bucket["min_ms_by_op"][op])

    def test_recorded_no_ops_reads_empty_or_none(self):
        self.assertEqual(
            per_op_spread_time_series({}, {}, 2),
            [{"second": 0, "spread_ms_by_op": {}},
             {"second": 1, "spread_ms_by_op": {}}])
        self.assertEqual(per_op_spread_time_series({}, {}, 0), [])
        self.assertEqual(
            per_op_spread_time_series({"SET": []}, {}, 1),
            [{"second": 0, "spread_ms_by_op": {"SET": None}}])

    def test_unknown_or_misaligned_reads_none(self):
        self.assertIsNone(per_op_spread_time_series(
            None, {"SET": [1_000_000]}, 3))
        self.assertIsNone(per_op_spread_time_series(
            {"SET": [0.1]}, None, 3))
        for latencies in ({}, {"SET": []},
                          {"SET": [1_000_000, 2_000_000]},
                          {"SET": [1_000_000], "GET": [1_000_000]},
                          {"SET": [-1]}, {"BOGUS": [1]}):
            self.assertIsNone(per_op_spread_time_series(
                {"SET": [0.1]}, latencies, 2), latencies)

    def test_extends_past_given_seconds(self):
        series = per_op_spread_time_series(
            {"DEL": [4.1]}, {"DEL": [2_000_000]}, 2)
        self.assertEqual(len(series), 5)
        self.assertEqual(series[0]["spread_ms_by_op"],
                         {"DEL": None})
        self.assertEqual(series[4]["spread_ms_by_op"],
                         {"DEL": 0.0})


class TestPerOpStddevTimeSeries(unittest.TestCase):
    def test_known_times_and_latencies(self):
        # SETs in second 0: 50 at 1 ms and 50 at 11 ms
        # (scattered, population stddev 5.0); GETs in second
        # 0: 99 at 1 ms plus one 11 ms outlier (same spread
        # 10.0, stddev ~0.995); a lone 4 ms SET in second 2
        # (stddev 0.0). An op that completed nothing in a
        # second reads None, not 0.0, and each per-op stddev
        # is at most half that op's spread.
        times = {"SET": [0.1] * 100 + [2.3], "GET": [0.5] * 100}
        latencies = {
            "SET": [1_000_000] * 50 + [11_000_000] * 50
                   + [4_000_000],
            "GET": [1_000_000] * 99 + [11_000_000]}
        series = per_op_stddev_time_series(times, latencies, 3)
        self.assertAlmostEqual(
            series[0]["stddev_ms_by_op"]["SET"], 5.0)
        self.assertAlmostEqual(
            series[0]["stddev_ms_by_op"]["GET"],
            0.99498743710662)
        self.assertEqual(series[1]["stddev_ms_by_op"],
                         {"SET": None, "GET": None})
        self.assertEqual(series[2]["stddev_ms_by_op"],
                         {"SET": 0.0, "GET": None})
        spreads = per_op_spread_time_series(times, latencies, 3)
        for bucket, spread_bucket in zip(series, spreads):
            for op, stddev in bucket["stddev_ms_by_op"].items():
                if stddev is not None:
                    self.assertLessEqual(
                        stddev,
                        spread_bucket["spread_ms_by_op"][op] / 2
                        + 1e-9)

    def test_recorded_no_ops_reads_empty_or_none(self):
        self.assertEqual(
            per_op_stddev_time_series({}, {}, 2),
            [{"second": 0, "stddev_ms_by_op": {}},
             {"second": 1, "stddev_ms_by_op": {}}])
        self.assertEqual(per_op_stddev_time_series({}, {}, 0), [])
        self.assertEqual(
            per_op_stddev_time_series({"SET": []}, {}, 1),
            [{"second": 0, "stddev_ms_by_op": {"SET": None}}])

    def test_unknown_or_misaligned_reads_none(self):
        self.assertIsNone(per_op_stddev_time_series(
            None, {"SET": [1_000_000]}, 3))
        self.assertIsNone(per_op_stddev_time_series(
            {"SET": [0.1]}, None, 3))
        for latencies in ({}, {"SET": []},
                          {"SET": [1_000_000, 2_000_000]},
                          {"SET": [1_000_000], "GET": [1_000_000]},
                          {"SET": [-1]}, {"BOGUS": [1]}):
            self.assertIsNone(per_op_stddev_time_series(
                {"SET": [0.1]}, latencies, 2), latencies)

    def test_extends_past_given_seconds(self):
        series = per_op_stddev_time_series(
            {"DEL": [4.1]}, {"DEL": [2_000_000]}, 2)
        self.assertEqual(len(series), 5)
        self.assertEqual(series[0]["stddev_ms_by_op"],
                         {"DEL": None})
        self.assertEqual(series[4]["stddev_ms_by_op"],
                         {"DEL": 0.0})


class TestPerOpP90TimeSeries(unittest.TestCase):
    def test_known_times_and_latencies(self):
        # SETs in second 0: 80 at 1 ms, 10 at 5 ms and 10
        # at 10 ms (nearest-rank p50 1.0, p90 5.0, p95
        # 10.0); GETs in second 0: 100 at 2 ms (p90 2.0);
        # a lone 4 ms SET in second 2 (p90 4.0). An op that
        # completed nothing in a second reads None, not 0.0,
        # and each per-op p90 sits between that op's p50 and
        # p95.
        times = {"SET": [0.1] * 100 + [2.3], "GET": [0.5] * 100}
        latencies = {
            "SET": [1_000_000] * 80 + [5_000_000] * 10
                   + [10_000_000] * 10 + [4_000_000],
            "GET": [2_000_000] * 100}
        series = per_op_p90_time_series(times, latencies, 3)
        self.assertEqual(series[0]["p90_ms_by_op"],
                         {"SET": 5.0, "GET": 2.0})
        self.assertEqual(series[1]["p90_ms_by_op"],
                         {"SET": None, "GET": None})
        self.assertEqual(series[2]["p90_ms_by_op"],
                         {"SET": 4.0, "GET": None})
        p50s = per_op_p50_time_series(times, latencies, 3)
        p95s = per_op_p95_time_series(times, latencies, 3)
        for bucket, p50_bucket, p95_bucket in zip(
                series, p50s, p95s):
            for op, p90 in bucket["p90_ms_by_op"].items():
                if p90 is not None:
                    self.assertLessEqual(
                        p50_bucket["p50_ms_by_op"][op], p90)
                    self.assertLessEqual(
                        p90, p95_bucket["p95_ms_by_op"][op])

    def test_recorded_no_ops_reads_empty_or_none(self):
        self.assertEqual(
            per_op_p90_time_series({}, {}, 2),
            [{"second": 0, "p90_ms_by_op": {}},
             {"second": 1, "p90_ms_by_op": {}}])
        self.assertEqual(per_op_p90_time_series({}, {}, 0), [])
        self.assertEqual(
            per_op_p90_time_series({"SET": []}, {}, 1),
            [{"second": 0, "p90_ms_by_op": {"SET": None}}])

    def test_unknown_or_misaligned_reads_none(self):
        self.assertIsNone(per_op_p90_time_series(
            None, {"SET": [1_000_000]}, 3))
        self.assertIsNone(per_op_p90_time_series(
            {"SET": [0.1]}, None, 3))
        for latencies in ({}, {"SET": []},
                          {"SET": [1_000_000, 2_000_000]},
                          {"SET": [1_000_000], "GET": [1_000_000]},
                          {"SET": [-1]}, {"BOGUS": [1]}):
            self.assertIsNone(per_op_p90_time_series(
                {"SET": [0.1]}, latencies, 2), latencies)

    def test_extends_past_given_seconds(self):
        series = per_op_p90_time_series(
            {"DEL": [4.1]}, {"DEL": [2_000_000]}, 2)
        self.assertEqual(len(series), 5)
        self.assertEqual(series[0]["p90_ms_by_op"],
                         {"DEL": None})
        self.assertEqual(series[4]["p90_ms_by_op"],
                         {"DEL": 2.0})


class TestPerOpP75TimeSeries(unittest.TestCase):
    def test_known_times_and_latencies(self):
        # SETs in second 0: 60 at 1 ms, 20 at 5 ms, 10
        # at 10 ms and 10 at 20 ms (nearest-rank p50 1.0,
        # p75 5.0, p90 10.0); GETs in second 0: 100 at
        # 2 ms (p75 2.0); a lone 4 ms SET in second 2
        # (p75 4.0). An op that completed nothing in a
        # second reads None, not 0.0, and each per-op p75
        # sits between that op's p50 and p90.
        times = {"SET": [0.1] * 100 + [2.3], "GET": [0.5] * 100}
        latencies = {
            "SET": [1_000_000] * 60 + [5_000_000] * 20
                   + [10_000_000] * 10 + [20_000_000] * 10
                   + [4_000_000],
            "GET": [2_000_000] * 100}
        series = per_op_p75_time_series(times, latencies, 3)
        self.assertEqual(series[0]["p75_ms_by_op"],
                         {"SET": 5.0, "GET": 2.0})
        self.assertEqual(series[1]["p75_ms_by_op"],
                         {"SET": None, "GET": None})
        self.assertEqual(series[2]["p75_ms_by_op"],
                         {"SET": 4.0, "GET": None})
        p50s = per_op_p50_time_series(times, latencies, 3)
        p90s = per_op_p90_time_series(times, latencies, 3)
        for bucket, p50_bucket, p90_bucket in zip(
                series, p50s, p90s):
            for op, p75 in bucket["p75_ms_by_op"].items():
                if p75 is not None:
                    self.assertLessEqual(
                        p50_bucket["p50_ms_by_op"][op], p75)
                    self.assertLessEqual(
                        p75, p90_bucket["p90_ms_by_op"][op])

    def test_recorded_no_ops_reads_empty_or_none(self):
        self.assertEqual(
            per_op_p75_time_series({}, {}, 2),
            [{"second": 0, "p75_ms_by_op": {}},
             {"second": 1, "p75_ms_by_op": {}}])
        self.assertEqual(per_op_p75_time_series({}, {}, 0), [])
        self.assertEqual(
            per_op_p75_time_series({"SET": []}, {}, 1),
            [{"second": 0, "p75_ms_by_op": {"SET": None}}])

    def test_unknown_or_misaligned_reads_none(self):
        self.assertIsNone(per_op_p75_time_series(
            None, {"SET": [1_000_000]}, 3))
        self.assertIsNone(per_op_p75_time_series(
            {"SET": [0.1]}, None, 3))
        for latencies in ({}, {"SET": []},
                          {"SET": [1_000_000, 2_000_000]},
                          {"SET": [1_000_000], "GET": [1_000_000]},
                          {"SET": [-1]}, {"BOGUS": [1]}):
            self.assertIsNone(per_op_p75_time_series(
                {"SET": [0.1]}, latencies, 2), latencies)

    def test_extends_past_given_seconds(self):
        series = per_op_p75_time_series(
            {"DEL": [4.1]}, {"DEL": [2_000_000]}, 2)
        self.assertEqual(len(series), 5)
        self.assertEqual(series[0]["p75_ms_by_op"],
                         {"DEL": None})
        self.assertEqual(series[4]["p75_ms_by_op"],
                         {"DEL": 2.0})


class TestPerOpP25TimeSeries(unittest.TestCase):
    def test_known_times_and_latencies(self):
        # SETs in second 0: 10 at 1 ms, 20 at 5 ms and 70
        # at 10 ms (nearest-rank min 1.0, p25 5.0, p50
        # 10.0); GETs in second 0: 100 at 2 ms (p25 2.0);
        # a lone 4 ms SET in second 2 (p25 4.0). An op
        # that completed nothing in a second reads None,
        # not 0.0, and each per-op p25 sits between that
        # op's min and p50.
        times = {"SET": [0.1] * 100 + [2.3], "GET": [0.5] * 100}
        latencies = {
            "SET": [1_000_000] * 10 + [5_000_000] * 20
                   + [10_000_000] * 70 + [4_000_000],
            "GET": [2_000_000] * 100}
        series = per_op_p25_time_series(times, latencies, 3)
        self.assertEqual(series[0]["p25_ms_by_op"],
                         {"SET": 5.0, "GET": 2.0})
        self.assertEqual(series[1]["p25_ms_by_op"],
                         {"SET": None, "GET": None})
        self.assertEqual(series[2]["p25_ms_by_op"],
                         {"SET": 4.0, "GET": None})
        mins = per_op_min_time_series(times, latencies, 3)
        p50s = per_op_p50_time_series(times, latencies, 3)
        for bucket, min_bucket, p50_bucket in zip(
                series, mins, p50s):
            for op, p25 in bucket["p25_ms_by_op"].items():
                if p25 is not None:
                    self.assertLessEqual(
                        min_bucket["min_ms_by_op"][op], p25)
                    self.assertLessEqual(
                        p25, p50_bucket["p50_ms_by_op"][op])

    def test_recorded_no_ops_reads_empty_or_none(self):
        self.assertEqual(
            per_op_p25_time_series({}, {}, 2),
            [{"second": 0, "p25_ms_by_op": {}},
             {"second": 1, "p25_ms_by_op": {}}])
        self.assertEqual(per_op_p25_time_series({}, {}, 0), [])
        self.assertEqual(
            per_op_p25_time_series({"SET": []}, {}, 1),
            [{"second": 0, "p25_ms_by_op": {"SET": None}}])

    def test_unknown_or_misaligned_reads_none(self):
        self.assertIsNone(per_op_p25_time_series(
            None, {"SET": [1_000_000]}, 3))
        self.assertIsNone(per_op_p25_time_series(
            {"SET": [0.1]}, None, 3))
        for latencies in ({}, {"SET": []},
                          {"SET": [1_000_000, 2_000_000]},
                          {"SET": [1_000_000], "GET": [1_000_000]},
                          {"SET": [-1]}, {"BOGUS": [1]}):
            self.assertIsNone(per_op_p25_time_series(
                {"SET": [0.1]}, latencies, 2), latencies)

    def test_extends_past_given_seconds(self):
        series = per_op_p25_time_series(
            {"DEL": [4.1]}, {"DEL": [2_000_000]}, 2)
        self.assertEqual(len(series), 5)
        self.assertEqual(series[0]["p25_ms_by_op"],
                         {"DEL": None})
        self.assertEqual(series[4]["p25_ms_by_op"],
                         {"DEL": 2.0})


class TestPerOpP10TimeSeries(unittest.TestCase):
    def test_known_times_and_latencies(self):
        # SETs in second 0: 5 at 1 ms, 10 at 3 ms and 85
        # at 10 ms (nearest-rank min 1.0, p10 3.0, p25
        # 10.0); GETs in second 0: 100 at 2 ms (p10 2.0);
        # a lone 4 ms SET in second 2 (p10 4.0). An op
        # that completed nothing in a second reads None,
        # not 0.0, and each per-op p10 sits between that
        # op's min and p25.
        times = {"SET": [0.1] * 100 + [2.3], "GET": [0.5] * 100}
        latencies = {
            "SET": [1_000_000] * 5 + [3_000_000] * 10
                   + [10_000_000] * 85 + [4_000_000],
            "GET": [2_000_000] * 100}
        series = per_op_p10_time_series(times, latencies, 3)
        self.assertEqual(series[0]["p10_ms_by_op"],
                         {"SET": 3.0, "GET": 2.0})
        self.assertEqual(series[1]["p10_ms_by_op"],
                         {"SET": None, "GET": None})
        self.assertEqual(series[2]["p10_ms_by_op"],
                         {"SET": 4.0, "GET": None})
        mins = per_op_min_time_series(times, latencies, 3)
        p25s = per_op_p25_time_series(times, latencies, 3)
        for bucket, min_bucket, p25_bucket in zip(
                series, mins, p25s):
            for op, p10 in bucket["p10_ms_by_op"].items():
                if p10 is not None:
                    self.assertLessEqual(
                        min_bucket["min_ms_by_op"][op], p10)
                    self.assertLessEqual(
                        p10, p25_bucket["p25_ms_by_op"][op])

    def test_recorded_no_ops_reads_empty_or_none(self):
        self.assertEqual(
            per_op_p10_time_series({}, {}, 2),
            [{"second": 0, "p10_ms_by_op": {}},
             {"second": 1, "p10_ms_by_op": {}}])
        self.assertEqual(per_op_p10_time_series({}, {}, 0), [])
        self.assertEqual(
            per_op_p10_time_series({"SET": []}, {}, 1),
            [{"second": 0, "p10_ms_by_op": {"SET": None}}])

    def test_unknown_or_misaligned_reads_none(self):
        self.assertIsNone(per_op_p10_time_series(
            None, {"SET": [1_000_000]}, 3))
        self.assertIsNone(per_op_p10_time_series(
            {"SET": [0.1]}, None, 3))
        for latencies in ({}, {"SET": []},
                          {"SET": [1_000_000, 2_000_000]},
                          {"SET": [1_000_000], "GET": [1_000_000]},
                          {"SET": [-1]}, {"BOGUS": [1]}):
            self.assertIsNone(per_op_p10_time_series(
                {"SET": [0.1]}, latencies, 2), latencies)

    def test_extends_past_given_seconds(self):
        series = per_op_p10_time_series(
            {"DEL": [4.1]}, {"DEL": [2_000_000]}, 2)
        self.assertEqual(len(series), 5)
        self.assertEqual(series[0]["p10_ms_by_op"],
                         {"DEL": None})
        self.assertEqual(series[4]["p10_ms_by_op"],
                         {"DEL": 2.0})


class TestPerOpP5TimeSeries(unittest.TestCase):
    def test_known_times_and_latencies(self):
        # SETs in second 0: 2 at 1 ms, 6 at 2 ms, 10 at
        # 3 ms and 82 at 10 ms (nearest-rank min 1.0, p5
        # 2.0, p10 3.0); GETs in second 0: 100 at 2 ms
        # (p5 2.0); a lone 4 ms SET in second 2 (p5 4.0).
        # An op that completed nothing in a second reads
        # None, not 0.0, and each per-op p5 sits between
        # that op's min and p10.
        times = {"SET": [0.1] * 100 + [2.3], "GET": [0.5] * 100}
        latencies = {
            "SET": [1_000_000] * 2 + [2_000_000] * 6
                   + [3_000_000] * 10
                   + [10_000_000] * 82 + [4_000_000],
            "GET": [2_000_000] * 100}
        series = per_op_p5_time_series(times, latencies, 3)
        self.assertEqual(series[0]["p5_ms_by_op"],
                         {"SET": 2.0, "GET": 2.0})
        self.assertEqual(series[1]["p5_ms_by_op"],
                         {"SET": None, "GET": None})
        self.assertEqual(series[2]["p5_ms_by_op"],
                         {"SET": 4.0, "GET": None})
        mins = per_op_min_time_series(times, latencies, 3)
        p10s = per_op_p10_time_series(times, latencies, 3)
        for bucket, min_bucket, p10_bucket in zip(
                series, mins, p10s):
            for op, p5 in bucket["p5_ms_by_op"].items():
                if p5 is not None:
                    self.assertLessEqual(
                        min_bucket["min_ms_by_op"][op], p5)
                    self.assertLessEqual(
                        p5, p10_bucket["p10_ms_by_op"][op])

    def test_recorded_no_ops_reads_empty_or_none(self):
        self.assertEqual(
            per_op_p5_time_series({}, {}, 2),
            [{"second": 0, "p5_ms_by_op": {}},
             {"second": 1, "p5_ms_by_op": {}}])
        self.assertEqual(per_op_p5_time_series({}, {}, 0), [])
        self.assertEqual(
            per_op_p5_time_series({"SET": []}, {}, 1),
            [{"second": 0, "p5_ms_by_op": {"SET": None}}])

    def test_unknown_or_misaligned_reads_none(self):
        self.assertIsNone(per_op_p5_time_series(
            None, {"SET": [1_000_000]}, 3))
        self.assertIsNone(per_op_p5_time_series(
            {"SET": [0.1]}, None, 3))
        for latencies in ({}, {"SET": []},
                          {"SET": [1_000_000, 2_000_000]},
                          {"SET": [1_000_000], "GET": [1_000_000]},
                          {"SET": [-1]}, {"BOGUS": [1]}):
            self.assertIsNone(per_op_p5_time_series(
                {"SET": [0.1]}, latencies, 2), latencies)

    def test_extends_past_given_seconds(self):
        series = per_op_p5_time_series(
            {"DEL": [4.1]}, {"DEL": [2_000_000]}, 2)
        self.assertEqual(len(series), 5)
        self.assertEqual(series[0]["p5_ms_by_op"],
                         {"DEL": None})
        self.assertEqual(series[4]["p5_ms_by_op"],
                         {"DEL": 2.0})

class TestPerOpP1TimeSeries(unittest.TestCase):
    def test_known_times_and_latencies(self):
        # SETs in second 0: 2 at 1 ms, 6 at 2 ms, 10 at
        # 3 ms and 82 at 10 ms (nearest-rank min 1.0, p1
        # 1.0, p5 2.0); GETs in second 0: 100 at 2 ms
        # (p1 2.0); a lone 4 ms SET in second 2 (p1 4.0).
        # An op that completed nothing in a second reads
        # None, not 0.0, and each per-op p1 sits between
        # that op's min and p5.
        times = {"SET": [0.1] * 100 + [2.3], "GET": [0.5] * 100}
        latencies = {
            "SET": [1_000_000] * 2 + [2_000_000] * 6
                   + [3_000_000] * 10
                   + [10_000_000] * 82 + [4_000_000],
            "GET": [2_000_000] * 100}
        series = per_op_p1_time_series(times, latencies, 3)
        self.assertEqual(series[0]["p1_ms_by_op"],
                         {"SET": 1.0, "GET": 2.0})
        self.assertEqual(series[1]["p1_ms_by_op"],
                         {"SET": None, "GET": None})
        self.assertEqual(series[2]["p1_ms_by_op"],
                         {"SET": 4.0, "GET": None})
        mins = per_op_min_time_series(times, latencies, 3)
        p5s = per_op_p5_time_series(times, latencies, 3)
        for bucket, min_bucket, p5_bucket in zip(
                series, mins, p5s):
            for op, p1 in bucket["p1_ms_by_op"].items():
                if p1 is not None:
                    self.assertLessEqual(
                        min_bucket["min_ms_by_op"][op], p1)
                    self.assertLessEqual(
                        p1, p5_bucket["p5_ms_by_op"][op])

    def test_recorded_no_ops_reads_empty_or_none(self):
        self.assertEqual(
            per_op_p1_time_series({}, {}, 2),
            [{"second": 0, "p1_ms_by_op": {}},
             {"second": 1, "p1_ms_by_op": {}}])
        self.assertEqual(per_op_p1_time_series({}, {}, 0), [])
        self.assertEqual(
            per_op_p1_time_series({"SET": []}, {}, 1),
            [{"second": 0, "p1_ms_by_op": {"SET": None}}])

    def test_unknown_or_misaligned_reads_none(self):
        self.assertIsNone(per_op_p1_time_series(
            None, {"SET": [1_000_000]}, 3))
        self.assertIsNone(per_op_p1_time_series(
            {"SET": [0.1]}, None, 3))
        for latencies in ({}, {"SET": []},
                          {"SET": [1_000_000, 2_000_000]},
                          {"SET": [1_000_000], "GET": [1_000_000]},
                          {"SET": [-1]}, {"BOGUS": [1]}):
            self.assertIsNone(per_op_p1_time_series(
                {"SET": [0.1]}, latencies, 2), latencies)

    def test_extends_past_given_seconds(self):
        series = per_op_p1_time_series(
            {"DEL": [4.1]}, {"DEL": [2_000_000]}, 2)
        self.assertEqual(len(series), 5)
        self.assertEqual(series[0]["p1_ms_by_op"],
                         {"DEL": None})
        self.assertEqual(series[4]["p1_ms_by_op"],
                         {"DEL": 2.0})



class TestPerOpP99_9TimeSeries(unittest.TestCase):
    def test_known_times_and_latencies(self):
        # SETs in second 0: 1980 at 1 ms, 17 at 10 ms, 2 at
        # 30 ms and one 100 ms outlier (nearest-rank
        # p99 1.0, p99.9 30.0, max 100.0); GETs in
        # second 0: 2000 at 2 ms (p99.9 2.0); a lone 4 ms SET in
        # second 2 (p99.9 4.0). An op that completed
        # nothing in a second reads None, not 0.0, and
        # each per-op p99.9 sits between that op's p99
        # and max.
        times = {"SET": [0.1] * 2000 + [2.3],
                 "GET": [0.5] * 2000}
        latencies = {
            "SET": [1_000_000] * 1980 + [10_000_000] * 17
                   + [30_000_000] * 2 + [100_000_000]
                   + [4_000_000],
            "GET": [2_000_000] * 2000}
        series = per_op_p99_9_time_series(times, latencies, 3)
        self.assertEqual(series[0]["p99_9_ms_by_op"],
                         {"SET": 30.0, "GET": 2.0})
        self.assertEqual(series[1]["p99_9_ms_by_op"],
                         {"SET": None, "GET": None})
        self.assertEqual(series[2]["p99_9_ms_by_op"],
                         {"SET": 4.0, "GET": None})
        p99s = per_op_p99_time_series(times, latencies, 3)
        maxima = per_op_max_time_series(times, latencies, 3)
        for bucket, p99_bucket, max_bucket in zip(
                series, p99s, maxima):
            for op, p99_9 in bucket["p99_9_ms_by_op"].items():
                if p99_9 is not None:
                    self.assertLessEqual(
                        p99_bucket["p99_ms_by_op"][op], p99_9)
                    self.assertLessEqual(
                        p99_9, max_bucket["max_ms_by_op"][op])

    def test_recorded_no_ops_reads_empty_or_none(self):
        self.assertEqual(
            per_op_p99_9_time_series({}, {}, 2),
            [{"second": 0, "p99_9_ms_by_op": {}},
             {"second": 1, "p99_9_ms_by_op": {}}])
        self.assertEqual(per_op_p99_9_time_series({}, {}, 0), [])
        self.assertEqual(
            per_op_p99_9_time_series({"SET": []}, {}, 1),
            [{"second": 0, "p99_9_ms_by_op": {"SET": None}}])

    def test_unknown_or_misaligned_reads_none(self):
        self.assertIsNone(per_op_p99_9_time_series(
            None, {"SET": [1_000_000]}, 3))
        self.assertIsNone(per_op_p99_9_time_series(
            {"SET": [0.1]}, None, 3))
        for latencies in ({}, {"SET": []},
                          {"SET": [1_000_000, 2_000_000]},
                          {"SET": [1_000_000], "GET": [1_000_000]},
                          {"SET": [-1]}, {"BOGUS": [1]}):
            self.assertIsNone(per_op_p99_9_time_series(
                {"SET": [0.1]}, latencies, 2), latencies)

    def test_extends_past_given_seconds(self):
        series = per_op_p99_9_time_series(
            {"DEL": [4.1]}, {"DEL": [2_000_000]}, 2)
        self.assertEqual(len(series), 5)
        self.assertEqual(series[0]["p99_9_ms_by_op"],
                         {"DEL": None})
        self.assertEqual(series[4]["p99_9_ms_by_op"],
                         {"DEL": 2.0})



class TestPerOpP99_99TimeSeries(unittest.TestCase):
    def test_known_times_and_latencies(self):
        # SETs in second 0: 19981 at 1 ms, 16 at 10 ms, 2 at
        # 30 ms and one 100 ms outlier (nearest-rank
        # p99.9 1.0, p99.99 30.0, max 100.0); GETs in
        # second 0: 20000 at 2 ms (p99.99 2.0); a lone 4 ms
        # SET in second 2 (p99.99 4.0). An op that completed
        # nothing in a second reads None, not 0.0, and
        # each per-op p99.99 sits between that op's p99.9
        # and max.
        times = {"SET": [0.1] * 20000 + [2.3],
                 "GET": [0.5] * 20000}
        latencies = {
            "SET": [1_000_000] * 19981 + [10_000_000] * 16
                   + [30_000_000] * 2 + [100_000_000]
                   + [4_000_000],
            "GET": [2_000_000] * 20000}
        series = per_op_p99_99_time_series(times, latencies, 3)
        self.assertEqual(series[0]["p99_99_ms_by_op"],
                         {"SET": 30.0, "GET": 2.0})
        self.assertEqual(series[1]["p99_99_ms_by_op"],
                         {"SET": None, "GET": None})
        self.assertEqual(series[2]["p99_99_ms_by_op"],
                         {"SET": 4.0, "GET": None})
        p99_9s = per_op_p99_9_time_series(times, latencies, 3)
        maxima = per_op_max_time_series(times, latencies, 3)
        for bucket, p99_9_bucket, max_bucket in zip(
                series, p99_9s, maxima):
            for op, p99_99 in bucket["p99_99_ms_by_op"].items():
                if p99_99 is not None:
                    self.assertLessEqual(
                        p99_9_bucket["p99_9_ms_by_op"][op], p99_99)
                    self.assertLessEqual(
                        p99_99, max_bucket["max_ms_by_op"][op])

    def test_recorded_no_ops_reads_empty_or_none(self):
        self.assertEqual(
            per_op_p99_99_time_series({}, {}, 2),
            [{"second": 0, "p99_99_ms_by_op": {}},
             {"second": 1, "p99_99_ms_by_op": {}}])
        self.assertEqual(per_op_p99_99_time_series({}, {}, 0), [])
        self.assertEqual(
            per_op_p99_99_time_series({"SET": []}, {}, 1),
            [{"second": 0, "p99_99_ms_by_op": {"SET": None}}])

    def test_unknown_or_misaligned_reads_none(self):
        self.assertIsNone(per_op_p99_99_time_series(
            None, {"SET": [1_000_000]}, 3))
        self.assertIsNone(per_op_p99_99_time_series(
            {"SET": [0.1]}, None, 3))
        for latencies in ({}, {"SET": []},
                          {"SET": [1_000_000, 2_000_000]},
                          {"SET": [1_000_000], "GET": [1_000_000]},
                          {"SET": [-1]}, {"BOGUS": [1]}):
            self.assertIsNone(per_op_p99_99_time_series(
                {"SET": [0.1]}, latencies, 2), latencies)

    def test_extends_past_given_seconds(self):
        series = per_op_p99_99_time_series(
            {"DEL": [4.1]}, {"DEL": [2_000_000]}, 2)
        self.assertEqual(len(series), 5)
        self.assertEqual(series[0]["p99_99_ms_by_op"],
                         {"DEL": None})
        self.assertEqual(series[4]["p99_99_ms_by_op"],
                         {"DEL": 2.0})

class TestPerOpP99_999TimeSeries(unittest.TestCase):
    def test_known_times_and_latencies(self):
        # SETs in second 0: 99980 at 1 ms, 10 at 10 ms, 9 at
        # 30 ms and one 100 ms outlier (nearest-rank
        # p99.99 10.0, p99.999 30.0, max 100.0); GETs in
        # second 0: 100000 at 2 ms (p99.999 2.0); a lone
        # 4 ms SET in second 2 (p99.999 4.0). An op that
        # completed nothing in a second reads None, not
        # 0.0, and each per-op p99.999 sits between that
        # op's p99.99 and max.
        times = {"SET": [0.1] * 100000 + [2.3],
                 "GET": [0.5] * 100000}
        latencies = {
            "SET": [1_000_000] * 99980 + [10_000_000] * 10
                   + [30_000_000] * 9 + [100_000_000]
                   + [4_000_000],
            "GET": [2_000_000] * 100000}
        series = per_op_p99_999_time_series(times, latencies, 3)
        self.assertEqual(series[0]["p99_999_ms_by_op"],
                         {"SET": 30.0, "GET": 2.0})
        self.assertEqual(series[1]["p99_999_ms_by_op"],
                         {"SET": None, "GET": None})
        self.assertEqual(series[2]["p99_999_ms_by_op"],
                         {"SET": 4.0, "GET": None})
        p99_99s = per_op_p99_99_time_series(times, latencies, 3)
        maxima = per_op_max_time_series(times, latencies, 3)
        for bucket, p99_99_bucket, max_bucket in zip(
                series, p99_99s, maxima):
            for op, p99_999 in bucket["p99_999_ms_by_op"].items():
                if p99_999 is not None:
                    self.assertLessEqual(
                        p99_99_bucket["p99_99_ms_by_op"][op],
                        p99_999)
                    self.assertLessEqual(
                        p99_999, max_bucket["max_ms_by_op"][op])

    def test_recorded_no_ops_reads_empty_or_none(self):
        self.assertEqual(
            per_op_p99_999_time_series({}, {}, 2),
            [{"second": 0, "p99_999_ms_by_op": {}},
             {"second": 1, "p99_999_ms_by_op": {}}])
        self.assertEqual(per_op_p99_999_time_series({}, {}, 0), [])
        self.assertEqual(
            per_op_p99_999_time_series({"SET": []}, {}, 1),
            [{"second": 0, "p99_999_ms_by_op": {"SET": None}}])

    def test_unknown_or_misaligned_reads_none(self):
        self.assertIsNone(per_op_p99_999_time_series(
            None, {"SET": [1_000_000]}, 3))
        self.assertIsNone(per_op_p99_999_time_series(
            {"SET": [0.1]}, None, 3))
        for latencies in ({}, {"SET": []},
                          {"SET": [1_000_000, 2_000_000]},
                          {"SET": [1_000_000], "GET": [1_000_000]},
                          {"SET": [-1]}, {"BOGUS": [1]}):
            self.assertIsNone(per_op_p99_999_time_series(
                {"SET": [0.1]}, latencies, 2), latencies)

    def test_extends_past_given_seconds(self):
        series = per_op_p99_999_time_series(
            {"DEL": [4.1]}, {"DEL": [2_000_000]}, 2)
        self.assertEqual(len(series), 5)
        self.assertEqual(series[0]["p99_999_ms_by_op"],
                         {"DEL": None})
        self.assertEqual(series[4]["p99_999_ms_by_op"],
                         {"DEL": 2.0})



class TestPerOpIqrTimeSeries(unittest.TestCase):
    def test_known_times_and_latencies(self):
        # SETs in second 0: 1..100 ms (p25 25.0, p75 75.0,
        # iqr 50.0, spread 99.0); GETs in second 0: 99 at
        # 10 ms plus one 100 ms outlier (iqr 0.0 despite
        # the 90.0 spread); a lone 4 ms SET in second 2
        # (iqr 0.0). An op that completed nothing in a
        # second reads None, not 0.0, and each per-op iqr
        # is at most that op's spread and equals its
        # p75 minus its p25.
        times = {"SET": [0.1] * 100 + [2.3],
                 "GET": [0.5] * 100}
        latencies = {
            "SET": [i * 1_000_000 for i in range(1, 101)]
                   + [4_000_000],
            "GET": [10_000_000] * 99 + [100_000_000]}
        series = per_op_iqr_time_series(times, latencies, 3)
        self.assertEqual(series[0]["iqr_ms_by_op"],
                         {"SET": 50.0, "GET": 0.0})
        self.assertEqual(series[1]["iqr_ms_by_op"],
                         {"SET": None, "GET": None})
        self.assertEqual(series[2]["iqr_ms_by_op"],
                         {"SET": 0.0, "GET": None})
        p75s = per_op_p75_time_series(times, latencies, 3)
        p25s = per_op_p25_time_series(times, latencies, 3)
        spreads = per_op_spread_time_series(
            times, latencies, 3)
        for bucket, p75_bucket, p25_bucket, spread_bucket \
                in zip(series, p75s, p25s, spreads):
            for op, iqr in bucket["iqr_ms_by_op"].items():
                if iqr is not None:
                    self.assertEqual(
                        iqr,
                        p75_bucket["p75_ms_by_op"][op]
                        - p25_bucket["p25_ms_by_op"][op])
                    self.assertLessEqual(
                        iqr,
                        spread_bucket["spread_ms_by_op"][op])

    def test_recorded_no_ops_reads_empty_or_none(self):
        self.assertEqual(
            per_op_iqr_time_series({}, {}, 2),
            [{"second": 0, "iqr_ms_by_op": {}},
             {"second": 1, "iqr_ms_by_op": {}}])
        self.assertEqual(per_op_iqr_time_series({}, {}, 0), [])
        self.assertEqual(
            per_op_iqr_time_series({"SET": []}, {}, 1),
            [{"second": 0, "iqr_ms_by_op": {"SET": None}}])

    def test_unknown_or_misaligned_reads_none(self):
        self.assertIsNone(per_op_iqr_time_series(
            None, {"SET": [1_000_000]}, 3))
        self.assertIsNone(per_op_iqr_time_series(
            {"SET": [0.1]}, None, 3))
        for latencies in ({}, {"SET": []},
                          {"SET": [1_000_000, 2_000_000]},
                          {"SET": [1_000_000], "GET": [1_000_000]},
                          {"SET": [-1]}, {"BOGUS": [1]}):
            self.assertIsNone(per_op_iqr_time_series(
                {"SET": [0.1]}, latencies, 2), latencies)

    def test_extends_past_given_seconds(self):
        series = per_op_iqr_time_series(
            {"DEL": [4.1]}, {"DEL": [2_000_000]}, 2)
        self.assertEqual(len(series), 5)
        self.assertEqual(series[0]["iqr_ms_by_op"],
                         {"DEL": None})
        self.assertEqual(series[4]["iqr_ms_by_op"],
                         {"DEL": 0.0})


class TestPerOpMadTimeSeries(unittest.TestCase):
    def test_known_times_and_latencies(self):
        # SETs in second 0: 1..100 ms (p50 50.0, mad
        # 25.0, spread 99.0); GETs in second 0: 99 at
        # 10 ms plus one 100 ms outlier (mad 0.0 despite
        # the 90.0 spread); a lone 4 ms SET in second 2
        # (mad 0.0). An op that completed nothing in a
        # second reads None, not 0.0, and each per-op mad
        # is at most that op's spread.
        times = {"SET": [0.1] * 100 + [2.3],
                 "GET": [0.5] * 100}
        latencies = {
            "SET": [i * 1_000_000 for i in range(1, 101)]
                   + [4_000_000],
            "GET": [10_000_000] * 99 + [100_000_000]}
        series = per_op_mad_time_series(times, latencies, 3)
        self.assertEqual(series[0]["mad_ms_by_op"],
                         {"SET": 25.0, "GET": 0.0})
        self.assertEqual(series[1]["mad_ms_by_op"],
                         {"SET": None, "GET": None})
        self.assertEqual(series[2]["mad_ms_by_op"],
                         {"SET": 0.0, "GET": None})
        spreads = per_op_spread_time_series(
            times, latencies, 3)
        for bucket, spread_bucket in zip(series, spreads):
            for op, mad in bucket["mad_ms_by_op"].items():
                if mad is not None:
                    self.assertGreaterEqual(mad, 0.0)
                    self.assertLessEqual(
                        mad,
                        spread_bucket["spread_ms_by_op"][op])

    def test_recorded_no_ops_reads_empty_or_none(self):
        self.assertEqual(
            per_op_mad_time_series({}, {}, 2),
            [{"second": 0, "mad_ms_by_op": {}},
             {"second": 1, "mad_ms_by_op": {}}])
        self.assertEqual(per_op_mad_time_series({}, {}, 0), [])
        self.assertEqual(
            per_op_mad_time_series({"SET": []}, {}, 1),
            [{"second": 0, "mad_ms_by_op": {"SET": None}}])

    def test_unknown_or_misaligned_reads_none(self):
        self.assertIsNone(per_op_mad_time_series(
            None, {"SET": [1_000_000]}, 3))
        self.assertIsNone(per_op_mad_time_series(
            {"SET": [0.1]}, None, 3))
        for latencies in ({}, {"SET": []},
                          {"SET": [1_000_000, 2_000_000]},
                          {"SET": [1_000_000], "GET": [1_000_000]},
                          {"SET": [-1]}, {"BOGUS": [1]}):
            self.assertIsNone(per_op_mad_time_series(
                {"SET": [0.1]}, latencies, 2), latencies)

    def test_extends_past_given_seconds(self):
        series = per_op_mad_time_series(
            {"DEL": [4.1]}, {"DEL": [2_000_000]}, 2)
        self.assertEqual(len(series), 5)
        self.assertEqual(series[0]["mad_ms_by_op"],
                         {"DEL": None})
        self.assertEqual(series[4]["mad_ms_by_op"],
                         {"DEL": 0.0})


class TestPerOpGeomeanTimeSeries(unittest.TestCase):
    def test_known_times_and_latencies(self):
        # SETs in second 0: 1 ms and 4 ms (geomean 2.0,
        # apart from the 2.5 mean); GETs in second 0:
        # 2 ms and 8 ms (geomean 4.0); a lone 4 ms SET
        # in second 2 (geomean 4.0). An op that completed
        # nothing in a second reads None, not 0.0, and
        # each per-op geomean sits between that op's min
        # and mean.
        times = {"SET": [0.1, 0.2, 2.3], "GET": [0.5, 0.6]}
        latencies = {"SET": [1_000_000, 4_000_000, 4_000_000],
                     "GET": [2_000_000, 8_000_000]}
        series = per_op_geomean_time_series(
            times, latencies, 3)
        self.assertEqual(series[0]["geomean_ms_by_op"],
                         {"SET": 2.0, "GET": 4.0})
        self.assertEqual(series[1]["geomean_ms_by_op"],
                         {"SET": None, "GET": None})
        self.assertEqual(series[2]["geomean_ms_by_op"],
                         {"SET": 4.0, "GET": None})
        means = per_op_mean_time_series(times, latencies, 3)
        mins = per_op_min_time_series(times, latencies, 3)
        for bucket, mean_bucket, min_bucket in zip(
                series, means, mins):
            for op, geomean in \
                    bucket["geomean_ms_by_op"].items():
                if geomean is not None:
                    self.assertGreaterEqual(
                        geomean,
                        min_bucket["min_ms_by_op"][op])
                    self.assertLessEqual(
                        geomean,
                        mean_bucket["mean_ms_by_op"][op])
        # A zero sample makes that op's product (and so
        # geomean) exactly 0.0.
        zero = per_op_geomean_time_series(
            {"SET": [0.1, 0.2]}, {"SET": [0, 4_000_000]}, 1)
        self.assertEqual(zero[0]["geomean_ms_by_op"],
                         {"SET": 0.0})

    def test_recorded_no_ops_reads_empty_or_none(self):
        self.assertEqual(
            per_op_geomean_time_series({}, {}, 2),
            [{"second": 0, "geomean_ms_by_op": {}},
             {"second": 1, "geomean_ms_by_op": {}}])
        self.assertEqual(
            per_op_geomean_time_series({}, {}, 0), [])
        self.assertEqual(
            per_op_geomean_time_series({"SET": []}, {}, 1),
            [{"second": 0,
              "geomean_ms_by_op": {"SET": None}}])

    def test_unknown_or_misaligned_reads_none(self):
        self.assertIsNone(per_op_geomean_time_series(
            None, {"SET": [1_000_000]}, 3))
        self.assertIsNone(per_op_geomean_time_series(
            {"SET": [0.1]}, None, 3))
        for latencies in ({}, {"SET": []},
                          {"SET": [1_000_000, 2_000_000]},
                          {"SET": [1_000_000],
                           "GET": [1_000_000]},
                          {"SET": [-1]}, {"BOGUS": [1]}):
            self.assertIsNone(per_op_geomean_time_series(
                {"SET": [0.1]}, latencies, 2), latencies)

    def test_extends_past_given_seconds(self):
        series = per_op_geomean_time_series(
            {"DEL": [4.1]}, {"DEL": [2_000_000]}, 2)
        self.assertEqual(len(series), 5)
        self.assertEqual(series[0]["geomean_ms_by_op"],
                         {"DEL": None})
        self.assertEqual(series[4]["geomean_ms_by_op"],
                         {"DEL": 2.0})


class TestPerOpHarmonicTimeSeries(unittest.TestCase):
    def test_known_times_and_latencies(self):
        # SETs in second 0: 1 ms and 4 ms (harmonic 1.6,
        # below the 2.0 geomean and 2.5 mean); GETs in
        # second 0: 2 ms and 8 ms (harmonic 3.2); a lone
        # 4 ms SET in second 2 (harmonic 4.0). An op that
        # completed nothing in a second reads None, not
        # 0.0, and each per-op harmonic mean sits between
        # that op's min and geomean.
        times = {"SET": [0.1, 0.2, 2.3], "GET": [0.5, 0.6]}
        latencies = {"SET": [1_000_000, 4_000_000, 4_000_000],
                     "GET": [2_000_000, 8_000_000]}
        series = per_op_harmonic_time_series(
            times, latencies, 3)
        self.assertEqual(series[0]["harmonic_ms_by_op"],
                         {"SET": 1.6, "GET": 3.2})
        self.assertEqual(series[1]["harmonic_ms_by_op"],
                         {"SET": None, "GET": None})
        self.assertEqual(series[2]["harmonic_ms_by_op"],
                         {"SET": 4.0, "GET": None})
        geomeans = per_op_geomean_time_series(
            times, latencies, 3)
        mins = per_op_min_time_series(times, latencies, 3)
        for bucket, geomean_bucket, min_bucket in zip(
                series, geomeans, mins):
            for op, harmonic in \
                    bucket["harmonic_ms_by_op"].items():
                if harmonic is not None:
                    self.assertGreaterEqual(
                        harmonic,
                        min_bucket["min_ms_by_op"][op])
                    self.assertLessEqual(
                        harmonic,
                        geomean_bucket["geomean_ms_by_op"][op]
                        + 1e-9)
        # A zero sample makes a reciprocal infinite, so
        # that op's harmonic mean is exactly 0.0.
        zero = per_op_harmonic_time_series(
            {"SET": [0.1, 0.2]}, {"SET": [0, 4_000_000]}, 1)
        self.assertEqual(zero[0]["harmonic_ms_by_op"],
                         {"SET": 0.0})

    def test_recorded_no_ops_reads_empty_or_none(self):
        self.assertEqual(
            per_op_harmonic_time_series({}, {}, 2),
            [{"second": 0, "harmonic_ms_by_op": {}},
             {"second": 1, "harmonic_ms_by_op": {}}])
        self.assertEqual(
            per_op_harmonic_time_series({}, {}, 0), [])
        self.assertEqual(
            per_op_harmonic_time_series({"SET": []}, {}, 1),
            [{"second": 0,
              "harmonic_ms_by_op": {"SET": None}}])

    def test_unknown_or_misaligned_reads_none(self):
        self.assertIsNone(per_op_harmonic_time_series(
            None, {"SET": [1_000_000]}, 3))
        self.assertIsNone(per_op_harmonic_time_series(
            {"SET": [0.1]}, None, 3))
        for latencies in ({}, {"SET": []},
                          {"SET": [1_000_000, 2_000_000]},
                          {"SET": [1_000_000],
                           "GET": [1_000_000]},
                          {"SET": [-1]}, {"BOGUS": [1]}):
            self.assertIsNone(per_op_harmonic_time_series(
                {"SET": [0.1]}, latencies, 2), latencies)

    def test_extends_past_given_seconds(self):
        series = per_op_harmonic_time_series(
            {"DEL": [4.1]}, {"DEL": [2_000_000]}, 2)
        self.assertEqual(len(series), 5)
        self.assertEqual(series[0]["harmonic_ms_by_op"],
                         {"DEL": None})
        self.assertEqual(series[4]["harmonic_ms_by_op"],
                         {"DEL": 2.0})



class TestPerOpRmsTimeSeries(unittest.TestCase):
    def test_known_times_and_latencies(self):
        # SETs in second 0: 1 ms and 4 ms (rms sqrt(8.5),
        # above the 2.5 mean); GETs in second 0: 2 ms and
        # 8 ms (rms sqrt(34)); a lone 4 ms SET in second 2
        # (rms 4.0). An op that completed nothing in a
        # second reads None, not 0.0, and each per-op rms
        # sits between that op's mean and max.
        times = {"SET": [0.1, 0.2, 2.3], "GET": [0.5, 0.6]}
        latencies = {"SET": [1_000_000, 4_000_000, 4_000_000],
                     "GET": [2_000_000, 8_000_000]}
        series = per_op_rms_time_series(times, latencies, 3)
        self.assertEqual(series[0]["rms_ms_by_op"],
                         {"SET": 8.5 ** 0.5, "GET": 34.0 ** 0.5})
        self.assertEqual(series[1]["rms_ms_by_op"],
                         {"SET": None, "GET": None})
        self.assertEqual(series[2]["rms_ms_by_op"],
                         {"SET": 4.0, "GET": None})
        means = per_op_mean_time_series(times, latencies, 3)
        maxima = per_op_max_time_series(times, latencies, 3)
        for bucket, mean_bucket, max_bucket in zip(
                series, means, maxima):
            for op, rms in bucket["rms_ms_by_op"].items():
                if rms is not None:
                    self.assertGreaterEqual(
                        rms + 1e-9,
                        mean_bucket["mean_ms_by_op"][op])
                    self.assertLessEqual(
                        rms, max_bucket["max_ms_by_op"][op])
        # A zero sample contributes nothing to the sum of
        # squares, so [0, 4 ms] reads sqrt(8), not 0.0.
        zero = per_op_rms_time_series(
            {"SET": [0.1, 0.2]}, {"SET": [0, 4_000_000]}, 1)
        self.assertEqual(zero[0]["rms_ms_by_op"],
                         {"SET": 8.0 ** 0.5})

    def test_recorded_no_ops_reads_empty_or_none(self):
        self.assertEqual(
            per_op_rms_time_series({}, {}, 2),
            [{"second": 0, "rms_ms_by_op": {}},
             {"second": 1, "rms_ms_by_op": {}}])
        self.assertEqual(per_op_rms_time_series({}, {}, 0), [])
        self.assertEqual(
            per_op_rms_time_series({"SET": []}, {}, 1),
            [{"second": 0, "rms_ms_by_op": {"SET": None}}])

    def test_unknown_or_misaligned_reads_none(self):
        self.assertIsNone(per_op_rms_time_series(
            None, {"SET": [1_000_000]}, 3))
        self.assertIsNone(per_op_rms_time_series(
            {"SET": [0.1]}, None, 3))
        for latencies in ({}, {"SET": []},
                          {"SET": [1_000_000, 2_000_000]},
                          {"SET": [1_000_000],
                           "GET": [1_000_000]},
                          {"SET": [-1]}, {"BOGUS": [1]}):
            self.assertIsNone(per_op_rms_time_series(
                {"SET": [0.1]}, latencies, 2), latencies)

    def test_extends_past_given_seconds(self):
        series = per_op_rms_time_series(
            {"DEL": [4.1]}, {"DEL": [2_000_000]}, 2)
        self.assertEqual(len(series), 5)
        self.assertEqual(series[0]["rms_ms_by_op"],
                         {"DEL": None})
        self.assertEqual(series[4]["rms_ms_by_op"],
                         {"DEL": 2.0})


class TestPerOpTrimeanTimeSeries(unittest.TestCase):
    def test_known_times_and_latencies(self):
        # SETs in second 0: 1, 2, 3 ms and a 100 ms
        # outlier (quartiles 1, 2, 3, trimean 2.0, far
        # below the 26.5 mean); GETs in second 0: 2, 4, 6,
        # 8 ms (quartiles 2, 4, 6, trimean 4.0); a lone
        # 4 ms SET in second 2 (trimean 4.0). An op that
        # completed nothing in a second reads None, not
        # 0.0, and each per-op trimean sits between that
        # op's p25 and p75.
        times = {"SET": [0.1, 0.2, 0.3, 0.4, 2.3],
                 "GET": [0.5, 0.6, 0.7, 0.8]}
        latencies = {
            "SET": [1_000_000, 2_000_000, 3_000_000,
                    100_000_000, 4_000_000],
            "GET": [2_000_000, 4_000_000, 6_000_000,
                    8_000_000]}
        series = per_op_trimean_time_series(
            times, latencies, 3)
        self.assertEqual(series[0]["trimean_ms_by_op"],
                         {"SET": 2.0, "GET": 4.0})
        self.assertEqual(series[1]["trimean_ms_by_op"],
                         {"SET": None, "GET": None})
        self.assertEqual(series[2]["trimean_ms_by_op"],
                         {"SET": 4.0, "GET": None})
        p25s = per_op_p25_time_series(times, latencies, 3)
        p75s = per_op_p75_time_series(times, latencies, 3)
        for bucket, p25_bucket, p75_bucket in zip(
                series, p25s, p75s):
            for op, value in \
                    bucket["trimean_ms_by_op"].items():
                if value is not None:
                    self.assertGreaterEqual(
                        value,
                        p25_bucket["p25_ms_by_op"][op])
                    self.assertLessEqual(
                        value,
                        p75_bucket["p75_ms_by_op"][op])
        # A zero sample is a real quartile sample:
        # [0, 4 ms] has quartiles 0, 0, 4, trimean 1.0.
        zero = per_op_trimean_time_series(
            {"SET": [0.1, 0.2]}, {"SET": [0, 4_000_000]}, 1)
        self.assertEqual(zero[0]["trimean_ms_by_op"],
                         {"SET": 1.0})

    def test_recorded_no_ops_reads_empty_or_none(self):
        self.assertEqual(
            per_op_trimean_time_series({}, {}, 2),
            [{"second": 0, "trimean_ms_by_op": {}},
             {"second": 1, "trimean_ms_by_op": {}}])
        self.assertEqual(
            per_op_trimean_time_series({}, {}, 0), [])
        self.assertEqual(
            per_op_trimean_time_series({"SET": []}, {}, 1),
            [{"second": 0,
              "trimean_ms_by_op": {"SET": None}}])

    def test_unknown_or_misaligned_reads_none(self):
        self.assertIsNone(per_op_trimean_time_series(
            None, {"SET": [1_000_000]}, 3))
        self.assertIsNone(per_op_trimean_time_series(
            {"SET": [0.1]}, None, 3))
        for latencies in ({}, {"SET": []},
                          {"SET": [1_000_000, 2_000_000]},
                          {"SET": [1_000_000],
                           "GET": [1_000_000]},
                          {"SET": [-1]}, {"BOGUS": [1]}):
            self.assertIsNone(per_op_trimean_time_series(
                {"SET": [0.1]}, latencies, 2), latencies)

    def test_extends_past_given_seconds(self):
        series = per_op_trimean_time_series(
            {"DEL": [4.1]}, {"DEL": [2_000_000]}, 2)
        self.assertEqual(len(series), 5)
        self.assertEqual(series[0]["trimean_ms_by_op"],
                         {"DEL": None})
        self.assertEqual(series[4]["trimean_ms_by_op"],
                         {"DEL": 2.0})


class TestPerOpMidhingeTimeSeries(unittest.TestCase):
    def test_known_times_and_latencies(self):
        # SETs in second 0: 1, 2, 3 ms and a 100 ms
        # outlier (quartiles 1 and 3, midhinge 2.0, far
        # below the 26.5 mean); GETs in second 0: 2, 4, 6,
        # 8 ms (quartiles 2 and 6, midhinge 4.0); a lone
        # 4 ms SET in second 2 (midhinge 4.0). An op that
        # completed nothing in a second reads None, not
        # 0.0, and each per-op midhinge sits between that
        # op's p25 and p75.
        times = {"SET": [0.1, 0.2, 0.3, 0.4, 2.3],
                 "GET": [0.5, 0.6, 0.7, 0.8]}
        latencies = {
            "SET": [1_000_000, 2_000_000, 3_000_000,
                    100_000_000, 4_000_000],
            "GET": [2_000_000, 4_000_000, 6_000_000,
                    8_000_000]}
        series = per_op_midhinge_time_series(
            times, latencies, 3)
        self.assertEqual(series[0]["midhinge_ms_by_op"],
                         {"SET": 2.0, "GET": 4.0})
        self.assertEqual(series[1]["midhinge_ms_by_op"],
                         {"SET": None, "GET": None})
        self.assertEqual(series[2]["midhinge_ms_by_op"],
                         {"SET": 4.0, "GET": None})
        p25s = per_op_p25_time_series(times, latencies, 3)
        p75s = per_op_p75_time_series(times, latencies, 3)
        for bucket, p25_bucket, p75_bucket in zip(
                series, p25s, p75s):
            for op, value in \
                    bucket["midhinge_ms_by_op"].items():
                if value is not None:
                    self.assertGreaterEqual(
                        value,
                        p25_bucket["p25_ms_by_op"][op])
                    self.assertLessEqual(
                        value,
                        p75_bucket["p75_ms_by_op"][op])
        # A zero sample is a real quartile sample:
        # [0, 4 ms] has quartiles 0 and 4, midhinge 2.0.
        zero = per_op_midhinge_time_series(
            {"SET": [0.1, 0.2]}, {"SET": [0, 4_000_000]}, 1)
        self.assertEqual(zero[0]["midhinge_ms_by_op"],
                         {"SET": 2.0})

    def test_recorded_no_ops_reads_empty_or_none(self):
        self.assertEqual(
            per_op_midhinge_time_series({}, {}, 2),
            [{"second": 0, "midhinge_ms_by_op": {}},
             {"second": 1, "midhinge_ms_by_op": {}}])
        self.assertEqual(
            per_op_midhinge_time_series({}, {}, 0), [])
        self.assertEqual(
            per_op_midhinge_time_series({"SET": []}, {}, 1),
            [{"second": 0,
              "midhinge_ms_by_op": {"SET": None}}])

    def test_unknown_or_misaligned_reads_none(self):
        self.assertIsNone(per_op_midhinge_time_series(
            None, {"SET": [1_000_000]}, 3))
        self.assertIsNone(per_op_midhinge_time_series(
            {"SET": [0.1]}, None, 3))
        for latencies in ({}, {"SET": []},
                          {"SET": [1_000_000, 2_000_000]},
                          {"SET": [1_000_000],
                           "GET": [1_000_000]},
                          {"SET": [-1]}, {"BOGUS": [1]}):
            self.assertIsNone(per_op_midhinge_time_series(
                {"SET": [0.1]}, latencies, 2), latencies)

    def test_extends_past_given_seconds(self):
        series = per_op_midhinge_time_series(
            {"DEL": [4.1]}, {"DEL": [2_000_000]}, 2)
        self.assertEqual(len(series), 5)
        self.assertEqual(series[0]["midhinge_ms_by_op"],
                         {"DEL": None})
        self.assertEqual(series[4]["midhinge_ms_by_op"],
                         {"DEL": 2.0})



class TestPerOpMidrangeTimeSeries(unittest.TestCase):
    def test_known_times_and_latencies(self):
        # SETs in second 0: 1, 2, 3 ms and a 100 ms
        # outlier (midrange (1 + 100) / 2 = 50.5, far
        # above the 2.0 midhinge); GETs in second 0: 2,
        # 4, 6, 8 ms (midrange 5.0); a lone 4 ms SET in
        # second 2 (midrange 4.0). An op that completed
        # nothing in a second reads None, not 0.0, and
        # each per-op midrange sits between that op's
        # min and max.
        times = {"SET": [0.1, 0.2, 0.3, 0.4, 2.3],
                 "GET": [0.5, 0.6, 0.7, 0.8]}
        latencies = {
            "SET": [1_000_000, 2_000_000, 3_000_000,
                    100_000_000, 4_000_000],
            "GET": [2_000_000, 4_000_000, 6_000_000,
                    8_000_000]}
        series = per_op_midrange_time_series(
            times, latencies, 3)
        self.assertEqual(series[0]["midrange_ms_by_op"],
                         {"SET": 50.5, "GET": 5.0})
        self.assertEqual(series[1]["midrange_ms_by_op"],
                         {"SET": None, "GET": None})
        self.assertEqual(series[2]["midrange_ms_by_op"],
                         {"SET": 4.0, "GET": None})
        mins = per_op_min_time_series(times, latencies, 3)
        maxs = per_op_max_time_series(times, latencies, 3)
        for bucket, min_bucket, max_bucket in zip(
                series, mins, maxs):
            for op, value in \
                    bucket["midrange_ms_by_op"].items():
                if value is not None:
                    self.assertGreaterEqual(
                        value,
                        min_bucket["min_ms_by_op"][op])
                    self.assertLessEqual(
                        value,
                        max_bucket["max_ms_by_op"][op])
        # A zero sample is a real extreme sample:
        # [0, 4 ms] has midrange 2.0.
        zero = per_op_midrange_time_series(
            {"SET": [0.1, 0.2]}, {"SET": [0, 4_000_000]}, 1)
        self.assertEqual(zero[0]["midrange_ms_by_op"],
                         {"SET": 2.0})

    def test_recorded_no_ops_reads_empty_or_none(self):
        self.assertEqual(
            per_op_midrange_time_series({}, {}, 2),
            [{"second": 0, "midrange_ms_by_op": {}},
             {"second": 1, "midrange_ms_by_op": {}}])
        self.assertEqual(
            per_op_midrange_time_series({}, {}, 0), [])
        self.assertEqual(
            per_op_midrange_time_series({"SET": []}, {}, 1),
            [{"second": 0,
              "midrange_ms_by_op": {"SET": None}}])

    def test_unknown_or_misaligned_reads_none(self):
        self.assertIsNone(per_op_midrange_time_series(
            None, {"SET": [1_000_000]}, 3))
        self.assertIsNone(per_op_midrange_time_series(
            {"SET": [0.1]}, None, 3))
        for latencies in ({}, {"SET": []},
                          {"SET": [1_000_000, 2_000_000]},
                          {"SET": [1_000_000],
                           "GET": [1_000_000]},
                          {"SET": [-1]}, {"BOGUS": [1]}):
            self.assertIsNone(per_op_midrange_time_series(
                {"SET": [0.1]}, latencies, 2), latencies)

    def test_extends_past_given_seconds(self):
        series = per_op_midrange_time_series(
            {"DEL": [4.1]}, {"DEL": [2_000_000]}, 2)
        self.assertEqual(len(series), 5)
        self.assertEqual(series[0]["midrange_ms_by_op"],
                         {"DEL": None})
        self.assertEqual(series[4]["midrange_ms_by_op"],
                         {"DEL": 2.0})

class TestErrorTimeSeries(unittest.TestCase):
    def test_known_times(self):
        # Two errors in second 0, one in second 2: second 1 reads
        # a real 0, and the counts line up with a 3-second series.
        self.assertEqual(error_time_series([0.2, 0.9, 2.3], 3),
                         [2, 0, 1])

    def test_recorded_no_errors_reads_zero(self):
        self.assertEqual(error_time_series([], 3), [0, 0, 0])
        self.assertEqual(error_time_series([], 0), [])

    def test_unknown_reads_none_not_zero(self):
        # None = built before error times were kept: unknown.
        self.assertIsNone(error_time_series(None, 3))

    def test_extends_past_successful_seconds(self):
        # An error after the last successful op keeps its second.
        self.assertEqual(error_time_series([4.1], 2), [0, 0, 0, 0, 1])
        self.assertEqual(error_time_series([0.1], 0), [1])

    def test_unusable_reads_none(self):
        for bad in ("soon", 3, [0.1, "x"], [float("nan")],
                    [float("inf")], [True], [None]):
            self.assertIsNone(error_time_series(bad, 2), bad)


class TestPerOpErrorTimeSeries(unittest.TestCase):
    def test_known_times(self):
        # SETs fail in seconds 0 and 1, a GET in second 1: every
        # op carries a count in every bucket (a real 0 where it
        # failed nothing), and the per-op counts sum to the total
        # per-second errors.
        series = per_op_error_time_series(
            {"SET": [0.2, 1.1], "GET": [1.8]}, 3)
        self.assertEqual(
            [b["errors_by_op"] for b in series],
            [{"SET": 1, "GET": 0}, {"SET": 1, "GET": 1},
             {"SET": 0, "GET": 0}])
        self.assertEqual(
            [sum(b["errors_by_op"].values()) for b in series],
            error_time_series([0.2, 1.1, 1.8], 3))

    def test_recorded_no_errors_reads_empty_map(self):
        self.assertEqual(
            per_op_error_time_series({}, 2),
            [{"second": 0, "errors_by_op": {}},
             {"second": 1, "errors_by_op": {}}])
        self.assertEqual(per_op_error_time_series({}, 0), [])
        # An op recorded with no failures reads a real 0.
        self.assertEqual(
            per_op_error_time_series({"SET": []}, 1),
            [{"second": 0, "errors_by_op": {"SET": 0}}])

    def test_unknown_reads_none_not_zero(self):
        # None = built before error times were kept by op.
        self.assertIsNone(per_op_error_time_series(None, 3))

    def test_extends_past_successful_seconds(self):
        series = per_op_error_time_series({"DEL": [4.1]}, 2)
        self.assertEqual(len(series), 5)
        self.assertEqual(series[4]["errors_by_op"], {"DEL": 1})
        self.assertEqual(
            per_op_error_time_series({"DEL": [0.1]}, 0),
            [{"second": 0, "errors_by_op": {"DEL": 1}}])

    def test_unusable_reads_none(self):
        for bad in ("soon", 3, [0.1], {"SET": "soon"},
                    {"SET": [0.1, "x"]}, {"SET": [float("nan")]},
                    {"SET": [True]}, {"BOGUS": [0.1]},
                    {1: [0.1]}):
            self.assertIsNone(per_op_error_time_series(bad, 2), bad)


class TestPerClientErrorTimeSeries(unittest.TestCase):
    def test_known_times(self):
        # Client 0 fails in seconds 0 and 1, client 1 in second
        # 1: every client carries a count in every bucket (a
        # real 0 where it failed nothing, keys as strings for
        # JSON), and the per-client counts sum to the total
        # per-second errors.
        series = per_client_error_time_series(
            {0: [0.2, 1.1], 1: [1.8]}, 3)
        self.assertEqual(
            [b["errors_by_client"] for b in series],
            [{"0": 1, "1": 0}, {"0": 1, "1": 1},
             {"0": 0, "1": 0}])
        self.assertEqual(
            [sum(b["errors_by_client"].values()) for b in series],
            error_time_series([0.2, 1.1, 1.8], 3))

    def test_recorded_no_errors_reads_empty_or_zero(self):
        self.assertEqual(
            per_client_error_time_series({}, 2),
            [{"second": 0, "errors_by_client": {}},
             {"second": 1, "errors_by_client": {}}])
        self.assertEqual(per_client_error_time_series({}, 0), [])
        # A client recorded with no failures reads a real 0.
        self.assertEqual(
            per_client_error_time_series({0: [], 1: []}, 1),
            [{"second": 0, "errors_by_client": {"0": 0, "1": 0}}])

    def test_unknown_reads_none_not_zero(self):
        # None = built before error times were kept by client.
        self.assertIsNone(per_client_error_time_series(None, 3))

    def test_extends_past_successful_seconds(self):
        series = per_client_error_time_series({1: [4.1]}, 2)
        self.assertEqual(len(series), 5)
        self.assertEqual(series[4]["errors_by_client"], {"1": 1})
        self.assertEqual(
            per_client_error_time_series({0: [0.1]}, 0),
            [{"second": 0, "errors_by_client": {"0": 1}}])

    def test_unusable_reads_none(self):
        for bad in ("soon", 3, [0.1], {0: "soon"},
                    {0: [0.1, "x"]}, {0: [float("nan")]},
                    {0: [True]}, {-1: [0.1]}, {"0": [0.1]},
                    {True: [0.1]}):
            self.assertIsNone(
                per_client_error_time_series(bad, 2), bad)


class TestPerClientTimeSeries(unittest.TestCase):
    def test_known_times(self):
        # Client 0 completes in seconds 0 and 2, client 1 in
        # second 0 only: every client carries a count in every
        # bucket (a real 0 where it completed nothing — the
        # stall second 1 for both, keys as strings for JSON),
        # and the per-client counts sum to the overall
        # per-second ops.
        series = per_client_time_series(
            {0: [0.2, 2.3], 1: [0.9]}, 3)
        self.assertEqual(
            [b["ops_by_client"] for b in series],
            [{"0": 1, "1": 1}, {"0": 0, "1": 0},
             {"0": 1, "1": 0}])
        self.assertEqual(
            [sum(b["ops_by_client"].values()) for b in series],
            [b["ops"] for b in time_series(
                [1, 1, 1], [0.2, 0.9, 2.3])])

    def test_recorded_no_ops_reads_empty_or_zero(self):
        self.assertEqual(
            per_client_time_series({}, 2),
            [{"second": 0, "ops_by_client": {}},
             {"second": 1, "ops_by_client": {}}])
        self.assertEqual(per_client_time_series({}, 0), [])
        # A client recorded with no completions (every attempt
        # failed) reads a real 0.
        self.assertEqual(
            per_client_time_series({0: [], 1: []}, 1),
            [{"second": 0, "ops_by_client": {"0": 0, "1": 0}}])

    def test_unknown_reads_none_not_zero(self):
        # None = built before completion times were kept by
        # client.
        self.assertIsNone(per_client_time_series(None, 3))

    def test_extends_past_given_seconds(self):
        series = per_client_time_series({1: [4.1]}, 2)
        self.assertEqual(len(series), 5)
        self.assertEqual(series[4]["ops_by_client"], {"1": 1})
        self.assertEqual(
            per_client_time_series({0: [0.1]}, 0),
            [{"second": 0, "ops_by_client": {"0": 1}}])

    def test_unusable_reads_none(self):
        for bad in ("soon", 3, [0.1], {0: "soon"},
                    {0: [0.1, "x"]}, {0: [float("nan")]},
                    {0: [True]}, {-1: [0.1]}, {"0": [0.1]},
                    {True: [0.1]}):
            self.assertIsNone(
                per_client_time_series(bad, 2), bad)


class TestPerClientMeanTimeSeries(unittest.TestCase):
    def test_known_times_and_latencies(self):
        # Client 0: 1 ms and 3 ms in second 0 (mean 2.0), 4 ms
        # in second 2; client 1 only in second 0. A client that
        # completed nothing in a second reads None, not 0.0
        # (keys as strings for JSON), and weighting each mean
        # by its op count reproduces the overall per-second
        # mean.
        series = per_client_mean_time_series(
            {0: [0.2, 0.9, 2.3], 1: [0.5]},
            {0: [1_000_000, 3_000_000, 4_000_000],
             1: [2_000_000]}, 3)
        self.assertEqual(
            [b["mean_ms_by_client"] for b in series],
            [{"0": 2.0, "1": 2.0},
             {"0": None, "1": None},
             {"0": 4.0, "1": None}])
        counts = per_client_time_series(
            {0: [0.2, 0.9, 2.3], 1: [0.5]}, 3)
        overall = time_series(
            [1_000_000, 2_000_000, 3_000_000, 4_000_000],
            [0.2, 0.5, 0.9, 2.3])
        for bucket, count_bucket, overall_bucket in zip(
                series, counts, overall):
            if overall_bucket["ops"]:
                weighted = sum(
                    bucket["mean_ms_by_client"][c]
                    * count_bucket["ops_by_client"][c]
                    for c in count_bucket["ops_by_client"]
                    if count_bucket["ops_by_client"][c])
                self.assertAlmostEqual(
                    weighted / overall_bucket["ops"],
                    overall_bucket["mean_ms"])

    def test_recorded_no_ops_reads_empty_or_none(self):
        self.assertEqual(
            per_client_mean_time_series({}, {}, 2),
            [{"second": 0, "mean_ms_by_client": {}},
             {"second": 1, "mean_ms_by_client": {}}])
        self.assertEqual(per_client_mean_time_series({}, {}, 0),
                         [])
        # A client recorded with no completions (every attempt
        # failed) has no mean, with or without an empty
        # latencies list.
        self.assertEqual(
            per_client_mean_time_series({0: []}, {}, 1),
            [{"second": 0, "mean_ms_by_client": {"0": None}}])
        self.assertEqual(
            per_client_mean_time_series({0: []}, {0: []}, 1),
            [{"second": 0, "mean_ms_by_client": {"0": None}}])

    def test_unknown_or_misaligned_reads_none(self):
        # None = built before completion times were kept by
        # client.
        self.assertIsNone(per_client_mean_time_series(
            None, {0: [1_000_000]}, 3))
        self.assertIsNone(per_client_mean_time_series(
            {0: [0.1]}, None, 3))
        # Latencies that do not line up with the times: missing,
        # short, long, or samples for a client with no times.
        for latencies in ({}, {0: []},
                          {0: [1_000_000, 2_000_000]},
                          {0: [1_000_000], 1: [1_000_000]}):
            self.assertIsNone(per_client_mean_time_series(
                {0: [0.1]}, latencies, 2), latencies)

    def test_extends_past_given_seconds(self):
        series = per_client_mean_time_series(
            {1: [4.1]}, {1: [2_000_000]}, 2)
        self.assertEqual(len(series), 5)
        self.assertEqual(series[0]["mean_ms_by_client"],
                         {"1": None})
        self.assertEqual(series[4]["mean_ms_by_client"],
                         {"1": 2.0})

    def test_unusable_reads_none(self):
        for times, latencies in (
                ("soon", {}), ({0: "soon"}, {0: [1]}),
                ({0: [0.1, "x"]}, {0: [1, 2]}),
                ({0: [float("nan")]}, {0: [1]}),
                ({0: [True]}, {0: [1]}),
                ({-1: [0.1]}, {-1: [1]}),
                ({"0": [0.1]}, {"0": [1]}),
                ({True: [0.1]}, {True: [1]}),
                ({0: [0.1]}, {0: ["x"]}),
                ({0: [0.1]}, {0: [float("inf")]}),
                ({0: [0.1]}, {0: [-1]}),
                ({0: [0.1]}, {0: [True]}),
                ({0: [0.1]}, {-1: [1]})):
            self.assertIsNone(
                per_client_mean_time_series(times, latencies, 2),
                (times, latencies))


class TestPerClientMaxTimeSeries(unittest.TestCase):
    def test_known_times_and_latencies(self):
        # Client 0: 1 ms and 5 ms in second 0 (max 5.0, not
        # its 3.0 mean), 4 ms in second 2; client 1 only in
        # second 0. A client that completed nothing in a
        # second reads None, not 0.0 (keys as strings for
        # JSON), and the largest per-client max reproduces
        # the overall per-second max.
        series = per_client_max_time_series(
            {0: [0.2, 0.9, 2.3], 1: [0.5]},
            {0: [1_000_000, 5_000_000, 4_000_000],
             1: [2_000_000]}, 3)
        self.assertEqual(
            [b["max_ms_by_client"] for b in series],
            [{"0": 5.0, "1": 2.0},
             {"0": None, "1": None},
             {"0": 4.0, "1": None}])
        overall = time_series(
            [1_000_000, 2_000_000, 5_000_000, 4_000_000],
            [0.2, 0.5, 0.9, 2.3])
        for bucket, overall_bucket in zip(series, overall):
            if overall_bucket["ops"]:
                self.assertAlmostEqual(
                    max(v for v in
                        bucket["max_ms_by_client"].values()
                        if v is not None),
                    overall_bucket["max_ms"])

    def test_recorded_no_ops_reads_empty_or_none(self):
        self.assertEqual(
            per_client_max_time_series({}, {}, 2),
            [{"second": 0, "max_ms_by_client": {}},
             {"second": 1, "max_ms_by_client": {}}])
        self.assertEqual(per_client_max_time_series({}, {}, 0),
                         [])
        # A client recorded with no completions (every attempt
        # failed) has no max, with or without an empty
        # latencies list.
        self.assertEqual(
            per_client_max_time_series({0: []}, {}, 1),
            [{"second": 0, "max_ms_by_client": {"0": None}}])
        self.assertEqual(
            per_client_max_time_series({0: []}, {0: []}, 1),
            [{"second": 0, "max_ms_by_client": {"0": None}}])

    def test_unknown_or_misaligned_reads_none(self):
        # None = built before completion times were kept by
        # client.
        self.assertIsNone(per_client_max_time_series(
            None, {0: [1_000_000]}, 3))
        self.assertIsNone(per_client_max_time_series(
            {0: [0.1]}, None, 3))
        # Latencies that do not line up with the times: missing,
        # short, long, or samples for a client with no times.
        for latencies in ({}, {0: []},
                          {0: [1_000_000, 2_000_000]},
                          {0: [1_000_000], 1: [1_000_000]}):
            self.assertIsNone(per_client_max_time_series(
                {0: [0.1]}, latencies, 2), latencies)

    def test_extends_past_given_seconds(self):
        series = per_client_max_time_series(
            {1: [4.1]}, {1: [2_000_000]}, 2)
        self.assertEqual(len(series), 5)
        self.assertEqual(series[0]["max_ms_by_client"],
                         {"1": None})
        self.assertEqual(series[4]["max_ms_by_client"],
                         {"1": 2.0})

    def test_unusable_reads_none(self):
        for times, latencies in (
                ("soon", {}), ({0: "soon"}, {0: [1]}),
                ({0: [0.1, "x"]}, {0: [1, 2]}),
                ({0: [float("nan")]}, {0: [1]}),
                ({0: [True]}, {0: [1]}),
                ({-1: [0.1]}, {-1: [1]}),
                ({"0": [0.1]}, {"0": [1]}),
                ({True: [0.1]}, {True: [1]}),
                ({0: [0.1]}, {0: ["x"]}),
                ({0: [0.1]}, {0: [float("inf")]}),
                ({0: [0.1]}, {0: [-1]}),
                ({0: [0.1]}, {0: [True]}),
                ({0: [0.1]}, {-1: [1]})):
            self.assertIsNone(
                per_client_max_time_series(times, latencies, 2),
                (times, latencies))


class TestPerClientP99TimeSeries(unittest.TestCase):
    def test_known_times_and_latencies(self):
        # Client 0 in second 0: 99 at 1 ms and one 100 ms
        # outlier (p99 1.0, not the 100.0 max); client 1 in
        # second 0: 100 at 10 ms (broadly slow, p99 10.0);
        # a 4 ms client-0 op in second 2. A client that
        # completed nothing in a second reads None, not 0.0
        # (keys as strings for JSON), and each per-client
        # p99 is a real sample that second, so it never
        # exceeds that client's per-second max.
        series = per_client_p99_time_series(
            {0: [0.1] * 100 + [2.3], 1: [0.5] * 100},
            {0: [1_000_000] * 99 + [100_000_000, 4_000_000],
             1: [10_000_000] * 100}, 3)
        self.assertEqual(
            [b["p99_ms_by_client"] for b in series],
            [{"0": 1.0, "1": 10.0},
             {"0": None, "1": None},
             {"0": 4.0, "1": None}])
        maxima = per_client_max_time_series(
            {0: [0.1] * 100 + [2.3], 1: [0.5] * 100},
            {0: [1_000_000] * 99 + [100_000_000, 4_000_000],
             1: [10_000_000] * 100}, 3)
        for bucket, max_bucket in zip(series, maxima):
            for client, p99 in \
                    bucket["p99_ms_by_client"].items():
                if p99 is not None:
                    self.assertLessEqual(
                        p99, max_bucket["max_ms_by_client"][client])

    def test_recorded_no_ops_reads_empty_or_none(self):
        self.assertEqual(
            per_client_p99_time_series({}, {}, 2),
            [{"second": 0, "p99_ms_by_client": {}},
             {"second": 1, "p99_ms_by_client": {}}])
        self.assertEqual(per_client_p99_time_series({}, {}, 0),
                         [])
        self.assertEqual(
            per_client_p99_time_series({0: []}, {}, 1),
            [{"second": 0, "p99_ms_by_client": {"0": None}}])
        self.assertEqual(
            per_client_p99_time_series({0: []}, {0: []}, 1),
            [{"second": 0, "p99_ms_by_client": {"0": None}}])

    def test_unknown_or_misaligned_reads_none(self):
        self.assertIsNone(per_client_p99_time_series(
            None, {0: [1_000_000]}, 3))
        self.assertIsNone(per_client_p99_time_series(
            {0: [0.1]}, None, 3))
        for latencies in ({}, {0: []},
                          {0: [1_000_000, 2_000_000]},
                          {0: [1_000_000], 1: [1_000_000]}):
            self.assertIsNone(per_client_p99_time_series(
                {0: [0.1]}, latencies, 2), latencies)

    def test_extends_past_given_seconds(self):
        series = per_client_p99_time_series(
            {1: [4.1]}, {1: [2_000_000]}, 2)
        self.assertEqual(len(series), 5)
        self.assertEqual(series[0]["p99_ms_by_client"],
                         {"1": None})
        self.assertEqual(series[4]["p99_ms_by_client"],
                         {"1": 2.0})

    def test_unusable_reads_none(self):
        for times, latencies in (
                ("soon", {}), ({0: "soon"}, {0: [1]}),
                ({0: [0.1, "x"]}, {0: [1, 2]}),
                ({0: [float("nan")]}, {0: [1]}),
                ({0: [True]}, {0: [1]}),
                ({-1: [0.1]}, {-1: [1]}),
                ({"0": [0.1]}, {"0": [1]}),
                ({True: [0.1]}, {True: [1]}),
                ({0: [0.1]}, {0: ["x"]}),
                ({0: [0.1]}, {0: [float("inf")]}),
                ({0: [0.1]}, {0: [-1]}),
                ({0: [0.1]}, {0: [True]}),
                ({0: [0.1]}, {-1: [1]})):
            self.assertIsNone(
                per_client_p99_time_series(times, latencies, 2),
                (times, latencies))


class TestPerClientP95TimeSeries(unittest.TestCase):
    def test_known_times_and_latencies(self):
        # Client 0 in second 0: 96 at 1 ms, 3 at 10 ms and
        # one 100 ms outlier (p95 1.0, p99 10.0, max
        # 100.0); client 1 in second 0: 100 at 10 ms
        # (broadly slow, p95 10.0); a 4 ms client-0 op in
        # second 2. A client that completed nothing in a
        # second reads None, not 0.0 (keys as strings for
        # JSON), and each per-client p95 never exceeds
        # that client's p99.
        times = {0: [0.1] * 100 + [2.3], 1: [0.5] * 100}
        latencies = {
            0: [1_000_000] * 96 + [10_000_000] * 3
               + [100_000_000, 4_000_000],
            1: [10_000_000] * 100}
        series = per_client_p95_time_series(times, latencies, 3)
        self.assertEqual(
            [b["p95_ms_by_client"] for b in series],
            [{"0": 1.0, "1": 10.0},
             {"0": None, "1": None},
             {"0": 4.0, "1": None}])
        p99s = per_client_p99_time_series(times, latencies, 3)
        for bucket, p99_bucket in zip(series, p99s):
            for client, p95 in \
                    bucket["p95_ms_by_client"].items():
                if p95 is not None:
                    self.assertLessEqual(
                        p95,
                        p99_bucket["p99_ms_by_client"][client])

    def test_recorded_no_ops_reads_empty_or_none(self):
        self.assertEqual(
            per_client_p95_time_series({}, {}, 2),
            [{"second": 0, "p95_ms_by_client": {}},
             {"second": 1, "p95_ms_by_client": {}}])
        self.assertEqual(per_client_p95_time_series({}, {}, 0),
                         [])
        self.assertEqual(
            per_client_p95_time_series({0: []}, {}, 1),
            [{"second": 0, "p95_ms_by_client": {"0": None}}])

    def test_unknown_or_misaligned_reads_none(self):
        self.assertIsNone(per_client_p95_time_series(
            None, {0: [1_000_000]}, 3))
        self.assertIsNone(per_client_p95_time_series(
            {0: [0.1]}, None, 3))
        for latencies in ({}, {0: []},
                          {0: [1_000_000, 2_000_000]},
                          {0: [1_000_000], 1: [1_000_000]},
                          {0: [-1]}, {-1: [1]}):
            self.assertIsNone(per_client_p95_time_series(
                {0: [0.1]}, latencies, 2), latencies)

    def test_extends_past_given_seconds(self):
        series = per_client_p95_time_series(
            {1: [4.1]}, {1: [2_000_000]}, 2)
        self.assertEqual(len(series), 5)
        self.assertEqual(series[0]["p95_ms_by_client"],
                         {"1": None})
        self.assertEqual(series[4]["p95_ms_by_client"],
                         {"1": 2.0})


class TestPerClientP50TimeSeries(unittest.TestCase):
    def test_known_times_and_latencies(self):
        # Client 0 in second 0: 50 at 1 ms, 49 at 10 ms and
        # one 100 ms outlier (p50 1.0, p95 10.0); client 1
        # in second 0: 100 at 10 ms (typical op slow too,
        # p50 10.0); a 4 ms client-0 op in second 2. A
        # client that completed nothing in a second reads
        # None, not 0.0 (keys as strings for JSON), and each
        # per-client p50 never exceeds that client's p95.
        times = {0: [0.1] * 100 + [2.3], 1: [0.5] * 100}
        latencies = {
            0: [1_000_000] * 50 + [10_000_000] * 49
               + [100_000_000, 4_000_000],
            1: [10_000_000] * 100}
        series = per_client_p50_time_series(times, latencies, 3)
        self.assertEqual(
            [b["p50_ms_by_client"] for b in series],
            [{"0": 1.0, "1": 10.0},
             {"0": None, "1": None},
             {"0": 4.0, "1": None}])
        p95s = per_client_p95_time_series(times, latencies, 3)
        for bucket, p95_bucket in zip(series, p95s):
            for client, p50 in \
                    bucket["p50_ms_by_client"].items():
                if p50 is not None:
                    self.assertLessEqual(
                        p50,
                        p95_bucket["p95_ms_by_client"][client])

    def test_recorded_no_ops_reads_empty_or_none(self):
        self.assertEqual(
            per_client_p50_time_series({}, {}, 2),
            [{"second": 0, "p50_ms_by_client": {}},
             {"second": 1, "p50_ms_by_client": {}}])
        self.assertEqual(per_client_p50_time_series({}, {}, 0),
                         [])
        self.assertEqual(
            per_client_p50_time_series({0: []}, {}, 1),
            [{"second": 0, "p50_ms_by_client": {"0": None}}])

    def test_unknown_or_misaligned_reads_none(self):
        self.assertIsNone(per_client_p50_time_series(
            None, {0: [1_000_000]}, 3))
        self.assertIsNone(per_client_p50_time_series(
            {0: [0.1]}, None, 3))
        for latencies in ({}, {0: []},
                          {0: [1_000_000, 2_000_000]},
                          {0: [1_000_000], 1: [1_000_000]},
                          {0: [-1]}, {-1: [1]}):
            self.assertIsNone(per_client_p50_time_series(
                {0: [0.1]}, latencies, 2), latencies)

    def test_extends_past_given_seconds(self):
        series = per_client_p50_time_series(
            {1: [4.1]}, {1: [2_000_000]}, 2)
        self.assertEqual(len(series), 5)
        self.assertEqual(series[0]["p50_ms_by_client"],
                         {"1": None})
        self.assertEqual(series[4]["p50_ms_by_client"],
                         {"1": 2.0})


class TestPerClientMinTimeSeries(unittest.TestCase):
    def test_min_per_client_per_second(self):
        # Client 0 in second 0: one 0.5 ms op, 49 at 1 ms,
        # 49 at 10 ms and one 100 ms outlier (min 0.5,
        # p50 1.0); client 1 in second 0: 100 at 10 ms
        # (floor slow too, min 10.0); a 4 ms client-0 op in
        # second 2. A client that completed nothing in a
        # second reads None, not 0.0 (keys as strings for
        # JSON), each per-client min never exceeds that
        # client's p50, and the smallest per-client min is
        # the second's overall min.
        times = {0: [0.1] * 100 + [2.3], 1: [0.5] * 100}
        latencies = {
            0: [500_000] + [1_000_000] * 49
               + [10_000_000] * 49 + [100_000_000, 4_000_000],
            1: [10_000_000] * 100}
        series = per_client_min_time_series(times, latencies, 3)
        self.assertEqual(
            [b["min_ms_by_client"] for b in series],
            [{"0": 0.5, "1": 10.0},
             {"0": None, "1": None},
             {"0": 4.0, "1": None}])
        p50s = per_client_p50_time_series(times, latencies, 3)
        for bucket, p50_bucket in zip(series, p50s):
            present = [v for v in
                       bucket["min_ms_by_client"].values()
                       if v is not None]
            if present:
                self.assertIn(min(present), (0.5, 4.0))
            for client, minimum in \
                    bucket["min_ms_by_client"].items():
                if minimum is not None:
                    self.assertLessEqual(
                        minimum,
                        p50_bucket["p50_ms_by_client"][client])

    def test_recorded_no_ops_reads_empty_or_none(self):
        self.assertEqual(
            per_client_min_time_series({}, {}, 2),
            [{"second": 0, "min_ms_by_client": {}},
             {"second": 1, "min_ms_by_client": {}}])
        self.assertEqual(per_client_min_time_series({}, {}, 0),
                         [])
        self.assertEqual(
            per_client_min_time_series({0: []}, {}, 1),
            [{"second": 0, "min_ms_by_client": {"0": None}}])

    def test_unknown_or_misaligned_reads_none(self):
        self.assertIsNone(per_client_min_time_series(
            None, {0: [1_000_000]}, 3))
        self.assertIsNone(per_client_min_time_series(
            {0: [0.1]}, None, 3))
        for latencies in ({}, {0: []},
                          {0: [1_000_000, 2_000_000]},
                          {0: [1_000_000], 1: [1_000_000]},
                          {0: [-1]}, {-1: [1]}):
            self.assertIsNone(per_client_min_time_series(
                {0: [0.1]}, latencies, 2), latencies)

    def test_extends_past_given_seconds(self):
        series = per_client_min_time_series(
            {1: [4.1]}, {1: [2_000_000]}, 2)
        self.assertEqual(len(series), 5)
        self.assertEqual(series[0]["min_ms_by_client"],
                         {"1": None})
        self.assertEqual(series[4]["min_ms_by_client"],
                         {"1": 2.0})


class TestPerClientSpreadTimeSeries(unittest.TestCase):
    def test_spread_per_client_per_second(self):
        # Client 0 in second 0: one 0.5 ms op, 49 at 1 ms,
        # 49 at 10 ms and one 100 ms outlier (spread 99.5);
        # client 1 in second 0: 100 at 10 ms (tight, spread
        # 0.0 despite the high floor); a lone 4 ms client-0
        # op in second 2 (spread 0.0). A client that
        # completed nothing in a second reads None, not 0.0
        # (keys as strings for JSON), and each per-client
        # spread is that client's max minus its min.
        times = {0: [0.1] * 100 + [2.3], 1: [0.5] * 100}
        latencies = {
            0: [500_000] + [1_000_000] * 49
               + [10_000_000] * 49 + [100_000_000, 4_000_000],
            1: [10_000_000] * 100}
        series = per_client_spread_time_series(
            times, latencies, 3)
        self.assertEqual(
            [b["spread_ms_by_client"] for b in series],
            [{"0": 99.5, "1": 0.0},
             {"0": None, "1": None},
             {"0": 0.0, "1": None}])
        maxima = per_client_max_time_series(times, latencies, 3)
        minima = per_client_min_time_series(times, latencies, 3)
        for bucket, max_bucket, min_bucket in zip(
                series, maxima, minima):
            for client, spread in \
                    bucket["spread_ms_by_client"].items():
                if spread is not None:
                    self.assertEqual(
                        spread,
                        max_bucket["max_ms_by_client"][client]
                        - min_bucket["min_ms_by_client"][client])

    def test_recorded_no_ops_reads_empty_or_none(self):
        self.assertEqual(
            per_client_spread_time_series({}, {}, 2),
            [{"second": 0, "spread_ms_by_client": {}},
             {"second": 1, "spread_ms_by_client": {}}])
        self.assertEqual(
            per_client_spread_time_series({}, {}, 0), [])
        self.assertEqual(
            per_client_spread_time_series({0: []}, {}, 1),
            [{"second": 0, "spread_ms_by_client": {"0": None}}])

    def test_unknown_or_misaligned_reads_none(self):
        self.assertIsNone(per_client_spread_time_series(
            None, {0: [1_000_000]}, 3))
        self.assertIsNone(per_client_spread_time_series(
            {0: [0.1]}, None, 3))
        for latencies in ({}, {0: []},
                          {0: [1_000_000, 2_000_000]},
                          {0: [1_000_000], 1: [1_000_000]},
                          {0: [-1]}, {-1: [1]}):
            self.assertIsNone(per_client_spread_time_series(
                {0: [0.1]}, latencies, 2), latencies)

    def test_extends_past_given_seconds(self):
        series = per_client_spread_time_series(
            {1: [4.1]}, {1: [2_000_000]}, 2)
        self.assertEqual(len(series), 5)
        self.assertEqual(series[0]["spread_ms_by_client"],
                         {"1": None})
        self.assertEqual(series[4]["spread_ms_by_client"],
                         {"1": 0.0})


class TestPerClientStddevTimeSeries(unittest.TestCase):
    def test_stddev_per_client_per_second(self):
        # Client 0 in second 0: 50 at 1 ms and 50 at 11 ms
        # (scattered, population stddev 5.0); client 1 in
        # second 0: 99 at 1 ms plus one 11 ms outlier (same
        # spread 10.0, stddev ~0.995); a lone 4 ms client-0
        # op in second 2 (stddev 0.0). A client that
        # completed nothing in a second reads None, not 0.0
        # (keys as strings for JSON), and each per-client
        # stddev is at most half that client's spread.
        times = {0: [0.1] * 100 + [2.3], 1: [0.5] * 100}
        latencies = {
            0: [1_000_000] * 50 + [11_000_000] * 50
               + [4_000_000],
            1: [1_000_000] * 99 + [11_000_000]}
        series = per_client_stddev_time_series(
            times, latencies, 3)
        self.assertAlmostEqual(
            series[0]["stddev_ms_by_client"]["0"], 5.0)
        self.assertAlmostEqual(
            series[0]["stddev_ms_by_client"]["1"],
            0.99498743710662)
        self.assertEqual(series[1]["stddev_ms_by_client"],
                         {"0": None, "1": None})
        self.assertEqual(series[2]["stddev_ms_by_client"],
                         {"0": 0.0, "1": None})
        spreads = per_client_spread_time_series(
            times, latencies, 3)
        for bucket, spread_bucket in zip(series, spreads):
            for client, stddev in \
                    bucket["stddev_ms_by_client"].items():
                if stddev is not None:
                    self.assertLessEqual(
                        stddev,
                        spread_bucket["spread_ms_by_client"]
                        [client] / 2 + 1e-9)

    def test_recorded_no_ops_reads_empty_or_none(self):
        self.assertEqual(
            per_client_stddev_time_series({}, {}, 2),
            [{"second": 0, "stddev_ms_by_client": {}},
             {"second": 1, "stddev_ms_by_client": {}}])
        self.assertEqual(
            per_client_stddev_time_series({}, {}, 0), [])
        self.assertEqual(
            per_client_stddev_time_series({0: []}, {}, 1),
            [{"second": 0, "stddev_ms_by_client": {"0": None}}])

    def test_unknown_or_misaligned_reads_none(self):
        self.assertIsNone(per_client_stddev_time_series(
            None, {0: [1_000_000]}, 3))
        self.assertIsNone(per_client_stddev_time_series(
            {0: [0.1]}, None, 3))
        for latencies in ({}, {0: []},
                          {0: [1_000_000, 2_000_000]},
                          {0: [1_000_000], 1: [1_000_000]},
                          {0: [-1]}, {-1: [1]}):
            self.assertIsNone(per_client_stddev_time_series(
                {0: [0.1]}, latencies, 2), latencies)

    def test_extends_past_given_seconds(self):
        series = per_client_stddev_time_series(
            {1: [4.1]}, {1: [2_000_000]}, 2)
        self.assertEqual(len(series), 5)
        self.assertEqual(series[0]["stddev_ms_by_client"],
                         {"1": None})
        self.assertEqual(series[4]["stddev_ms_by_client"],
                         {"1": 0.0})


class TestPerClientP90TimeSeries(unittest.TestCase):
    def test_p90_per_client_per_second(self):
        # Client 0 in second 0: 80 at 1 ms, 10 at 5 ms and
        # 10 at 10 ms (nearest-rank p50 1.0, p90 5.0, p95
        # 10.0); client 1 in second 0: 100 at 2 ms (p90
        # 2.0); a lone 4 ms client-0 op in second 2 (p90
        # 4.0). A client that completed nothing in a second
        # reads None, not 0.0 (keys as strings for JSON),
        # and each per-client p90 sits between that
        # client's p50 and p95.
        times = {0: [0.1] * 100 + [2.3], 1: [0.5] * 100}
        latencies = {
            0: [1_000_000] * 80 + [5_000_000] * 10
               + [10_000_000] * 10 + [4_000_000],
            1: [2_000_000] * 100}
        series = per_client_p90_time_series(times, latencies, 3)
        self.assertEqual(series[0]["p90_ms_by_client"],
                         {"0": 5.0, "1": 2.0})
        self.assertEqual(series[1]["p90_ms_by_client"],
                         {"0": None, "1": None})
        self.assertEqual(series[2]["p90_ms_by_client"],
                         {"0": 4.0, "1": None})
        p50s = per_client_p50_time_series(times, latencies, 3)
        p95s = per_client_p95_time_series(times, latencies, 3)
        for bucket, p50_bucket, p95_bucket in zip(
                series, p50s, p95s):
            for client, p90 in \
                    bucket["p90_ms_by_client"].items():
                if p90 is not None:
                    self.assertLessEqual(
                        p50_bucket["p50_ms_by_client"][client],
                        p90)
                    self.assertLessEqual(
                        p90,
                        p95_bucket["p95_ms_by_client"][client])

    def test_recorded_no_ops_reads_empty_or_none(self):
        self.assertEqual(
            per_client_p90_time_series({}, {}, 2),
            [{"second": 0, "p90_ms_by_client": {}},
             {"second": 1, "p90_ms_by_client": {}}])
        self.assertEqual(per_client_p90_time_series({}, {}, 0), [])
        self.assertEqual(
            per_client_p90_time_series({0: []}, {}, 1),
            [{"second": 0, "p90_ms_by_client": {"0": None}}])

    def test_unknown_or_misaligned_reads_none(self):
        self.assertIsNone(per_client_p90_time_series(
            None, {0: [1_000_000]}, 3))
        self.assertIsNone(per_client_p90_time_series(
            {0: [0.1]}, None, 3))
        for latencies in ({}, {0: []},
                          {0: [1_000_000, 2_000_000]},
                          {0: [1_000_000], 1: [1_000_000]},
                          {0: [-1]}, {-1: [1]}):
            self.assertIsNone(per_client_p90_time_series(
                {0: [0.1]}, latencies, 2), latencies)

    def test_extends_past_given_seconds(self):
        series = per_client_p90_time_series(
            {1: [4.1]}, {1: [2_000_000]}, 2)
        self.assertEqual(len(series), 5)
        self.assertEqual(series[0]["p90_ms_by_client"],
                         {"1": None})
        self.assertEqual(series[4]["p90_ms_by_client"],
                         {"1": 2.0})


class TestPerClientP75TimeSeries(unittest.TestCase):
    def test_p75_per_client_per_second(self):
        # Client 0 in second 0: 60 at 1 ms, 20 at 5 ms, 10
        # at 10 ms and 10 at 20 ms (nearest-rank p50 1.0,
        # p75 5.0, p90 10.0); client 1 in second 0: 100 at
        # 2 ms (p75 2.0); a lone 4 ms client-0 op in second
        # 2 (p75 4.0). A client that completed nothing in a
        # second reads None, not 0.0 (keys as strings for
        # JSON), and each per-client p75 sits between that
        # client's p50 and p90.
        times = {0: [0.1] * 100 + [2.3], 1: [0.5] * 100}
        latencies = {
            0: [1_000_000] * 60 + [5_000_000] * 20
               + [10_000_000] * 10 + [20_000_000] * 10
               + [4_000_000],
            1: [2_000_000] * 100}
        series = per_client_p75_time_series(times, latencies, 3)
        self.assertEqual(series[0]["p75_ms_by_client"],
                         {"0": 5.0, "1": 2.0})
        self.assertEqual(series[1]["p75_ms_by_client"],
                         {"0": None, "1": None})
        self.assertEqual(series[2]["p75_ms_by_client"],
                         {"0": 4.0, "1": None})
        p50s = per_client_p50_time_series(times, latencies, 3)
        p90s = per_client_p90_time_series(times, latencies, 3)
        for bucket, p50_bucket, p90_bucket in zip(
                series, p50s, p90s):
            for client, p75 in \
                    bucket["p75_ms_by_client"].items():
                if p75 is not None:
                    self.assertLessEqual(
                        p50_bucket["p50_ms_by_client"][client],
                        p75)
                    self.assertLessEqual(
                        p75,
                        p90_bucket["p90_ms_by_client"][client])

    def test_recorded_no_ops_reads_empty_or_none(self):
        self.assertEqual(
            per_client_p75_time_series({}, {}, 2),
            [{"second": 0, "p75_ms_by_client": {}},
             {"second": 1, "p75_ms_by_client": {}}])
        self.assertEqual(per_client_p75_time_series({}, {}, 0), [])
        self.assertEqual(
            per_client_p75_time_series({0: []}, {}, 1),
            [{"second": 0, "p75_ms_by_client": {"0": None}}])

    def test_unknown_or_misaligned_reads_none(self):
        self.assertIsNone(per_client_p75_time_series(
            None, {0: [1_000_000]}, 3))
        self.assertIsNone(per_client_p75_time_series(
            {0: [0.1]}, None, 3))
        for latencies in ({}, {0: []},
                          {0: [1_000_000, 2_000_000]},
                          {0: [1_000_000], 1: [1_000_000]},
                          {0: [-1]}, {-1: [1]}):
            self.assertIsNone(per_client_p75_time_series(
                {0: [0.1]}, latencies, 2), latencies)

    def test_extends_past_given_seconds(self):
        series = per_client_p75_time_series(
            {1: [4.1]}, {1: [2_000_000]}, 2)
        self.assertEqual(len(series), 5)
        self.assertEqual(series[0]["p75_ms_by_client"],
                         {"1": None})
        self.assertEqual(series[4]["p75_ms_by_client"],
                         {"1": 2.0})


class TestPerClientP25TimeSeries(unittest.TestCase):
    def test_p25_per_client_per_second(self):
        # Client 0 in second 0: 10 at 1 ms, 20 at 5 ms and
        # 70 at 10 ms (nearest-rank min 1.0, p25 5.0, p50
        # 10.0); client 1 in second 0: 100 at 2 ms (p25
        # 2.0); a lone 4 ms client-0 op in second 2 (p25
        # 4.0). A client that completed nothing in a second
        # reads None, not 0.0 (keys as strings for JSON),
        # and each per-client p25 sits between that
        # client's min and p50.
        times = {0: [0.1] * 100 + [2.3], 1: [0.5] * 100}
        latencies = {
            0: [1_000_000] * 10 + [5_000_000] * 20
               + [10_000_000] * 70 + [4_000_000],
            1: [2_000_000] * 100}
        series = per_client_p25_time_series(times, latencies, 3)
        self.assertEqual(series[0]["p25_ms_by_client"],
                         {"0": 5.0, "1": 2.0})
        self.assertEqual(series[1]["p25_ms_by_client"],
                         {"0": None, "1": None})
        self.assertEqual(series[2]["p25_ms_by_client"],
                         {"0": 4.0, "1": None})
        mins = per_client_min_time_series(times, latencies, 3)
        p50s = per_client_p50_time_series(times, latencies, 3)
        for bucket, min_bucket, p50_bucket in zip(
                series, mins, p50s):
            for client, p25 in \
                    bucket["p25_ms_by_client"].items():
                if p25 is not None:
                    self.assertLessEqual(
                        min_bucket["min_ms_by_client"][client],
                        p25)
                    self.assertLessEqual(
                        p25,
                        p50_bucket["p50_ms_by_client"][client])

    def test_recorded_no_ops_reads_empty_or_none(self):
        self.assertEqual(
            per_client_p25_time_series({}, {}, 2),
            [{"second": 0, "p25_ms_by_client": {}},
             {"second": 1, "p25_ms_by_client": {}}])
        self.assertEqual(per_client_p25_time_series({}, {}, 0), [])
        self.assertEqual(
            per_client_p25_time_series({0: []}, {}, 1),
            [{"second": 0, "p25_ms_by_client": {"0": None}}])

    def test_unknown_or_misaligned_reads_none(self):
        self.assertIsNone(per_client_p25_time_series(
            None, {0: [1_000_000]}, 3))
        self.assertIsNone(per_client_p25_time_series(
            {0: [0.1]}, None, 3))
        for latencies in ({}, {0: []},
                          {0: [1_000_000, 2_000_000]},
                          {0: [1_000_000], 1: [1_000_000]},
                          {0: [-1]}, {-1: [1]}):
            self.assertIsNone(per_client_p25_time_series(
                {0: [0.1]}, latencies, 2), latencies)

    def test_extends_past_given_seconds(self):
        series = per_client_p25_time_series(
            {1: [4.1]}, {1: [2_000_000]}, 2)
        self.assertEqual(len(series), 5)
        self.assertEqual(series[0]["p25_ms_by_client"],
                         {"1": None})
        self.assertEqual(series[4]["p25_ms_by_client"],
                         {"1": 2.0})



class TestPerClientP10TimeSeries(unittest.TestCase):
    def test_p10_per_client_per_second(self):
        # Client 0 in second 0: 5 at 1 ms, 10 at 3 ms and
        # 85 at 10 ms (nearest-rank min 1.0, p10 3.0, p25
        # 10.0); client 1 in second 0: 100 at 2 ms (p10
        # 2.0); a lone 4 ms client-0 op in second 2 (p10
        # 4.0). A client that completed nothing in a second
        # reads None, not 0.0 (keys as strings for JSON),
        # and each per-client p10 sits between that
        # client's min and p25.
        times = {0: [0.1] * 100 + [2.3], 1: [0.5] * 100}
        latencies = {
            0: [1_000_000] * 5 + [3_000_000] * 10
               + [10_000_000] * 85 + [4_000_000],
            1: [2_000_000] * 100}
        series = per_client_p10_time_series(times, latencies, 3)
        self.assertEqual(series[0]["p10_ms_by_client"],
                         {"0": 3.0, "1": 2.0})
        self.assertEqual(series[1]["p10_ms_by_client"],
                         {"0": None, "1": None})
        self.assertEqual(series[2]["p10_ms_by_client"],
                         {"0": 4.0, "1": None})
        mins = per_client_min_time_series(times, latencies, 3)
        p25s = per_client_p25_time_series(times, latencies, 3)
        for bucket, min_bucket, p25_bucket in zip(
                series, mins, p25s):
            for client, p10 in \
                    bucket["p10_ms_by_client"].items():
                if p10 is not None:
                    self.assertLessEqual(
                        min_bucket["min_ms_by_client"][client],
                        p10)
                    self.assertLessEqual(
                        p10,
                        p25_bucket["p25_ms_by_client"][client])

    def test_recorded_no_ops_reads_empty_or_none(self):
        self.assertEqual(
            per_client_p10_time_series({}, {}, 2),
            [{"second": 0, "p10_ms_by_client": {}},
             {"second": 1, "p10_ms_by_client": {}}])
        self.assertEqual(per_client_p10_time_series({}, {}, 0), [])
        self.assertEqual(
            per_client_p10_time_series({0: []}, {}, 1),
            [{"second": 0, "p10_ms_by_client": {"0": None}}])

    def test_unknown_or_misaligned_reads_none(self):
        self.assertIsNone(per_client_p10_time_series(
            None, {0: [1_000_000]}, 3))
        self.assertIsNone(per_client_p10_time_series(
            {0: [0.1]}, None, 3))
        for latencies in ({}, {0: []},
                          {0: [1_000_000, 2_000_000]},
                          {0: [1_000_000], 1: [1_000_000]},
                          {0: [-1]}, {-1: [1]}):
            self.assertIsNone(per_client_p10_time_series(
                {0: [0.1]}, latencies, 2), latencies)

    def test_extends_past_given_seconds(self):
        series = per_client_p10_time_series(
            {1: [4.1]}, {1: [2_000_000]}, 2)
        self.assertEqual(len(series), 5)
        self.assertEqual(series[0]["p10_ms_by_client"],
                         {"1": None})
        self.assertEqual(series[4]["p10_ms_by_client"],
                         {"1": 2.0})


class TestPerClientP5TimeSeries(unittest.TestCase):
    def test_p5_per_client_per_second(self):
        # Client 0 in second 0: 2 at 1 ms, 6 at 2 ms, 10
        # at 3 ms and 82 at 10 ms (nearest-rank min 1.0,
        # p5 2.0, p10 3.0); client 1 in second 0: 100 at
        # 2 ms (p5 2.0); a lone 4 ms client-0 op in second
        # 2 (p5 4.0). A client that completed nothing in a
        # second reads None, not 0.0 (keys as strings for
        # JSON), and each per-client p5 sits between that
        # client's min and p10.
        times = {0: [0.1] * 100 + [2.3], 1: [0.5] * 100}
        latencies = {
            0: [1_000_000] * 2 + [2_000_000] * 6
               + [3_000_000] * 10 + [10_000_000] * 82
               + [4_000_000],
            1: [2_000_000] * 100}
        series = per_client_p5_time_series(times, latencies, 3)
        self.assertEqual(series[0]["p5_ms_by_client"],
                         {"0": 2.0, "1": 2.0})
        self.assertEqual(series[1]["p5_ms_by_client"],
                         {"0": None, "1": None})
        self.assertEqual(series[2]["p5_ms_by_client"],
                         {"0": 4.0, "1": None})
        mins = per_client_min_time_series(times, latencies, 3)
        p10s = per_client_p10_time_series(times, latencies, 3)
        for bucket, min_bucket, p10_bucket in zip(
                series, mins, p10s):
            for client, p5 in \
                    bucket["p5_ms_by_client"].items():
                if p5 is not None:
                    self.assertLessEqual(
                        min_bucket["min_ms_by_client"][client],
                        p5)
                    self.assertLessEqual(
                        p5,
                        p10_bucket["p10_ms_by_client"][client])

    def test_recorded_no_ops_reads_empty_or_none(self):
        self.assertEqual(
            per_client_p5_time_series({}, {}, 2),
            [{"second": 0, "p5_ms_by_client": {}},
             {"second": 1, "p5_ms_by_client": {}}])
        self.assertEqual(per_client_p5_time_series({}, {}, 0), [])
        self.assertEqual(
            per_client_p5_time_series({0: []}, {}, 1),
            [{"second": 0, "p5_ms_by_client": {"0": None}}])

    def test_unknown_or_misaligned_reads_none(self):
        self.assertIsNone(per_client_p5_time_series(
            None, {0: [1_000_000]}, 3))
        self.assertIsNone(per_client_p5_time_series(
            {0: [0.1]}, None, 3))
        for latencies in ({}, {0: []},
                          {0: [1_000_000, 2_000_000]},
                          {0: [1_000_000], 1: [1_000_000]},
                          {0: [-1]}, {-1: [1]}):
            self.assertIsNone(per_client_p5_time_series(
                {0: [0.1]}, latencies, 2), latencies)

    def test_extends_past_given_seconds(self):
        series = per_client_p5_time_series(
            {1: [4.1]}, {1: [2_000_000]}, 2)
        self.assertEqual(len(series), 5)
        self.assertEqual(series[0]["p5_ms_by_client"],
                         {"1": None})
        self.assertEqual(series[4]["p5_ms_by_client"],
                         {"1": 2.0})



class TestPerClientP1TimeSeries(unittest.TestCase):
    def test_p1_per_client_per_second(self):
        # Client 0 in second 0: 2 at 1 ms, 6 at 2 ms, 10
        # at 3 ms and 82 at 10 ms (nearest-rank min 1.0,
        # p1 1.0, p5 2.0); client 1 in second 0: 100 at
        # 2 ms (p1 2.0); a lone 4 ms client-0 op in second
        # 2 (p1 4.0). A client that completed nothing in a
        # second reads None, not 0.0 (keys as strings for
        # JSON), and each per-client p1 sits between that
        # client's min and p5.
        times = {0: [0.1] * 100 + [2.3], 1: [0.5] * 100}
        latencies = {
            0: [1_000_000] * 2 + [2_000_000] * 6
               + [3_000_000] * 10 + [10_000_000] * 82
               + [4_000_000],
            1: [2_000_000] * 100}
        series = per_client_p1_time_series(times, latencies, 3)
        self.assertEqual(series[0]["p1_ms_by_client"],
                         {"0": 1.0, "1": 2.0})
        self.assertEqual(series[1]["p1_ms_by_client"],
                         {"0": None, "1": None})
        self.assertEqual(series[2]["p1_ms_by_client"],
                         {"0": 4.0, "1": None})
        mins = per_client_min_time_series(times, latencies, 3)
        p5s = per_client_p5_time_series(times, latencies, 3)
        for bucket, min_bucket, p5_bucket in zip(
                series, mins, p5s):
            for client, p1 in \
                    bucket["p1_ms_by_client"].items():
                if p1 is not None:
                    self.assertLessEqual(
                        min_bucket["min_ms_by_client"][client],
                        p1)
                    self.assertLessEqual(
                        p1,
                        p5_bucket["p5_ms_by_client"][client])

    def test_recorded_no_ops_reads_empty_or_none(self):
        self.assertEqual(
            per_client_p1_time_series({}, {}, 2),
            [{"second": 0, "p1_ms_by_client": {}},
             {"second": 1, "p1_ms_by_client": {}}])
        self.assertEqual(per_client_p1_time_series({}, {}, 0), [])
        self.assertEqual(
            per_client_p1_time_series({0: []}, {}, 1),
            [{"second": 0, "p1_ms_by_client": {"0": None}}])

    def test_unknown_or_misaligned_reads_none(self):
        self.assertIsNone(per_client_p1_time_series(
            None, {0: [1_000_000]}, 3))
        self.assertIsNone(per_client_p1_time_series(
            {0: [0.1]}, None, 3))
        for latencies in ({}, {0: []},
                          {0: [1_000_000, 2_000_000]},
                          {0: [1_000_000], 1: [1_000_000]},
                          {0: [-1]}, {-1: [1]}):
            self.assertIsNone(per_client_p1_time_series(
                {0: [0.1]}, latencies, 2), latencies)

    def test_extends_past_given_seconds(self):
        series = per_client_p1_time_series(
            {1: [4.1]}, {1: [2_000_000]}, 2)
        self.assertEqual(len(series), 5)
        self.assertEqual(series[0]["p1_ms_by_client"],
                         {"1": None})
        self.assertEqual(series[4]["p1_ms_by_client"],
                         {"1": 2.0})



class TestPerClientP99_9TimeSeries(unittest.TestCase):
    def test_p99_9_per_client_per_second(self):
        # Client 0 in second 0: 1980 at 1 ms, 17 at 10 ms,
        # 2 at 30 ms and one 100 ms outlier (nearest-rank
        # p99 1.0, p99.9 30.0, max 100.0); client 1 in
        # second 0: 2000 at 2 ms (p99.9 2.0); a lone 4 ms
        # client-0 op in second 2 (p99.9 4.0). A client
        # that completed nothing in a second reads None,
        # not 0.0 (keys as strings for JSON), and each
        # per-client p99.9 sits between that client's p99
        # and max.
        times = {0: [0.1] * 2000 + [2.3], 1: [0.5] * 2000}
        latencies = {
            0: [1_000_000] * 1980 + [10_000_000] * 17
               + [30_000_000] * 2 + [100_000_000]
               + [4_000_000],
            1: [2_000_000] * 2000}
        series = per_client_p99_9_time_series(
            times, latencies, 3)
        self.assertEqual(series[0]["p99_9_ms_by_client"],
                         {"0": 30.0, "1": 2.0})
        self.assertEqual(series[1]["p99_9_ms_by_client"],
                         {"0": None, "1": None})
        self.assertEqual(series[2]["p99_9_ms_by_client"],
                         {"0": 4.0, "1": None})
        p99s = per_client_p99_time_series(times, latencies, 3)
        maxima = per_client_max_time_series(times, latencies, 3)
        for bucket, p99_bucket, max_bucket in zip(
                series, p99s, maxima):
            for client, p99_9 in \
                    bucket["p99_9_ms_by_client"].items():
                if p99_9 is not None:
                    self.assertLessEqual(
                        p99_bucket["p99_ms_by_client"][client],
                        p99_9)
                    self.assertLessEqual(
                        p99_9,
                        max_bucket["max_ms_by_client"][client])

    def test_recorded_no_ops_reads_empty_or_none(self):
        self.assertEqual(
            per_client_p99_9_time_series({}, {}, 2),
            [{"second": 0, "p99_9_ms_by_client": {}},
             {"second": 1, "p99_9_ms_by_client": {}}])
        self.assertEqual(
            per_client_p99_9_time_series({}, {}, 0), [])
        self.assertEqual(
            per_client_p99_9_time_series({0: []}, {}, 1),
            [{"second": 0, "p99_9_ms_by_client": {"0": None}}])

    def test_unknown_or_misaligned_reads_none(self):
        self.assertIsNone(per_client_p99_9_time_series(
            None, {0: [1_000_000]}, 3))
        self.assertIsNone(per_client_p99_9_time_series(
            {0: [0.1]}, None, 3))
        for latencies in ({}, {0: []},
                          {0: [1_000_000, 2_000_000]},
                          {0: [1_000_000], 1: [1_000_000]},
                          {0: [-1]}, {-1: [1]}):
            self.assertIsNone(per_client_p99_9_time_series(
                {0: [0.1]}, latencies, 2), latencies)

    def test_extends_past_given_seconds(self):
        series = per_client_p99_9_time_series(
            {1: [4.1]}, {1: [2_000_000]}, 2)
        self.assertEqual(len(series), 5)
        self.assertEqual(series[0]["p99_9_ms_by_client"],
                         {"1": None})
        self.assertEqual(series[4]["p99_9_ms_by_client"],
                         {"1": 2.0})


class TestPerClientP99_99TimeSeries(unittest.TestCase):
    def test_p99_99_per_client_per_second(self):
        # Client 0 in second 0: 19981 at 1 ms, 16 at 10 ms,
        # 2 at 30 ms and one 100 ms outlier (nearest-rank
        # p99.9 1.0, p99.99 30.0, max 100.0); client 1 in
        # second 0: 20000 at 2 ms (p99.99 2.0); a lone 4 ms
        # client-0 op in second 2 (p99.99 4.0). A client
        # that completed nothing in a second reads None,
        # not 0.0 (keys as strings for JSON), and each
        # per-client p99.99 sits between that client's
        # p99.9 and max.
        times = {0: [0.1] * 20000 + [2.3], 1: [0.5] * 20000}
        latencies = {
            0: [1_000_000] * 19981 + [10_000_000] * 16
               + [30_000_000] * 2 + [100_000_000]
               + [4_000_000],
            1: [2_000_000] * 20000}
        series = per_client_p99_99_time_series(
            times, latencies, 3)
        self.assertEqual(series[0]["p99_99_ms_by_client"],
                         {"0": 30.0, "1": 2.0})
        self.assertEqual(series[1]["p99_99_ms_by_client"],
                         {"0": None, "1": None})
        self.assertEqual(series[2]["p99_99_ms_by_client"],
                         {"0": 4.0, "1": None})
        p99_9s = per_client_p99_9_time_series(
            times, latencies, 3)
        maxima = per_client_max_time_series(times, latencies, 3)
        for bucket, p99_9_bucket, max_bucket in zip(
                series, p99_9s, maxima):
            for client, p99_99 in \
                    bucket["p99_99_ms_by_client"].items():
                if p99_99 is not None:
                    self.assertLessEqual(
                        p99_9_bucket["p99_9_ms_by_client"][client],
                        p99_99)
                    self.assertLessEqual(
                        p99_99,
                        max_bucket["max_ms_by_client"][client])

    def test_recorded_no_ops_reads_empty_or_none(self):
        self.assertEqual(
            per_client_p99_99_time_series({}, {}, 2),
            [{"second": 0, "p99_99_ms_by_client": {}},
             {"second": 1, "p99_99_ms_by_client": {}}])
        self.assertEqual(
            per_client_p99_99_time_series({}, {}, 0), [])
        self.assertEqual(
            per_client_p99_99_time_series({0: []}, {}, 1),
            [{"second": 0, "p99_99_ms_by_client": {"0": None}}])

    def test_unknown_or_misaligned_reads_none(self):
        self.assertIsNone(per_client_p99_99_time_series(
            None, {0: [1_000_000]}, 3))
        self.assertIsNone(per_client_p99_99_time_series(
            {0: [0.1]}, None, 3))
        for latencies in ({}, {0: []},
                          {0: [1_000_000, 2_000_000]},
                          {0: [1_000_000], 1: [1_000_000]},
                          {0: [-1]}, {-1: [1]}):
            self.assertIsNone(per_client_p99_99_time_series(
                {0: [0.1]}, latencies, 2), latencies)

    def test_extends_past_given_seconds(self):
        series = per_client_p99_99_time_series(
            {1: [4.1]}, {1: [2_000_000]}, 2)
        self.assertEqual(len(series), 5)
        self.assertEqual(series[0]["p99_99_ms_by_client"],
                         {"1": None})
        self.assertEqual(series[4]["p99_99_ms_by_client"],
                         {"1": 2.0})


class TestPerClientP99_999TimeSeries(unittest.TestCase):
    def test_p99_999_per_client_per_second(self):
        # Client 0 in second 0: 99980 at 1 ms, 10 at 10 ms,
        # 9 at 30 ms and one 100 ms outlier (nearest-rank
        # p99.99 10.0, p99.999 30.0, max 100.0); client 1
        # in second 0: 100 at 2 ms (p99.999 2.0); a lone
        # 4 ms client-0 op in second 2 (p99.999 4.0). A
        # client that completed nothing in a second reads
        # None, not 0.0 (keys as strings for JSON), and
        # each per-client p99.999 sits between that
        # client's p99.99 and max.
        times = {0: [0.1] * 100000 + [2.3], 1: [0.5] * 100}
        latencies = {
            0: [1_000_000] * 99980 + [10_000_000] * 10
               + [30_000_000] * 9 + [100_000_000]
               + [4_000_000],
            1: [2_000_000] * 100}
        series = per_client_p99_999_time_series(
            times, latencies, 3)
        self.assertEqual(series[0]["p99_999_ms_by_client"],
                         {"0": 30.0, "1": 2.0})
        self.assertEqual(series[1]["p99_999_ms_by_client"],
                         {"0": None, "1": None})
        self.assertEqual(series[2]["p99_999_ms_by_client"],
                         {"0": 4.0, "1": None})
        p99_99s = per_client_p99_99_time_series(
            times, latencies, 3)
        maxima = per_client_max_time_series(times, latencies, 3)
        for bucket, p99_99_bucket, max_bucket in zip(
                series, p99_99s, maxima):
            for client, p99_999 in \
                    bucket["p99_999_ms_by_client"].items():
                if p99_999 is not None:
                    self.assertLessEqual(
                        p99_99_bucket["p99_99_ms_by_client"][client],
                        p99_999)
                    self.assertLessEqual(
                        p99_999,
                        max_bucket["max_ms_by_client"][client])

    def test_recorded_no_ops_reads_empty_or_none(self):
        self.assertEqual(
            per_client_p99_999_time_series({}, {}, 2),
            [{"second": 0, "p99_999_ms_by_client": {}},
             {"second": 1, "p99_999_ms_by_client": {}}])
        self.assertEqual(
            per_client_p99_999_time_series({}, {}, 0), [])
        self.assertEqual(
            per_client_p99_999_time_series({0: []}, {}, 1),
            [{"second": 0, "p99_999_ms_by_client": {"0": None}}])

    def test_unknown_or_misaligned_reads_none(self):
        self.assertIsNone(per_client_p99_999_time_series(
            None, {0: [1_000_000]}, 3))
        self.assertIsNone(per_client_p99_999_time_series(
            {0: [0.1]}, None, 3))
        for latencies in ({}, {0: []},
                          {0: [1_000_000, 2_000_000]},
                          {0: [1_000_000], 1: [1_000_000]},
                          {0: [-1]}, {-1: [1]}):
            self.assertIsNone(per_client_p99_999_time_series(
                {0: [0.1]}, latencies, 2), latencies)

    def test_extends_past_given_seconds(self):
        series = per_client_p99_999_time_series(
            {1: [4.1]}, {1: [2_000_000]}, 2)
        self.assertEqual(len(series), 5)
        self.assertEqual(series[0]["p99_999_ms_by_client"],
                         {"1": None})
        self.assertEqual(series[4]["p99_999_ms_by_client"],
                         {"1": 2.0})


class TestPerClientIqrTimeSeries(unittest.TestCase):
    def test_known_times_and_latencies(self):
        # Client 0 in second 0: 1..100 ms (p25 25.0, p75
        # 75.0, iqr 50.0, spread 99.0); client 1 in second
        # 0: 99 at 10 ms plus one 100 ms outlier (iqr 0.0
        # despite the 90.0 spread); a lone 4 ms client-0 op
        # in second 2 (iqr 0.0). A client that completed
        # nothing in a second reads None, not 0.0 (keys as
        # strings for JSON), and each per-client iqr is at
        # most that client's spread and equals its p75
        # minus its p25.
        times = {0: [0.1] * 100 + [2.3], 1: [0.5] * 100}
        latencies = {
            0: [i * 1_000_000 for i in range(1, 101)]
               + [4_000_000],
            1: [10_000_000] * 99 + [100_000_000]}
        series = per_client_iqr_time_series(times, latencies, 3)
        self.assertEqual(series[0]["iqr_ms_by_client"],
                         {"0": 50.0, "1": 0.0})
        self.assertEqual(series[1]["iqr_ms_by_client"],
                         {"0": None, "1": None})
        self.assertEqual(series[2]["iqr_ms_by_client"],
                         {"0": 0.0, "1": None})
        p75s = per_client_p75_time_series(times, latencies, 3)
        p25s = per_client_p25_time_series(times, latencies, 3)
        spreads = per_client_spread_time_series(
            times, latencies, 3)
        for bucket, p75_bucket, p25_bucket, spread_bucket \
                in zip(series, p75s, p25s, spreads):
            for client, iqr in \
                    bucket["iqr_ms_by_client"].items():
                if iqr is not None:
                    self.assertEqual(
                        iqr,
                        p75_bucket["p75_ms_by_client"][client]
                        - p25_bucket["p25_ms_by_client"][client])
                    self.assertLessEqual(
                        iqr,
                        spread_bucket["spread_ms_by_client"][client])

    def test_recorded_no_ops_reads_empty_or_none(self):
        self.assertEqual(
            per_client_iqr_time_series({}, {}, 2),
            [{"second": 0, "iqr_ms_by_client": {}},
             {"second": 1, "iqr_ms_by_client": {}}])
        self.assertEqual(per_client_iqr_time_series({}, {}, 0), [])
        self.assertEqual(
            per_client_iqr_time_series({0: []}, {}, 1),
            [{"second": 0, "iqr_ms_by_client": {"0": None}}])

    def test_unknown_or_misaligned_reads_none(self):
        self.assertIsNone(per_client_iqr_time_series(
            None, {0: [1_000_000]}, 3))
        self.assertIsNone(per_client_iqr_time_series(
            {0: [0.1]}, None, 3))
        for latencies in ({}, {0: []},
                          {0: [1_000_000, 2_000_000]},
                          {0: [1_000_000], 1: [1_000_000]},
                          {0: [-1]}, {-1: [1]}):
            self.assertIsNone(per_client_iqr_time_series(
                {0: [0.1]}, latencies, 2), latencies)

    def test_extends_past_given_seconds(self):
        series = per_client_iqr_time_series(
            {1: [4.1]}, {1: [2_000_000]}, 2)
        self.assertEqual(len(series), 5)
        self.assertEqual(series[0]["iqr_ms_by_client"],
                         {"1": None})
        self.assertEqual(series[4]["iqr_ms_by_client"],
                         {"1": 0.0})


class TestPerClientMadTimeSeries(unittest.TestCase):
    def test_known_times_and_latencies(self):
        # Client 0 in second 0: 1..100 ms (p50 50.0, mad
        # 25.0, spread 99.0); client 1 in second 0: 99 at
        # 10 ms plus one 100 ms outlier (mad 0.0 despite
        # the 90.0 spread); a lone 4 ms client-0 op in
        # second 2 (mad 0.0). A client that completed
        # nothing in a second reads None, not 0.0 (keys as
        # strings for JSON), and each per-client mad is at
        # most that client's spread that second.
        times = {0: [0.1] * 100 + [2.3], 1: [0.5] * 100}
        latencies = {
            0: [i * 1_000_000 for i in range(1, 101)]
               + [4_000_000],
            1: [10_000_000] * 99 + [100_000_000]}
        series = per_client_mad_time_series(times, latencies, 3)
        self.assertEqual(series[0]["mad_ms_by_client"],
                         {"0": 25.0, "1": 0.0})
        self.assertEqual(series[1]["mad_ms_by_client"],
                         {"0": None, "1": None})
        self.assertEqual(series[2]["mad_ms_by_client"],
                         {"0": 0.0, "1": None})
        spreads = per_client_spread_time_series(
            times, latencies, 3)
        for bucket, spread_bucket in zip(series, spreads):
            for client, mad in \
                    bucket["mad_ms_by_client"].items():
                if mad is not None:
                    self.assertGreaterEqual(mad, 0.0)
                    self.assertLessEqual(
                        mad,
                        spread_bucket["spread_ms_by_client"][client])

    def test_recorded_no_ops_reads_empty_or_none(self):
        self.assertEqual(
            per_client_mad_time_series({}, {}, 2),
            [{"second": 0, "mad_ms_by_client": {}},
             {"second": 1, "mad_ms_by_client": {}}])
        self.assertEqual(per_client_mad_time_series({}, {}, 0), [])
        self.assertEqual(
            per_client_mad_time_series({0: []}, {}, 1),
            [{"second": 0, "mad_ms_by_client": {"0": None}}])

    def test_unknown_or_misaligned_reads_none(self):
        self.assertIsNone(per_client_mad_time_series(
            None, {0: [1_000_000]}, 3))
        self.assertIsNone(per_client_mad_time_series(
            {0: [0.1]}, None, 3))
        for latencies in ({}, {0: []},
                          {0: [1_000_000, 2_000_000]},
                          {0: [1_000_000], 1: [1_000_000]},
                          {0: [-1]}, {-1: [1]}):
            self.assertIsNone(per_client_mad_time_series(
                {0: [0.1]}, latencies, 2), latencies)

    def test_extends_past_given_seconds(self):
        series = per_client_mad_time_series(
            {1: [4.1]}, {1: [2_000_000]}, 2)
        self.assertEqual(len(series), 5)
        self.assertEqual(series[0]["mad_ms_by_client"],
                         {"1": None})
        self.assertEqual(series[4]["mad_ms_by_client"],
                         {"1": 0.0})


class TestPerClientGeomeanTimeSeries(unittest.TestCase):
    def test_known_times_and_latencies(self):
        # Client 0 in second 0: 1 ms and 4 ms (geomean
        # 2.0, apart from the 2.5 mean); client 1 in
        # second 0: 2 ms and 8 ms (geomean 4.0); a lone
        # 4 ms client-0 op in second 2 (geomean 4.0). A
        # client that completed nothing in a second reads
        # None, not 0.0 (keys as strings for JSON), and
        # each per-client geomean sits between that
        # client's min and mean that second.
        times = {0: [0.1, 0.2, 2.3], 1: [0.5, 0.6]}
        latencies = {0: [1_000_000, 4_000_000, 4_000_000],
                     1: [2_000_000, 8_000_000]}
        series = per_client_geomean_time_series(
            times, latencies, 3)
        self.assertEqual(series[0]["geomean_ms_by_client"],
                         {"0": 2.0, "1": 4.0})
        self.assertEqual(series[1]["geomean_ms_by_client"],
                         {"0": None, "1": None})
        self.assertEqual(series[2]["geomean_ms_by_client"],
                         {"0": 4.0, "1": None})
        means = per_client_mean_time_series(
            times, latencies, 3)
        mins = per_client_min_time_series(
            times, latencies, 3)
        for bucket, mean_bucket, min_bucket in zip(
                series, means, mins):
            for client, geomean in \
                    bucket["geomean_ms_by_client"].items():
                if geomean is not None:
                    self.assertGreaterEqual(
                        geomean,
                        min_bucket["min_ms_by_client"][client])
                    self.assertLessEqual(
                        geomean,
                        mean_bucket["mean_ms_by_client"][client])
        # A zero sample makes that client's product (and
        # so geomean) exactly 0.0.
        zero = per_client_geomean_time_series(
            {0: [0.1, 0.2]}, {0: [0, 4_000_000]}, 1)
        self.assertEqual(zero[0]["geomean_ms_by_client"],
                         {"0": 0.0})

    def test_recorded_no_ops_reads_empty_or_none(self):
        self.assertEqual(
            per_client_geomean_time_series({}, {}, 2),
            [{"second": 0, "geomean_ms_by_client": {}},
             {"second": 1, "geomean_ms_by_client": {}}])
        self.assertEqual(
            per_client_geomean_time_series({}, {}, 0), [])
        self.assertEqual(
            per_client_geomean_time_series({0: []}, {}, 1),
            [{"second": 0,
              "geomean_ms_by_client": {"0": None}}])

    def test_unknown_or_misaligned_reads_none(self):
        self.assertIsNone(per_client_geomean_time_series(
            None, {0: [1_000_000]}, 3))
        self.assertIsNone(per_client_geomean_time_series(
            {0: [0.1]}, None, 3))
        for latencies in ({}, {0: []},
                          {0: [1_000_000, 2_000_000]},
                          {0: [1_000_000], 1: [1_000_000]},
                          {0: [-1]}, {-1: [1]}):
            self.assertIsNone(per_client_geomean_time_series(
                {0: [0.1]}, latencies, 2), latencies)

    def test_extends_past_given_seconds(self):
        series = per_client_geomean_time_series(
            {1: [4.1]}, {1: [2_000_000]}, 2)
        self.assertEqual(len(series), 5)
        self.assertEqual(series[0]["geomean_ms_by_client"],
                         {"1": None})
        self.assertEqual(series[4]["geomean_ms_by_client"],
                         {"1": 2.0})


class TestPerClientHarmonicTimeSeries(unittest.TestCase):
    def test_known_times_and_latencies(self):
        # Client 0 in second 0: 1 ms and 4 ms (harmonic
        # 1.6, below the 2.0 geomean and 2.5 mean);
        # client 1 in second 0: 2 ms and 8 ms (harmonic
        # 3.2); a lone 4 ms client-0 op in second 2
        # (harmonic 4.0). A client that completed nothing
        # in a second reads None, not 0.0 (keys as
        # strings for JSON), and each per-client harmonic
        # mean sits between that client's min and geomean
        # that second.
        times = {0: [0.1, 0.2, 2.3], 1: [0.5, 0.6]}
        latencies = {0: [1_000_000, 4_000_000, 4_000_000],
                     1: [2_000_000, 8_000_000]}
        series = per_client_harmonic_time_series(
            times, latencies, 3)
        self.assertEqual(series[0]["harmonic_ms_by_client"],
                         {"0": 1.6, "1": 3.2})
        self.assertEqual(series[1]["harmonic_ms_by_client"],
                         {"0": None, "1": None})
        self.assertEqual(series[2]["harmonic_ms_by_client"],
                         {"0": 4.0, "1": None})
        geomeans = per_client_geomean_time_series(
            times, latencies, 3)
        mins = per_client_min_time_series(
            times, latencies, 3)
        for bucket, geomean_bucket, min_bucket in zip(
                series, geomeans, mins):
            for client, harmonic in \
                    bucket["harmonic_ms_by_client"].items():
                if harmonic is not None:
                    self.assertGreaterEqual(
                        harmonic,
                        min_bucket["min_ms_by_client"][client])
                    self.assertLessEqual(
                        harmonic,
                        geomean_bucket["geomean_ms_by_client"]
                        [client] + 1e-9)
        # A zero sample makes a reciprocal infinite, so
        # that client's harmonic mean is exactly 0.0.
        zero = per_client_harmonic_time_series(
            {0: [0.1, 0.2]}, {0: [0, 4_000_000]}, 1)
        self.assertEqual(zero[0]["harmonic_ms_by_client"],
                         {"0": 0.0})

    def test_recorded_no_ops_reads_empty_or_none(self):
        self.assertEqual(
            per_client_harmonic_time_series({}, {}, 2),
            [{"second": 0, "harmonic_ms_by_client": {}},
             {"second": 1, "harmonic_ms_by_client": {}}])
        self.assertEqual(
            per_client_harmonic_time_series({}, {}, 0), [])
        self.assertEqual(
            per_client_harmonic_time_series({0: []}, {}, 1),
            [{"second": 0,
              "harmonic_ms_by_client": {"0": None}}])

    def test_unknown_or_misaligned_reads_none(self):
        self.assertIsNone(per_client_harmonic_time_series(
            None, {0: [1_000_000]}, 3))
        self.assertIsNone(per_client_harmonic_time_series(
            {0: [0.1]}, None, 3))
        for latencies in ({}, {0: []},
                          {0: [1_000_000, 2_000_000]},
                          {0: [1_000_000], 1: [1_000_000]},
                          {0: [-1]}, {-1: [1]}):
            self.assertIsNone(
                per_client_harmonic_time_series(
                    {0: [0.1]}, latencies, 2), latencies)

    def test_extends_past_given_seconds(self):
        series = per_client_harmonic_time_series(
            {1: [4.1]}, {1: [2_000_000]}, 2)
        self.assertEqual(len(series), 5)
        self.assertEqual(series[0]["harmonic_ms_by_client"],
                         {"1": None})
        self.assertEqual(series[4]["harmonic_ms_by_client"],
                         {"1": 2.0})


class TestPerClientRmsTimeSeries(unittest.TestCase):
    def test_known_times_and_latencies(self):
        # Client 0 in second 0: 1 ms and 4 ms (rms
        # sqrt(8.5), above the 2.5 mean); client 1 in
        # second 0: 2 ms and 8 ms (rms sqrt(34)); a lone
        # 4 ms client-0 op in second 2 (rms 4.0). A
        # client that completed nothing in a second reads
        # None, not 0.0 (keys as strings for JSON), and
        # each per-client rms sits between that client's
        # mean and max that second.
        times = {0: [0.1, 0.2, 2.3], 1: [0.5, 0.6]}
        latencies = {0: [1_000_000, 4_000_000, 4_000_000],
                     1: [2_000_000, 8_000_000]}
        series = per_client_rms_time_series(
            times, latencies, 3)
        self.assertEqual(series[0]["rms_ms_by_client"],
                         {"0": math.sqrt(8.5),
                          "1": math.sqrt(34.0)})
        self.assertEqual(series[1]["rms_ms_by_client"],
                         {"0": None, "1": None})
        self.assertEqual(series[2]["rms_ms_by_client"],
                         {"0": 4.0, "1": None})
        means = per_client_mean_time_series(
            times, latencies, 3)
        maxima = per_client_max_time_series(
            times, latencies, 3)
        for bucket, mean_bucket, max_bucket in zip(
                series, means, maxima):
            for client, rms in \
                    bucket["rms_ms_by_client"].items():
                if rms is not None:
                    self.assertGreaterEqual(
                        rms + 1e-9,
                        mean_bucket["mean_ms_by_client"]
                        [client])
                    self.assertLessEqual(
                        rms,
                        max_bucket["max_ms_by_client"][client])
        # A zero sample contributes nothing to the sum of
        # squares, so [0, 4] reads sqrt(8), not 0.0.
        zero = per_client_rms_time_series(
            {0: [0.1, 0.2]}, {0: [0, 4_000_000]}, 1)
        self.assertEqual(zero[0]["rms_ms_by_client"],
                         {"0": math.sqrt(8.0)})

    def test_recorded_no_ops_reads_empty_or_none(self):
        self.assertEqual(
            per_client_rms_time_series({}, {}, 2),
            [{"second": 0, "rms_ms_by_client": {}},
             {"second": 1, "rms_ms_by_client": {}}])
        self.assertEqual(
            per_client_rms_time_series({}, {}, 0), [])
        self.assertEqual(
            per_client_rms_time_series({0: []}, {}, 1),
            [{"second": 0,
              "rms_ms_by_client": {"0": None}}])

    def test_unknown_or_misaligned_reads_none(self):
        self.assertIsNone(per_client_rms_time_series(
            None, {0: [1_000_000]}, 3))
        self.assertIsNone(per_client_rms_time_series(
            {0: [0.1]}, None, 3))
        for latencies in ({}, {0: []},
                          {0: [1_000_000, 2_000_000]},
                          {0: [1_000_000], 1: [1_000_000]},
                          {0: [-1]}, {-1: [1]}):
            self.assertIsNone(
                per_client_rms_time_series(
                    {0: [0.1]}, latencies, 2), latencies)

    def test_extends_past_given_seconds(self):
        series = per_client_rms_time_series(
            {1: [4.1]}, {1: [2_000_000]}, 2)
        self.assertEqual(len(series), 5)
        self.assertEqual(series[0]["rms_ms_by_client"],
                         {"1": None})
        self.assertEqual(series[4]["rms_ms_by_client"],
                         {"1": 2.0})


class TestPerClientTrimeanTimeSeries(unittest.TestCase):
    def test_known_times_and_latencies(self):
        # Client 0 in second 0: 1, 2, 3 ms and a 100 ms
        # outlier (quartiles 1, 2, 3, trimean 2.0, far
        # below the 26.5 mean); client 1 in second 0: 2,
        # 4, 6, 8 ms (quartiles 2, 4, 6, trimean 4.0); a
        # lone 4 ms client-0 op in second 2 (trimean
        # 4.0). A client that completed nothing in a
        # second reads None, not 0.0 (keys as strings for
        # JSON), and each per-client trimean sits between
        # that client's p25 and p75.
        times = {0: [0.1, 0.2, 0.3, 0.4, 2.3],
                 1: [0.5, 0.6, 0.7, 0.8]}
        latencies = {
            0: [1_000_000, 2_000_000, 3_000_000,
                100_000_000, 4_000_000],
            1: [2_000_000, 4_000_000, 6_000_000,
                8_000_000]}
        series = per_client_trimean_time_series(
            times, latencies, 3)
        self.assertEqual(series[0]["trimean_ms_by_client"],
                         {"0": 2.0, "1": 4.0})
        self.assertEqual(series[1]["trimean_ms_by_client"],
                         {"0": None, "1": None})
        self.assertEqual(series[2]["trimean_ms_by_client"],
                         {"0": 4.0, "1": None})
        p25s = per_client_p25_time_series(times, latencies, 3)
        p75s = per_client_p75_time_series(times, latencies, 3)
        for bucket, p25_bucket, p75_bucket in zip(
                series, p25s, p75s):
            for client, value in \
                    bucket["trimean_ms_by_client"].items():
                if value is not None:
                    self.assertGreaterEqual(
                        value,
                        p25_bucket["p25_ms_by_client"][client])
                    self.assertLessEqual(
                        value,
                        p75_bucket["p75_ms_by_client"][client])
        # A zero sample is a real quartile sample:
        # [0, 4 ms] has quartiles 0, 0, 4, trimean 1.0.
        zero = per_client_trimean_time_series(
            {0: [0.1, 0.2]}, {0: [0, 4_000_000]}, 1)
        self.assertEqual(zero[0]["trimean_ms_by_client"],
                         {"0": 1.0})

    def test_recorded_no_ops_reads_empty_or_none(self):
        self.assertEqual(
            per_client_trimean_time_series({}, {}, 2),
            [{"second": 0, "trimean_ms_by_client": {}},
             {"second": 1, "trimean_ms_by_client": {}}])
        self.assertEqual(
            per_client_trimean_time_series({}, {}, 0), [])
        self.assertEqual(
            per_client_trimean_time_series({0: []}, {}, 1),
            [{"second": 0,
              "trimean_ms_by_client": {"0": None}}])

    def test_unknown_or_misaligned_reads_none(self):
        self.assertIsNone(per_client_trimean_time_series(
            None, {0: [1_000_000]}, 3))
        self.assertIsNone(per_client_trimean_time_series(
            {0: [0.1]}, None, 3))
        for latencies in ({}, {0: []},
                          {0: [1_000_000, 2_000_000]},
                          {0: [1_000_000], 1: [1_000_000]},
                          {0: [-1]}, {-1: [1]}):
            self.assertIsNone(
                per_client_trimean_time_series(
                    {0: [0.1]}, latencies, 2), latencies)

    def test_extends_past_given_seconds(self):
        series = per_client_trimean_time_series(
            {1: [4.1]}, {1: [2_000_000]}, 2)
        self.assertEqual(len(series), 5)
        self.assertEqual(series[0]["trimean_ms_by_client"],
                         {"1": None})
        self.assertEqual(series[4]["trimean_ms_by_client"],
                         {"1": 2.0})


class TestPerClientMidhingeTimeSeries(unittest.TestCase):
    def test_known_times_and_latencies(self):
        # Client 0 in second 0: 1, 2, 3 ms and a 100 ms
        # outlier (quartiles 1 and 3, midhinge 2.0, far
        # below the 26.5 mean); client 1 in second 0: 2,
        # 4, 6, 8 ms (quartiles 2 and 6, midhinge 4.0); a
        # lone 4 ms client-0 op in second 2 (midhinge
        # 4.0). A client that completed nothing in a
        # second reads None, not 0.0 (keys as strings for
        # JSON), and each per-client midhinge sits between
        # that client's p25 and p75.
        times = {0: [0.1, 0.2, 0.3, 0.4, 2.3],
                 1: [0.5, 0.6, 0.7, 0.8]}
        latencies = {
            0: [1_000_000, 2_000_000, 3_000_000,
                100_000_000, 4_000_000],
            1: [2_000_000, 4_000_000, 6_000_000,
                8_000_000]}
        series = per_client_midhinge_time_series(
            times, latencies, 3)
        self.assertEqual(series[0]["midhinge_ms_by_client"],
                         {"0": 2.0, "1": 4.0})
        self.assertEqual(series[1]["midhinge_ms_by_client"],
                         {"0": None, "1": None})
        self.assertEqual(series[2]["midhinge_ms_by_client"],
                         {"0": 4.0, "1": None})
        p25s = per_client_p25_time_series(times, latencies, 3)
        p75s = per_client_p75_time_series(times, latencies, 3)
        for bucket, p25_bucket, p75_bucket in zip(
                series, p25s, p75s):
            for client, value in \
                    bucket["midhinge_ms_by_client"].items():
                if value is not None:
                    self.assertGreaterEqual(
                        value,
                        p25_bucket["p25_ms_by_client"][client])
                    self.assertLessEqual(
                        value,
                        p75_bucket["p75_ms_by_client"][client])
        # A zero sample is a real quartile sample:
        # [0, 4 ms] has quartiles 0 and 4, midhinge 2.0.
        zero = per_client_midhinge_time_series(
            {0: [0.1, 0.2]}, {0: [0, 4_000_000]}, 1)
        self.assertEqual(zero[0]["midhinge_ms_by_client"],
                         {"0": 2.0})

    def test_recorded_no_ops_reads_empty_or_none(self):
        self.assertEqual(
            per_client_midhinge_time_series({}, {}, 2),
            [{"second": 0, "midhinge_ms_by_client": {}},
             {"second": 1, "midhinge_ms_by_client": {}}])
        self.assertEqual(
            per_client_midhinge_time_series({}, {}, 0), [])
        self.assertEqual(
            per_client_midhinge_time_series({0: []}, {}, 1),
            [{"second": 0,
              "midhinge_ms_by_client": {"0": None}}])

    def test_unknown_or_misaligned_reads_none(self):
        self.assertIsNone(per_client_midhinge_time_series(
            None, {0: [1_000_000]}, 3))
        self.assertIsNone(per_client_midhinge_time_series(
            {0: [0.1]}, None, 3))
        for latencies in ({}, {0: []},
                          {0: [1_000_000, 2_000_000]},
                          {0: [1_000_000], 1: [1_000_000]},
                          {0: [-1]}, {-1: [1]}):
            self.assertIsNone(
                per_client_midhinge_time_series(
                    {0: [0.1]}, latencies, 2), latencies)

    def test_extends_past_given_seconds(self):
        series = per_client_midhinge_time_series(
            {1: [4.1]}, {1: [2_000_000]}, 2)
        self.assertEqual(len(series), 5)
        self.assertEqual(series[0]["midhinge_ms_by_client"],
                         {"1": None})
        self.assertEqual(series[4]["midhinge_ms_by_client"],
                         {"1": 2.0})


class TestPerClientMidrangeTimeSeries(unittest.TestCase):
    def test_known_times_and_latencies(self):
        # Client 0 in second 0: 1, 2, 3 ms and a 100 ms
        # outlier (midrange (1 + 100) / 2 = 50.5, far
        # above the 2.0 midhinge); client 1 in second 0:
        # 2, 4, 6, 8 ms (midrange 5.0); a lone 4 ms
        # client-0 op in second 2 (midrange 4.0). A
        # client that completed nothing in a second reads
        # None, not 0.0 (keys as strings for JSON), and
        # each per-client midrange sits between that
        # client's min and max.
        times = {0: [0.1, 0.2, 0.3, 0.4, 2.3],
                 1: [0.5, 0.6, 0.7, 0.8]}
        latencies = {
            0: [1_000_000, 2_000_000, 3_000_000,
                100_000_000, 4_000_000],
            1: [2_000_000, 4_000_000, 6_000_000,
                8_000_000]}
        series = per_client_midrange_time_series(
            times, latencies, 3)
        self.assertEqual(series[0]["midrange_ms_by_client"],
                         {"0": 50.5, "1": 5.0})
        self.assertEqual(series[1]["midrange_ms_by_client"],
                         {"0": None, "1": None})
        self.assertEqual(series[2]["midrange_ms_by_client"],
                         {"0": 4.0, "1": None})
        mins = per_client_min_time_series(times, latencies, 3)
        maxs = per_client_max_time_series(times, latencies, 3)
        for bucket, min_bucket, max_bucket in zip(
                series, mins, maxs):
            for client, value in \
                    bucket["midrange_ms_by_client"].items():
                if value is not None:
                    self.assertGreaterEqual(
                        value,
                        min_bucket["min_ms_by_client"][client])
                    self.assertLessEqual(
                        value,
                        max_bucket["max_ms_by_client"][client])
        # A zero sample is a real extreme sample:
        # [0, 4 ms] has midrange 2.0.
        zero = per_client_midrange_time_series(
            {0: [0.1, 0.2]}, {0: [0, 4_000_000]}, 1)
        self.assertEqual(zero[0]["midrange_ms_by_client"],
                         {"0": 2.0})

    def test_recorded_no_ops_reads_empty_or_none(self):
        self.assertEqual(
            per_client_midrange_time_series({}, {}, 2),
            [{"second": 0, "midrange_ms_by_client": {}},
             {"second": 1, "midrange_ms_by_client": {}}])
        self.assertEqual(
            per_client_midrange_time_series({}, {}, 0), [])
        self.assertEqual(
            per_client_midrange_time_series({0: []}, {}, 1),
            [{"second": 0,
              "midrange_ms_by_client": {"0": None}}])

    def test_unknown_or_misaligned_reads_none(self):
        self.assertIsNone(per_client_midrange_time_series(
            None, {0: [1_000_000]}, 3))
        self.assertIsNone(per_client_midrange_time_series(
            {0: [0.1]}, None, 3))
        for latencies in ({}, {0: []},
                          {0: [1_000_000, 2_000_000]},
                          {0: [1_000_000], 1: [1_000_000]},
                          {0: [-1]}, {-1: [1]}):
            self.assertIsNone(
                per_client_midrange_time_series(
                    {0: [0.1]}, latencies, 2), latencies)

    def test_extends_past_given_seconds(self):
        series = per_client_midrange_time_series(
            {1: [4.1]}, {1: [2_000_000]}, 2)
        self.assertEqual(len(series), 5)
        self.assertEqual(series[0]["midrange_ms_by_client"],
                         {"1": None})
        self.assertEqual(series[4]["midrange_ms_by_client"],
                         {"1": 2.0})


if __name__ == "__main__":
    unittest.main()
