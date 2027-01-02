"""Latency statistics.

Latencies are collected in nanoseconds and reported in milliseconds.
Percentiles use the nearest-rank method: sort the samples, take the
value at index ceil(p/100 * n) - 1 (clamped to the last sample).
"""


def percentile(sorted_samples, p):
    """p-th percentile of an already-sorted sequence (nearest-rank)."""
    if not sorted_samples:
        raise ValueError("percentile of empty data")
    if not 0 < p <= 100:
        raise ValueError("p must be in (0, 100]")
    import math

    index = math.ceil(p / 100 * len(sorted_samples)) - 1
    return sorted_samples[max(0, min(index, len(sorted_samples) - 1))]


def median(values):
    """Median of a sequence: the middle value, or the mean of the
    two middle values for an even count."""
    if not values:
        raise ValueError("median of empty data")
    ordered = sorted(values)
    n = len(ordered)
    mid = n // 2
    if n % 2:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2


def geometric_mean(values):
    """Geometric mean of a sequence: exp of the mean of the
    logs, so a multiplicative centre reads apart from the
    arithmetic mean, which a single outlier inflates. A
    zero value makes the product (and so the mean) exactly
    0.0; a negative value has no real geometric mean and
    raises, like :func:`median` raises on empty input."""
    if not values:
        raise ValueError("geometric mean of empty data")
    if any(value < 0 for value in values):
        raise ValueError("geometric mean of negative data")
    if any(value == 0 for value in values):
        return 0.0
    import math

    return math.exp(
        sum(math.log(value) for value in values) / len(values))


def harmonic_mean(values):
    """Harmonic mean of a sequence: the reciprocal of the
    mean of the reciprocals, so a centre weighted toward
    the fastest values reads apart from the arithmetic and
    geometric means, which slower values pull up more. A
    zero value makes a reciprocal infinite, so the mean
    is exactly 0.0 in the limit; a negative value has no
    harmonic mean here and raises, like
    :func:`geometric_mean`."""
    if not values:
        raise ValueError("harmonic mean of empty data")
    if any(value < 0 for value in values):
        raise ValueError("harmonic mean of negative data")
    if any(value == 0 for value in values):
        return 0.0
    return len(values) / sum(1 / value for value in values)


def root_mean_square(values):
    """Root mean square (quadratic mean) of a sequence:
    the square root of the mean of the squares, so a
    centre weighted toward the slowest values reads
    apart from the arithmetic, geometric and harmonic
    means, which slower values pull up less. A zero
    value contributes nothing to the sum of squares; a
    negative value has no root mean square here and
    raises, like :func:`harmonic_mean`."""
    if not values:
        raise ValueError("root mean square of empty data")
    if any(value < 0 for value in values):
        raise ValueError("root mean square of negative data")
    return (sum(value * value for value in values)
            / len(values)) ** 0.5


def trimean(values):
    """Trimean of a sequence: (p25 + 2*p50 + p75) / 4
    over the nearest-rank quartiles, so a robust centre
    between the median and the quartiles reads apart
    from the arithmetic mean, which a single outlier
    inflates, and from the median alone, which ignores
    how the middle half is spread around it. Raises on
    empty input, like :func:`median`."""
    if not values:
        raise ValueError("trimean of empty data")
    ordered = sorted(values)
    return (percentile(ordered, 25)
            + 2 * percentile(ordered, 50)
            + percentile(ordered, 75)) / 4


def midhinge(values):
    """Midhinge of a sequence: (p25 + p75) / 2 over
    the nearest-rank quartiles, so a robust centre
    between the quartiles reads apart from the
    trimean, which also weights the median, and from
    the arithmetic mean, which a single outlier
    inflates. Raises on empty input, like
    :func:`median`."""
    if not values:
        raise ValueError("midhinge of empty data")
    ordered = sorted(values)
    return (percentile(ordered, 25)
            + percentile(ordered, 75)) / 2


def midrange(values):
    """Midrange of a sequence: (min + max) / 2, so
    the centre of the extremes reads apart from the
    midhinge, which centres the quartiles, and from
    the arithmetic mean, which weights every sample;
    a single outlier moves it by half its distance.
    Raises on empty input, like :func:`median`."""
    if not values:
        raise ValueError("midrange of empty data")
    return (min(values) + max(values)) / 2


def spread_summary(values):
    """Summarize the run-to-run spread of a sequence of values.

    Returns ``{"min", "median", "max", "spread", "spread_pct"}``:
    the smallest and largest values, the median, the spread
    (max - min) and the spread as a percentage of the median —
    how much the runs vary relative to their typical value, so a
    wide spread says the runs were noisy and a narrow one says
    the median is trustworthy. ``spread_pct`` is None when the
    median is 0: a percentage of nothing is meaningless, and the
    spread itself still reports. Raises on empty input, like
    :func:`median`.
    """
    if not values:
        raise ValueError("spread of empty data")
    ordered = sorted(values)
    med = median(values)
    spread = ordered[-1] - ordered[0]
    return {
        "min": ordered[0],
        "median": med,
        "max": ordered[-1],
        "spread": spread,
        "spread_pct": (spread / med * 100) if med else None,
    }


def summarize(latencies_ns):
    """Summarize a list of latencies (ns) into a dict of ms figures."""
    if not latencies_ns:
        return {
            "count": 0,
            "mean_ms": 0.0,
            "p50_ms": 0.0,
            "p95_ms": 0.0,
            "p99_ms": 0.0,
            "min_ms": 0.0,
            "max_ms": 0.0,
        }
    ordered = sorted(latencies_ns)
    n = len(ordered)
    return {
        "count": n,
        "mean_ms": sum(ordered) / n / 1_000_000,
        "p50_ms": percentile(ordered, 50) / 1_000_000,
        "p95_ms": percentile(ordered, 95) / 1_000_000,
        "p99_ms": percentile(ordered, 99) / 1_000_000,
        "min_ms": ordered[0] / 1_000_000,
        "max_ms": ordered[-1] / 1_000_000,
    }


def attribute_tail(latencies_ns, times_s, by_op, by_client, hot_ns,
                   cold_ns):
    """Attribute a high tail latency to its contributing factor.

    "Slow" ops are the ops at or above the overall p99 latency —
    the slowest ~1% when latencies are distinct, more when many ops
    tie at the p99 value. For each dimension (operation type,
    client, hot vs cold keys, time) every factor reports its p99,
    its share of all ops and its share of slow ops. A factor
    "dominates" when slow ops land on it far more often than its
    share of all ops would predict (slow share exceeds ops share by
    at least 10 percentage points) and it is genuinely slower than
    the rest of that dimension (its p99 is at least twice the p99
    of all other ops in the dimension, over at least 10 samples —
    a p99 over fewer samples is noise). The dominant factor is the
    one with the largest such excess; when none qualifies, no single
    factor dominates the tail.

    Time clustering compares the busiest second's share of slow ops
    against its share of all ops: slow ops are "clustered" when
    they are at least twice as concentrated in one second as the
    run's ops overall (concentration >= 2.0), "spread out"
    otherwise, and time dominates when at least 10 slow ops land in
    that second. A run that fits in a single second has
    concentration 1.0 by construction — there is nowhere for slow
    ops to cluster.

    Returns a dict with the overall p95/p99, the slow threshold,
    per-factor tables (``by_op``, ``by_client``, ``by_segment``),
    a ``time`` dict, the ``dominant`` factor (or None) and a
    human-readable ``finding``.
    """
    empty_time = {
        "slow_seconds": 0,
        "total_seconds": 0,
        "busiest_second": None,
        "busiest_slow_share": 0.0,
        "busiest_ops_share": 0.0,
        "concentration": 0.0,
        "verdict": "no timing data",
    }
    if not latencies_ns:
        return {
            "p99_ms": 0.0,
            "p95_ms": 0.0,
            "slow_threshold_ms": 0.0,
            "slow_ops": 0,
            "finding": "no samples to attribute",
            "dominant": None,
            "by_op": [],
            "by_client": [],
            "by_segment": [],
            "time": dict(empty_time, verdict="no samples"),
        }
    total = len(latencies_ns)
    ordered = sorted(latencies_ns)
    summary = summarize(latencies_ns)
    threshold_ns = percentile(ordered, 99)
    slow_total = sum(1 for v in latencies_ns if v >= threshold_ns)

    def excess(entry):
        return entry["slow_share"] - entry["ops_share"]

    def p99_ratio(entry_p99_ms, rest_samples):
        """Factor p99 divided by the p99 of everything else.

        None when there is nothing else to compare against (a
        dimension with a single factor); infinite when the rest is
        all zero-latency and the factor is not.
        """
        if not rest_samples:
            return None
        rest_p99 = summarize(rest_samples)["p99_ms"]
        if rest_p99 <= 0:
            return float("inf") if entry_p99_ms > 0 else None
        return entry_p99_ms / rest_p99

    def factor(label, samples, rest_samples):
        """Per-factor attribution entry, or None when empty.

        ``rest_samples`` are the latencies outside this factor in
        the same dimension, for the p99 ratio.
        """
        if not samples:
            return None
        slow = sum(1 for v in samples if v >= threshold_ns)
        entry = summarize(samples)
        return {
            "factor": label,
            "count": len(samples),
            "p99_ms": entry["p99_ms"],
            "p99_ratio": p99_ratio(entry["p99_ms"], rest_samples),
            "slow_ops": slow,
            "slow_share": slow / slow_total if slow_total else 0.0,
            "ops_share": len(samples) / total,
        }

    by_op_map = by_op or {}
    op_entries = []
    for op in ("SET", "GET", "INCR", "DEL"):
        rest = [v for other, s in by_op_map.items()
                if other != op for v in s]
        entry = factor(op, by_op_map.get(op), rest)
        if entry is not None:
            op_entries.append(entry)
    by_client_map = by_client or {}
    client_entries = []
    for index in sorted(by_client_map):
        rest = [v for other, s in by_client_map.items()
                if other != index for v in s]
        entry = factor(index, by_client_map[index], rest)
        if entry is not None:
            client_entries.append(entry)
    segment_entries = []
    for label, samples, rest in (("hot", hot_ns, cold_ns),
                                 ("cold", cold_ns, hot_ns)):
        entry = factor(label, samples, rest)
        if entry is not None:
            segment_entries.append(entry)

    time_info = dict(empty_time)
    if times_s and len(times_s) == total:
        total_seconds = max(0, int(max(times_s))) + 1
        slow_per_second = [0] * total_seconds
        ops_per_second = [0] * total_seconds
        for latency_ns, t in zip(latencies_ns, times_s):
            second = max(0, int(t))
            ops_per_second[second] += 1
            if latency_ns >= threshold_ns:
                slow_per_second[second] += 1
        busiest = max(range(total_seconds),
                      key=lambda s: (slow_per_second[s], -s))
        slow_share = (slow_per_second[busiest] / slow_total
                      if slow_total else 0.0)
        ops_share = ops_per_second[busiest] / total
        concentration = slow_share / ops_share if ops_share else 0.0
        time_info = {
            "slow_seconds": sum(1 for n in slow_per_second if n),
            "total_seconds": total_seconds,
            "busiest_second": busiest,
            "busiest_slow_share": slow_share,
            "busiest_ops_share": ops_share,
            "concentration": concentration,
            "verdict": ("clustered" if concentration >= 2.0
                        else "spread out"),
        }

    # The dominant factor is the largest significant excess across
    # all dimensions; dimensions are checked in a fixed order so a
    # tie resolves deterministically.
    candidates = []
    for entry in op_entries:
        candidates.append(("operation", entry))
    for entry in client_entries:
        candidates.append(("client", entry))
    for entry in segment_entries:
        candidates.append(("keyspace", entry))
    if time_info["verdict"] == "clustered":
        time_entry = {
            "factor": time_info["busiest_second"],
            "count": ops_per_second[time_info["busiest_second"]],
            "p99_ms": summary["p99_ms"],
            "p99_ratio": None,
            "slow_ops": slow_per_second[time_info["busiest_second"]],
            "slow_share": time_info["busiest_slow_share"],
            "ops_share": time_info["busiest_ops_share"],
            "concentration": time_info["concentration"],
        }
        candidates.append(("time", time_entry))
    dominant = None
    best_excess = 0.0
    for dimension, entry in candidates:
        if dimension == "time":
            # Time has no p99 ratio (the complement seconds hold
            # slow ops too); it qualifies on concentration plus a
            # minimum slow-op count in the busiest second.
            qualifies = (entry["slow_ops"] >= 10
                         and entry["concentration"] >= 2.0
                         and excess(entry) >= 0.10)
        else:
            qualifies = (entry["count"] >= 10
                         and excess(entry) >= 0.10
                         and entry["p99_ratio"] is not None
                         and entry["p99_ratio"] >= 2.0)
        if qualifies and excess(entry) > best_excess:
            best_excess = excess(entry)
            dominant = {
                "dimension": dimension,
                "factor": entry["factor"],
                "p99_ms": entry["p99_ms"],
                "slow_share": entry["slow_share"],
                "ops_share": entry["ops_share"],
            }
    if dominant is None:
        finding = "no single factor dominates the tail"
    elif dominant["dimension"] == "operation":
        finding = (
            f"{dominant['factor']} dominates the tail — p99 "
            f"{dominant['p99_ms']:.3f} ms vs "
            f"{summary['p99_ms']:.3f} ms overall, and "
            f"{dominant['slow_share'] * 100:.0f}% of slow ops are "
            f"{dominant['factor']} (vs "
            f"{dominant['ops_share'] * 100:.0f}% of all ops)"
        )
    elif dominant["dimension"] == "client":
        finding = (
            f"client {dominant['factor']} dominates the tail — p99 "
            f"{dominant['p99_ms']:.3f} ms vs "
            f"{summary['p99_ms']:.3f} ms overall, and "
            f"{dominant['slow_share'] * 100:.0f}% of slow ops ran on "
            f"client {dominant['factor']} (vs "
            f"{dominant['ops_share'] * 100:.0f}% of all ops)"
        )
    elif dominant["dimension"] == "keyspace":
        finding = (
            f"{dominant['factor']} keys dominate the tail — p99 "
            f"{dominant['p99_ms']:.3f} ms vs "
            f"{summary['p99_ms']:.3f} ms overall, and "
            f"{dominant['slow_share'] * 100:.0f}% of slow ops hit "
            f"{dominant['factor']} keys (vs "
            f"{dominant['ops_share'] * 100:.0f}% of all ops)"
        )
    else:
        finding = (
            "slow ops cluster in time — second "
            f"{dominant['factor']} holds "
            f"{dominant['slow_share'] * 100:.0f}% of slow ops but "
            f"only {dominant['ops_share'] * 100:.0f}% of all ops"
        )
    return {
        "p99_ms": summary["p99_ms"],
        "p95_ms": summary["p95_ms"],
        "slow_threshold_ms": threshold_ns / 1_000_000,
        "slow_ops": slow_total,
        "finding": finding,
        "dominant": dominant,
        "by_op": op_entries,
        "by_client": client_entries,
        "by_segment": segment_entries,
        "time": time_info,
    }


