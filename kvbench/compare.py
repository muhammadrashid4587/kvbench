"""Compare a run against a previous run's JSON report.

``--compare-file PATH`` loads a JSON report written by an earlier
kvbench run (the ``--json`` output) and compares this run's results
against it, backend by backend, matched by name: ops/sec and p99
side by side, with the percentage change, each side's total
error count and a verdict per backend, plus a per-operation
breakdown — each op's p99 and ops/sec delta
versus the baseline — and a best/worst op section per backend —
the op whose ops/sec rose most and the op whose p99 fell most,
and the other end of each, with a note when a comparison has a
single op or identical runs — and each best/worst op carries its
per-operation latency histogram from both runs, so the op that
moved most also shows how its latency shape moved — and a per-op
histogram comparison table for the picked best/worst ops — each
op's p50 and p99 in both runs, the p99 change, and the bucket
drift, so the shape move reads as numbers as well as bars — and
each sweep step that ran in both runs carries the same best/worst
op picks for that step, so a step that slowed down also names the
op that moved most — and
the per-operation latency histograms of both runs, so a p99 move
names the op whose latency shape moved.
``--regression-threshold PCT`` turns the comparison into a gate:
the run exits non-zero when any backend's ops/sec fell by more than
PCT, or its p99 rose by more than PCT, versus the baseline file.

``--compare-history SELECTOR`` does the same thing against a run
recorded in the history file (the JSONL file ``--history`` writes
and ``--trend`` reads) instead of a report file, so a regression
check needs no report file lying around. The selector picks one
recorded run per backend: ``latest`` (or a negative index) counts
back from the most recent run, a non-negative index counts forward
from the oldest, and an ISO timestamp picks the latest run at or
before that time. With ``--compare-same-workload`` the selector
only sees recorded runs whose workload matches the current run's,
so the baseline is the latest run that measured the same thing —
the regression gate stays apples-to-apples even when the history
file mixes workloads.

A comparison only means something when the two runs used the same
workload, so the comparison also records which workload settings
differed (ops, clients, keys, mix, pipeline, ...) — the report
warns when they do not match instead of silently comparing runs
that measured different things.
"""

import json
import os
from datetime import datetime, timezone

from .history import (_WORKLOAD_KEYS, _sweep_step_histograms,
                      _sweep_step_histogram_comparison_rows,
                      _sweep_step_op_numbers, _sweep_step_per_op,
                      _total_error_count, load_history)
from .report import (_bucket_drift, _fmt_error_count,
                     _histograms_or_none,
                     _sweep_step_total_error_count)


def _parse_history_selector(selector):
    """Parse a ``--compare-history`` selector.

    Returns ``("index", n)`` for ``latest`` (n = -1) and for an
    integer (0 is the oldest recorded run, -1 the most recent), or
    ``("time", when)`` for an ISO timestamp (a naive timestamp is
    read as UTC). Raises ValueError for anything else, with a
    message that says what a selector looks like.
    """
    if selector == "latest":
        return ("index", -1)
    try:
        return ("index", int(selector))
    except ValueError:
        pass
    text = str(selector).strip()
    try:
        when = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(
            f"invalid --compare-history selector {selector!r}: use "
            "'latest', an index (0 for the oldest run, -1 for the "
            "most recent), or an ISO timestamp "
            "(e.g. 2026-11-22T15:00:00Z)") from exc
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return ("time", when)


def _record_timestamp(record):
    """A history record's timestamp as an aware datetime, or None
    when the record carries no parseable timestamp."""
    try:
        when = datetime.fromisoformat(
            str(record.get("timestamp") or "").replace("Z", "+00:00"))
    except ValueError:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return when


def load_history_baseline(path, selector, workload=None):
    """Load a baseline run from a history file.

    ``path`` is the JSONL history file (the one ``--history``
    writes and ``--trend`` reads); ``selector`` picks one recorded
    run per backend — an index, ``latest``, or an ISO timestamp
    (see :func:`_parse_history_selector`). When ``workload`` is
    given (a workload dict in the shape of
    :func:`kvbench.report._workload_dict`), only recorded runs
    whose workload matches it are considered, so the selector
    counts within the runs that measured the same workload as
    this one. Returns a baseline document in the same shape as a
    JSON report (``generated``, ``command``, ``workload``,
    ``results`` with ``ops_per_sec``, ``errors`` and a ``summary``
    holding ``p99_ms``), so :func:`compare_results` works on it
    unchanged. Records since 0.22.0 also carry per-op ops/sec
    and p99 under ``per_op``, which is passed through so the
    per-op comparison works the same way as for a report
    baseline; older records carry none. Records since 0.43.0
    also carry per-op latency histograms under
    ``histograms_by_op``, which is passed through the same way,
    so the baseline's histogram blocks and both histogram
    comparison tables render for a history baseline too —
    records before 0.43.0 carry none, and a malformed mapping
    is ignored downstream by :func:`compare_results`, so those
    comparisons still render the notes naming the reason.
    Records since 0.37.0 also carry their sweep steps under
    ``sweeps`` (one step list per kind that ran), which are
    passed through under the same keys a JSON report carries
    per result (``keyspace_sweep``, ``client_sweep`` and the
    rest), so the sweep-step comparison works the same way as
    for a report baseline — records before 0.37.0 carry none,
    and a malformed step list is ignored downstream.

    Raises ValueError when the file does not exist, holds no runs,
    the selector is invalid, an index is out of range for a
    backend, or no recorded run falls at or before a timestamp.
    With a workload filter, the same errors apply to the matching
    runs only — a backend whose runs all used a different
    workload is left out, and a filter that matches no backend
    at all is an error. A history record's workload has the same
    keys a JSON report's does, so the workload comparison still
    applies — the baseline workload carried here is the first
    chosen run's, since picks for different backends can come
    from different runs.
    """
    if not os.path.exists(path):
        raise ValueError(f"history file not found: {path}")
    entries = load_history(path)
    if not entries:
        raise ValueError(
            f"history file {path} holds no runs to compare against")
    kind, value = _parse_history_selector(selector)
    by_backend = {}
    for entry in entries:
        by_backend.setdefault(entry.get("backend", "?"), []).append(entry)
    if workload is not None:
        # Only runs that measured the same workload count: a
        # record with no workload (or a workload that differs in
        # any compared setting) is not a baseline for this run.
        by_backend = {
            backend: [r for r in runs
                      if not workload_differences(
                          workload, r.get("workload"))]
            for backend, runs in by_backend.items()
        }
        by_backend = {b: runs for b, runs in by_backend.items()
                      if runs}
        qualifier = " with the same workload"
    else:
        qualifier = ""
    chosen = []
    for backend, runs in by_backend.items():
        if kind == "index":
            index = value if value >= 0 else len(runs) + value
            # Backends recorded fewer times than the index asks for
            # are skipped, not an error: a backend added later has
            # fewer runs than an older one, and the comparison still
            # works for the backends that do have that run.
            if index < 0 or index >= len(runs):
                continue
            chosen.append(runs[index])
        else:
            at_or_before = [r for r in runs
                            if (_record_timestamp(r) is not None
                                and _record_timestamp(r) <= value)]
            if not at_or_before:
                continue
            chosen.append(at_or_before[-1])
    if not chosen:
        if kind == "index":
            raise ValueError(
                f"history run {selector!r} is out of range for every "
                f"backend in {path}{qualifier}: no backend has that "
                "many recorded runs")
        raise ValueError(
            f"no run in history file {path} at or before {selector}"
            f"{qualifier}")
    first = chosen[0]
    results = [{
        "name": record.get("backend", "?"),
        "ops": record.get("ops"),
        "elapsed_s": record.get("elapsed_s"),
        "ops_per_sec": record.get("ops_per_sec") or 0.0,
        "errors": record.get("errors"),
        "summary": {"p99_ms": record.get("p99_ms") or 0.0},
        # Per-op throughput and latency, when the record carries
        # them (records since 0.22.0 do): the same per-op
        # comparison as a report baseline, so a history baseline
        # still names the op that moved.
        "per_op": record.get("per_op"),
        # Per-op latency histograms, when the record carries them
        # (records since 0.43.0 do): the same baseline shapes as
        # a report baseline, so the prev histogram blocks and
        # both histogram comparison tables render for a history
        # baseline too. Records before 0.43.0 carry none, and a
        # malformed mapping is ignored downstream.
        "histograms_by_op": record.get("histograms_by_op"),
    } for record in chosen]
    # Sweep steps, when the record carries them (records since
    # 0.37.0 do, under ``sweeps``): mapped onto the same keys a
    # JSON report carries per result, so the sweep-step
    # comparison works the same way as for a report baseline.
    # Records before 0.37.0 carry none, and a malformed step
    # list is ignored downstream by :func:`compare_results`.
    for record, result in zip(chosen, results):
        sweeps = record.get("sweeps")
        if not isinstance(sweeps, dict):
            continue
        for kind, key in (("keyspace", "keyspace_sweep"),
                          ("clients", "client_sweep"),
                          ("value_size", "value_size_sweep"),
                          ("pipeline", "pipeline_sweep"),
                          ("mix", "mix_sweep")):
            if sweeps.get(kind):
                result[key] = sweeps[kind]
    generated = max(
        (record.get("timestamp") or "" for record in chosen),
        default=None)
    return {
        "tool": "kvbench",
        "generated": generated,
        "command": first.get("command"),
        "workload": first.get("workload"),
        "results": results,
    }


