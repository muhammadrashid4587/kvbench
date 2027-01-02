"""Markdown and JSON report writers."""

import csv
import io
import json
import platform
import sys
from datetime import datetime, timezone

from . import __version__
from .bench import format_duration
from .distribution import ZipfianSampler

# Operation order everywhere the reports list ops.
_OP_ORDER = ("SET", "GET", "INCR", "DEL")


def _workload_dict(workload):
    doc = {
        # In duration mode there is no fixed op target: ops is null
        # and the run length is under duration_s.
        "ops": None if workload.duration_s is not None else workload.ops,
        "duration_s": workload.duration_s,
        # Warmup seconds before measurement (0 when no warmup); the
        # warmup ops themselves are per-result, under warmup_ops.
        "warmup_s": workload.warmup_s,
        "clients": workload.clients,
        "keys": workload.keys,
        # Prefix for every benchmark key (default "kvbench").
        "key_prefix": workload.key_prefix,
        "value_size": workload.value_size,
        "mix": {
            "set": workload.set_weight,
            "get": workload.get_weight,
            "incr": workload.incr_weight,
            "del": workload.del_weight,
        },
        "mix_label": workload.mix_label or None,
        "seed": workload.seed,
        "pipeline": workload.pipeline,
        # Socket timeout for the server connection in seconds; the
        # same value for connect and read, the RespClient default.
        "timeout_s": workload.timeout_s,
        "distribution": workload.distribution,
        # The skew only means anything for zipfian; null otherwise.
        "zipf_skew": (workload.zipf_skew
                      if workload.distribution == "zipfian" else None),
        # How many of the hottest keys get per-key stats (0 disables).
        "hot_keys": workload.hot_keys,
        # Keyspace sizes swept in this run, or null when no sweep.
        "sweep_keyspace": (list(workload.sweep_keyspace)
                           if workload.sweep_keyspace else None),
        # Client counts swept in this run, or null when no sweep.
        "sweep_clients": (list(workload.sweep_clients)
                          if workload.sweep_clients else None),
        # Value sizes (bytes) swept in this run, or null when no sweep.
        "sweep_value_size": (list(workload.sweep_value_size)
                             if workload.sweep_value_size else None),
        # Pipeline depths swept in this run, or null when no sweep.
        "sweep_pipeline": (list(workload.sweep_pipeline)
                           if workload.sweep_pipeline else None),
        # Read:write ratios swept in this run, as "READ:WRITE"
        # strings in sweep order (read-heaviest first), or null
        # when no sweep.
        "sweep_mix": ([f"{read}:{write}"
                       for read, write in workload.sweep_mix]
                      if workload.sweep_mix else None),
        # SLO gate thresholds for this run, or null when not set.
        "slo_p99_ms": workload.slo_p99_ms,
        "slo_error_rate_pct": workload.slo_error_rate_pct,
        # Per-operation SLO thresholds for this run: op name to
        # {"p99_ms", "error_rate_pct"}, or null when not set.
        "slo_per_op": (
            {op: {"p99_ms": thresholds[0],
                  "error_rate_pct": thresholds[1]}
             for op, thresholds in workload.slo_per_op.items()}
            if workload.slo_per_op else None),
        # The preset file the SLO thresholds were loaded from, or
        # null when they were given on the command line.
        "slo_preset": workload.slo_preset,
    }
    if workload.workload_file is not None:
        # Only a run from a config file records it: a command-line
        # run keeps the old workload shape exactly. The file is
        # where the workload was declared; the resolved values are
        # the fields above, so the run is reproducible from this
        # record even without the file. It is deliberately not one
        # of the compared keys (see kvbench.compare): two runs with
        # the same resolved values are the same workload, whether
        # one was declared in a file and the other on the command
        # line.
        doc["workload_file"] = workload.workload_file
    if workload.auth:
        # Only an authenticated run records it: a run without auth
        # keeps the old workload shape exactly, and the password
        # itself is never recorded — only that AUTH was used.
        doc["auth"] = True
    if workload.repeat > 1:
        # Only a repeated run records the repeat count: a single
        # run's workload dict is unchanged, so old reports and
        # --compare-same-workload keep matching.
        doc["repeat"] = workload.repeat
    return doc


def _repeat_run_error_count(run):
    """One repeat run's total error count, or None when unknown.

    A repeat run summary carries its total under ``errors``; a
    summary with no numeric count — hand-made, or recorded
    before the total was kept — reads None (n/a in Markdown,
    null in JSON), not a fabricated 0.
    """
    if not isinstance(run, dict):
        return None
    errors = run.get("errors")
    return errors if isinstance(errors, (int, float)) else None


def _sweep_step_total_error_count(step):
    """A sweep step's total error count, or None when unknown.

    A step carries no total of its own; its per-op counts under
    ``errors_by_op`` (since 0.95.0) sum to one — an empty mapping
    is a step that failed nothing, so 0. A step recorded before
    0.95.0 carries no counts at all, and a hand-made step may
    carry something else entirely or a count that is not a
    number: both read None, not 0 — the total is unknown, not
    zero. With ``--repeat`` the counts are the representative
    run's, like ``errors_by_op`` itself, while the per-step
    repeat table shows every run's. The history views import
    this helper, so every view sums a step the same way.
    """
    errors_by_op = (step.get("errors_by_op")
                    if isinstance(step, dict) else None)
    if not isinstance(errors_by_op, dict):
        return None
    total = 0
    for count in errors_by_op.values():
        if isinstance(count, bool) \
                or not isinstance(count, (int, float)):
            return None
        total += count
    return total


def _fmt_error_count(errors):
    """A total error count for a Markdown table, or n/a."""
    return f"{errors:,}" if isinstance(errors, (int, float)) \
        and not isinstance(errors, bool) else "n/a"


def _fmt_latency_ms(latency_ms):
    """A per-op/per-client per-second latency split value, or n/a.

    ``None`` — an op or client that completed nothing that
    second, or a result whose latency splits are unknown —
    reads n/a, not a fabricated 0.000.
    """
    return f"{latency_ms:.3f}" \
        if isinstance(latency_ms, (int, float)) \
        and not isinstance(latency_ms, bool) else "n/a"


def _error_ops(results):
    """Ops to carry per-op per-second counts for, in order.

    The same set carries the error and the op columns, so an
    op's two splits line up. An op qualifies when it ran in any
    result (successful completion times under ``times_by_op``)
    or failed in any result (error completion times under
    ``error_times_by_op``) — so an op that failed every attempt,
    with no successful times at all, still gets its columns
    (reading a real 0 ops), and an op that ran clean still
    reads its real 0 errors. A result built before those times
    were kept by op contributes only the ops the other split
    names; its counts read n/a in the columns it cannot fill.
    """
    ops = []
    for op in _OP_ORDER:
        for result in results:
            times = result.times_by_op
            by_op = result.error_times_by_op
            if (isinstance(times, dict) and op in times) or (
                    isinstance(by_op, dict) and op in by_op):
                ops.append(op)
                break
    return ops


def _time_series_clients(results):
    """Clients to carry per-client per-second counts for.

    A client qualifies when it ran in any result (successful
    latencies under ``latencies_by_client`` or completion
    times under ``times_by_client``) or failed in any result
    (error completion times under ``error_times_by_client``)
    — so a client that failed every attempt still gets its
    columns, and a client that ran clean still reads its real
    The same set carries the error, op, mean and max
    columns, so a client's splits line up. A result built before
    times were kept by client contributes only the clients it
    ran; its per-client counts read n/a in those columns.
    Only non-negative integer indices qualify, matching what
    the per-client series helpers in :mod:`kvbench.stats`
    accept.
    """
    clients = set()
    for result in results:
        for mapping in (result.latencies_by_client,
                        result.times_by_client,
                        result.error_times_by_client):
            if isinstance(mapping, dict):
                clients.update(
                    c for c in mapping
                    if isinstance(c, int)
                    and not isinstance(c, bool) and c >= 0)
    return sorted(clients)


def _time_series_buckets(result):
    """Per-second buckets with that second's split counts.

    The overall series (second, ops,
    mean/max/p99/p95/p50/min/spread/stddev/p90/p75/p25/p10/p5/p1/p99.9/p99.99/p99.999/iqr/mad/geomean/harmonic/rms/trimean/midhinge/midrange latency)
    plus an ``errors`` count, an ``errors_by_op`` map, an
    ``errors_by_client`` map, an ``ops_by_client`` map
    (client indices as strings), an ``ops_by_op`` map, a
    ``mean_ms_by_op`` map, a ``mean_ms_by_client`` map
    (client indices as strings), a ``max_ms_by_op`` map, a
    ``max_ms_by_client`` map (client indices as strings), a
    ``p99_ms_by_op`` map, a ``p99_ms_by_client`` map
    (client indices as strings), a ``p95_ms_by_op`` map, a
    ``p95_ms_by_client`` map (client indices as strings), a
    ``p50_ms_by_op`` map, a ``p50_ms_by_client`` map
    (client indices as strings), a ``min_ms_by_op`` map, a
    ``min_ms_by_client`` map (client indices as strings), a
    ``spread_ms_by_op`` map, a ``spread_ms_by_client`` map
    (client indices as strings), a ``stddev_ms_by_op`` map,
    a ``stddev_ms_by_client`` map (client indices as
    strings), a ``p90_ms_by_op`` map, a
    ``p90_ms_by_client`` map (client indices as strings),
    a ``p75_ms_by_op`` map, a ``p75_ms_by_client`` map
    (client indices as strings), a ``p25_ms_by_op`` map, a
    ``p25_ms_by_client`` map (client indices as strings),
    a ``p10_ms_by_op`` map, a ``p10_ms_by_client`` map
    (client indices as strings), a ``p5_ms_by_op`` map,
    a ``p5_ms_by_client`` map (client indices as
    strings), a ``p1_ms_by_op`` map, a
    ``p1_ms_by_client`` map (client indices as strings),
    a ``p99_9_ms_by_op`` map, a
    ``p99_9_ms_by_client`` map (client indices as strings),
    a ``p99_99_ms_by_op`` map, a
    ``p99_99_ms_by_client`` map (client indices as strings),
    a ``p99_999_ms_by_op`` map, a
    ``p99_999_ms_by_client`` map (client indices as strings),
    an ``iqr_ms_by_op`` map, an ``iqr_ms_by_client`` map
    (client indices as strings), a ``mad_ms_by_op`` map, a
    ``mad_ms_by_client`` map (client indices as strings), a
    ``geomean_ms_by_op`` map, a
    ``geomean_ms_by_client`` map (client indices as strings),
    a ``harmonic_ms_by_op`` map, a
    ``harmonic_ms_by_client`` map (client indices as
    strings), a ``rms_ms_by_op`` map, a
    ``rms_ms_by_client`` map (client indices as strings),
    a ``trimean_ms_by_op`` map, a
    ``trimean_ms_by_client`` map (client indices as
    strings), a ``midhinge_ms_by_op`` map, a
    ``midhinge_ms_by_client`` map (client indices as
    strings), a ``midrange_ms_by_op`` map and a
    ``midrange_ms_by_client`` map (client indices as
    strings) per bucket,
    from the same recorded error completion times the CSV
    export's ``errors`` column uses, so the JSON
    ``time_series``, the Markdown latency-over-time table and
    the CSV cannot disagree. The per-op counts name which op
    failed in a second — a second where every SET failed while
    GETs sailed on no longer reads as uniform failures — and
    the per-client counts name which client failed, so one
    client losing its connection no longer reads as a
    server-wide failure second; both error splits sum to the
    bucket's ``errors``, and the per-client op counts name
    which client carried the second — one stalled client
    while the rest carried the throughput no longer reads as
    uniform progress — summing to the bucket's ``ops``, as do
    the per-op op counts, which name which op carried the
    second — a second carried by GETs while SETs stalled no
    longer reads as uniform progress either — and the per-op
    mean latencies name which op slowed: a second where SETs
    slowed while GETs stayed fast no longer reads as uniform
    slowness, and weighting each op's mean by its count
    reproduces the bucket's overall mean — as do the
    per-client mean latencies, which name which client
    slowed: a second where one client slowed while the rest
    stayed fast no longer reads as uniform slowness either —
    and the per-op max latencies name which op spiked: the
    largest per-op max in a second is the bucket's overall
    max, so a spike second no longer reads as uniform
    spikiness — as do the per-client max latencies, which
    name which client spiked — and the bucket's overall
    ``p99_ms`` (that second's nearest-rank p99, from the same
    samples as its mean/max) tells one outlier apart from a
    broadly slow second, as do the per-op p99 latencies,
    which name which op was broadly slow rather than merely
    spiking once, and the per-client p99 latencies, which
    name which client was broadly slow — and the bucket's
    overall ``p95_ms`` (that second's nearest-rank p95, from
    the same samples) shows the shape between the mean and
    the p99, as do the per-op p95 latencies, which name
    which op was broadly slow rather than merely spiking
    once, at the 95th percentile too, and the per-client
    p95 latencies, which name which client was broadly
    slow at the 95th percentile too — and the bucket's
    overall ``p50_ms`` (that second's nearest-rank p50,
    from the same samples) shows the typical op apart
    from the tail, as do the per-op p50 latencies, which
    name which op's typical latency moved rather than
    merely its tail, and the per-client p50 latencies,
    which name which client's typical latency moved — and the
    bucket's overall ``min_ms`` (that second's fastest op,
    from the same samples) shows the floor apart from the
    typical op and the tail, as do the per-op min
    latencies, which name which op's fastest latency moved
    — the smallest per-op min is the bucket's overall min —
    and the per-client min latencies, which name which
    client's fastest latency moved, the smallest of which
    is likewise the overall min — and the bucket's overall
    ``spread_ms`` (that second's max minus min, from the
    same samples; 0.0 in a second with no ops, like
    mean/max/p99/p95/p50/min) shows how far that second's
    floor and ceiling pulled apart, apart from a second
    that merely shifted, as do the per-op spreads, which
    name which op's floor and ceiling pulled apart — each
    is that op's max minus min that second — and the
    per-client spreads, which name which client's floor
    and ceiling pulled apart, each likewise that client's
    max minus min — and the bucket's overall
    ``stddev_ms`` (that second's population standard
    deviation around its mean, from the same samples;
    0.0 in a second with no ops, like
    mean/max/p99/p95/p50/min/spread) shows how far that
    second's samples scatter around the mean, apart from
    a single outlier stretching the spread, as do the
    per-op stddevs, which name which op's samples scatter
    — each is the population standard deviation around
    that op's mean that second — and the per-client
    stddevs, which name which client's samples scatter,
    each likewise the population standard deviation around
    that client's mean — and the bucket's overall
    ``p90_ms`` (that second's nearest-rank p90, from the
    same samples; 0.0 in a second with no ops, like
    mean/max/p99/p95/p50/min/spread/stddev) shows the
    shape between the p50 and the p95, as do the per-op
    p90 latencies, which name which op's shape between
    its p50 and its p95 moved, and the per-client p90
    latencies, which name which client's shape between
    its p50 and its p95 moved — and the bucket's overall
    ``p75_ms`` (that second's nearest-rank p75, from the
    same samples; 0.0 in a second with no ops, like
    mean/max/p99/p95/p50/min/spread/stddev/p90/p75) shows the
    shape between the p50 and the p90, as do the per-op
    p75 latencies, which name which op's shape between
    its p50 and its p90 moved, and the per-client p75
    latencies, which name which client's shape between
    its p50 and its p90 moved — and the bucket's overall
    ``p25_ms`` (that second's nearest-rank p25, from the
    same samples; 0.0 in a second with no ops, like
    mean/max/p99/p95/p50/min/spread/stddev/p90/p75)
    shows the shape between the min and the p50, as do the
    per-op p25 latencies, which name which op's shape
    between its min and its p50 moved, and the per-client
    p25 latencies, which name which client's shape between
    its min and its p50 moved — and the bucket's overall
    ``p10_ms`` (that second's nearest-rank p10, from the
    same samples; 0.0 in a second with no ops, like
    mean/max/p99/p95/p50/min/spread/stddev/p90/p75/p25)
    shows the shape between the min and the p25, as do the
    per-op p10 latencies, which name which op's shape
    between its min and its p25 moved, and the per-client
    p10 latencies, which name which client's shape between
    its min and its p25 moved — and the bucket's overall
    ``p5_ms`` (that second's nearest-rank p5, from the
    same samples; 0.0 in a second with no ops, like
    mean/max/p99/p95/p50/min/spread/stddev/p90/p75/p25/p10)
    shows the shape between the min and the p10, as do the
    per-op p5 latencies, which name which op's shape
    between its min and its p10 moved, and the per-client
    p5 latencies, which name which client's shape between
    its min and its p10 moved — and the bucket's overall
    ``p1_ms`` (that second's nearest-rank p1, from the
    same samples; 0.0 in a second with no ops, like
    mean/max/p99/p95/p50/min/spread/stddev/p90/p75/p25/p10/p5)
    shows the shape between the min and the p5, as do the
    per-op p1 latencies, which name which op's shape
    between its min and its p5 moved, and the per-client
    p1 latencies, which name which client's shape between
    its min and its p5 moved — and the bucket's overall
    ``p99_9_ms`` (that second's nearest-rank p99.9, from
    the same samples; 0.0 in a second with no ops, like
    mean/max/p99/p95/p50/min/spread/stddev/p90/p75/p25/p10/p5/p1)
    shows the shape between the p99 and the max, as do the
    per-op p99.9 latencies, which name which op's shape
    between its p99 and its max moved, and the per-client
    p99.9 latencies, which name which client's shape
    between its p99 and its max moved — and the bucket's
    overall ``p99_99_ms`` (that second's nearest-rank
    p99.99, from the same samples; 0.0 in a second with
    no ops, like
    mean/max/p99/p95/p50/min/spread/stddev/p90/p75/p25/p10/p5/p1/p99.9)
    shows the shape between the p99.9 and the max, as do the
    per-op p99.99 latencies, which name which op's shape
    between its p99.9 and its max moved, and the per-client
    p99.99 latencies, which name which client's shape
    between its p99.9 and its max moved — and the bucket's
    overall ``p99_999_ms`` (that second's nearest-rank
    p99.999, from the same samples; 0.0 in a second with
    no ops, like
    mean/max/p99/p95/p50/min/spread/stddev/p90/p75/p25/p10/p5/p1/p99.9/p99.99)
    shows the shape between the p99.99 and the max, as do the
    per-op p99.999 latencies, which name which op's shape
    between its p99.99 and its max moved, and the per-client
    p99.999 latencies, which name which client's shape
    between its p99.99 and its max moved — and the bucket's
    overall ``iqr_ms`` (that second's p75 minus its p25,
    both nearest-rank from the same samples; 0.0 in a
    second with no ops, like
    mean/max/p99/p95/p50/min/spread/stddev/p90/p75/p25/p10/p5/p1/p99.9/p99.99/p99.999)
    shows the middle half's width apart from the full
    spread, as do the per-op IQRs, which name which op's
    middle half widened, and the per-client IQRs, which
    name which client's middle half widened — each is
    that op's or client's p75 minus its p25 that second
    — and the bucket's overall ``mad_ms`` (that second's
    median absolute deviation, the median of
    |latency - p50| over the same samples; 0.0 in a
    second with no ops, like
    mean/max/p99/p95/p50/min/spread/stddev/p90/p75/p25/p10/p5/p1/p99.9/p99.99/p99.999/iqr/mad)
    shows a robust spread around the typical op apart
    from the stddev, as do the per-op MADs, which name
    which op's robust spread widened — each is the median
    of |latency - that op's p50| that second — and the
    per-client MADs, which name which client's robust
    spread widened, each likewise the median of
    |latency - that client's p50| — and the bucket's
    overall ``geomean_ms`` (that second's geometric mean
    latency, exp of the mean of the log latencies over
    the same samples; 0.0 in a second with no ops, like
    mean/max/p99/p95/p50/min/spread/stddev/p90/p75/p25/p10/p5/p1/p99.9/p99.99/p99.999/iqr/mad)
    shows a multiplicative centre apart from the
    arithmetic mean, as do the per-op geomeans, which name
    which op's multiplicative centre moved — each is exp of
    the mean of that op's log latencies that second — and
    the per-client geomeans, which name which client's
    multiplicative centre moved, each likewise exp of the
    mean of that client's log latencies — and the bucket's
    overall ``harmonic_ms`` (that second's harmonic mean
    latency, the reciprocal of the mean of the reciprocal
    latencies over the same samples; 0.0 in a second with
    no ops or with a zero sample, like
    mean/max/p99/p95/p50/min/spread/stddev/p90/p75/p25/p10/p5/p1/p99.9/p99.99/p99.999/iqr/mad/geomean)
    shows a centre weighted toward the fastest ops apart
    from the arithmetic and geometric means, as do the
    per-op harmonic means, which name which op's
    fastest-weighted centre moved — each is the reciprocal
    of the mean of that op's reciprocal latencies that
    second — and the per-client harmonic means, which name
    which client's fastest-weighted centre moved, each
    likewise the reciprocal of the mean of that client's
    reciprocal latencies — and the bucket's overall
    ``rms_ms`` (that second's root mean square latency,
    the square root of the mean of the squared
    latencies over the same samples; 0.0 in a second
    with no ops, like
    mean/max/p99/p95/p50/min/spread/stddev/p90/p75/p25/p10/p5/p1/p99.9/p99.99/p99.999/iqr/mad/geomean/harmonic/rms)
    shows a centre weighted toward the slowest ops
    apart from the arithmetic, geometric and harmonic
    means, as do the per-op root mean squares, which
    name which op's slowest-weighted centre moved —
    each is the square root of the mean of that op's
    squared latencies that second — and the per-client
    root mean squares, which name which client's
    slowest-weighted centre moved likewise — and the
    bucket's overall ``trimean_ms`` (that second's
    trimean latency, (p25 + 2*p50 + p75) / 4 over the
    same samples' nearest-rank quartiles; 0.0 in a
    second with no ops, like
    mean/max/p99/p95/p50/min/spread/stddev/p90/p75/p25/p10/p5/p1/p99.9/p99.99/p99.999/iqr/mad/geomean/harmonic/rms)
    shows a robust centre between the median and the
    quartiles apart from the arithmetic mean, which a
    single outlier inflates, as do the per-op trimeans,
    which name which op's robust centre moved — each is
    (p25 + 2*p50 + p75) / 4 over that op's nearest-rank
    quartiles that second — and the per-client trimeans,
    which name which client's robust centre moved
    likewise — and the bucket's overall
    ``midhinge_ms`` (that second's midhinge latency,
    (p25 + p75) / 2 over the same samples'
    nearest-rank quartiles; 0.0 in a second with no
    ops, like
    mean/max/p99/p95/p50/min/spread/stddev/p90/p75/p25/p10/p5/p1/p99.9/p99.99/p99.999/iqr/mad/geomean/harmonic/rms/trimean)
    shows a robust centre between the quartiles apart
    from the trimean and the arithmetic mean, as do the
    per-op midhinges, which name which op's robust centre
    moved — each is (p25 + p75) / 2 over that op's
    nearest-rank quartiles that second — and the
    per-client midhinges, which name which client's
    robust centre moved likewise — and the bucket's
    overall ``midrange_ms`` (that second's midrange
    latency, (min + max) / 2 over the same samples;
    0.0 in a second with no ops, like
    mean/max/p99/p95/p50/min/spread/stddev/p90/p75/p25/p10/p5/p1/p99.9/p99.99/p99.999/iqr/mad/geomean/harmonic/rms/trimean/midhinge)
    shows the centre of that second's extremes apart
    from the midhinge and the arithmetic mean, as do the
    per-op midranges, which name which op's extremes
    centred where — each is (min + max) / 2 over that
    op's samples that second — and the per-client
    midranges, which name which client's extremes
    centred where likewise.
    A bucket
    built before spread was kept derives it from its max
    and min, which are the same samples; a bucket built
    before stddev was kept cannot derive it from those
    (except where max equals min, when it is exactly
    0.0), so it reads None (null in JSON, n/a in
    Markdown/CSV), not a fabricated 0; likewise a bucket
    built before p90 was kept cannot derive it from the
    other fields (except where max equals min, when
    every sample is that value and the p90 is exactly
    it, including 0.0 with no ops), so it reads None
    there too; likewise a bucket built before p75 was
    kept cannot derive it from the other fields (except
    where max equals min, when every sample is that
    value and the p75 is exactly it, including 0.0 with
    no ops), so it reads None there too; likewise a
    bucket built before p25 was kept cannot derive it
    from the other fields (except where max equals min,
    when every sample is that value and the p25 is
    exactly it, including 0.0 with no ops), so it reads
    None there too; likewise a bucket built before p10
    was kept cannot derive it from the other fields
    (except where max equals min, when every sample is
    that value and the p10 is exactly it, including 0.0
    with no ops), so it reads None there too; likewise a
    bucket built before p5 was kept cannot derive it
    from the other fields (except where max equals min,
    when every sample is that value and the p5 is
    exactly it, including 0.0 with no ops), so it reads
    None there too; likewise a bucket built before p1
    was kept cannot derive it from the other fields
    (except where max equals min, when every sample is
    that value and the p1 is exactly it, including 0.0
    with no ops), so it reads None there too; likewise a
    bucket built before p99.9 was kept cannot derive it
    from the other fields (except where max equals min,
    when every sample is that value and the p99.9 is
    exactly it, including 0.0 with no ops), so it reads
    None there too; likewise a bucket built before
    p99.99 was kept cannot derive it from the other
    fields (except where max equals min, when every
    sample is that value and the p99.99 is exactly it,
    including 0.0 with no ops), so it reads None there
    too; likewise a bucket built before p99.999 was kept
    cannot derive it from the other fields (except where
    max equals min, when every sample is that value and
    the p99.999 is exactly it, including 0.0 with no
    ops), so it reads None there too; a bucket built
    before iqr was kept derives it from its p75 and p25
    where both were kept (including where max equals
    min, when both are that value and the iqr is exactly
    0.0), and reads None where either is unknown, not a
    fabricated 0; likewise a bucket built before mad was
    kept cannot derive it from the other fields (except
    where max equals min, when every sample is that
    value and the mad is exactly 0.0, including 0.0 with
    no ops), so it reads None there too; likewise a
    bucket built before geomean was kept cannot derive
    it from the other fields (except where max equals
    min, when every sample is that value and the
    geomean is exactly it, including 0.0 with no ops),
    so it reads None there too; likewise a bucket built
    before harmonic was kept cannot derive it from the
    other fields (except where max equals min, when every
    sample is that value and the harmonic mean is exactly
    it, including 0.0 with no ops), so it reads None
    there too; likewise a bucket built before rms was
    kept cannot derive it from the other fields (except
    where max equals min, when every sample is that
    value and the root mean square is exactly it,
    including 0.0 with no ops), so it reads None there
    too; a bucket built before trimean was kept derives
    it from its p25, p50 and p75 where all three were
    kept (including where max equals min, when all
    three are that value and the trimean is exactly
    it, including 0.0 with no ops), and reads None
    where any quartile is unknown, not a fabricated 0;
    a bucket built before midhinge was kept derives
    it from its p25 and p75 where both were kept
    (including where max equals min, when both are
    that value and the midhinge is exactly it,
    including 0.0 with no ops), and reads None where
    either quartile is unknown, not a fabricated 0;
    a bucket built before midrange was kept derives
    it from its min and max where both were kept
    (including where max equals min, when the
    midrange is exactly that value, including 0.0
    with no ops), and reads None where either is
    unknown, not a fabricated 0.
    Errors landing
    after the
    last successful op extend the buckets (0 ops, 0.0
    mean/max/p99/p95/p50/min/spread/stddev/p90/p75/p25/p10/p5/p1/p99.9/p99.99/p99.999/iqr/mad/geomean/harmonic/rms/trimean/midhinge/midrange)
    instead of being dropped — including a run where nothing
    succeeded, whose failure seconds still show — so the counts
    sum to the run's error total. A recorded run with no
    failures reads a real 0 and an empty map; a result built
    before error times were kept (or with unusable hand-made
    times) reads None (null in JSON, n/a in Markdown/CSV), not
    a fabricated 0 — the total, the per-op error split, the
    per-client error split, the per-client op split, the
    per-op op split, the per-op mean split, the per-client
    mean split, the per-op max split, the per-client
    max split, the per-op p99 split, the per-client
    p99 split, the per-op p95 split, the per-client
    p95 split, the per-op p50 split, the per-client
    p50 split, the per-op min split, the per-client
    min split, the per-op spread split, the per-client
    spread split, the per-op stddev split, the
    per-client stddev split, the per-op p90 split, the
    per-client p90 split, the per-op p75 split, the
    per-client p75 split, the per-op p25 split, the
    per-client p25 split, the per-op p10 split, the
    per-client p10 split, the per-op p5 split, the
    per-client p5 split, the per-op p1 split, the
    per-client p1 split, the per-op p99.9 split, the
    per-client p99.9 split, the per-op p99.99 split,
    the per-client p99.99 split, the per-op p99.999
    split, the per-client p99.999 split, the per-op
    IQR split, the per-client IQR split, the per-op
    MAD split, the per-client MAD split, the per-op
    geomean split, the per-client geomean split, the
    per-op harmonic split, the per-client harmonic
    split, the per-op rms split, the per-client rms
    split, the per-op trimean split, the per-client
    trimean split, the per-op midhinge split, the
    per-client midhinge split, the per-op midrange
    split and the per-client midrange split are judged
    separately, so a result
    that
    kept some of those times but not others still shows the
    splits it kept.
    Buckets are copies;
    the result's own series is untouched.
    """
    series = result.time_series
    counts = result.error_time_series
    per_op = result.per_op_error_time_series
    per_client = result.per_client_error_time_series
    per_client_ops = result.per_client_time_series
    per_op_ops = result.per_op_time_series
    per_op_mean = result.per_op_mean_time_series
    per_client_mean = result.per_client_mean_time_series
    per_op_max = result.per_op_max_time_series
    per_client_max = result.per_client_max_time_series
    per_op_p99 = result.per_op_p99_time_series
    per_client_p99 = result.per_client_p99_time_series
    per_op_p95 = result.per_op_p95_time_series
    per_client_p95 = result.per_client_p95_time_series
    per_op_p50 = result.per_op_p50_time_series
    per_client_p50 = result.per_client_p50_time_series
    per_op_min = result.per_op_min_time_series
    per_client_min = result.per_client_min_time_series
    per_op_spread = result.per_op_spread_time_series
    per_client_spread = result.per_client_spread_time_series
    per_op_stddev = result.per_op_stddev_time_series
    per_client_stddev = result.per_client_stddev_time_series
    per_op_p90 = result.per_op_p90_time_series
    per_client_p90 = result.per_client_p90_time_series
    per_op_p75 = result.per_op_p75_time_series
    per_client_p75 = result.per_client_p75_time_series
    per_op_p25 = result.per_op_p25_time_series
    per_client_p25 = result.per_client_p25_time_series
    per_op_p10 = result.per_op_p10_time_series
    per_client_p10 = result.per_client_p10_time_series
    per_op_p5 = result.per_op_p5_time_series
    per_client_p5 = result.per_client_p5_time_series
    per_op_p1 = result.per_op_p1_time_series
    per_client_p1 = result.per_client_p1_time_series
    per_op_p99_9 = result.per_op_p99_9_time_series
    per_client_p99_9 = result.per_client_p99_9_time_series
    per_op_p99_99 = result.per_op_p99_99_time_series
    per_client_p99_99 = result.per_client_p99_99_time_series
    per_op_p99_999 = result.per_op_p99_999_time_series
    per_client_p99_999 = result.per_client_p99_999_time_series
    per_op_iqr = result.per_op_iqr_time_series
    per_client_iqr = result.per_client_iqr_time_series
    per_op_mad = result.per_op_mad_time_series
    per_client_mad = result.per_client_mad_time_series
    per_op_geomean = result.per_op_geomean_time_series
    per_client_geomean = result.per_client_geomean_time_series
    per_op_harmonic = result.per_op_harmonic_time_series
    per_client_harmonic = \
        result.per_client_harmonic_time_series
    per_op_rms = result.per_op_rms_time_series
    per_client_rms = result.per_client_rms_time_series
    per_op_trimean = result.per_op_trimean_time_series
    per_client_trimean = \
        result.per_client_trimean_time_series
    per_op_midhinge = result.per_op_midhinge_time_series
    per_client_midhinge = \
        result.per_client_midhinge_time_series
    per_op_midrange = result.per_op_midrange_time_series
    per_client_midrange = \
        result.per_client_midrange_time_series
    n = len(series)
    if counts is not None:
        n = max(n, len(counts))
    if per_op is not None:
        n = max(n, len(per_op))
    if per_client is not None:
        n = max(n, len(per_client))
    if per_client_ops is not None:
        n = max(n, len(per_client_ops))
    if per_op_ops is not None:
        n = max(n, len(per_op_ops))
    if per_op_mean is not None:
        n = max(n, len(per_op_mean))
    if per_client_mean is not None:
        n = max(n, len(per_client_mean))
    if per_op_max is not None:
        n = max(n, len(per_op_max))
    if per_client_max is not None:
        n = max(n, len(per_client_max))
    if per_op_p99 is not None:
        n = max(n, len(per_op_p99))
    if per_client_p99 is not None:
        n = max(n, len(per_client_p99))
    if per_op_p95 is not None:
        n = max(n, len(per_op_p95))
    if per_client_p95 is not None:
        n = max(n, len(per_client_p95))
    if per_op_p50 is not None:
        n = max(n, len(per_op_p50))
    if per_client_p50 is not None:
        n = max(n, len(per_client_p50))
    if per_op_min is not None:
        n = max(n, len(per_op_min))
    if per_client_min is not None:
        n = max(n, len(per_client_min))
    if per_op_spread is not None:
        n = max(n, len(per_op_spread))
    if per_client_spread is not None:
        n = max(n, len(per_client_spread))
    if per_op_stddev is not None:
        n = max(n, len(per_op_stddev))
    if per_client_stddev is not None:
        n = max(n, len(per_client_stddev))
    if per_op_p90 is not None:
        n = max(n, len(per_op_p90))
    if per_client_p90 is not None:
        n = max(n, len(per_client_p90))
    if per_op_p75 is not None:
        n = max(n, len(per_op_p75))
    if per_client_p75 is not None:
        n = max(n, len(per_client_p75))
    if per_op_p25 is not None:
        n = max(n, len(per_op_p25))
    if per_client_p25 is not None:
        n = max(n, len(per_client_p25))
    if per_op_p10 is not None:
        n = max(n, len(per_op_p10))
    if per_client_p10 is not None:
        n = max(n, len(per_client_p10))
    if per_op_p5 is not None:
        n = max(n, len(per_op_p5))
    if per_client_p5 is not None:
        n = max(n, len(per_client_p5))
    if per_op_p1 is not None:
        n = max(n, len(per_op_p1))
    if per_client_p1 is not None:
        n = max(n, len(per_client_p1))
    if per_op_p99_9 is not None:
        n = max(n, len(per_op_p99_9))
    if per_client_p99_9 is not None:
        n = max(n, len(per_client_p99_9))
    if per_op_p99_99 is not None:
        n = max(n, len(per_op_p99_99))
    if per_client_p99_99 is not None:
        n = max(n, len(per_client_p99_99))
    if per_op_p99_999 is not None:
        n = max(n, len(per_op_p99_999))
    if per_client_p99_999 is not None:
        n = max(n, len(per_client_p99_999))
    if per_op_iqr is not None:
        n = max(n, len(per_op_iqr))
    if per_client_iqr is not None:
        n = max(n, len(per_client_iqr))
    if per_op_mad is not None:
        n = max(n, len(per_op_mad))
    if per_client_mad is not None:
        n = max(n, len(per_client_mad))
    if per_op_geomean is not None:
        n = max(n, len(per_op_geomean))
    if per_client_geomean is not None:
        n = max(n, len(per_client_geomean))
    if per_op_harmonic is not None:
        n = max(n, len(per_op_harmonic))
    if per_client_harmonic is not None:
        n = max(n, len(per_client_harmonic))
    if per_op_rms is not None:
        n = max(n, len(per_op_rms))
    if per_client_rms is not None:
        n = max(n, len(per_client_rms))
    if per_op_trimean is not None:
        n = max(n, len(per_op_trimean))
    if per_client_trimean is not None:
        n = max(n, len(per_client_trimean))
    if per_op_midhinge is not None:
        n = max(n, len(per_op_midhinge))
    if per_client_midhinge is not None:
        n = max(n, len(per_client_midhinge))
    if per_op_midrange is not None:
        n = max(n, len(per_op_midrange))
    if per_client_midrange is not None:
        n = max(n, len(per_client_midrange))
    buckets = []
    for i in range(n):
        if i < len(series):
            bucket = dict(series[i])
        else:
            bucket = {"second": i, "ops": 0,
                      "mean_ms": 0.0, "max_ms": 0.0,
                      "p99_ms": 0.0, "p95_ms": 0.0,
                      "p50_ms": 0.0, "min_ms": 0.0,
                      "spread_ms": 0.0, "stddev_ms": 0.0,
                      "p90_ms": 0.0, "p75_ms": 0.0,
                      "p25_ms": 0.0, "p10_ms": 0.0,
                      "p5_ms": 0.0, "p1_ms": 0.0,
                      "p99_9_ms": 0.0, "p99_99_ms": 0.0,
                      "p99_999_ms": 0.0, "iqr_ms": 0.0,
                      "mad_ms": 0.0, "geomean_ms": 0.0,
                      "harmonic_ms": 0.0, "rms_ms": 0.0,
                      "trimean_ms": 0.0,
                      "midhinge_ms": 0.0,
                      "midrange_ms": 0.0}
        bucket["errors"] = (counts[i] if counts is not None
                            and i < len(counts) else None)
        bucket["errors_by_op"] = (
            dict(per_op[i]["errors_by_op"])
            if per_op is not None and i < len(per_op) else None)
        bucket["errors_by_client"] = (
            dict(per_client[i]["errors_by_client"])
            if per_client is not None and i < len(per_client)
            else None)
        bucket["ops_by_client"] = (
            dict(per_client_ops[i]["ops_by_client"])
            if per_client_ops is not None
            and i < len(per_client_ops) else None)
        bucket["ops_by_op"] = (
            dict(per_op_ops[i]["ops_by_op"])
            if per_op_ops is not None
            and i < len(per_op_ops) else None)
        # An op absent from the map (it only ever failed, or
        # another result named it) has no mean that second;
        # readers render that n/a, like a recorded op that
        # completed nothing, whose entry is None.
        bucket["mean_ms_by_op"] = (
            dict(per_op_mean[i]["mean_ms_by_op"])
            if per_op_mean is not None
            and i < len(per_op_mean) else None)
        # A client absent from the map (it only ever failed, or
        # another result named it) has no mean that second;
        # readers render that n/a, like a recorded client that
        # completed nothing, whose entry is None.
        bucket["mean_ms_by_client"] = (
            dict(per_client_mean[i]["mean_ms_by_client"])
            if per_client_mean is not None
            and i < len(per_client_mean) else None)
        # An op absent from the map (it only ever failed, or
        # another result named it) has no max that second;
        # readers render that n/a, like a recorded op that
        # completed nothing, whose entry is None.
        bucket["max_ms_by_op"] = (
            dict(per_op_max[i]["max_ms_by_op"])
            if per_op_max is not None
            and i < len(per_op_max) else None)
        # A client absent from the map (it only ever failed,
        # or another result named it) has no max that second;
        # readers render that n/a, like a recorded client that
        # completed nothing, whose entry is None.
        bucket["max_ms_by_client"] = (
            dict(per_client_max[i]["max_ms_by_client"])
            if per_client_max is not None
            and i < len(per_client_max) else None)
        # An op absent from the map (it only ever failed, or
        # another result named it) has no p99 that second;
        # readers render that n/a, like a recorded op that
        # completed nothing, whose entry is None.
        bucket["p99_ms_by_op"] = (
            dict(per_op_p99[i]["p99_ms_by_op"])
            if per_op_p99 is not None
            and i < len(per_op_p99) else None)
        # A client absent from the map (it only ever failed,
        # or another result named it) has no p99 that second;
        # readers render that n/a, like a recorded client that
        # completed nothing, whose entry is None.
        bucket["p99_ms_by_client"] = (
            dict(per_client_p99[i]["p99_ms_by_client"])
            if per_client_p99 is not None
            and i < len(per_client_p99) else None)
        # An op absent from the map (it only ever failed, or
        # another result named it) has no p95 that second;
        # readers render that n/a, like a recorded op that
        # completed nothing, whose entry is None.
        bucket["p95_ms_by_op"] = (
            dict(per_op_p95[i]["p95_ms_by_op"])
            if per_op_p95 is not None
            and i < len(per_op_p95) else None)
        # A client absent from the map (it only ever failed,
        # or another result named it) has no p95 that second;
        # readers render that n/a, like a recorded client
        # that completed nothing, whose entry is None.
        bucket["p95_ms_by_client"] = (
            dict(per_client_p95[i]["p95_ms_by_client"])
            if per_client_p95 is not None
            and i < len(per_client_p95) else None)
        # An op absent from the map (it only ever failed, or
        # another result named it) has no p50 that second;
        # readers render that n/a, like a recorded op that
        # completed nothing, whose entry is None.
        bucket["p50_ms_by_op"] = (
            dict(per_op_p50[i]["p50_ms_by_op"])
            if per_op_p50 is not None
            and i < len(per_op_p50) else None)
        # A client absent from the map (it only ever failed,
        # or another result named it) has no p50 that second;
        # readers render that n/a, like a recorded client
        # that completed nothing, whose entry is None.
        bucket["p50_ms_by_client"] = (
            dict(per_client_p50[i]["p50_ms_by_client"])
            if per_client_p50 is not None
            and i < len(per_client_p50) else None)
        # An op absent from the map (it only ever failed, or
        # another result named it) has no min that second;
        # readers render that n/a, like a recorded op that
        # completed nothing, whose entry is None.
        bucket["min_ms_by_op"] = (
            dict(per_op_min[i]["min_ms_by_op"])
            if per_op_min is not None
            and i < len(per_op_min) else None)
        # A client absent from the map (it only ever failed,
        # or another result named it) has no min that second;
        # readers render that n/a, like a recorded client
        # that completed nothing, whose entry is None.
        bucket["min_ms_by_client"] = (
            dict(per_client_min[i]["min_ms_by_client"])
            if per_client_min is not None
            and i < len(per_client_min) else None)
        # An op absent from the map (it only ever failed, or
        # another result named it) has no spread that second;
        # readers render that n/a, like a recorded op that
        # completed nothing, whose entry is None.
        bucket["spread_ms_by_op"] = (
            dict(per_op_spread[i]["spread_ms_by_op"])
            if per_op_spread is not None
            and i < len(per_op_spread) else None)
        # A client absent from the map (it only ever failed,
        # or another result named it) has no spread that
        # second; readers render that n/a, like a recorded
        # client that completed nothing, whose entry is None.
        bucket["spread_ms_by_client"] = (
            dict(per_client_spread[i]["spread_ms_by_client"])
            if per_client_spread is not None
            and i < len(per_client_spread) else None)
        # An op absent from the map (it only ever failed, or
        # another result named it) has no stddev that second;
        # readers render that n/a, like a recorded op that
        # completed nothing, whose entry is None.
        bucket["stddev_ms_by_op"] = (
            dict(per_op_stddev[i]["stddev_ms_by_op"])
            if per_op_stddev is not None
            and i < len(per_op_stddev) else None)
        # A client absent from the map (it only ever failed,
        # or another result named it) has no stddev that
        # second; readers render that n/a, like a recorded
        # client that completed nothing, whose entry is None.
        bucket["stddev_ms_by_client"] = (
            dict(per_client_stddev[i]["stddev_ms_by_client"])
            if per_client_stddev is not None
            and i < len(per_client_stddev) else None)
        # An op absent from the map (it only ever failed, or
        # another result named it) has no p90 that second;
        # readers render that n/a, like a recorded op that
        # completed nothing, whose entry is None.
        bucket["p90_ms_by_op"] = (
            dict(per_op_p90[i]["p90_ms_by_op"])
            if per_op_p90 is not None
            and i < len(per_op_p90) else None)
        # A client absent from the map (it only ever failed,
        # or another result named it) has no p90 that
        # second; readers render that n/a, like a recorded
        # client that completed nothing, whose entry is
        # None.
        bucket["p90_ms_by_client"] = (
            dict(per_client_p90[i]["p90_ms_by_client"])
            if per_client_p90 is not None
            and i < len(per_client_p90) else None)
        # An op absent from the map (it only ever failed, or
        # another result named it) has no p75 that second;
        # readers render that n/a, like a recorded op that
        # completed nothing, whose entry is None.
        bucket["p75_ms_by_op"] = (
            dict(per_op_p75[i]["p75_ms_by_op"])
            if per_op_p75 is not None
            and i < len(per_op_p75) else None)
        # A client absent from the map (it only ever failed,
        # or another result named it) has no p75 that
        # second; readers render that n/a, like a recorded
        # client that completed nothing, whose entry is
        # None.
        bucket["p75_ms_by_client"] = (
            dict(per_client_p75[i]["p75_ms_by_client"])
            if per_client_p75 is not None
            and i < len(per_client_p75) else None)
        # An op absent from the map (it only ever failed, or
        # another result named it) has no p25 that second;
        # readers render that n/a, like a recorded op that
        # completed nothing, whose entry is None.
        bucket["p25_ms_by_op"] = (
            dict(per_op_p25[i]["p25_ms_by_op"])
            if per_op_p25 is not None
            and i < len(per_op_p25) else None)
        # A client absent from the map (it only ever failed,
        # or another result named it) has no p25 that
        # second; readers render that n/a, like a recorded
        # client that completed nothing, whose entry is
        # None.
        bucket["p25_ms_by_client"] = (
            dict(per_client_p25[i]["p25_ms_by_client"])
            if per_client_p25 is not None
            and i < len(per_client_p25) else None)
        # An op absent from the map (it only ever failed, or
        # another result named it) has no p10 that second;
        # readers render that n/a, like a recorded op that
        # completed nothing, whose entry is None.
        bucket["p10_ms_by_op"] = (
            dict(per_op_p10[i]["p10_ms_by_op"])
            if per_op_p10 is not None
            and i < len(per_op_p10) else None)
        # A client absent from the map (it only ever failed,
        # or another result named it) has no p10 that
        # second; readers render that n/a, like a recorded
        # client that completed nothing, whose entry is
        # None.
        bucket["p10_ms_by_client"] = (
            dict(per_client_p10[i]["p10_ms_by_client"])
            if per_client_p10 is not None
            and i < len(per_client_p10) else None)
        # An op absent from the map (it only ever failed, or
        # another result named it) has no p5 that second;
        # readers render that n/a, like a recorded op that
        # completed nothing, whose entry is None.
        bucket["p5_ms_by_op"] = (
            dict(per_op_p5[i]["p5_ms_by_op"])
            if per_op_p5 is not None
            and i < len(per_op_p5) else None)
        # A client absent from the map (it only ever failed,
        # or another result named it) has no p5 that
        # second; readers render that n/a, like a recorded
        # client that completed nothing, whose entry is
        # None.
        bucket["p5_ms_by_client"] = (
            dict(per_client_p5[i]["p5_ms_by_client"])
            if per_client_p5 is not None
            and i < len(per_client_p5) else None)
        # An op absent from the map (it only ever failed, or
        # another result named it) has no p1 that second;
        # readers render that n/a, like a recorded op that
        # completed nothing, whose entry is None.
        bucket["p1_ms_by_op"] = (
            dict(per_op_p1[i]["p1_ms_by_op"])
            if per_op_p1 is not None
            and i < len(per_op_p1) else None)
        # A client absent from the map (it only ever failed,
        # or another result named it) has no p1 that
        # second; readers render that n/a, like a recorded
        # client that completed nothing, whose entry is
        # None.
        bucket["p1_ms_by_client"] = (
            dict(per_client_p1[i]["p1_ms_by_client"])
            if per_client_p1 is not None
            and i < len(per_client_p1) else None)
        # An op absent from the map (it only ever failed, or
        # another result named it) has no p99.9 that second;
        # readers render that n/a, like a recorded op that
        # completed nothing, whose entry is None.
        bucket["p99_9_ms_by_op"] = (
            dict(per_op_p99_9[i]["p99_9_ms_by_op"])
            if per_op_p99_9 is not None
            and i < len(per_op_p99_9) else None)
        # A client absent from the map (it only ever failed,
        # or another result named it) has no p99.9 that
        # second; readers render that n/a, like a recorded
        # client that completed nothing, whose entry is
        # None.
        bucket["p99_9_ms_by_client"] = (
            dict(per_client_p99_9[i]["p99_9_ms_by_client"])
            if per_client_p99_9 is not None
            and i < len(per_client_p99_9) else None)
        # An op absent from the map (it only ever failed, or
        # another result named it) has no p99.99 that second;
        # readers render that n/a, like a recorded op that
        # completed nothing, whose entry is None.
        bucket["p99_99_ms_by_op"] = (
            dict(per_op_p99_99[i]["p99_99_ms_by_op"])
            if per_op_p99_99 is not None
            and i < len(per_op_p99_99) else None)
        # A client absent from the map (it only ever failed,
        # or another result named it) has no p99.99 that
        # second; readers render that n/a, like a recorded
        # client that completed nothing, whose entry is
        # None.
        bucket["p99_99_ms_by_client"] = (
            dict(per_client_p99_99[i]["p99_99_ms_by_client"])
            if per_client_p99_99 is not None
            and i < len(per_client_p99_99) else None)
        # An op absent from the map (it only ever failed, or
        # another result named it) has no p99.999 that second;
        # readers render that n/a, like a recorded op that
        # completed nothing, whose entry is None.
        bucket["p99_999_ms_by_op"] = (
            dict(per_op_p99_999[i]["p99_999_ms_by_op"])
            if per_op_p99_999 is not None
            and i < len(per_op_p99_999) else None)
        # A client absent from the map (it only ever failed,
        # or another result named it) has no p99.999 that
        # second; readers render that n/a, like a recorded
        # client that completed nothing, whose entry is
        # None.
        bucket["p99_999_ms_by_client"] = (
            dict(per_client_p99_999[i]["p99_999_ms_by_client"])
            if per_client_p99_999 is not None
            and i < len(per_client_p99_999) else None)
        # An op absent from the map (it only ever failed, or
        # another result named it) has no IQR that second;
        # readers render that n/a, like a recorded op that
        # completed nothing, whose entry is None.
        bucket["iqr_ms_by_op"] = (
            dict(per_op_iqr[i]["iqr_ms_by_op"])
            if per_op_iqr is not None
            and i < len(per_op_iqr) else None)
        # A client absent from the map (it only ever failed,
        # or another result named it) has no IQR that second;
        # readers render that n/a, like a recorded client
        # that completed nothing, whose entry is None.
        bucket["iqr_ms_by_client"] = (
            dict(per_client_iqr[i]["iqr_ms_by_client"])
            if per_client_iqr is not None
            and i < len(per_client_iqr) else None)
        # An op absent from the map (it only ever failed, or
        # another result named it) has no MAD that second;
        # readers render that n/a, like a recorded op that
        # completed nothing, whose entry is None.
        bucket["mad_ms_by_op"] = (
            dict(per_op_mad[i]["mad_ms_by_op"])
            if per_op_mad is not None
            and i < len(per_op_mad) else None)
        # A client absent from the map (it only ever failed,
        # or another result named it) has no MAD that second;
        # readers render that n/a, like a recorded client
        # that completed nothing, whose entry is None.
        bucket["mad_ms_by_client"] = (
            dict(per_client_mad[i]["mad_ms_by_client"])
            if per_client_mad is not None
            and i < len(per_client_mad) else None)
        # An op absent from the map (it only ever failed, or
        # another result named it) has no geomean that
        # second; readers render that n/a, like a recorded
        # op that completed nothing, whose entry is None.
        bucket["geomean_ms_by_op"] = (
            dict(per_op_geomean[i]["geomean_ms_by_op"])
            if per_op_geomean is not None
            and i < len(per_op_geomean) else None)
        # A client absent from the map (it only ever failed,
        # or another result named it) has no geomean that
        # second; readers render that n/a, like a recorded
        # client that completed nothing, whose entry is None.
        bucket["geomean_ms_by_client"] = (
            dict(per_client_geomean[i]["geomean_ms_by_client"])
            if per_client_geomean is not None
            and i < len(per_client_geomean) else None)
        # An op absent from the map (it only ever failed, or
        # another result named it) has no harmonic mean that
        # second; readers render that n/a, like a recorded
        # op that completed nothing, whose entry is None.
        bucket["harmonic_ms_by_op"] = (
            dict(per_op_harmonic[i]["harmonic_ms_by_op"])
            if per_op_harmonic is not None
            and i < len(per_op_harmonic) else None)
        # A client absent from the map (it only ever failed,
        # or another result named it) has no harmonic mean
        # that second; readers render that n/a, like a
        # recorded client that completed nothing, whose
        # entry is None.
        bucket["harmonic_ms_by_client"] = (
            dict(per_client_harmonic[i]
                 ["harmonic_ms_by_client"])
            if per_client_harmonic is not None
            and i < len(per_client_harmonic) else None)
        # An op absent from the map (it only ever failed, or
        # another result named it) has no root mean square
        # that second; readers render that n/a, like a
        # recorded op that completed nothing, whose entry
        # is None.
        bucket["rms_ms_by_op"] = (
            dict(per_op_rms[i]["rms_ms_by_op"])
            if per_op_rms is not None
            and i < len(per_op_rms) else None)
        # A client absent from the map (it only ever failed,
        # or another result named it) has no root mean
        # square that second; readers render that n/a, like
        # a recorded client that completed nothing, whose
        # entry is None.
        bucket["rms_ms_by_client"] = (
            dict(per_client_rms[i]["rms_ms_by_client"])
            if per_client_rms is not None
            and i < len(per_client_rms) else None)
        # An op absent from the map (it only ever failed, or
        # another result named it) has no trimean that
        # second; readers render that n/a, like a recorded
        # op that completed nothing, whose entry is None.
        bucket["trimean_ms_by_op"] = (
            dict(per_op_trimean[i]["trimean_ms_by_op"])
            if per_op_trimean is not None
            and i < len(per_op_trimean) else None)
        # A client absent from the map (it only ever
        # failed, or another result named it) has no
        # trimean that second; readers render that n/a,
        # like a recorded client that completed nothing,
        # whose entry is None.
        bucket["trimean_ms_by_client"] = (
            dict(per_client_trimean[i]
                 ["trimean_ms_by_client"])
            if per_client_trimean is not None
            and i < len(per_client_trimean) else None)
        # An op absent from the map (it only ever failed, or
        # another result named it) has no midhinge that
        # second; readers render that n/a, like a recorded
        # op that completed nothing, whose entry is None.
        bucket["midhinge_ms_by_op"] = (
            dict(per_op_midhinge[i]["midhinge_ms_by_op"])
            if per_op_midhinge is not None
            and i < len(per_op_midhinge) else None)
        # A client absent from the map (it only ever failed,
        # or another result named it) has no midhinge that
        # second; readers render that n/a, like a recorded
        # client that completed nothing, whose entry is None.
        bucket["midhinge_ms_by_client"] = (
            dict(per_client_midhinge[i]
                 ["midhinge_ms_by_client"])
            if per_client_midhinge is not None
            and i < len(per_client_midhinge) else None)
        # An op absent from the map (it only ever failed, or
        # another result named it) has no midrange that
        # second; readers render that n/a, like a recorded
        # op that completed nothing, whose entry is None.
        bucket["midrange_ms_by_op"] = (
            dict(per_op_midrange[i]["midrange_ms_by_op"])
            if per_op_midrange is not None
            and i < len(per_op_midrange) else None)
        # A client absent from the map (it only ever failed,
        # or another result named it) has no midrange that
        # second; readers render that n/a, like a recorded
        # client that completed nothing, whose entry is None.
        bucket["midrange_ms_by_client"] = (
            dict(per_client_midrange[i]
                 ["midrange_ms_by_client"])
            if per_client_midrange is not None
            and i < len(per_client_midrange) else None)
        # A bucket built before spread was kept still
        # carries that second's max and min from the same
        # samples, so its spread is exactly their
        # difference (0.0 where both read 0.0).
        if "spread_ms" not in bucket:
            bucket["spread_ms"] = (bucket["max_ms"]
                                   - bucket["min_ms"])
        # A bucket built before stddev was kept cannot
        # derive it from max/min/mean alone — except where
        # max equals min, when every sample is that value
        # (including no ops and a single op) and the
        # standard deviation is exactly 0.0. Otherwise it
        # is unknown: None, not a fabricated 0.
        if "stddev_ms" not in bucket:
            bucket["stddev_ms"] = (
                0.0 if bucket["max_ms"] == bucket["min_ms"]
                else None)
        # A bucket built before p90 was kept cannot derive
        # it from the other percentiles — except where max
        # equals min, when every sample is that value
        # (including no ops, where both read 0.0) and the
        # p90 is exactly it. Otherwise it is unknown:
        # None, not a fabricated 0.
        if "p90_ms" not in bucket:
            bucket["p90_ms"] = (
                bucket["max_ms"]
                if bucket["max_ms"] == bucket["min_ms"]
                else None)
        # A bucket built before p75 was kept cannot derive
        # it from the other percentiles — except where max
        # equals min, when every sample is that value
        # (including no ops, where both read 0.0) and the
        # p75 is exactly it. Otherwise it is unknown:
        # None, not a fabricated 0.
        if "p75_ms" not in bucket:
            bucket["p75_ms"] = (
                bucket["max_ms"]
                if bucket["max_ms"] == bucket["min_ms"]
                else None)
        # A bucket built before p25 was kept cannot derive
        # it from the other percentiles — except where max
        # equals min, when every sample is that value
        # (including no ops, where both read 0.0) and the
        # p25 is exactly it. Otherwise it is unknown:
        # None, not a fabricated 0.
        if "p25_ms" not in bucket:
            bucket["p25_ms"] = (
                bucket["max_ms"]
                if bucket["max_ms"] == bucket["min_ms"]
                else None)
        # A bucket built before p10 was kept cannot derive
        # it from the other percentiles — except where max
        # equals min, when every sample is that value
        # (including no ops, where both read 0.0) and the
        # p10 is exactly it. Otherwise it is unknown:
        # None, not a fabricated 0.
        if "p10_ms" not in bucket:
            bucket["p10_ms"] = (
                bucket["max_ms"]
                if bucket["max_ms"] == bucket["min_ms"]
                else None)
        # A bucket built before p5 was kept cannot derive
        # it from the other percentiles — except where max
        # equals min, when every sample is that value
        # (including no ops, where both read 0.0) and the
        # p5 is exactly it. Otherwise it is unknown:
        # None, not a fabricated 0.
        if "p5_ms" not in bucket:
            bucket["p5_ms"] = (
                bucket["max_ms"]
                if bucket["max_ms"] == bucket["min_ms"]
                else None)
        # A bucket built before p1 was kept cannot derive
        # it from the other percentiles — except where max
        # equals min, when every sample is that value
        # (including no ops, where both read 0.0) and the
        # p1 is exactly it. Otherwise it is unknown:
        # None, not a fabricated 0.
        if "p1_ms" not in bucket:
            bucket["p1_ms"] = (
                bucket["max_ms"]
                if bucket["max_ms"] == bucket["min_ms"]
                else None)
        # A bucket built before p99.9 was kept cannot
        # derive it from the other percentiles — except
        # where max equals min, when every sample is that
        # value (including no ops, where both read 0.0)
        # and the p99.9 is exactly it. Otherwise it is
        # unknown: None, not a fabricated 0.
        if "p99_9_ms" not in bucket:
            bucket["p99_9_ms"] = (
                bucket["max_ms"]
                if bucket["max_ms"] == bucket["min_ms"]
                else None)
        # A bucket built before p99.99 was kept cannot
        # derive it from the other percentiles — except
        # where max equals min, when every sample is that
        # value (including no ops, where both read 0.0)
        # and the p99.99 is exactly it. Otherwise it is
        # unknown: None, not a fabricated 0.
        if "p99_99_ms" not in bucket:
            bucket["p99_99_ms"] = (
                bucket["max_ms"]
                if bucket["max_ms"] == bucket["min_ms"]
                else None)
        # A bucket built before p99.999 was kept cannot
        # derive it from the other percentiles — except
        # where max equals min, when every sample is that
        # value (including no ops, where both read 0.0)
        # and the p99.999 is exactly it. Otherwise it is
        # unknown: None, not a fabricated 0.
        if "p99_999_ms" not in bucket:
            bucket["p99_999_ms"] = (
                bucket["max_ms"]
                if bucket["max_ms"] == bucket["min_ms"]
                else None)
        # A bucket built before iqr was kept derives it
        # from its p75 and p25 where both are known (the
        # backfills above make both the sample value
        # where max equals min, so the iqr is exactly
        # 0.0 there, including no ops). Where either is
        # unknown it is unknown too: None, not a
        # fabricated 0.
        if "iqr_ms" not in bucket:
            bucket["iqr_ms"] = (
                bucket["p75_ms"] - bucket["p25_ms"]
                if bucket["p75_ms"] is not None
                and bucket["p25_ms"] is not None
                else None)
        # A bucket built before mad was kept cannot
        # derive it from the other fields — except where
        # max equals min, when every sample is that value
        # (including no ops, where both read 0.0) and the
        # median absolute deviation is exactly 0.0.
        # Otherwise it is unknown: None, not a
        # fabricated 0.
        if "mad_ms" not in bucket:
            bucket["mad_ms"] = (
                0.0 if bucket["max_ms"] == bucket["min_ms"]
                else None)
        # A bucket built before geomean was kept cannot
        # derive it from the other fields — except where
        # max equals min, when every sample is that value
        # (including no ops, where both read 0.0) and the
        # geometric mean is exactly it. Otherwise it is
        # unknown: None, not a fabricated 0.
        if "geomean_ms" not in bucket:
            bucket["geomean_ms"] = (
                bucket["max_ms"]
                if bucket["max_ms"] == bucket["min_ms"]
                else None)
        # A bucket built before harmonic was kept cannot
        # derive it from the other fields — except where
        # max equals min, when every sample is that value
        # (including no ops, where both read 0.0) and the
        # harmonic mean is exactly it. Otherwise it is
        # unknown: None, not a fabricated 0.
        if "harmonic_ms" not in bucket:
            bucket["harmonic_ms"] = (
                bucket["max_ms"]
                if bucket["max_ms"] == bucket["min_ms"]
                else None)
        # A bucket built before rms was kept cannot
        # derive it from the other fields — except where
        # max equals min, when every sample is that value
        # (including no ops, where both read 0.0) and the
        # root mean square is exactly it. Otherwise it is
        # unknown: None, not a fabricated 0.
        if "rms_ms" not in bucket:
            bucket["rms_ms"] = (
                bucket["max_ms"]
                if bucket["max_ms"] == bucket["min_ms"]
                else None)
        # A bucket built before trimean was kept derives
        # it from its p25, p50 and p75 where all three
        # are known (the backfills above make all three
        # the sample value where max equals min, so the
        # trimean is exactly it there, including 0.0
        # with no ops). Where any quartile is unknown it
        # is unknown too: None, not a fabricated 0.
        if "trimean_ms" not in bucket:
            bucket["trimean_ms"] = (
                (bucket["p25_ms"] + 2 * bucket["p50_ms"]
                 + bucket["p75_ms"]) / 4
                if bucket.get("p25_ms") is not None
                and bucket.get("p50_ms") is not None
                and bucket.get("p75_ms") is not None
                else None)
        # A bucket built before midhinge was kept
        # derives it from its p25 and p75 where both
        # are known (the backfills above make both the
        # sample value where max equals min, so the
        # midhinge is exactly it there, including 0.0
        # with no ops). Where either quartile is
        # unknown it is unknown too: None, not a
        # fabricated 0.
        if "midhinge_ms" not in bucket:
            bucket["midhinge_ms"] = (
                (bucket["p25_ms"] + bucket["p75_ms"]) / 2
                if bucket.get("p25_ms") is not None
                and bucket.get("p75_ms") is not None
                else None)
        # A bucket built before midrange was kept
        # derives it from its min and max where both
        # are known (where max equals min the midrange
        # is exactly that value, including 0.0 with no
        # ops). Where either is unknown it is unknown
        # too: None, not a fabricated 0.
        if "midrange_ms" not in bucket:
            bucket["midrange_ms"] = (
                (bucket["min_ms"] + bucket["max_ms"]) / 2
                if bucket.get("min_ms") is not None
                and bucket.get("max_ms") is not None
                else None)
        buckets.append(bucket)
    return buckets

def _sweep_entries_with_repeat_comparison(entries):
    """Sweep entries with each repeated step's comparison added.

    A step that ran ``--repeat`` more than once carries its
    fastest-vs-slowest repeat-run histogram comparison under
    ``repeat.histogram_comparison`` — the same dict the Markdown
    per-step repeat block renders, from the same shared helper,
    so the two views cannot disagree — including the fastest
    and slowest runs' per-op histograms under
    ``fastest_histograms_by_op`` and
    ``slowest_histograms_by_op``, the same maps the Markdown
    blocks next to the comparison table draw, and the comparison
    rows' per-op error counts (``errors_from`` for the slowest
    run, ``errors_to`` for the fastest run), so a shape move
    that came with failures reads as one — and the per-op
    ops/sec and p99 delta table under
    ``histogram_comparison.per_op_deltas`` — one row per op
    that ran, with the fastest and slowest runs' ops/sec and
    p99 and the percentage change of each, the same rows the
    Markdown per-step repeat block draws — and the per-op
    fastest-vs-slowest comparisons under
    ``histogram_comparison.per_op`` — one entry per op that ran,
    each the same dict the Markdown per-op sections render, so
    a step where one op's runs swing while the overall winner
    stays steady still names the op. Each run under
    ``repeat.runs`` also carries its total error count under
    ``errors`` — the same count the Markdown per-step repeat
    table's Errors column shows, null for a run with no
    numeric count. Every entry also carries its total error
    count under ``errors`` — its per-op counts under
    ``errors_by_op`` summed, the same count the Markdown sweep
    summary table's Errors column shows, null for a step with
    no usable counts (recorded before 0.95.0, or counts that
    are not all numbers), not a fabricated 0. Entries are
    copied, so the result's own sweep lists are untouched.
    """
    out = []
    for entry in entries:
        copied = dict(entry)
        copied["errors"] = _sweep_step_total_error_count(entry)
        repeated = entry.get("repeat")
        if not repeated or not repeated.get("runs"):
            out.append(copied)
            continue
        copied["repeat"] = dict(repeated)
        copied["repeat"]["runs"] = [
            {**run, "errors": _repeat_run_error_count(run)}
            if isinstance(run, dict) else run
            for run in repeated["runs"]
        ]
        comparison = _fastest_slowest_histogram_comparison(
            repeated["runs"])
        comparison["per_op"] = {
            op: _per_op_fastest_slowest_histogram_comparison(
                repeated["runs"], op)
            for op in _repeat_run_ops(repeated["runs"])
        }
        copied["repeat"]["histogram_comparison"] = comparison
        out.append(copied)
    return out


def _result_dict(result, top_n=5):
    doc = {
        "name": result.name,
        "ops": result.ops,
        "elapsed_s": result.elapsed_s,
        "ops_per_sec": result.ops_per_sec,
        "errors": result.errors,
        "error_sample": result.error_sample,
        "summary": result.summary,
        "per_op": result.per_op_summary,
        # Per-key latency stats for the hottest keys by access count:
        # count, mean, p50, p95, p99, min and max per key.
        "hot_keys": result.hot_key_summary(top_n),
        # Tail-latency attribution: which op, client, keyspace
        # segment or time window the slowest ops come from, and the
        # finding naming the dominant factor, if any.
        "tail": result.tail_report,
        "histogram": result.histogram,
        # Per-operation latency histograms: op name ("SET", "GET",
        # "INCR", "DEL") to the same log-spaced buckets as
        # ``histogram``, so a slow op type's latency shape shows
        # separately from the overall distribution. Ops that never
        # ran are left out.
        "histograms_by_op": result.per_op_histograms,
        # Per-second buckets (second, ops, mean/max/p99 latency),
        # each carrying that second's failed-op count under ``errors``,
        # its per-operation and per-client error splits under
        # ``errors_by_op`` and ``errors_by_client``, its
        # per-client successful-op split under ``ops_by_client``
        # (client indices as strings), its per-operation
        # successful-op split under ``ops_by_op`` and its
        # per-operation mean latencies under ``mean_ms_by_op``
        # (null for an op that completed nothing that second)
        # per-client mean latencies under
        # ``mean_ms_by_client`` (client indices as strings,
        # null for a client that completed nothing that second)
        # and its per-operation max latencies under
        # ``max_ms_by_op`` (null for an op that completed
        # nothing that second; the largest per-op max is the
        # bucket's overall max) and its per-client max
        # latencies under ``max_ms_by_client`` (client
        # indices as strings, null for a client that
        # completed nothing that second; the largest
        # per-client max is likewise the overall max), and
        # its overall per-second p99 under ``p99_ms``
        # (nearest-rank, 0.0 in a second with no ops, like
        # mean/max) and its per-operation p99 latencies under
        # ``p99_ms_by_op`` (nearest-rank, null for an op that
        # completed nothing that second) and its per-client
        # p99 latencies under ``p99_ms_by_client`` (client
        # indices as strings, nearest-rank, null for a client
        # that completed nothing that second), and its
        # overall per-second p95 under ``p95_ms``
        # (nearest-rank, 0.0 in a second with no ops, like
        # mean/max/p99) and its per-operation p95 latencies
        # under ``p95_ms_by_op`` (nearest-rank, null for an
        # op that completed nothing that second) and its
        # per-client p95 latencies under
        # ``p95_ms_by_client`` (client indices as strings,
        # nearest-rank, null for a client that completed
        # nothing that second), and its overall per-second
        # p50 under ``p50_ms`` (nearest-rank, 0.0 in a
        # second with no ops, like mean/max/p99/p95) and
        # its per-operation p50 latencies under
        # ``p50_ms_by_op`` (nearest-rank, null for an op
        # that completed nothing that second) and its
        # per-client p50 latencies under
        # ``p50_ms_by_client`` (client indices as strings,
        # nearest-rank, null for a client that completed
        # nothing that second), and its
        # overall per-second min under ``min_ms`` (that
        # second's fastest op, 0.0 in a second with no ops,
        # like mean/max/p99/p95/p50) and its per-operation
        # min latencies under ``min_ms_by_op`` (null for an
        # op that completed nothing that second; the
        # smallest per-op min is the bucket's overall min)
        # and its per-client min latencies under
        # ``min_ms_by_client`` (client indices as strings,
        # null for a client that completed nothing that
        # second; the smallest per-client min is likewise
        # the overall min), and its overall per-second
        # latency spread under ``spread_ms`` (that second's
        # max minus min, 0.0 in a second with no ops, like
        # mean/max/p99/p95/p50/min) and its per-operation
        # latency spreads under ``spread_ms_by_op`` (that
        # op's max minus min, null for an op that completed
        # nothing that second) and its per-client latency
        # spreads under ``spread_ms_by_client`` (client
        # indices as strings, that client's max minus min,
        # null for a client that completed nothing that
        # second), and its overall per-second latency
        # standard deviation under ``stddev_ms``
        # (population standard deviation around that
        # second's mean, 0.0 in a second with no ops, like
        # mean/max/p99/p95/p50/min/spread; null for a
        # bucket built before stddev was kept whose max
        # differs from its min, where it cannot be derived)
        # and its per-operation latency standard deviations
        # under ``stddev_ms_by_op`` (population standard
        # deviation around that op's mean, null for an op
        # that completed nothing that second) and its
        # per-client latency standard deviations under
        # ``stddev_ms_by_client`` (client indices as strings,
        # population standard deviation around that client's
        # mean, null for a client that completed nothing
        # that second), and its overall per-second p90 under
        # ``p90_ms`` (nearest-rank, 0.0 in a second with no
        # ops, like mean/max/p99/p95/p50/min/spread/stddev;
        # null for a bucket built before p90 was kept whose
        # max differs from its min, where it cannot be
        # derived) and its per-operation p90 latencies
        # under ``p90_ms_by_op`` (nearest-rank, null for an
        # op that completed nothing that second) and its
        # per-client p90 latencies under
        # ``p90_ms_by_client`` (client indices as strings,
        # nearest-rank, null for a client that completed
        # nothing that second), and its overall per-second
        # p75 under ``p75_ms`` (nearest-rank, 0.0 in a
        # second with no ops, like
        # mean/max/p99/p95/p50/min/spread/stddev/p90; null
        # for a bucket built before p75 was kept whose max
        # differs from its min, where it cannot be derived)
        # and its per-operation p75 latencies under
        # ``p75_ms_by_op`` (nearest-rank, null for an op
        # that completed nothing that second) and its
        # per-client p75 latencies under
        # ``p75_ms_by_client`` (client indices as strings,
        # nearest-rank, null for a client that completed
        # nothing that second), and its overall per-second
        # p25 under ``p25_ms`` (nearest-rank, 0.0 in a
        # second with no ops, like
        # mean/max/p99/p95/p50/min/spread/stddev/p90/p75; null
        # for a bucket built before p25 was kept whose max
        # differs from its min, where it cannot be derived)
        # and its per-operation p25 latencies under
        # ``p25_ms_by_op`` (nearest-rank, null for an op
        # that completed nothing that second) and its
        # per-client p25 latencies under
        # ``p25_ms_by_client`` (client indices as strings,
        # nearest-rank, null for a client that completed
        # nothing that second), and its overall per-second
        # p10 under ``p10_ms`` (nearest-rank, 0.0 in a
        # second with no ops, like
        # mean/max/p99/p95/p50/min/spread/stddev/p90/p75/p25;
        # null for a bucket built before p10 was kept whose
        # max differs from its min, where it cannot be
        # derived) and its per-operation p10 latencies under
        # ``p10_ms_by_op`` (nearest-rank, null for an op that
        # completed nothing that second) and its
        # per-client p10 latencies under
        # ``p10_ms_by_client`` (client indices as strings,
        # nearest-rank, null for a client that completed
        # nothing that second), and its overall per-second
        # p5 under ``p5_ms`` (nearest-rank, 0.0 in a
        # second with no ops, like
        # mean/max/p99/p95/p50/min/spread/stddev/p90/p75/p25/p10;
        # null for a bucket built before p5 was kept whose
        # max differs from its min, where it cannot be
        # derived) and its per-operation p5 latencies under
        # ``p5_ms_by_op`` (nearest-rank, null for an op that
        # completed nothing that second) and its
        # per-client p5 latencies under
        # ``p5_ms_by_client`` (client indices as strings,
        # nearest-rank, null for a client that completed
        # nothing that second), and its overall per-second
        # p1 under ``p1_ms`` (nearest-rank, 0.0 in a
        # second with no ops, like
        # mean/max/p99/p95/p50/min/spread/stddev/p90/p75/p25/p10/p5;
        # null for a bucket built before p1 was kept whose
        # max differs from its min, where it cannot be
        # derived) and its per-operation p1 latencies under
        # ``p1_ms_by_op`` (nearest-rank, null for an op that
        # completed nothing that second) and its
        # per-client p1 latencies under
        # ``p1_ms_by_client`` (client indices as strings,
        # nearest-rank, null for a client that completed
        # nothing that second), and its overall per-second
        # p99.9 under ``p99_9_ms`` (nearest-rank, 0.0 in a
        # second with no ops, like
        # mean/max/p99/p95/p50/min/spread/stddev/p90/p75/p25/p10/p5/p1;
        # null for a bucket built before p99.9 was kept
        # whose max differs from its min, where it cannot
        # be derived) and its per-operation p99.9 latencies
        # under ``p99_9_ms_by_op`` (nearest-rank, null for
        # an op that completed nothing that second) and its
        # per-client p99.9 latencies under
        # ``p99_9_ms_by_client`` (client indices as strings,
        # nearest-rank, null for a client that completed
        # nothing that second), and its overall per-second
        # p99.99 under ``p99_99_ms`` (nearest-rank, 0.0 in
        # a second with no ops, like
        # mean/max/p99/p95/p50/min/spread/stddev/p90/p75/p25/p10/p5/p1/p99.9;
        # null for a bucket built before p99.99 was kept
        # whose max differs from its min, where it cannot
        # be derived) and its per-operation p99.99 latencies
        # under ``p99_99_ms_by_op`` (nearest-rank, null for
        # an op that completed nothing that second) and its
        # per-client p99.99 latencies under
        # ``p99_99_ms_by_client`` (client indices as strings,
        # nearest-rank, null for a client that completed
        # nothing that second), and its overall per-second
        # p99.999 under ``p99_999_ms`` (nearest-rank, 0.0 in
        # a second with no ops, like
        # mean/max/p99/p95/p50/min/spread/stddev/p90/p75/p25/p10/p5/p1/p99.9/p99.99;
        # null for a bucket built before p99.999 was kept
        # whose max differs from its min, where it cannot
        # be derived) and its per-operation p99.999 latencies
        # under ``p99_999_ms_by_op`` (nearest-rank, null for
        # an op that completed nothing that second) and its
        # per-client p99.999 latencies under
        # ``p99_999_ms_by_client`` (client indices as strings,
        # nearest-rank, null for a client that completed
        # nothing that second), and its overall per-second
        # interquartile range under ``iqr_ms`` (p75 minus
        # p25, 0.0 in a second with no ops, like
        # mean/max/p99/p95/p50/min/spread/stddev/p90/p75/p25/p10/p5/p1/p99.9/p99.99/p99.999;
        # null for a bucket built before p75/p25 were kept
        # whose max differs from its min, where it cannot
        # be derived) and its per-operation interquartile
        # ranges under ``iqr_ms_by_op`` (that op's p75
        # minus its p25, null for an op that completed
        # nothing that second) and its per-client
        # interquartile ranges under ``iqr_ms_by_client``
        # (client indices as strings, that client's p75
        # minus its p25, null for a client that completed
        # nothing that second), and its overall per-second
        # median absolute deviation under ``mad_ms`` (the
        # median of |latency - p50| over that second's
        # samples, 0.0 in a second with no ops, like
        # mean/max/p99/p95/p50/min/spread/stddev/p90/p75/p25/p10/p5/p1/p99.9/p99.99/p99.999/iqr;
        # null for a bucket built before mad was kept
        # whose max differs from its min, where it cannot
        # be derived) and its per-operation median absolute
        # deviations under ``mad_ms_by_op`` (that op's median
        # of |latency - its p50|, null for an op that
        # completed nothing that second) and its per-client
        # median absolute deviations under
        # ``mad_ms_by_client`` (client indices as strings,
        # that client's median of |latency - its p50|, null
        # for a client that completed nothing that second),
        # and its overall per-second geometric mean latency
        # under ``geomean_ms`` (exp of the mean of the log
        # latencies over that second's samples, 0.0 in a
        # second with no ops, like
        # mean/max/p99/p95/p50/min/spread/stddev/p90/p75/p25/p10/p5/p1/p99.9/p99.99/p99.999/iqr/mad;
        # null for a bucket built before geomean was kept
        # whose max differs from its min, where it cannot
        # be derived) and its per-operation geometric mean
        # latencies under ``geomean_ms_by_op`` (that op's
        # exp of the mean of its log latencies, null for an
        # op that completed nothing that second) and its
        # per-client geometric mean latencies under
        # ``geomean_ms_by_client`` (client indices as
        # strings, that client's exp of the mean of its log
        # latencies, null for a client that completed
        # nothing that second), and its overall per-second
        # harmonic mean latency under ``harmonic_ms`` (the
        # reciprocal of the mean of the reciprocal latencies
        # over that second's samples, 0.0 in a second with
        # no ops or with a zero sample, like
        # mean/max/p99/p95/p50/min/spread/stddev/p90/p75/p25/p10/p5/p1/p99.9/p99.99/p99.999/iqr/mad/geomean;
        # null for a bucket built before harmonic was kept
        # whose max differs from its min, where it cannot
        # be derived) and its per-operation harmonic mean
        # latencies under ``harmonic_ms_by_op`` (that op's
        # reciprocal of the mean of its reciprocal
        # latencies, null for an op that completed nothing
        # that second) and its per-client harmonic mean
        # latencies under ``harmonic_ms_by_client``
        # (client indices as strings, that client's
        # reciprocal of the mean of its reciprocal
        # latencies, null for a client that completed
        # nothing that second), and its overall per-second
        # root mean square latency under ``rms_ms`` (the
        # square root of the mean of the squared latencies
        # over that second's samples, 0.0 in a second with
        # no ops, like
        # mean/max/p99/p95/p50/min/spread/stddev/p90/p75/p25/p10/p5/p1/p99.9/p99.99/p99.999/iqr/mad/geomean/harmonic;
        # null for a bucket built before rms was kept
        # whose max differs from its min, where it cannot
        # be derived) and its per-operation root mean
        # square latencies under ``rms_ms_by_op`` (that
        # op's square root of the mean of its squared
        # latencies, null for an op that completed nothing
        # that second) and its per-client root mean square
        # latencies under ``rms_ms_by_client`` (client
        # indices as strings, that client's square root of
        # the mean of its squared latencies, null for a
        # client that completed nothing that second), and
        # its overall per-second trimean latency under
        # ``trimean_ms`` ((p25 + 2*p50 + p75) / 4 over
        # that second's nearest-rank quartiles, 0.0 in a
        # second with no ops, like
        # mean/max/p99/p95/p50/min/spread/stddev/p90/p75/p25/p10/p5/p1/p99.9/p99.99/p99.999/iqr/mad/geomean/harmonic/rms;
        # null for a bucket built before trimean was kept
        # whose quartiles cannot be derived) and its
        # per-operation trimean latencies under
        # ``trimean_ms_by_op`` (that op's
        # (p25 + 2*p50 + p75) / 4 over its nearest-rank
        # quartiles, null for an op that completed nothing
        # that second) and its per-client trimean
        # latencies under ``trimean_ms_by_client``
        # (client indices as strings, that client's
        # (p25 + 2*p50 + p75) / 4 over its nearest-rank
        # quartiles, null for a client that completed
        # nothing that second), and its overall
        # per-second midhinge latency under
        # ``midhinge_ms`` ((p25 + p75) / 2 over that
        # second's nearest-rank quartiles, 0.0 in a
        # second with no ops, like
        # mean/max/p99/p95/p50/min/spread/stddev/p90/p75/p25/p10/p5/p1/p99.9/p99.99/p99.999/iqr/mad/geomean/harmonic/rms/trimean;
        # null for a bucket built before midhinge was
        # kept whose quartiles cannot be derived) and its
        # per-operation midhinge latencies under
        # ``midhinge_ms_by_op`` (that op's
        # (p25 + p75) / 2 over its nearest-rank
        # quartiles, null for an op that completed nothing
        # that second) and its per-client midhinge
        # latencies under ``midhinge_ms_by_client``
        # (client indices as strings, that client's
        # (p25 + p75) / 2 over its nearest-rank
        # quartiles, null for a client that completed
        # nothing that second), and its overall
        # per-second midrange latency under
        # ``midrange_ms`` ((min + max) / 2 over that
        # second's samples, 0.0 in a second with no
        # ops, like
        # mean/max/p99/p95/p50/min/spread/stddev/p90/p75/p25/p10/p5/p1/p99.9/p99.99/p99.999/iqr/mad/geomean/harmonic/rms/trimean/midhinge;
        # null for a bucket built before midrange was
        # kept whose min/max cannot be derived) and its
        # per-operation midrange latencies under
        # ``midrange_ms_by_op`` (that op's
        # (min + max) / 2 over its samples, null for an
        # op that completed nothing that second) and its
        # per-client midrange latencies under
        # ``midrange_ms_by_client`` (client indices as
        # strings, that client's (min + max) / 2 over its
        # samples, null for a client that completed
        # nothing that second)
        # — the
        # same
        # counts the
        # Markdown latency-over-time table and the CSV export
        # show, extended past the last successful op when errors
        # land later; null for a result built before those times
        # were kept.
        "time_series": _time_series_buckets(result),
        # Share of successful ops that hit the hottest 1% of keys
        # (~0.01 under uniform; much higher under zipfian).
        "hot_hit_rate": result.hot_hit_rate,
        # Ops run in the warmup phase, before measurement. They are
        # not part of ``ops`` and contribute no latencies.
        "warmup_ops": result.warmup_ops,
        # Keyspace sweep: one per-size summary per swept size
        # (keys, ops, ops/sec, mean and p99, plus the per-op latency
        # histograms of that run under ``histograms_by_op`` — the
        # same log-spaced buckets per op as the main run's — and
        # the per-op error counts of that run under
        # ``errors_by_op``); with
        # ``--repeat`` above 1 each size runs that many times, the
        # ops/sec and p99 are the medians over the runs, and the
        # entry carries the per-run values and the run-to-run
        # spread under ``repeat`` (``runs`` and ``spread``, the
        # same shapes as the main run's ``repeat``), plus the
        # fastest-vs-slowest repeat-run histogram comparison
        # under ``repeat.histogram_comparison``, with the
        # per-op fastest-vs-slowest comparisons under its
        # ``per_op``; [] when no sweep ran.
        "keyspace_sweep": _sweep_entries_with_repeat_comparison(
            result.sweep),
        # Client-count sweep: one per-count summary per swept count
        # (clients, ops, ops/sec, mean and p99, plus the per-op
        # latency histograms of that run under
        # ``histograms_by_op``); with ``--repeat`` above 1 each
        # count runs that many times and the entry carries the
        # per-run values and spread under ``repeat``, plus the
        # fastest-vs-slowest repeat-run histogram comparison
        # under ``repeat.histogram_comparison``, with the
        # per-op fastest-vs-slowest comparisons under its
        # ``per_op``; [] when no sweep ran.
        "client_sweep": _sweep_entries_with_repeat_comparison(
            result.client_sweep),
        # Value-size sweep: one per-size summary per swept size
        # (value_size in bytes, ops, ops/sec, mean and p99, plus
        # the per-op latency histograms of that run under
        # ``histograms_by_op``); with ``--repeat`` above 1 each
        # size runs that many times and the entry carries the
        # per-run values and spread under ``repeat``, plus the
        # fastest-vs-slowest repeat-run histogram comparison
        # under ``repeat.histogram_comparison``, with the
        # per-op fastest-vs-slowest comparisons under its
        # ``per_op``; [] when no sweep ran.
        "value_size_sweep": _sweep_entries_with_repeat_comparison(
            result.value_sweep),
        # Pipeline-depth sweep: one per-depth summary per swept
        # depth (pipeline in commands per round trip, ops, ops/sec,
        # mean and p99, plus the per-op latency histograms of that
        # run under ``histograms_by_op``); with ``--repeat`` above 1
        # each depth runs that many times and the entry carries the
        # per-run values and spread under ``repeat``, plus the
        # fastest-vs-slowest repeat-run histogram comparison
        # under ``repeat.histogram_comparison``, with the
        # per-op fastest-vs-slowest comparisons under its
        # ``per_op``; [] when no sweep ran.
        "pipeline_sweep": _sweep_entries_with_repeat_comparison(
            result.pipeline_sweep),
        # Read:write mix sweep: one per-ratio summary per swept
        # ratio (mix as a "READ:WRITE" string, ops, ops/sec, mean
        # and p99, plus the per-op latency histograms of that run
        # under ``histograms_by_op``); with ``--repeat`` above 1
        # each ratio runs that many times and the entry carries the
        # per-run values and spread under ``repeat``, plus the
        # fastest-vs-slowest repeat-run histogram comparison
        # under ``repeat.histogram_comparison``, with the
        # per-op fastest-vs-slowest comparisons under its
        # ``per_op``; [] when no sweep ran.
        "mix_sweep": _sweep_entries_with_repeat_comparison(
            result.mix_sweep),
    }
    if result.repeat_runs:
        # Only a repeated run carries this: a single run's result
        # dict is unchanged. ``runs`` is one summary per run (run
        # index, ops, elapsed, ops/sec, errors, mean/p50/p95/p99,
        # per-op ops/sec, p50 and p99, and the per-operation
        # latency histograms of that run under
        # ``histograms_by_op`` — the same log-spaced buckets per
        # op as the main run's); the top-level ops/sec, summary
        # p99 and per-op figures are the medians over them.
        # ``histogram_comparison`` is the fastest-vs-slowest
        # repeat-run comparison — the same dict the Markdown
        # repeat section renders, so the two views cannot
        # disagree — including the fastest and slowest runs'
        # per-op histograms under ``fastest_histograms_by_op``
        # and ``slowest_histograms_by_op``, and the comparison
        # rows' per-op error counts (``errors_from`` for the
        # slowest run, ``errors_to`` for the fastest run); the
        # repeat section already draws every run's per-op block,
        # so the two shapes are visible there without a dedicated
        # block; and the per-op ops/sec and p99 delta table under
        # ``histogram_comparison.per_op_deltas`` — one row per
        # op that ran, with the fastest and slowest runs'
        # ops/sec and p99 and the percentage change of each,
        # the same rows the Markdown repeat section draws.
        # Its ``per_op`` carries one fastest-vs-slowest
        # comparison per op that ran — the op's own fastest and
        # slowest runs by that op's ops/sec, with the op's own
        # histogram comparison table and the picked runs' bucket
        # lists for the op under ``fastest_histogram`` and
        # ``slowest_histogram`` — the same dicts the
        # Markdown per-op sections render, and the same bucket
        # lists the per-op histogram blocks next to them draw,
        # so a repeat run where one op's runs swing while the
        # overall winner stays steady still names the op.
        comparison = _repeat_fastest_slowest_histogram_comparison(result)
        comparison["per_op"] = {
            op: _per_op_fastest_slowest_histogram_comparison(
                result.repeat_runs, op)
            for op in _repeat_run_ops(result.repeat_runs)
        }
        doc["repeat"] = {
            "runs": result.repeat_runs,
            "median_ops_per_sec": result.median_ops_per_sec,
            "median_p99_ms": result.median_p99_ms,
            "median_per_op": result.median_per_op,
            "histogram_comparison": comparison,
        }
        if result.repeat_spread:
            # Only a run repeated more than once carries a spread:
            # one run has no spread to report, so a single
            # ``--repeat 1`` run keeps the old shape. ``spread``
            # is min, median, max, spread (max - min) and spread
            # as a percentage of the median, for ops/sec and p99
            # overall and per operation.
            doc["repeat"]["spread"] = result.repeat_spread
    return doc


def to_json_dict(results, workload, command_line, comparison=None,
                 slo=None):
    """Build the JSON-serializable report document."""
    doc = {
        "tool": "kvbench",
        "version": __version__,
        "generated": datetime.now(timezone.utc).isoformat(),
        "python": (
            f"{sys.version.split()[0]} on {platform.system()} "
            f"{platform.machine()} ({platform.python_implementation()})"
        ),
        "command": command_line,
        "workload": _workload_dict(workload),
        "results": [_result_dict(r, workload.hot_keys) for r in results],
    }
    if comparison is not None:
        doc["comparison"] = comparison
    if slo is not None:
        doc["slo"] = slo
    return doc


def render_json(results, workload, command_line, comparison=None,
                slo=None):
    """Render the report as a JSON string."""
    return json.dumps(
        to_json_dict(results, workload, command_line, comparison, slo),
        indent=2,
    ) + "\n"


def write_json(results, workload, command_line, path, comparison=None,
               slo=None):
    """Write the JSON report to ``path`` and return its text."""
    text = render_json(results, workload, command_line, comparison, slo)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return text


# CSV header: one row per backend per second of the run.
_CSV_HEADER = ("backend", "second", "ops", "ops_per_sec",
               "mean_ms", "max_ms")


def render_csv(results):
    """Render per-second throughput as CSV text.

    One row per backend per second, from the same per-second series
    the Markdown report shows under Latency over time. Each row
    covers exactly one second, so ``ops_per_sec`` is the ops
    completed in that second; a row with 0 ops is a stall second.
    Results with no time series (built without completion times)
    contribute no rows — unless they carry error completion times,
    in which case their failure seconds still get rows (0 ops,
    0.000 mean/max/p99/p95/p50/min/spread/stddev/p90/p75/p25/p10/p5/p1/p99.9/p99.99/p99.999/iqr/mad/geomean/harmonic/rms/trimean/midhinge/midrange) so an
    all-failure run is not invisible.
    One column per operation type that ran or failed in any result
    (``set_ops``, ``get_ops``, ``incr_ops``, ``del_ops``) carries
    that op's successful ops in the same second, so per-op
    throughput over time plots directly too — the same split the
    JSON buckets carry under ``ops_by_op`` and the Markdown
    table's ``SET ops``-style columns show; the per-op counts sum
    to ``ops``, a recorded op that completed nothing (every
    attempt failed) reads a real 0, and a result built before
    completion times were kept by op reads ``n/a`` there. The
    ``errors`` column carries
    how many ops failed in that second, from the error completion
    times the runner records — appended after the per-op columns
    so existing column positions do not move. A recorded run with
    no errors reads 0 in every second; a result built before
    error times were kept reads ``n/a`` in every row, not a
    fabricated 0, and a second after the last successful op that
    holds only errors still gets its row. After ``errors``, one
    column per op that ran or failed in any result
    (``set_errors``, ``get_errors``, ``incr_errors``,
    ``del_errors``) carries that op's failed ops in the same
    second, next to its ``*_ops`` count, so which op failed in
    a second plots too; the per-op counts sum to ``errors``, a
    recorded op that failed nothing reads 0, and a result built
    before error times were kept by op reads ``n/a`` there.
    After the per-op error columns, one column per client that
    ran or failed in any result (``client_0_errors``,
    ``client_1_errors``, ...) carries that client's failed ops
    in the same second, so which client failed plots too; the
    per-client counts sum to ``errors``, a recorded client
    that failed nothing reads 0, and a result built before
    error times were kept by client reads ``n/a`` there. After
    those, one column per such client (``client_0_ops``,
    ``client_1_ops``, ...) carries that client's successful
    ops in the same second, so which client carried a second
    — and which stalled — plots too; the per-client counts sum
    to ``ops``, a recorded client that completed nothing reads
    0, and a result built before completion times were kept by
    client reads ``n/a`` there. After those, one column per op
    that ran or failed in any result (``set_mean_ms``,
    ``get_mean_ms``, ...) carries that op's mean latency in
    the same second, so which op slowed plots too; weighting
    each op's mean by its ``*_ops`` count reproduces
    ``mean_ms``, an op that completed nothing that second
    reads ``n/a`` (a mean over no ops is undefined, not
    0.000), and a result built before per-op completion times
    were kept — or whose per-op latencies do not line up with
    them — reads ``n/a`` there. After those, one column per
    client that ran or failed in any result
    (``client_0_mean_ms``, ``client_1_mean_ms``, ...) carries
    that client's mean latency in the same second, so which
    client slowed plots too; weighting each client's mean by
    its ``client_*_ops`` count reproduces ``mean_ms``, a
    client that completed nothing that second reads ``n/a``
    (not 0.000), and a result built before per-client
    completion times were kept — or whose per-client
    latencies do not line up with them — reads ``n/a`` there.
    After those, one column per op that ran or failed in any
    result (``set_max_ms``, ``get_max_ms``, ...) carries that
    op's max latency in the same second, so which op spiked
    plots too; the largest per-op max reproduces ``max_ms``,
    an op that completed nothing that second reads ``n/a``
    (not 0.000), and a result built before per-op completion
    times were kept — or whose per-op latencies do not line
    up with them — reads ``n/a`` there. After those, one
    column per client that ran or failed in any result
    (``client_0_max_ms``, ``client_1_max_ms``, ...) carries
    that client's max latency in the same second, so which
    client spiked plots too; the largest per-client max
    reproduces ``max_ms``, a client that completed nothing
    that second reads ``n/a`` (not 0.000), and a result
    built before per-client completion times were kept — or
    whose per-client latencies do not line up with them —
    reads ``n/a`` there. A ``p99_ms`` column, appended
    after those so existing positions do not move, carries
    that second's overall nearest-rank p99 latency — the same
    value the JSON bucket carries under ``p99_ms`` and the
    Markdown table's p99 column shows — so one outlier and a
    broadly slow second plot differently; a second with no
    ops reads 0.000 there, like ``mean_ms``/``max_ms``.
    After that, one column per op that ran or failed in any
    result (``set_p99_ms``, ``get_p99_ms``, ...) carries
    that op's nearest-rank p99 latency in the same second,
    so which op was broadly slow plots too; an op that
    completed nothing that second reads ``n/a`` (not
    0.000), and a result built before per-op completion
    times were kept — or whose per-op latencies do not line
    up with them — reads ``n/a`` there. After those, one
    column per client that ran or failed in any result
    (``client_0_p99_ms``, ``client_1_p99_ms``, ...) carries
    that client's nearest-rank p99 latency in the same
    second, so which client was broadly slow plots too; a
    client that completed nothing that second reads ``n/a``
    (not 0.000), and a result built before per-client
    completion times were kept — or whose per-client
    latencies do not line up with them — reads ``n/a``
    there. A ``p95_ms`` column, appended after those
    so existing positions do not move, carries that
    second's overall nearest-rank p95 latency — the same
    value the JSON bucket carries under ``p95_ms`` and the
    Markdown table's p95 column shows — so the shape
    between the mean and the p99 plots per second too; a
    second with no ops reads 0.000 there, like
    ``mean_ms``/``max_ms``/``p99_ms``. After that, one
    column per op that ran or failed in any result
    (``set_p95_ms``, ``get_p95_ms``, ...) carries that
    op's nearest-rank p95 latency in the same second,
    so which op was broadly slow plots at the 95th
    percentile too; an op that completed nothing that
    second reads ``n/a`` (not 0.000), and a result built
    before per-op completion times were kept — or whose
    per-op latencies do not line up with them — reads
    ``n/a`` there. After those, one column per client
    that ran or failed in any result
    (``client_0_p95_ms``, ``client_1_p95_ms``, ...) carries
    that client's nearest-rank p95 latency in the same
    second, so which client was broadly slow plots at the
    95th percentile too; a client that completed nothing
    that second reads ``n/a`` (not 0.000), and a result
    built before per-client completion times were kept —
    or whose per-client latencies do not line up with
    them — reads ``n/a`` there. A ``p50_ms``
    column, appended after those so existing positions do
    not move, carries that second's overall nearest-rank
    p50 latency — the same value the JSON bucket carries
    under ``p50_ms`` and the Markdown table's p50 column
    shows — so the typical op plots apart from the tail
    per second too; a second with no ops reads 0.000
    there, like ``mean_ms``/``max_ms``/``p99_ms``/``p95_ms``.
    After that, one column per op that ran or failed in
    any result (``set_p50_ms``, ``get_p50_ms``, ...) carries
    that op's nearest-rank p50 latency in the same second,
    so which op's typical latency moved plots too; an op
    that completed nothing that second reads ``n/a`` (not
    0.000), and a result built before per-op completion
    times were kept — or whose per-op latencies do not
    line up with them — reads ``n/a`` there. After those,
    one column per client that ran or failed in any result
    (``client_0_p50_ms``, ``client_1_p50_ms``, ...) carries
    that client's nearest-rank p50 latency in the same
    second, so which client's typical latency moved plots
    too; a client that completed nothing that second reads
    ``n/a`` (not 0.000), and a result built before
    per-client completion times were kept — or whose
    per-client latencies do not line up with them — reads
    ``n/a`` there. A ``min_ms`` column, appended
    after those so existing positions do not move,
    carries that second's overall min latency — the same
    value the JSON bucket carries under ``min_ms`` and
    the Markdown table's min column shows — so the
    fastest op plots apart from the typical op and the
    tail per second too; a second with no ops reads
    0.000 there, like
    ``mean_ms``/``max_ms``/``p99_ms``/``p95_ms``/``p50_ms``.
    After that, one column per op that ran or failed in
    any result (``set_min_ms``, ``get_min_ms``, ...) carries
    that op's min latency in the same second, so which
    op's fastest latency moved plots too; the smallest
    per-op min reproduces ``min_ms``, an op that
    completed nothing that second reads ``n/a`` (not
    0.000), and a result built before per-op completion
    before per-op completion times were kept — or whose
    per-op latencies do not line up with them — reads
    ``n/a`` there. After those, one column per client
    that ran or failed in any result
    (``client_0_min_ms``, ``client_1_min_ms``, ...) carries
    that client's min latency in the same second, so which
    client's fastest latency moved plots too; the smallest
    per-client min reproduces ``min_ms``, a client that
    completed nothing that second reads ``n/a`` (not
    0.000), and a result built before per-client completion
    times were kept — or whose per-client latencies do not
    line up with them — reads ``n/a`` there. A
    ``spread_ms`` column, appended after those so
    existing positions do not move, carries that second's
    overall latency spread (max minus min) — the same
    value the JSON bucket carries under ``spread_ms`` and
    the Markdown table's spread column shows — so a
    second whose floor and ceiling pulled apart plots
    apart from one that merely shifted; a second with no
    ops reads 0.000 there, like
    ``mean_ms``/``max_ms``/``p99_ms``/``p95_ms``/``p50_ms``/``min_ms``.
    After that, one column per op that ran or failed in
    any result (``set_spread_ms``, ``get_spread_ms``, ...)
    carries that op's latency spread (max minus min) in
    the same second, so which op's floor and ceiling
    pulled apart plots too; an op that completed nothing
    that second reads ``n/a`` (not 0.000), and a result
    built before per-op completion times were kept — or
    whose per-op latencies do not line up with them —
    reads ``n/a`` there. After those, one column per
    client that ran or failed in any result
    (``client_0_spread_ms``, ``client_1_spread_ms``, ...)
    carries that client's latency spread (max minus min)
    in the same second, so which client's floor and
    ceiling pulled apart plots too; a client that
    completed nothing that second reads ``n/a`` (not
    0.000), and a result built before per-client
    completion times were kept — or whose per-client
    latencies do not line up with them — reads ``n/a``
    there. A ``stddev_ms`` column, appended after those
    so existing positions do not move, carries that
    second's overall latency standard deviation
    (population standard deviation around that second's
    mean) — the same value the JSON bucket carries under
    ``stddev_ms`` and the Markdown table's stddev column
    shows — so a second whose samples scatter around the
    mean plots apart from one with a single outlier
    stretching the spread; a second with no ops reads
    0.000 there, like
    ``mean_ms``/``max_ms``/``p99_ms``/``p95_ms``/``p50_ms``/``min_ms``/``spread_ms``,
    and a bucket built before stddev was kept whose max
    differs from its min reads ``n/a`` there. After that,
    one column per op that ran or failed in any result
    (``set_stddev_ms``, ``get_stddev_ms``, ...) carries
    that op's latency standard deviation (population
    standard deviation around that op's mean) in the same
    second, so which op's samples scatter plots too; an op
    that completed nothing that second reads ``n/a`` (not
    0.000), and a result built before per-op completion
    times were kept — or whose per-op latencies do not line
    up with them — reads ``n/a`` there. After those, one
    column per client that ran or failed in any result
    (``client_0_stddev_ms``, ``client_1_stddev_ms``, ...)
    carries that client's latency standard deviation
    (population standard deviation around that client's
    mean) in the same second, so which client's samples
    scatter plots too; a client that completed nothing that
    second reads ``n/a`` (not 0.000), and a result built
    before per-client completion times were kept — or whose
    per-client latencies do not line up with them — reads
    ``n/a`` there. A ``p90_ms`` column, appended
    after those so existing positions do not move, carries
    that second's overall nearest-rank p90 latency — the
    same value the JSON bucket carries under ``p90_ms``
    and the Markdown table's p90 column shows — so the
    shape between the p50 and the p95 plots per second
    too; a second with no ops reads 0.000 there, like
    ``mean_ms``/``max_ms``/``p99_ms``/``p95_ms``/``p50_ms``/``min_ms``/``spread_ms``/``stddev_ms``,
    and a bucket built before p90 was kept whose max
    differs from its min reads ``n/a`` there. After that,
    one column per op that ran or failed in any
    result (``set_p90_ms``, ``get_p90_ms``, ...) carries
    that op's nearest-rank p90 latency in the same
    second, so which op's shape between its p50 and its
    p95 moved plots too; an op that completed nothing
    that second reads ``n/a`` (not 0.000), and a result
    built before per-op completion times were kept — or
    whose per-op latencies do not line up with them —
    reads ``n/a`` there. After those, one column
    per client that ran or failed in any result
    (``client_0_p90_ms``, ``client_1_p90_ms``, ...)
    carries that client's nearest-rank p90 latency in
    the same second, so which client's shape between
    its p50 and its p95 moved plots too; a client that
    completed nothing that second reads ``n/a`` (not
    0.000), and a result built before per-client
    completion times were kept — or whose per-client
    latencies do not line up with them — reads ``n/a``
    there. A ``p75_ms`` column, appended after those so
    existing positions do not move, carries
    that second's overall nearest-rank p75 latency —
    the same value the JSON bucket carries under
    ``p75_ms`` and the Markdown table's p75 column
    shows — so the shape between the p50 and the p90
    plots per second too; a second with no ops reads
    0.000 there, like
    ``mean_ms``/``max_ms``/``p99_ms``/``p95_ms``/``p50_ms``/``min_ms``/``spread_ms``/``stddev_ms``/``p90_ms``,
    and a bucket built before p75 was kept whose max
    differs from its min reads ``n/a`` there. After that,
    one column per op that ran or failed in any result
    (``set_p75_ms``, ``get_p75_ms``, ...) carries that
    op's nearest-rank p75 latency in the same second, so
    which op's shape between its p50 and its p90 moved
    plots too; an op that completed nothing that second
    reads ``n/a`` (not 0.000), and a result built before
    per-op completion times were kept — or whose per-op
    per-op latencies do not line up with them — reads ``n/a``
    there. After those, one column per client that ran or
    failed in any result (``client_0_p75_ms``,
    ``client_1_p75_ms``, ...) carries that client's
    nearest-rank p75 latency in the same second, so which
    client's shape between its p50 and its p90 moved
    plots too; a client that completed nothing that second
    reads ``n/a`` (not 0.000), and a result built before
    per-client completion times were kept — or whose
    per-client latencies do not line up with them — reads
    ``n/a`` there. A ``p25_ms`` column, appended
    after those so existing positions do not move,
    carries that second's overall nearest-rank p25
    latency — the same value the JSON bucket carries
    under ``p25_ms`` and the Markdown table's p25 column
    shows — so the shape between the min and the p50
    plots per second too; a second with no ops reads
    0.000 there, like
    ``mean_ms``/``max_ms``/``p99_ms``/``p95_ms``/``p50_ms``/``min_ms``/``spread_ms``/``stddev_ms``/``p90_ms``/``p75_ms``,
    and a bucket built before p25 was kept whose max
    differs from its min reads ``n/a`` there. After that,
    one column per op that ran or failed in any result
    (``set_p25_ms``, ``get_p25_ms``, ...) carries that
    op's nearest-rank p25 latency in the same second, so
    which op's shape between its min and its p50 moved
    plots too; an op that completed nothing that second
    reads ``n/a`` (not 0.000), and a result built before
    per-op completion times were kept — or whose per-op
    latencies do not line up with them — reads ``n/a``
    there. After those, one column per client that ran or
    failed in any result (``client_0_p25_ms``,
    ``client_1_p25_ms``, ...) carries that client's
    nearest-rank p25 latency in the same second, so which
    client's shape between its min and its p50 moved
    plots too; a client that completed nothing that second
    reads ``n/a`` (not 0.000), and a result built before
    per-client completion times were kept — or whose
    per-client latencies do not line up with them — reads
    ``n/a`` there. A ``p10_ms`` column, appended
    after those so existing positions do not move,
    carries that second's overall nearest-rank p10
    latency — the same value the JSON bucket carries
    under ``p10_ms`` and the Markdown table's p10 column
    shows — so the shape between the min and the p25
    plots per second too; a second with no ops reads
    0.000 there, like
    ``mean_ms``/``max_ms``/``p99_ms``/``p95_ms``/``p50_ms``/``min_ms``/``spread_ms``/``stddev_ms``/``p90_ms``/``p75_ms``/``p25_ms``,
    and a bucket built before p10 was kept whose max
    differs from its min reads ``n/a`` there. After that,
    one column per op that ran or failed in any result
    (``set_p10_ms``, ``get_p10_ms``, ...) carries that
    op's nearest-rank p10 latency in the same second, so
    which op's shape between its min and its p25 moved
    plots too; an op that completed nothing that second
    reads ``n/a`` (not 0.000), and a result built before
    per-op completion times were kept — or whose per-op
    latencies do not line up with them — reads ``n/a``
    there. After those, one column per client that ran or
    failed in any result (``client_0_p10_ms``,
    ``client_1_p10_ms``, ...) carries that client's
    nearest-rank p10 latency in the same second, so which
    client's shape between its min and its p25 moved
    plots too; a client that completed nothing that second
    reads ``n/a`` (not 0.000), and a result built before
    per-client completion times were kept — or whose
    per-client latencies do not line up with them — reads
    ``n/a`` there. A ``p5_ms`` column, appended
    after those so existing positions do not move,
    carries that second's overall nearest-rank p5
    latency — the same value the JSON bucket carries
    under ``p5_ms`` and the Markdown table's p5 column
    shows — so the shape between the min and the p10
    plots per second too; a second with no ops reads
    0.000 there, like
    ``mean_ms``/``max_ms``/``p99_ms``/``p95_ms``/``p50_ms``/``min_ms``/``spread_ms``/``stddev_ms``/``p90_ms``/``p75_ms``/``p25_ms``/``p10_ms``,
    and a bucket built before p5 was kept whose max
    differs from its min reads ``n/a`` there. After that,
    one column per op that ran or failed in any result
    (``set_p5_ms``, ``get_p5_ms``, ...) carries that
    op's nearest-rank p5 latency in the same second, so
    which op's shape between its min and its p10 moved
    plots too; an op that completed nothing that second
    reads ``n/a`` (not 0.000), and a result built before
    per-op completion times were kept — or whose per-op
    latencies do not line up with them — reads ``n/a``
    there. After those, one column per client that ran or
    failed in any result (``client_0_p5_ms``,
    ``client_1_p5_ms``, ...) carries that client's
    nearest-rank p5 latency in the same second, so which
    client's shape between its min and its p10 moved
    plots too; a client that completed nothing that second
    reads ``n/a`` (not 0.000), and a result built before
    per-client completion times were kept — or whose
    per-client latencies do not line up with them — reads
    ``n/a`` there. A ``p1_ms`` column, appended
    after those so existing positions do not move,
    carries that second's overall nearest-rank p1
    latency — the same value the JSON bucket carries
    under ``p1_ms`` and the Markdown table's p1 column
    shows — so the shape between the min and the p5
    plots per second too; a second with no ops reads
    0.000 there, like
    ``mean_ms``/``max_ms``/``p99_ms``/``p95_ms``/``p50_ms``/``min_ms``/``spread_ms``/``stddev_ms``/``p90_ms``/``p75_ms``/``p25_ms``/``p10_ms``/``p5_ms``,
    and a bucket built before p1 was kept whose max
    differs from its min reads ``n/a`` there. After that,
    one column per op that ran or failed in any result
    (``set_p1_ms``, ``get_p1_ms``, ...) carries that
    op's nearest-rank p1 latency in the same second, so
    which op's shape between its min and its p5 moved
    plots too; an op that completed nothing that second
    reads ``n/a`` (not 0.000), and a result built before
    per-op completion times were kept — or whose per-op
    latencies do not line up with them — reads ``n/a``
    there. After those, one column per client that ran or
    failed in any result (``client_0_p1_ms``,
    ``client_1_p1_ms``, ...) carries that client's
    nearest-rank p1 latency in the same second, so which
    client's shape between its min and its p5 moved
    plots too; a client that completed nothing that second
    reads ``n/a`` (not 0.000), and a result built before
    per-client completion times were kept — or whose
    per-client latencies do not line up with them — reads
    ``n/a`` there. A ``p99_9_ms`` column, appended
    after those so existing positions do not move,
    carries that second's overall nearest-rank p99.9
    latency — the same value the JSON bucket carries
    under ``p99_9_ms`` and the Markdown table's p99.9
    column shows — so the shape between the p99 and
    the max plots per second too; a second with no ops
    reads 0.000 there, like
    ``mean_ms``/``max_ms``/``p99_ms``/``p95_ms``/``p50_ms``/``min_ms``/``spread_ms``/``stddev_ms``/``p90_ms``/``p75_ms``/``p25_ms``/``p10_ms``/``p5_ms``/``p1_ms``,
    and a bucket built before p99.9 was kept whose max
    differs from its min reads ``n/a`` there. After that,
    one column per op that ran or failed in any result
    (``set_p99_9_ms``, ``get_p99_9_ms``, ...) carries that
    op's nearest-rank p99.9 latency in the same second, so
    which op's shape between its p99 and its max moved
    plots too; an op that completed nothing that second
    reads ``n/a`` (not 0.000), and a result built before
    per-op completion times were kept — or whose per-op
    latencies do not line up with them — reads ``n/a``
    there. After those, one column per client that ran or
    failed in any result (``client_0_p99_9_ms``,
    ``client_1_p99_9_ms``, ...) carries that client's
    nearest-rank p99.9 latency in the same second, so which
    client's shape between its p99 and its max moved
    plots too; a client that completed nothing that second
    reads ``n/a`` (not 0.000), and a result built before
    per-client completion times were kept — or whose
    per-client latencies do not line up with them — reads
    ``n/a`` there. A ``p99_99_ms`` column, appended
    after those so existing positions do not move,
    carries that second's overall nearest-rank p99.99
    latency — the same value the JSON bucket carries
    under ``p99_99_ms`` and the Markdown table's p99.99
    column shows — so the shape between the p99.9 and
    the max plots per second too; a second with no ops
    reads 0.000 there, like
    ``mean_ms``/``max_ms``/``p99_ms``/``p95_ms``/``p50_ms``/``min_ms``/``spread_ms``/``stddev_ms``/``p90_ms``/``p75_ms``/``p25_ms``/``p10_ms``/``p5_ms``/``p1_ms``/``p99_9_ms``,
    and a bucket built before p99.99 was kept whose max
    differs from its min reads ``n/a`` there. After that,
    one column per op that ran or failed in any result
    (``set_p99_99_ms``, ``get_p99_99_ms``, ...) carries that
    op's nearest-rank p99.99 latency in the same second, so
    which op's shape between its p99.9 and its max moved
    plots too; an op that completed nothing that second
    reads ``n/a`` (not 0.000), and a result built before
    per-op completion times were kept — or whose per-op
    latencies do not line up with them — reads ``n/a``
    there. After those, one column per client that ran or
    failed in any result (``client_0_p99_99_ms``,
    ``client_1_p99_99_ms``, ...) carries that client's
    nearest-rank p99.99 latency in the same second, so
    which client's shape between its p99.9 and its max
    moved plots too; a client that completed nothing that
    second reads ``n/a`` (not 0.000), and a result built
    before per-client completion times were kept — or
    whose per-client latencies do not line up with them —
    reads ``n/a`` there. A ``p99_999_ms`` column, appended
    after those so existing positions do not move,
    carries that second's overall nearest-rank p99.999
    latency — the same value the JSON bucket carries
    under ``p99_999_ms`` and the Markdown table's p99.999
    column shows — so the shape between the p99.99 and
    the max plots per second too; a second with no ops
    reads 0.000 there, like
    ``mean_ms``/``max_ms``/``p99_ms``/``p95_ms``/``p50_ms``/``min_ms``/``spread_ms``/``stddev_ms``/``p90_ms``/``p75_ms``/``p25_ms``/``p10_ms``/``p5_ms``/``p1_ms``/``p99_9_ms``/``p99_99_ms``,
    and a bucket built before p99.999 was kept whose max
    differs from its min reads ``n/a`` there. After that,
    one column per op that ran or failed in any result
    (``set_p99_999_ms``, ``get_p99_999_ms``, ...) carries that
    op's nearest-rank p99.999 latency in the same second, so
    which op's shape between its p99.99 and its max moved
    plots too; an op that completed nothing that second
    reads ``n/a`` (not 0.000), and a result built before
    per-op completion times were kept — or whose per-op
    latencies do not line up with them — reads ``n/a``
    there. After those, one column per client that ran or
    failed in any result (``client_0_p99_999_ms``,
    ``client_1_p99_999_ms``, ...) carries that client's
    nearest-rank p99.999 latency in the same second, so
    which client's shape between its p99.99 and its max
    moved plots too; a client that completed nothing that
    second reads ``n/a`` (not 0.000), and a result built
    before per-client completion times were kept — or
    whose per-client latencies do not line up with them —
    reads ``n/a`` there. An ``iqr_ms`` column, appended
    after those so existing positions do not move,
    carries that second's overall interquartile range
    (p75 minus p25) — the same value the JSON bucket
    carries under ``iqr_ms`` and the Markdown table's
    IQR column shows — so the middle half's width plots
    per second apart from the full spread; a second with
    no ops reads 0.000 there, like
    ``mean_ms``/``max_ms``/``p99_ms``/``p95_ms``/``p50_ms``/``min_ms``/``spread_ms``/``stddev_ms``/``p90_ms``/``p75_ms``/``p25_ms``/``p10_ms``/``p5_ms``/``p1_ms``/``p99_9_ms``/``p99_99_ms``/``p99_999_ms``,
    and a bucket built before p75/p25 were kept whose
    max differs from its min reads ``n/a`` there. After
    that, one column per op that ran or failed in any
    result (``set_iqr_ms``, ``get_iqr_ms``, ...) carries
    that op's interquartile range (its p75 minus its
    p25) in the same second, so which op's middle half
    widened plots too; an op that completed nothing
    that second reads ``n/a`` (not 0.000), and a result
    built before per-op completion times were kept — or
    whose per-op latencies do not line up with them —
    reads ``n/a`` there. After those, one column per
    client that ran or failed in any result
    (``client_0_iqr_ms``, ``client_1_iqr_ms``, ...) carries
    that client's interquartile range (its p75 minus its
    p25) in the same second, so which client's middle
    half widened plots too; a client that completed
    nothing that second reads ``n/a`` (not 0.000), and a
    result built before per-client completion times were
    kept — or whose per-client latencies do not line up
    with them — reads ``n/a`` there. A ``mad_ms`` column,
    appended after those so existing positions do not
    move, carries that second's overall median absolute
    deviation (the median of |latency - p50|) — the same
    value the JSON bucket carries under ``mad_ms`` and
    the Markdown table's MAD column shows — so a robust
    spread around the typical op plots per second apart
    from the stddev; a second with no ops reads 0.000
    there, like
    ``mean_ms``/``max_ms``/``p99_ms``/``p95_ms``/``p50_ms``/``min_ms``/``spread_ms``/``stddev_ms``/``p90_ms``/``p75_ms``/``p25_ms``/``p10_ms``/``p5_ms``/``p1_ms``/``p99_9_ms``/``p99_99_ms``/``p99_999_ms``/``iqr_ms``,
    and a bucket built before mad was kept whose max
    differs from its min reads ``n/a`` there. After that,
    one column per op that ran or failed in any result
    (``set_mad_ms``, ``get_mad_ms``, ...) carries that
    op's median absolute deviation (the median of
    |latency - its p50|) in the same second, so which
    op's robust spread widened plots too; an op that
    completed nothing that second reads ``n/a`` (not
    0.000), and a result built before per-op completion
    times were kept — or whose per-op latencies do not
    line up with them — reads ``n/a`` there. After those,
    one column per client that ran or failed in any result
    (``client_0_mad_ms``, ``client_1_mad_ms``, ...) carries
    that client's median absolute deviation (the median of
    |latency - its p50|) in the same second, so which
    client's robust spread widened plots too; a client
    that completed nothing that second reads ``n/a`` (not
    0.000), and a result built before per-client completion
    times were kept — or whose per-client latencies do not
    line up with them — reads ``n/a`` there. A ``geomean_ms``
    column, appended after those so existing positions
    do not move, carries that second's overall geometric
    mean latency (exp of the mean of the log latencies)
    — the same value the JSON bucket carries under
    ``geomean_ms`` and the Markdown table's geomean
    column shows — so a multiplicative centre plots per
    second apart from the arithmetic mean; a second with
    no ops reads 0.000 there, like
    ``mean_ms``/``max_ms``/``p99_ms``/``p95_ms``/``p50_ms``/``min_ms``/``spread_ms``/``stddev_ms``/``p90_ms``/``p75_ms``/``p25_ms``/``p10_ms``/``p5_ms``/``p1_ms``/``p99_9_ms``/``p99_99_ms``/``p99_999_ms``/``iqr_ms``/``mad_ms``,
    and a bucket built before geomean was kept whose max
    differs from its min reads ``n/a`` there. After that,
    one column per op that ran or failed in any result
    (``set_geomean_ms``, ``get_geomean_ms``, ...) carries
    that op's geometric mean latency (exp of the mean of
    its log latencies) in the same second, so which op's
    multiplicative centre moved plots too; an op that
    completed nothing that second reads ``n/a`` (not
    0.000), and a result built before per-op completion
    times were kept — or whose per-op latencies do not
    line up with them — reads ``n/a`` there. After those,
    one column per client that ran or failed in any result
    (``client_0_geomean_ms``, ``client_1_geomean_ms``, ...)
    carries that client's geometric mean latency (exp of
    the mean of its log latencies) in the same second, so
    which client's multiplicative centre moved plots too;
    a client that completed nothing that second reads
    ``n/a`` (not 0.000), and a result built before
    per-client completion times were kept — or whose
    per-client latencies do not line up with them — reads
    ``n/a`` there. A ``harmonic_ms`` column, appended
    after those so existing positions do not move,
    carries that second's overall harmonic mean latency
    (the reciprocal of the mean of the reciprocal
    latencies) — the same value the JSON bucket carries
    under ``harmonic_ms`` and the Markdown table's
    harmonic column shows — so a centre weighted toward
    the fastest ops plots per second apart from the
    arithmetic and geometric means; a second with no ops
    (or with a zero sample) reads 0.000 there, like
    ``mean_ms``/``max_ms``/``p99_ms``/``p95_ms``/``p50_ms``/``min_ms``/``spread_ms``/``stddev_ms``/``p90_ms``/``p75_ms``/``p25_ms``/``p10_ms``/``p5_ms``/``p1_ms``/``p99_9_ms``/``p99_99_ms``/``p99_999_ms``/``iqr_ms``/``mad_ms``/``geomean_ms``,
    and a bucket built before harmonic was kept whose
    max differs from its min reads ``n/a`` there. After
    that, one column per op that ran or failed in any
    result (``set_harmonic_ms``, ``get_harmonic_ms``, ...)
    carries that op's harmonic mean latency (the
    reciprocal of the mean of its reciprocal latencies)
    in the same second, so which op's fastest-weighted
    centre moved plots too; an op that completed nothing
    that second reads ``n/a`` (not 0.000), and a result
    built before per-op completion times were kept — or
    whose per-op latencies do not line up with them —
    reads ``n/a`` there. After those, one column per
    client that ran or failed in any result
    (``client_0_harmonic_ms``, ``client_1_harmonic_ms``,
    ...) carries that client's harmonic mean latency
    (the reciprocal of the mean of its reciprocal
    latencies) in the same second, so which client's
    fastest-weighted centre moved plots too; a client
    that completed nothing that second reads ``n/a``
    (not 0.000), and a result built before per-client
    completion times were kept — or whose per-client
    latencies do not line up with them — reads ``n/a``
    there. An ``rms_ms`` column, appended after
    those so existing positions do not move, carries
    that second's overall root mean square latency (the
    square root of the mean of the squared latencies)
    — the same value the JSON bucket carries under
    ``rms_ms`` and the Markdown table's rms column shows
    — so a centre weighted toward the slowest ops plots
    per second apart from the arithmetic, geometric and
    harmonic means; a second with no ops reads 0.000
    there, like
    ``mean_ms``/``max_ms``/``p99_ms``/``p95_ms``/``p50_ms``/``min_ms``/``spread_ms``/``stddev_ms``/``p90_ms``/``p75_ms``/``p25_ms``/``p10_ms``/``p5_ms``/``p1_ms``/``p99_9_ms``/``p99_99_ms``/``p99_999_ms``/``iqr_ms``/``mad_ms``/``geomean_ms``/``harmonic_ms``,
    and a bucket built before rms was kept whose max
    differs from its min reads ``n/a`` there. After
    that, one column per op that ran or failed in any
    result (``set_rms_ms``, ``get_rms_ms``, ...) carries
    that op's root mean square latency (the square root
    of the mean of its squared latencies) in the same
    second, so which op's slowest-weighted centre moved
    plots too; an op that completed nothing that second
    reads ``n/a`` (not 0.000), and a result built before
    per-op completion times were kept — or whose per-op
    latencies do not line up with them — reads ``n/a``
    there. After those, one column per client that ran or
    failed in any result (``client_0_rms_ms``,
    ``client_1_rms_ms``, ...) carries that client's root
    mean square latency (the square root of the mean of
    its squared latencies) in the same second — the same
    split the JSON buckets carry under
    ``rms_ms_by_client`` and the Markdown table's
    per-client rms columns show — so which client's
    slowest-weighted centre moved plots too; a client
    that completed nothing that second reads ``n/a``
    (not 0.000), and a result built before per-client
    completion times were kept, or whose per-client
    latencies do not line up with them, reads ``n/a``
    there. A ``trimean_ms`` column, appended after
    those so existing positions do not move, carries
    that second's overall trimean latency
    ((p25 + 2*p50 + p75) / 4 over the nearest-rank
    quartiles) — the same value the JSON bucket carries
    under ``trimean_ms`` and the Markdown table's
    trimean column shows — so a robust centre between
    the median and the quartiles plots per second apart
    from the arithmetic mean, which a single outlier
    inflates; a second with no ops reads 0.000 there,
    like
    ``mean_ms``/``max_ms``/``p99_ms``/``p95_ms``/``p50_ms``/``min_ms``/``spread_ms``/``stddev_ms``/``p90_ms``/``p75_ms``/``p25_ms``/``p10_ms``/``p5_ms``/``p1_ms``/``p99_9_ms``/``p99_99_ms``/``p99_999_ms``/``iqr_ms``/``mad_ms``/``geomean_ms``/``harmonic_ms``/``rms_ms``,
    and a bucket built before trimean was kept whose
    quartiles cannot be derived reads ``n/a`` there.
    After that, one column per op that ran or failed in
    any result (``set_trimean_ms``, ``get_trimean_ms``,
    ...) carries that op's trimean latency
    ((p25 + 2*p50 + p75) / 4 over its nearest-rank
    quartiles) in the same second, so which op's robust
    centre moved plots too; an op that completed nothing
    that second reads ``n/a`` (not 0.000), and a result
    built before per-op completion times were kept — or
    whose per-op latencies do not line up with them —
    reads ``n/a`` there. After those, one column per
    client that ran or failed in any result
    (``client_0_trimean_ms``, ``client_1_trimean_ms``,
    ...) carries that client's trimean latency
    ((p25 + 2*p50 + p75) / 4 over its nearest-rank
    quartiles) in the same second — the same split the
    JSON buckets carry under ``trimean_ms_by_client``
    and the Markdown table's per-client trimean columns
    show — so which client's robust centre moved plots
    too; a client that completed nothing that second
    reads ``n/a`` (not 0.000), and a result built before
    per-client completion times were kept, or whose
    per-client latencies do not line up with them, reads
    ``n/a`` there. A ``midhinge_ms`` column, appended
    after those so existing positions do not move,
    carries that second's overall midhinge latency
    ((p25 + p75) / 2 over the nearest-rank quartiles)
    — the same value the JSON bucket carries under
    ``midhinge_ms`` and the Markdown table's midhinge
    column shows — so a robust centre between the
    quartiles plots per second apart from the trimean
    and the arithmetic mean; a second with no ops
    reads 0.000 there, like
    ``mean_ms``/``max_ms``/``p99_ms``/``p95_ms``/``p50_ms``/``min_ms``/``spread_ms``/``stddev_ms``/``p90_ms``/``p75_ms``/``p25_ms``/``p10_ms``/``p5_ms``/``p1_ms``/``p99_9_ms``/``p99_99_ms``/``p99_999_ms``/``iqr_ms``/``mad_ms``/``geomean_ms``/``harmonic_ms``/``rms_ms``/``trimean_ms``,
    and a bucket built before midhinge was kept whose
    quartiles cannot be derived reads ``n/a`` there.
    After that, one column per op that ran or failed in
    any result (``set_midhinge_ms``, ``get_midhinge_ms``,
    ...) carries that op's midhinge latency
    ((p25 + p75) / 2 over its nearest-rank quartiles)
    in the same second, so which op's robust centre
    moved plots too; an op that completed nothing that
    second reads ``n/a`` (not 0.000), and a result built
    before per-op completion times were kept — or whose
    per-op latencies do not line up with them — reads
    ``n/a`` there. After those, one column per client
    that ran or failed in any result
    (``client_0_midhinge_ms``, ``client_1_midhinge_ms``,
    ...) carries that client's midhinge latency
    ((p25 + p75) / 2 over its nearest-rank quartiles)
    in the same second — the same split the JSON buckets
    carry under ``midhinge_ms_by_client`` and the
    Markdown table's per-client midhinge columns show —
    so which client's robust centre moved plots too; a
    client that completed nothing that second reads
    ``n/a`` (not 0.000), and a result built before
    per-client completion times were kept, or whose
    per-client latencies do not line up with them, reads
    ``n/a`` there. A ``midrange_ms`` column, appended
    after those so existing positions do not move,
    carries that second's overall midrange latency
    ((min + max) / 2 over that second's samples)
    — the same value the JSON bucket carries under
    ``midrange_ms`` and the Markdown table's midrange
    column shows — so the centre of that second's
    extremes plots per second apart from the midhinge
    and the arithmetic mean; a second with no ops
    reads 0.000 there, like
    ``mean_ms``/``max_ms``/``p99_ms``/``p95_ms``/``p50_ms``/``min_ms``/``spread_ms``/``stddev_ms``/``p90_ms``/``p75_ms``/``p25_ms``/``p10_ms``/``p5_ms``/``p1_ms``/``p99_9_ms``/``p99_99_ms``/``p99_999_ms``/``iqr_ms``/``mad_ms``/``geomean_ms``/``harmonic_ms``/``rms_ms``/``trimean_ms``/``midhinge_ms``,
    and a bucket built before midrange was kept whose
    min/max cannot be derived reads ``n/a`` there.
    After that, one column per op that ran or failed in
    any result (``set_midrange_ms``, ``get_midrange_ms``,
    ...) carries that op's midrange latency
    ((min + max) / 2 over its samples) in the same
    second, so which op's extremes centred where plots
    too; an op that completed nothing that second reads
    ``n/a`` (not 0.000), and a result built before
    per-op completion times were kept — or whose per-op
    latencies do not line up with them — reads ``n/a``
    there. After those, one column per client that ran
    or failed in any result
    (``client_0_midrange_ms``, ``client_1_midrange_ms``,
    ...) carries that client's midrange latency
    ((min + max) / 2 over its samples) in the same
    second — the same split the JSON buckets carry under
    ``midrange_ms_by_client`` and the Markdown table's
    per-client midrange columns show — so which client's
    extremes centred where plots too; a client that
    completed nothing that second reads ``n/a`` (not
    0.000), and a result built before per-client
    completion times were kept, or whose per-client
    latencies do not line up with them, reads ``n/a``
    there.
    The output is plain CSV with a
    header, so it plots directly (e.g. in a spreadsheet or
    with matplotlib) without parsing the Markdown report.
    """
    # One op set for the *_ops and *_errors columns alike, so
    # an op that only ever failed still gets both.
    ops = _error_ops(results)
    error_ops = ops
    clients = _time_series_clients(results)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(list(_CSV_HEADER) +
                    [f"{op.lower()}_ops" for op in ops] + ["errors"] +
                    [f"{op.lower()}_errors" for op in error_ops] +
                    [f"client_{c}_errors" for c in clients] +
                    [f"client_{c}_ops" for c in clients] +
                    [f"{op.lower()}_mean_ms" for op in ops] +
                    [f"client_{c}_mean_ms" for c in clients] +
                    [f"{op.lower()}_max_ms" for op in ops] +
                    [f"client_{c}_max_ms" for c in clients] +
                    ["p99_ms"] +
                    [f"{op.lower()}_p99_ms" for op in ops] +
                    [f"client_{c}_p99_ms" for c in clients] +
                    ["p95_ms"] +
                    [f"{op.lower()}_p95_ms" for op in ops] +
                    [f"client_{c}_p95_ms" for c in clients] +
                    ["p50_ms"] +
                    [f"{op.lower()}_p50_ms" for op in ops] +
                    [f"client_{c}_p50_ms" for c in clients] +
                    ["min_ms"] +
                    [f"{op.lower()}_min_ms" for op in ops] +
                    [f"client_{c}_min_ms" for c in clients] +
                    ["spread_ms"] +
                    [f"{op.lower()}_spread_ms" for op in ops] +
                    [f"client_{c}_spread_ms" for c in clients] +
                    ["stddev_ms"] +
                    [f"{op.lower()}_stddev_ms" for op in ops] +
                    [f"client_{c}_stddev_ms" for c in clients] +
                    ["p90_ms"] +
                    [f"{op.lower()}_p90_ms" for op in ops] +
                    [f"client_{c}_p90_ms" for c in clients] +
                    ["p75_ms"] +
                    [f"{op.lower()}_p75_ms" for op in ops] +
                    [f"client_{c}_p75_ms" for c in clients] +
                    ["p25_ms"] +
                    [f"{op.lower()}_p25_ms" for op in ops] +
                    [f"client_{c}_p25_ms" for c in clients] +
                    ["p10_ms"] +
                    [f"{op.lower()}_p10_ms" for op in ops] +
                    [f"client_{c}_p10_ms" for c in clients] +
                    ["p5_ms"] +
                    [f"{op.lower()}_p5_ms" for op in ops] +
                    [f"client_{c}_p5_ms" for c in clients] +
                    ["p1_ms"] +
                    [f"{op.lower()}_p1_ms" for op in ops] +
                    [f"client_{c}_p1_ms" for c in clients] +
                    ["p99_9_ms"] +
                    [f"{op.lower()}_p99_9_ms" for op in ops] +
                    [f"client_{c}_p99_9_ms" for c in clients] +
                    ["p99_99_ms"] +
                    [f"{op.lower()}_p99_99_ms" for op in ops] +
                    [f"client_{c}_p99_99_ms" for c in clients] +
                    ["p99_999_ms"] +
                    [f"{op.lower()}_p99_999_ms" for op in ops] +
                    [f"client_{c}_p99_999_ms" for c in clients] +
                    ["iqr_ms"] +
                    [f"{op.lower()}_iqr_ms" for op in ops] +
                    [f"client_{c}_iqr_ms" for c in clients] +
                    ["mad_ms"] +
                    [f"{op.lower()}_mad_ms" for op in ops] +
                    [f"client_{c}_mad_ms" for c in clients] +
                    ["geomean_ms"] +
                    [f"{op.lower()}_geomean_ms" for op in ops] +
                    [f"client_{c}_geomean_ms" for c in clients] +
                    ["harmonic_ms"] +
                    [f"{op.lower()}_harmonic_ms" for op in ops] +
                    [f"client_{c}_harmonic_ms" for c in clients] +
                    ["rms_ms"] +
                    [f"{op.lower()}_rms_ms" for op in ops] +
                    [f"client_{c}_rms_ms" for c in clients] +
                    ["trimean_ms"] +
                    [f"{op.lower()}_trimean_ms" for op in ops] +
                    [f"client_{c}_trimean_ms"
                     for c in clients] +
                    ["midhinge_ms"] +
                    [f"{op.lower()}_midhinge_ms" for op in ops] +
                    [f"client_{c}_midhinge_ms"
                     for c in clients] +
                    ["midrange_ms"] +
                    [f"{op.lower()}_midrange_ms" for op in ops] +
                    [f"client_{c}_midrange_ms"
                     for c in clients])
    for result in results:
        # Buckets already extended past the last successful op
        # when only errors land there, each carrying its counts.
        series = _time_series_buckets(result)
        for i, bucket in enumerate(series):
            row = [
                result.name,
                bucket["second"],
                bucket["ops"],
                bucket["ops"],
                f"{bucket['mean_ms']:.3f}",
                f"{bucket['max_ms']:.3f}",
            ]
            by_op_ops = bucket["ops_by_op"]
            row += [by_op_ops.get(op, 0)
                    if by_op_ops is not None else "n/a"
                    for op in ops]
            row.append(bucket["errors"]
                       if bucket["errors"] is not None else "n/a")
            by_op_errors = bucket["errors_by_op"]
            row += [by_op_errors.get(op, 0)
                    if by_op_errors is not None else "n/a"
                    for op in error_ops]
            by_client_errors = bucket["errors_by_client"]
            row += [by_client_errors.get(str(c), 0)
                    if by_client_errors is not None else "n/a"
                    for c in clients]
            by_client_ops = bucket["ops_by_client"]
            row += [by_client_ops.get(str(c), 0)
                    if by_client_ops is not None else "n/a"
                    for c in clients]
            by_op_mean = bucket["mean_ms_by_op"]
            row += [_fmt_latency_ms(
                        by_op_mean.get(op)
                        if by_op_mean is not None else None)
                    for op in ops]
            by_client_mean = bucket["mean_ms_by_client"]
            row += [_fmt_latency_ms(
                        by_client_mean.get(str(c))
                        if by_client_mean is not None else None)
                    for c in clients]
            by_op_max = bucket["max_ms_by_op"]
            row += [_fmt_latency_ms(
                        by_op_max.get(op)
                        if by_op_max is not None else None)
                    for op in ops]
            by_client_max = bucket["max_ms_by_client"]
            row += [_fmt_latency_ms(
                        by_client_max.get(str(c))
                        if by_client_max is not None else None)
                    for c in clients]
            row.append(f"{bucket['p99_ms']:.3f}")
            by_op_p99 = bucket["p99_ms_by_op"]
            row += [_fmt_latency_ms(
                        by_op_p99.get(op)
                        if by_op_p99 is not None else None)
                    for op in ops]
            by_client_p99 = bucket["p99_ms_by_client"]
            row += [_fmt_latency_ms(
                        by_client_p99.get(str(c))
                        if by_client_p99 is not None else None)
                    for c in clients]
            row.append(f"{bucket['p95_ms']:.3f}")
            by_op_p95 = bucket["p95_ms_by_op"]
            row += [_fmt_latency_ms(
                        by_op_p95.get(op)
                        if by_op_p95 is not None else None)
                    for op in ops]
            by_client_p95 = bucket["p95_ms_by_client"]
            row += [_fmt_latency_ms(
                        by_client_p95.get(str(c))
                        if by_client_p95 is not None else None)
                    for c in clients]
            row.append(f"{bucket['p50_ms']:.3f}")
            by_op_p50 = bucket["p50_ms_by_op"]
            row += [_fmt_latency_ms(
                        by_op_p50.get(op)
                        if by_op_p50 is not None else None)
                    for op in ops]
            by_client_p50 = bucket["p50_ms_by_client"]
            row += [_fmt_latency_ms(
                        by_client_p50.get(str(c))
                        if by_client_p50 is not None else None)
                    for c in clients]
            row.append(f"{bucket['min_ms']:.3f}")
            by_op_min = bucket["min_ms_by_op"]
            row += [_fmt_latency_ms(
                        by_op_min.get(op)
                        if by_op_min is not None else None)
                    for op in ops]
            by_client_min = bucket["min_ms_by_client"]
            row += [_fmt_latency_ms(
                        by_client_min.get(str(c))
                        if by_client_min is not None else None)
                    for c in clients]
            row.append(f"{bucket['spread_ms']:.3f}")
            by_op_spread = bucket["spread_ms_by_op"]
            row += [_fmt_latency_ms(
                        by_op_spread.get(op)
                        if by_op_spread is not None else None)
                    for op in ops]
            by_client_spread = bucket["spread_ms_by_client"]
            row += [_fmt_latency_ms(
                        by_client_spread.get(str(c))
                        if by_client_spread is not None else None)
                    for c in clients]
            row.append(_fmt_latency_ms(bucket["stddev_ms"]))
            by_op_stddev = bucket["stddev_ms_by_op"]
            row += [_fmt_latency_ms(
                        by_op_stddev.get(op)
                        if by_op_stddev is not None else None)
                    for op in ops]
            by_client_stddev = bucket["stddev_ms_by_client"]
            row += [_fmt_latency_ms(
                        by_client_stddev.get(str(c))
                        if by_client_stddev is not None else None)
                    for c in clients]
            row.append(_fmt_latency_ms(bucket["p90_ms"]))
            by_op_p90 = bucket["p90_ms_by_op"]
            row += [_fmt_latency_ms(
                        by_op_p90.get(op)
                        if by_op_p90 is not None else None)
                    for op in ops]
            by_client_p90 = bucket["p90_ms_by_client"]
            row += [_fmt_latency_ms(
                        by_client_p90.get(str(c))
                        if by_client_p90 is not None else None)
                    for c in clients]
            row.append(_fmt_latency_ms(bucket["p75_ms"]))
            by_op_p75 = bucket["p75_ms_by_op"]
            row += [_fmt_latency_ms(
                        by_op_p75.get(op)
                        if by_op_p75 is not None else None)
                    for op in ops]
            by_client_p75 = bucket["p75_ms_by_client"]
            row += [_fmt_latency_ms(
                        by_client_p75.get(str(c))
                        if by_client_p75 is not None else None)
                    for c in clients]
            row.append(_fmt_latency_ms(bucket["p25_ms"]))
            by_op_p25 = bucket["p25_ms_by_op"]
            row += [_fmt_latency_ms(
                        by_op_p25.get(op)
                        if by_op_p25 is not None else None)
                    for op in ops]
            by_client_p25 = bucket["p25_ms_by_client"]
            row += [_fmt_latency_ms(
                        by_client_p25.get(str(c))
                        if by_client_p25 is not None else None)
                    for c in clients]
            row.append(_fmt_latency_ms(bucket["p10_ms"]))
            by_op_p10 = bucket["p10_ms_by_op"]
            row += [_fmt_latency_ms(
                        by_op_p10.get(op)
                        if by_op_p10 is not None else None)
                    for op in ops]
            by_client_p10 = bucket["p10_ms_by_client"]
            row += [_fmt_latency_ms(
                        by_client_p10.get(str(c))
                        if by_client_p10 is not None else None)
                    for c in clients]
            row.append(_fmt_latency_ms(bucket["p5_ms"]))
            by_op_p5 = bucket["p5_ms_by_op"]
            row += [_fmt_latency_ms(
                        by_op_p5.get(op)
                        if by_op_p5 is not None else None)
                    for op in ops]
            by_client_p5 = bucket["p5_ms_by_client"]
            row += [_fmt_latency_ms(
                        by_client_p5.get(str(c))
                        if by_client_p5 is not None else None)
                    for c in clients]
            row.append(_fmt_latency_ms(bucket["p1_ms"]))
            by_op_p1 = bucket["p1_ms_by_op"]
            row += [_fmt_latency_ms(
                        by_op_p1.get(op)
                        if by_op_p1 is not None else None)
                    for op in ops]
            by_client_p1 = bucket["p1_ms_by_client"]
            row += [_fmt_latency_ms(
                        by_client_p1.get(str(c))
                        if by_client_p1 is not None else None)
                    for c in clients]
            row.append(_fmt_latency_ms(bucket["p99_9_ms"]))
            by_op_p99_9 = bucket["p99_9_ms_by_op"]
            row += [_fmt_latency_ms(
                        by_op_p99_9.get(op)
                        if by_op_p99_9 is not None else None)
                    for op in ops]
            by_client_p99_9 = bucket["p99_9_ms_by_client"]
            row += [_fmt_latency_ms(
                        by_client_p99_9.get(str(c))
                        if by_client_p99_9 is not None else None)
                    for c in clients]
            row.append(_fmt_latency_ms(bucket["p99_99_ms"]))
            by_op_p99_99 = bucket["p99_99_ms_by_op"]
            row += [_fmt_latency_ms(
                        by_op_p99_99.get(op)
                        if by_op_p99_99 is not None else None)
                    for op in ops]
            by_client_p99_99 = bucket["p99_99_ms_by_client"]
            row += [_fmt_latency_ms(
                        by_client_p99_99.get(str(c))
                        if by_client_p99_99 is not None else None)
                    for c in clients]
            row.append(_fmt_latency_ms(bucket["p99_999_ms"]))
            by_op_p99_999 = bucket["p99_999_ms_by_op"]
            row += [_fmt_latency_ms(
                        by_op_p99_999.get(op)
                        if by_op_p99_999 is not None else None)
                    for op in ops]
            by_client_p99_999 = bucket["p99_999_ms_by_client"]
            row += [_fmt_latency_ms(
                        by_client_p99_999.get(str(c))
                        if by_client_p99_999 is not None else None)
                    for c in clients]
            row.append(_fmt_latency_ms(bucket["iqr_ms"]))
            by_op_iqr = bucket["iqr_ms_by_op"]
            row += [_fmt_latency_ms(
                        by_op_iqr.get(op)
                        if by_op_iqr is not None else None)
                    for op in ops]
            by_client_iqr = bucket["iqr_ms_by_client"]
            row += [_fmt_latency_ms(
                        by_client_iqr.get(str(c))
                        if by_client_iqr is not None else None)
                    for c in clients]
            row.append(_fmt_latency_ms(bucket["mad_ms"]))
            by_op_mad = bucket["mad_ms_by_op"]
            row += [_fmt_latency_ms(
                        by_op_mad.get(op)
                        if by_op_mad is not None else None)
                    for op in ops]
            by_client_mad = bucket["mad_ms_by_client"]
            row += [_fmt_latency_ms(
                        by_client_mad.get(str(c))
                        if by_client_mad is not None else None)
                    for c in clients]
            row.append(_fmt_latency_ms(bucket["geomean_ms"]))
            by_op_geomean = bucket["geomean_ms_by_op"]
            row += [_fmt_latency_ms(
                        by_op_geomean.get(op)
                        if by_op_geomean is not None else None)
                    for op in ops]
            by_client_geomean = bucket["geomean_ms_by_client"]
            row += [_fmt_latency_ms(
                        by_client_geomean.get(str(c))
                        if by_client_geomean is not None else None)
                    for c in clients]
            row.append(_fmt_latency_ms(bucket["harmonic_ms"]))
            by_op_harmonic = bucket["harmonic_ms_by_op"]
            row += [_fmt_latency_ms(
                        by_op_harmonic.get(op)
                        if by_op_harmonic is not None else None)
                    for op in ops]
            by_client_harmonic = bucket["harmonic_ms_by_client"]
            row += [_fmt_latency_ms(
                        by_client_harmonic.get(str(c))
                        if by_client_harmonic is not None else None)
                    for c in clients]
            row.append(_fmt_latency_ms(bucket["rms_ms"]))
            by_op_rms = bucket["rms_ms_by_op"]
            row += [_fmt_latency_ms(
                        by_op_rms.get(op)
                        if by_op_rms is not None else None)
                    for op in ops]
            by_client_rms = bucket["rms_ms_by_client"]
            row += [_fmt_latency_ms(
                        by_client_rms.get(str(c))
                        if by_client_rms is not None else None)
                    for c in clients]
            row.append(_fmt_latency_ms(bucket["trimean_ms"]))
            by_op_trimean = bucket["trimean_ms_by_op"]
            row += [_fmt_latency_ms(
                        by_op_trimean.get(op)
                        if by_op_trimean is not None else None)
                    for op in ops]
            by_client_trimean = bucket["trimean_ms_by_client"]
            row += [_fmt_latency_ms(
                        by_client_trimean.get(str(c))
                        if by_client_trimean is not None
                        else None)
                    for c in clients]
            row.append(_fmt_latency_ms(bucket["midhinge_ms"]))
            by_op_midhinge = bucket["midhinge_ms_by_op"]
            row += [_fmt_latency_ms(
                        by_op_midhinge.get(op)
                        if by_op_midhinge is not None else None)
                    for op in ops]
            by_client_midhinge = bucket["midhinge_ms_by_client"]
            row += [_fmt_latency_ms(
                        by_client_midhinge.get(str(c))
                        if by_client_midhinge is not None
                        else None)
                    for c in clients]
            row.append(_fmt_latency_ms(bucket["midrange_ms"]))
            by_op_midrange = bucket["midrange_ms_by_op"]
            row += [_fmt_latency_ms(
                        by_op_midrange.get(op)
                        if by_op_midrange is not None else None)
                    for op in ops]
            by_client_midrange = bucket["midrange_ms_by_client"]
            row += [_fmt_latency_ms(
                        by_client_midrange.get(str(c))
                        if by_client_midrange is not None
                        else None)
                    for c in clients]
            writer.writerow(row)
    return buf.getvalue()


def write_csv(results, path):
    """Write the throughput CSV to ``path`` and return its text."""
    text = render_csv(results)
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    return text


def _row(result):
    s = result.summary
    return (
        f"| {result.name} | {result.ops} | {result.ops_per_sec:,.0f} | "
        f"{s['mean_ms']:.3f} | {s['p50_ms']:.3f} | {s['p95_ms']:.3f} | "
        f"{s['p99_ms']:.3f} | {result.errors} |"
    )


def _histogram_bucket_lines(buckets, total):
    """Text-bar lines for one histogram's buckets.

    Each line is the bucket label, count and share, with a bar scaled
    to the largest bucket so the shape reads at a glance (capped at
    40 characters so long runs stay readable).
    """
    lines = []
    for bucket in buckets:
        label = (
            "> 1000 ms"
            if bucket["upper_ms"] is None
            else f"<= {bucket['upper_ms']:g} ms"
        )
        width = round(bucket["count"] / max(b["count"] for b in buckets) * 40)
        lines.append(
            f"- {label}: {bucket['count']} "
            f"({bucket['count'] / total * 100:.1f}%) {'#' * width}"
        )
    return lines


def _histogram_lines(result):
    """Text-bar histogram lines for one result, or [] when empty."""
    buckets = result.histogram
    if not buckets:
        return []
    lines = [f"### Latency histogram — {result.name}", ""]
    lines += _histogram_bucket_lines(buckets, result.summary["count"])
    lines.append("")
    return lines


def _per_op_histogram_block(heading, per_op):
    """Text-bar per-op histograms under one heading, or [].

    ``per_op`` is an op name to log-spaced bucket list mapping —
    the same shape as a result's ``histograms_by_op`` — so the
    helper serves both the main run's per-op section and each
    sweep step's. Each op's buckets are scaled to its own largest
    bucket, and ops with no samples are absent from the mapping.
    """
    if not per_op:
        return []
    lines = [heading, ""]
    for op, buckets in per_op.items():
        total = sum(b["count"] for b in buckets)
        lines.append(f"{op} ({total} ops)")
        lines.append("")
        lines += _histogram_bucket_lines(buckets, total)
        lines.append("")
    return lines


def _per_op_histogram_lines(result):
    """Per-operation text-bar histograms for one result, or [].

    One bucket list per operation that ran, using the same
    log-spaced buckets as the overall histogram, each scaled to its
    own largest bucket — so a slow op type's shape shows separately
    from the overall distribution instead of being swamped by the
    fast ops.
    """
    return _per_op_histogram_block(
        f"### Per-operation latency histogram — {result.name}",
        result.per_op_histograms,
    )


def _histogram_comparison_table_lines(heading, from_label, to_label,
                                      rows):
    """The per-op histogram comparison table under one heading.

    ``rows`` are :func:`_histogram_comparison_rows_from` rows,
    or the same shape from the compare view's best/worst
    histogram comparison; the labels name the two sides in the
    column headers ("first"/"last" for the trend, "worst"/"best"
    for best-vs-worst, "prev"/"now" for the compare view). A
    side with no p50/p99 shows ``-``, and the p99 change and
    bucket drift show ``-`` when they cannot be computed. When
    the rows carry per-op error counts — the compare view's
    rows do (``errors_from`` for the previous side,
    ``errors_to`` for the current side, each None when that
    side carries none, e.g. a baseline written before 0.92.0
    or a step recorded before 0.95.0) — the table also shows
    an Errors column per side, after the bucket drift, so a
    shape move that came with failures reads as one; a side
    with no count reads n/a. Every view's rows carry the
    counts now — compare, trend, best/worst, repeat and the
    sweep-step tables — so a table shows no Errors columns
    only when neither side carries a count for any row (both
    sides recorded before per-op error counts existed).
    """
    lines = [heading, ""]
    show_errors = any(
        row.get("errors_from") is not None
        or row.get("errors_to") is not None
        for row in rows)
    lines.append(f"| Op | p50 {from_label} (ms) | p50 {to_label} (ms) | "
                 f"p99 {from_label} (ms) | p99 {to_label} (ms) | "
                 "p99 change | Bucket drift |"
                 + (f" Errors {from_label} | Errors {to_label} |"
                    if show_errors else ""))
    lines.append("| --- | ---: | ---: | ---: | ---: | ---: | ---: |"
                 + (" ---: | ---: |" if show_errors else ""))

    def _fmt(value):
        return (f"{value:.3f}"
                if isinstance(value, (int, float)) else "-")

    for row in rows:
        change = row["p99_change_pct"]
        change_cell = f"{change:+.1f}%" if change is not None else "-"
        drift_pp = row["bucket_drift_pp"]
        drift = (f"{drift_pp:+.1f} pp ({row['bucket_drift_bucket']})"
                 if drift_pp is not None else "-")
        line = (
            f"| {row['op']} | {_fmt(row['p50_from_ms'])} | "
            f"{_fmt(row['p50_to_ms'])} | {_fmt(row['p99_from_ms'])} | "
            f"{_fmt(row['p99_to_ms'])} | {change_cell} | {drift} |")
        if show_errors:
            errors_from = row.get("errors_from")
            errors_to = row.get("errors_to")
            errors_from_text = (f"{errors_from:,}"
                                if errors_from is not None else "n/a")
            errors_to_text = (f"{errors_to:,}"
                              if errors_to is not None else "n/a")
            line += f" {errors_from_text} | {errors_to_text} |"
        lines.append(line)
    lines.append("")
    return lines


def _histogram_or_none(buckets):
    """One op's latency histogram bucket list, or None.

    A bucket list is the same log-spaced buckets
    :func:`kvbench.stats.histogram` produces (each bucket a dict
    with ``upper_ms`` and ``count``). A record that carries
    something else — a hand-edited history file, say — reads as
    no histogram, instead of crashing the best/worst view on a
    shape it cannot draw.
    """
    if not isinstance(buckets, list) or not buckets:
        return None
    for bucket in buckets:
        if (not isinstance(bucket, dict)
                or "upper_ms" not in bucket
                or "count" not in bucket):
            return None
    return buckets

def _histograms_or_none(value):
    """A per-op histogram mapping, or None when it is not one.

    A history record written since 0.43.0 carries
    ``histograms_by_op`` (op name to the same log-spaced bucket
    list the single-run report uses); an older record carries
    none, and a hand-made file may carry something else entirely.
    Only a non-empty dict of op name to valid bucket lists passes
    through — anything else reads as no histograms, instead of
    crashing the best/worst view on a shape it cannot draw. The
    compare view validates baseline histograms the same way, so
    it imports this helper rather than keeping a second copy.
    """
    if not isinstance(value, dict) or not value:
        return None
    cleaned = {}
    for op, buckets in value.items():
        valid = _histogram_or_none(buckets)
        if valid is None:
            return None
        cleaned[op] = valid
    return cleaned

def _bucket_drift(first_buckets, last_buckets):
    """Largest single-bucket share move between two bucket lists.

    Returns ``(change_pp, label)`` — the signed change in
    percentage points of the bucket whose share of ops moved
    most between the first and last runs, and that bucket's
    label (``<= 0.25 ms`` or ``> 1000 ms`` for the overflow
    bucket) — or None when either list holds no samples. Buckets
    are scanned in edge order, so a tie keeps the fastest
    bucket and the pick is stable.
    """
    first_total = sum(b["count"] for b in first_buckets)
    last_total = sum(b["count"] for b in last_buckets)
    if not first_total or not last_total:
        return None
    first_shares = {b["upper_ms"]: b["count"] / first_total * 100
                    for b in first_buckets}
    last_shares = {b["upper_ms"]: b["count"] / last_total * 100
                   for b in last_buckets}
    # The overflow bucket (upper_ms None) sorts last.
    edges = sorted(set(first_shares) | set(last_shares),
                   key=lambda upper: (upper is None, upper or 0))
    best = None
    for upper in edges:
        change = (last_shares.get(upper, 0.0)
                  - first_shares.get(upper, 0.0))
        if best is None or abs(change) > abs(best[0]):
            label = ("> 1000 ms" if upper is None
                     else f"<= {upper:g} ms")
            best = (change, label)
    return best

def _histogram_percentile(buckets, p):
    """p-th percentile read off a histogram bucket list, or None.

    ``buckets`` is one op's cleaned bucket list (each bucket a
    dict with ``upper_ms`` and ``count``) and ``p`` a percentile
    in (0, 100]. Nearest-rank, the same rule
    :func:`kvbench.stats.percentile` uses on raw samples: the
    percentile is the upper edge of the bucket holding the
    rank-th sample (``ceil(p/100 * total)``), an upper bound on
    the true percentile since every sample in the bucket sits at
    or below that edge. Returns None when the list holds no
    samples, or when the rank lands in the overflow bucket —
    whose ``upper_ms`` is None, so there is no edge to report.
    """
    import math

    total = sum(b["count"] for b in buckets)
    if not total:
        return None
    rank = math.ceil(p / 100 * total)
    cumulative = 0
    for bucket in buckets:
        cumulative += bucket["count"]
        if cumulative >= rank:
            return bucket["upper_ms"]
    return None

def _histogram_comparison_rows_from(first_clean, last_clean,
                                    first_per_op, last_per_op):
    """Per-op comparison rows from two cleaned histogram maps.

    ``first_clean``/``last_clean`` are the two sides' cleaned
    ``histograms_by_op`` maps (op name to bucket list), and
    ``first_per_op``/``last_per_op`` their per-op percentile
    maps (op name to a dict with ``p50_ms``/``p99_ms``) — the
    run record's ``per_op`` for whole runs, or the percentiles
    read off the step's own histogram buckets (see
    :func:`_sweep_step_per_op`) for sweep steps, whose records
    carry no per-op percentile fields. One row per op that ran
    in either side, in the same shape
    :func:`_histogram_comparison_rows` documents: each op's
    p50/p99 on both sides, the p99 percentage change, and the
    bucket drift via :func:`_bucket_drift`. An op that never
    ran on one side shows None for that side, and the p99
    change is None when either side has no p99 or the first
    p99 is zero. The drift is None for an op that ran on only
    one side. Both maps are already cleaned, so this never
    returns None — callers check usability first.
    """
    rows = []
    for op in ("SET", "GET", "INCR", "DEL"):
        if op not in first_clean and op not in last_clean:
            continue
        first_op = first_per_op.get(op) or {}
        last_op = last_per_op.get(op) or {}
        p50_first = first_op.get("p50_ms")
        p50_last = last_op.get("p50_ms")
        p99_first = first_op.get("p99_ms")
        p99_last = last_op.get("p99_ms")
        if (isinstance(p99_first, (int, float))
                and isinstance(p99_last, (int, float))
                and p99_first):
            p99_change = (p99_last - p99_first) / p99_first * 100
        else:
            p99_change = None
        drift_pp = None
        drift_bucket = None
        if op in first_clean and op in last_clean:
            moved = _bucket_drift(first_clean[op], last_clean[op])
            if moved is not None:
                drift_pp, drift_bucket = moved
        rows.append({
            "op": op,
            "p50_from_ms": p50_first,
            "p50_to_ms": p50_last,
            "p99_from_ms": p99_first,
            "p99_to_ms": p99_last,
            "p99_change_pct": p99_change,
            "bucket_drift_pp": drift_pp,
            "bucket_drift_bucket": drift_bucket,
        })
    return rows

def _sweep_per_op_histogram_lines(label, entries):
    """Per-operation histograms for each sweep step, or [].

    ``label`` formats one step (e.g. ``lambda e: f"{e['keys']} keys"``);
    each entry carries ``histograms_by_op`` in the same shape as a
    regular run's — one log-spaced bucket list per operation that
    ran in that step — so a sweep step's slow op type shows the
    same way the main run's does. Entries without the key (older
    reports, or hand-built results) are skipped, so the table
    still renders.
    """
    lines = []
    for entry in entries:
        per_op = entry.get("histograms_by_op")
        if not per_op:
            continue
        lines += _per_op_histogram_block(
            f"#### {label(entry)} — per-op latency histogram", per_op)
    return lines


def _per_op_lines(result):
    """Per-operation stats table for one result, or [] when empty.

    An op whose attempts all failed carries no latencies, so its
    mean/p50/p95/p99 cells read "-" (null in the JSON report's
    ``per_op``) while its Ops and Errors cells still show what
    happened — 0 successful ops and the failed attempts — so a
    run that fails every SET still names SET in the table.
    """
    per_op = result.per_op_summary
    if not per_op:
        return []

    def _fmt(value):
        return (f"{value:.3f}"
                if isinstance(value, (int, float)) else "-")

    lines = [
        f"### Per-operation stats — {result.name}",
        "",
        "| Op | Ops | Ops/sec | Mean (ms) | p50 (ms) | p95 (ms) | "
        "p99 (ms) | Errors |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for op, s in per_op.items():
        lines.append(
            f"| {op} | {s['count']} | {s['ops_per_sec']:,.0f} | "
            f"{_fmt(s['mean_ms'])} | {_fmt(s['p50_ms'])} | "
            f"{_fmt(s['p95_ms'])} | {_fmt(s['p99_ms'])} | "
            f"{s.get('errors', 0)} |"
        )
    lines.append("")
    return lines


def _hot_key_lines(result, top_n=5):
    """Per-key latency table for one result, or [] when empty."""
    hot_keys = result.hot_key_summary(top_n)
    if not hot_keys:
        return []
    lines = [
        f"### Per-key latency — {result.name}",
        "",
        "| Key | Ops | Mean (ms) | p50 (ms) | p95 (ms) | p99 (ms) |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for entry in hot_keys:
        lines.append(
            f"| `{entry['key']}` | {entry['count']} | "
            f"{entry['mean_ms']:.3f} | {entry['p50_ms']:.3f} | "
            f"{entry['p95_ms']:.3f} | {entry['p99_ms']:.3f} |"
        )
    lines.append("")
    return lines


def _tail_lines(result):
    """Tail-latency attribution section for one result.

    The finding names the factor that dominates the tail (one slow
    op type, one slow client, hot or cold keys, or a slow time
    window), or says no single factor does. The tables underneath
    show the same breakdown the finding is drawn from: per-op p99
    and slow-op share, per-client p99 and slow-op share (only when
    there is more than one client), hot vs cold p99 and slow-op
    share, and whether slow ops cluster in one second or spread
    over the run.
    """
    tail = result.tail_report
    if not tail["by_op"] and not tail["by_client"] \
            and not tail["by_segment"]:
        return []
    lines = [
        f"### Tail-latency attribution — {result.name}",
        "",
        f"Finding: {tail['finding']}",
        "",
        f"Slow ops are the {tail['slow_ops']} ops at or above the "
        f"p99 latency of {tail['p99_ms']:.3f} ms.",
        "",
    ]
    if tail["by_op"]:
        lines += [
            "| Op | Ops | p99 (ms) | Slow ops | Slow share |",
            "| --- | ---: | ---: | ---: | ---: |",
        ]
        for entry in tail["by_op"]:
            lines.append(
                f"| {entry['factor']} | {entry['count']} | "
                f"{entry['p99_ms']:.3f} | {entry['slow_ops']} | "
                f"{entry['slow_share'] * 100:.1f}% |"
            )
        lines.append("")
    if len(tail["by_client"]) > 1:
        lines += [
            "| Client | Ops | p99 (ms) | Slow ops | Slow share |",
            "| ---: | ---: | ---: | ---: | ---: |",
        ]
        for entry in tail["by_client"]:
            lines.append(
                f"| {entry['factor']} | {entry['count']} | "
                f"{entry['p99_ms']:.3f} | {entry['slow_ops']} | "
                f"{entry['slow_share'] * 100:.1f}% |"
            )
        lines.append("")
    if tail["by_segment"]:
        lines += [
            "| Keys | Ops | p99 (ms) | Slow ops | Slow share |",
            "| --- | ---: | ---: | ---: | ---: |",
        ]
        for entry in tail["by_segment"]:
            lines.append(
                f"| {entry['factor']} | {entry['count']} | "
                f"{entry['p99_ms']:.3f} | {entry['slow_ops']} | "
                f"{entry['slow_share'] * 100:.1f}% |"
            )
        lines.append("")
    time_info = tail["time"]
    if time_info["verdict"] == "clustered":
        lines.append(
            f"Slow ops cluster in time: second "
            f"{time_info['busiest_second']} holds "
            f"{time_info['busiest_slow_share'] * 100:.0f}% of slow "
            f"ops but only "
            f"{time_info['busiest_ops_share'] * 100:.0f}% of all ops."
        )
    elif time_info["verdict"] == "spread out":
        lines.append(
            f"Slow ops are spread out in time: they land in "
            f"{time_info['slow_seconds']} of "
            f"{time_info['total_seconds']} seconds, and the "
            f"busiest second holds "
            f"{time_info['busiest_slow_share'] * 100:.0f}% of them."
        )
    lines.append("")
    return lines


def _sweep_repeat_lines(label, entries):
    """Per-run values for repeated sweep steps, or [].

    ``label`` formats one step (e.g. ``lambda e: f"{e['keys']} keys"``);
    each entry that ran ``--repeat`` more than once carries its
    per-run values and run-to-run spread under ``repeat`` (the same
    shapes as a repeated result's ``repeat_runs`` and
    ``repeat_spread``) — the step's table row already shows the
    medians, so this block shows the runs behind them: one row per
    run with ops/sec, p99 and that run's total error count (an
    Errors column, n/a for a run with no numeric count, the
    same count the JSON report carries under the step's
    ``repeat.runs``), plus the spread of each as a
    percentage of its median, plus the step's fastest-vs-slowest
    repeat-run histogram comparison — the step's own fastest and
    slowest runs by ops/sec, their overall p50/p99 and p99 change,
    and a per-op table with each op's p50/p99 in both runs, the
    p99 change and the bucket drift, from the same shared helper
    the main repeat section uses, so a noisy step shows which
    op's latency shape moved, followed by the fastest and
    slowest runs' per-op histogram blocks — the two runs'
    latency shapes drawn with the same shared helper as the
    step's own per-op blocks, so the shape move reads as bars
    as well as numbers — and then by a per-op fastest-vs-slowest
    section for each op that ran: the op's own fastest and
    slowest runs by that op's ops/sec, with the op's own
    histogram comparison table, and the fastest and slowest
    runs' histogram blocks for that op alone next to the table,
    so a step where one op's runs swing while the overall winner
    stays steady still names the op; a step whose runs are not
    comparable renders a note naming the reason instead, and no
    blocks.
    The full per-run detail (mean, p50, per-op values, per-op
    histograms) lives in the JSON report under the step's
    ``repeat.runs``, and the comparison under the step's
    ``repeat.histogram_comparison`` — which also carries the
    fastest and slowest runs' per-op histograms under
    ``fastest_histograms_by_op`` and
    ``slowest_histograms_by_op``, the same maps the Markdown
    blocks draw, and the per-op ops/sec and p99 delta table
    under ``histogram_comparison.per_op_deltas`` — one row per
    op that ran, with the fastest and slowest runs' ops/sec
    and p99 and the percentage change of each, the same rows
    the Markdown per-step repeat block draws — and the per-op
    comparisons under
    ``histogram_comparison.per_op`` — one entry per op that ran,
    each the same dict the Markdown per-op section renders, so
    the two views cannot disagree. Entries without ``repeat``
    (a single run, or a sweep recorded before 0.36.0) are
    skipped, so the table still renders.
    """
    lines = []
    for entry in entries:
        repeated = entry.get("repeat")
        if not repeated:
            continue
        runs = repeated.get("runs") or []
        if not runs:
            continue
        lines += [
            f"#### {label(entry)} — repeat runs",
            "",
            f"Median of {len(runs)} runs "
            f"({entry['ops_per_sec']:,.0f} ops/sec, "
            f"p99 {entry['p99_ms']:.3f} ms).",
            "",
            "| Run | Ops/sec | p99 (ms) | Errors |",
            "| ---: | ---: | ---: | ---: |",
        ]
        for run in runs:
            errors = _repeat_run_error_count(run)
            errors_text = f"{errors:,}" if errors is not None else "n/a"
            lines.append(
                f"| {run['run']} | {run['ops_per_sec']:,.0f} | "
                f"{run['p99_ms']:.3f} | {errors_text} |"
            )
        spread = repeated.get("spread")
        if spread:
            ops = spread["overall"]["ops_per_sec"]
            p99 = spread["overall"]["p99_ms"]
            lines.append(
                f"Spread: ops/sec {ops['spread']:,.0f} "
                f"({_spread_pct_text(ops)} of the median), p99 "
                f"{p99['spread']:.3f} ms "
                f"({_spread_pct_text(p99)} of the median)."
            )
        lines.append("")
        comparison = _fastest_slowest_histogram_comparison(runs)
        lines += _fastest_slowest_comparison_lines(
            comparison,
            f"##### {label(entry)} — fastest vs slowest repeat run",
            f"##### {label(entry)} — fastest vs slowest repeat run "
            "histogram comparison",
            f"##### {label(entry)} — fastest vs slowest repeat run "
            "per-op deltas")
        lines += _fastest_slowest_histogram_block_lines(
            comparison, label(entry))
        lines += _per_op_fastest_slowest_lines(runs, label(entry))
        lines.append("")
    return lines


def _sweep_lines(result):
    """Keyspace sweep table for one result, or [] when no sweep ran.

    The table is followed by a per-operation latency histogram
    per swept size, so a size where one op type slows down shows
    which op it is, not just that the p99 moved. When a step ran
    ``--repeat`` more than once its table row shows the medians
    over the runs, and a per-step repeat block shows the runs
    behind them. The table also carries each step's total error
    count (an Errors column, its per-op counts summed, n/a for
    a step with no usable counts) — the same count the JSON
    report carries under the step's ``errors``.
    """
    if not result.sweep:
        return []
    lines = [
        f"### Keyspace sweep — {result.name}",
        "",
        "| Keys | Ops | Ops/sec | Mean (ms) | p99 (ms) | Errors |",
        "| ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for entry in result.sweep:
        lines.append(
            f"| {entry['keys']:,} | {entry['ops']} | "
            f"{entry['ops_per_sec']:,.0f} | {entry['mean_ms']:.3f} | "
            f"{entry['p99_ms']:.3f} | "
            f"{_fmt_error_count(_sweep_step_total_error_count(entry))} |"
        )
    lines.append("")
    lines += _sweep_repeat_lines(
        lambda entry: f"{entry['keys']:,} keys", result.sweep)
    lines += _sweep_per_op_histogram_lines(
        lambda entry: f"{entry['keys']:,} keys", result.sweep)
    return lines


def _spread_pct_text(entry):
    """Spread as a percentage of the median, or "n/a".

    ``spread_pct`` is null when the median is 0 — a percentage of
    nothing is meaningless — so the table shows n/a instead of a
    division-by-zero number.
    """
    pct = entry["spread_pct"]
    return f"{pct:.1f}%" if pct is not None else "n/a"


def _repeat_spread_lines(result):
    """Run-to-run spread table for a repeated result, or [].

    One row per figure — ops/sec and p99 overall, then ops/sec and
    p99 per operation that ran — with min, median, max, spread
    (max - min) and spread as a percentage of the median, so a run
    that swings wildly reads at a glance. Empty for a single run:
    one run has no spread to report.
    """
    spread = result.repeat_spread
    if not spread:
        return []
    lines = [
        f"### Repeat-run spread — {result.name}",
        "",
        "How much the runs vary: min, median, max, spread "
        "(max - min) and spread as a percentage of the median, for "
        "ops/sec and p99 overall and per operation — a wide spread "
        "says the runs were noisy, a narrow one says the median is "
        "trustworthy.",
        "",
        "| Metric | Min | Median | Max | Spread | Spread % |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    overall = spread["overall"]
    ops = overall["ops_per_sec"]
    lines.append(
        f"| ops/sec | {ops['min']:,.0f} | {ops['median']:,.0f} | "
        f"{ops['max']:,.0f} | {ops['spread']:,.0f} | "
        f"{_spread_pct_text(ops)} |"
    )
    p99 = overall["p99_ms"]
    lines.append(
        f"| p99 (ms) | {p99['min']:.3f} | {p99['median']:.3f} | "
        f"{p99['max']:.3f} | {p99['spread']:.3f} | "
        f"{_spread_pct_text(p99)} |"
    )
    for op, entry in spread["per_op"].items():
        ops = entry["ops_per_sec"]
        lines.append(
            f"| {op} ops/sec | {ops['min']:,.0f} | "
            f"{ops['median']:,.0f} | {ops['max']:,.0f} | "
            f"{ops['spread']:,.0f} | {_spread_pct_text(ops)} |"
        )
        # An op that failed every attempt in every run carries no
        # p99 spread (see run_repeated_workload): its ops/sec row
        # above still shows the 0s, and there is no p99 row to
        # draw instead of a meaningless one.
        p99 = entry.get("p99_ms")
        if p99 is not None:
            lines.append(
                f"| {op} p99 (ms) | {p99['min']:.3f} | "
                f"{p99['median']:.3f} | {p99['max']:.3f} | "
                f"{p99['spread']:.3f} | {_spread_pct_text(p99)} |"
            )
    lines.append("")
    return lines


def _repeat_per_op_deltas(fastest, slowest):
    """Per-op ops/sec and p99 deltas, fastest vs slowest repeat run.

    ``fastest``/``slowest`` are per-run summaries in the shape
    :func:`kvbench.bench.run_repeated_workload` records. One row
    per op that ran in the fastest run, with the fastest and
    slowest runs' ops/sec and p99 and the percentage change of
    each — the same rows :func:`kvbench.compare._per_op_deltas`
    returns for a whole-run comparison, so the repeat view
    cannot disagree with the ``--compare`` view about what a
    per-op delta is — or None when the fastest run carries no
    usable per-op stats. An op the slowest run never ran keeps
    its fastest-run numbers with n/a deltas. A repeat run's
    per-op entry carries its op count under ``"ops"`` and its
    p50 under ``"p50_ms"`` (since 0.66.0, possibly absent on
    older runs), so both are normalized into the shape
    :func:`_per_op_deltas` reads.
    """
    from .compare import _per_op_deltas, _per_op_or_none
    fastest_per_op = _per_op_or_none(fastest.get("per_op") or {})
    if fastest_per_op is None:
        return None

    # Per-run summaries carry each op's error count since 0.96.0
    # (a summary built before that carries none, so its side reads
    # n/a — the count is unknown, not zero), so the rows carry an
    # Errors column per side and the table shows whether the op
    # that moved also started failing. The slowest side passes
    # through :func:`_per_op_or_none` unchanged, so its entries
    # carry the count as recorded; the fastest side is rebuilt by
    # the normalizer below, so the count is passed through there.
    def _normalized(per_op):
        return {
            op: {
                "count": entry.get("ops"),
                "ops_per_sec": entry["ops_per_sec"],
                "p50_ms": entry.get("p50_ms"),
                "p99_ms": entry["p99_ms"],
                "errors": entry.get("errors"),
            }
            for op, entry in per_op.items()
        }

    return _per_op_deltas(
        _normalized(fastest_per_op),
        _per_op_or_none(slowest.get("per_op") or {}))


def _per_op_error_count(per_op, op):
    """One op's failed attempts from a per-op stats map, or None.

    ``per_op`` is a per-op stats map carrying each op's count
    under ``"errors"``: a repeat run summary's map (since
    0.96.0) or a history record's ``per_op`` (since 0.92.0).
    None when the op never ran there or the map was built
    before counts were recorded — the count is unknown, not
    zero — or the recorded count is not a number.
    """
    if not isinstance(per_op, dict):
        return None
    entry = per_op.get(op)
    if not isinstance(entry, dict):
        return None
    errors = entry.get("errors")
    return errors if isinstance(errors, (int, float)) else None


def _fastest_slowest_histogram_comparison(runs):
    """The fastest-vs-slowest repeat-run histogram comparison, as data.

    ``runs`` is a list of per-run summaries in the shape
    :func:`kvbench.bench.run_repeated_workload` records — the main
    run's ``repeat_runs`` or one sweep step's ``repeat.runs``.
    The fastest and slowest runs are picked by overall ops/sec.
    Returns a JSON-serializable dict with ``"from": "slowest"``
    and ``"to": "fastest"``: ``fastest_run``/``slowest_run`` are
    the picked run numbers, ``overall`` carries the two runs'
    overall p50/p99 and the p99 change from slowest to fastest,
    and ``rows`` is the shared
    :func:`_histogram_comparison_rows_from` table — each op's
    p50/p99 in the slowest and fastest runs, the p99 change, and
    the bucket drift — plus each side's per-op error count
    (``errors_from`` for the slowest run, ``errors_to`` for the
    fastest run) from the picked runs' own per-op entries (see
    :func:`_per_op_error_count`) — the same counts the
    ``per_op_deltas`` table shows, so the two tables cannot
    disagree. A run summary built before 0.96.0 carries no
    count and reads None, not 0: the count is unknown, not
    zero, and the shared Markdown table shows n/a for it. An
    op that failed every attempt on both sides has a histogram
    on neither, so it has no row here — it is named only in
    the per-op delta table, like the whole-run tables since
    0.94.0; an op that failed every attempt on one side still
    gets a row from the other side's histogram, carrying its
    error count — with ``notes`` empty.
    ``fastest_histograms_by_op``/``slowest_histograms_by_op``
    carry the picked runs' cleaned per-op histogram maps, so a
    reader of the dict can draw both runs' latency shapes
    without going back to the runs — the sweep-step repeat
    block draws them next to the comparison table with the
    shared :func:`_per_op_histogram_block` helper. ``rows`` is
    None and ``notes`` names why there is no comparison when
    there is a single repeat run, when the fastest and slowest
    runs are the same run (every run's ops/sec identical), or
    when one of the two runs carries no per-op histograms,
    recorded no per-op latencies, or carries malformed
    histograms; the two histogram fields are None then too.
    ``per_op_deltas`` is the per-op ops/sec and p99 delta table
    — one row per op that ran in the fastest run, with the
    fastest and slowest runs' ops/sec and p99 and the
    percentage change of each, from the same shared helper the
    ``--compare`` output uses for a whole run's table — so a
    noisy repeat run shows which op's throughput moved, not
    just its tail. It needs only the runs' per-op stats, not
    their histograms, so it is still carried when the histogram
    comparison is unavailable; it is None when there is no
    fastest/slowest pair to compare, or the fastest run carries
    no usable per-op stats.
    The Markdown repeat section — and each sweep step's repeat
    block — render the same comparison from this one helper, so
    the views cannot disagree. Per-op p50/p99 read from each
    run's ``per_op`` entry — repeat runs since 0.66.0 carry
    ``p50_ms`` there; a run built before that shows ``-`` for
    p50 instead of a number.
    """
    runs = runs or []
    if len(runs) < 2:
        if len(runs) == 1:
            note = ("Only one repeat run, so there is no "
                    "fastest-vs-slowest histogram comparison.")
        else:
            note = ("No repeat runs recorded, so there is no "
                    "fastest-vs-slowest histogram comparison.")
        return {
            "from": "slowest",
            "to": "fastest",
            "fastest_run": runs[0]["run"] if runs else None,
            "slowest_run": runs[0]["run"] if runs else None,
            "overall": None,
            "rows": None,
            "notes": [note],
            "fastest_histograms_by_op": None,
            "slowest_histograms_by_op": None,
            "per_op_deltas": None,
        }
    usable = [entry for entry in runs
              if isinstance(entry.get("ops_per_sec"), (int, float))]
    if len(usable) < 2:
        return {
            "from": "slowest",
            "to": "fastest",
            "fastest_run": None,
            "slowest_run": None,
            "overall": None,
            "rows": None,
            "notes": ["Fewer than two repeat runs carry a numeric "
                      "ops/sec, so there is no fastest-vs-slowest "
                      "histogram comparison."],
            "fastest_histograms_by_op": None,
            "slowest_histograms_by_op": None,
            "per_op_deltas": None,
        }
    fastest = max(usable, key=lambda e: e["ops_per_sec"])
    slowest = min(usable, key=lambda e: e["ops_per_sec"])
    if fastest is slowest:
        return {
            "from": "slowest",
            "to": "fastest",
            "fastest_run": fastest["run"],
            "slowest_run": slowest["run"],
            "overall": None,
            "rows": None,
            "notes": ["The fastest and slowest repeat runs are the "
                      "same run, so there is no fastest-vs-slowest "
                      "histogram comparison."],
            "fastest_histograms_by_op": None,
            "slowest_histograms_by_op": None,
            "per_op_deltas": None,
        }
    per_op_deltas = _repeat_per_op_deltas(fastest, slowest)
    notes = []
    for which, entry in (("slowest", slowest), ("fastest", fastest)):
        histograms = entry.get("histograms_by_op")
        if histograms is None:
            notes.append(
                f"Repeat run {entry['run']} (the {which} run) carries "
                "no per-op histograms, so there is no "
                "fastest-vs-slowest histogram comparison.")
        elif not histograms:
            notes.append(
                f"Repeat run {entry['run']} (the {which} run) recorded "
                "no per-op latencies, so there are no histograms to "
                "show — no fastest-vs-slowest histogram comparison "
                "is shown.")
        elif _histograms_or_none(histograms) is None:
            notes.append(
                f"Repeat run {entry['run']}'s (the {which} run) "
                "recorded per-op histograms are malformed, so no "
                "histograms are shown — no fastest-vs-slowest "
                "histogram comparison is shown.")
    if notes:
        return {
            "from": "slowest",
            "to": "fastest",
            "fastest_run": fastest["run"],
            "slowest_run": slowest["run"],
            "overall": None,
            "rows": None,
            "notes": notes,
            "fastest_histograms_by_op": None,
            "slowest_histograms_by_op": None,
            "per_op_deltas": per_op_deltas,
        }
    p99_slowest = slowest.get("p99_ms")
    p99_fastest = fastest.get("p99_ms")
    if (isinstance(p99_slowest, (int, float))
            and isinstance(p99_fastest, (int, float))
            and p99_slowest):
        p99_change = (p99_fastest - p99_slowest) / p99_slowest * 100
    else:
        p99_change = None
    slowest_clean = _histograms_or_none(slowest["histograms_by_op"])
    fastest_clean = _histograms_or_none(fastest["histograms_by_op"])
    rows = _histogram_comparison_rows_from(
        slowest_clean, fastest_clean,
        slowest.get("per_op") or {}, fastest.get("per_op") or {})
    slowest_per_op = slowest.get("per_op") or {}
    fastest_per_op = fastest.get("per_op") or {}
    for row in rows:
        row["errors_from"] = _per_op_error_count(slowest_per_op,
                                                 row["op"])
        row["errors_to"] = _per_op_error_count(fastest_per_op,
                                               row["op"])
    return {
        "from": "slowest",
        "to": "fastest",
        "fastest_run": fastest["run"],
        "slowest_run": slowest["run"],
        "overall": {
            "p50_slowest_ms": slowest.get("p50_ms"),
            "p50_fastest_ms": fastest.get("p50_ms"),
            "p99_slowest_ms": p99_slowest,
            "p99_fastest_ms": p99_fastest,
            "p99_change_pct": p99_change,
        },
        "rows": rows,
        "notes": [],
        "fastest_histograms_by_op": fastest_clean,
        "slowest_histograms_by_op": slowest_clean,
        "per_op_deltas": per_op_deltas,
    }


def _repeat_run_ops(runs):
    """Op names that ran in any of the repeat runs, in fixed order.

    The union of the runs' ``per_op`` keys, in SET/GET/INCR/DEL
    order — so a per-op section renders once per op that ran,
    and an op that never ran in the step (INCR in a read-only
    mix sweep step, say) gets no section at all.
    """
    ops = []
    for op in ("SET", "GET", "INCR", "DEL"):
        for run in runs or []:
            per_op = run.get("per_op") or {}
            if isinstance(per_op, dict) and op in per_op:
                ops.append(op)
                break
    return ops


def _per_op_fastest_slowest_histogram_comparison(runs, op):
    """The fastest-vs-slowest repeat-run histogram comparison for one op.

    ``runs`` is a list of per-run summaries in the shape
    :func:`kvbench.bench.run_repeated_workload` records — one
    sweep step's ``repeat.runs`` — and ``op`` one operation type.
    The fastest and slowest runs are picked by that op's own
    ops/sec, not the runs' overall ops/sec, so a step where one
    op's runs swing while the overall winner stays steady still
    names the op. Returns a JSON-serializable dict with
    ``"op"``, ``"from": "slowest"`` and ``"to": "fastest"``:
    ``fastest_run``/``slowest_run`` are the picked run numbers,
    ``rows`` is the shared
    :func:`_histogram_comparison_rows_from` table with the
    single row for ``op`` — its p50/p99 in the slowest and
    fastest runs, the p99 change, and the bucket drift — plus
    each side's error count for the op (``errors_from`` for
    the slowest run, ``errors_to`` for the fastest run) from
    the picked runs' own per-op entries (see
    :func:`_per_op_error_count`), the same counts the
    repeat per-op delta table shows for the op, so the two
    tables cannot disagree; a run summary built before
    0.96.0 carries no count and reads None, not 0 — with
    ``notes`` empty, and ``fastest_histogram``/
    ``slowest_histogram`` carry the picked runs' bucket lists
    for ``op`` alone, so a reader of the dict can draw that
    op's two latency shapes without going back to the runs.
    ``rows`` is None and ``notes`` names why there is no
    comparison when fewer than two runs ran the op, when the
    fastest and slowest runs for the op are the same run (every
    run's ops/sec for the op identical), or when one of the two
    runs carries no per-op histograms, no histogram for the op,
    or a malformed one; the two histogram fields are None then
    too. Each sweep step's repeat block renders the same
    comparison from this one helper, and the JSON report
    carries it under
    ``repeat.histogram_comparison.per_op[OP]``, so the two
    views cannot disagree.
    """
    runs = runs or []

    def _op_ops_per_sec(entry):
        per_op = entry.get("per_op") or {}
        if not isinstance(per_op, dict):
            return None
        op_entry = per_op.get(op) or {}
        if not isinstance(op_entry, dict):
            return None
        value = op_entry.get("ops_per_sec")
        return value if isinstance(value, (int, float)) else None

    usable = [entry for entry in runs
              if _op_ops_per_sec(entry) is not None]
    if len(usable) < 2:
        if len(usable) == 1:
            note = (f"Only one repeat run ran {op}, so there is no "
                    "fastest-vs-slowest histogram comparison "
                    f"for {op}.")
        else:
            note = (f"{op} ran in no repeat run, so there is no "
                    "fastest-vs-slowest histogram comparison "
                    f"for {op}.")
        return {
            "op": op,
            "from": "slowest",
            "to": "fastest",
            "fastest_run": usable[0]["run"] if usable else None,
            "slowest_run": usable[0]["run"] if usable else None,
            "rows": None,
            "notes": [note],
            "fastest_histogram": None,
            "slowest_histogram": None,
        }
    fastest = max(usable, key=_op_ops_per_sec)
    slowest = min(usable, key=_op_ops_per_sec)
    if fastest is slowest:
        return {
            "op": op,
            "from": "slowest",
            "to": "fastest",
            "fastest_run": fastest["run"],
            "slowest_run": slowest["run"],
            "rows": None,
            "notes": [f"The fastest and slowest repeat runs for "
                      f"{op} are the same run, so there is no "
                      "fastest-vs-slowest histogram comparison "
                      f"for {op}."],
            "fastest_histogram": None,
            "slowest_histogram": None,
        }
    notes = []
    cleaned = {}
    for which, entry in (("slowest", slowest), ("fastest", fastest)):
        histograms = entry.get("histograms_by_op")
        if histograms is None:
            notes.append(
                f"Repeat run {entry['run']} (the {which} run for "
                f"{op}) carries no per-op histograms, so there is "
                "no fastest-vs-slowest histogram comparison "
                f"for {op}.")
        elif not isinstance(histograms, dict) or op not in histograms:
            notes.append(
                f"Repeat run {entry['run']} (the {which} run for "
                f"{op}) carries no histogram for {op}, so there "
                "is no fastest-vs-slowest histogram comparison "
                f"for {op}.")
        else:
            buckets = _histogram_or_none(histograms[op])
            if buckets is None:
                notes.append(
                    f"Repeat run {entry['run']}'s (the {which} run "
                    f"for {op}) recorded per-op histogram for "
                    f"{op} is malformed, so there is no "
                    "fastest-vs-slowest histogram comparison "
                    f"for {op}.")
            else:
                cleaned[which] = buckets
    if notes:
        return {
            "op": op,
            "from": "slowest",
            "to": "fastest",
            "fastest_run": fastest["run"],
            "slowest_run": slowest["run"],
            "rows": None,
            "notes": notes,
            "fastest_histogram": None,
            "slowest_histogram": None,
        }
    slowest_per_op = slowest.get("per_op") or {}
    fastest_per_op = fastest.get("per_op") or {}
    rows = _histogram_comparison_rows_from(
        {op: cleaned["slowest"]},
        {op: cleaned["fastest"]},
        slowest_per_op, fastest_per_op)
    for row in rows:
        row["errors_from"] = _per_op_error_count(slowest_per_op,
                                                 row["op"])
        row["errors_to"] = _per_op_error_count(fastest_per_op,
                                               row["op"])
    return {
        "op": op,
        "from": "slowest",
        "to": "fastest",
        "fastest_run": fastest["run"],
        "slowest_run": slowest["run"],
        "rows": rows,
        "notes": [],
        "fastest_histogram": cleaned["fastest"],
        "slowest_histogram": cleaned["slowest"],
    }


def _repeat_fastest_slowest_histogram_comparison(result):
    """The fastest-vs-slowest repeat-run histogram comparison.

    The main run's view of
    :func:`_fastest_slowest_histogram_comparison`, over the
    result's own ``repeat_runs`` — the same dict the Markdown
    repeat section renders and the JSON report carries under
    ``repeat.histogram_comparison``.
    """
    return _fastest_slowest_histogram_comparison(result.repeat_runs)


def _fastest_slowest_comparison_lines(comparison, heading,
                                      table_heading,
                                      delta_table_heading):
    """Fastest-vs-slowest comparison lines from one comparison dict.

    ``comparison`` is a :func:`_fastest_slowest_histogram_comparison`
    dict; ``heading`` titles the section and ``table_heading``
    titles the per-op histogram comparison table. The fastest and
    slowest runs' overall p50/p99 and the p99 change between them
    come first, then the per-op ops/sec and p99 delta table —
    one row per op, with the fastest and slowest runs' ops/sec
    and p99 and the percentage change of each, from the
    comparison's own ``per_op_deltas`` (the same rows the JSON
    report carries), drawn by the shared
    :func:`_per_op_delta_table_lines` helper the compare view
    uses — so a noisy repeat run shows which op's throughput
    moved, not just its tail — then the per-op table — each op's
    p50/p99 in the slowest and fastest runs, the p99 change,
    the bucket drift, and each side's per-op error count —
    drawn by the shared
    :func:`_histogram_comparison_table_lines` helper the trend
    and best/worst views use. ``delta_table_heading`` titles the
    delta table, at the same heading level as ``table_heading``.
    When nothing is comparable — a single repeat run, identical
    runs, or a picked run with no usable histograms — a note
    names the reason instead of a table; the delta table still
    renders when only the histograms are missing, since it needs
    only the runs' per-op stats. The main repeat section and each
    sweep step's repeat block both render through here, from the
    same comparison dict the JSON report carries, so the views
    cannot disagree.
    """
    lines = [heading, ""]

    def _fmt(value):
        return (f"{value:.3f}"
                if isinstance(value, (int, float)) else "-")

    overall = comparison.get("overall")
    if overall is not None:
        change = overall["p99_change_pct"]
        change_text = f"{change:+.1f}%" if change is not None else "-"
        lines.append(
            f"Fastest run {comparison['fastest_run']} vs slowest run "
            f"{comparison['slowest_run']}: overall p50 "
            f"{_fmt(overall['p50_slowest_ms'])} ms -> "
            f"{_fmt(overall['p50_fastest_ms'])} ms, p99 "
            f"{_fmt(overall['p99_slowest_ms'])} ms -> "
            f"{_fmt(overall['p99_fastest_ms'])} ms "
            f"(p99 {change_text})."
        )
        lines.append("")
    deltas = comparison.get("per_op_deltas")
    if deltas:
        level = (len(delta_table_heading)
                 - len(delta_table_heading.lstrip("#")))
        lines += _per_op_delta_table_lines(
            delta_table_heading.lstrip("#").strip(), deltas,
            current_label="fastest", baseline_label="slowest",
            heading_level=level)
    rows = comparison.get("rows")
    if rows:
        lines += _histogram_comparison_table_lines(
            table_heading, "slowest", "fastest", rows)
    for note in comparison.get("notes") or []:
        lines.append(f"- {note}")
    if comparison.get("notes"):
        lines.append("")
    return lines


def _fastest_slowest_histogram_block_lines(comparison, label):
    """Fastest/slowest runs' per-op histogram blocks, or [].

    ``comparison`` is a
    :func:`_fastest_slowest_histogram_comparison` dict and
    ``label`` formats the step (e.g. ``"5 keys"``). The fastest
    and slowest runs' per-op latency shapes are drawn with the
    shared :func:`_per_op_histogram_block` helper the step's
    own per-op blocks use, so the shape move reads as bars as
    well as the numbers in the comparison table just above —
    fastest first, then slowest. Empty when the comparison
    carries no histograms — a single repeat run, identical
    runs, or a picked run with no usable histograms — since the
    note above already names the reason.
    """
    fastest = comparison.get("fastest_histograms_by_op")
    slowest = comparison.get("slowest_histograms_by_op")
    if not fastest or not slowest:
        return []
    return (
        _per_op_histogram_block(
            f"##### {label} — fastest repeat run "
            f"(run {comparison['fastest_run']}) per-op latency "
            "histogram",
            fastest)
        + _per_op_histogram_block(
            f"##### {label} — slowest repeat run "
            f"(run {comparison['slowest_run']}) per-op latency "
            "histogram",
            slowest)
    )


def _per_op_fastest_slowest_histogram_block_lines(comparison, label):
    """Fastest/slowest runs' histogram blocks for one op, or [].

    ``comparison`` is a
    :func:`_per_op_fastest_slowest_histogram_comparison` dict and
    ``label`` formats the section (e.g. ``"5 keys"`` for a step,
    the result name for the main repeat section). The op's fastest
    and slowest runs' latency shapes for that op alone are drawn
    with the shared :func:`_per_op_histogram_block` helper the
    per-op blocks use, from the bucket lists the comparison
    already carries under ``fastest_histogram`` and
    ``slowest_histogram`` — fastest first, then slowest — so
    the shape move reads as bars as well as the numbers in the
    comparison table just above. Empty when the comparison
    carries no histograms for the op — a single repeat run,
    identical runs, or a picked run with no usable histogram —
    since the note above already names the reason.
    """
    op = comparison["op"]
    fastest = comparison.get("fastest_histogram")
    slowest = comparison.get("slowest_histogram")
    if not fastest or not slowest:
        return []
    return (
        _per_op_histogram_block(
            f"##### {label} — {op} fastest repeat run "
            f"(run {comparison['fastest_run']}) latency histogram",
            {op: fastest})
        + _per_op_histogram_block(
            f"##### {label} — {op} slowest repeat run "
            f"(run {comparison['slowest_run']}) latency histogram",
            {op: slowest})
    )


def _per_op_fastest_slowest_lines(runs, label):
    """Per-op fastest-vs-slowest repeat-run comparison lines, or [].

    ``runs`` is one repeat's ``repeat.runs`` — a sweep step's, or
    the main run's — and ``label`` formats the section (e.g.
    ``"5 keys"`` for a step, the result name for the main repeat
    section). One section per op that ran: the op's own fastest
    and slowest runs by that op's ops/sec, their p50/p99 and the
    p99 change between them, then the op's own histogram
    comparison table — that op's p50/p99 in both runs, the p99
    change, the bucket drift, and each side's error count for
    the op — drawn by the shared
    :func:`_histogram_comparison_table_lines` helper, from the
    same :func:`_per_op_fastest_slowest_histogram_comparison`
    dict the JSON report carries under
    ``repeat.histogram_comparison.per_op[OP]``, so the two
    views cannot disagree and a repeat run where one op's runs
    swing while the overall winner stays steady still names the
    op — and then the fastest and slowest runs' histogram
    blocks for that op alone, drawn by the shared
    :func:`_per_op_histogram_block` helper from the bucket
    lists the same dict carries under ``fastest_histogram``
    and ``slowest_histogram``, so the shape move reads as bars
    as well as numbers next to the table. When nothing is
    comparable for an op — it ran in only one run, its runs'
    ops/sec are all identical, or a picked run carries no
    usable histogram for it — a note names the reason instead
    of a table, and no blocks.
    """
    lines = []

    def _fmt(value):
        return (f"{value:.3f}"
                if isinstance(value, (int, float)) else "-")

    for op in _repeat_run_ops(runs):
        comparison = _per_op_fastest_slowest_histogram_comparison(
            runs, op)
        lines.append(f"##### {label} — {op} fastest vs slowest "
                     "repeat run")
        lines.append("")
        rows = comparison.get("rows")
        if rows:
            row = rows[0]
            change = row["p99_change_pct"]
            change_text = (f"{change:+.1f}%"
                           if change is not None else "-")
            lines.append(
                f"Fastest run {comparison['fastest_run']} vs slowest "
                f"run {comparison['slowest_run']} for {op}: p50 "
                f"{_fmt(row['p50_from_ms'])} ms -> "
                f"{_fmt(row['p50_to_ms'])} ms, p99 "
                f"{_fmt(row['p99_from_ms'])} ms -> "
                f"{_fmt(row['p99_to_ms'])} ms (p99 {change_text})."
            )
            lines.append("")
            lines += _histogram_comparison_table_lines(
                f"##### {label} — {op} fastest vs slowest repeat "
                "run histogram comparison",
                "slowest", "fastest", rows)
            lines += _per_op_fastest_slowest_histogram_block_lines(
                comparison, label)
        for note in comparison.get("notes") or []:
            lines.append(f"- {note}")
        if comparison.get("notes"):
            lines.append("")
    return lines


def _repeat_fastest_slowest_lines(result):
    """Fastest-vs-slowest repeat-run comparison lines, or [].

    One section per repeated result: the fastest and slowest
    runs' overall p50/p99 and the p99 change between them, then
    the per-op ops/sec and p99 delta table — one row per op,
    with the fastest and slowest runs' ops/sec and p99 and the
    percentage change of each, drawn by the shared
    :func:`_per_op_delta_table_lines` helper the compare view
    uses, from the same rows the JSON report carries under
    ``repeat.histogram_comparison.per_op_deltas``, so the two
    views cannot disagree and a noisy repeat run shows which
    op's throughput moved, not just its tail — and then the
    per-op histogram comparison table — each op's p50/p99 in
    the slowest and fastest runs, the p99 change, the bucket
    drift, and each side's per-op error count — drawn by the shared
    :func:`_histogram_comparison_table_lines` helper the trend
    and best/worst views use, from the same rows the JSON report
    carries under ``repeat.histogram_comparison``, so the two
    views cannot disagree and a noisy repeat run shows which op's
    latency shape moved — and then a per-op fastest-vs-slowest
    section for each op that ran: the op's own fastest and
    slowest runs by that op's ops/sec, with the op's own
    histogram comparison table, and the fastest and slowest
    runs' histogram blocks for that op alone next to the table,
    so a repeat run where one op's runs swing while the
    overall winner stays steady still names the op. When nothing is comparable — a single repeat run,
    identical runs, or a picked run with no usable histograms —
    a note names the reason instead of a table.
    Empty for a result with no repeat runs.
    """
    if not result.repeat_runs:
        return []
    comparison = _repeat_fastest_slowest_histogram_comparison(result)
    lines = _fastest_slowest_comparison_lines(
        comparison,
        f"### Fastest vs slowest repeat run — {result.name}",
        f"#### {result.name} — fastest vs slowest repeat run "
        "histogram comparison",
        f"#### {result.name} — fastest vs slowest repeat run "
        "per-op deltas")
    lines += _per_op_fastest_slowest_lines(result.repeat_runs,
                                           result.name)
    return lines


def _repeat_lines(result):
    """Per-run table for a repeated result, or [] for a single run.

    One row per run with its ops/sec and p99, so the spread behind
    the reported medians is visible; the summary table above
    already shows the medians themselves. The table is followed by
    the run-to-run spread summary (min, median, max, spread and
    spread as a percentage of the median, overall and per
    operation), and then by a per-operation latency histogram per
    run — the same shared helper the sweep sections use, so a
    run where one op type slows down names the op — and then by
    the fastest-vs-slowest repeat-run comparison — the per-op
    ops/sec and p99 delta table, so a noisy repeat run shows
    which op's throughput moved, and the histogram comparison,
    so it shows which op's latency shape moved — and
    then by a per-op fastest-vs-slowest section for each op that
    ran, so a repeat run where one op's runs swing while the
    overall winner stays steady still names the op.
    Runs recorded before 0.34.0 carry no ``histograms_by_op`` and
    render the table only.
    """
    if not result.repeat_runs:
        return []
    lines = [
        f"### Repeat runs — {result.name}",
        "",
        f"Median of {len(result.repeat_runs)} runs "
        f"({result.median_ops_per_sec:,.0f} ops/sec, "
        f"p99 {result.median_p99_ms:.3f} ms).",
        "",
        "| Run | Ops | Ops/sec | Mean (ms) | p50 (ms) | p95 (ms) | "
        "p99 (ms) | Errors |",
        "| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for entry in result.repeat_runs:
        lines.append(
            f"| {entry['run']} | {entry['ops']} | "
            f"{entry['ops_per_sec']:,.0f} | {entry['mean_ms']:.3f} | "
            f"{entry['p50_ms']:.3f} | {entry['p95_ms']:.3f} | "
            f"{entry['p99_ms']:.3f} | {entry['errors']} |"
        )
    lines.append("")
    lines += _repeat_spread_lines(result)
    lines += _sweep_per_op_histogram_lines(
        lambda entry: f"Run {entry['run']}", result.repeat_runs)
    lines += _repeat_fastest_slowest_lines(result)
    return lines


def _client_sweep_lines(result):
    """Client-count sweep table for one result, or [] when no sweep ran.

    The table is followed by a per-operation latency histogram
    per swept count, so a count where one op type slows down shows
    which op it is, not just that the p99 moved. When a step ran
    ``--repeat`` more than once its table row shows the medians
    over the runs, and a per-step repeat block shows the runs
    behind them. The table also carries each step's total error
    count (an Errors column, its per-op counts summed, n/a for
    a step with no usable counts) — the same count the JSON
    report carries under the step's ``errors``.
    """
    if not result.client_sweep:
        return []
    lines = [
        f"### Client sweep — {result.name}",
        "",
        "| Clients | Ops | Ops/sec | Mean (ms) | p99 (ms) | Errors |",
        "| ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for entry in result.client_sweep:
        lines.append(
            f"| {entry['clients']} | {entry['ops']} | "
            f"{entry['ops_per_sec']:,.0f} | {entry['mean_ms']:.3f} | "
            f"{entry['p99_ms']:.3f} | "
            f"{_fmt_error_count(_sweep_step_total_error_count(entry))} |"
        )
    lines.append("")
    lines += _sweep_repeat_lines(
        lambda entry: f"{entry['clients']} clients",
        result.client_sweep)
    lines += _sweep_per_op_histogram_lines(
        lambda entry: f"{entry['clients']} clients",
        result.client_sweep)
    return lines


def _value_size_sweep_lines(result):
    """Value-size sweep table for one result, or [] when no sweep ran.

    The table is followed by a per-operation latency histogram
    per swept size, so a size where one op type slows down shows
    which op it is, not just that the p99 moved. When a step ran
    ``--repeat`` more than once its table row shows the medians
    over the runs, and a per-step repeat block shows the runs
    behind them. The table also carries each step's total error
    count (an Errors column, its per-op counts summed, n/a for
    a step with no usable counts) — the same count the JSON
    report carries under the step's ``errors``.
    """
    if not result.value_sweep:
        return []
    lines = [
        f"### Value size sweep — {result.name}",
        "",
        "| Value size (bytes) | Ops | Ops/sec | Mean (ms) | p99 (ms) | "
        "Errors |",
        "| ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for entry in result.value_sweep:
        lines.append(
            f"| {entry['value_size']:,} | {entry['ops']} | "
            f"{entry['ops_per_sec']:,.0f} | {entry['mean_ms']:.3f} | "
            f"{entry['p99_ms']:.3f} | "
            f"{_fmt_error_count(_sweep_step_total_error_count(entry))} |"
        )
    lines.append("")
    lines += _sweep_repeat_lines(
        lambda entry: f"{entry['value_size']:,} byte values",
        result.value_sweep)
    lines += _sweep_per_op_histogram_lines(
        lambda entry: f"{entry['value_size']:,} byte values",
        result.value_sweep)
    return lines


def _pipeline_sweep_lines(result):
    """Pipeline-depth sweep table for one result, or [] when no sweep ran.

    The table is followed by a per-operation latency histogram
    per swept depth, so a depth where one op type slows down shows
    which op it is, not just that the p99 moved. When a step ran
    ``--repeat`` more than once its table row shows the medians
    over the runs, and a per-step repeat block shows the runs
    behind them. The table also carries each step's total error
    count (an Errors column, its per-op counts summed, n/a for
    a step with no usable counts) — the same count the JSON
    report carries under the step's ``errors``.
    """
    if not result.pipeline_sweep:
        return []
    lines = [
        f"### Pipeline sweep — {result.name}",
        "",
        "| Pipeline depth | Ops | Ops/sec | Mean (ms) | p99 (ms) | "
        "Errors |",
        "| ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for entry in result.pipeline_sweep:
        lines.append(
            f"| {entry['pipeline']} | {entry['ops']} | "
            f"{entry['ops_per_sec']:,.0f} | {entry['mean_ms']:.3f} | "
            f"{entry['p99_ms']:.3f} | "
            f"{_fmt_error_count(_sweep_step_total_error_count(entry))} |"
        )
    lines.append("")
    lines += _sweep_repeat_lines(
        lambda entry: f"{entry['pipeline']} commands",
        result.pipeline_sweep)
    lines += _sweep_per_op_histogram_lines(
        lambda entry: f"{entry['pipeline']} commands",
        result.pipeline_sweep)
    return lines


def _mix_sweep_lines(result):
    """Read:write mix sweep table for one result, or [] when no sweep ran.

    The table is followed by a per-operation latency histogram
    per swept ratio, so a ratio where one op type slows down shows
    which op it is, not just that the p99 moved. When a step ran
    ``--repeat`` more than once its table row shows the medians
    over the runs, and a per-step repeat block shows the runs
    behind them. The table also carries each step's total error
    count (an Errors column, its per-op counts summed, n/a for
    a step with no usable counts) — the same count the JSON
    report carries under the step's ``errors``.
    """
    if not result.mix_sweep:
        return []
    lines = [
        f"### Mix sweep — {result.name}",
        "",
        "| Mix (read:write) | Ops | Ops/sec | Mean (ms) | p99 (ms) | "
        "Errors |",
        "| ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for entry in result.mix_sweep:
        lines.append(
            f"| {entry['mix']} | {entry['ops']} | "
            f"{entry['ops_per_sec']:,.0f} | {entry['mean_ms']:.3f} | "
            f"{entry['p99_ms']:.3f} | "
            f"{_fmt_error_count(_sweep_step_total_error_count(entry))} |"
        )
    lines.append("")
    lines += _sweep_repeat_lines(
        lambda entry: f"mix {entry['mix']}",
        result.mix_sweep)
    lines += _sweep_per_op_histogram_lines(
        lambda entry: f"mix {entry['mix']}",
        result.mix_sweep)
    return lines


def _time_series_lines(result):
    """Per-second ops/latency/errors table for one result, or [].

    The Errors column follows the latency columns so existing
    column positions do not move; it carries the same
    per-second counts as the JSON ``time_series`` buckets and
    the CSV export (n/a for a result built before error times
    were kept). One column per op that ran or failed follows
    it (``SET errors`` and so on), carrying that op's share of
    the second's failures from the same buckets — n/a for a
    result built before error times were kept by op, a real 0
    for an op that failed nothing that second — and one column
    per client that ran or failed follows those (``Client 0
    errors`` and so on), carrying that client's share the same
    way, n/a for a result built before error times were kept
    by client, and one column per such client follows those
    (``Client 0 ops`` and so on), carrying that client's
    successful ops in the second from the same buckets —
    summing to the Ops column, a real 0 for a client that
    completed nothing that second, n/a for a result built
    before completion times were kept by client — and one
    column per op that ran or failed follows those (``SET
    ops`` and so on), carrying that op's successful ops the
    same way, so a second carried by GETs while SETs stalled
    does not read as uniform progress, and one column per such
    op follows those (``SET mean (ms)`` and so on), carrying
    that op's mean latency in the second from the same
    buckets, so a second where SETs slowed while GETs stayed
    fast does not read as uniform slowness; an op that
    completed nothing that second reads n/a there, not 0.000,
    as does a result built before per-op completion times
    were kept (or whose per-op latencies do not line up with
    them), and one column per client that ran or failed
    follows those (``Client 0 mean (ms)`` and so on), carrying
    that client's mean latency in the second from the same
    buckets, so a second where one client slowed while the
    rest stayed fast does not read as uniform slowness; a
    client that completed nothing that second reads n/a
    there, not 0.000, as does a result built before
    per-client completion times were kept (or whose
    per-client latencies do not line up with them), and one
    column per op that ran or failed follows those (``SET
    max (ms)`` and so on), carrying that op's max latency
    in the second from the same buckets, so a spike second
    names which op spiked — the largest per-op max is the
    Max column; an op that completed nothing that second
    reads n/a there, not 0.000, as does a result built
    before per-op completion times were kept (or whose
    per-op latencies do not line up with them), and one
    column per client that ran or failed follows those
    (``Client 0 max (ms)`` and so on), carrying that
    client's max latency in the second from the same
    buckets, so a spike second names which client spiked
    — the largest per-client max is the Max column; a
    client that completed nothing that second reads n/a
    there, not 0.000, as does a result built before
    per-client completion times were kept (or whose
    per-client latencies do not line up with them), and a
    ``p99 (ms)`` column carries that second's overall
    nearest-rank p99 latency from the same buckets, so one
    outlier and a broadly slow second do not read the same;
    a second with no ops reads 0.000 there, like Mean/Max,
    and one column per op that ran or failed follows it
    (``SET p99 (ms)`` and so on), carrying that op's
    nearest-rank p99 latency in the second from the same
    buckets, so which op was broadly slow does not read as
    uniform slowness; an op that completed nothing that
    second reads n/a there, not 0.000, as does a result
    built before per-op completion times were kept (or
    whose per-op latencies do not line up with them), and
    one column per client that ran or failed follows those
    (``Client 0 p99 (ms)`` and so on), carrying that
    client's nearest-rank p99 latency in the second from
    the same buckets, so which client was broadly slow
    does not read as uniform slowness; a client that
    completed nothing that second reads n/a there, not
    0.000, as does a result built before per-client
    completion times were kept (or whose per-client
    latencies do not line up with them), and a final
    ``p95 (ms)`` column carries that second's overall
    nearest-rank p95 latency from the same buckets, so
    the shape between the mean and the p99 reads per
    second too; a second with no ops reads 0.000 there,
    like Mean/Max/p99; appended after the per-client p99
    columns so existing column positions do not move, and
    one column per op that ran or failed follows it
    (``SET p95 (ms)`` and so on), carrying that op's
    nearest-rank p95 latency in the second from the same
    buckets, so which op was broadly slow does not read
    as uniform slowness at the 95th percentile either;
    an op that completed nothing that second reads n/a
    there, not 0.000, as does a result built before
    per-op completion times were kept (or whose per-op
    latencies do not line up with them), and one column
    per client that ran or failed follows those
    (``Client 0 p95 (ms)`` and so on), carrying that
    client's nearest-rank p95 latency in the second from
    the same buckets, so which client was broadly slow
    does not read as uniform slowness at the 95th
    percentile either; a client that completed nothing
    that second reads n/a there, not 0.000, as does a
    result built before per-client completion times were
    kept (or whose per-client latencies do not line up
    with them), and a ``p50 (ms)`` column carries
    that second's overall nearest-rank p50 latency from
    the same buckets, so the typical op reads apart from
    the tail per second too; a second with no ops reads
    0.000 there, like Mean/Max/p99/p95; appended after
    the per-client p95 columns so existing column
    positions do not move, and one column per op that
    ran or failed follows it (``SET p50 (ms)`` and so on),
    carrying that op's nearest-rank p50 latency in the
    second from the same buckets, so which op's typical
    latency moved does not read as uniform slowness; an
    op that completed nothing that second reads n/a
    there, not 0.000, as does a result built before
    per-op completion times were kept (or whose per-op
    latencies do not line up with them), and one column
    per client that ran or failed follows those
    (``Client 0 p50 (ms)`` and so on), carrying that
    client's nearest-rank p50 latency in the second from
    the same buckets, so which client's typical latency
    moved does not read as uniform slowness; a client
    that completed nothing that second reads n/a there,
    not 0.000, as does a result built before per-client
    completion times were kept (or whose per-client
    latencies do not line up with them), and a
    ``min (ms)`` column carries that second's overall
    min latency from the same buckets, so the fastest
    op reads apart from the typical op and the tail
    per second too; a second with no ops reads 0.000
    there, like Mean/Max/p99/p95/p50; appended after
    the per-client p50 columns so existing column
    positions do not move, and one column per op that
    ran or failed follows it (``SET min (ms)`` and so on),
    carrying that op's min latency in the second from
    the same buckets, so which op's fastest latency
    moved does not read as uniform speed — the smallest
    per-op min is the min column; an op that completed
    nothing that second reads n/a there, not 0.000, as
    does a result built before per-op completion times
    were kept (or whose per-op latencies do not line up
    with them), and one column per client that ran or
    failed follows those (``Client 0 min (ms)`` and so on),
    carrying that client's min latency in the second from
    the same buckets, so which client's fastest latency
    moved does not read as uniform speed — the smallest
    per-client min is the min column; a client that
    completed nothing that second reads n/a there, not
    0.000, as does a result built before per-client
    completion times were kept (or whose per-client
    latencies do not line up with them), and a
    ``spread (ms)`` column carries that second's overall
    latency spread (max minus min) from the same buckets,
    so a second whose floor and ceiling pulled apart
    reads apart from one that merely shifted; a second
    with no ops reads 0.000 there, like
    Mean/Max/p99/p95/p50/min; appended after the
    per-client min columns so existing column positions
    do not move, and one column per op that ran or failed
    follows it (``SET spread (ms)`` and so on), carrying
    that op's latency spread in the second from the same
    buckets, so which op's floor and ceiling pulled apart
    does not read as uniform widening — each per-op spread
    is that op's max minus min; an op that completed
    nothing that second reads n/a there, not 0.000, as
    does a result built before per-op completion times
    were kept (or whose per-op latencies do not line up
    with them), and one column per client that ran or
    failed follows those (``Client 0 spread (ms)`` and so
    on), carrying that client's latency spread in the
    second from the same buckets, so which client's floor
    and ceiling pulled apart does not read as uniform
    widening — each per-client spread is that client's
    max minus min; a client that completed nothing that
    second reads n/a there, not 0.000, as does a result
    built before per-client completion times were kept
    (or whose per-client latencies do not line up with
    them), and a ``stddev (ms)`` column carries
    that second's overall latency standard deviation
    (population standard deviation around that second's
    mean) from the same buckets, so a second whose
    samples scatter around the mean reads apart from one
    with a single outlier stretching the spread; a
    second with no ops reads 0.000 there, like
    Mean/Max/p99/p95/p50/min/spread; appended after the
    per-client spread columns so existing column
    positions do not move, and a bucket built before
    stddev was kept whose max differs from its min reads
    n/a there, not 0.000, and one column per op that ran
    or failed follows it (``SET stddev (ms)`` and so on),
    carrying that op's latency standard deviation in the
    second from the same buckets, so which op's samples
    scatter does not read as uniform jitter — each per-op
    stddev is the population standard deviation around
    that op's mean; an op that completed nothing that
    second reads n/a there, not 0.000, as does a result
    built before per-op completion times were kept (or
    whose per-op latencies do not line up with them), and
    one column per client that ran or failed follows those
    (``Client 0 stddev (ms)`` and so on), carrying that
    client's latency standard deviation in the second from
    the same buckets, so which client's samples scatter
    does not read as uniform jitter — each per-client
    stddev is the population standard deviation around
    that client's mean; a client that completed nothing
    that second reads n/a there, not 0.000, as does a
    result built before per-client completion times were
    kept (or whose per-client latencies do not line up
    with them), and a ``p90 (ms)`` column carries
    that second's overall nearest-rank p90 latency from
    the same buckets, so the shape between the p50 and
    the p95 reads per second too; a second with no ops
    reads 0.000 there, like
    Mean/Max/p99/p95/p50/min/spread/stddev; appended after
    the per-client stddev columns so existing column
    positions do not move, and a bucket built before p90
    was kept whose max differs from its min reads n/a
    there, not 0.000, and one column per op that
    ran or failed follows it (``SET p90 (ms)`` and so
    on), carrying that op's nearest-rank p90 latency in
    the second from the same buckets, so which op's
    shape between its p50 and its p95 moved does not
    read as uniform; an op that completed nothing that
    second reads n/a there, not 0.000, as does a result
    built before per-op completion times were kept (or
    whose per-op latencies do not line up with them),
    and one column per client that ran or failed
    follows those (``Client 0 p90 (ms)`` and so on),
    carrying that client's nearest-rank p90 latency in
    the second from the same buckets, so which client's
    shape between its p50 and its p95 moved does not
    read as uniform either; a client that completed
    nothing that second reads n/a there, not 0.000, as
    does a result built before per-client completion
    times were kept (or whose per-client latencies do
    not line up with them), and a ``p75 (ms)`` column
    follows those, carrying that second's
    overall nearest-rank p75 latency from the same
    buckets, so the shape between the p50 and the p90
    reads per second too; a second with no ops reads
    0.000 there, like
    Mean/Max/p99/p95/p50/min/spread/stddev/p90; appended
    after the per-client p90 columns so existing column
    positions do not move, and a bucket built before
    p75 was kept whose max differs from its min reads
    n/a there, not 0.000, and one column per op that
    ran or failed follows it (``SET p75 (ms)`` and so
    on), carrying that op's nearest-rank p75 latency in
    the second from the same buckets, so which op's
    shape between its p50 and its p90 moved does not
    read as uniform; an op that completed nothing that
    second reads n/a there, not 0.000, as does a result
    built before per-op completion times were kept (or
    whose per-op latencies do not line up with them), and
    one column per client that ran or failed follows those
    (``Client 0 p75 (ms)`` and so on), carrying that
    client's nearest-rank p75 latency in the second from
    the same buckets, so which client's shape between its
    p50 and its p90 moved does not read as uniform either;
    a client that completed nothing that second reads n/a
    there, not 0.000, as does a result built before
    per-client completion times were kept (or whose
    per-client latencies do not line up with them), and
    a ``p25 (ms)`` column follows those, carrying
    that second's overall nearest-rank p25 latency from
    the same buckets, so the shape between the min and
    the p50 reads per second too; a second with no ops
    reads 0.000 there, like
    Mean/Max/p99/p95/p50/min/spread/stddev/p90/p75;
    appended after the per-client p75 columns so
    existing column positions do not move, and a bucket
    built before p25 was kept whose max differs from
    its min reads n/a there, not 0.000, and one column
    per op that ran or failed follows it (``SET p25
    (ms)`` and so on), carrying that op's nearest-rank
    p25 latency in the second from the same buckets, so
    which op's shape between its min and its p50 moved
    does not read as uniform; an op that completed
    nothing that second reads n/a there, not 0.000, as
    does a result built before per-op completion times
    were kept (or whose per-op latencies do not line up
    with them), and one column per client that ran or
    failed follows those (``Client 0 p25 (ms)`` and so
    on), carrying that client's nearest-rank p25 latency
    in the second from the same buckets, so which
    client's shape between its min and its p50 moved does
    not read as uniform either; a client that completed
    nothing that second reads n/a there, not 0.000, as
    does a result built before per-client completion
    times were kept (or whose per-client latencies do
    not line up with them), and
    a ``p10 (ms)`` column follows those, carrying
    that second's overall nearest-rank p10 latency from
    the same buckets, so the shape between the min and
    the p25 reads per second too; a second with no ops
    reads 0.000 there, like
    Mean/Max/p99/p95/p50/min/spread/stddev/p90/p75/p25;
    appended after the per-client p25 columns so
    existing column positions do not move, and a bucket
    built before p10 was kept whose max differs from
    its min reads n/a there, not 0.000, and one column
    per op that ran or failed follows it (``SET p10
    (ms)`` and so on), carrying that op's nearest-rank
    p10 latency in the second from the same buckets, so
    which op's shape between its min and its p25 moved
    does not read as uniform; an op that completed
    nothing that second reads n/a there, not 0.000, as
    does a result built before per-op completion times
    were kept (or whose per-op latencies do not line up
    with them), and one column per client that ran or
    failed follows those (``Client 0 p10 (ms)`` and so
    on), carrying that client's nearest-rank p10 latency
    in the second from the same buckets, so which
    client's shape between its min and its p25 moved does
    not read as uniform either; a client that completed
    nothing that second reads n/a there, not 0.000, as
    does a result built before per-client completion
    times were kept (or whose per-client latencies do
    not line up with them), and
    a ``p5 (ms)`` column follows those, carrying
    that second's overall nearest-rank p5 latency from
    the same buckets, so the shape between the min and
    the p10 reads per second too; a second with no ops
    reads 0.000 there, like
    Mean/Max/p99/p95/p50/min/spread/stddev/p90/p75/p25/p10;
    appended after the per-client p10 columns so
    existing column positions do not move, and a bucket
    built before p5 was kept whose max differs from
    its min reads n/a there, not 0.000, and one column
    per op that ran or failed follows it (``SET p5
    (ms)`` and so on), carrying that op's nearest-rank
    p5 latency in the second from the same buckets, so
    which op's shape between its min and its p10 moved
    does not read as uniform; an op that completed
    nothing that second reads n/a there, not 0.000, as
    does a result built before per-op completion times
    were kept (or whose per-op latencies do not line up
    with them), and one column per client that ran or
    failed follows those (``Client 0 p5 (ms)`` and so
    on), carrying that client's nearest-rank p5 latency
    in the second from the same buckets, so which
    client's shape between its min and its p10 moved does
    not read as uniform either; a client that completed
    nothing that second reads n/a there, not 0.000, as
    does a result built before per-client completion
    times were kept (or whose per-client latencies do
    not line up with them), and
    a ``p1 (ms)`` column follows those, carrying
    that second's overall nearest-rank p1 latency from
    the same buckets, so the shape between the min and
    the p5 reads per second too; a second with no ops
    reads 0.000 there, like
    Mean/Max/p99/p95/p50/min/spread/stddev/p90/p75/p25/p10/p5;
    appended after the per-client p5 columns so
    existing column positions do not move, and a bucket
    built before p1 was kept whose max differs from
    its min reads n/a there, not 0.000, and one column
    per op that ran or failed follows it (``SET p1
    (ms)`` and so on), carrying that op's nearest-rank
    p1 latency in the second from the same buckets, so
    which op's shape between its min and its p5 moved
    does not read as uniform; an op that completed
    nothing that second reads n/a there, not 0.000, as
    does a result built before per-op completion times
    were kept (or whose per-op latencies do not line up
    with them), and one column per client that ran or
    failed follows those (``Client 0 p1 (ms)`` and so
    on), carrying that client's nearest-rank p1 latency
    in the second from the same buckets, so which
    client's shape between its min and its p5 moved does
    not read as uniform either; a client that completed
    nothing that second reads n/a there, not 0.000, as
    does a result built before per-client completion
    times were kept (or whose per-client latencies do
    not line up with them), and
    a ``p99.9 (ms)`` column follows those, carrying
    that second's overall nearest-rank p99.9 latency
    from the same buckets, so the shape between the
    p99 and the max reads per second too; a second
    with no ops reads 0.000 there, like
    Mean/Max/p99/p95/p50/min/spread/stddev/p90/p75/p25/p10/p5/p1;
    appended after the per-client p1 columns so
    existing column positions do not move, and a bucket
    built before p99.9 was kept whose max differs from
    its min reads n/a there, not 0.000, and one column
    per op that ran or failed follows it (``SET p99.9
    (ms)`` and so on), carrying that op's nearest-rank
    p99.9 latency in the second from the same buckets, so
    which op's shape between its p99 and its max moved
    does not read as uniform; an op that completed
    nothing that second reads n/a there, not 0.000, as
    does a result built before per-op completion times
    were kept (or whose per-op latencies do not line up
    with them), and one column per client that ran or
    failed follows those (``Client 0 p99.9 (ms)`` and so
    on), carrying that client's nearest-rank p99.9 latency
    in the second from the same buckets, so which
    client's shape between its p99 and its max moved does
    not read as uniform either; a client that completed
    nothing that second reads n/a there, not 0.000, as
    does a result built before per-client completion
    times were kept (or whose per-client latencies do
    not line up with them), and
    a ``p99.99 (ms)`` column follows those, carrying
    that second's overall nearest-rank p99.99 latency
    from the same buckets, so the shape between the
    p99.9 and the max reads per second too; a second
    with no ops reads 0.000 there, like
    Mean/Max/p99/p95/p50/min/spread/stddev/p90/p75/p25/p10/p5/p1/p99.9;
    appended after the per-client p99.9 columns so
    existing column positions do not move, and a bucket
    built before p99.99 was kept whose max differs from
    its min reads n/a there, not 0.000, and one column
    per op that ran or failed follows it (``SET p99.99
    (ms)`` and so on), carrying that op's nearest-rank
    p99.99 latency in the second from the same buckets, so
    which op's shape between its p99.9 and its max moved
    does not read as uniform; an op that completed
    nothing that second reads n/a there, not 0.000, as
    does a result built before per-op completion times
    were kept (or whose per-op latencies do not line up
    with them), and one column per client that ran or
    failed follows those (``Client 0 p99.99 (ms)`` and so
    on), carrying that client's nearest-rank p99.99
    latency in the second from the same buckets, so which
    client's shape between its p99.9 and its max moved
    does not read as uniform either; a client that
    completed nothing that second reads n/a there, not
    0.000, as does a result built before per-client
    completion times were kept (or whose per-client
    latencies do not line up with them), and
    a ``p99.999 (ms)`` column follows those, carrying
    that second's overall nearest-rank p99.999 latency
    from the same buckets, so the shape between the
    p99.99 and the max reads per second too; a second
    with no ops reads 0.000 there, like
    Mean/Max/p99/p95/p50/min/spread/stddev/p90/p75/p25/p10/p5/p1/p99.9/p99.99;
    appended after the per-client p99.99 columns so
    existing column positions do not move, and a bucket
    built before p99.999 was kept whose max differs from
    its min reads n/a there, not 0.000, and one column
    per op that ran or failed follows it (``SET p99.999
    (ms)`` and so on), carrying that op's nearest-rank
    p99.999 latency in the second from the same buckets, so
    which op's shape between its p99.99 and its max moved
    does not read as uniform; an op that completed
    nothing that second reads n/a there, not 0.000, as
    does a result built before per-op completion times
    were kept (or whose per-op latencies do not line up
    with them), and one column per client that ran or
    failed follows those (``Client 0 p99.999 (ms)`` and so
    on), carrying that client's nearest-rank p99.999
    latency in the second from the same buckets, so which
    client's shape between its p99.99 and its max moved
    does not read as uniform either; a client that
    completed nothing that second reads n/a there, not
    0.000, as does a result built before per-client
    completion times were kept (or whose per-client
    latencies do not line up with them), and
    an ``IQR (ms)`` column follows those, carrying that
    second's overall interquartile range (p75 minus
    p25) from the same buckets, so the middle half's
    width reads per second apart from the full spread;
    a second with no ops reads 0.000 there, like
    Mean/Max/p99/p95/p50/min/spread/stddev/p90/p75/p25/p10/p5/p1/p99.9/p99.99/p99.999;
    appended after the per-client p99.999 columns so
    existing column positions do not move, and a bucket
    built before p75/p25 were kept whose max differs
    from its min reads n/a there, not 0.000. One column
    per op that ran or failed (``SET IQR (ms)``,
    ``GET IQR (ms)``, ``INCR IQR (ms)``,
    ``DEL IQR (ms)``) follows that, carrying that op's
    interquartile range (its p75 minus its p25) in the
    second from the per-op latencies, so which op's
    middle half widened does not read as uniform; an op
    that completed nothing that second reads n/a there,
    not 0.000 — an IQR over no ops is undefined. One
    column per client that ran or failed
    (``Client 0 IQR (ms)`` and so on) follows those,
    carrying that client's interquartile range (its p75
    minus its p25) in the second from the per-client
    latencies, so which client's middle half widened
    does not read as uniform either; a client that
    completed nothing that second reads n/a there, not
    0.000, as does a result built before per-client
    completion times were kept (or whose per-client
    latencies do not line up with them). A ``MAD (ms)``
    column follows those, carrying that second's overall
    median absolute deviation (the median of
    |latency - p50|) from the same buckets, so a robust
    spread around the typical op reads per second apart
    from the stddev; a second with no ops reads 0.000
    there, like
    Mean/Max/p99/p95/p50/min/spread/stddev/p90/p75/p25/p10/p5/p1/p99.9/p99.99/p99.999/IQR;
    appended after the per-client IQR columns so
    existing column positions do not move, and a bucket
    built before mad was kept whose max differs from
    its min reads n/a there, not 0.000. One column per
    op that ran or failed (``SET MAD (ms)``,
    ``GET MAD (ms)``, ``INCR MAD (ms)``,
    ``DEL MAD (ms)``) follows that, carrying that op's
    median absolute deviation (the median of
    |latency - its p50|) in the second from the per-op
    latencies, so which op's robust spread widened does
    not read as uniform; an op that completed nothing
    that second reads n/a there, not 0.000 — a MAD over
    no ops is undefined. One column per client that ran
    or failed (``Client 0 MAD (ms)`` and so on) follows
    those, carrying that client's median absolute
    deviation (the median of |latency - its p50|) in the
    second from the per-client latencies, so which
    client's robust spread widened does not read as
    uniform either; a client that completed nothing that
    second reads n/a there, not 0.000, as does a result
    built before per-client completion times were kept
    (or whose per-client latencies do not line up with
    them). A ``geomean (ms)`` column follows those,
    carrying that second's overall geometric mean
    latency (exp of the mean of the log latencies) from
    the same buckets, so a multiplicative centre reads
    per second apart from the arithmetic mean; a second
    with no ops reads 0.000 there, like
    Mean/Max/p99/p95/p50/min/spread/stddev/p90/p75/p25/p10/p5/p1/p99.9/p99.99/p99.999/IQR/MAD;
    appended after the per-client MAD columns so
    existing column positions do not move, and a bucket
    built before geomean was kept whose max differs
    from its min reads n/a there, not 0.000. One column
    per op that ran or failed (``SET geomean (ms)``,
    ``GET geomean (ms)``, ``INCR geomean (ms)``,
    ``DEL geomean (ms)``) follows that, carrying that
    op's geometric mean latency (exp of the mean of its
    log latencies) in the second from the per-op
    latencies, so which op's multiplicative centre moved
    does not read as uniform; an op that completed
    nothing that second reads n/a there, not 0.000 — a
    geomean over no ops is undefined, as does a result
    built before per-op completion times were kept (or
    whose per-op latencies do not line up with them). One
    column per client that ran or failed
    (``Client 0 geomean (ms)`` and so on) follows those,
    carrying that client's geometric mean latency (exp of
    the mean of its log latencies) in the second from the
    per-client latencies, so which client's multiplicative
    centre moved does not read as uniform either; a client
    that completed nothing that second reads n/a there,
    not 0.000, as does a result built before per-client
    completion times were kept (or whose per-client
    latencies do not line up with them). A
    ``harmonic (ms)`` column follows those, carrying
    that second's overall harmonic mean latency (the
    reciprocal of the mean of the reciprocal latencies)
    from the same buckets, so a centre weighted toward
    the fastest ops reads per second apart from the
    arithmetic and geometric means; a second with no ops
    (or with a zero sample) reads 0.000 there, like
    Mean/Max/p99/p95/p50/min/spread/stddev/p90/p75/p25/p10/p5/p1/p99.9/p99.99/p99.999/IQR/MAD/geomean;
    appended after the per-client geomean columns so
    existing column positions do not move, and a bucket
    built before harmonic was kept whose max differs
    from its min reads n/a there, not 0.000. One column
    per op that ran or failed (``SET harmonic (ms)``,
    ``GET harmonic (ms)``, ``INCR harmonic (ms)``,
    ``DEL harmonic (ms)``) follows that, carrying that
    op's harmonic mean latency (the reciprocal of the
    mean of its reciprocal latencies) in the second from
    the per-op latencies, so which op's fastest-weighted
    centre moved does not read as uniform; an op that
    completed nothing that second reads n/a there, not
    0.000 — a harmonic mean over no ops is undefined, as
    does a result built before per-op completion times
    were kept (or whose per-op latencies do not line up
    with them). One column per client that ran or failed
    (``Client 0 harmonic (ms)`` and so on) follows
    those, carrying that client's harmonic mean latency
    (the reciprocal of the mean of its reciprocal
    latencies) in the second from the per-client
    latencies, so which client's fastest-weighted centre
    moved does not read as uniform either; a client that
    completed nothing that second reads n/a there, not
    0.000 — a harmonic mean over no ops is undefined, as
    does a result built before per-client completion
    times were kept (or whose per-client latencies do
    not line up with them). An ``rms (ms)`` column
    follows those, carrying that second's overall root
    mean square latency (the square root of the mean of
    the squared latencies) from the same buckets, so a
    centre weighted toward the slowest ops reads per
    second apart from the arithmetic, geometric and
    harmonic means; a second with no ops reads 0.000
    there, like
    Mean/Max/p99/p95/p50/min/spread/stddev/p90/p75/p25/p10/p5/p1/p99.9/p99.99/p99.999/IQR/MAD/geomean/harmonic;
    appended after the per-client harmonic columns so
    existing column positions do not move, and a bucket
    built before rms was kept whose max differs from
    its min reads n/a there, not 0.000. One column per
    op that ran or failed (``SET rms (ms)``,
    ``GET rms (ms)``, ``INCR rms (ms)``,
    ``DEL rms (ms)``) follows that, carrying that op's
    root mean square latency (the square root of the
    mean of its squared latencies) in the second from
    the per-op latencies, so which op's
    slowest-weighted centre moved does not read as
    uniform; an op that completed nothing that second
    reads n/a there, not 0.000 — a root mean square
    over no ops is undefined, as does a result built
    before per-op completion times were kept (or whose
    per-op latencies do not line up with them). One
    column per client that ran or failed
    (``Client 0 rms (ms)``, ``Client 1 rms (ms)``, ...)
    follows those, carrying that client's root mean
    square latency (the square root of the mean of its
    squared latencies) in the second from the per-client
    latencies, so which client's slowest-weighted centre
    moved does not read as uniform; a client that
    completed nothing that second reads n/a there, not
    0.000 — a root mean square over no ops is undefined,
    as does a result built before per-client completion
    times were kept (or whose per-client latencies do
    not line up with them). A ``trimean (ms)`` column
    follows those, carrying that second's overall
    trimean latency ((p25 + 2*p50 + p75) / 4 over the
    nearest-rank quartiles) from the same buckets, so a
    robust centre between the median and the quartiles
    reads per second apart from the arithmetic mean,
    which a single outlier inflates; a second with no
    ops reads 0.000 there, like
    Mean/Max/p99/p95/p50/min/spread/stddev/p90/p75/p25/p10/p5/p1/p99.9/p99.99/p99.999/IQR/MAD/geomean/harmonic/rms;
    appended after the per-client rms columns so
    existing column positions do not move, and a bucket
    built before trimean was kept whose quartiles
    cannot be derived reads n/a there, not 0.000. One
    column per op that ran or failed
    (``SET trimean (ms)``, ``GET trimean (ms)``,
    ``INCR trimean (ms)``, ``DEL trimean (ms)``) follows
    that, carrying that op's trimean latency
    ((p25 + 2*p50 + p75) / 4 over its nearest-rank
    quartiles) in the second from the per-op latencies,
    so which op's robust centre moved does not read as
    uniform; an op that completed nothing that second
    reads n/a there, not 0.000 — a trimean over no ops
    is undefined, as does a result built before per-op
    completion times were kept (or whose per-op
    latencies do not line up with them). One column per
    client that ran or failed (``Client 0 trimean
    (ms)``, ``Client 1 trimean (ms)``, ...) follows
    those, carrying that client's trimean latency
    ((p25 + 2*p50 + p75) / 4 over its nearest-rank
    quartiles) in the second from the per-client
    latencies, so which client's robust centre moved
    does not read as uniform; a client that completed
    nothing that second reads n/a there, not 0.000 — a
    trimean over no ops is undefined, as does a result
    built before per-client completion times were kept
    (or whose per-client latencies do not line up with
    them). A ``midhinge (ms)`` column follows those,
    carrying that second's overall midhinge latency
    ((p25 + p75) / 2 over the nearest-rank quartiles)
    from the same buckets, so a robust centre between
    the quartiles reads per second apart from the
    trimean and the arithmetic mean; a second with no
    ops reads 0.000 there, like
    Mean/Max/p99/p95/p50/min/spread/stddev/p90/p75/p25/p10/p5/p1/p99.9/p99.99/p99.999/IQR/MAD/geomean/harmonic/rms/trimean;
    appended after the per-client trimean columns so
    existing column positions do not move, and a
    bucket built before midhinge was kept whose
    quartiles cannot be derived reads n/a there, not
    0.000. One column per op that ran or failed
    (``SET midhinge (ms)``, ``GET midhinge (ms)``,
    ``INCR midhinge (ms)``, ``DEL midhinge (ms)``)
    follows that, carrying that op's midhinge latency
    ((p25 + p75) / 2 over its nearest-rank quartiles)
    in the second from the per-op latencies, so which
    op's robust centre moved does not read as uniform;
    an op that completed nothing that second reads n/a
    there, not 0.000 — a midhinge over no ops is
    undefined, as does a result built before per-op
    completion times were kept (or whose per-op
    latencies do not line up with them). One column per
    client that ran or failed (``Client 0 midhinge
    (ms)``, ``Client 1 midhinge (ms)``, ...) follows
    those, carrying that client's midhinge latency
    ((p25 + p75) / 2 over its nearest-rank quartiles)
    in the second from the per-client latencies, so
    which client's robust centre moved does not read as
    uniform; a client that completed nothing that
    second reads n/a there, not 0.000 — a midhinge over
    no ops is undefined, as does a result built before
    per-client completion times were kept (or whose
    per-client latencies do not line up with them). A
    ``midrange (ms)`` column follows those, carrying
    that second's overall midrange latency
    ((min + max) / 2 over that second's samples) from
    the same buckets, so the centre of that second's
    extremes reads per second apart from the midhinge
    and the arithmetic mean; a second with no ops
    reads 0.000 there, like
    Mean/Max/p99/p95/p50/min/spread/stddev/p90/p75/p25/p10/p5/p1/p99.9/p99.99/p99.999/IQR/MAD/geomean/harmonic/rms/trimean/midhinge;
    appended after the per-client midhinge columns so
    existing column positions do not move, and a
    bucket built before midrange was kept whose
    min/max cannot be derived reads n/a there, not
    0.000. One column per op that ran or failed
    (``SET midrange (ms)``, ``GET midrange (ms)``,
    ``INCR midrange (ms)``, ``DEL midrange (ms)``)
    follows that, carrying that op's midrange latency
    ((min + max) / 2 over its samples) in the second
    from the per-op latencies, so which op's extremes
    centred where does not read as uniform; an op that
    completed nothing that second reads n/a there, not
    0.000 — a midrange over no ops is undefined, as
    does a result built before per-op completion times
    were kept (or whose per-op latencies do not line
    up with them). One column per client that ran or
    failed (``Client 0 midrange (ms)``, ``Client 1
    midrange (ms)``, ...) follows those, carrying that
    client's midrange latency ((min + max) / 2 over its
    samples) in the second from the per-client
    latencies, so which client's extremes centred where
    does not read as uniform; a client that completed
    nothing that second reads n/a there, not 0.000 — a
    midrange over no ops is undefined, as does a result
    built before per-client completion times were kept
    (or whose per-client latencies do not line up with
    them).
    Seconds
    past
    the last successful op that hold only errors still get
    rows, so an all-failure run shows its failure seconds here
    too.
    """
    series = _time_series_buckets(result)
    if not series:
        return []
    error_ops = _error_ops([result])
    clients = _time_series_clients([result])
    lines = [
        f"### Latency over time — {result.name}",
        "",
        "| Second | Ops | Mean (ms) | Max (ms) | Errors |" +
        "".join(f" {op} errors |" for op in error_ops) +
        "".join(f" Client {c} errors |" for c in clients) +
        "".join(f" Client {c} ops |" for c in clients) +
        "".join(f" {op} ops |" for op in error_ops) +
        "".join(f" {op} mean (ms) |" for op in error_ops) +
        "".join(f" Client {c} mean (ms) |" for c in clients) +
        "".join(f" {op} max (ms) |" for op in error_ops) +
        "".join(f" Client {c} max (ms) |" for c in clients) +
        " p99 (ms) |" +
        "".join(f" {op} p99 (ms) |" for op in error_ops) +
        "".join(f" Client {c} p99 (ms) |" for c in clients) +
        " p95 (ms) |" +
        "".join(f" {op} p95 (ms) |" for op in error_ops) +
        "".join(f" Client {c} p95 (ms) |" for c in clients) +
        " p50 (ms) |" +
        "".join(f" {op} p50 (ms) |" for op in error_ops) +
        "".join(f" Client {c} p50 (ms) |" for c in clients) +
        " min (ms) |" +
        "".join(f" {op} min (ms) |" for op in error_ops) +
        "".join(f" Client {c} min (ms) |" for c in clients) +
        " spread (ms) |" +
        "".join(f" {op} spread (ms) |" for op in error_ops) +
        "".join(f" Client {c} spread (ms) |" for c in clients) +
        " stddev (ms) |" +
        "".join(f" {op} stddev (ms) |" for op in error_ops) +
        "".join(f" Client {c} stddev (ms) |" for c in clients) +
        " p90 (ms) |" +
        "".join(f" {op} p90 (ms) |" for op in error_ops) +
        "".join(f" Client {c} p90 (ms) |" for c in clients) +
        " p75 (ms) |" +
        "".join(f" {op} p75 (ms) |" for op in error_ops) +
        "".join(f" Client {c} p75 (ms) |" for c in clients) +
        " p25 (ms) |" +
        "".join(f" {op} p25 (ms) |" for op in error_ops) +
        "".join(f" Client {c} p25 (ms) |" for c in clients) +
        " p10 (ms) |" +
        "".join(f" {op} p10 (ms) |" for op in error_ops) +
        "".join(f" Client {c} p10 (ms) |" for c in clients) +
        " p5 (ms) |" +
        "".join(f" {op} p5 (ms) |" for op in error_ops) +
        "".join(f" Client {c} p5 (ms) |" for c in clients) +
        " p1 (ms) |" +
        "".join(f" {op} p1 (ms) |" for op in error_ops) +
        "".join(f" Client {c} p1 (ms) |" for c in clients) +
        " p99.9 (ms) |" +
        "".join(f" {op} p99.9 (ms) |" for op in error_ops) +
        "".join(f" Client {c} p99.9 (ms) |" for c in clients) +
        " p99.99 (ms) |" +
        "".join(f" {op} p99.99 (ms) |" for op in error_ops) +
        "".join(f" Client {c} p99.99 (ms) |" for c in clients) +
        " p99.999 (ms) |" +
        "".join(f" {op} p99.999 (ms) |" for op in error_ops) +
        "".join(f" Client {c} p99.999 (ms) |" for c in clients) +
        " IQR (ms) |" +
        "".join(f" {op} IQR (ms) |" for op in error_ops) +
        "".join(f" Client {c} IQR (ms) |" for c in clients) +
        " MAD (ms) |" +
        "".join(f" {op} MAD (ms) |" for op in error_ops) +
        "".join(f" Client {c} MAD (ms) |" for c in clients) +
        " geomean (ms) |" +
        "".join(f" {op} geomean (ms) |" for op in error_ops) +
        "".join(f" Client {c} geomean (ms) |"
                for c in clients) +
        " harmonic (ms) |" +
        "".join(f" {op} harmonic (ms) |" for op in error_ops) +
        "".join(f" Client {c} harmonic (ms) |"
                for c in clients) +
        " rms (ms) |" +
        "".join(f" {op} rms (ms) |" for op in error_ops) +
        "".join(f" Client {c} rms (ms) |"
                for c in clients) +
        " trimean (ms) |" +
        "".join(f" {op} trimean (ms) |" for op in error_ops) +
        "".join(f" Client {c} trimean (ms) |"
                for c in clients) +
        " midhinge (ms) |" +
        "".join(f" {op} midhinge (ms) |" for op in error_ops) +
        "".join(f" Client {c} midhinge (ms) |"
                for c in clients) +
        " midrange (ms) |" +
        "".join(f" {op} midrange (ms) |" for op in error_ops) +
        "".join(f" Client {c} midrange (ms) |"
                for c in clients),
        "| ---: | ---: | ---: | ---: | ---: |" +
        " ---: |" * (27 * len(error_ops) + 27 * len(clients) + 23),
    ]
    for bucket in series:
        by_op = bucket["errors_by_op"]
        by_client = bucket["errors_by_client"]
        by_client_ops = bucket["ops_by_client"]
        by_op_ops = bucket["ops_by_op"]
        by_op_mean = bucket["mean_ms_by_op"]
        by_client_mean = bucket["mean_ms_by_client"]
        by_op_max = bucket["max_ms_by_op"]
        by_client_max = bucket["max_ms_by_client"]
        by_op_p99 = bucket["p99_ms_by_op"]
        by_client_p99 = bucket["p99_ms_by_client"]
        by_op_p95 = bucket["p95_ms_by_op"]
        by_client_p95 = bucket["p95_ms_by_client"]
        by_op_p50 = bucket["p50_ms_by_op"]
        by_client_p50 = bucket["p50_ms_by_client"]
        by_op_min = bucket["min_ms_by_op"]
        by_client_min = bucket["min_ms_by_client"]
        by_op_spread = bucket["spread_ms_by_op"]
        by_client_spread = bucket["spread_ms_by_client"]
        by_op_stddev = bucket["stddev_ms_by_op"]
        by_client_stddev = bucket["stddev_ms_by_client"]
        by_op_p90 = bucket["p90_ms_by_op"]
        by_client_p90 = bucket["p90_ms_by_client"]
        by_op_p75 = bucket["p75_ms_by_op"]
        by_client_p75 = bucket["p75_ms_by_client"]
        by_op_p25 = bucket["p25_ms_by_op"]
        by_client_p25 = bucket["p25_ms_by_client"]
        by_op_p10 = bucket["p10_ms_by_op"]
        by_client_p10 = bucket["p10_ms_by_client"]
        by_op_p5 = bucket["p5_ms_by_op"]
        by_client_p5 = bucket["p5_ms_by_client"]
        by_op_p1 = bucket["p1_ms_by_op"]
        by_client_p1 = bucket["p1_ms_by_client"]
        by_op_p99_9 = bucket["p99_9_ms_by_op"]
        by_client_p99_9 = bucket["p99_9_ms_by_client"]
        by_op_p99_99 = bucket["p99_99_ms_by_op"]
        by_client_p99_99 = bucket["p99_99_ms_by_client"]
        by_op_p99_999 = bucket["p99_999_ms_by_op"]
        by_client_p99_999 = bucket["p99_999_ms_by_client"]
        by_op_iqr = bucket["iqr_ms_by_op"]
        by_client_iqr = bucket["iqr_ms_by_client"]
        by_op_mad = bucket["mad_ms_by_op"]
        by_client_mad = bucket["mad_ms_by_client"]
        by_op_geomean = bucket["geomean_ms_by_op"]
        by_client_geomean = bucket["geomean_ms_by_client"]
        by_op_harmonic = bucket["harmonic_ms_by_op"]
        by_client_harmonic = bucket["harmonic_ms_by_client"]
        by_op_rms = bucket["rms_ms_by_op"]
        by_client_rms = bucket["rms_ms_by_client"]
        by_op_trimean = bucket["trimean_ms_by_op"]
        by_client_trimean = bucket["trimean_ms_by_client"]
        by_op_midhinge = bucket["midhinge_ms_by_op"]
        by_client_midhinge = bucket["midhinge_ms_by_client"]
        by_op_midrange = bucket["midrange_ms_by_op"]
        by_client_midrange = bucket["midrange_ms_by_client"]
        lines.append(
            f"| {bucket['second']} | {bucket['ops']} | "
            f"{bucket['mean_ms']:.3f} | {bucket['max_ms']:.3f} | "
            f"{_fmt_error_count(bucket['errors'])} |" +
            "".join(
                " {} |".format(_fmt_error_count(
                    by_op.get(op, 0) if by_op is not None else None))
                for op in error_ops) +
            "".join(
                " {} |".format(_fmt_error_count(
                    by_client.get(str(c), 0)
                    if by_client is not None else None))
                for c in clients) +
            "".join(
                " {} |".format(_fmt_error_count(
                    by_client_ops.get(str(c), 0)
                    if by_client_ops is not None else None))
                for c in clients) +
            "".join(
                " {} |".format(_fmt_error_count(
                    by_op_ops.get(op, 0)
                    if by_op_ops is not None else None))
                for op in error_ops) +
            "".join(
                " {} |".format(_fmt_latency_ms(
                    by_op_mean.get(op)
                    if by_op_mean is not None else None))
                for op in error_ops) +
            "".join(
                " {} |".format(_fmt_latency_ms(
                    by_client_mean.get(str(c))
                    if by_client_mean is not None else None))
                for c in clients) +
            "".join(
                " {} |".format(_fmt_latency_ms(
                    by_op_max.get(op)
                    if by_op_max is not None else None))
                for op in error_ops) +
            "".join(
                " {} |".format(_fmt_latency_ms(
                    by_client_max.get(str(c))
                    if by_client_max is not None else None))
                for c in clients) +
            f" {bucket['p99_ms']:.3f} |" +
            "".join(
                " {} |".format(_fmt_latency_ms(
                    by_op_p99.get(op)
                    if by_op_p99 is not None else None))
                for op in error_ops) +
            "".join(
                " {} |".format(_fmt_latency_ms(
                    by_client_p99.get(str(c))
                    if by_client_p99 is not None else None))
                for c in clients) +
            f" {bucket['p95_ms']:.3f} |" +
            "".join(
                " {} |".format(_fmt_latency_ms(
                    by_op_p95.get(op)
                    if by_op_p95 is not None else None))
                for op in error_ops) +
            "".join(
                " {} |".format(_fmt_latency_ms(
                    by_client_p95.get(str(c))
                    if by_client_p95 is not None else None))
                for c in clients) +
            f" {bucket['p50_ms']:.3f} |" +
            "".join(
                " {} |".format(_fmt_latency_ms(
                    by_op_p50.get(op)
                    if by_op_p50 is not None else None))
                for op in error_ops) +
            "".join(
                " {} |".format(_fmt_latency_ms(
                    by_client_p50.get(str(c))
                    if by_client_p50 is not None else None))
                for c in clients) +
            f" {bucket['min_ms']:.3f} |" +
            "".join(
                " {} |".format(_fmt_latency_ms(
                    by_op_min.get(op)
                    if by_op_min is not None else None))
                for op in error_ops) +
            "".join(
                " {} |".format(_fmt_latency_ms(
                    by_client_min.get(str(c))
                    if by_client_min is not None else None))
                for c in clients) +
            f" {bucket['spread_ms']:.3f} |" +
            "".join(
                " {} |".format(_fmt_latency_ms(
                    by_op_spread.get(op)
                    if by_op_spread is not None else None))
                for op in error_ops) +
            "".join(
                " {} |".format(_fmt_latency_ms(
                    by_client_spread.get(str(c))
                    if by_client_spread is not None else None))
                for c in clients) +
            " {} |".format(_fmt_latency_ms(bucket["stddev_ms"])) +
            "".join(
                " {} |".format(_fmt_latency_ms(
                    by_op_stddev.get(op)
                    if by_op_stddev is not None else None))
                for op in error_ops) +
            "".join(
                " {} |".format(_fmt_latency_ms(
                    by_client_stddev.get(str(c))
                    if by_client_stddev is not None else None))
                for c in clients) +
            " {} |".format(_fmt_latency_ms(bucket["p90_ms"])) +
            "".join(
                " {} |".format(_fmt_latency_ms(
                    by_op_p90.get(op)
                    if by_op_p90 is not None else None))
                for op in error_ops) +
            "".join(
                " {} |".format(_fmt_latency_ms(
                    by_client_p90.get(str(c))
                    if by_client_p90 is not None else None))
                for c in clients) +
            " {} |".format(_fmt_latency_ms(bucket["p75_ms"])) +
            "".join(
                " {} |".format(_fmt_latency_ms(
                    by_op_p75.get(op)
                    if by_op_p75 is not None else None))
                for op in error_ops) +
            "".join(
                " {} |".format(_fmt_latency_ms(
                    by_client_p75.get(str(c))
                    if by_client_p75 is not None else None))
                for c in clients) +
            " {} |".format(_fmt_latency_ms(bucket["p25_ms"])) +
            "".join(
                " {} |".format(_fmt_latency_ms(
                    by_op_p25.get(op)
                    if by_op_p25 is not None else None))
                for op in error_ops) +
            "".join(
                " {} |".format(_fmt_latency_ms(
                    by_client_p25.get(str(c))
                    if by_client_p25 is not None else None))
                for c in clients) +
            " {} |".format(_fmt_latency_ms(bucket["p10_ms"])) +
            "".join(
                " {} |".format(_fmt_latency_ms(
                    by_op_p10.get(op)
                    if by_op_p10 is not None else None))
                for op in error_ops) +
            "".join(
                " {} |".format(_fmt_latency_ms(
                    by_client_p10.get(str(c))
                    if by_client_p10 is not None else None))
                for c in clients) +
            " {} |".format(_fmt_latency_ms(bucket["p5_ms"])) +
            "".join(
                " {} |".format(_fmt_latency_ms(
                    by_op_p5.get(op)
                    if by_op_p5 is not None else None))
                for op in error_ops) +
            "".join(
                " {} |".format(_fmt_latency_ms(
                    by_client_p5.get(str(c))
                    if by_client_p5 is not None else None))
                for c in clients) +
            " {} |".format(_fmt_latency_ms(bucket["p1_ms"])) +
            "".join(
                " {} |".format(_fmt_latency_ms(
                    by_op_p1.get(op)
                    if by_op_p1 is not None else None))
                for op in error_ops) +
            "".join(
                " {} |".format(_fmt_latency_ms(
                    by_client_p1.get(str(c))
                    if by_client_p1 is not None else None))
                for c in clients) +
            " {} |".format(_fmt_latency_ms(bucket["p99_9_ms"])) +
            "".join(
                " {} |".format(_fmt_latency_ms(
                    by_op_p99_9.get(op)
                    if by_op_p99_9 is not None else None))
                for op in error_ops) +
            "".join(
                " {} |".format(_fmt_latency_ms(
                    by_client_p99_9.get(str(c))
                    if by_client_p99_9 is not None else None))
                for c in clients) +
            " {} |".format(_fmt_latency_ms(bucket["p99_99_ms"])) +
            "".join(
                " {} |".format(_fmt_latency_ms(
                    by_op_p99_99.get(op)
                    if by_op_p99_99 is not None else None))
                for op in error_ops) +
            "".join(
                " {} |".format(_fmt_latency_ms(
                    by_client_p99_99.get(str(c))
                    if by_client_p99_99 is not None else None))
                for c in clients) +
            " {} |".format(_fmt_latency_ms(bucket["p99_999_ms"])) +
            "".join(
                " {} |".format(_fmt_latency_ms(
                    by_op_p99_999.get(op)
                    if by_op_p99_999 is not None else None))
                for op in error_ops) +
            "".join(
                " {} |".format(_fmt_latency_ms(
                    by_client_p99_999.get(str(c))
                    if by_client_p99_999 is not None else None))
                for c in clients) +
            " {} |".format(_fmt_latency_ms(bucket["iqr_ms"])) +
            "".join(
                " {} |".format(_fmt_latency_ms(
                    by_op_iqr.get(op)
                    if by_op_iqr is not None else None))
                for op in error_ops) +
            "".join(
                " {} |".format(_fmt_latency_ms(
                    by_client_iqr.get(str(c))
                    if by_client_iqr is not None else None))
                for c in clients) +
            " {} |".format(_fmt_latency_ms(bucket["mad_ms"])) +
            "".join(
                " {} |".format(_fmt_latency_ms(
                    by_op_mad.get(op)
                    if by_op_mad is not None else None))
                for op in error_ops) +
            "".join(
                " {} |".format(_fmt_latency_ms(
                    by_client_mad.get(str(c))
                    if by_client_mad is not None else None))
                for c in clients) +
            " {} |".format(_fmt_latency_ms(bucket["geomean_ms"])) +
            "".join(
                " {} |".format(_fmt_latency_ms(
                    by_op_geomean.get(op)
                    if by_op_geomean is not None else None))
                for op in error_ops) +
            "".join(
                " {} |".format(_fmt_latency_ms(
                    by_client_geomean.get(str(c))
                    if by_client_geomean is not None else None))
                for c in clients) +
            " {} |".format(_fmt_latency_ms(bucket["harmonic_ms"])) +
            "".join(
                " {} |".format(_fmt_latency_ms(
                    by_op_harmonic.get(op)
                    if by_op_harmonic is not None else None))
                for op in error_ops) +
            "".join(
                " {} |".format(_fmt_latency_ms(
                    by_client_harmonic.get(str(c))
                    if by_client_harmonic is not None else None))
                for c in clients) +
            " {} |".format(_fmt_latency_ms(bucket["rms_ms"])) +
            "".join(
                " {} |".format(_fmt_latency_ms(
                    by_op_rms.get(op)
                    if by_op_rms is not None else None))
                for op in error_ops) +
            "".join(
                " {} |".format(_fmt_latency_ms(
                    by_client_rms.get(str(c))
                    if by_client_rms is not None else None))
                for c in clients) +
            " {} |".format(_fmt_latency_ms(bucket["trimean_ms"])) +
            "".join(
                " {} |".format(_fmt_latency_ms(
                    by_op_trimean.get(op)
                    if by_op_trimean is not None else None))
                for op in error_ops) +
            "".join(
                " {} |".format(_fmt_latency_ms(
                    by_client_trimean.get(str(c))
                    if by_client_trimean is not None else None))
                for c in clients) +
            " {} |".format(_fmt_latency_ms(bucket["midhinge_ms"])) +
            "".join(
                " {} |".format(_fmt_latency_ms(
                    by_op_midhinge.get(op)
                    if by_op_midhinge is not None else None))
                for op in error_ops) +
            "".join(
                " {} |".format(_fmt_latency_ms(
                    by_client_midhinge.get(str(c))
                    if by_client_midhinge is not None else None))
                for c in clients) +
            " {} |".format(_fmt_latency_ms(bucket["midrange_ms"])) +
            "".join(
                " {} |".format(_fmt_latency_ms(
                    by_op_midrange.get(op)
                    if by_op_midrange is not None else None))
                for op in error_ops) +
            "".join(
                " {} |".format(_fmt_latency_ms(
                    by_client_midrange.get(str(c))
                    if by_client_midrange is not None else None))
                for c in clients)
        )
    lines.append("")
    return lines

def _best_worst_op_lines(name, best_worst):
    """Best/worst op section for one compared backend, or [].

    ``best_worst`` is the ``best_worst`` dict
    :func:`kvbench.compare.compare_results` puts on each entry —
    the op whose ops/sec rose most and the op whose p99 fell
    most, and the other end of each — so the Markdown renders
    from the same picks the JSON report carries, and the two
    views cannot disagree. Each pick also carries its op's
    latency histogram from both runs, so the section draws the
    now and prev shapes for the op that moved most, right under
    the table. A comparison built before 0.59.0 carries picks
    with no histograms and renders only the table. A pick
    with no delta for a measure shows n/a for that measure.
    The picked ops' per-op histogram comparison table — each
    op's p50/p99 in both runs, the p99 change, and the bucket
    drift — renders under the histogram blocks, from the same
    ``histogram_comparison`` rows the JSON report carries, drawn
    by the shared :func:`_histogram_comparison_table_lines`
    helper the trend and best-vs-worst views use too, so the
    shape move reads as numbers as well as bars and the views
    cannot disagree. A comparison built before 0.60.0 carries
    no ``histogram_comparison`` and renders no table; when the
    baseline carries no per-op histograms the table's notes
    name the reason instead.
    """
    if not best_worst:
        return []
    lines = [
        f"#### {name} — best/worst op vs previous run",
        "",
    ]
    best_ops = best_worst.get("best_by_ops_sec")
    worst_ops = best_worst.get("worst_by_ops_sec")
    best_p99 = best_worst.get("best_by_p99")
    worst_p99 = best_worst.get("worst_by_p99")
    if (best_ops is not None or worst_ops is not None
            or best_p99 is not None or worst_p99 is not None):
        def _cell(pick, key):
            if pick is None:
                return "n/a"
            delta = pick.get(key)
            if delta is None:
                return f"{pick['op']} (n/a)"
            return f"{pick['op']} ({delta:+.1f}%)"

        lines += [
            "| | Best op | Worst op |",
            "| --- | --- | --- |",
            f"| Ops/sec Δ | {_cell(best_ops, 'ops_sec_delta_pct')} | "
            f"{_cell(worst_ops, 'ops_sec_delta_pct')} |",
            f"| p99 Δ | {_cell(best_p99, 'p99_delta_pct')} | "
            f"{_cell(worst_p99, 'p99_delta_pct')} |",
            "",
        ]
    for note in best_worst.get("notes") or []:
        lines.append(f"- {note}")
    if best_worst.get("notes"):
        lines.append("")
    # Each best/worst op's latency histogram from both runs, so
    # the op that moved most also shows how its latency shape
    # moved — rendered from the same pick dicts the JSON report
    # carries, so the two views cannot disagree. The same op
    # can be best on one measure and worst on another, so each
    # op renders once, in pick order. A baseline that carries no
    # per-op histograms renders only this run's shape; the
    # comparison section below already notes why the baseline's
    # are missing.
    seen = set()
    for key in ("best_by_ops_sec", "worst_by_ops_sec",
                "best_by_p99", "worst_by_p99"):
        pick = best_worst.get(key)
        if not pick or pick["op"] in seen:
            continue
        seen.add(pick["op"])
        if pick.get("histogram"):
            lines += _per_op_histogram_block(
                f"##### {name} — {pick['op']} latency histogram "
                "(now)",
                {pick["op"]: pick["histogram"]})
        if pick.get("baseline_histogram"):
            lines += _per_op_histogram_block(
                f"##### {name} — {pick['op']} latency histogram "
                "(prev)",
                {pick["op"]: pick["baseline_histogram"]})
    # The picked ops' per-op histogram comparison table, so the
    # shape move reads as numbers as well as bars — rendered
    # from the same shared rows the JSON report carries, so the
    # two views cannot disagree. A best_worst dict built before
    # 0.60.0 carries no histogram_comparison and renders no
    # table; when the baseline carries no per-op histograms the
    # notes name the reason instead of a table.
    histogram_comparison = best_worst.get("histogram_comparison")
    if histogram_comparison:
        rows = histogram_comparison.get("rows")
        if rows:
            lines += _histogram_comparison_table_lines(
                f"##### {name} — best/worst op histogram comparison",
                "prev", "now", rows)
        for note in histogram_comparison.get("notes") or []:
            lines.append(f"- {note}")
        if histogram_comparison.get("notes"):
            lines.append("")
    return lines


def _per_op_delta_table_lines(heading, per_op,
                              baseline_missing_note=None,
                              current_label="now", baseline_label="prev",
                              heading_level=4):
    """Per-op ops/sec and p99 delta table, or [].

    ``per_op`` is the per-op delta rows
    :func:`kvbench.compare._per_op_deltas` returns for a whole
    run, or :func:`kvbench.compare._sweep_step_per_op_deltas`
    returns for one sweep step — one row per op that ran, with
    the current and baseline ops/sec and p99 and the percentage
    change of each — so the main comparison and each sweep
    step render the same table from the same rows, and the JSON
    and Markdown views cannot disagree. A row whose baseline
    never ran the op shows n/a deltas. A row whose p99 rank
    lands in the overflow bucket carries no p99 to report, so
    its p99 reads n/a and its p99 delta is n/a too. When the
    rows carry per-op error counts — the whole-run rows do
    (``errors`` for the current side, ``baseline_errors`` for
    the baseline side, each None when that side carries none,
    e.g. a baseline written before 0.92.0), and the sweep-step
    rows do too since 0.95.0 (a step recorded before 0.95.0
    carries none, so its side reads n/a) — the table also
    shows an Errors column per side, after the p99 Δ, so a
    comparison shows whether the op that got slower also
    started failing; a side with no count reads n/a. The
    repeat view's per-run summaries carry per-op errors since
    0.96.0, so those tables show Errors columns too (a summary
    built before that reads n/a on its side). When every row's baseline ops/sec is None and
    ``baseline_missing_note``
    names why, the note renders under the table instead of
    leaving a bare n/a column. ``current_label`` /
    ``baseline_label`` name the two sides in the column headers
    ("now"/"prev" for the compare view, "fastest"/"slowest"
    for the repeat-run comparison, "last"/"first" for the
    trend view's first-to-last tables, "best"/"worst" for the
    best-worst view's tables — the defaults are only right for
    the compare view, so every other caller passes its own);
    ``heading_level`` is the
    Markdown heading level for the table title.
    """
    if not per_op:
        return []
    show_errors = any(
        row.get("errors") is not None
        or row.get("baseline_errors") is not None
        for row in per_op)
    header = (
        f"| Op | Ops/sec {current_label} | Ops/sec {baseline_label} | "
        f"Ops/sec Δ | p99 {current_label} (ms) | "
        f"p99 {baseline_label} (ms) | p99 Δ |")
    separator = "| --- | ---: | ---: | ---: | ---: | ---: | ---: |"
    if show_errors:
        header += (f" Errors {current_label} | "
                   f"Errors {baseline_label} |")
        separator += " ---: | ---: |"
    lines = [
        f"{'#' * heading_level} {heading}",
        "",
        header,
        separator,
    ]
    for row in per_op:
        ops_delta = row["ops_sec_delta_pct"]
        p99_delta = row["p99_delta_pct"]
        ops_delta_text = (f"{ops_delta:+.1f}%"
                          if ops_delta is not None else "n/a")
        p99_delta_text = (f"{p99_delta:+.1f}%"
                          if p99_delta is not None else "n/a")
        baseline_ops = (f"{row['baseline_ops_per_sec']:,.0f}"
                        if row["baseline_ops_per_sec"] is not None
                        else "n/a")
        baseline_p99 = (f"{row['baseline_p99_ms']:.3f}"
                        if row["baseline_p99_ms"] is not None
                        else "n/a")
        p99 = (f"{row['p99_ms']:.3f}"
               if row["p99_ms"] is not None else "n/a")
        line = (
            f"| {row['op']} | {row['ops_per_sec']:,.0f} | "
            f"{baseline_ops} | {ops_delta_text} | "
            f"{p99} | {baseline_p99} | "
            f"{p99_delta_text} |"
        )
        if show_errors:
            errors = row.get("errors")
            baseline_errors = row.get("baseline_errors")
            errors_text = (f"{errors:,}"
                           if errors is not None else "n/a")
            baseline_errors_text = (
                f"{baseline_errors:,}"
                if baseline_errors is not None else "n/a")
            line += f" {errors_text} | {baseline_errors_text} |"
        lines.append(line)
    lines.append("")
    if (baseline_missing_note is not None
            and all(row["baseline_ops_per_sec"] is None
                    for row in per_op)):
        lines.append(f"- {baseline_missing_note}")
        lines.append("")
    return lines


_SWEEP_COMPARISON_HEADINGS = {
    "keyspace": "Keyspace sweep",
    "clients": "Client-count sweep",
    "value_size": "Value-size sweep",
    "pipeline": "Pipeline sweep",
    "mix": "Read:write mix sweep",
}


def _sweep_step_label(kind, value):
    """The step's label in a sweep comparison table."""
    if kind == "keyspace":
        return f"{value:,} keys"
    if kind == "clients":
        return f"{value:,} clients"
    if kind == "value_size":
        return f"{value:,} bytes"
    if kind == "pipeline":
        return f"depth {value}"
    return str(value)


def _sweep_comparison_lines(name, sweeps):
    """Sweep-step comparison tables for one backend, or [].

    ``sweeps`` is the entry's ``sweeps`` dict from
    :func:`kvbench.compare.compare_results` — one ``{"rows",
    "notes"}`` per sweep kind this run swept — so the Markdown
    tables are rendered from the same dict the JSON report
    carries and the two views cannot disagree. One table per
    kind that has rows, with one row per step that ran, matched
    by step value, with the current and baseline ops/sec and p99
    and the percentage change of each, plus an Errors column
    per side with that side's total error count (the row's
    ``errors`` / ``baseline_errors``, each side's per-op counts
    summed — n/a when a side carries no usable counts, e.g. a
    step recorded before 0.95.0, and for a row built before
    0.106.0, which carries neither field), so a step that got
    faster than the baseline while failing more does not read
    as a pure win; a step the baseline never
    ran shows n/a deltas, and the notes name the steps that have
    no comparison on either side. Each step's table is followed
    by that step's per-op ops/sec and p99 delta table — one row
    per op that ran in the step, rendered from the row's own
    ``per_op`` list, the same one the JSON report carries, with
    the same shared helper as the main comparison's per-op
    table, so a step that slowed down also shows which op's
    throughput moved; a row built before 0.85.0 carries no
    ``per_op`` and renders no table, and a step with no usable
    per-op numbers carries None and renders none either. Each
    step's table is followed by that step's per-op histogram
    comparison table — each op's p50/p99 in the previous and
    current runs' steps, the p99 change, and the bucket drift,
    rendered from the row's own
    ``per_op_histogram_comparison`` dict, the same one the JSON
    report carries — so a step that slowed down also shows which
    op's latency shape moved; a step whose comparison has no
    rows renders its note instead. Each step's table is followed
    in turn by the two runs' per-op histogram blocks for that
    step — the current and baseline runs' shapes drawn with the
    same shared helper as the main comparison's per-op blocks,
    from the same dict's ``now_histograms_by_op`` and
    ``prev_histograms_by_op`` — so the shape move reads as bars
    as well as numbers; a step with only one side's histograms
    draws no blocks, and a comparison built before 0.77.0
    carries no histogram maps and draws none. Each step's
    table is followed in turn by the step's best/worst op
    picks — the op whose ops/sec rose most and the op whose
    p99 fell most within that step, and the other end of
    each, with each picked op's histograms from both runs
    and a per-op histogram comparison table for the picked
    ops — rendered from the row's own ``best_worst`` dict,
    the same one the JSON report carries, so a step that
    slowed down also names the op that moved most; a
    comparison built before 0.84.0 carries no ``best_worst``
    and renders no per-step section. A comparison built before
    0.75.0 carries no ``sweeps`` dict and renders no tables, and
    a row built before 0.76.0 carries no
    ``per_op_histogram_comparison`` and renders no per-step
    table.
    """
    if not sweeps:
        return []
    lines = []
    for kind in ("keyspace", "clients", "value_size", "pipeline",
                 "mix"):
        section = sweeps.get(kind)
        if not section:
            continue
        rows = section.get("rows") or []
        if rows:
            lines += [
                f"#### {name} — "
                f"{_SWEEP_COMPARISON_HEADINGS[kind]} vs previous run",
                "",
                "| Step | Ops/sec now | Ops/sec prev | Ops/sec Δ | "
                "p99 now (ms) | p99 prev (ms) | p99 Δ | "
                "Errors now | Errors prev |",
                "| --- | ---: | ---: | ---: | ---: | ---: | ---: | "
                "---: | ---: |",
            ]
            for row in rows:
                ops_delta = row["ops_sec_delta_pct"]
                p99_delta = row["p99_delta_pct"]
                ops_delta_text = (f"{ops_delta:+.1f}%"
                                  if ops_delta is not None else "n/a")
                p99_delta_text = (f"{p99_delta:+.1f}%"
                                  if p99_delta is not None else "n/a")
                baseline_ops = (
                    f"{row['baseline_ops_per_sec']:,.0f}"
                    if row["baseline_ops_per_sec"] is not None
                    else "n/a")
                baseline_p99 = (
                    f"{row['baseline_p99_ms']:.3f}"
                    if row["baseline_p99_ms"] is not None
                    else "n/a")
                lines.append(
                    f"| {_sweep_step_label(kind, row['step'])} | "
                    f"{row['ops_per_sec']:,.0f} | "
                    f"{baseline_ops} | {ops_delta_text} | "
                    f"{row['p99_ms']:.3f} | {baseline_p99} | "
                    f"{p99_delta_text} | "
                    f"{_fmt_error_count(row.get('errors'))} | "
                    f"{_fmt_error_count(row.get('baseline_errors'))} |"
                )
            lines.append("")
            for row in rows:
                # The step's per-op ops/sec and p99 deltas — one
                # row per op that ran in the step — rendered
                # from the row's own ``per_op`` list with the
                # same shared helper as the main comparison's
                # per-op table, so the two views cannot
                # disagree. A step the baseline never ran
                # carries its current numbers with n/a deltas
                # and a note naming it.
                step_label = (
                    f"{name} — {_SWEEP_COMPARISON_HEADINGS[kind]} "
                    f"{_sweep_step_label(kind, row['step'])}")
                lines += _per_op_delta_table_lines(
                    f"{step_label} — per-op p99 / ops-sec deltas",
                    row.get("per_op"),
                    baseline_missing_note=(
                        f"{step_label}: the baseline run never "
                        "ran this step, so the per-op deltas "
                        "are n/a."))
                step_comparison = row.get(
                    "per_op_histogram_comparison")
                if not step_comparison:
                    continue
                step_rows = step_comparison.get("rows")
                if step_rows:
                    lines += _histogram_comparison_table_lines(
                        f"#### {name} — "
                        f"{_SWEEP_COMPARISON_HEADINGS[kind]} "
                        f"{_sweep_step_label(kind, row['step'])} — "
                        "per-op histogram comparison — prev vs now",
                        "prev", "now", step_rows)
                for note in step_comparison.get("notes") or []:
                    lines.append(f"- {note}")
                if step_comparison.get("notes"):
                    lines.append("")
                # The two runs' per-op histogram blocks for this
                # step — the same shared helper as the main
                # comparison's per-op blocks, drawn from the
                # comparison dict's own ``now_histograms_by_op``
                # and ``prev_histograms_by_op``, so the shape
                # move reads as bars as well as numbers next to
                # the table. A step with only one side's
                # histograms draws no blocks: a step the baseline
                # never ran already has its block in the
                # single-run report's per-step section, and a
                # step with no histograms on either side has its
                # note above instead. A comparison built before
                # 0.77.0 carries no histogram maps and draws no
                # blocks.
                now_hists = step_comparison.get(
                    "now_histograms_by_op")
                prev_hists = step_comparison.get(
                    "prev_histograms_by_op")
                if now_hists and prev_hists:
                    step_heading = (
                        f"#### {name} — "
                        f"{_SWEEP_COMPARISON_HEADINGS[kind]} "
                        f"{_sweep_step_label(kind, row['step'])} — "
                        "per-op latency histogram")
                    lines += _per_op_histogram_block(
                        f"{step_heading} (now)", now_hists)
                    lines += _per_op_histogram_block(
                        f"{step_heading} (prev)", prev_hists)
                # The step's best/worst op picks — the op whose
                # ops/sec rose most and the op whose p99 fell
                # most within this step, and the other end of
                # each — rendered from the row's own
                # ``best_worst`` dict, the same one the JSON
                # report carries, so the two views cannot
                # disagree. A row built before 0.84.0 carries
                # no ``best_worst`` key and renders nothing,
                # and a step with no usable per-op numbers, or
                # one that ran in only one of the two runs,
                # carries None and renders nothing either — the
                # step's per-op histogram comparison above
                # already names the reason.
                lines += _best_worst_op_lines(
                    f"{name} — {_SWEEP_COMPARISON_HEADINGS[kind]} "
                    f"{_sweep_step_label(kind, row['step'])}",
                    row.get("best_worst"))
        for note in section.get("notes") or []:
            lines.append(f"- {note}")
        if section.get("notes"):
            lines.append("")
    return lines


def _comparison_lines(comparison):
    """Side-by-side comparison section, or [] when no comparison.

    One row per backend matched by name, with the current and
    baseline ops/sec and p99 and the percentage change of each,
    plus an Errors column per side with that side's total error
    count (the entry's ``errors`` / ``baseline_errors`` — n/a
    when a side carries no numeric count, e.g. a baseline
    recorded before error tracking, and for an entry built
    before 0.107.0, which may carry neither field), so a
    backend that got faster than the baseline while failing
    more does not read as a pure win, and a verdict per
    backend. The table is followed by a
    per-operation p99 / ops-sec delta table per compared backend
    — one row per op that ran — and a per-op histogram
    comparison table for every op that ran — each op's p50/p99
    in both runs, the p99 change, and the bucket drift, built
    from the same dicts the JSON report carries — and a
    best/worst op section per compared backend — the op whose
    ops/sec rose most and the op whose p99 fell most, and the
    other end of each, with a note when a comparison has a
    single op or identical runs,
    and each best/worst op's latency histogram from both runs,
    and a per-op histogram comparison table for the picked ops
    (each op's p50/p99 in both runs, the p99 change, and the
    bucket drift) — all built from the same dicts the JSON
    report carries, so the views cannot disagree — and then by
    a per-operation
    latency histogram per compared backend — the
    current run's and the baseline run's, drawn by the same
    shared helper as the single-run per-op histograms, so the
    comparison cannot disagree with them — and a note where the
    baseline run carries no per-op histograms to draw. Backends
    present in only one of the two runs are named rather than
    silently dropped, and a workload that differs from the
    baseline run's is flagged: the numbers still print, but the
    comparison is approximate. Each sweep step that ran in both
    runs also carries the same best/worst op picks for that
    step, so a step that slowed down also names the op that
    moved most.
    """
    if not comparison:
        return []
    lines = [
        "## Comparison with previous run",
        "",
        f"Baseline: `{comparison['file']}`",
    ]
    if comparison.get("baseline_generated"):
        lines.append(
            f"Baseline generated: {comparison['baseline_generated']}")
    if not comparison["workload_matches"]:
        lines.append(
            "Warning: the workload differs from the baseline run "
            f"({', '.join(comparison['workload_differences'])}), so "
            "this comparison is approximate — re-run with the same "
            "workload for an apples-to-apples comparison."
        )
    lines.append("")
    if comparison["entries"]:
        lines += [
            "| Backend | Ops/sec now | Ops/sec prev | Ops/sec Δ | "
            "p99 now (ms) | p99 prev (ms) | p99 Δ | "
            "Errors now | Errors prev | Verdict |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: | "
            "---: | ---: | --- |",
        ]
        for entry in comparison["entries"]:
            ops_delta = entry["ops_sec_delta_pct"]
            p99_delta = entry["p99_delta_pct"]
            ops_delta_text = (f"{ops_delta:+.1f}%"
                              if ops_delta is not None else "n/a")
            p99_delta_text = (f"{p99_delta:+.1f}%"
                              if p99_delta is not None else "n/a")
            lines.append(
                f"| {entry['name']} | "
                f"{entry['ops_per_sec']:,.0f} | "
                f"{entry['baseline_ops_per_sec']:,.0f} | "
                f"{ops_delta_text} | "
                f"{entry['p99_ms']:.3f} | "
                f"{entry['baseline_p99_ms']:.3f} | "
                f"{p99_delta_text} | "
                f"{_fmt_error_count(entry.get('errors'))} | "
                f"{_fmt_error_count(entry.get('baseline_errors'))} | "
                f"{entry['verdict']} |"
            )
        lines.append("")
        # Per-operation p99 / ops-sec deltas per compared backend:
        # one row per op that ran, with the current and baseline
        # ops/sec and p99 and the percentage change of each, so a
        # p99 move names the op that moved. A baseline that
        # carries no per-op stats — a history baseline from a
        # record before 0.22.0, or a report written before per-op
        # stats existed — still shows this run's numbers with
        # n/a deltas, and a note saying why the baseline's are
        # missing.
        for entry in comparison["entries"]:
            per_op = entry.get("per_op")
            if not per_op:
                continue
            if all(row["baseline_ops_per_sec"] is None
                   for row in per_op):
                if comparison.get("source") == "history":
                    reason = ("the history file carries no "
                              "per-operation stats")
                else:
                    reason = ("the baseline report carries no "
                              "per-operation stats")
                note = (f"{entry['name']}: {reason}, so the per-op "
                        "deltas are n/a.")
            else:
                note = None
            lines += _per_op_delta_table_lines(
                f"{entry['name']} — per-op p99 / ops-sec deltas",
                per_op, baseline_missing_note=note)
            # A per-op histogram comparison table for every op
            # that ran — not just the best/worst picks — rendered
            # from the entry's own ``per_op_histogram_comparison``
            # dict, the same one the JSON report carries, so the
            # two views cannot disagree. A comparison built
            # before 0.72.0 carries no such dict and renders no
            # table; when the baseline carries no per-op
            # histograms the notes name the reason instead.
            per_op_comparison = entry.get(
                "per_op_histogram_comparison")
            if per_op_comparison:
                rows = per_op_comparison.get("rows")
                if rows:
                    lines += _histogram_comparison_table_lines(
                        f"#### {entry['name']} — per-op histogram "
                        "comparison",
                        "prev", "now", rows)
                for note in per_op_comparison.get("notes") or []:
                    lines.append(f"- {note}")
                if per_op_comparison.get("notes"):
                    lines.append("")
            # Best/worst op vs the baseline: the op whose ops/sec
            # rose most and the op whose p99 fell most, and the
            # other end of each — rendered from the entry's own
            # ``best_worst`` dict, the same one the JSON report
            # carries, so the two views cannot disagree.
            lines += _best_worst_op_lines(
                entry["name"], entry.get("best_worst"))
            # Sweep-step comparison tables: one per sweep kind
            # this run swept, rendered from the entry's own
            # ``sweeps`` dict, the same one the JSON report
            # carries, so the two views cannot disagree.
            lines += _sweep_comparison_lines(
                entry["name"], entry.get("sweeps"))
        # Per-operation latency histograms per compared backend:
        # the current run's, and the baseline run's when it carries
        # them — a history baseline or a report written before
        # 0.32.0 carries none, so only the current run's render,
        # with a note saying why the baseline's are missing.
        for entry in comparison["entries"]:
            current = entry.get("histograms_by_op")
            baseline_hists = entry.get("baseline_histograms_by_op")
            lines += _per_op_histogram_block(
                f"#### {entry['name']} — per-op latency histogram "
                "(now)",
                current)
            if baseline_hists:
                lines += _per_op_histogram_block(
                    f"#### {entry['name']} — per-op latency histogram "
                    "(prev)",
                    baseline_hists)
            elif current:
                if comparison.get("source") == "history":
                    reason = ("the history file carries no per-op "
                              "histograms")
                else:
                    reason = ("the baseline report carries no "
                              "per-op histograms")
                lines.append(
                    f"- {entry['name']}: {reason}, so only the "
                    "current run's histograms are shown."
                )
                lines.append("")
    for name in comparison["unmatched_baseline"]:
        lines.append(
            f"- `{name}` is in the baseline run but not in this run, "
            "so it has no comparison."
        )
    for name in comparison["unmatched_current"]:
        lines.append(
            f"- `{name}` is in this run but not in the baseline run, "
            "so it has no comparison."
        )
    if comparison["unmatched_baseline"] or \
            comparison["unmatched_current"]:
        lines.append("")
    if comparison["threshold_pct"] is not None:
        if comparison["regressions"]:
            lines.append(
                f"Regression gate: {comparison['regressions']} backend(s) "
                "regressed beyond the "
                f"{comparison['threshold_pct']:g}% threshold — "
                "ops/sec down, or p99 up, by more than that."
            )
        else:
            lines.append(
                "Regression gate: no backend regressed beyond the "
                f"{comparison['threshold_pct']:g}% threshold."
            )
        lines.append("")
    return lines


def _slo_lines(slo):
    """SLO gate section, or [] when no gate was set.

    One row per backend with the measured p99, error rate and raw
    error total next to the thresholds that were set, plus a
    pass/fail verdict (the per-op table carries each op's total
    the same way; an entry built before the total was kept reads
    n/a, not a fabricated 0). A
    threshold that was not set shows as a dash — the gate only
    applies to the thresholds that were given.
    """
    if not slo:
        return []
    thresholds = []
    if slo["p99_threshold_ms"] is not None:
        thresholds.append(
            f"p99 at most {slo['p99_threshold_ms']:g} ms")
    if slo["error_rate_threshold_pct"] is not None:
        thresholds.append(
            "error rate at most "
            f"{slo['error_rate_threshold_pct']:g}%")
    if slo.get("per_op_thresholds"):
        for op, op_thresholds in slo["per_op_thresholds"].items():
            op_parts = []
            if op_thresholds["p99_ms"] is not None:
                op_parts.append(
                    f"p99 at most {op_thresholds['p99_ms']:g} ms")
            if op_thresholds["error_rate_pct"] is not None:
                op_parts.append(
                    "error rate at most "
                    f"{op_thresholds['error_rate_pct']:g}%")
            thresholds.append(f"{op}: " + "; ".join(op_parts))
    lines = [
        "## SLO gate",
        "",
        "Thresholds: " + "; ".join(thresholds) + ".",
        "",
    ]
    if slo.get("preset"):
        # Name the file the thresholds came from; CLI flags may have
        # overridden individual preset values, but the file is where
        # the run's budgets started.
        lines.append(
            f"Thresholds loaded from preset file `{slo['preset']}`; "
            "CLI flags override preset values."
        )
        lines.append("")
    lines += [
        "| Backend | p99 (ms) | p99 limit (ms) | Error rate | "
        "Error limit | Errors | Verdict |",
        "| --- | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    for entry in slo["entries"]:
        p99_limit = (
            f"{entry['p99_threshold_ms']:g}"
            if entry["p99_threshold_ms"] is not None else "—")
        err_limit = (
            f"{entry['error_rate_threshold_pct']:g}%"
            if entry["error_rate_threshold_pct"] is not None else "—")
        lines.append(
            f"| {entry['name']} | {entry['p99_ms']:.3f} | "
            f"{p99_limit} | {entry['error_rate_pct']:.2f}% | "
            f"{err_limit} | {_fmt_error_count(entry.get('errors'))} | "
            f"{entry['verdict']} |"
        )
    lines.append("")
    # Per-operation verdicts: one row per op that ran and was gated,
    # so a slow SET shows up even when the overall p99 is fine.
    per_op_rows = []
    for entry in slo["entries"]:
        for per_op in entry.get("per_op", []):
            p99_limit = (
                f"{per_op['p99_threshold_ms']:g}"
                if per_op["p99_threshold_ms"] is not None else "—")
            err_limit = (
                f"{per_op['error_rate_threshold_pct']:g}%"
                if per_op["error_rate_threshold_pct"] is not None
                else "—")
            per_op_rows.append(
                f"| {entry['name']} | {per_op['op']} | "
                f"{per_op['ops']} | {per_op['p99_ms']:.3f} | "
                f"{p99_limit} | {per_op['error_rate_pct']:.2f}% | "
                f"{err_limit} | "
                f"{_fmt_error_count(per_op.get('errors'))} | "
                f"{per_op['verdict']} |"
            )
    if per_op_rows:
        lines += [
            "| Backend | Op | Ops | p99 (ms) | p99 limit (ms) | "
            "Error rate | Error limit | Errors | Verdict |",
            "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
        ] + per_op_rows + [""]
    if slo["breaches"]:
        lines.append(
            f"SLO gate: FAILED — {slo['breaches']} backend(s) "
            "breached a threshold (exit code 4)."
        )
    else:
        lines.append(
            "SLO gate: passed — no backend breached a threshold."
        )
    lines.append("")
    return lines


def render_markdown(results, workload, command_line, comparison=None,
                    slo=None):
    """Render one or more BenchmarkResults as a Markdown report."""
    if workload.duration_s is not None:
        scope_line = (
            f"- Duration: {format_duration(workload.duration_s)} "
            "(fixed wall-clock run; total ops vary)"
        )
    else:
        scope_line = f"- Total ops: {workload.ops}"
    if workload.distribution == "zipfian":
        sampler = ZipfianSampler(workload.keys, workload.zipf_skew)
        distribution_line = (
            f"- Key distribution: zipfian (skew {workload.zipf_skew:g}; "
            f"the hottest 1% of keys take ~"
            f"{sampler.hot_share() * 100:.0f}% of ops)"
        )
    else:
        distribution_line = "- Key distribution: uniform"
    if workload.warmup_s > 0:
        warmup_line = (
            f"- Warmup: {format_duration(workload.warmup_s)} "
            "(same workload, before measurement; warmup ops and "
            "latencies are excluded from the results)"
        )
    else:
        warmup_line = None
    if workload.sweep_keyspace:
        sweep_line = (
            "- Keyspace sweep: "
            + ", ".join(f"{s:,}" for s in workload.sweep_keyspace)
            + " keys (the same workload re-run "
            + (f"{workload.repeat} times"
               if workload.repeat > 1 else "once")
            + " per size; per-size ops/sec and p99 are "
            + ("the medians over the runs and are "
               if workload.repeat > 1 else "")
            + "in the Keyspace sweep section below)"
        )
    else:
        sweep_line = None
    if workload.sweep_clients:
        client_sweep_line = (
            "- Client sweep: "
            + ", ".join(str(c) for c in workload.sweep_clients)
            + " clients (the same workload re-run "
            + (f"{workload.repeat} times"
               if workload.repeat > 1 else "once")
            + " per client count; per-count ops/sec and p99 are "
            + ("the medians over the runs and are "
               if workload.repeat > 1 else "")
            + "in the Client sweep section below)"
        )
    else:
        client_sweep_line = None
    if workload.sweep_value_size:
        value_sweep_line = (
            "- Value size sweep: "
            + ", ".join(f"{s:,}" for s in workload.sweep_value_size)
            + " bytes (the same workload re-run "
            + (f"{workload.repeat} times"
               if workload.repeat > 1 else "once")
            + " per value size; per-size ops/sec and p99 are "
            + ("the medians over the runs and are "
               if workload.repeat > 1 else "")
            + "in the Value size sweep section below)"
        )
    else:
        value_sweep_line = None
    if workload.sweep_pipeline:
        pipeline_sweep_line = (
            "- Pipeline sweep: "
            + ", ".join(str(d) for d in workload.sweep_pipeline)
            + " commands per round trip (the same workload re-run "
            + (f"{workload.repeat} times"
               if workload.repeat > 1 else "once")
            + " per pipeline depth; per-depth ops/sec and p99 are "
            + ("the medians over the runs and are "
               if workload.repeat > 1 else "")
            + "in the Pipeline sweep section below)"
        )
    else:
        pipeline_sweep_line = None
    if workload.sweep_mix:
        mix_sweep_line = (
            "- Mix sweep: "
            + ", ".join(f"{read}:{write}"
                        for read, write in workload.sweep_mix)
            + " read:write (the same workload re-run "
            + (f"{workload.repeat} times"
               if workload.repeat > 1 else "once")
            + " per read:write ratio; per-ratio ops/sec and p99 are "
            + ("the medians over the runs and are "
               if workload.repeat > 1 else "")
            + "in the Mix sweep section below)"
        )
    else:
        mix_sweep_line = None
    if workload.repeat > 1:
        repeat_line = (
            f"- Repeat: {workload.repeat} runs (the same workload "
            "run that many times; the reported ops/sec and p99 are "
            "the medians over the runs, per operation as well as "
            "overall, and the per-run values are in the Repeat runs "
            "section below)"
        )
    else:
        repeat_line = None
    if workload.auth:
        auth_line = (
            "- Authentication: enabled (the client sent AUTH on "
            "connect; the password is never recorded in this report)"
        )
    else:
        auth_line = None
    if workload.workload_file is not None:
        workload_file_line = (
            f"- Workload file: `{workload.workload_file}` (the "
            "values below are the resolved config — re-run with "
            "the same file to reproduce this workload)"
        )
    else:
        workload_file_line = None
    lines = [
        "# kvbench report",
        "",
        f"Generated: {datetime.now(timezone.utc).isoformat()}",
        f"Python: {sys.version.split()[0]} on {platform.system()} "
        f"{platform.machine()} ({platform.python_implementation()})",
        f"Command: `{command_line}`",
        "",
        "## Workload",
        "",
        scope_line,
        f"- Clients (threads): {workload.clients}",
        f"- Keyspace: {workload.keys} keys",
        f"- Key prefix: {workload.key_prefix}",
        distribution_line,
        f"- Value size: {workload.value_size} bytes",
        f"- Mix: SET {workload.set_weight} / GET {workload.get_weight} / "
        f"INCR {workload.incr_weight} / DEL {workload.del_weight}"
        + (f" ({workload.mix_label})" if workload.mix_label else ""),
        f"- Pipeline depth: {workload.pipeline} command(s) per round trip",
        f"- Socket timeout: {workload.timeout_s:g} s",
    ]
    if warmup_line is not None:
        lines.append(warmup_line)
    if sweep_line is not None:
        lines.append(sweep_line)
    if client_sweep_line is not None:
        lines.append(client_sweep_line)
    if value_sweep_line is not None:
        lines.append(value_sweep_line)
    if pipeline_sweep_line is not None:
        lines.append(pipeline_sweep_line)
    if mix_sweep_line is not None:
        lines.append(mix_sweep_line)
    if repeat_line is not None:
        lines.append(repeat_line)
    if workload_file_line is not None:
        lines.append(workload_file_line)
    if auth_line is not None:
        lines.append(auth_line)
    lines += [
        "",
        "## Results",
        "",
        "| Backend | Ops | Ops/sec | Mean (ms) | p50 (ms) | p95 (ms) | "
        "p99 (ms) | Errors |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for result in results:
        lines.append(_row(result))
    comparison_lines = _comparison_lines(comparison)
    if comparison_lines:
        lines += [""] + comparison_lines
    slo_lines = _slo_lines(slo)
    if slo_lines:
        lines += [""] + slo_lines
    sweep_lines = []
    for result in results:
        sweep_lines += _sweep_lines(result)
    if sweep_lines:
        lines += ["", "## Keyspace sweep", ""] + sweep_lines
    client_sweep_lines = []
    for result in results:
        client_sweep_lines += _client_sweep_lines(result)
    if client_sweep_lines:
        lines += ["", "## Client sweep", ""] + client_sweep_lines
    value_sweep_lines = []
    for result in results:
        value_sweep_lines += _value_size_sweep_lines(result)
    if value_sweep_lines:
        lines += ["", "## Value size sweep", ""] + value_sweep_lines
    pipeline_sweep_lines = []
    for result in results:
        pipeline_sweep_lines += _pipeline_sweep_lines(result)
    if pipeline_sweep_lines:
        lines += ["", "## Pipeline sweep", ""] + pipeline_sweep_lines
    mix_sweep_lines = []
    for result in results:
        mix_sweep_lines += _mix_sweep_lines(result)
    if mix_sweep_lines:
        lines += ["", "## Mix sweep", ""] + mix_sweep_lines
    repeat_lines = []
    for result in results:
        repeat_lines += _repeat_lines(result)
    if repeat_lines:
        lines += ["", "## Repeat runs", ""] + repeat_lines
    per_op_lines = []
    for result in results:
        per_op_lines += _per_op_lines(result)
    if per_op_lines:
        lines += ["", "## Per-operation stats", ""] + per_op_lines
    tail_lines = []
    for result in results:
        tail_lines += _tail_lines(result)
    if tail_lines:
        lines += ["", "## Tail-latency attribution", ""] + tail_lines
    hot_key_lines = []
    for result in results:
        hot_key_lines += _hot_key_lines(result, workload.hot_keys)
    if hot_key_lines:
        lines += ["", "## Per-key latency (hottest keys)", ""] + \
            hot_key_lines
    hist_lines = []
    for result in results:
        hist_lines += _histogram_lines(result)
    if hist_lines:
        lines += ["", "## Latency histograms", ""] + hist_lines
    per_op_hist_lines = []
    for result in results:
        per_op_hist_lines += _per_op_histogram_lines(result)
    if per_op_hist_lines:
        lines += ["", "## Per-operation latency histograms", ""] + \
            per_op_hist_lines
    ts_lines = []
    for result in results:
        ts_lines += _time_series_lines(result)
    if ts_lines:
        lines += ["", "## Latency over time", ""] + ts_lines
    lines += [
        "## Notes",
        "",
        "- Numbers are machine-dependent. Reproduce them with the command "
        "above on the same machine and server.",
        "- The `baseline (dict)` backend is an in-process Python dict: no "
        "network, no persistence, no expiry. It is an upper bound on what "
        "this workload can do on this machine, not a fair head-to-head "
        "with a real server.",
        "- Latencies are measured per operation around the client call, "
        "so they include network round-trip time for server backends.",
        "- The Latency over time section buckets ops by the second they "
        "completed; a second with 0 ops marks a stall. Its Errors "
        "column carries how many ops failed in that second (n/a for "
        "a result built before error times were kept), the same "
        "counts the JSON `time_series` buckets carry under `errors`; "
        "the per-op error columns after it split that count by "
        "operation (n/a for a result built before error times were "
        "kept by op), the same split the buckets carry under "
        "`errors_by_op`, and the per-client error columns after "
        "those split it by client (n/a for a result built before "
        "error times were kept by client), the same split the "
        "buckets carry under `errors_by_client`; the per-client "
        "ops columns after those split the Ops column by client "
        "(n/a for a result built before completion times were "
        "kept by client), the same split the buckets carry "
        "under `ops_by_client`, and the per-op ops columns "
        "after those split it by operation (n/a for a result "
        "built before completion times were kept by op), the "
        "same split the buckets carry under `ops_by_op`, and "
        "the per-op mean columns after those carry each op's "
        "mean latency that second (n/a for an op that "
        "completed nothing that second, and for a result "
        "built before per-op completion times were kept or "
        "whose per-op latencies do not line up with them), "
        "the same means the buckets carry under "
        "`mean_ms_by_op`, and the per-client mean columns "
        "after those carry each client's mean latency that "
        "second (n/a for a client that completed nothing "
        "that second, and for a result built before "
        "per-client completion times were kept or whose "
        "per-client latencies do not line up with them), "
        "the same means the buckets carry under "
        "`mean_ms_by_client`, and the per-op max columns "
        "after those carry each op's max latency that "
        "second (n/a for an op that completed nothing that "
        "second, and for a result built before per-op "
        "completion times were kept or whose per-op "
        "latencies do not line up with them), the same "
        "maxima the buckets carry under `max_ms_by_op` — "
        "the largest per-op max is the second's Max — and "
        "the per-client max columns after those carry each "
        "client's max latency that second (n/a for a client "
        "that completed nothing that second, and for a "
        "result built before per-client completion times "
        "were kept or whose per-client latencies do not "
        "line up with them), the same maxima the buckets "
        "carry under `max_ms_by_client` — the largest "
        "per-client max is likewise the second's Max — and "
        "the p99 column after those carries that second's "
        "overall nearest-rank p99 latency (0.000 in a second "
        "with no ops, like Mean/Max), the same value the "
        "buckets carry under `p99_ms`, so one outlier and a "
        "broadly slow second do not read the same, and the "
        "per-op p99 columns after that carry each op's "
        "nearest-rank p99 latency that second (n/a for an op "
        "that completed nothing that second, and for a result "
        "built before per-op completion times were kept or "
        "whose per-op latencies do not line up with them), "
        "the same p99s the buckets carry under "
        "`p99_ms_by_op`, so which op was broadly slow does "
        "not read as uniform slowness, and the per-client "
        "p99 columns after those carry each client's "
        "nearest-rank p99 latency that second (n/a for a "
        "client that completed nothing that second, and "
        "for a result built before per-client completion "
        "times were kept or whose per-client latencies do "
        "not line up with them), the same p99s the buckets "
        "carry under `p99_ms_by_client`, so which client "
        "was broadly slow does not read as uniform "
        "slowness either, and the p95 column after those "
        "carries that second's overall nearest-rank p95 "
        "latency (0.000 in a second with no ops, like "
        "Mean/Max/p99), the same value the buckets carry "
        "under `p95_ms`, so the shape between the mean "
        "and the p99 reads per second too, and the "
        "per-op p95 columns after that carry each op's "
        "nearest-rank p95 latency that second (n/a for an op "
        "that completed nothing that second, and for a result "
        "built before per-op completion times were kept or "
        "whose per-op latencies do not line up with them), "
        "the same p95s the buckets carry under "
        "`p95_ms_by_op`, so which op was broadly slow does "
        "not read as uniform slowness at the 95th "
        "percentile either, and the per-client p95 columns "
        "after those carry each client's nearest-rank p95 "
        "latency that second (n/a for a client that "
        "completed nothing that second, and for a result "
        "built before per-client completion times were "
        "kept or whose per-client latencies do not line "
        "up with them), the same p95s the buckets carry "
        "under `p95_ms_by_client`, so which client was "
        "broadly slow does not read as uniform "
        "slowness at the 95th percentile either, and the "
        "p50 column after those carries that second's "
        "overall nearest-rank p50 latency (0.000 in a "
        "second with no ops, like Mean/Max/p99/p95), the "
        "same value the buckets carry under `p50_ms`, so "
        "the typical op reads apart from the tail per "
        "second too, and the per-op p50 columns after "
        "that carry each op's nearest-rank p50 latency "
        "that second (n/a for an op that completed "
        "nothing that second, and for a result built "
        "before per-op completion times were kept or "
        "whose per-op latencies do not line up with "
        "them), the same p50s the buckets carry under "
        "`p50_ms_by_op`, so which op's typical latency "
        "moved does not read as uniform slowness, and the "
        "per-client p50 columns after those carry each "
        "client's nearest-rank p50 latency that second "
        "(n/a for a client that completed nothing that "
        "second, and for a result built before per-client "
        "completion times were kept or whose per-client "
        "latencies do not line up with them), the same "
        "p50s the buckets carry under `p50_ms_by_client`, "
        "so which client's typical latency moved does "
        "not read as uniform slowness either, and the "
        "min column after those carries that second's "
        "overall min latency (0.000 in a second with no "
        "ops, like Mean/Max/p99/p95/p50), the same value "
        "the buckets carry under `min_ms`, so the "
        "fastest op reads apart from the typical op and "
        "the tail per second too, and the per-op min "
        "columns after that carry each op's min latency "
        "that second (n/a for an op that completed "
        "nothing that second, and for a result built "
        "before per-op completion times were kept or "
        "whose per-op latencies do not line up with "
        "them), the same minima the buckets carry under "
        "`min_ms_by_op`, so which op's fastest latency "
        "moved does not read as uniform speed, and the "
        "per-client min columns after those carry each "
        "client's min latency that second (n/a for a "
        "client that completed nothing that second, and "
        "for a result built before per-client completion "
        "times were kept or whose per-client latencies do "
        "not line up with them), the same minima the "
        "buckets carry under `min_ms_by_client`, so which "
        "client's fastest latency moved does not read as "
        "uniform speed either, and the spread column after "
        "those carries that second's overall latency "
        "spread (max minus min, 0.000 in a second with no "
        "ops, like Mean/Max/p99/p95/p50/min), the same "
        "value the buckets carry under `spread_ms`, so a "
        "second whose floor and ceiling pulled apart "
        "reads apart from one that merely shifted, and "
        "the per-op spread columns after that carry each "
        "op's latency spread that second (n/a for an op "
        "that completed nothing that second, and for a "
        "result built before per-op completion times were "
        "kept or whose per-op latencies do not line up "
        "with them), the same spreads the buckets carry "
        "under `spread_ms_by_op`, so which op's floor and "
        "ceiling pulled apart does not read as uniform "
        "widening, and the per-client spread columns after "
        "those carry each client's latency spread that "
        "second (n/a for a client that completed nothing "
        "that second, and for a result built before "
        "per-client completion times were kept or whose "
        "per-client latencies do not line up with them), "
        "the same spreads the buckets carry under "
        "`spread_ms_by_client`, so which client's floor "
        "and ceiling pulled apart does not read as uniform "
        "widening either, and the stddev column after those "
        "carries that second's overall latency standard "
        "deviation (population standard deviation around "
        "that second's mean, 0.000 in a second with no "
        "ops, like Mean/Max/p99/p95/p50/min/spread; n/a "
        "for a bucket built before stddev was kept whose "
        "max differs from its min), the same value the "
        "buckets carry under `stddev_ms`, so a second "
        "whose samples scatter around the mean reads apart "
        "from one with a single outlier stretching the "
        "spread, and the per-op stddev columns after that "
        "carry each op's latency standard deviation that "
        "second (n/a for an op that completed nothing that "
        "second, and for a result built before per-op "
        "completion times were kept or whose per-op "
        "latencies do not line up with them), the same "
        "stddevs the buckets carry under "
        "`stddev_ms_by_op`, so which op's samples scatter "
        "does not read as uniform jitter, and the "
        "per-client stddev columns after those carry each "
        "client's latency standard deviation that second "
        "(n/a for a client that completed nothing that "
        "second, and for a result built before per-client "
        "completion times were kept or whose per-client "
        "latencies do not line up with them), the same "
        "stddevs the buckets carry under "
        "`stddev_ms_by_client`, so which client's samples "
        "scatter does not read as uniform jitter either, "
        "and the p90 column after those carries that "
        "second's overall nearest-rank p90 latency (0.000 "
        "in a second with no ops, like "
        "Mean/Max/p99/p95/p50/min/spread/stddev; n/a for a "
        "bucket built before p90 was kept whose max "
        "differs from its min), the same value the buckets "
        "carry under `p90_ms`, so the shape between the "
        "p50 and the p95 reads per second too, and the "
        "per-op p90 columns after that carry each op's "
        "nearest-rank p90 latency that second (n/a for an "
        "op that completed nothing that second, and for a "
        "result built before per-op completion times were "
        "kept or whose per-op latencies do not line up "
        "with them), the same p90s the buckets carry under "
        "`p90_ms_by_op`, so which op's shape between its "
        "p50 and its p95 moved does not read as uniform, "
        "and the per-client p90 columns after those carry "
        "each client's nearest-rank p90 latency that "
        "second (n/a for a client that completed nothing "
        "that second, and for a result built before "
        "per-client completion times were kept or whose "
        "per-client latencies do not line up with them), "
        "the same p90s the buckets carry under "
        "`p90_ms_by_client`, so which client's shape "
        "between its p50 and its p95 moved does not read "
        "as uniform either, and the p75 column "
        "after those carries that second's overall "
        "nearest-rank p75 latency (0.000 in a second with "
        "no ops, like "
        "Mean/Max/p99/p95/p50/min/spread/stddev/p90; n/a "
        "for a bucket built before p75 was kept whose max "
        "differs from its min), the same value the buckets "
        "carry under `p75_ms`, so the shape between the "
        "p50 and the p90 reads per second too, and the "
        "per-op p75 columns after that carry each op's "
        "nearest-rank p75 latency that second (n/a for an "
        "op that completed nothing that second, and for a "
        "result built before per-op completion times were "
        "kept or whose per-op latencies do not line up "
        "with them), the same p75s the buckets carry under "
        "`p75_ms_by_op`, so which op's shape between its "
        "p50 and its p90 moved does not read as uniform, "
        "and the per-client p75 columns after those carry "
        "each client's nearest-rank p75 latency that "
        "second (n/a for a client that completed nothing "
        "that second, and for a result built before "
        "per-client completion times were kept or whose "
        "per-client latencies do not line up with them), "
        "the same p75s the buckets carry under "
        "`p75_ms_by_client`, so which client's shape "
        "between its p50 and its p90 moved does not read "
        "as uniform either, and the p25 column "
        "after those carries that second's overall "
        "nearest-rank p25 latency (0.000 in a second with "
        "no ops, like "
        "Mean/Max/p99/p95/p50/min/spread/stddev/p90/p75; "
        "n/a for a bucket built before p25 was kept "
        "whose max differs from its min), the same value "
        "the buckets carry under `p25_ms`, so the shape "
        "between the min and the p50 reads per second "
        "too, and the per-op p25 columns after that carry "
        "each op's nearest-rank p25 latency that second "
        "(n/a for an op that completed nothing that "
        "second, and for a result built before per-op "
        "completion times were kept or whose per-op "
        "latencies do not line up with them), the same "
        "p25s the buckets carry under `p25_ms_by_op`, so "
        "which op's shape between its min and its p50 "
        "moved does not read as uniform, and the "
        "per-client p25 columns after those carry each "
        "client's nearest-rank p25 latency that second "
        "(n/a for a client that completed nothing that "
        "second, and for a result built before per-client "
        "completion times were kept or whose per-client "
        "latencies do not line up with them), the same "
        "p25s the buckets carry under `p25_ms_by_client`, "
        "so which client's shape between its min and its "
        "p50 moved does not read as uniform either, and "
        "the p10 column after those carries that "
        "second's overall nearest-rank p10 latency (0.000 "
        "in a second with no ops, like "
        "Mean/Max/p99/p95/p50/min/spread/stddev/p90/p75/p25; "
        "n/a for a bucket built before p10 was kept whose "
        "max differs from its min), the same value the "
        "buckets carry under `p10_ms`, so the shape "
        "between the min and the p25 reads per second "
        "too, and the per-op p10 columns after that carry "
        "each op's nearest-rank p10 latency that second "
        "(n/a for an op that completed nothing that "
        "second, and for a result built before per-op "
        "completion times were kept or whose per-op "
        "latencies do not line up with them), the same "
        "p10s the buckets carry under `p10_ms_by_op`, so "
        "which op's shape between its min and its p25 "
        "moved does not read as uniform, and the "
        "per-client p10 columns after those carry each "
        "client's nearest-rank p10 latency that second "
        "(n/a for a client that completed nothing that "
        "second, and for a result built before per-client "
        "completion times were kept or whose per-client "
        "latencies do not line up with them), the same "
        "p10s the buckets carry under `p10_ms_by_client`, "
        "so which client's shape between its min and its "
        "p25 moved does not read as uniform either, and "
        "the p5 column after those carries that "
        "second's overall nearest-rank p5 latency (0.000 "
        "in a second with no ops, like "
        "Mean/Max/p99/p95/p50/min/spread/stddev/p90/p75/p25/p10; "
        "n/a for a bucket built before p5 was kept whose "
        "max differs from its min), the same value the "
        "buckets carry under `p5_ms`, so the shape "
        "between the min and the p10 reads per second "
        "too, and the per-op p5 columns after that carry "
        "each op's nearest-rank p5 latency that second "
        "(n/a for an op that completed nothing that "
        "second, and for a result built before per-op "
        "completion times were kept or whose per-op "
        "latencies do not line up with them), the same "
        "p5s the buckets carry under `p5_ms_by_op`, so "
        "which op's shape between its min and its p10 "
        "moved does not read as uniform, and the "
        "per-client p5 columns after those carry each "
        "client's nearest-rank p5 latency that second "
        "(n/a for a client that completed nothing that "
        "second, and for a result built before per-client "
        "completion times were kept or whose per-client "
        "latencies do not line up with them), the same "
        "p5s the buckets carry under `p5_ms_by_client`, "
        "so which client's shape between its min and its "
        "p10 moved does not read as uniform either, and "
        "the p1 column after those carries that "
        "second's overall nearest-rank p1 latency (0.000 "
        "in a second with no ops, like "
        "Mean/Max/p99/p95/p50/min/spread/stddev/p90/p75/p25/p10/p5; "
        "n/a for a bucket built before p1 was kept whose "
        "max differs from its min), the same value the "
        "buckets carry under `p1_ms`, so the shape "
        "between the min and the p5 reads per second "
        "too, and the per-op p1 columns after that carry "
        "each op's nearest-rank p1 latency that second "
        "(n/a for an op that completed nothing that "
        "second, and for a result built before per-op "
        "completion times were kept or whose per-op "
        "latencies do not line up with them), the same "
        "p1s the buckets carry under `p1_ms_by_op`, so "
        "which op's shape between its min and its p5 "
        "moved does not read as uniform, and the "
        "per-client p1 columns after those carry each "
        "client's nearest-rank p1 latency that second "
        "(n/a for a client that completed nothing that "
        "second, and for a result built before per-client "
        "completion times were kept or whose per-client "
        "latencies do not line up with them), the same "
        "p1s the buckets carry under `p1_ms_by_client`, "
        "so which client's shape between its min and its "
        "p5 moved does not read as uniform either, and "
        "the p99.9 column after those carries that "
        "second's overall nearest-rank p99.9 latency "
        "(0.000 in a second with no ops, like "
        "Mean/Max/p99/p95/p50/min/spread/stddev/p90/p75/p25/p10/p5/p1; "
        "n/a for a bucket built before p99.9 was kept "
        "whose max differs from its min), the same value "
        "the buckets carry under `p99_9_ms`, so the shape "
        "between the p99 and the max reads per second "
        "too, and the per-op p99.9 columns after that carry "
        "each op's nearest-rank p99.9 latency that second "
        "(n/a for an op that completed nothing that "
        "second, and for a result built before per-op "
        "completion times were kept or whose per-op "
        "latencies do not line up with them), the same "
        "p99.9s the buckets carry under `p99_9_ms_by_op`, "
        "so which op's shape between its p99 and its max "
        "moved does not read as uniform, and the "
        "per-client p99.9 columns after those carry each "
        "client's nearest-rank p99.9 latency that second "
        "(n/a for a client that completed nothing that "
        "second, and for a result built before per-client "
        "completion times were kept or whose per-client "
        "latencies do not line up with them), the same "
        "p99.9s the buckets carry under "
        "`p99_9_ms_by_client`, so which client's shape "
        "between its p99 and its max moved does not read "
        "as uniform either, and the p99.99 column after "
        "those carries that second's overall nearest-rank "
        "p99.99 latency (0.000 in a second with no ops, "
        "like "
        "Mean/Max/p99/p95/p50/min/spread/stddev/p90/p75/p25/p10/p5/p1/p99.9; "
        "n/a for a bucket built before p99.99 was kept "
        "whose max differs from its min), the same value "
        "the buckets carry under `p99_99_ms`, so the shape "
        "between the p99.9 and the max reads per second "
        "too, and the per-op p99.99 columns after that carry "
        "each op's nearest-rank p99.99 latency that second "
        "(n/a for an op that completed nothing that "
        "second, and for a result built before per-op "
        "completion times were kept or whose per-op "
        "latencies do not line up with them), the same "
        "p99.99s the buckets carry under `p99_99_ms_by_op`, "
        "so which op's shape between its p99.9 and its max "
        "moved does not read as uniform, and the "
        "per-client p99.99 columns after those carry each "
        "client's nearest-rank p99.99 latency that second "
        "(n/a for a client that completed nothing that "
        "second, and for a result built before per-client "
        "completion times were kept or whose per-client "
        "latencies do not line up with them), the same "
        "p99.99s the buckets carry under "
        "`p99_99_ms_by_client`, so which client's shape "
        "between its p99.9 and its max moved does not read "
        "as uniform either, and the p99.999 column after "
        "those carries that second's overall nearest-rank "
        "p99.999 latency (0.000 in a second with no ops, "
        "like "
        "Mean/Max/p99/p95/p50/min/spread/stddev/p90/p75/p25/p10/p5/p1/p99.9/p99.99; "
        "n/a for a bucket built before p99.999 was kept "
        "whose max differs from its min), the same value "
        "the buckets carry under `p99_999_ms`, so the shape "
        "between the p99.99 and the max reads per second "
        "too, and the per-op p99.999 columns after that carry "
        "each op's nearest-rank p99.999 latency that second "
        "(n/a for an op that completed nothing that "
        "second, and for a result built before per-op "
        "completion times were kept or whose per-op "
        "latencies do not line up with them), the same "
        "p99.999s the buckets carry under `p99_999_ms_by_op`, "
        "so which op's shape between its p99.99 and its max "
        "moved does not read as uniform, and the "
        "per-client p99.999 columns after those carry each "
        "client's nearest-rank p99.999 latency that second "
        "(n/a for a client that completed nothing that "
        "second, and for a result built before per-client "
        "completion times were kept or whose per-client "
        "latencies do not line up with them), the same "
        "p99.999s the buckets carry under "
        "`p99_999_ms_by_client`, so which client's shape "
        "between its p99.99 and its max moved does not read "
        "as uniform either, and the IQR column after those "
        "carries that second's overall interquartile range "
        "(p75 minus p25; 0.000 in a second with no ops, "
        "like "
        "Mean/Max/p99/p95/p50/min/spread/stddev/p90/p75/p25/p10/p5/p1/p99.9/p99.99/p99.999; "
        "n/a for a bucket built before p75/p25 were kept "
        "whose max differs from its min), the same value "
        "the buckets carry under `iqr_ms`, so the middle "
        "half's width reads per second apart from the full "
        "spread, and the per-op IQR columns after that "
        "carry each op's interquartile range that second "
        "(its p75 minus its p25; n/a for an op that "
        "completed nothing that second, and for a result "
        "built before per-op completion times were kept "
        "or whose per-op latencies do not line up with "
        "them), the same IQRs the buckets carry under "
        "`iqr_ms_by_op`, so which op's middle half "
        "widened does not read as uniform, and the "
        "per-client IQR columns after those carry each "
        "client's interquartile range that second (its "
        "p75 minus its p25; n/a for a client that "
        "completed nothing that second, and for a result "
        "built before per-client completion times were "
        "kept or whose per-client latencies do not line "
        "up with them), the same IQRs the buckets carry "
        "under `iqr_ms_by_client`, so which client's "
        "middle half widened does not read as uniform "
        "either, and the MAD column after those carries "
        "that second's overall median absolute deviation "
        "(the median of |latency - p50|; 0.000 in a "
        "second with no ops, like "
        "Mean/Max/p99/p95/p50/min/spread/stddev/p90/p75/p25/p10/p5/p1/p99.9/p99.99/p99.999/IQR; "
        "n/a for a bucket built before mad was kept "
        "whose max differs from its min), the same value "
        "the buckets carry under `mad_ms`, so a robust "
        "spread around the typical op reads per second "
        "apart from the stddev, and the per-op MAD "
        "columns after that carry each op's median "
        "absolute deviation that second (the median of "
        "|latency - its p50|; n/a for an op that "
        "completed nothing that second, and for a result "
        "built before per-op completion times were kept "
        "or whose per-op latencies do not line up with "
        "them), the same MADs the buckets carry under "
        "`mad_ms_by_op`, so which op's robust spread "
        "widened does not read as uniform, and the "
        "per-client MAD columns after those carry each "
        "client's median absolute deviation that second "
        "(the median of |latency - its p50|; n/a for a "
        "client that completed nothing that second, and "
        "for a result built before per-client completion "
        "times were kept or whose per-client latencies do "
        "not line up with them), the same MADs the buckets "
        "carry under `mad_ms_by_client`, so which client's "
        "robust spread widened does not read as uniform "
        "either, and the geomean column after those "
        "carries that second's overall geometric mean "
        "latency (exp of the mean of the log latencies; "
        "0.000 in a second with no ops, like "
        "Mean/Max/p99/p95/p50/min/spread/stddev/p90/p75/p25/p10/p5/p1/p99.9/p99.99/p99.999/IQR/MAD; "
        "n/a for a bucket built before geomean was kept "
        "whose max differs from its min), the same value "
        "the buckets carry under `geomean_ms`, so a "
        "multiplicative centre reads per second apart "
        "from the arithmetic mean, and the per-op geomean "
        "columns after that carry each op's geometric "
        "mean latency that second (exp of the mean of "
        "its log latencies; n/a for an op that "
        "completed nothing that second, and for a result "
        "built before per-op completion times were kept "
        "or whose per-op latencies do not line up with "
        "them), the same geomeans the buckets carry under "
        "`geomean_ms_by_op`, so which op's multiplicative "
        "centre moved does not read as uniform, and the "
        "per-client geomean columns after those carry each "
        "client's geometric mean latency that second (exp "
        "of the mean of its log latencies; n/a for a "
        "client that completed nothing that second, and "
        "for a result built before per-client completion "
        "times were kept or whose per-client latencies do "
        "not line up with them), the same geomeans the "
        "buckets carry under `geomean_ms_by_client`, so "
        "which client's multiplicative centre moved does "
        "not read as uniform either, and the harmonic "
        "column after those carries that second's overall "
        "harmonic mean latency (the reciprocal of the "
        "mean of the reciprocal latencies; 0.000 in a "
        "second with no ops or with a zero sample, like "
        "Mean/Max/p99/p95/p50/min/spread/stddev/p90/p75/p25/p10/p5/p1/p99.9/p99.99/p99.999/IQR/MAD/geomean; "
        "n/a for a bucket built before harmonic was kept "
        "whose max differs from its min), the same value "
        "the buckets carry under `harmonic_ms`, so a "
        "centre weighted toward the fastest ops reads per "
        "second apart from the arithmetic and geometric "
        "means, and the per-op harmonic columns after that "
        "carry each op's harmonic mean latency that second "
        "(the reciprocal of the mean of its reciprocal "
        "latencies; n/a for an op that completed nothing "
        "that second, and for a result built before per-op "
        "completion times were kept or whose per-op "
        "latencies do not line up with them), the same "
        "harmonic means the buckets carry under "
        "`harmonic_ms_by_op`, so which op's "
        "fastest-weighted centre moved does not read as "
        "uniform, and the per-client harmonic columns "
        "after those carry each client's harmonic mean "
        "latency that second (the reciprocal of the mean "
        "of its reciprocal latencies; n/a for a client "
        "that completed nothing that second, and for a "
        "result built before per-client completion times "
        "were kept or whose per-client latencies do not "
        "line up with them), the same harmonic means the "
        "buckets carry under `harmonic_ms_by_client`, so "
        "which client's fastest-weighted centre moved "
        "does not read as uniform either, and the rms "
        "column "
        "after those carries that second's overall root "
        "mean square latency (the square root of the mean "
        "of the squared latencies; 0.000 in a second with "
        "no ops, like "
        "Mean/Max/p99/p95/p50/min/spread/stddev/p90/p75/p25/p10/p5/p1/p99.9/p99.99/p99.999/IQR/MAD/geomean/harmonic; "
        "n/a for a bucket built before rms was kept whose "
        "max differs from its min), the same value the "
        "buckets carry under `rms_ms`, so a centre "
        "weighted toward the slowest ops reads per second "
        "apart from the arithmetic, geometric and harmonic "
        "means, and the per-op rms columns after that "
        "carry each op's root mean square latency that "
        "second (the square root of the mean of its "
        "squared latencies; n/a for an op that completed "
        "nothing that second, and for a result built "
        "before per-op completion times were kept or whose "
        "per-op latencies do not line up with them), the "
        "same root mean squares the buckets carry under "
        "`rms_ms_by_op`, so which op's slowest-weighted "
        "centre moved does not read as uniform, and the "
        "per-client rms columns after those carry each "
        "client's root mean square latency that second "
        "(the square root of the mean of its squared "
        "latencies; n/a for a client that completed "
        "nothing that second, and for a result built "
        "before per-client completion times were kept or "
        "whose per-client latencies do not line up with "
        "them), the same root mean squares the buckets "
        "carry under `rms_ms_by_client`, so which "
        "client's slowest-weighted centre moved does not "
        "read as uniform either, and the trimean column "
        "after those carries that second's overall "
        "trimean latency ((p25 + 2*p50 + p75) / 4 over "
        "the nearest-rank quartiles; 0.000 in a second "
        "with no ops, like "
        "Mean/Max/p99/p95/p50/min/spread/stddev/p90/p75/p25/p10/p5/p1/p99.9/p99.99/p99.999/IQR/MAD/geomean/harmonic/rms; "
        "n/a for a bucket built before trimean was kept "
        "whose quartiles cannot be derived), the same "
        "value the buckets carry under `trimean_ms`, so "
        "a robust centre between the median and the "
        "quartiles reads per second apart from the "
        "arithmetic mean, which a single outlier "
        "inflates, and the per-op trimean columns after "
        "that carry each op's trimean latency that second "
        "((p25 + 2*p50 + p75) / 4 over its nearest-rank "
        "quartiles; n/a for an op that completed nothing "
        "that second, and for a result built before per-op "
        "completion times were kept or whose per-op "
        "latencies do not line up with them), the same "
        "trimeans the buckets carry under "
        "`trimean_ms_by_op`, so which op's robust centre "
        "moved does not read as uniform, and the "
        "per-client trimean columns after those carry "
        "each client's trimean latency that second "
        "((p25 + 2*p50 + p75) / 4 over its nearest-rank "
        "quartiles; n/a for a client that completed "
        "nothing that second, and for a result built "
        "before per-client completion times were kept or "
        "whose per-client latencies do not line up with "
        "them), the same trimeans the buckets carry under "
        "`trimean_ms_by_client`, so which client's "
        "robust centre moved does not read as uniform "
        "either, and the midhinge column after those "
        "carries that second's overall midhinge "
        "latency ((p25 + p75) / 2 over the "
        "nearest-rank quartiles; 0.000 in a second "
        "with no ops, like "
        "Mean/Max/p99/p95/p50/min/spread/stddev/p90/p75/p25/p10/p5/p1/p99.9/p99.99/p99.999/IQR/MAD/geomean/harmonic/rms/trimean; "
        "n/a for a bucket built before midhinge was "
        "kept whose quartiles cannot be derived), "
        "the same value the buckets carry under "
        "`midhinge_ms`, so a robust centre between "
        "the quartiles reads per second apart from "
        "the trimean and the arithmetic mean, and the "
        "per-op midhinge columns after that carry each "
        "op's midhinge latency that second "
        "((p25 + p75) / 2 over its nearest-rank "
        "quartiles; n/a for an op that completed nothing "
        "that second, and for a result built before per-op "
        "completion times were kept or whose per-op "
        "latencies do not line up with them), the same "
        "midhinges the buckets carry under "
        "`midhinge_ms_by_op`, so which op's robust centre "
        "moved does not read as uniform, and the "
        "per-client midhinge columns after those carry "
        "each client's midhinge latency that second "
        "((p25 + p75) / 2 over its nearest-rank "
        "quartiles; n/a for a client that completed "
        "nothing that second, and for a result built "
        "before per-client completion times were kept or "
        "whose per-client latencies do not line up with "
        "them), the same midhinges the buckets carry "
        "under `midhinge_ms_by_client`, so which "
        "client's robust centre moved does not read as "
        "uniform either, and the midrange column after "
        "those carries that second's overall midrange "
        "latency ((min + max) / 2 over that second's "
        "samples; 0.000 in a second with no ops, like "
        "Mean/Max/p99/p95/p50/min/spread/stddev/p90/p75/p25/p10/p5/p1/p99.9/p99.99/p99.999/IQR/MAD/geomean/harmonic/rms/trimean/midhinge; "
        "n/a for a bucket built before midrange was "
        "kept whose min/max cannot be derived), "
        "the same value the buckets carry under "
        "`midrange_ms`, so the centre of that second's "
        "extremes reads per second apart from the "
        "midhinge and the arithmetic mean, and the "
        "per-op midrange columns after that carry each "
        "op's midrange latency that second "
        "((min + max) / 2 over its samples; n/a for an "
        "op that completed nothing that second, and for "
        "a result built before per-op completion times "
        "were kept or whose per-op latencies do not line "
        "up with them), the same midranges the buckets "
        "carry under `midrange_ms_by_op`, so which op's "
        "extremes centred where does not read as "
        "uniform, and the per-client midrange columns "
        "after those carry each client's midrange "
        "latency that second ((min + max) / 2 over its "
        "samples; n/a for a client that completed "
        "nothing that second, and for a result built "
        "before per-client completion times were kept or "
        "whose per-client latencies do not line up with "
        "them), the same midranges the buckets carry "
        "under `midrange_ms_by_client`, so which "
        "client's extremes centred where does not read "
        "as uniform either.",
        "- The Per-operation stats section splits ops/sec and latency "
        "percentiles by operation (SET, GET, INCR, DEL), so a read-heavy "
        "mix shows whether reads or writes dominate the tail.",
        "- The Per-operation latency histograms section draws the same "
        "log-spaced buckets per operation, so a slow op type's latency "
        "shape shows separately from the overall distribution instead "
        "of being swamped by the fast ops. The JSON report carries the "
        "same buckets per result under `histograms_by_op`.",
        "- The Tail-latency attribution section names the factor the "
        "slowest ops come from: one operation type, one client, hot "
        "or cold keys, or a single slow second. Slow ops are the ops "
        "at or above the overall p99 latency; a factor only counts "
        "as dominant when slow ops land on it far more often than "
        "its share of all ops would predict. The JSON report carries "
        "the same breakdown per result under `tail`.",
    ]
    if workload.hot_keys > 0 and hot_key_lines:
        lines.append(
            "- The Per-key latency section shows count, mean, p50, p95 "
            "and p99 for the hottest keys by access count (top "
            f"{workload.hot_keys} by default, --hot-keys to change it): "
            "under a zipfian distribution these are the keys the skew "
            "concentrates on, so a hot key slower than the overall p99 "
            "points at contention on that key rather than the server as "
            "a whole. Counters report under their own key "
            "(`kvbench:counter:<rank>`)."
        )
    if workload.duration_s is not None:
        lines.append(
            "- In duration mode the run stops after the requested "
            "wall-clock time, so the total op count varies from run to "
            "run; ops/sec is total ops divided by the actual elapsed time."
        )
    if workload.pipeline > 1:
        lines.append(
            "- With a pipeline depth above 1, latencies are the batch "
            "round-trip time divided by the batch size: amortized per-op "
            "cost, not the latency of any single reply."
        )
    if workload.distribution == "zipfian":
        for result in results:
            lines.append(
                f"- Hot-set hit rate on {result.name}: "
                f"{result.hot_hit_rate * 100:.1f}% of ops hit the "
                "hottest 1% of keys."
            )
    if workload.warmup_s > 0:
        lines.append(
            "- Before measurement each backend ran the same workload "
            f"for {format_duration(workload.warmup_s)} as a warmup, so "
            "caches and connections were warm; warmup ops and their "
            "latencies are excluded from the results, and the elapsed "
            "time covers the measured phase only."
        )
        for result in results:
            lines.append(
                f"- Warmup ops on {result.name}: {result.warmup_ops} "
                "(excluded from results)."
            )
    if workload.sweep_keyspace:
        lines.append(
            "- The Keyspace sweep section re-runs the same workload "
            "once per keyspace size, so ops/sec and p99 per size show "
            "how keyspace size affects throughput; the main results "
            "table above uses the base keyspace size. Each swept size "
            "also gets its own per-operation latency histograms, so a "
            "size where one op type slows down names the op. The JSON "
            "report carries the same buckets per sweep step under "
            "`keyspace_sweep[].histograms_by_op`."
        )
    if workload.sweep_clients:
        lines.append(
            "- The Client sweep section re-runs the same workload "
            "once per client count, so ops/sec and p99 per count show "
            "how concurrency affects throughput — where adding "
            "clients stops helping and the server saturates; the main "
            "results table above uses the base client count. Each "
            "swept count also gets its own per-operation latency "
            "histograms, so a count where one op type slows down "
            "names the op. The JSON report carries the same buckets "
            "per sweep step under `client_sweep[].histograms_by_op`."
        )
    if workload.sweep_value_size:
        lines.append(
            "- The Value size sweep section re-runs the same workload "
            "once per value size, so ops/sec and p99 per size show "
            "how value size affects throughput; the main results "
            "table above uses the base value size. Each swept size "
            "also gets its own per-operation latency histograms, so a "
            "size where one op type slows down names the op. The JSON "
            "report carries the same buckets per sweep step under "
            "`value_size_sweep[].histograms_by_op`."
        )
    if workload.sweep_pipeline:
        lines.append(
            "- The Pipeline sweep section re-runs the same workload "
            "once per pipeline depth, so ops/sec and p99 per depth "
            "show how pipelining affects throughput — where batching "
            "more commands per round trip stops helping; the main "
            "results table above uses the base pipeline depth. Each "
            "swept depth also gets its own per-operation latency "
            "histograms, so a depth where one op type slows down "
            "names the op. The JSON report carries the same buckets "
            "per sweep step under `pipeline_sweep[].histograms_by_op`."
        )
    if workload.sweep_mix:
        lines.append(
            "- The Mix sweep section re-runs the same workload once "
            "per read:write ratio, so ops/sec and p99 per ratio show "
            "how the read:write mix affects throughput — where a "
            "store's writes start costing more than its reads; the "
            "main results table above uses the base mix. Each swept "
            "ratio also gets its own per-operation latency "
            "histograms, so a ratio where one op type slows down "
            "names the op. The JSON report carries the same buckets "
            "per sweep step under `mix_sweep[].histograms_by_op`."
        )
    if workload.repeat > 1:
        lines.append(
            "- With --repeat the workload ran "
            f"{workload.repeat} times and the reported ops/sec and "
            "p99 are the medians over the runs, per operation as "
            "well as overall; the mean, p50, p95, histogram, tail "
            "attribution and per-second series come from the run "
            "whose ops/sec is the median, and the Repeat runs "
            "section lists every run's ops/sec and p99, followed by "
            "a spread summary (min, median, max, spread and spread "
            "as a percentage of the median, overall and per "
            "operation) and each run's own per-operation latency "
            "histograms, so a run where one op type slows down "
            "names the op. The JSON report carries the same "
            "per-run values under `results[].repeat.runs`, with "
            "each run's buckets under `histograms_by_op` and the "
            "spread summary under `results[].repeat.spread`."
        )
    if comparison is not None:
        baseline_desc = (
            "a run recorded in the history file"
            if comparison.get("source") == "history"
            else "an earlier JSON report")
        lines.append(
            "- The Comparison with previous run section compares "
            f"this run against {baseline_desc} "
            f"(`{comparison['file']}`): ops/sec and p99 side by "
            "side per backend, with the percentage change and a "
            "verdict. Backends are matched by name; a backend in "
            "only one of the two runs has no comparison. Each "
            "compared backend also carries a per-operation p99 / "
            "ops-sec delta table — one row per op that ran, with "
            "the current and baseline ops/sec and p99 and the "
            "percentage change of each — under "
            "`comparison.entries[].per_op` in JSON, so a p99 move "
            "names the op that moved. Each compared backend also "
            "carries its per-operation "
            "latency histograms — the current run's, and the "
            "baseline run's when the baseline report carries them "
            "(JSON reports since 0.32.0 do; a history baseline "
            "carries none) — under "
            "`comparison.entries[].histograms_by_op` and "
            "`baseline_histograms_by_op` in JSON, and as blocks "
            "under the comparison table in Markdown, so a p99 move "
            "names the op whose latency shape moved."
        )
        if not comparison["workload_matches"]:
            lines.append(
                "- The baseline run used a different workload "
                f"({', '.join(comparison['workload_differences'])}), "
                "so the comparison is approximate."
            )
        if comparison["threshold_pct"] is not None:
            lines.append(
                "- The regression gate treats a backend as "
                "regressed when its ops/sec fell by more than "
                f"{comparison['threshold_pct']:g}%, or its p99 rose "
                f"by more than {comparison['threshold_pct']:g}%, "
                "versus the baseline run."
            )
    if slo is not None:
        # Name only the thresholds that were set: the gate applies
        # to whichever of the two was given, or both, plus any
        # per-operation thresholds.
        slo_thresholds = []
        if slo["p99_threshold_ms"] is not None:
            slo_thresholds.append(
                f"p99 at most {slo['p99_threshold_ms']:g} ms")
        if slo["error_rate_threshold_pct"] is not None:
            slo_thresholds.append(
                "error rate at most "
                f"{slo['error_rate_threshold_pct']:g}%")
        if slo.get("per_op_thresholds"):
            for op, op_thresholds in slo["per_op_thresholds"].items():
                op_parts = []
                if op_thresholds["p99_ms"] is not None:
                    op_parts.append(
                        f"p99 at most {op_thresholds['p99_ms']:g} ms")
                if op_thresholds["error_rate_pct"] is not None:
                    op_parts.append(
                        "error rate at most "
                        f"{op_thresholds['error_rate_pct']:g}%")
                slo_thresholds.append(
                    f"{op} " + " and ".join(op_parts))
        lines.append(
            "- The SLO gate section checks each backend against "
            + " and ".join(slo_thresholds)
            + ": a backend breaches when its measured value is "
            "above the threshold, and a breach fails the run with "
            "exit code 4 — after the reports are written, so the "
            "breach is visible in them. The JSON report carries "
            "the same gate under `slo`."
            + (f" The thresholds were loaded from preset file "
               f"`{slo['preset']}`; CLI flags override preset "
               "values." if slo.get("preset") else "")
        )
    for result in results:
        if result.error_sample:
            lines.append(
                f"- First error from {result.name}: {result.error_sample}"
            )
    lines.append("")
    return "\n".join(lines)


def write_report(results, workload, command_line, path, comparison=None,
                 slo=None):
    """Write the Markdown report to ``path`` and return its text."""
    text = render_markdown(results, workload, command_line, comparison,
                           slo)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return text