def time_series(latencies_ns, times_s):
    """Per-second latency buckets, to spot stalls over a run.

    ``times_s`` holds one completion time per latency, in seconds
    since the run started. Returns a list of ``{"second": int,
    "ops": int, "mean_ms": float, "max_ms": float,
    "p99_ms": float, "p95_ms": float, "p50_ms": float,
    "min_ms": float, "spread_ms": float,
    "stddev_ms": float, "p90_ms": float,
    "p75_ms": float, "p25_ms": float,
    "p10_ms": float, "p5_ms": float,
    "p1_ms": float, "p99_9_ms": float,
    "p99_99_ms": float, "p99_999_ms": float,
    "iqr_ms": float, "mad_ms": float,
    "geomean_ms": float,
    "harmonic_ms": float, "rms_ms": float,
    "trimean_ms": float,
    "midhinge_ms": float,
    "midrange_ms": float}``
    dicts, one per second from 0 through the last second
    that holds a sample. The p99, p95 and p50 are that
    second's nearest-rank 99th, 95th and 50th percentiles,
    like the overall summary's, so one outlier and a
    broadly slow second do not read the same from mean/max
    alone, the shape between the mean and the p99 reads
    per second too, and the typical (median) op reads
    apart from the tail; ``min_ms`` is that second's
    fastest op, so the floor reads apart from the typical
    op and the tail; ``spread_ms`` is that second's max
    minus min, so a second whose floor and ceiling pulled
    apart reads apart from one that merely shifted;
    ``stddev_ms`` is that second's population standard
    deviation around its mean, so samples scattered
    around the mean read apart from a single outlier
    stretching the spread; ``p90_ms`` is that second's
    nearest-rank 90th percentile, so the shape between
    the p50 and the p95 reads per second too; ``p75_ms``
    is that second's nearest-rank 75th percentile, so
    the shape between the p50 and the p90 reads per
    second too; ``p25_ms`` is that second's nearest-rank
    25th percentile, so the shape between the min and
    the p50 reads per second too; ``p10_ms`` is that
    second's nearest-rank 10th percentile, so the shape
    between the min and the p25 reads per second too;
    ``p5_ms`` is that second's nearest-rank 5th
    percentile, so the shape between the min and the
    p10 reads per second too; ``p1_ms`` is that
    second's nearest-rank 1st percentile, so the
    shape between the min and the p5 reads per
    second too; ``p99_9_ms`` is that second's
    nearest-rank 99.9th percentile, so the shape
    between the p99 and the max reads per second
    too; ``p99_99_ms`` is that second's
    nearest-rank 99.99th percentile, so the shape
    between the p99.9 and the max reads per second
    too; ``p99_999_ms`` is that second's
    nearest-rank 99.999th percentile, so the shape
    between the p99.99 and the max reads per second
    too; ``iqr_ms`` is that second's p75 minus its
    p25 (both nearest-rank, from the same samples),
    so the middle half's width reads per second apart
    from the full spread; ``mad_ms`` is that second's
    median absolute deviation — the median (middle
    value, or mean of the two middle values) of
    |latency - p50| over the same samples, with p50
    the nearest-rank median above — so a robust spread
    around the typical op reads per second apart from
    the stddev, which a single outlier inflates;
    ``geomean_ms`` is that second's geometric mean
    latency — exp of the mean of the log latencies over
    the same samples (0.0 where a sample is 0, since the
    product is then 0) — so a multiplicative centre
    reads per second apart from the arithmetic mean;
    ``harmonic_ms`` is that second's harmonic mean
    latency — the reciprocal of the mean of the
    reciprocal latencies over the same samples (0.0
    where a sample is 0, since a reciprocal is then
    infinite) — so a centre weighted toward the
    fastest ops reads per second apart from the
    arithmetic and geometric means; ``rms_ms`` is that
    second's root mean square (quadratic mean) latency
    — the square root of the mean of the squared
    latencies over the same samples — so a centre
    weighted toward the slowest ops reads per second
    apart from the arithmetic, geometric and harmonic
    means; ``trimean_ms`` is that second's trimean
    latency — (p25 + 2*p50 + p75) / 4 over the same
    samples' nearest-rank quartiles — so a robust
    centre between the median and the quartiles reads
    per second apart from the arithmetic mean, which a
    single outlier inflates; ``midhinge_ms`` is that
    second's midhinge latency — (p25 + p75) / 2 over
    the same samples' nearest-rank quartiles — so a
    robust centre between the quartiles reads per
    second apart from the trimean and the arithmetic
    mean; ``midrange_ms`` is that second's midrange
    latency — (min + max) / 2 over the same samples —
    so the centre of that second's extremes reads per
    second apart from the midhinge and the mean.
    Seconds with no ops are kept
    (ops 0, mean/max/p99/p95/p50/min/spread/stddev/p90/p75/p25/p10/p5/p1/p99.9/p99.99/p99.999/iqr/mad/geomean/harmonic/rms/trimean/midhinge/midrange 0.0):
    a stall shows up as an
    empty second
    instead of disappearing from the series.
    """
    if not latencies_ns:
        return []
    if len(latencies_ns) != len(times_s):
        raise ValueError("latencies and times must have the same length")
    last_second = max(0, int(max(times_s)))
    buckets = [{"second": s, "ops": 0, "mean_ms": 0.0,
                "max_ms": 0.0, "p99_ms": 0.0, "p95_ms": 0.0,
                "p50_ms": 0.0, "min_ms": 0.0,
                "spread_ms": 0.0, "stddev_ms": 0.0,
                "p90_ms": 0.0, "p75_ms": 0.0,
                "p25_ms": 0.0, "p10_ms": 0.0,
                "p5_ms": 0.0, "p1_ms": 0.0,
                "p99_9_ms": 0.0, "p99_99_ms": 0.0,
                "p99_999_ms": 0.0, "iqr_ms": 0.0,
                "mad_ms": 0.0, "geomean_ms": 0.0,
                "harmonic_ms": 0.0, "rms_ms": 0.0,
                "trimean_ms": 0.0, "midhinge_ms": 0.0,
                "midrange_ms": 0.0}
               for s in range(last_second + 1)]
    totals_ns = [0] * (last_second + 1)
    samples_ns = [[] for _ in range(last_second + 1)]
    for latency_ns, t in zip(latencies_ns, times_s):
        second = max(0, int(t))
        bucket = buckets[second]
        bucket["ops"] += 1
        totals_ns[second] += latency_ns
        samples_ns[second].append(latency_ns)
        ms = latency_ns / 1_000_000
        if ms > bucket["max_ms"]:
            bucket["max_ms"] = ms
    for bucket, total_ns, samples in zip(
            buckets, totals_ns, samples_ns):
        if bucket["ops"]:
            bucket["mean_ms"] = total_ns / bucket["ops"] / 1_000_000
            ordered = sorted(samples)
            bucket["p99_ms"] = (percentile(ordered, 99)
                                / 1_000_000)
            bucket["p95_ms"] = (percentile(ordered, 95)
                                / 1_000_000)
            bucket["p50_ms"] = (percentile(ordered, 50)
                                / 1_000_000)
            bucket["min_ms"] = ordered[0] / 1_000_000
            bucket["spread_ms"] = ((ordered[-1] - ordered[0])
                                   / 1_000_000)
            mean_ns = total_ns / bucket["ops"]
            variance_ns2 = (
                sum((sample - mean_ns) ** 2
                    for sample in samples) / bucket["ops"])
            bucket["stddev_ms"] = (variance_ns2 ** 0.5
                                   / 1_000_000)
            bucket["p90_ms"] = (percentile(ordered, 90)
                                / 1_000_000)
            bucket["p75_ms"] = (percentile(ordered, 75)
                                / 1_000_000)
            bucket["p25_ms"] = (percentile(ordered, 25)
                                / 1_000_000)
            bucket["p10_ms"] = (percentile(ordered, 10)
                                / 1_000_000)
            bucket["p5_ms"] = (percentile(ordered, 5)
                               / 1_000_000)
            bucket["p1_ms"] = (percentile(ordered, 1)
                               / 1_000_000)
            bucket["p99_9_ms"] = (percentile(ordered, 99.9)
                                  / 1_000_000)
            bucket["p99_99_ms"] = (percentile(ordered, 99.99)
                                   / 1_000_000)
            bucket["p99_999_ms"] = (percentile(ordered, 99.999)
                                    / 1_000_000)
            bucket["iqr_ms"] = ((percentile(ordered, 75)
                                 - percentile(ordered, 25))
                                / 1_000_000)
            p50_ns = percentile(ordered, 50)
            bucket["mad_ms"] = (
                median([abs(sample - p50_ns)
                        for sample in samples])
                / 1_000_000)
            bucket["geomean_ms"] = geometric_mean(
                [sample / 1_000_000 for sample in samples])
            bucket["harmonic_ms"] = harmonic_mean(
                [sample / 1_000_000 for sample in samples])
            bucket["rms_ms"] = root_mean_square(
                [sample / 1_000_000 for sample in samples])
            bucket["trimean_ms"] = trimean(
                [sample / 1_000_000 for sample in samples])
            bucket["midhinge_ms"] = midhinge(
                [sample / 1_000_000 for sample in samples])
            bucket["midrange_ms"] = midrange(
                [sample / 1_000_000 for sample in samples])
    return buckets


def per_op_time_series(times_by_op, n_seconds):
    """Per-second op counts per operation type.

    ``times_by_op`` maps an op name ("SET", "GET", "INCR", "DEL") to
    its successful completion times in seconds since the run
    started — the same times :func:`time_series` buckets overall,
    split by operation like :func:`per_op_error_time_series` splits
    the failures. Returns a list of ``{"second": int, "ops_by_op":
    {op: count}}`` dicts, one per second from 0 through at least
    ``n_seconds - 1``, extended past it when a recorded completion
    lands there, so the counts line up with the overall series by
    index and sum to its ``ops`` per second. Every op in the
    mapping carries a count in every bucket (0 in a second where
    it completed nothing — a stalled op, or one whose attempts all
    failed), so a recorded op reads a real 0; an empty mapping is
    a recorded run with no successful ops and reads an empty map
    per second. ``None`` — a result built before completion times
    were kept by op — returns ``None``: the per-op counts are
    unknown (n/a), not fabricated 0s. A hand-made value that is
    not a mapping of known ops to lists/tuples of finite numbers
    likewise returns ``None`` rather than a partial count.
    """
    return _per_op_time_series(times_by_op, n_seconds, "ops_by_op")


def per_op_mean_time_series(times_by_op, latencies_by_op, n_seconds):
    """Per-second mean latency (ms) per operation type.

    ``times_by_op`` maps an op name to its successful completion
    times (seconds since the run started) and ``latencies_by_op``
    maps the same op to its latencies in ns, parallel to those
    times — the same samples :func:`per_op_time_series` counts,
    averaged instead of counted. Returns a list of ``{"second":
    int, "mean_ms_by_op": {op: mean_ms or None}}`` dicts, one per
    second from 0 through at least ``n_seconds - 1``, extended
    past it when a recorded completion lands there, so the means
    line up with the overall series and the per-op counts by
    index: weighting each op's mean by its ``ops_by_op`` count
    reproduces the bucket's overall ``mean_ms``. Every op in
    ``times_by_op`` carries an entry in every bucket — ``None``
    in a second where it completed nothing, since a mean over
    no ops is undefined, not 0.000. An empty mapping is a
    recorded run with no successful ops and reads an empty map
    per second. ``None`` — a result built before completion
    times were kept by op, or whose per-op latencies do not
    line up with its per-op times (a missing/short/long list,
    samples for an op with no times, or unusable hand-made
    values) — returns ``None``: the per-op means are unknown
    (n/a), not fabricated.
    """
    return _per_op_latency_time_series(
        times_by_op, latencies_by_op, n_seconds, "mean_ms_by_op")


def per_op_max_time_series(times_by_op, latencies_by_op, n_seconds):
    """Per-second max latency (ms) per operation type.

    ``times_by_op`` maps an op name to its successful completion
    times (seconds since the run started) and ``latencies_by_op``
    maps the same op to its latencies in ns, parallel to those
    times — the same samples :func:`per_op_mean_time_series`
    averages, taking each op's slowest sample in the second
    instead. Returns a list of ``{"second": int,
    "max_ms_by_op": {op: max_ms or None}}`` dicts, one per
    second from 0 through at least ``n_seconds - 1``, extended
    past it when a recorded completion lands there, so the
    maxima line up with the overall series and the per-op
    counts by index: the largest per-op max in a second is the
    bucket's overall ``max_ms``, so a spike second names which
    op spiked. Every op in ``times_by_op`` carries an entry in
    every bucket — ``None`` in a second where it completed
    nothing, since a max over no ops is undefined, not 0.000.
    An empty mapping is a recorded run with no successful ops
    and reads an empty map per second. ``None`` — a result
    built before completion times were kept by op, or whose
    per-op latencies do not line up with its per-op times (a
    missing/short/long list, samples for an op with no times,
    or unusable hand-made values) — returns ``None``: the
    per-op maxima are unknown (n/a), not fabricated.
    """
    return _per_op_latency_time_series(
        times_by_op, latencies_by_op, n_seconds, "max_ms_by_op")


def per_op_p99_time_series(times_by_op, latencies_by_op, n_seconds):
    """Per-second p99 latency (ms) per operation type.

    ``times_by_op`` maps an op name to its successful completion
    times (seconds since the run started) and ``latencies_by_op``
    maps the same op to its latencies in ns, parallel to those
    times — the same samples :func:`per_op_mean_time_series`
    averages and :func:`per_op_max_time_series` takes the
    slowest of, taking each op's nearest-rank 99th percentile
    in the second instead (like the overall per-second
    ``p99_ms`` and the overall summary's p99). Returns a list
    of ``{"second": int, "p99_ms_by_op": {op: p99_ms or
    None}}`` dicts, one per second from 0 through at least
    ``n_seconds - 1``, extended past it when a recorded
    completion lands there, so the p99s line up with the
    overall series and the per-op counts by index: a second
    where SETs were broadly slow while GETs had one outlier
    no longer reads the same from mean/max alone. Every op
    in ``times_by_op`` carries an entry in every bucket —
    ``None`` in a second where it completed nothing, since a
    p99 over no ops is undefined, not 0.000. An empty mapping
    is a recorded run with no successful ops and reads an
    empty map per second. ``None`` — a result built before
    completion times were kept by op, or whose per-op
    latencies do not line up with its per-op times (a
    missing/short/long list, samples for an op with no times,
    or unusable hand-made values) — returns ``None``: the
    per-op p99s are unknown (n/a), not fabricated.
    """
    return _per_op_latency_time_series(
        times_by_op, latencies_by_op, n_seconds, "p99_ms_by_op")


def per_op_p95_time_series(times_by_op, latencies_by_op, n_seconds):
    """Per-second p95 latency (ms) per operation type.

    ``times_by_op`` maps an op name to its successful completion
    times (seconds since the run started) and ``latencies_by_op``
    maps the same op to its latencies in ns, parallel to those
    times — the same samples :func:`per_op_p99_time_series`
    takes the 99th percentile of, taking each op's nearest-rank
    95th percentile in the second instead (like the overall
    per-second ``p95_ms`` and the overall summary's p95).
    Returns a list of ``{"second": int, "p95_ms_by_op": {op:
    p95_ms or None}}`` dicts, one per second from 0 through at
    least ``n_seconds - 1``, extended past it when a recorded
    completion lands there, so the p95s line up with the
    overall series and the per-op counts by index: a second
    where SETs were broadly slow while GETs had one outlier
    no longer reads the same from mean/max/p99 alone, and the
    shape between each op's mean and its p99 reads per second
    too. Every op in ``times_by_op`` carries an entry in
    every bucket — ``None`` in a second where it completed
    nothing, since a p95 over no ops is undefined, not 0.000.
    An empty mapping is a recorded run with no successful ops
    and reads an empty map per second. ``None`` — a result
    built before completion times were kept by op, or whose
    per-op latencies do not line up with its per-op times (a
    missing/short/long list, samples for an op with no times,
    or unusable hand-made values) — returns ``None``: the
    per-op p95s are unknown (n/a), not fabricated.
    """
    return _per_op_latency_time_series(
        times_by_op, latencies_by_op, n_seconds, "p95_ms_by_op")


def per_op_p50_time_series(times_by_op, latencies_by_op, n_seconds):
    """Per-second p50 latency (ms) per operation type.

    ``times_by_op`` maps an op name to its successful completion
    times (seconds since the run started) and ``latencies_by_op``
    maps the same op to its latencies in ns, parallel to those
    times — the same samples :func:`per_op_p95_time_series`
    takes the 95th percentile of, taking each op's nearest-rank
    50th percentile in the second instead (like the overall
    per-second ``p50_ms`` and the overall summary's p50).
    Returns a list of ``{"second": int, "p50_ms_by_op": {op:
    p50_ms or None}}`` dicts, one per second from 0 through at
    least ``n_seconds - 1``, extended past it when a recorded
    completion lands there, so the p50s line up with the
    overall series and the per-op counts by index: a second
    where SETs' typical op slowed while GETs only spiked in
    the tail no longer reads the same from mean/max/p99/p95
    alone, and each op's typical latency reads apart from its
    tail per second too. Every op in ``times_by_op`` carries
    an entry in every bucket — ``None`` in a second where it
    completed nothing, since a p50 over no ops is undefined,
    not 0.000. An empty mapping is a recorded run with no
    successful ops and reads an empty map per second.
    ``None`` — a result built before completion times were
    kept by op, or whose per-op latencies do not line up with
    its per-op times (a missing/short/long list, samples for
    an op with no times, or unusable hand-made values) —
    returns ``None``: the per-op p50s are unknown (n/a), not
    fabricated.
    """
    return _per_op_latency_time_series(
        times_by_op, latencies_by_op, n_seconds, "p50_ms_by_op")


def per_op_min_time_series(times_by_op, latencies_by_op, n_seconds):
    """Per-second min latency (ms) per operation type.

    ``times_by_op`` maps an op name to its successful completion
    times (seconds since the run started) and ``latencies_by_op``
    maps the same op to its latencies in ns, parallel to those
    times — the same samples :func:`per_op_p50_time_series`
    takes the 50th percentile of, taking each op's fastest
    sample in the second instead (like the overall per-second
    ``min_ms``). Returns a list of ``{"second": int,
    "min_ms_by_op": {op: min_ms or None}}`` dicts, one per
    second from 0 through at least ``n_seconds - 1``, extended
    past it when a recorded completion lands there, so the
    minima line up with the overall series and the per-op
    counts by index: the smallest per-op min in a second is
    the bucket's overall ``min_ms``, so a second where SETs'
    fastest op slowed while GETs stayed fast no longer reads
    as uniform speed, and each op's floor reads apart from
    its typical op and tail per second too. Every op in
    ``times_by_op`` carries an entry in every bucket —
    ``None`` in a second where it completed nothing, since a
    min over no ops is undefined, not 0.000. An empty mapping
    is a recorded run with no successful ops and reads an
    empty map per second. ``None`` — a result built before
    completion times were kept by op, or whose per-op
    latencies do not line up with its per-op times (a
    missing/short/long list, samples for an op with no
    times, or unusable hand-made values) — returns ``None``:
    the per-op minima are unknown (n/a), not fabricated.
    """
    return _per_op_latency_time_series(
        times_by_op, latencies_by_op, n_seconds, "min_ms_by_op")