def load_baseline(path):
    """Load a previous run's JSON report from ``path``.

    Returns the parsed document. Raises ValueError when the file
    does not exist, is not valid JSON, is not a kvbench report
    (missing a ``results`` list), or holds no usable results —
    each with a message that says what is wrong with the file.
    """
    if not os.path.exists(path):
        raise ValueError(f"compare file not found: {path}")
    try:
        with open(path, encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(
            f"compare file {path} is not a readable JSON report: {exc}"
        ) from exc
    if not isinstance(doc, dict) or not isinstance(
            doc.get("results"), list):
        raise ValueError(
            f"compare file {path} is not a kvbench JSON report "
            "(no 'results' list)")
    if not doc["results"]:
        raise ValueError(
            f"compare file {path} holds no results to compare against")
    return doc


def _per_op_or_none(value):
    """A baseline per-op stats mapping, or None when it is not one.

    A baseline JSON report carries ``per_op`` per result (op name
    to the :func:`kvbench.stats.summarize` dict plus
    ``ops_per_sec``), and a history record carries the same op
    names to ``ops_per_sec`` and ``p99_ms`` since 0.22.0; a
    history baseline or an older report carries none, and a
    hand-made file may carry something else entirely. Only a
    non-empty dict of op name to dicts with numeric
    ``ops_per_sec`` passes through — anything else reads as no
    baseline per-op stats, instead of crashing the report on a
    shape it cannot compare. ``p99_ms`` may be null for an
    error-only op (records since 0.94.0 carry the op with no
    successful samples and no latencies to report); a null p99
    is usable — the delta rows carry it as null with a null
    p99 delta — while a non-null p99 that is not a number still
    invalidates the mapping.
    """
    if not isinstance(value, dict) or not value:
        return None
    for entry in value.values():
        if not isinstance(entry, dict):
            return None
        if not isinstance(entry.get("ops_per_sec"), (int, float)):
            return None
        p99 = entry.get("p99_ms")
        if p99 is not None and not isinstance(p99, (int, float)):
            return None
    return value


def _numeric_or_none(value):
    """A numeric value, or None when it is not one.

    A baseline per-op entry may carry no p50 (a history record
    carries only ops/sec and p99), or a hand-made file may carry
    something else entirely — either reads as no p50 instead of
    crashing the comparison on a shape it cannot compare.
    """
    return value if isinstance(value, (int, float)) else None


def _per_op_deltas(current_per_op, baseline_per_op):
    """Per-op p99 and ops/sec deltas versus the baseline run.

    ``current_per_op`` is the current run's ``per_op_summary``
    (op name to summary dict, in SET/GET/INCR/DEL order);
    ``baseline_per_op`` is the validated baseline mapping from
    :func:`_per_op_or_none`, or None when the baseline carries
    no per-op stats. One entry per op that ran in the current
    run, with the current and baseline ops/sec and p99 and the
    percentage change of each, plus each side's p50 (the
    baseline's is None when the baseline carries none — a
    history baseline does not) for the best/worst histogram
    comparison table; an op the baseline never ran — or a
    baseline with no per-op stats at all — keeps its current
    numbers with the baseline fields and deltas None, so the
    table still shows what this run measured. Each row also
    carries each side's per-op error count — ``errors`` for the
    current run (from the op's ``per_op_summary`` entry, which
    carries it since 0.92.0) and ``baseline_errors`` for the
    baseline run (from its per-op entry, which carries it in
    reports and history records since 0.92.0) — so a comparison
    shows whether the op that got slower also started failing.
    A side that carries no error count — a baseline written
    before 0.92.0, a repeat-run summary built before 0.96.0,
    or a per-op entry built by a normalizer that drops it —
    reads as None, not 0: the count is unknown, not zero, and
    the table shows n/a for it. A side
    whose op failed every attempt carries a null p99 (records
    since 0.94.0), so its p99 delta is null too — there is no
    latency to compare — while its ops/sec delta still compares
    (0 against the baseline's rate), and its error count still
    shows on the row.
    """
    deltas = []
    for op, entry in current_per_op.items():
        baseline = (baseline_per_op or {}).get(op)
        if baseline is None:
            deltas.append({
                "op": op,
                "ops": entry.get("count"),
                "ops_per_sec": entry["ops_per_sec"],
                "baseline_ops_per_sec": None,
                "ops_sec_delta_pct": None,
                # p50/p99 read with .get: a hand-made record may
                # omit them, and a record since 0.94.0 may carry
                # them as null for an error-only op — either reads
                # as no latency to report, not a crash.
                "p50_ms": entry.get("p50_ms"),
                "baseline_p50_ms": None,
                "p99_ms": entry.get("p99_ms"),
                "baseline_p99_ms": None,
                "p99_delta_pct": None,
                "errors": entry.get("errors"),
                "baseline_errors": None,
            })
            continue
        p99 = entry.get("p99_ms")
        baseline_p99 = baseline.get("p99_ms")
        deltas.append({
            "op": op,
            "ops": entry.get("count"),
            "ops_per_sec": entry["ops_per_sec"],
            "baseline_ops_per_sec": baseline["ops_per_sec"],
            "ops_sec_delta_pct": _delta_pct(
                entry["ops_per_sec"], baseline["ops_per_sec"]),
            "p50_ms": entry.get("p50_ms"),
            "baseline_p50_ms": _numeric_or_none(
                baseline.get("p50_ms")),
            "p99_ms": p99,
            "baseline_p99_ms": baseline_p99,
            "p99_delta_pct": (
                _delta_pct(p99, baseline_p99)
                if isinstance(p99, (int, float))
                and isinstance(baseline_p99, (int, float))
                else None),
            "errors": entry.get("errors"),
            "baseline_errors": baseline.get("errors"),
        })
    return deltas


# Sweep kinds a comparison can compare step by step: (kind,
# BenchmarkResult attribute, baseline report key, step key). The
# same kinds the history record carries under ``sweeps``.
_SWEEP_COMPARE_KINDS = (
    ("keyspace", "sweep", "keyspace_sweep", "keys"),
    ("clients", "client_sweep", "client_sweep", "clients"),
    ("value_size", "value_sweep", "value_size_sweep", "value_size"),
    ("pipeline", "pipeline_sweep", "pipeline_sweep", "pipeline"),
    ("mix", "mix_sweep", "mix_sweep", "mix"),
)


def _sweep_steps_or_none(value, step_key):
    """A baseline sweep step list, or None when it is not one.

    A baseline JSON report carries one step list per sweep kind
    per result (step value, ops, ops/sec, mean and p99), and a
    history record carries the same steps under ``sweeps`` since
    0.37.0; a baseline that ran no sweep of that kind carries
    none, and a hand-made file may carry something else
    entirely. Only a non-empty list of dicts with numeric
    ``ops_per_sec`` and ``p99_ms`` and the step key present
    passes through — anything else reads as no baseline steps
    for that kind, instead of crashing the report on a shape it
    cannot compare.
    """
    if not isinstance(value, list) or not value:
        return None
    for entry in value:
        if not isinstance(entry, dict):
            return None
        if step_key not in entry:
            return None
        if (not isinstance(entry.get("ops_per_sec"), (int, float))
                or not isinstance(entry.get("p99_ms"), (int, float))):
            return None
    return value


# Why a sweep step carries no per-op histograms to compare, in
# compare-view wording: a report baseline written before 0.33.0
# carries no step histograms at all, and a history baseline
# recorded before 0.49.0 carries none either — the reason key is
# the one :func:`kvbench.history._sweep_step_histograms` returns.
_SWEEP_STEP_HISTOGRAM_COMPARISON_REASONS = {
    "before-0.49": "this step carries no per-op histograms (a "
                   "report written before 0.33.0, or a history "
                   "record before 0.49.0).",
    "no-latencies": "this step recorded no per-op latencies, so "
                    "there are no histograms to show.",
    "malformed": "the per-op histograms for this step are "
                 "malformed, so no histograms are shown.",
}


def _sweep_step_histogram_comparison(current_step, baseline_step,
                                     step_value):
    """The per-op histogram comparison for one sweep step.

    ``current_step``/``baseline_step`` are the step dicts for
    the same step value in the two runs; ``step_value`` names
    the step in the notes. Returns a JSON-serializable dict
    with ``"from": "prev"`` and ``"to": "now"``: ``rows`` is
    the shared :func:`_sweep_step_histogram_comparison_rows`
    table — each op's p50/p99 in the previous and current runs'
    steps, the p99 change, and the bucket drift — plus each
    side's per-op error count, so a shape move that came with
    failures reads as one — with ``notes`` empty and
    ``percentiles_from_histograms`` True, or ``rows`` None
    and ``notes`` naming why there is no comparison: one of
    the steps carries no per-op histograms, recorded no per-op
    latencies, or carries malformed histograms. The p50/p99 in
    the rows are read off the steps' histogram buckets (see
    :func:`kvbench.history._sweep_step_per_op`), because a step
    carries no per-op percentile fields — the flag says so, so
    a script reading the JSON does not mistake them for the
    exact percentiles a whole run's ``per_op`` carries. The
    dict also carries the two runs' cleaned per-op histograms
    under ``prev_histograms_by_op`` and
    ``now_histograms_by_op`` — None for a side with none — so
    the Markdown view draws the two runs' histogram blocks for
    the step next to the table, from the same dict the JSON
    report carries, and a script reading the export sees the
    shapes the table was built from. The Markdown view renders
    from this same dict, so the two views cannot disagree.
    """
    notes = []
    cleaned = {}
    for which, step in (("prev", baseline_step),
                        ("now", current_step)):
        step_cleaned, reason = _sweep_step_histograms(step)
        if step_cleaned is not None:
            cleaned[which] = step_cleaned
            continue
        notes.append(
            f"step {step_value!r} ({which} run): "
            f"{_SWEEP_STEP_HISTOGRAM_COMPARISON_REASONS[reason]} "
            "No per-op histogram comparison is shown for this "
            "step.")
    if notes:
        return {
            "from": "prev",
            "to": "now",
            "rows": None,
            "notes": notes,
            "percentiles_from_histograms": True,
            "prev_histograms_by_op": cleaned.get("prev"),
            "now_histograms_by_op": cleaned.get("now"),
        }
    return {
        "from": "prev",
        "to": "now",
        "rows": _sweep_step_histogram_comparison_rows(
            cleaned["prev"], cleaned["now"],
            baseline_step, current_step),
        "notes": [],
        "percentiles_from_histograms": True,
        "prev_histograms_by_op": cleaned["prev"],
        "now_histograms_by_op": cleaned["now"],
    }


def _sweep_step_per_op_deltas(current_step, baseline_step):
    """Per-op ops/sec and p99 deltas for one sweep step, or None.

    ``current_step``/``baseline_step`` are the step dicts for
    the same step value in the two runs; ``baseline_step`` may
    be None for a step the baseline never ran. One row per op
    that ran in the step — the same row shape
    :func:`_per_op_deltas` returns for the main comparison,
    including the error counts: each row carries ``errors`` for
    the current side and ``baseline_errors`` for the baseline
    (each None when that side carries none, e.g. a step
    recorded before 0.95.0) — with the current and baseline
    ops/sec and p99 and the percentage change of each, plus
    each side's p50, so a step that slowed down shows which op's
    throughput moved, not just its tail, and whether the op
    that got slower also started failing. Each op's ops/sec is
    its histogram sample count over the step's elapsed time
    and its p50/p99 are read off its buckets (see
    :func:`kvbench.history._sweep_step_op_numbers`), so the
    numbers are the same ones the step's best/worst picks and
    per-op histogram comparison are built from, and the views
    cannot disagree. An op whose attempts all failed in the
    step has no histogram, so it is carried with 0 ops/sec, a
    null p99 and its error count instead of being left out —
    like the main comparison carries error-only ops since
    0.94.0 — and it stays out of the step's per-op histogram
    comparison, which has no shape to compare for it. A step
    the baseline never ran keeps its current numbers with the
    baseline fields and deltas None, like :func:`_per_op_deltas`
    does for an op the baseline never ran. Returns None when a
    side carries no usable per-op numbers — a step recorded
    before 0.49.0 with no error counts either, one recorded
    with no per-op latencies and no errors, or one with
    malformed histograms and no errors — so there is no per-op
    table for the step, and the step's per-op histogram
    comparison already carries the note naming the reason.
    """
    now_numbers = _sweep_step_op_numbers(current_step, "")
    if now_numbers is None:
        return None
    if baseline_step is None:
        prev_numbers = None
        prev_cleaned = None
    else:
        prev_numbers = _sweep_step_op_numbers(baseline_step, "")
        if prev_numbers is None:
            return None
        prev_cleaned, _reason = _sweep_step_histograms(baseline_step)
    now_cleaned, _reason = _sweep_step_histograms(current_step)
    now_p50 = (_sweep_step_per_op(now_cleaned)
               if now_cleaned is not None else {})
    prev_p50 = (_sweep_step_per_op(prev_cleaned)
                if prev_cleaned is not None else None)
    per_op = []
    for op in ("SET", "GET", "INCR", "DEL"):
        if op not in now_numbers:
            continue
        baseline = (prev_numbers or {}).get(op)
        now_p99 = now_numbers[op]["p99_ms"]
        base_p99 = baseline["p99_ms"] if baseline else None
        per_op.append({
            "op": op,
            "ops": (sum(bucket["count"]
                        for bucket in now_cleaned[op])
                    if now_cleaned is not None and op in now_cleaned
                    else 0),
            "ops_per_sec": now_numbers[op]["ops_per_sec"],
            "baseline_ops_per_sec": (
                baseline["ops_per_sec"] if baseline else None),
            "ops_sec_delta_pct": (
                _delta_pct(now_numbers[op]["ops_per_sec"],
                           baseline["ops_per_sec"])
                if baseline else None),
            "p50_ms": (now_p50.get(op) or {}).get("p50_ms"),
            "baseline_p50_ms": (
                (prev_p50.get(op) or {}).get("p50_ms")
                if baseline and prev_p50 is not None else None),
            "p99_ms": now_p99,
            "baseline_p99_ms": base_p99,
            "p99_delta_pct": (
                _delta_pct(now_p99, base_p99)
                if now_p99 is not None and base_p99 is not None
                else None),
            "errors": now_numbers[op].get("errors"),
            "baseline_errors": (
                baseline.get("errors") if baseline else None),
        })
    return per_op


def _sweep_step_best_worst(current_step, baseline_step, step_value):
    """Best/worst op picks for one sweep step, or None.

    ``current_step``/``baseline_step`` are the step dicts for
    the same step value in the two runs; ``step_value`` names
    the step in the notes. The picks come from per-op delta
    rows built from the steps' own per-op numbers — each op's
    ops/sec derived from its histogram sample count over the
    step's elapsed time and its p50/p99 read off its buckets
    (see :func:`_sweep_step_per_op_deltas`) — fed to the shared
    :func:`_best_worst_per_op` helper, so the picks, the
    histogram blocks and the comparison table agree with the
    step's per-op histogram comparison, and a step that slowed
    down also names the op that moved most. The p50/p99 in
    the rows are read off the buckets, so the dict flags that
    with ``percentiles_from_histograms``. Returns None when a
    side carries no usable per-op numbers — a step recorded
    before 0.49.0, one recorded with no per-op latencies, or
    one with malformed histograms — the step's per-op histogram
    comparison already carries the note naming the reason, so
    the Markdown view renders nothing extra for the step.
    """
    per_op = _sweep_step_per_op_deltas(current_step, baseline_step)
    if per_op is None:
        return None
    now_cleaned, _reason = _sweep_step_histograms(current_step)
    prev_cleaned, _reason = _sweep_step_histograms(baseline_step)
    best_worst = _best_worst_per_op(
        per_op, current_histograms=now_cleaned,
        baseline_histograms=prev_cleaned)
    best_worst["percentiles_from_histograms"] = True
    return best_worst


def _sweep_step_deltas(current_steps, baseline_steps, step_key):
    """Per-step ops/sec and p99 deltas for one sweep kind.

    ``current_steps`` is this run's step list for the kind (one
    entry per swept size/count/ratio, with the step value under
    ``step_key``); ``baseline_steps`` is the validated list from
    :func:`_sweep_steps_or_none`, or None when the baseline ran
    no sweep of that kind. Steps are matched by their step value,
    so a step's ops/sec is only ever compared with the same step
    in the baseline run. One row per step that ran in the current
    run, with the current and baseline ops/sec and p99 and the
    percentage change of each, plus each side's total error
    count (``errors`` for this run, ``baseline_errors`` for the
    baseline — each side's per-op counts under ``errors_by_op``
    summed, None when that side carries no usable counts, e.g.
    a step recorded before 0.95.0 or counts that are not all
    numbers), so a step that got faster than the baseline
    while failing more does not read as a pure win; a step the
    baseline never ran
    keeps its current numbers with the baseline fields and
    deltas None, and a note names it, and a step the baseline
    ran but this run did not gets a note instead of a row. A
    baseline with no steps of the kind at all returns no rows
    and a note saying so instead. Each row also carries a
    per-op ops/sec and p99 delta table under ``per_op`` — one
    row per op that ran in the step, with the current and
    baseline ops/sec and p99 and the percentage change of
    each, from the step's own per-op numbers (see
    :func:`_sweep_step_per_op_deltas`) — or None when a side
    carries no usable per-op numbers, so a step that slowed
    down also shows which op's throughput moved, not just its
    tail; a step the baseline never ran carries its current
    numbers with n/a deltas there too. Each row also carries a
    per-op histogram comparison under
    ``per_op_histogram_comparison`` — each op's p50/p99 in the
    previous and current runs' steps, the p99 change, and the
    bucket drift, from the steps' per-op histograms (see
    :func:`_sweep_step_histogram_comparison`) — or rows None
    and a note naming why there is none, so a step that slowed
    down also shows which op's latency shape moved. Each row
    also carries a best/worst op section under ``best_worst``
    — the op whose ops/sec rose most and the op whose p99 fell
    most within that step, and the other end of each, with
    each picked op's histograms from both runs (see
    :func:`_sweep_step_best_worst`) — or None when a side
    carries no usable per-op numbers, or the step ran in only
    one of the two runs, so a step that slowed down also names
    the op that moved most.
    """
    if not baseline_steps:
        return {"rows": [],
                "notes": ["the baseline run ran no sweep of this "
                          "kind, so the sweep steps have nothing "
                          "to compare against"]}
    by_step = {step[step_key]: step for step in baseline_steps}
    current_values = {step[step_key] for step in current_steps}
    rows = []
    notes = []
    for step in current_steps:
        baseline = by_step.get(step[step_key])
        if baseline is None:
            now_cleaned, _reason = _sweep_step_histograms(step)
            rows.append({
                "step": step[step_key],
                "ops_per_sec": step["ops_per_sec"],
                "baseline_ops_per_sec": None,
                "ops_sec_delta_pct": None,
                "p99_ms": step["p99_ms"],
                "baseline_p99_ms": None,
                "p99_delta_pct": None,
                "errors": _sweep_step_total_error_count(step),
                "baseline_errors": None,
                "per_op_histogram_comparison": {
                    "from": "prev",
                    "to": "now",
                    "rows": None,
                    "notes": [f"step {step[step_key]!r} ran in "
                              "this run but not in the baseline "
                              "run, so there is no per-op "
                              "histogram comparison for this step."],
                    "percentiles_from_histograms": True,
                    # The current run's step histograms ride
                    # along — the baseline side has none — so a
                    # script reading the export sees this step's
                    # shape even though there is nothing to
                    # compare it against; the Markdown view
                    # draws no blocks for a one-sided step,
                    # since the single-run report already draws
                    # this run's per-step block.
                    "prev_histograms_by_op": None,
                    "now_histograms_by_op": now_cleaned,
                },
                # The step's per-op deltas, with the current
                # numbers and n/a deltas — there is no baseline
                # step to compare against, so the table still
                # shows what this run measured for the step.
                "per_op": _sweep_step_per_op_deltas(step, None),
                # No baseline step to pick against: there is no
                # best or worst op for this step.
                "best_worst": None,
            })
            notes.append(
                f"step {step[step_key]!r} ran in this run but not "
                "in the baseline run, so its deltas are n/a")
            continue
        rows.append({
            "step": step[step_key],
            "ops_per_sec": step["ops_per_sec"],
            "baseline_ops_per_sec": baseline["ops_per_sec"],
            "ops_sec_delta_pct": _delta_pct(
                step["ops_per_sec"], baseline["ops_per_sec"]),
            "p99_ms": step["p99_ms"],
            "baseline_p99_ms": baseline["p99_ms"],
            "p99_delta_pct": _delta_pct(
                step["p99_ms"], baseline["p99_ms"]),
            "errors": _sweep_step_total_error_count(step),
            "baseline_errors":
                _sweep_step_total_error_count(baseline),
            "per_op_histogram_comparison":
                _sweep_step_histogram_comparison(
                    step, baseline, step[step_key]),
            # The step's per-op ops/sec and p99 deltas — one row
            # per op that ran in the step — from the step's own
            # per-op numbers, so a step that slowed down also
            # shows which op's throughput moved. None when a
            # side carries no usable per-op numbers.
            "per_op": _sweep_step_per_op_deltas(step, baseline),
            # The op whose ops/sec rose most and the op whose
            # p99 fell most within this step, and the other end
            # of each — the same picks the main comparison
            # carries per backend, from the step's own per-op
            # numbers, so a step that slowed down also names
            # the op that moved most. None when a side carries
            # no usable per-op numbers.
            "best_worst": _sweep_step_best_worst(
                step, baseline, step[step_key]),
        })
    for value in by_step:
        if value not in current_values:
            notes.append(
                f"step {value!r} ran in the baseline run but not "
                "in this run, so it has no comparison")
    return {"rows": rows, "notes": notes}


def _sweep_comparison(result, baseline):
    """Per-step sweep comparisons for one backend, or {}.

    One entry per sweep kind this run swept — keyed ``keyspace``,
    ``clients``, ``value_size``, ``pipeline`` and ``mix`` — each
    the ``{"rows", "notes"}`` dict :func:`_sweep_step_deltas`
    returns for that kind. A kind this run did not sweep gets no
    entry, so a run with no sweeps compares exactly as before;
    a kind the baseline never swept still gets an entry, with a
    note naming the reason instead of rows.
    """
    out = {}
    for kind, attr, baseline_key, step_key in _SWEEP_COMPARE_KINDS:
        steps = getattr(result, attr, None)
        if not steps:
            continue
        out[kind] = _sweep_step_deltas(
            steps,
            _sweep_steps_or_none(baseline.get(baseline_key),
                                 step_key),
            step_key)
    return out


def _best_worst_per_op(per_op, current_histograms=None,
                       baseline_histograms=None):
    """Best and worst op of a comparison, by ops/sec and p99 delta.

    ``per_op`` is the per-op delta rows :func:`_per_op_deltas`
    returns. Best by ops/sec is the op whose ops/sec rose most
    (highest ``ops_sec_delta_pct``); best by p99 is the op whose
    p99 fell most (lowest ``p99_delta_pct``) — a lower tail is
    better. Worst is the other end of each. Only ops the baseline
    ran carry deltas, so the picks only cover those; ties keep
    the earliest op in SET/GET/INCR/DEL order, so the pick is
    stable. Each pick carries the op and both of its deltas, so
    a script reading it sees the pick's full story — and that
    op's latency histogram from both runs, so the op that moved
    most also shows how its latency shape moved: the current
    run's buckets under ``histogram`` (from
    ``current_histograms``, the run's ``histograms_by_op``) and
    the baseline run's under ``baseline_histogram`` (from
    ``baseline_histograms``, the validated baseline mapping —
    a history baseline or an older report carries none, so the
    field is None and only the current run's shape renders).
    An op with no histogram in a run reads as None for that run
    instead of crashing the comparison on a shape it cannot
    draw.

    Returns a JSON-serializable dict with ``best_by_ops_sec``,
    ``worst_by_ops_sec``, ``best_by_p99`` and ``worst_by_p99``
    — each a pick dict, or None when no op carries that delta —
    and ``notes`` naming why a pick is missing or meaningless:
    the baseline carries no per-op stats, only one op ran, the
    two runs are identical, or an op never ran in the baseline —
    plus ``histogram_comparison``: the per-op histogram
    comparison table for the picked ops (see
    :func:`_best_worst_histogram_comparison`), built from the
    same pick dicts, so the Markdown table and the JSON rows
    cannot disagree.
    """
    ops_rows = [row for row in per_op
                if row.get("ops_sec_delta_pct") is not None]
    p99_rows = [row for row in per_op
                if row.get("p99_delta_pct") is not None]
    current = _histograms_or_none(current_histograms)
    baseline = _histograms_or_none(baseline_histograms)

    def _pick(row):
        return {"op": row["op"],
                "ops_sec_delta_pct": row["ops_sec_delta_pct"],
                "p99_delta_pct": row["p99_delta_pct"],
                "histogram": (current or {}).get(row["op"]),
                "baseline_histogram": (baseline or {}).get(row["op"])}

    best_by_ops_sec = None
    worst_by_ops_sec = None
    if ops_rows:
        best_by_ops_sec = _pick(max(
            ops_rows, key=lambda row: row["ops_sec_delta_pct"]))
        worst_by_ops_sec = _pick(min(
            ops_rows, key=lambda row: row["ops_sec_delta_pct"]))
    best_by_p99 = None
    worst_by_p99 = None
    if p99_rows:
        best_by_p99 = _pick(min(
            p99_rows, key=lambda row: row["p99_delta_pct"]))
        worst_by_p99 = _pick(max(
            p99_rows, key=lambda row: row["p99_delta_pct"]))
    notes = []
    if not ops_rows and not p99_rows:
        notes.append(
            "The baseline carries no per-operation stats, so "
            "there is no best or worst op.")
    else:
        if (ops_rows and p99_rows
                and all(row["ops_sec_delta_pct"] == 0.0
                        for row in ops_rows)
                and all(row["p99_delta_pct"] == 0.0
                        for row in p99_rows)):
            notes.append(
                "The two runs are identical — every op's ops/sec "
                "and p99 are unchanged, so the best and worst op "
                "are the same.")
        if len(per_op) == 1:
            notes.append(
                f"Only one op ran ({per_op[0]['op']}), so the best "
                "and worst op are the same op.")
        missing = [row["op"] for row in per_op
                   if row["ops_sec_delta_pct"] is None
                   and row["p99_delta_pct"] is None]
        if missing:
            notes.append(
                f"{', '.join(missing)} never ran in the baseline "
                "run, so it is not part of the best/worst picks.")
    picks = {
        "best_by_ops_sec": best_by_ops_sec,
        "worst_by_ops_sec": worst_by_ops_sec,
        "best_by_p99": best_by_p99,
        "worst_by_p99": worst_by_p99,
    }
    return {
        **picks,
        "notes": notes,
        "histogram_comparison": _best_worst_histogram_comparison(
            per_op, picks),
    }


def _best_worst_histogram_comparison(per_op, picks):
    """Per-op histogram comparison table for the best/worst ops.

    ``per_op`` is the per-op delta rows :func:`_per_op_deltas`
    returns and ``picks`` the four best/worst pick dicts
    :func:`_best_worst_per_op` builds. One row per distinct
    picked op, in pick order (best by ops/sec, worst by
    ops/sec, best by p99, worst by p99): each op's p50 and p99
    in the previous and current runs — the same numbers the
    per-op delta table shows, so the two tables cannot
    disagree — the p99 percentage change, and the bucket drift
    (the largest single-bucket share move, in percentage
    points, with the bucket it moved in — see
    :func:`kvbench.history._bucket_drift`) between the pick's
    baseline and current histograms, plus each side's per-op
    error count (``errors_from`` for the previous run,
    ``errors_to`` for the current run — None when a side
    carries none, e.g. a baseline written before 0.92.0 or a
    step recorded before 0.95.0), so a shape move that came
    with failures reads as one. An op whose baseline
    carries no histogram shows None for the previous side and
    no drift, like the trend view's rows for an op that ran on
    only one side.

    Returns a JSON-serializable dict with ``"from": "prev"``
    and ``"to": "now"``: ``rows`` with ``notes`` empty, or
    ``rows`` None and ``notes`` naming why there is no
    comparison: no best/worst picks at all, or no picked op
    carries a latency histogram from both runs.
    """
    pick_by_op = {}
    for key in ("best_by_ops_sec", "worst_by_ops_sec",
                "best_by_p99", "worst_by_p99"):
        pick = picks.get(key)
        if pick and pick["op"] not in pick_by_op:
            pick_by_op[pick["op"]] = pick
    if not pick_by_op:
        return {
            "from": "prev",
            "to": "now",
            "rows": None,
            "notes": ["The baseline carries no per-operation "
                      "stats, so there is no histogram comparison "
                      "for the best/worst ops."],
        }
    both = [op for op, pick in pick_by_op.items()
            if pick.get("histogram")
            and pick.get("baseline_histogram")]
    if not both:
        if not any(pick.get("histogram")
                   for pick in pick_by_op.values()):
            reason = ("This run carries no per-op histograms for "
                      "the best/worst ops")
        elif not any(pick.get("baseline_histogram")
                     for pick in pick_by_op.values()):
            reason = ("The baseline run carries no per-op "
                      "histograms")
        else:
            reason = ("No best/worst op carries a latency "
                      "histogram from both runs")
        return {
            "from": "prev",
            "to": "now",
            "rows": None,
            "notes": [f"{reason}, so there is no histogram "
                      "comparison for the best/worst ops."],
        }
    rows_by_op = {row["op"]: row for row in per_op}
    rows = []
    for op, pick in pick_by_op.items():
        row = rows_by_op[op]
        drift_pp = None
        drift_bucket = None
        if (pick.get("histogram")
                and pick.get("baseline_histogram")):
            moved = _bucket_drift(pick["baseline_histogram"],
                                  pick["histogram"])
            if moved is not None:
                drift_pp, drift_bucket = moved
        rows.append({
            "op": op,
            "p50_from_ms": row.get("baseline_p50_ms"),
            "p50_to_ms": row.get("p50_ms"),
            "p99_from_ms": row.get("baseline_p99_ms"),
            "p99_to_ms": row.get("p99_ms"),
            "p99_change_pct": row.get("p99_delta_pct"),
            "bucket_drift_pp": drift_pp,
            "bucket_drift_bucket": drift_bucket,
            # Each side's per-op error count, from the same
            # per-op delta rows the table's p50/p99 come from —
            # so a shape move that came with failures reads as
            # one. None when a side carries none, e.g. a
            # baseline written before 0.92.0 or a step recorded
            # before 0.95.0: the count is unknown, not zero.
            "errors_from": row.get("baseline_errors"),
            "errors_to": row.get("errors"),
        })
    return {
        "from": "prev",
        "to": "now",
        "rows": rows,
        "notes": [],
    }


def _per_op_histogram_comparison(per_op, current_histograms=None,
                                 baseline_histograms=None):
    """Per-op histogram comparison table for every op that ran.

    ``per_op`` is the per-op delta rows :func:`_per_op_deltas`
    returns. One row per op that ran, in SET/GET/INCR/DEL
    order: each op's p50 and p99 in the previous and current
    runs — the same numbers the per-op delta table shows, so
    the two tables cannot disagree — the p99 percentage change,
    and the bucket drift (the largest single-bucket share move,
    in percentage points, with the bucket it moved in — see
    :func:`kvbench.history._bucket_drift`) between the op's
    baseline and current histograms, plus each side's per-op
    error count (``errors_from`` for the previous run,
    ``errors_to`` for the current run — None when a side
    carries none, e.g. a baseline written before 0.92.0), so a
    shape move that came with failures reads as one. An op whose baseline
    carries no histogram shows None for the previous side and
    no drift, like the trend view's rows for an op that ran on
    only one side. Unlike
    :func:`_best_worst_histogram_comparison`, this covers every
    op, not just the best/worst picks, so an op that moved
    while another op moved more still shows its shape move.

    Returns a JSON-serializable dict with ``"from": "prev"``
    and ``"to": "now"``: ``rows`` with ``notes`` empty, or
    ``rows`` None and ``notes`` naming why there is no
    comparison: the baseline carries no per-operation stats,
    or no op carries a latency histogram from both runs.
    """
    current = _histograms_or_none(current_histograms)
    baseline = _histograms_or_none(baseline_histograms)
    if not any(row.get("baseline_p99_ms") is not None
               for row in per_op):
        return {
            "from": "prev",
            "to": "now",
            "rows": None,
            "notes": ["The baseline carries no per-operation "
                      "stats, so there is no per-op histogram "
                      "comparison."],
        }
    both = [row["op"] for row in per_op
            if (current or {}).get(row["op"])
            and (baseline or {}).get(row["op"])]
    if not both:
        if not any((current or {}).get(row["op"])
                   for row in per_op):
            reason = "This run carries no per-op histograms"
        elif not any((baseline or {}).get(row["op"])
                     for row in per_op):
            reason = ("The baseline run carries no per-op "
                      "histograms")
        else:
            reason = ("No op carries a latency histogram from "
                      "both runs")
        return {
            "from": "prev",
            "to": "now",
            "rows": None,
            "notes": [f"{reason}, so there is no per-op "
                      "histogram comparison."],
        }
    rows = []
    for row in per_op:
        drift_pp = None
        drift_bucket = None
        current_hist = (current or {}).get(row["op"])
        baseline_hist = (baseline or {}).get(row["op"])
        if current_hist and baseline_hist:
            moved = _bucket_drift(baseline_hist, current_hist)
            if moved is not None:
                drift_pp, drift_bucket = moved
        rows.append({
            "op": row["op"],
            "p50_from_ms": row.get("baseline_p50_ms"),
            "p50_to_ms": row.get("p50_ms"),
            "p99_from_ms": row.get("baseline_p99_ms"),
            "p99_to_ms": row.get("p99_ms"),
            "p99_change_pct": row.get("p99_delta_pct"),
            "bucket_drift_pp": drift_pp,
            "bucket_drift_bucket": drift_bucket,
            # Each side's per-op error count, from the same
            # per-op delta rows the table's p50/p99 come from —
            # so a shape move that came with failures reads as
            # one. None when a side carries none, e.g. a
            # baseline written before 0.92.0: the count is
            # unknown, not zero.
            "errors_from": row.get("baseline_errors"),
            "errors_to": row.get("errors"),
        })
    return {"from": "prev", "to": "now", "rows": rows, "notes": []}


def _delta_pct(current, baseline):
    """Percentage change of ``current`` versus ``baseline``.

    None when the baseline is zero or missing — there is no
    meaningful percentage change from nothing.
    """
    if not baseline:
        return None
    return (current - baseline) / baseline * 100


def _verdict(ops_sec_delta_pct, p99_delta_pct, regression):
    """One-word verdict for a backend's comparison.

    A regression (past the threshold, when one was given) wins over
    everything else. Otherwise the ops/sec change decides: up by at
    least 1% is faster, down by at least 1% is slower, anything
    smaller is noise and reads as about the same.
    """
    if regression:
        return "regression"
    if ops_sec_delta_pct is None:
        return "about the same"
    if ops_sec_delta_pct >= 1.0:
        return "faster"
    if ops_sec_delta_pct <= -1.0:
        return "slower"
    return "about the same"


def workload_differences(current_workload, baseline_workload):
    """Names of the workload settings that differ between two runs.

    ``current_workload`` and ``baseline_workload`` are the
    ``workload`` dicts from the two JSON reports (see
    :func:`kvbench.report._workload_dict`). Returns [] when the
    workloads match, so the comparison is apples-to-apples. The
    sweep settings are deliberately not compared: a sweep re-runs
    the same workload at other sizes/counts, but the main result
    it is compared against is the same either way. The socket
    timeout is not compared either: it is a transport setting,
    not part of the workload, and a run that timed out shows it
    in its error count.
    """
    if not isinstance(baseline_workload, dict):
        return list(_WORKLOAD_KEYS)
    return [key for key in _WORKLOAD_KEYS
            if current_workload.get(key) != baseline_workload.get(key)]


def compare_results(results, baseline_doc, current_workload,
                    baseline_path, threshold_pct=None, source="report"):
    """Compare ``results`` against a loaded baseline document.

    Backends are matched by name. Each matched backend gets an
    entry with the current and baseline ops/sec and p99, the
    percentage change of each, each side's total error count
    (``errors`` for this run, ``baseline_errors`` for the
    baseline — None when the baseline carries no numeric
    count, e.g. a baseline recorded before error tracking or
    a hand-made count that is not a number, so the JSON null
    and the Markdown main table's n/a cannot disagree), a
    verdict, and a
    ``regression`` flag: True when a threshold was given and the
    ops/sec fell by more than the threshold, or the p99 rose by
    more than it. Each entry also carries the per-operation
    p99 and ops/sec deltas under ``per_op`` — one row per op
    that ran, with the current and baseline ops/sec and p99 and
    the percentage change of each, plus each side's per-op
    error count (``errors`` for this run, ``baseline_errors``
    for the baseline — None when a side carries none, e.g. a
    baseline written before 0.92.0), so a p99 move names the op
    that moved, not just that the p99 moved — and a best/worst
    op section under ``best_worst`` — the op whose ops/sec rose
    most and the op whose p99 fell most, and the other end of
    each, built by the shared :func:`_best_worst_per_op` helper
    the Markdown view renders from too, so the two views cannot
    disagree — with notes when a comparison has a single op or
    identical runs, or the baseline carries no per-op stats —
    and each pick carries that op's latency histogram from both
    runs, so the op that moved most also shows how its latency
    shape moved — and a per-op histogram comparison table for
    the picked ops under ``best_worst.histogram_comparison`` —
    each op's p50/p99 in both runs, the p99 change, and the
    bucket drift, plus each side's per-op error count, built
    from the same pick dicts, so the shape move reads as
    numbers as well as bars — and a per-op histogram
    comparison table for every op that ran under
    ``per_op_histogram_comparison`` — the same columns, one row
    per op, built from the entry's own per-op rows and both
    runs' histograms, so an op that moved while another op
    moved more still shows its shape move.
    Each entry also carries the per-operation latency histograms
    of both runs — the current run's under
    ``histograms_by_op`` (the same log-spaced buckets as the
    single-run report's, from the same helper, so the comparison
    cannot disagree with it) and the baseline run's under
    ``baseline_histograms_by_op`` when the baseline report
    carries them (JSON reports since 0.32.0 do, and history
    records since 0.43.0 do); a history baseline recorded
    before 0.43.0 or an older report carries none, so the field
    is None and only the current run's histograms render. Each
    entry also carries a per-step sweep comparison under
    ``sweeps`` for every sweep kind this run swept — one row
    per step, matched by step value, with the current and
    baseline ops/sec and p99 and the percentage change of each,
    plus each side's total error count (``errors`` /
    ``baseline_errors``, each side's per-op counts summed,
    None when a side carries no usable counts),
    so a step that slowed down reads at a glance even when the
    overall ops/sec moved the other way; each row also carries
    a per-op ops/sec and p99 delta table under ``per_op`` — one
    row per op that ran in the step, from the step's own
    per-op numbers — and a per-op histogram comparison for that
    step — each op's p50/p99 in the previous and current runs'
    steps, the p99 change, and the bucket drift, read off the
    steps' per-op histograms — so a step that slowed down also
    shows which op's throughput and latency shape moved. A kind
    the baseline never swept carries a note naming the reason
    instead of rows, and a run that swept nothing carries {}
    there. Backends
    present in only one of the two runs are listed as unmatched
    instead of being silently dropped.
    ``source`` is ``"report"`` for a baseline loaded from a JSON
    report file, ``"history"`` for one loaded from the history
    file — it only changes how the report describes the baseline.

    Returns a JSON-serializable dict (the ``comparison`` section of
    the JSON report). Each entry's ``per_op`` rows also carry
    each side's per-op error count (``errors`` for this run,
    ``baseline_errors`` for the baseline — None when a side
    carries none, e.g. a baseline written before 0.92.0), so the
    Markdown delta table's Errors columns and the JSON rows
    cannot disagree.
    """
    baseline_results = {
        entry.get("name"): entry
        for entry in baseline_doc.get("results", [])
        if isinstance(entry, dict) and entry.get("name")
    }
    entries = []
    unmatched_current = []
    for result in results:
        baseline = baseline_results.pop(result.name, None)
        if baseline is None:
            unmatched_current.append(result.name)
            continue
        summary = result.summary
        baseline_summary = baseline.get("summary") or {}
        # A baseline report always carries these numbers; coerce a
        # missing one to 0.0 so a hand-made file renders instead of
        # crashing, and its delta stays None (no percentage change
        # from nothing).
        baseline_ops = baseline.get("ops_per_sec") or 0.0
        baseline_p99 = baseline_summary.get("p99_ms") or 0.0
        ops_delta = _delta_pct(result.ops_per_sec, baseline_ops)
        p99_delta = _delta_pct(summary["p99_ms"], baseline_p99)
        regression = False
        if threshold_pct is not None:
            if (ops_delta is not None
                    and ops_delta < -threshold_pct):
                regression = True
            if (p99_delta is not None
                    and p99_delta > threshold_pct):
                regression = True
        per_op = _per_op_deltas(
            result.per_op_summary,
            _per_op_or_none(baseline.get("per_op")))
        baseline_hists = _histograms_or_none(
            baseline.get("histograms_by_op"))
        entries.append({
            "name": result.name,
            "ops_per_sec": result.ops_per_sec,
            "baseline_ops_per_sec": baseline_ops,
            "ops_sec_delta_pct": ops_delta,
            "p99_ms": summary["p99_ms"],
            "baseline_p99_ms": baseline_p99,
            "p99_delta_pct": p99_delta,
            "errors": result.errors,
            "baseline_errors": _total_error_count(baseline),
            "verdict": _verdict(ops_delta, p99_delta, regression),
            "regression": regression,
            "per_op": per_op,
            # The best/worst picks are built from the entry's own
            # per-op rows, so the section cannot disagree with the
            # table just above it — and the Markdown view renders
            # from this same dict. Each pick also carries its op's
            # latency histogram from both runs, so the op that
            # moved most shows how its latency shape moved.
            "best_worst": _best_worst_per_op(
                per_op, result.per_op_histograms, baseline_hists),
            # A per-op histogram comparison table for every op
            # that ran — not just the best/worst picks — built
            # from the same per-op rows and the same histograms,
            # so an op that moved while another op moved more
            # still shows how its latency shape moved.
            "per_op_histogram_comparison":
                _per_op_histogram_comparison(
                    per_op, result.per_op_histograms, baseline_hists),
            "histograms_by_op": result.per_op_histograms,
            "baseline_histograms_by_op": baseline_hists,
            # Per-step sweep comparisons for every sweep kind this
            # run swept — one row per step, matched by step value,
            # with the current and baseline ops/sec and p99 and
            # the percentage change of each — built by the shared
            # helper above from the entry's own sweep lists, so
            # the JSON and Markdown views cannot disagree. A run
            # that swept nothing carries {} here.
            "sweeps": _sweep_comparison(result, baseline),
        })
    differences = workload_differences(
        current_workload, baseline_doc.get("workload"))
    return {
        "file": baseline_path,
        "source": source,
        "baseline_generated": baseline_doc.get("generated"),
        "baseline_command": baseline_doc.get("command"),
        "workload_matches": not differences,
        "workload_differences": differences,
        "threshold_pct": threshold_pct,
        "entries": entries,
        "unmatched_baseline": sorted(baseline_results),
        "unmatched_current": unmatched_current,
        "regressions": sum(1 for e in entries if e["regression"]),
    }


def write_comparison_json(path, comparison):
    """Write a comparison as standalone JSON to ``path``.

    ``comparison`` is the dict :func:`compare_results` returns —
    the same one the run's JSON report carries under
    ``comparison`` — so the file cannot disagree with the
    report: same entries, same per-op deltas, same per-op
    histograms of both runs, same workload-match verdict, same
    regression flags. A history baseline recorded before 0.43.0
    carries no per-op histograms, and a baseline recorded
    before 0.22.0 carries no per-op stats, so those fields
    read exactly as they do in the report (``None`` histograms,
    per-op deltas with ``None`` baseline fields) instead of
    being filled in here.

    Creates the parent directory when needed. Returns the
    comparison dict.
    """
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(comparison, f, indent=2)
        f.write("\n")
    return comparison


def format_verdict(entry, threshold_pct=None):
    """Human-readable verdict line for one comparison entry.

    E.g. ``cinder: faster — ops/sec +12.3%, p99 -4.1%, errors
    now 0, prev 0`` or ``cinder: regression — ops/sec -8.0%,
    errors now 3, prev 0 (beyond the 5% threshold)``. The
    error totals are the entry's own ``errors`` /
    ``baseline_errors`` — the same totals the Markdown main
    comparison table and the JSON entry carry, formatted by
    the same helper, so the terminal line cannot disagree
    with them and a run that got faster while failing more
    does not read as a pure win on stdout either. A side
    with no numeric count (a baseline recorded before error
    tracking, a hand-made count that is not a number, or an
    entry built before the totals were kept) reads n/a on
    that side, not a fabricated 0. The totals are shown for
    context only: they do not change the verdict or the
    regression gate, which still judge ops/sec and p99 alone.
    """
    ops_delta = entry["ops_sec_delta_pct"]
    p99_delta = entry["p99_delta_pct"]
    ops_text = (f"{ops_delta:+.1f}%"
                if ops_delta is not None else "n/a")
    p99_text = (f"{p99_delta:+.1f}%"
                if p99_delta is not None else "n/a")
    errors_text = (
        f"errors now {_fmt_error_count(entry.get('errors'))}, "
        f"prev {_fmt_error_count(entry.get('baseline_errors'))}")
    if entry["regression"]:
        reasons = []
        threshold = threshold_pct
        if (ops_delta is not None and threshold is not None
                and ops_delta < -threshold):
            reasons.append(f"ops/sec {ops_delta:+.1f}%")
        if (p99_delta is not None and threshold is not None
                and p99_delta > threshold):
            reasons.append(f"p99 {p99_delta:+.1f}%")
        detail = ", ".join(reasons) or (
            f"ops/sec {ops_text}, p99 {p99_text}")
        return (f"{entry['name']}: regression — {detail}, "
                f"{errors_text} "
                f"(beyond the {threshold:g}% threshold)")
    return (f"{entry['name']}: {entry['verdict']} — "
            f"ops/sec {ops_text}, p99 {p99_text}, {errors_text}")