def per_op_spread_time_series(times_by_op, latencies_by_op,
                              n_seconds):
    """Per-second latency spread (ms) per operation type.

    ``times_by_op`` maps an op name to its successful completion
    times (seconds since the run started) and ``latencies_by_op``
    maps the same op to its latencies in ns, parallel to those
    times — the same samples :func:`per_op_min_time_series`
    takes the fastest of and :func:`per_op_max_time_series`
    takes the slowest of, taking each op's max minus min in
    the second instead (like the overall per-second
    ``spread_ms``). Returns a list of ``{"second": int,
    "spread_ms_by_op": {op: spread_ms or None}}`` dicts, one
    per second from 0 through at least ``n_seconds - 1``,
    extended past it when a recorded completion lands there,
    so the spreads line up with the overall series and the
    per-op counts by index: a second where SETs' floor and
    ceiling pulled apart while GETs stayed tight no longer
    reads as uniform widening, and each op's spread is its
    per-op max minus its per-op min that second (a single op
    reads 0.0). Every op in ``times_by_op`` carries an entry
    in every bucket — ``None`` in a second where it completed
    nothing, since a spread over no ops is undefined, not
    0.000. An empty mapping is a recorded run with no
    successful ops and reads an empty map per second.
    ``None`` — a result built before completion times were
    kept by op, or whose per-op latencies do not line up with
    its per-op times (a missing/short/long list, samples for
    an op with no times, or unusable hand-made values) —
    returns ``None``: the per-op spreads are unknown (n/a),
    not fabricated.
    """
    return _per_op_latency_time_series(
        times_by_op, latencies_by_op, n_seconds,
        "spread_ms_by_op")

def per_op_stddev_time_series(times_by_op, latencies_by_op,
                              n_seconds):
    """Per-second latency standard deviation (ms) per op type.

    ``times_by_op`` maps an op name to its successful completion
    times (seconds since the run started) and ``latencies_by_op``
    maps the same op to its latencies in ns, parallel to those
    times — the same samples :func:`per_op_spread_time_series`
    takes the max minus min of, taking each op's population
    standard deviation around its own mean in the second
    instead (like the overall per-second ``stddev_ms``).
    Returns a list of ``{"second": int, "stddev_ms_by_op":
    {op: stddev_ms or None}}`` dicts, one per second from 0
    through at least ``n_seconds - 1``, extended past it when a
    recorded completion lands there, so the stddevs line up
    with the overall series and the per-op counts by index: a
    second where SET samples scatter around their mean while
    GETs stay tight (or carry one outlier stretching their
    spread) no longer reads as uniform jitter, and each op's
    stddev is at most half its spread that second (a single op
    reads 0.0). Every op in ``times_by_op`` carries an entry in
    every bucket — ``None`` in a second where it completed
    nothing, since a stddev over no ops is undefined, not
    0.000. An empty mapping is a recorded run with no
    successful ops and reads an empty map per second. ``None``
    — a result built before completion times were kept by op,
    or whose per-op latencies do not line up with its per-op
    times (a missing/short/long list, samples for an op with
    no times, or unusable hand-made values) — returns
    ``None``: the per-op stddevs are unknown (n/a), not
    fabricated.
    """
    return _per_op_latency_time_series(
        times_by_op, latencies_by_op, n_seconds,
        "stddev_ms_by_op")


def per_op_p90_time_series(times_by_op, latencies_by_op,
                           n_seconds):
    """Per-second p90 latency (ms) per operation type.

    ``times_by_op`` maps an op name to its successful completion
    times (seconds since the run started) and ``latencies_by_op``
    maps the same op to its latencies in ns, parallel to those
    times — the same samples :func:`per_op_p95_time_series`
    takes the 95th percentile of, taking each op's nearest-rank
    90th percentile in the second instead (like the overall
    per-second ``p90_ms``). Returns a list of ``{"second": int,
    "p90_ms_by_op": {op: p90_ms or None}}`` dicts, one per
    second from 0 through at least ``n_seconds - 1``, extended
    past it when a recorded completion lands there, so the p90s
    line up with the overall series and the per-op counts by
    index: a second where SETs' shape between the p50 and the
    p95 moved while GETs stayed put no longer reads as uniform,
    and each op's p90 sits between its p50 and its p95 that
    second. Every op in ``times_by_op`` carries an entry in
    every bucket — ``None`` in a second where it completed
    nothing, since a p90 over no ops is undefined, not 0.000.
    An empty mapping is a recorded run with no successful ops
    and reads an empty map per second. ``None`` — a result
    built before completion times were kept by op, or whose
    per-op latencies do not line up with its per-op times (a
    missing/short/long list, samples for an op with no times,
    or unusable hand-made values) — returns ``None``: the
    per-op p90s are unknown (n/a), not fabricated.
    """
    return _per_op_latency_time_series(
        times_by_op, latencies_by_op, n_seconds, "p90_ms_by_op")


def per_op_p75_time_series(times_by_op, latencies_by_op,
                           n_seconds):
    """Per-second p75 latency (ms) per operation type.

    ``times_by_op`` maps an op name to its successful completion
    times (seconds since the run started) and ``latencies_by_op``
    maps the same op to its latencies in ns, parallel to those
    times — the same samples :func:`per_op_p90_time_series`
    takes the 90th percentile of, taking each op's nearest-rank
    75th percentile in the second instead (like the overall
    per-second ``p75_ms``). Returns a list of ``{"second": int,
    "p75_ms_by_op": {op: p75_ms or None}}`` dicts, one per
    second from 0 through at least ``n_seconds - 1``, extended
    past it when a recorded completion lands there, so the p75s
    line up with the overall series and the per-op counts by
    index: a second where SETs' shape between the p50 and the
    p90 moved while GETs stayed put no longer reads as uniform,
    and each op's p75 sits between its p50 and its p90 that
    second. Every op in ``times_by_op`` carries an entry in
    every bucket — ``None`` in a second where it completed
    nothing, since a p75 over no ops is undefined, not 0.000.
    An empty mapping is a recorded run with no successful ops
    and reads an empty map per second. ``None`` — a result
    built before completion times were kept by op, or whose
    per-op latencies do not line up with its per-op times (a
    missing/short/long list, samples for an op with no times,
    or unusable hand-made values) — returns ``None``: the
    per-op p75s are unknown (n/a), not fabricated.
    """
    return _per_op_latency_time_series(
        times_by_op, latencies_by_op, n_seconds, "p75_ms_by_op")


def per_op_p25_time_series(times_by_op, latencies_by_op,
                           n_seconds):
    """Per-second p25 latency (ms) per operation type.

    ``times_by_op`` maps an op name to its successful completion
    times (seconds since the run started) and ``latencies_by_op``
    maps the same op to its latencies in ns, parallel to those
    times — the same samples :func:`per_op_p75_time_series`
    takes the 75th percentile of, taking each op's nearest-rank
    25th percentile in the second instead (like the overall
    per-second ``p25_ms``). Returns a list of ``{"second": int,
    "p25_ms_by_op": {op: p25_ms or None}}`` dicts, one per
    second from 0 through at least ``n_seconds - 1``, extended
    past it when a recorded completion lands there, so the p25s
    line up with the overall series and the per-op counts by
    index: a second where SETs' shape between the min and the
    p50 moved while GETs stayed put no longer reads as uniform,
    and each op's p25 sits between its min and its p50 that
    second. Every op in ``times_by_op`` carries an entry in
    every bucket — ``None`` in a second where it completed
    nothing, since a p25 over no ops is undefined, not 0.000.
    An empty mapping is a recorded run with no successful ops
    and reads an empty map per second. ``None`` — a result
    built before completion times were kept by op, or whose
    per-op latencies do not line up with its per-op times (a
    missing/short/long list, samples for an op with no times,
    or unusable hand-made values) — returns ``None``: the
    per-op p25s are unknown (n/a), not fabricated.
    """
    return _per_op_latency_time_series(
        times_by_op, latencies_by_op, n_seconds, "p25_ms_by_op")


def per_op_p10_time_series(times_by_op, latencies_by_op,
                           n_seconds):
    """Per-second p10 latency (ms) per operation type.

    ``times_by_op`` maps an op name to its successful completion
    times (seconds since the run started) and ``latencies_by_op``
    maps the same op to its latencies in ns, parallel to those
    times — the same samples :func:`per_op_p25_time_series`
    takes the 25th percentile of, taking each op's nearest-rank
    10th percentile in the second instead (like the overall
    per-second ``p10_ms``). Returns a list of ``{"second": int,
    "p10_ms_by_op": {op: p10_ms or None}}`` dicts, one per
    second from 0 through at least ``n_seconds - 1``, extended
    past it when a recorded completion lands there, so the p10s
    line up with the overall series and the per-op counts by
    index: a second where SETs' shape between the min and the
    p25 moved while GETs stayed put no longer reads as uniform,
    and each op's p10 sits between its min and its p25 that
    second. Every op in ``times_by_op`` carries an entry in
    every bucket — ``None`` in a second where it completed
    nothing, since a p10 over no ops is undefined, not 0.000.
    An empty mapping is a recorded run with no successful ops
    and reads an empty map per second. ``None`` — a result
    built before completion times were kept by op, or whose
    per-op latencies do not line up with its per-op times (a
    missing/short/long list, samples for an op with no times,
    or unusable hand-made values) — returns ``None``: the
    per-op p10s are unknown (n/a), not fabricated.
    """
    return _per_op_latency_time_series(
        times_by_op, latencies_by_op, n_seconds, "p10_ms_by_op")


def per_op_p5_time_series(times_by_op, latencies_by_op,
                          n_seconds):
    """Per-second p5 latency (ms) per operation type.

    ``times_by_op`` maps an op name to its successful completion
    times (seconds since the run started) and ``latencies_by_op``
    maps the same op to its latencies in ns, parallel to those
    times — the same samples :func:`per_op_p10_time_series`
    takes the 10th percentile of, taking each op's nearest-rank
    5th percentile in the second instead (like the overall
    per-second ``p5_ms``). Returns a list of ``{"second": int,
    "p5_ms_by_op": {op: p5_ms or None}}`` dicts, one per
    second from 0 through at least ``n_seconds - 1``, extended
    past it when a recorded completion lands there, so the p5s
    line up with the overall series and the per-op counts by
    index: a second where SETs' shape between the min and the
    p10 moved while GETs stayed put no longer reads as uniform,
    and each op's p5 sits between its min and its p10 that
    second. Every op in ``times_by_op`` carries an entry in
    every bucket — ``None`` in a second where it completed
    nothing, since a p5 over no ops is undefined, not 0.000.
    An empty mapping is a recorded run with no successful ops
    and reads an empty map per second. ``None`` — a result
    built before completion times were kept by op, or whose
    per-op latencies do not line up with its per-op times (a
    missing/short/long list, samples for an op with no times,
    or unusable hand-made values) — returns ``None``: the
    per-op p5s are unknown (n/a), not fabricated.
    """
    return _per_op_latency_time_series(
        times_by_op, latencies_by_op, n_seconds, "p5_ms_by_op")

def per_op_p1_time_series(times_by_op, latencies_by_op,
                          n_seconds):
    """Per-second p1 latency (ms) per operation type.

    ``times_by_op`` maps an op name to its successful completion
    times (seconds since the run started) and ``latencies_by_op``
    maps the same op to its latencies in ns, parallel to those
    times — the same samples :func:`per_op_p5_time_series`
    takes the 5th percentile of, taking each op's nearest-rank
    1st percentile in the second instead (like the overall
    per-second ``p1_ms``). Returns a list of ``{"second": int,
    "p1_ms_by_op": {op: p1_ms or None}}`` dicts, one per
    second from 0 through at least ``n_seconds - 1``, extended
    past it when a recorded completion lands there, so the p1s
    line up with the overall series and the per-op counts by
    index: a second where SETs' shape between the min and the
    p5 moved while GETs stayed put no longer reads as uniform,
    and each op's p1 sits between its min and its p5 that
    second. Every op in ``times_by_op`` carries an entry in
    every bucket — ``None`` in a second where it completed
    nothing, since a p1 over no ops is undefined, not 0.000.
    An empty mapping is a recorded run with no successful ops
    and reads an empty map per second. ``None`` — a result
    built before completion times were kept by op, or whose
    per-op latencies do not line up with its per-op times (a
    missing/short/long list, samples for an op with no times,
    or unusable hand-made values) — returns ``None``: the
    per-op p1s are unknown (n/a), not fabricated.
    """
    return _per_op_latency_time_series(
        times_by_op, latencies_by_op, n_seconds, "p1_ms_by_op")

def per_op_p99_9_time_series(times_by_op, latencies_by_op,
                             n_seconds):
    """Per-second p99.9 latency (ms) per operation type.

    ``times_by_op`` maps an op name to its successful completion
    times (seconds since the run started) and ``latencies_by_op``
    maps the same op to its latencies in ns, parallel to those
    times — the same samples :func:`per_op_p99_time_series`
    takes the 99th percentile of, taking each op's nearest-rank
    99.9th percentile in the second instead (like the overall
    per-second ``p99_9_ms``). Returns a list of ``{"second": int,
    "p99_9_ms_by_op": {op: p99_9_ms or None}}`` dicts, one per
    second from 0 through at least ``n_seconds - 1``, extended
    past it when a recorded completion lands there, so the
    p99.9s line up with the overall series and the per-op counts
    by index: a second where SETs' shape between the p99 and the
    max moved while GETs stayed put no longer reads as uniform,
    and each op's p99.9 sits between its p99 and its max that
    second. Every op in ``times_by_op`` carries an entry in
    every bucket — ``None`` in a second where it completed
    nothing, since a p99.9 over no ops is undefined, not 0.000.
    An empty mapping is a recorded run with no successful ops
    and reads an empty map per second. ``None`` — a result
    built before completion times were kept by op, or whose
    per-op latencies do not line up with its per-op times (a
    missing/short/long list, samples for an op with no times,
    or unusable hand-made values) — returns ``None``: the
    per-op p99.9s are unknown (n/a), not fabricated.
    """
    return _per_op_latency_time_series(
        times_by_op, latencies_by_op, n_seconds,
        "p99_9_ms_by_op")

def per_op_p99_99_time_series(times_by_op, latencies_by_op,
                              n_seconds):
    """Per-second p99.99 latency (ms) per operation type.

    ``times_by_op`` maps an op name to its successful completion
    times (seconds since the run started) and ``latencies_by_op``
    maps the same op to its latencies in ns, parallel to those
    times — the same samples :func:`per_op_p99_9_time_series`
    takes the 99.9th percentile of, taking each op's nearest-rank
    99.99th percentile in the second instead (like the overall
    per-second ``p99_99_ms``). Returns a list of ``{"second": int,
    "p99_99_ms_by_op": {op: p99_99_ms or None}}`` dicts, one per
    second from 0 through at least ``n_seconds - 1``, extended
    past it when a recorded completion lands there, so the
    p99.99s line up with the overall series and the per-op counts
    by index: a second where SETs' shape between the p99.9 and the
    max moved while GETs stayed put no longer reads as uniform,
    and each op's p99.99 sits between its p99.9 and its max that
    second. Every op in ``times_by_op`` carries an entry in
    every bucket — ``None`` in a second where it completed
    nothing, since a p99.99 over no ops is undefined, not 0.000.
    An empty mapping is a recorded run with no successful ops
    and reads an empty map per second. ``None`` — a result
    built before completion times were kept by op, or whose
    per-op latencies do not line up with its per-op times (a
    missing/short/long list, samples for an op with no times,
    or unusable hand-made values) — returns ``None``: the
    per-op p99.99s are unknown (n/a), not fabricated.
    """
    return _per_op_latency_time_series(
        times_by_op, latencies_by_op, n_seconds,
        "p99_99_ms_by_op")

def per_op_p99_999_time_series(times_by_op, latencies_by_op,
                               n_seconds):
    """Per-second p99.999 latency (ms) per operation type.

    ``times_by_op`` maps an op name to its successful completion
    times (seconds since the run started) and ``latencies_by_op``
    maps the same op to its latencies in ns, parallel to those
    times — the same samples :func:`per_op_p99_99_time_series`
    takes the 99.99th percentile of, taking each op's nearest-rank
    99.999th percentile in the second instead (like the overall
    per-second ``p99_999_ms``). Returns a list of ``{"second": int,
    "p99_999_ms_by_op": {op: p99_999_ms or None}}`` dicts, one per
    second from 0 through at least ``n_seconds - 1``, extended
    past it when a recorded completion lands there, so the
    p99.999s line up with the overall series and the per-op counts
    by index: a second where SETs' shape between the p99.99 and the
    max moved while GETs stayed put no longer reads as uniform,
    and each op's p99.999 sits between its p99.99 and its max that
    second. Every op in ``times_by_op`` carries an entry in
    every bucket — ``None`` in a second where it completed
    nothing, since a p99.999 over no ops is undefined, not 0.000.
    An empty mapping is a recorded run with no successful ops
    and reads an empty map per second. ``None`` — a result
    built before completion times were kept by op, or whose
    per-op latencies do not line up with its per-op times (a
    missing/short/long list, samples for an op with no times,
    or unusable hand-made values) — returns ``None``: the
    per-op p99.999s are unknown (n/a), not fabricated.
    """
    return _per_op_latency_time_series(
        times_by_op, latencies_by_op, n_seconds,
        "p99_999_ms_by_op")


def per_op_iqr_time_series(times_by_op, latencies_by_op,
                           n_seconds):
    """Per-second interquartile range (ms) per operation type.

    ``times_by_op`` maps an op name to its successful completion
    times (seconds since the run started) and ``latencies_by_op``
    maps the same op to its latencies in ns, parallel to those
    times — the same samples :func:`per_op_p75_time_series`
    and :func:`per_op_p25_time_series` take the quartiles of,
    taking each op's p75 minus its p25 in the second instead
    (like the overall per-second ``iqr_ms``). Returns a list of
    ``{"second": int, "iqr_ms_by_op": {op: iqr_ms or None}}``
    dicts, one per second from 0 through at least
    ``n_seconds - 1``, extended past it when a recorded
    completion lands there, so the IQRs line up with the
    overall series and the per-op counts by index: a second
    where SETs' middle half widened while GETs stayed tight
    no longer reads as uniform widening, and each op's IQR
    is at most its spread that second (a single op reads
    0.0). Every op in ``times_by_op`` carries an entry in
    every bucket — ``None`` in a second where it completed
    nothing, since an IQR over no ops is undefined, not
    0.000. An empty mapping is a recorded run with no
    successful ops and reads an empty map per second.
    ``None`` — a result built before completion times were
    kept by op, or whose per-op latencies do not line up
    with its per-op times (a missing/short/long list,
    samples for an op with no times, or unusable hand-made
    values) — returns ``None``: the per-op IQRs are unknown
    (n/a), not fabricated.
    """
    return _per_op_latency_time_series(
        times_by_op, latencies_by_op, n_seconds,
        "iqr_ms_by_op")


def per_op_mad_time_series(times_by_op, latencies_by_op,
                           n_seconds):
    """Per-second median absolute deviation (ms) per op type.

    ``times_by_op`` maps an op name to its successful completion
    times (seconds since the run started) and ``latencies_by_op``
    maps the same op to its latencies in ns, parallel to those
    times — the same samples :func:`per_op_p50_time_series`
    takes the median of, taking the median of
    |latency - that op's p50| in the second instead (like the
    overall per-second ``mad_ms``, with p50 the nearest-rank
    median). Returns a list of
    ``{"second": int, "mad_ms_by_op": {op: mad_ms or None}}``
    dicts, one per second from 0 through at least
    ``n_seconds - 1``, extended past it when a recorded
    completion lands there, so the MADs line up with the
    overall series and the per-op counts by index: a second
    where SETs' robust spread widened while GETs stayed tight
    no longer reads as uniform widening, and each op's MAD
    is at most its spread that second (a single op reads
    0.0). Every op in ``times_by_op`` carries an entry in
    every bucket — ``None`` in a second where it completed
    nothing, since a MAD over no ops is undefined, not
    0.000. An empty mapping is a recorded run with no
    successful ops and reads an empty map per second.
    ``None`` — a result built before completion times were
    kept by op, or whose per-op latencies do not line up
    with its per-op times (a missing/short/long list,
    samples for an op with no times, or unusable hand-made
    values) — returns ``None``: the per-op MADs are unknown
    (n/a), not fabricated.
    """
    return _per_op_latency_time_series(
        times_by_op, latencies_by_op, n_seconds,
        "mad_ms_by_op")


def per_op_geomean_time_series(times_by_op, latencies_by_op,
                               n_seconds):
    """Per-second geometric mean latency (ms) per op type.

    ``times_by_op`` maps an op name to its successful completion
    times (seconds since the run started) and ``latencies_by_op``
    maps the same op to its latencies in ns, parallel to those
    times — the same samples :func:`per_op_mean_time_series`
    averages arithmetically, taking each op's geometric mean
    (exp of the mean of its log latencies) in the second
    instead (like the overall per-second ``geomean_ms``;
    0.0 where a sample is 0, since the product is then 0).
    Returns a list of ``{"second": int, "geomean_ms_by_op":
    {op: geomean_ms or None}}`` dicts, one per second from 0
    through at least ``n_seconds - 1``, extended past it when
    a recorded completion lands there, so the geomeans line
    up with the overall series and the per-op counts by
    index: a second where SETs' multiplicative centre moved
    while GETs stayed put no longer reads as uniform, and
    each op's geomean sits between its min and its mean that
    second. Every op in ``times_by_op`` carries an entry in
    every bucket — ``None`` in a second where it completed
    nothing, since a geomean over no ops is undefined, not
    0.000. An empty mapping is a recorded run with no
    successful ops and reads an empty map per second.
    ``None`` — a result built before completion times were
    kept by op, or whose per-op latencies do not line up
    with its per-op times (a missing/short/long list,
    samples for an op with no times, or unusable hand-made
    values) — returns ``None``: the per-op geomeans are
    unknown (n/a), not fabricated.
    """
    return _per_op_latency_time_series(
        times_by_op, latencies_by_op, n_seconds,
        "geomean_ms_by_op")


def per_op_harmonic_time_series(times_by_op, latencies_by_op,
                                n_seconds):
    """Per-second harmonic mean latency (ms) per op type.

    ``times_by_op`` maps an op name to its successful completion
    times (seconds since the run started) and ``latencies_by_op``
    maps the same op to its latencies in ns, parallel to those
    times — the same samples :func:`per_op_mean_time_series`
    averages arithmetically, taking each op's harmonic mean
    (the reciprocal of the mean of its reciprocal latencies)
    in the second instead (like the overall per-second
    ``harmonic_ms``; 0.0 where a sample is 0, since a
    reciprocal is then infinite). Returns a list of
    ``{"second": int, "harmonic_ms_by_op":
    {op: harmonic_ms or None}}`` dicts, one per second from 0
    through at least ``n_seconds - 1``, extended past it when
    a recorded completion lands there, so the harmonic means
    line up with the overall series and the per-op counts by
    index: a second where SETs' fastest-weighted centre moved
    while GETs stayed put no longer reads as uniform, and
    each op's harmonic mean sits between its min and its
    geomean that second. Every op in ``times_by_op`` carries
    an entry in every bucket — ``None`` in a second where it
    completed nothing, since a harmonic mean over no ops is
    undefined, not 0.000. An empty mapping is a recorded run
    with no successful ops and reads an empty map per second.
    ``None`` — a result built before completion times were
    kept by op, or whose per-op latencies do not line up
    with its per-op times (a missing/short/long list,
    samples for an op with no times, or unusable hand-made
    values) — returns ``None``: the per-op harmonic means
    are unknown (n/a), not fabricated.
    """
    return _per_op_latency_time_series(
        times_by_op, latencies_by_op, n_seconds,
        "harmonic_ms_by_op")


def per_op_rms_time_series(times_by_op, latencies_by_op,
                           n_seconds):
    """Per-second RMS (quadratic mean) latency (ms) per op.

    ``times_by_op`` maps an op name to its successful completion
    times (seconds since the run started) and ``latencies_by_op``
    maps the same op to its latencies in ns, parallel to those
    times — the same samples :func:`per_op_mean_time_series`
    averages arithmetically, taking each op's root mean square
    (the square root of the mean of its squared latencies) in
    the second instead (like the overall per-second
    ``rms_ms``; a zero sample contributes nothing to the sum
    of squares). Returns a list of ``{"second": int,
    "rms_ms_by_op": {op: rms_ms or None}}`` dicts, one per
    second from 0 through at least ``n_seconds - 1``, extended
    past it when a recorded completion lands there, so the
    root mean squares line up with the overall series and the
    per-op counts by index: a second where SETs'
    slowest-weighted centre moved while GETs stayed put no
    longer reads as uniform, and each op's root mean square
    sits between its mean and its max that second. Every op
    in ``times_by_op`` carries an entry in every bucket —
    ``None`` in a second where it completed nothing, since a
    root mean square over no ops is undefined, not 0.000. An
    empty mapping is a recorded run with no successful ops
    and reads an empty map per second. ``None`` — a result
    built before completion times were kept by op, or whose
    per-op latencies do not line up with its per-op times (a
    missing/short/long list, samples for an op with no times,
    or unusable hand-made values) — returns ``None``: the
    per-op root mean squares are unknown (n/a), not
    fabricated.
    """
    return _per_op_latency_time_series(
        times_by_op, latencies_by_op, n_seconds,
        "rms_ms_by_op")


def per_op_trimean_time_series(times_by_op, latencies_by_op,
                               n_seconds):
    """Per-second trimean latency (ms) per op.

    ``times_by_op`` maps an op name to its successful completion
    times (seconds since the run started) and ``latencies_by_op``
    maps the same op to its latencies in ns, parallel to those
    times — the same samples :func:`per_op_mean_time_series`
    averages arithmetically, taking each op's trimean
    ((p25 + 2*p50 + p75) / 4 over its nearest-rank quartiles)
    in the second instead (like the overall per-second
    ``trimean_ms``). Returns a list of ``{"second": int,
    "trimean_ms_by_op": {op: trimean_ms or None}}`` dicts, one
    per second from 0 through at least ``n_seconds - 1``,
    extended past it when a recorded completion lands there,
    so the trimeans line up with the overall series and the
    per-op counts by index: a second where SETs' robust centre
    moved while GETs stayed put no longer reads as uniform,
    and each op's trimean sits between its p25 and p75 that
    second, apart from its mean, which a single outlier
    inflates. Every op in ``times_by_op`` carries an entry in
    every bucket — ``None`` in a second where it completed
    nothing, since a trimean over no ops is undefined, not
    0.000. An empty mapping is a recorded run with no
    successful ops and reads an empty map per second.
    ``None`` — a result built before completion times were
    kept by op, or whose per-op latencies do not line up
    with its per-op times (a missing/short/long list, samples
    for an op with no times, or unusable hand-made values) —
    returns ``None``: the per-op trimeans are unknown (n/a),
    not fabricated.
    """
    return _per_op_latency_time_series(
        times_by_op, latencies_by_op, n_seconds,
        "trimean_ms_by_op")


def per_op_midhinge_time_series(times_by_op, latencies_by_op,
                                n_seconds):
    """Per-second midhinge latency (ms) per op.

    ``times_by_op`` maps an op name to its successful completion
    times (seconds since the run started) and ``latencies_by_op``
    maps the same op to its latencies in ns, parallel to those
    times — the same samples :func:`per_op_mean_time_series`
    averages arithmetically, taking each op's midhinge
    ((p25 + p75) / 2 over its nearest-rank quartiles)
    in the second instead (like the overall per-second
    ``midhinge_ms``). Returns a list of ``{"second": int,
    "midhinge_ms_by_op": {op: midhinge_ms or None}}`` dicts, one
    per second from 0 through at least ``n_seconds - 1``,
    extended past it when a recorded completion lands there,
    so the midhinges line up with the overall series and the
    per-op counts by index: a second where SETs' robust centre
    moved while GETs stayed put no longer reads as uniform,
    and each op's midhinge sits between its p25 and p75 that
    second, apart from its trimean, which also weights the
    median, and its mean, which a single outlier inflates.
    Every op in ``times_by_op`` carries an entry in
    every bucket — ``None`` in a second where it completed
    nothing, since a midhinge over no ops is undefined, not
    0.000. An empty mapping is a recorded run with no
    successful ops and reads an empty map per second.
    ``None`` — a result built before completion times were
    kept by op, or whose per-op latencies do not line up
    with its per-op times (a missing/short/long list, samples
    for an op with no times, or unusable hand-made values) —
    returns ``None``: the per-op midhinges are unknown (n/a),
    not fabricated.
    """
    return _per_op_latency_time_series(
        times_by_op, latencies_by_op, n_seconds,
        "midhinge_ms_by_op")


def per_op_midrange_time_series(times_by_op, latencies_by_op,
                                n_seconds):
    """Per-second midrange latency (ms) per op.

    ``times_by_op`` maps an op name to its successful completion
    times (seconds since the run started) and ``latencies_by_op``
    maps the same op to its latencies in ns, parallel to those
    times — the same samples :func:`per_op_mean_time_series`
    averages arithmetically, taking each op's midrange
    ((min + max) / 2 over its samples) in the second instead
    (like the overall per-second ``midrange_ms``). Returns a
    list of ``{"second": int,
    "midrange_ms_by_op": {op: midrange_ms or None}}`` dicts, one
    per second from 0 through at least ``n_seconds - 1``,
    extended past it when a recorded completion lands there,
    so the midranges line up with the overall series and the
    per-op counts by index: a second where SETs' extremes
    centred elsewhere while GETs stayed put no longer reads as
    uniform, and each op's midrange is the centre of its
    extremes that second, apart from its midhinge, which
    centres its quartiles, and its mean, which a single
    outlier inflates by less. Every op in ``times_by_op``
    carries an entry in every bucket — ``None`` in a second
    where it completed nothing, since a midrange over no ops
    is undefined, not 0.000. An empty mapping is a recorded
    run with no successful ops and reads an empty map per
    second. ``None`` — a result built before completion times
    were kept by op, or whose per-op latencies do not line up
    with its per-op times (a missing/short/long list, samples
    for an op with no times, or unusable hand-made values) —
    returns ``None``: the per-op midranges are unknown (n/a),
    not fabricated.
    """
    return _per_op_latency_time_series(
        times_by_op, latencies_by_op, n_seconds,
        "midrange_ms_by_op")


def _per_op_latency_time_series(times_by_op, latencies_by_op,
                                n_seconds, key):
    """Shared bucketing for the per-op latency series.

    ``key`` is ``"mean_ms_by_op"``, ``"max_ms_by_op"``,
    ``"p99_ms_by_op"``, ``"p95_ms_by_op"``,
    ``"p50_ms_by_op"``, ``"min_ms_by_op"``,
    ``"spread_ms_by_op"``, ``"stddev_ms_by_op"``,
    ``"p90_ms_by_op"``, ``"p75_ms_by_op"``,
    ``"p25_ms_by_op"``, ``"p10_ms_by_op"``,
    ``"p5_ms_by_op"``, ``"p1_ms_by_op"``,
    ``"p99_9_ms_by_op"``, ``"p99_99_ms_by_op"``,
    ``"p99_999_ms_by_op"``, ``"iqr_ms_by_op"``,
    ``"mad_ms_by_op"``, ``"geomean_ms_by_op"``,
    ``"harmonic_ms_by_op"``, ``"rms_ms_by_op"``,
    ``"trimean_ms_by_op"``, ``"midhinge_ms_by_op"`` or
    ``"midrange_ms_by_op"``; the
    validation
    is identical either
    way, so the splits are known or unknown together.
    """
    if not isinstance(times_by_op, dict) \
            or not isinstance(latencies_by_op, dict):
        return None
    import math

    def _numbers(values):
        return isinstance(values, (list, tuple)) and all(
            not isinstance(v, bool)
            and isinstance(v, (int, float)) and math.isfinite(v)
            for v in values)

    # Latencies for an op with no completion times cannot be
    # placed in a second; that is misalignment, not a
    # mean/max/p99/p95/p50/min/spread/stddev/p90/p75/p25/p10/p5/p1/p99.9/p99.99/p99.999/iqr/mad/geomean/harmonic/rms/trimean/midhinge/midrange.
    for op, samples in latencies_by_op.items():
        if op not in ("SET", "GET", "INCR", "DEL") \
                or not _numbers(samples) \
                or any(v < 0 for v in samples) \
                or (samples and op not in times_by_op):
            return None
    totals = {}   # op -> {second: total ns}
    counts = {}   # op -> {second: ops}
    maxima = {}   # op -> {second: max ns}
    minima = {}   # op -> {second: min ns}
    samples_by_second = {}  # op -> {second: [ns, ...]}
    n = max(0, n_seconds)
    for op, times in times_by_op.items():
        if op not in ("SET", "GET", "INCR", "DEL") \
                or not _numbers(times):
            return None
        samples = latencies_by_op.get(op, [])
        if len(samples) != len(times):
            return None
        totals[op] = {}
        counts[op] = {}
        maxima[op] = {}
        minima[op] = {}
        samples_by_second[op] = {}
        for t, latency_ns in zip(times, samples):
            second = max(0, int(t))
            totals[op][second] = totals[op].get(second, 0) + latency_ns
            counts[op][second] = counts[op].get(second, 0) + 1
            if latency_ns > maxima[op].get(second, -1):
                maxima[op][second] = latency_ns
            if second not in minima[op] \
                    or latency_ns < minima[op][second]:
                minima[op][second] = latency_ns
            samples_by_second[op].setdefault(
                second, []).append(latency_ns)
            n = max(n, second + 1)
    if key in ("p99_ms_by_op", "p95_ms_by_op", "p50_ms_by_op",
               "p90_ms_by_op", "p75_ms_by_op",
               "p25_ms_by_op", "p10_ms_by_op",
               "p5_ms_by_op", "p1_ms_by_op",
               "p99_9_ms_by_op", "p99_99_ms_by_op",
               "p99_999_ms_by_op"):
        pct = {"p99_ms_by_op": 99, "p95_ms_by_op": 95,
               "p50_ms_by_op": 50, "p90_ms_by_op": 90,
               "p75_ms_by_op": 75, "p25_ms_by_op": 25,
               "p10_ms_by_op": 10, "p5_ms_by_op": 5,
               "p1_ms_by_op": 1,
               "p99_9_ms_by_op": 99.9,
               "p99_99_ms_by_op": 99.99,
               "p99_999_ms_by_op": 99.999}[key]
        return [
            {"second": s,
             key: {
                 op: (percentile(
                          sorted(samples_by_second[op][s]), pct)
                      / 1_000_000
                      if counts[op].get(s) else None)
                 for op in totals}}
            for s in range(n)
        ]
    if key == "iqr_ms_by_op":
        def _iqr_ms(op, s):
            if not counts[op].get(s):
                return None
            ordered = sorted(samples_by_second[op][s])
            return ((percentile(ordered, 75)
                     - percentile(ordered, 25)) / 1_000_000)
        return [
            {"second": s,
             key: {op: _iqr_ms(op, s) for op in totals}}
            for s in range(n)
        ]
    if key == "geomean_ms_by_op":
        def _geomean_ms(op, s):
            if not counts[op].get(s):
                return None
            return geometric_mean(
                [sample / 1_000_000
                 for sample in samples_by_second[op][s]])
        return [
            {"second": s,
             key: {op: _geomean_ms(op, s) for op in totals}}
            for s in range(n)
        ]
    if key == "harmonic_ms_by_op":
        def _harmonic_ms(op, s):
            if not counts[op].get(s):
                return None
            return harmonic_mean(
                [sample / 1_000_000
                 for sample in samples_by_second[op][s]])
        return [
            {"second": s,
             key: {op: _harmonic_ms(op, s) for op in totals}}
            for s in range(n)
        ]
    if key == "rms_ms_by_op":
        def _rms_ms(op, s):
            if not counts[op].get(s):
                return None
            return root_mean_square(
                [sample / 1_000_000
                 for sample in samples_by_second[op][s]])
        return [
            {"second": s,
             key: {op: _rms_ms(op, s) for op in totals}}
            for s in range(n)
        ]
    if key == "trimean_ms_by_op":
        def _trimean_ms(op, s):
            if not counts[op].get(s):
                return None
            return trimean(
                [sample / 1_000_000
                 for sample in samples_by_second[op][s]])
        return [
            {"second": s,
             key: {op: _trimean_ms(op, s) for op in totals}}
            for s in range(n)
        ]
    if key == "midhinge_ms_by_op":
        def _midhinge_ms(op, s):
            if not counts[op].get(s):
                return None
            return midhinge(
                [sample / 1_000_000
                 for sample in samples_by_second[op][s]])
        return [
            {"second": s,
             key: {op: _midhinge_ms(op, s) for op in totals}}
            for s in range(n)
        ]
    if key == "midrange_ms_by_op":
        def _midrange_ms(op, s):
            if not counts[op].get(s):
                return None
            return midrange(
                [sample / 1_000_000
                 for sample in samples_by_second[op][s]])
        return [
            {"second": s,
             key: {op: _midrange_ms(op, s) for op in totals}}
            for s in range(n)
        ]
    if key == "mad_ms_by_op":
        def _mad_ms(op, s):
            if not counts[op].get(s):
                return None
            samples = samples_by_second[op][s]
            p50_ns = percentile(sorted(samples), 50)
            return (median([abs(sample - p50_ns)
                            for sample in samples])
                    / 1_000_000)
        return [
            {"second": s,
             key: {op: _mad_ms(op, s) for op in totals}}
            for s in range(n)
        ]
    if key == "stddev_ms_by_op":
        def _stddev_ms(op, s):
            if not counts[op].get(s):
                return None
            samples = samples_by_second[op][s]
            mean_ns = totals[op][s] / counts[op][s]
            variance_ns2 = (
                sum((sample - mean_ns) ** 2
                    for sample in samples) / counts[op][s])
            return variance_ns2 ** 0.5 / 1_000_000
        return [
            {"second": s,
             key: {op: _stddev_ms(op, s) for op in totals}}
            for s in range(n)
        ]
    if key == "spread_ms_by_op":
        return [
            {"second": s,
             key: {
                 op: ((maxima[op][s] - minima[op][s])
                      / 1_000_000
                      if counts[op].get(s) else None)
                 for op in totals}}
            for s in range(n)
        ]
    if key == "min_ms_by_op":
        return [
            {"second": s,
             key: {
                 op: (minima[op][s] / 1_000_000
                      if counts[op].get(s) else None)
                 for op in totals}}
            for s in range(n)
        ]
    if key == "max_ms_by_op":
        return [
            {"second": s,
             key: {
                 op: (maxima[op][s] / 1_000_000
                      if counts[op].get(s) else None)
                 for op in totals}}
            for s in range(n)
        ]
    return [
        {"second": s,
         key: {
             op: (totals[op][s] / counts[op][s] / 1_000_000
                  if counts[op].get(s) else None)
             for op in totals}}
        for s in range(n)
    ]


def error_time_series(error_times_s, n_seconds):
    """Per-second error counts from error completion times.

    ``error_times_s`` holds one completion time (seconds since the
    run started) per failed op, like the successful-op times
    :func:`time_series` buckets. Returns a list of counts, one per
    second from 0 through at least ``n_seconds - 1`` — extended
    past it when the last error lands after the last successful
    op, so a failure second after the successes end is kept
    instead of dropped. An empty list is a recorded run with no
    errors and reads 0 in every second. ``None`` — a result built
    before error times were kept — returns ``None``: the
    per-second counts are unknown (n/a), not a fabricated 0. A
    hand-made value that is not a list/tuple of finite numbers
    likewise returns ``None`` rather than a partial count.
    """
    if error_times_s is None:
        return None
    if not isinstance(error_times_s, (list, tuple)):
        return None
    import math

    seconds = []
    for t in error_times_s:
        if isinstance(t, bool) or not isinstance(t, (int, float)) \
                or not math.isfinite(t):
            return None
        seconds.append(max(0, int(t)))
    n = max(0, n_seconds)
    if seconds:
        n = max(n, max(seconds) + 1)
    counts = [0] * n
    for second in seconds:
        counts[second] += 1
    return counts


def per_op_error_time_series(error_times_by_op, n_seconds):
    """Per-second error counts per operation type.

    ``error_times_by_op`` maps an op name ("SET", "GET", "INCR",
    "DEL") to its failed ops' completion times in seconds since
    the run started — the error counterpart of the successful
    per-op times :func:`per_op_time_series` buckets. Returns a
    list of ``{"second": int, "errors_by_op": {op: count}}``
    dicts, one per second from 0 through at least
    ``n_seconds - 1``, extended past it when the last error
    lands after the last successful op, so the counts line up
    with :func:`error_time_series` by index and sum to it per
    second. Every op in the mapping carries a count in every
    bucket (0 in a second where it failed nothing), so a
    recorded op that never failed reads a real 0; an empty
    mapping is a recorded run with no errors and reads an empty
    map per second. ``None`` — a result built before error
    times were kept by op — returns ``None``: the per-op counts
    are unknown (n/a), not fabricated 0s. A hand-made value
    that is not a mapping of known ops to lists/tuples of
    finite numbers likewise returns ``None`` rather than a
    partial count.
    """
    return _per_op_time_series(
        error_times_by_op, n_seconds, "errors_by_op")


def _per_op_time_series(times_by_op, n_seconds, key):
    """Shared bucketing for the per-op op/error series."""
    if not isinstance(times_by_op, dict):
        return None
    import math

    seconds_by_op = {}
    for op, times in times_by_op.items():
        if op not in ("SET", "GET", "INCR", "DEL") \
                or not isinstance(times, (list, tuple)):
            return None
        seconds = []
        for t in times:
            if isinstance(t, bool) \
                    or not isinstance(t, (int, float)) \
                    or not math.isfinite(t):
                return None
            seconds.append(max(0, int(t)))
        seconds_by_op[op] = seconds
    n = max(0, n_seconds)
    for seconds in seconds_by_op.values():
        if seconds:
            n = max(n, max(seconds) + 1)
    buckets = [
        {"second": s, key: {op: 0 for op in seconds_by_op}}
        for s in range(n)
    ]
    for op, seconds in seconds_by_op.items():
        for second in seconds:
            buckets[second][key][op] += 1
    return buckets


def per_client_error_time_series(error_times_by_client, n_seconds):
    """Per-second error counts per client (worker thread).

    ``error_times_by_client`` maps a client index (0, 1, ...) to
    its failed ops' completion times in seconds since the run
    started — the same times :func:`error_time_series` buckets,
    split by the client that issued each op, like
    ``latencies_by_client`` splits the successful latencies.
    Returns a list of ``{"second": int, "errors_by_client":
    {client: count}}`` dicts, one per second from 0 through at
    least ``n_seconds - 1``, extended past it when the last
    error lands after the last successful op, so the counts
    line up with :func:`error_time_series` by index and sum to
    it per second. Client keys are strings (``"0"``, ``"1"``)
    so the buckets serialize to JSON unchanged. Every client in
    the mapping carries a count in every bucket (0 in a second
    where it failed nothing), so a recorded client that never
    failed reads a real 0; an empty mapping is a recorded run
    with no clients named and reads an empty map per second.
    ``None`` — a result built before error times were kept by
    client — returns ``None``: the per-client counts are
    unknown (n/a), not fabricated 0s. A hand-made value that
    is not a mapping of non-negative integer client indices to
    lists/tuples of finite numbers likewise returns ``None``
    rather than a partial count.
    """
    return _per_client_time_series(
        error_times_by_client, n_seconds, "errors_by_client")


def per_client_time_series(times_by_client, n_seconds):
    """Per-second successful-op counts per client (worker thread).

    ``times_by_client`` maps a client index (0, 1, ...) to its
    successful ops' completion times in seconds since the run
    started — the same times :func:`time_series` buckets overall,
    split by the client that issued each op, like
    ``latencies_by_client`` splits the successful latencies and
    :func:`per_client_error_time_series` splits the failures.
    Returns a list of ``{"second": int, "ops_by_client":
    {client: count}}`` dicts, one per second from 0 through at
    least ``n_seconds - 1``, extended past it when a recorded
    completion lands there, so the counts line up with the
    overall series by index and sum to its ``ops`` per second.
    Client keys are strings (``"0"``, ``"1"``) so the buckets
    serialize to JSON unchanged. Every client in the mapping
    carries a count in every bucket (0 in a second where it
    completed nothing — a stalled client, or one whose attempts
    all failed), so a recorded client reads a real 0; an empty
    mapping is a recorded run with no clients named and reads
    an empty map per second. ``None`` — a result built before
    completion times were kept by client — returns ``None``:
    the per-client counts are unknown (n/a), not fabricated 0s.
    A hand-made value that is not a mapping of non-negative
    integer client indices to lists/tuples of finite numbers
    likewise returns ``None`` rather than a partial count.
    """
    return _per_client_time_series(
        times_by_client, n_seconds, "ops_by_client")


def per_client_mean_time_series(times_by_client,
                                latencies_by_client, n_seconds):
    """Per-second mean latency (ms) per client (worker thread).

    ``times_by_client`` maps a client index (0, 1, ...) to its
    successful completion times (seconds since the run started)
    and ``latencies_by_client`` maps the same client to its
    latencies in ns, parallel to those times — the same samples
    :func:`per_client_time_series` counts, averaged instead of
    counted, like :func:`per_op_mean_time_series` averages the
    per-op samples. Returns a list of ``{"second": int,
    "mean_ms_by_client": {client: mean_ms or None}}`` dicts, one
    per second from 0 through at least ``n_seconds - 1``,
    extended past it when a recorded completion lands there, so
    the means line up with the overall series and the per-client
    counts by index: weighting each client's mean by its
    ``ops_by_client`` count reproduces the bucket's overall
    ``mean_ms``. Client keys are strings (``"0"``, ``"1"``) so
    the buckets serialize to JSON unchanged. Every client in
    ``times_by_client`` carries an entry in every bucket —
    ``None`` in a second where it completed nothing, since a
    mean over no ops is undefined, not 0.000. An empty mapping
    is a recorded run with no successful ops and reads an empty
    map per second. ``None`` — a result built before completion
    times were kept by client, or whose per-client latencies do
    not line up with its per-client times (a missing/short/long
    list, samples for a client with no times, or unusable
    hand-made values) — returns ``None``: the per-client means
    are unknown (n/a), not fabricated.
    """
    return _per_client_latency_time_series(
        times_by_client, latencies_by_client, n_seconds,
        "mean_ms_by_client")


def per_client_max_time_series(times_by_client,
                               latencies_by_client, n_seconds):
    """Per-second max latency (ms) per client (worker thread).

    ``times_by_client`` maps a client index (0, 1, ...) to its
    successful completion times (seconds since the run started)
    and ``latencies_by_client`` maps the same client to its
    latencies in ns, parallel to those times — the same samples
    :func:`per_client_mean_time_series` averages, taking each
    client's slowest sample in the second instead, like
    :func:`per_op_max_time_series` does per op. Returns a list
    of ``{"second": int, "max_ms_by_client": {client: max_ms
    or None}}`` dicts, one per second from 0 through at least
    ``n_seconds - 1``, extended past it when a recorded
    completion lands there, so the maxima line up with the
    overall series and the per-client counts by index: the
    largest per-client max in a second is the bucket's overall
    ``max_ms``, so a spike second names which client spiked.
    Client keys are strings (``"0"``, ``"1"``) so the buckets
    serialize to JSON unchanged. Every client in
    ``times_by_client`` carries an entry in every bucket —
    ``None`` in a second where it completed nothing, since a
    max over no ops is undefined, not 0.000. An empty mapping
    is a recorded run with no successful ops and reads an
    empty map per second. ``None`` — a result built before
    completion times were kept by client, or whose per-client
    latencies do not line up with its per-client times (a
    missing/short/long list, samples for a client with no
    times, or unusable hand-made values) — returns ``None``:
    the per-client maxima are unknown (n/a), not fabricated.
    """
    return _per_client_latency_time_series(
        times_by_client, latencies_by_client, n_seconds,
        "max_ms_by_client")


def per_client_p99_time_series(times_by_client,
                               latencies_by_client, n_seconds):
    """Per-second p99 latency (ms) per client (worker thread).

    ``times_by_client`` maps a client index (0, 1, ...) to its
    successful completion times (seconds since the run started)
    and ``latencies_by_client`` maps the same client to its
    latencies in ns, parallel to those times — the same samples
    :func:`per_client_mean_time_series` averages and
    :func:`per_client_max_time_series` takes the slowest of,
    taking each client's nearest-rank 99th percentile in the
    second instead (like the overall per-second ``p99_ms``,
    the per-op ``p99_ms_by_op`` and the overall summary's
    p99). Returns a list of ``{"second": int,
    "p99_ms_by_client": {client: p99_ms or None}}`` dicts, one
    per second from 0 through at least ``n_seconds - 1``,
    extended past it when a recorded completion lands there, so
    the p99s line up with the overall series and the per-client
    counts by index: a second where one client was broadly slow
    while another had one outlier no longer reads the same from
    mean/max alone. Client keys are strings (``"0"``, ``"1"``)
    so the buckets serialize to JSON unchanged. Every client in
    ``times_by_client`` carries an entry in every bucket —
    ``None`` in a second where it completed nothing, since a
    p99 over no ops is undefined, not 0.000. An empty mapping
    is a recorded run with no successful ops and reads an
    empty map per second. ``None`` — a result built before
    completion times were kept by client, or whose per-client
    latencies do not line up with its per-client times (a
    missing/short/long list, samples for a client with no
    times, or unusable hand-made values) — returns ``None``:
    the per-client p99s are unknown (n/a), not fabricated.
    """
    return _per_client_latency_time_series(
        times_by_client, latencies_by_client, n_seconds,
        "p99_ms_by_client")


def per_client_p95_time_series(times_by_client,
                               latencies_by_client, n_seconds):
    """Per-second p95 latency (ms) per client (worker thread).

    ``times_by_client`` maps a client index (0, 1, ...) to its
    successful completion times (seconds since the run started)
    and ``latencies_by_client`` maps the same client to its
    latencies in ns, parallel to those times — the same samples
    :func:`per_client_p99_time_series` takes the 99th
    percentile of, taking each client's nearest-rank 95th
    percentile in the second instead (like the overall
    per-second ``p95_ms``, the per-op ``p95_ms_by_op`` and
    the overall summary's p95). Returns a list of
    ``{"second": int, "p95_ms_by_client": {client: p95_ms or
    None}}`` dicts, one per second from 0 through at least
    ``n_seconds - 1``, extended past it when a recorded
    completion lands there, so the p95s line up with the
    overall series and the per-client counts by index: a
    second where one client was broadly slow while another
    had one outlier no longer reads the same from mean/max
    alone, and the shape between each client's mean and its
    p99 reads per second too. Client keys are strings
    (``"0"``, ``"1"``) so the buckets serialize to JSON
    unchanged. Every client in ``times_by_client`` carries
    an entry in every bucket — ``None`` in a second where
    it completed nothing, since a p95 over no ops is
    undefined, not 0.000. An empty mapping is a recorded
    run with no successful ops and reads an empty map per
    second. ``None`` — a result built before completion
    times were kept by client, or whose per-client
    latencies do not line up with its per-client times (a
    missing/short/long list, samples for a client with no
    times, or unusable hand-made values) — returns
    ``None``: the per-client p95s are unknown (n/a), not
    fabricated.
    """
    return _per_client_latency_time_series(
        times_by_client, latencies_by_client, n_seconds,
        "p95_ms_by_client")


def per_client_p50_time_series(times_by_client,
                               latencies_by_client, n_seconds):
    """Per-second p50 latency (ms) per client (worker thread).

    ``times_by_client`` maps a client index (0, 1, ...) to its
    successful completion times (seconds since the run started)
    and ``latencies_by_client`` maps the same client to its
    latencies in ns, parallel to those times — the same samples
    :func:`per_client_p95_time_series` takes the 95th
    percentile of, taking each client's nearest-rank 50th
    percentile in the second instead (like the overall
    per-second ``p50_ms``, the per-op ``p50_ms_by_op`` and
    the overall summary's p50). Returns a list of
    ``{"second": int, "p50_ms_by_client": {client: p50_ms or
    None}}`` dicts, one per second from 0 through at least
    ``n_seconds - 1``, extended past it when a recorded
    completion lands there, so the p50s line up with the
    overall series and the per-client counts by index: a
    second where one client's typical op slowed while
    another only spiked in the tail no longer reads the same
    from mean/max/p99/p95 alone, and each client's typical
    latency reads apart from its tail per second too. Client
    keys are strings (``"0"``, ``"1"``) so the buckets
    serialize to JSON unchanged. Every client in
    ``times_by_client`` carries an entry in every bucket —
    ``None`` in a second where it completed nothing, since a
    p50 over no ops is undefined, not 0.000. An empty mapping
    is a recorded run with no successful ops and reads an
    empty map per second. ``None`` — a result built before
    completion times were kept by client, or whose per-client
    latencies do not line up with its per-client times (a
    missing/short/long list, samples for a client with no
    times, or unusable hand-made values) — returns
    ``None``: the per-client p50s are unknown (n/a), not
    fabricated.
    """
    return _per_client_latency_time_series(
        times_by_client, latencies_by_client, n_seconds,
        "p50_ms_by_client")


def per_client_min_time_series(times_by_client,
                               latencies_by_client, n_seconds):
    """Per-second min latency (ms) per client (worker thread).

    ``times_by_client`` maps a client index (0, 1, ...) to its
    successful completion times (seconds since the run started)
    and ``latencies_by_client`` maps the same client to its
    latencies in ns, parallel to those times — the same samples
    :func:`per_client_p50_time_series` takes the 50th
    percentile of, taking each client's fastest sample in the
    second instead (like the overall per-second ``min_ms``
    and the per-op ``min_ms_by_op``). Returns a list of
    ``{"second": int, "min_ms_by_client": {client: min_ms or
    None}}`` dicts, one per second from 0 through at least
    ``n_seconds - 1``, extended past it when a recorded
    completion lands there, so the minima line up with the
    overall series and the per-client counts by index: the
    smallest per-client min in a second is the bucket's
    overall ``min_ms``, so a second where one client's
    fastest op slowed while another stayed fast no longer
    reads as uniform speed, and each client's floor reads
    apart from its typical op and tail per second too.
    Client keys are strings (``"0"``, ``"1"``) so the buckets
    serialize to JSON unchanged. Every client in
    ``times_by_client`` carries an entry in every bucket —
    ``None`` in a second where it completed nothing, since a
    min over no ops is undefined, not 0.000. An empty mapping
    is a recorded run with no successful ops and reads an
    empty map per second. ``None`` — a result built before
    completion times were kept by client, or whose per-client
    latencies do not line up with its per-client times (a
    missing/short/long list, samples for a client with no
    times, or unusable hand-made values) — returns
    ``None``: the per-client minima are unknown (n/a), not
    fabricated.
    """
    return _per_client_latency_time_series(
        times_by_client, latencies_by_client, n_seconds,
        "min_ms_by_client")


def per_client_spread_time_series(times_by_client,
                                  latencies_by_client,
                                  n_seconds):
    """Per-second latency spread (ms) per client (worker thread).

    ``times_by_client`` maps a client index (0, 1, ...) to its
    successful completion times (seconds since the run started)
    and ``latencies_by_client`` maps the same client to its
    latencies in ns, parallel to those times — the same samples
    :func:`per_client_min_time_series` takes the fastest of and
    :func:`per_client_max_time_series` takes the slowest of,
    taking each client's max minus min in the second instead
    (like the overall per-second ``spread_ms`` and the per-op
    ``spread_ms_by_op``). Returns a list of ``{"second": int,
    "spread_ms_by_client": {client: spread_ms or None}}``
    dicts, one per second from 0 through at least
    ``n_seconds - 1``, extended past it when a recorded
    completion lands there, so the spreads line up with the
    overall series and the per-client counts by index: a
    second where one client's floor and ceiling pulled apart
    while another stayed tight no longer reads as uniform
    widening, and each client's spread is its per-client max
    minus its per-client min that second (a single op reads
    0.0). Client keys are strings (``"0"``, ``"1"``) so the
    buckets serialize to JSON unchanged. Every client in
    ``times_by_client`` carries an entry in every bucket —
    ``None`` in a second where it completed nothing, since a
    spread over no ops is undefined, not 0.000. An empty
    mapping is a recorded run with no successful ops and
    reads an empty map per second. ``None`` — a result built
    before completion times were kept by client, or whose
    per-client latencies do not line up with its per-client
    times (a missing/short/long list, samples for a client
    with no times, or unusable hand-made values) — returns
    ``None``: the per-client spreads are unknown (n/a), not
    fabricated.
    """
    return _per_client_latency_time_series(
        times_by_client, latencies_by_client, n_seconds,
        "spread_ms_by_client")


def per_client_stddev_time_series(times_by_client,
                                  latencies_by_client,
                                  n_seconds):
    """Per-second latency stddev (ms) per client (worker thread).

    ``times_by_client`` maps a client index (0, 1, ...) to its
    successful completion times (seconds since the run started)
    and ``latencies_by_client`` maps the same client to its
    latencies in ns, parallel to those times — the same samples
    :func:`per_client_spread_time_series` takes the max minus
    min of, taking each client's population standard deviation
    around its own mean in the second instead (like the overall
    per-second ``stddev_ms`` and the per-op
    ``stddev_ms_by_op``). Returns a list of ``{"second": int,
    "stddev_ms_by_client": {client: stddev_ms or None}}``
    dicts, one per second from 0 through at least
    ``n_seconds - 1``, extended past it when a recorded
    completion lands there, so the stddevs line up with the
    overall series and the per-client counts by index: a
    second where one client's samples scatter around their
    mean while another stays tight (or carries one outlier
    stretching its spread) no longer reads as uniform jitter,
    and each client's stddev is at most half its spread that
    second (a single op reads 0.0). Client keys are strings
    (``"0"``, ``"1"``) so the buckets serialize to JSON
    unchanged. Every client in ``times_by_client`` carries an
    entry in every bucket — ``None`` in a second where it
    completed nothing, since a stddev over no ops is
    undefined, not 0.000. An empty mapping is a recorded run
    with no successful ops and reads an empty map per second.
    ``None`` — a result built before completion times were
    kept by client, or whose per-client latencies do not line
    up with its per-client times (a missing/short/long list,
    samples for a client with no times, or unusable hand-made
    values) — returns ``None``: the per-client stddevs are
    unknown (n/a), not fabricated.
    """
    return _per_client_latency_time_series(
        times_by_client, latencies_by_client, n_seconds,
        "stddev_ms_by_client")


def per_client_p90_time_series(times_by_client,
                               latencies_by_client, n_seconds):
    """Per-second p90 latency (ms) per client (worker thread).

    ``times_by_client`` maps a client index (0, 1, ...) to its
    successful completion times (seconds since the run started)
    and ``latencies_by_client`` maps the same client to its
    latencies in ns, parallel to those times — the same samples
    :func:`per_client_p95_time_series` takes the 95th
    percentile of, taking each client's nearest-rank 90th
    percentile in the second instead (like the overall
    per-second ``p90_ms`` and the per-op ``p90_ms_by_op``).
    Returns a list of ``{"second": int,
    "p90_ms_by_client": {client: p90_ms or None}}`` dicts, one
    per second from 0 through at least ``n_seconds - 1``,
    extended past it when a recorded completion lands there,
    so the p90s line up with the overall series and the
    per-client counts by index: a second where one client's
    shape between the p50 and the p95 moved while another
    stayed put no longer reads as uniform, and each client's
    p90 sits between its p50 and its p95 that second. Client
    keys are strings (``"0"``, ``"1"``) so the buckets
    serialize to JSON unchanged. Every client in
    ``times_by_client`` carries an entry in every bucket —
    ``None`` in a second where it completed nothing, since a
    p90 over no ops is undefined, not 0.000. An empty mapping
    is a recorded run with no successful ops and reads an
    empty map per second. ``None`` — a result built before
    completion times were kept by client, or whose per-client
    latencies do not line up with its per-client times (a
    missing/short/long list, samples for a client with no
    times, or unusable hand-made values) — returns ``None``:
    the per-client p90s are unknown (n/a), not fabricated.
    """
    return _per_client_latency_time_series(
        times_by_client, latencies_by_client, n_seconds,
        "p90_ms_by_client")


def per_client_p75_time_series(times_by_client,
                               latencies_by_client, n_seconds):
    """Per-second p75 latency (ms) per client (worker thread).

    ``times_by_client`` maps a client index (0, 1, ...) to its
    successful completion times (seconds since the run started)
    and ``latencies_by_client`` maps the same client to its
    latencies in ns, parallel to those times — the same samples
    :func:`per_client_p90_time_series` takes the 90th
    percentile of, taking each client's nearest-rank 75th
    percentile in the second instead (like the overall
    per-second ``p75_ms`` and the per-op ``p75_ms_by_op``).
    Returns a list of ``{"second": int,
    "p75_ms_by_client": {client: p75_ms or None}}`` dicts, one
    per second from 0 through at least ``n_seconds - 1``,
    extended past it when a recorded completion lands there,
    so the p75s line up with the overall series and the
    per-client counts by index: a second where one client's
    shape between the p50 and the p90 moved while another
    stayed put no longer reads as uniform, and each client's
    p75 sits between its p50 and its p90 that second. Client
    keys are strings (``"0"``, ``"1"``) so the buckets
    serialize to JSON unchanged. Every client in
    ``times_by_client`` carries an entry in every bucket —
    ``None`` in a second where it completed nothing, since a
    p75 over no ops is undefined, not 0.000. An empty mapping
    is a recorded run with no successful ops and reads an
    empty map per second. ``None`` — a result built before
    completion times were kept by client, or whose per-client
    latencies do not line up with its per-client times (a
    missing/short/long list, samples for a client with no
    times, or unusable hand-made values) — returns ``None``:
    the per-client p75s are unknown (n/a), not fabricated.
    """
    return _per_client_latency_time_series(
        times_by_client, latencies_by_client, n_seconds,
        "p75_ms_by_client")


def per_client_p25_time_series(times_by_client,
                               latencies_by_client, n_seconds):
    """Per-second p25 latency (ms) per client (worker thread).

    ``times_by_client`` maps a client index (0, 1, ...) to its
    successful completion times (seconds since the run started)
    and ``latencies_by_client`` maps the same client to its
    latencies in ns, parallel to those times — the same samples
    :func:`per_client_p75_time_series` takes the 75th
    percentile of, taking each client's nearest-rank 25th
    percentile in the second instead (like the overall
    per-second ``p25_ms`` and the per-op ``p25_ms_by_op``).
    Returns a list of ``{"second": int,
    "p25_ms_by_client": {client: p25_ms or None}}`` dicts, one
    per second from 0 through at least ``n_seconds - 1``,
    extended past it when a recorded completion lands there,
    so the p25s line up with the overall series and the
    per-client counts by index: a second where one client's
    shape between the min and the p50 moved while another
    stayed put no longer reads as uniform, and each client's
    p25 sits between its min and its p50 that second. Client
    keys are strings (``"0"``, ``"1"``) so the buckets
    serialize to JSON unchanged. Every client in
    ``times_by_client`` carries an entry in every bucket —
    ``None`` in a second where it completed nothing, since a
    p25 over no ops is undefined, not 0.000. An empty mapping
    is a recorded run with no successful ops and reads an
    empty map per second. ``None`` — a result built before
    completion times were kept by client, or whose per-client
    latencies do not line up with its per-client times (a
    missing/short/long list, samples for a client with no
    times, or unusable hand-made values) — returns ``None``:
    the per-client p25s are unknown (n/a), not fabricated.
    """
    return _per_client_latency_time_series(
        times_by_client, latencies_by_client, n_seconds,
        "p25_ms_by_client")


def per_client_p10_time_series(times_by_client,
                               latencies_by_client, n_seconds):
    """Per-second p10 latency (ms) per client (worker thread).

    ``times_by_client`` maps a client index (0, 1, ...) to its
    successful completion times (seconds since the run started)
    and ``latencies_by_client`` maps the same client to its
    latencies in ns, parallel to those times — the same samples
    :func:`per_client_p25_time_series` takes the 25th
    percentile of, taking each client's nearest-rank 10th
    percentile in the second instead (like the overall
    per-second ``p10_ms`` and the per-op ``p10_ms_by_op``).
    Returns a list of ``{"second": int,
    "p10_ms_by_client": {client: p10_ms or None}}`` dicts, one
    per second from 0 through at least ``n_seconds - 1``,
    extended past it when a recorded completion lands there,
    so the p10s line up with the overall series and the
    per-client counts by index: a second where one client's
    shape between the min and the p25 moved while another
    stayed put no longer reads as uniform, and each client's
    p10 sits between its min and its p25 that second. Client
    keys are strings (``"0"``, ``"1"``) so the buckets
    serialize to JSON unchanged. Every client in
    ``times_by_client`` carries an entry in every bucket —
    ``None`` in a second where it completed nothing, since a
    p10 over no ops is undefined, not 0.000. An empty mapping
    is a recorded run with no successful ops and reads an
    empty map per second. ``None`` — a result built before
    completion times were kept by client, or whose per-client
    latencies do not line up with its per-client times (a
    missing/short/long list, samples for a client with no
    times, or unusable hand-made values) — returns ``None``:
    the per-client p10s are unknown (n/a), not fabricated.
    """
    return _per_client_latency_time_series(
        times_by_client, latencies_by_client, n_seconds,
        "p10_ms_by_client")


def per_client_p5_time_series(times_by_client,
                              latencies_by_client, n_seconds):
    """Per-second p5 latency (ms) per client (worker thread).

    ``times_by_client`` maps a client index (0, 1, ...) to its
    successful completion times (seconds since the run started)
    and ``latencies_by_client`` maps the same client to its
    latencies in ns, parallel to those times — the same samples
    :func:`per_client_p10_time_series` takes the 10th
    percentile of, taking each client's nearest-rank 5th
    percentile in the second instead (like the overall
    per-second ``p5_ms`` and the per-op ``p5_ms_by_op``).
    Returns a list of ``{"second": int,
    "p5_ms_by_client": {client: p5_ms or None}}`` dicts, one
    per second from 0 through at least ``n_seconds - 1``,
    extended past it when a recorded completion lands there,
    so the p5s line up with the overall series and the
    per-client counts by index: a second where one client's
    shape between the min and the p10 moved while another
    stayed put no longer reads as uniform, and each client's
    p5 sits between its min and its p10 that second. Client
    keys are strings (``"0"``, ``"1"``) so the buckets
    serialize to JSON unchanged. Every client in
    ``times_by_client`` carries an entry in every bucket —
    ``None`` in a second where it completed nothing, since a
    p5 over no ops is undefined, not 0.000. An empty mapping
    is a recorded run with no successful ops and reads an
    empty map per second. ``None`` — a result built before
    completion times were kept by client, or whose per-client
    latencies do not line up with its per-client times (a
    missing/short/long list, samples for a client with no
    times, or unusable hand-made values) — returns ``None``:
    the per-client p5s are unknown (n/a), not fabricated.
    """
    return _per_client_latency_time_series(
        times_by_client, latencies_by_client, n_seconds,
        "p5_ms_by_client")



def per_client_p1_time_series(times_by_client,
                              latencies_by_client, n_seconds):
    """Per-second p1 latency (ms) per client (worker thread).

    ``times_by_client`` maps a client index (0, 1, ...) to its
    successful completion times (seconds since the run started)
    and ``latencies_by_client`` maps the same client to its
    latencies in ns, parallel to those times — the same samples
    :func:`per_client_p5_time_series` takes the 5th
    percentile of, taking each client's nearest-rank 1st
    percentile in the second instead (like the overall
    per-second ``p1_ms`` and the per-op ``p1_ms_by_op``).
    Returns a list of ``{"second": int,
    "p1_ms_by_client": {client: p1_ms or None}}`` dicts, one
    per second from 0 through at least ``n_seconds - 1``,
    extended past it when a recorded completion lands there,
    so the p1s line up with the overall series and the
    per-client counts by index: a second where one client's
    shape between the min and the p5 moved while another
    stayed put no longer reads as uniform, and each client's
    p1 sits between its min and its p5 that second. Client
    keys are strings (``"0"``, ``"1"``) so the buckets
    serialize to JSON unchanged. Every client in
    ``times_by_client`` carries an entry in every bucket —
    ``None`` in a second where it completed nothing, since a
    p1 over no ops is undefined, not 0.000. An empty mapping
    is a recorded run with no successful ops and reads an
    empty map per second. ``None`` — a result built before
    completion times were kept by client, or whose per-client
    latencies do not line up with its per-client times (a
    missing/short/long list, samples for a client with no
    times, or unusable hand-made values) — returns ``None``:
    the per-client p1s are unknown (n/a), not fabricated.
    """
    return _per_client_latency_time_series(
        times_by_client, latencies_by_client, n_seconds,
        "p1_ms_by_client")


def per_client_p99_9_time_series(times_by_client,
                                 latencies_by_client, n_seconds):
    """Per-second p99.9 latency (ms) per client (worker thread).

    ``times_by_client`` maps a client index (0, 1, ...) to its
    successful completion times (seconds since the run started)
    and ``latencies_by_client`` maps the same client to its
    latencies in ns, parallel to those times — the same samples
    :func:`per_client_p99_time_series` takes the 99th
    percentile of, taking each client's nearest-rank 99.9th
    percentile in the second instead (like the overall
    per-second ``p99_9_ms`` and the per-op
    ``p99_9_ms_by_op``). Returns a list of ``{"second": int,
    "p99_9_ms_by_client": {client: p99_9_ms or None}}`` dicts,
    one per second from 0 through at least ``n_seconds - 1``,
    extended past it when a recorded completion lands there,
    so the p99.9s line up with the overall series and the
    per-client counts by index: a second where one client's
    shape between its p99 and its max moved while another
    stayed put no longer reads as uniform, and each client's
    p99.9 sits between its p99 and its max that second. Client
    keys are strings (``"0"``, ``"1"``) so the buckets
    serialize to JSON unchanged. Every client in
    ``times_by_client`` carries an entry in every bucket —
    ``None`` in a second where it completed nothing, since a
    p99.9 over no ops is undefined, not 0.000. An empty mapping
    is a recorded run with no successful ops and reads an
    empty map per second. ``None`` — a result built before
    completion times were kept by client, or whose per-client
    latencies do not line up with its per-client times (a
    missing/short/long list, samples for a client with no
    times, or unusable hand-made values) — returns ``None``:
    the per-client p99.9s are unknown (n/a), not fabricated.
    """
    return _per_client_latency_time_series(
        times_by_client, latencies_by_client, n_seconds,
        "p99_9_ms_by_client")


def per_client_p99_99_time_series(times_by_client,
                                  latencies_by_client, n_seconds):
    """Per-second p99.99 latency (ms) per client (worker thread).

    ``times_by_client`` maps a client index (0, 1, ...) to its
    successful completion times (seconds since the run started)
    and ``latencies_by_client`` maps the same client to its
    latencies in ns, parallel to those times — the same samples
    :func:`per_client_p99_9_time_series` takes the 99.9th
    percentile of, taking each client's nearest-rank 99.99th
    percentile in the second instead (like the overall
    per-second ``p99_99_ms`` and the per-op
    ``p99_99_ms_by_op``). Returns a list of ``{"second": int,
    "p99_99_ms_by_client": {client: p99_99_ms or None}}``
    dicts, one per second from 0 through at least
    ``n_seconds - 1``, extended past it when a recorded
    completion lands there, so the p99.99s line up with the
    overall series and the per-client counts by index: a
    second where one client's shape between its p99.9 and
    its max moved while another stayed put no longer reads
    as uniform, and each client's p99.99 sits between its
    p99.9 and its max that second. Client keys are strings
    (``"0"``, ``"1"``) so the buckets serialize to JSON
    unchanged. Every client in ``times_by_client`` carries
    an entry in every bucket — ``None`` in a second where it
    completed nothing, since a p99.99 over no ops is
    undefined, not 0.000. An empty mapping is a recorded run
    with no successful ops and reads an empty map per
    second. ``None`` — a result built before completion
    times were kept by client, or whose per-client
    latencies do not line up with its per-client times (a
    missing/short/long list, samples for a client with no
    times, or unusable hand-made values) — returns
    ``None``: the per-client p99.99s are unknown (n/a), not
    fabricated.
    """
    return _per_client_latency_time_series(
        times_by_client, latencies_by_client, n_seconds,
        "p99_99_ms_by_client")


def per_client_p99_999_time_series(times_by_client,
                                   latencies_by_client, n_seconds):
    """Per-second p99.999 latency (ms) per client (worker thread).

    ``times_by_client`` maps a client index (0, 1, ...) to its
    successful completion times (seconds since the run started)
    and ``latencies_by_client`` maps the same client to its
    latencies in ns, parallel to those times — the same samples
    :func:`per_client_p99_99_time_series` takes the 99.99th
    percentile of, taking each client's nearest-rank 99.999th
    percentile in the second instead (like the overall
    per-second ``p99_999_ms`` and the per-op
    ``p99_999_ms_by_op``). Returns a list of ``{"second": int,
    "p99_999_ms_by_client": {client: p99_999_ms or None}}``
    dicts, one per second from 0 through at least
    ``n_seconds - 1``, extended past it when a recorded
    completion lands there, so the p99.999s line up with the
    overall series and the per-client counts by index: a
    second where one client's shape between its p99.99 and
    its max moved while another stayed put no longer reads
    as uniform, and each client's p99.999 sits between its
    p99.99 and its max that second. Client keys are strings
    (``"0"``, ``"1"``) so the buckets serialize to JSON
    unchanged. Every client in ``times_by_client`` carries
    an entry in every bucket — ``None`` in a second where it
    completed nothing, since a p99.999 over no ops is
    undefined, not 0.000. An empty mapping is a recorded run
    with no successful ops and reads an empty map per
    second. ``None`` — a result built before completion
    times were kept by client, or whose per-client
    latencies do not line up with its per-client times (a
    missing/short/long list, samples for a client with no
    times, or unusable hand-made values) — returns
    ``None``: the per-client p99.999s are unknown (n/a), not
    fabricated.
    """
    return _per_client_latency_time_series(
        times_by_client, latencies_by_client, n_seconds,
        "p99_999_ms_by_client")


def per_client_iqr_time_series(times_by_client,
                               latencies_by_client, n_seconds):
    """Per-second interquartile range (ms) per client.

    ``times_by_client`` maps a client index (0, 1, ...) to its
    successful completion times (seconds since the run started)
    and ``latencies_by_client`` maps the same client to its
    latencies in ns, parallel to those times — the same samples
    :func:`per_client_p75_time_series` and
    :func:`per_client_p25_time_series` take the quartiles of,
    taking each client's p75 minus its p25 in the second
    instead (like the overall per-second ``iqr_ms`` and the
    per-op ``iqr_ms_by_op``). Returns a list of
    ``{"second": int, "iqr_ms_by_client": {client: iqr_ms or
    None}}`` dicts, one per second from 0 through at least
    ``n_seconds - 1``, extended past it when a recorded
    completion lands there, so the IQRs line up with the
    overall series and the per-client counts by index: a
    second where one client's middle half widened while
    another stayed tight no longer reads as uniform widening,
    and each client's IQR is at most its spread that second
    (a single op reads 0.0). Client keys are strings
    (``"0"``, ``"1"``) so the buckets serialize to JSON
    unchanged. Every client in ``times_by_client`` carries an
    entry in every bucket — ``None`` in a second where it
    completed nothing, since an IQR over no ops is undefined,
    not 0.000. An empty mapping is a recorded run with no
    successful ops and reads an empty map per second.
    ``None`` — a result built before completion times were
    kept by client, or whose per-client latencies do not line
    up with its per-client times (a missing/short/long list,
    samples for a client with no times, or unusable hand-made
    values) — returns ``None``: the per-client IQRs are
    unknown (n/a), not fabricated.
    """
    return _per_client_latency_time_series(
        times_by_client, latencies_by_client, n_seconds,
        "iqr_ms_by_client")


def per_client_mad_time_series(times_by_client,
                               latencies_by_client, n_seconds):
    """Per-second median absolute deviation (ms) per client.

    ``times_by_client`` maps a client index (0, 1, ...) to its
    successful completion times (seconds since the run started)
    and ``latencies_by_client`` maps the same client to its
    latencies in ns, parallel to those times — the same samples
    :func:`per_client_p50_time_series` takes the median of,
    taking the median of |latency - that client's p50| in the
    second instead (like the overall per-second ``mad_ms`` and
    the per-op ``mad_ms_by_op``, with p50 the nearest-rank
    median). Returns a list of
    ``{"second": int, "mad_ms_by_client": {client: mad_ms or
    None}}`` dicts, one per second from 0 through at least
    ``n_seconds - 1``, extended past it when a recorded
    completion lands there, so the MADs line up with the
    overall series and the per-client counts by index: a
    second where one client's robust spread widened while
    another stayed tight no longer reads as uniform widening,
    and each client's MAD is at most its spread that second
    (a single op reads 0.0). Client keys are strings
    (``"0"``, ``"1"``) so the buckets serialize to JSON
    unchanged. Every client in ``times_by_client`` carries an
    entry in every bucket — ``None`` in a second where it
    completed nothing, since a MAD over no ops is undefined,
    not 0.000. An empty mapping is a recorded run with no
    successful ops and reads an empty map per second.
    ``None`` — a result built before completion times were
    kept by client, or whose per-client latencies do not line
    up with its per-client times (a missing/short/long list,
    samples for a client with no times, or unusable hand-made
    values) — returns ``None``: the per-client MADs are
    unknown (n/a), not fabricated.
    """
    return _per_client_latency_time_series(
        times_by_client, latencies_by_client, n_seconds,
        "mad_ms_by_client")


def per_client_geomean_time_series(times_by_client,
                                   latencies_by_client,
                                   n_seconds):
    """Per-second geometric mean latency (ms) per client.

    ``times_by_client`` maps a client index (0, 1, ...) to its
    successful completion times (seconds since the run started)
    and ``latencies_by_client`` maps the same client to its
    latencies in ns, parallel to those times — the same samples
    :func:`per_client_mean_time_series` averages
    arithmetically, taking each client's geometric mean (exp
    of the mean of its log latencies) in the second instead
    (like the overall per-second ``geomean_ms`` and the
    per-op ``geomean_ms_by_op``; 0.0 where a sample is 0,
    since the product is then 0). Returns a list of
    ``{"second": int, "geomean_ms_by_client": {client:
    geomean_ms or None}}`` dicts, one per second from 0
    through at least ``n_seconds - 1``, extended past it when
    a recorded completion lands there, so the geomeans line
    up with the overall series and the per-client counts by
    index: a second where one client's multiplicative centre
    moved while another stayed put no longer reads as
    uniform, and each client's geomean sits between its min
    and its mean that second. Client keys are strings
    (``"0"``, ``"1"``) so the buckets serialize to JSON
    unchanged. Every client in ``times_by_client`` carries an
    entry in every bucket — ``None`` in a second where it
    completed nothing, since a geomean over no ops is
    undefined, not 0.000. An empty mapping is a recorded run
    with no successful ops and reads an empty map per second.
    ``None`` — a result built before completion times were
    kept by client, or whose per-client latencies do not line
    up with its per-client times (a missing/short/long list,
    samples for a client with no times, or unusable hand-made
    values) — returns ``None``: the per-client geomeans are
    unknown (n/a), not fabricated.
    """
    return _per_client_latency_time_series(
        times_by_client, latencies_by_client, n_seconds,
        "geomean_ms_by_client")


def per_client_harmonic_time_series(times_by_client,
                                    latencies_by_client,
                                    n_seconds):
    """Per-second harmonic mean latency (ms) per client.

    ``times_by_client`` maps a client index (0, 1, ...) to its
    successful completion times (seconds since the run started)
    and ``latencies_by_client`` maps the same client to its
    latencies in ns, parallel to those times — the same samples
    :func:`per_client_mean_time_series` averages
    arithmetically, taking each client's harmonic mean (the
    reciprocal of the mean of its reciprocal latencies) in
    the second instead (like the overall per-second
    ``harmonic_ms`` and the per-op ``harmonic_ms_by_op``;
    0.0 where a sample is 0, since a reciprocal is then
    infinite). Returns a list of
    ``{"second": int, "harmonic_ms_by_client": {client:
    harmonic_ms or None}}`` dicts, one per second from 0
    through at least ``n_seconds - 1``, extended past it when
    a recorded completion lands there, so the harmonic means
    line up with the overall series and the per-client counts
    by index: a second where one client's fastest-weighted
    centre moved while another stayed put no longer reads as
    uniform, and each client's harmonic mean sits between
    its min and its geomean that second. Client keys are
    strings (``"0"``, ``"1"``) so the buckets serialize to
    JSON unchanged. Every client in ``times_by_client``
    carries an entry in every bucket — ``None`` in a second
    where it completed nothing, since a harmonic mean over
    no ops is undefined, not 0.000. An empty mapping is a
    recorded run with no successful ops and reads an empty
    map per second. ``None`` — a result built before
    completion times were kept by client, or whose
    per-client latencies do not line up with its per-client
    times (a missing/short/long list, samples for a client
    with no times, or unusable hand-made values) — returns
    ``None``: the per-client harmonic means are unknown
    (n/a), not fabricated.
    """
    return _per_client_latency_time_series(
        times_by_client, latencies_by_client, n_seconds,
        "harmonic_ms_by_client")


def per_client_rms_time_series(times_by_client,
                               latencies_by_client,
                               n_seconds):
    """Per-second RMS (quadratic mean) latency (ms) per client.

    ``times_by_client`` maps a client index (0, 1, ...) to its
    successful completion times (seconds since the run started)
    and ``latencies_by_client`` maps the same client to its
    latencies in ns, parallel to those times — the same samples
    :func:`per_client_mean_time_series` averages
    arithmetically, taking each client's root mean square
    (the square root of the mean of its squared latencies) in
    the second instead (like the overall per-second
    ``rms_ms`` and the per-op ``rms_ms_by_op``; a zero sample
    contributes nothing to the sum of squares). Returns a list
    of ``{"second": int, "rms_ms_by_client": {client:
    rms_ms or None}}`` dicts, one per second from 0 through at
    least ``n_seconds - 1``, extended past it when a recorded
    completion lands there, so the root mean squares line up
    with the overall series and the per-client counts by
    index: a second where one client's slowest-weighted
    centre moved while another stayed put no longer reads as
    uniform, and each client's root mean square sits between
    its mean and its max that second. Client keys are strings
    (``"0"``, ``"1"``) so the buckets serialize to JSON
    unchanged. Every client in ``times_by_client`` carries an
    entry in every bucket — ``None`` in a second where it
    completed nothing, since a root mean square over no ops
    is undefined, not 0.000. An empty mapping is a recorded
    run with no successful ops and reads an empty map per
    second. ``None`` — a result built before completion times
    were kept by client, or whose per-client latencies do not
    line up with its per-client times (a missing/short/long
    list, samples for a client with no times, or unusable
    hand-made values) — returns ``None``: the per-client root
    mean squares are unknown (n/a), not fabricated.
    """
    return _per_client_latency_time_series(
        times_by_client, latencies_by_client, n_seconds,
        "rms_ms_by_client")


def per_client_trimean_time_series(times_by_client,
                                   latencies_by_client,
                                   n_seconds):
    """Per-second trimean latency (ms) per client.

    ``times_by_client`` maps a client index (0, 1, ...) to its
    successful completion times (seconds since the run started)
    and ``latencies_by_client`` maps the same client to its
    latencies in ns, parallel to those times — the same samples
    :func:`per_client_mean_time_series` averages
    arithmetically, taking each client's trimean
    ((p25 + 2*p50 + p75) / 4 over its nearest-rank quartiles)
    in the second instead (like the overall per-second
    ``trimean_ms`` and the per-op ``trimean_ms_by_op``).
    Returns a list of ``{"second": int,
    "trimean_ms_by_client": {client: trimean_ms or None}}``
    dicts, one per second from 0 through at least
    ``n_seconds - 1``, extended past it when a recorded
    completion lands there, so the trimeans line up with the
    overall series and the per-client counts by index: a
    second where one client's robust centre moved while
    another stayed put no longer reads as uniform, and each
    client's trimean sits between its p25 and p75 that
    second, apart from its mean, which a single outlier
    inflates. Client keys are strings (``"0"``, ``"1"``) so
    the buckets serialize to JSON unchanged. Every client in
    ``times_by_client`` carries an entry in every bucket —
    ``None`` in a second where it completed nothing, since a
    trimean over no ops is undefined, not 0.000. An empty
    mapping is a recorded run with no successful ops and
    reads an empty map per second. ``None`` — a result built
    before completion times were kept by client, or whose
    per-client latencies do not line up with its per-client
    times (a missing/short/long list, samples for a client
    with no times, or unusable hand-made values) — returns
    ``None``: the per-client trimeans are unknown (n/a), not
    fabricated.
    """
    return _per_client_latency_time_series(
        times_by_client, latencies_by_client, n_seconds,
        "trimean_ms_by_client")


def per_client_midhinge_time_series(times_by_client,
                                    latencies_by_client,
                                    n_seconds):
    """Per-second midhinge latency (ms) per client.

    ``times_by_client`` maps a client index (0, 1, ...) to its
    successful completion times (seconds since the run started)
    and ``latencies_by_client`` maps the same client to its
    latencies in ns, parallel to those times — the same samples
    :func:`per_client_mean_time_series` averages
    arithmetically, taking each client's midhinge
    ((p25 + p75) / 2 over its nearest-rank quartiles)
    in the second instead (like the overall per-second
    ``midhinge_ms`` and the per-op ``midhinge_ms_by_op``).
    Returns a list of ``{"second": int,
    "midhinge_ms_by_client": {client: midhinge_ms or None}}``
    dicts, one per second from 0 through at least
    ``n_seconds - 1``, extended past it when a recorded
    completion lands there, so the midhinges line up with the
    overall series and the per-client counts by index: a
    second where one client's robust centre moved while
    another stayed put no longer reads as uniform, and each
    client's midhinge sits between its p25 and p75 that
    second, apart from its trimean, which also weights the
    median, and its mean, which a single outlier inflates.
    Client keys are strings (``"0"``, ``"1"``) so the
    buckets serialize to JSON unchanged. Every client in
    ``times_by_client`` carries an entry in every bucket —
    ``None`` in a second where it completed nothing, since a
    midhinge over no ops is undefined, not 0.000. An empty
    mapping is a recorded run with no successful ops and
    reads an empty map per second. ``None`` — a result built
    before completion times were kept by client, or whose
    per-client latencies do not line up with its per-client
    times (a missing/short/long list, samples for a client
    with no times, or unusable hand-made values) — returns
    ``None``: the per-client midhinges are unknown (n/a), not
    fabricated.
    """
    return _per_client_latency_time_series(
        times_by_client, latencies_by_client, n_seconds,
        "midhinge_ms_by_client")


def per_client_midrange_time_series(times_by_client,
                                     latencies_by_client,
                                     n_seconds):
    """Per-second midrange latency (ms) per client.

    ``times_by_client`` maps a client index (0, 1, ...) to its
    successful completion times (seconds since the run started)
    and ``latencies_by_client`` maps the same client to its
    latencies in ns, parallel to those times — the same samples
    :func:`per_client_mean_time_series` averages
    arithmetically, taking each client's midrange
    ((min + max) / 2 over its samples) in the second instead
    (like the overall per-second ``midrange_ms`` and the
    per-op ``midrange_ms_by_op``). Returns a list of
    ``{"second": int,
    "midrange_ms_by_client": {client: midrange_ms or None}}``
    dicts, one per second from 0 through at least
    ``n_seconds - 1``, extended past it when a recorded
    completion lands there, so the midranges line up with the
    overall series and the per-client counts by index: a
    second where one client's extremes centred elsewhere
    while another stayed put no longer reads as uniform, and
    each client's midrange is the centre of its extremes
    that second, apart from its midhinge, which centres the
    quartiles, and its mean, which weights every sample.
    Client keys are strings (``"0"``, ``"1"``) so the
    buckets serialize to JSON unchanged. Every client in
    ``times_by_client`` carries an entry in every bucket —
    ``None`` in a second where it completed nothing, since a
    midrange over no ops is undefined, not 0.000. An empty
    mapping is a recorded run with no successful ops and
    reads an empty map per second. ``None`` — a result built
    before completion times were kept by client, or whose
    per-client latencies do not line up with its per-client
    times (a missing/short/long list, samples for a client
    with no times, or unusable hand-made values) — returns
    ``None``: the per-client midranges are unknown (n/a), not
    fabricated.
    """
    return _per_client_latency_time_series(
        times_by_client, latencies_by_client, n_seconds,
        "midrange_ms_by_client")


def _per_client_latency_time_series(times_by_client,
                                    latencies_by_client,
                                    n_seconds, key):
    """Shared bucketing for the per-client latency series.

    ``key`` is ``"mean_ms_by_client"``,
    ``"max_ms_by_client"``, ``"p99_ms_by_client"``,
    ``"p95_ms_by_client"``, ``"p50_ms_by_client"``,
    ``"min_ms_by_client"``, ``"spread_ms_by_client"``,
    ``"stddev_ms_by_client"``, ``"p90_ms_by_client"``,
    ``"p75_ms_by_client"``, ``"p25_ms_by_client"``,
    ``"p10_ms_by_client"``, ``"p5_ms_by_client"``,
    ``"p1_ms_by_client"``, ``"p99_9_ms_by_client"``,
    ``"p99_99_ms_by_client"``,
    ``"p99_999_ms_by_client"``, ``"iqr_ms_by_client"``,
    ``"mad_ms_by_client"``, ``"geomean_ms_by_client"``,
    ``"harmonic_ms_by_client"``, ``"rms_ms_by_client"``,
    ``"trimean_ms_by_client"``,
    ``"midhinge_ms_by_client"`` or
    ``"midrange_ms_by_client"``;
    the
    validation is identical
    either way, so the splits are known or unknown
    together.
    """
    if not isinstance(times_by_client, dict) \
            or not isinstance(latencies_by_client, dict):
        return None
    import math

    def _client(client):
        return not isinstance(client, bool) \
            and isinstance(client, int) and client >= 0

    def _numbers(values):
        return isinstance(values, (list, tuple)) and all(
            not isinstance(v, bool)
            and isinstance(v, (int, float)) and math.isfinite(v)
            for v in values)

    # Latencies for a client with no completion times cannot be
    # placed in a second; that is misalignment, not a
    # mean/max/p99/p95/p50/min/spread/stddev/p90/p75/p25/p10/p5/p1/p99.9/p99.99/p99.999/iqr/mad/geomean/harmonic/rms/trimean/midhinge/midrange.
    for client, samples in latencies_by_client.items():
        if not _client(client) or not _numbers(samples) \
                or any(v < 0 for v in samples) \
                or (samples and client not in times_by_client):
            return None
    totals = {}   # client -> {second: total ns}
    counts = {}   # client -> {second: ops}
    maxima = {}   # client -> {second: max ns}
    minima = {}   # client -> {second: min ns}
    samples_by_second = {}  # client -> {second: [ns, ...]}
    n = max(0, n_seconds)
    for client, times in times_by_client.items():
        if not _client(client) or not _numbers(times):
            return None
        samples = latencies_by_client.get(client, [])
        if len(samples) != len(times):
            return None
        totals[client] = {}
        counts[client] = {}
        maxima[client] = {}
        minima[client] = {}
        samples_by_second[client] = {}
        for t, latency_ns in zip(times, samples):
            second = max(0, int(t))
            totals[client][second] = \
                totals[client].get(second, 0) + latency_ns
            counts[client][second] = \
                counts[client].get(second, 0) + 1
            if latency_ns > maxima[client].get(second, -1):
                maxima[client][second] = latency_ns
            if second not in minima[client] \
                    or latency_ns < minima[client][second]:
                minima[client][second] = latency_ns
            samples_by_second[client].setdefault(
                second, []).append(latency_ns)
            n = max(n, second + 1)
    if key in ("p99_ms_by_client", "p95_ms_by_client",
               "p50_ms_by_client", "p90_ms_by_client",
               "p75_ms_by_client", "p25_ms_by_client",
               "p10_ms_by_client", "p5_ms_by_client",
               "p1_ms_by_client", "p99_9_ms_by_client",
               "p99_99_ms_by_client",
               "p99_999_ms_by_client"):
        pct = {"p99_ms_by_client": 99, "p95_ms_by_client": 95,
               "p50_ms_by_client": 50, "p90_ms_by_client": 90,
               "p75_ms_by_client": 75,
               "p25_ms_by_client": 25,
               "p10_ms_by_client": 10,
               "p5_ms_by_client": 5,
               "p1_ms_by_client": 1,
               "p99_9_ms_by_client": 99.9,
               "p99_99_ms_by_client": 99.99,
               "p99_999_ms_by_client": 99.999}[key]
        return [
            {"second": s,
             key: {
                 str(c): (percentile(
                              sorted(samples_by_second[c][s]), pct)
                          / 1_000_000
                          if counts[c].get(s) else None)
                 for c in sorted(totals)}}
            for s in range(n)
        ]
    if key == "iqr_ms_by_client":
        def _iqr_ms(c, s):
            if not counts[c].get(s):
                return None
            ordered = sorted(samples_by_second[c][s])
            return ((percentile(ordered, 75)
                     - percentile(ordered, 25)) / 1_000_000)
        return [
            {"second": s,
             key: {str(c): _iqr_ms(c, s)
                   for c in sorted(totals)}}
            for s in range(n)
        ]
    if key == "geomean_ms_by_client":
        def _geomean_ms(c, s):
            if not counts[c].get(s):
                return None
            return geometric_mean(
                [sample / 1_000_000
                 for sample in samples_by_second[c][s]])
        return [
            {"second": s,
             key: {str(c): _geomean_ms(c, s)
                   for c in sorted(totals)}}
            for s in range(n)
        ]
    if key == "harmonic_ms_by_client":
        def _harmonic_ms(c, s):
            if not counts[c].get(s):
                return None
            return harmonic_mean(
                [sample / 1_000_000
                 for sample in samples_by_second[c][s]])
        return [
            {"second": s,
             key: {str(c): _harmonic_ms(c, s)
                   for c in sorted(totals)}}
            for s in range(n)
        ]
    if key == "rms_ms_by_client":
        def _rms_ms(c, s):
            if not counts[c].get(s):
                return None
            return root_mean_square(
                [sample / 1_000_000
                 for sample in samples_by_second[c][s]])
        return [
            {"second": s,
             key: {str(c): _rms_ms(c, s)
                   for c in sorted(totals)}}
            for s in range(n)
        ]
    if key == "trimean_ms_by_client":
        def _trimean_ms(c, s):
            if not counts[c].get(s):
                return None
            return trimean(
                [sample / 1_000_000
                 for sample in samples_by_second[c][s]])
        return [
            {"second": s,
             key: {str(c): _trimean_ms(c, s)
                   for c in sorted(totals)}}
            for s in range(n)
        ]
    if key == "midhinge_ms_by_client":
        def _midhinge_ms(c, s):
            if not counts[c].get(s):
                return None
            return midhinge(
                [sample / 1_000_000
                 for sample in samples_by_second[c][s]])
        return [
            {"second": s,
             key: {str(c): _midhinge_ms(c, s)
                   for c in sorted(totals)}}
            for s in range(n)
        ]
    if key == "midrange_ms_by_client":
        def _midrange_ms(c, s):
            if not counts[c].get(s):
                return None
            return midrange(
                [sample / 1_000_000
                 for sample in samples_by_second[c][s]])
        return [
            {"second": s,
             key: {str(c): _midrange_ms(c, s)
                   for c in sorted(totals)}}
            for s in range(n)
        ]
    if key == "mad_ms_by_client":
        def _mad_ms(c, s):
            if not counts[c].get(s):
                return None
            samples = samples_by_second[c][s]
            p50_ns = percentile(sorted(samples), 50)
            return (median([abs(sample - p50_ns)
                            for sample in samples])
                    / 1_000_000)
        return [
            {"second": s,
             key: {str(c): _mad_ms(c, s)
                   for c in sorted(totals)}}
            for s in range(n)
        ]
    if key == "stddev_ms_by_client":
        def _stddev_ms(c, s):
            if not counts[c].get(s):
                return None
            samples = samples_by_second[c][s]
            mean_ns = totals[c][s] / counts[c][s]
            variance_ns2 = (
                sum((sample - mean_ns) ** 2
                    for sample in samples) / counts[c][s])
            return variance_ns2 ** 0.5 / 1_000_000
        return [
            {"second": s,
             key: {str(c): _stddev_ms(c, s)
                   for c in sorted(totals)}}
            for s in range(n)
        ]
    if key == "spread_ms_by_client":
        return [
            {"second": s,
             key: {
                 str(c): ((maxima[c][s] - minima[c][s])
                          / 1_000_000
                          if counts[c].get(s) else None)
                 for c in sorted(totals)}}
            for s in range(n)
        ]
    if key == "min_ms_by_client":
        return [
            {"second": s,
             key: {
                 str(c): (minima[c][s] / 1_000_000
                          if counts[c].get(s) else None)
                 for c in sorted(totals)}}
            for s in range(n)
        ]
    if key == "max_ms_by_client":
        return [
            {"second": s,
             key: {
                 str(c): (maxima[c][s] / 1_000_000
                          if counts[c].get(s) else None)
                 for c in sorted(totals)}}
            for s in range(n)
        ]
    return [
        {"second": s,
         key: {
             str(c): (totals[c][s] / counts[c][s] / 1_000_000
                      if counts[c].get(s) else None)
             for c in sorted(totals)}}
        for s in range(n)
    ]


def _per_client_time_series(times_by_client, n_seconds, key):
    """Shared bucketing for the per-client op/error series."""
    if not isinstance(times_by_client, dict):
        return None
    import math

    seconds_by_client = {}
    for client, times in times_by_client.items():
        if isinstance(client, bool) \
                or not isinstance(client, int) or client < 0 \
                or not isinstance(times, (list, tuple)):
            return None
        seconds = []
        for t in times:
            if isinstance(t, bool) \
                    or not isinstance(t, (int, float)) \
                    or not math.isfinite(t):
                return None
            seconds.append(max(0, int(t)))
        seconds_by_client[client] = seconds
    n = max(0, n_seconds)
    for seconds in seconds_by_client.values():
        if seconds:
            n = max(n, max(seconds) + 1)
    clients = sorted(seconds_by_client)
    buckets = [
        {"second": s, key: {str(c): 0 for c in clients}}
        for s in range(n)
    ]
    for client, seconds in seconds_by_client.items():
        for second in seconds:
            buckets[second][key][str(client)] += 1
    return buckets

# Log-spaced bucket upper edges in ms. Latencies above the last edge
# land in the overflow bucket, whose upper_ms is None.
HISTOGRAM_EDGES_MS = (
    0.1, 0.25, 0.5, 1, 2, 5, 10, 25, 50, 100, 250, 500, 1000,
)


def histogram(latencies_ns):
    """Bucket latencies (ns) into log-spaced ms buckets.

    Returns a list of ``{"upper_ms": float | None, "count": int}``
    dicts, one per edge plus a final overflow bucket (``upper_ms`` is
    ``None``). Empty trailing buckets are dropped so a fast run does
    not print a wall of zeroes; the overflow bucket is kept only when
    it holds samples.
    """
    counts = [0] * (len(HISTOGRAM_EDGES_MS) + 1)
    for latency_ns in latencies_ns:
        ms = latency_ns / 1_000_000
        placed = False
        for i, edge in enumerate(HISTOGRAM_EDGES_MS):
            if ms <= edge:
                counts[i] += 1
                placed = True
                break
        if not placed:
            counts[-1] += 1
    buckets = [
        {"upper_ms": edge, "count": counts[i]}
        for i, edge in enumerate(HISTOGRAM_EDGES_MS)
    ]
    buckets.append({"upper_ms": None, "count": counts[-1]})
    # Drop empty trailing buckets (the overflow bucket counts as
    # non-empty only when it holds samples).
    while buckets and buckets[-1]["count"] == 0:
        buckets.pop()
    return buckets
