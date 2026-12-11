"""Run history: record benchmark runs and show the ops/sec trend.

Every run recorded with ``--history`` appends one JSON record per
backend to a JSONL file (default ``~/.kvbench/history.jsonl``), so
later runs can be compared against earlier ones on the same machine
and workload. ``--show-history`` prints the most recent entries as
a table with the ops/sec change versus the previous run of the same
backend, so a regression — or a cinder speedup — reads at a glance.

Records are plain JSON lines; a corrupt line is skipped on load
rather than failing the whole history, so a half-written file never
blocks the trend view. ``--trend`` renders the same history as an
ops/sec-over-time chart per backend, with a sparkline and the
change versus the previous run, and since 0.22.0 each record also
carries per-op throughput and latency, so the trend view tracks
SET, GET, INCR and DEL separately — a slow write no longer hides
inside the overall ops/sec. ``--best-worst`` picks the best and
worst runs per backend (and per operation) out of the same
history, with the spread between them, so a backend whose
throughput swings run to run reads at a glance. Since 0.43.0
each record also carries its per-operation latency histograms,
so the best/worst view shows each picked run's latency shape —
the best and worst runs' full per-op maps, and each per-op
pick's own buckets — drawn with the same shared helper as the
single-run report, so the views cannot disagree. Since 0.44.0
the trend view shows each backend's latest run's per-operation
latency histograms too, drawn with the same shared helper, so
a p99 move in the trend names the op whose latency shape moved.
Since 0.45.0 the trend view also compares the first and last
runs' per-operation latency histograms — a per-op table of the
p50/p99 shift and the bucket drift, plus the first run's
histogram block drawn with the same shared helper next to the
latest run's — so a p99 move in the trend shows how each op's
latency shape moved between the first and last runs. Since
0.46.0 the best/worst view compares the best and worst runs'
per-operation latency histograms the same way — the same
per-op table, built from the same shared rows, so the two
views cannot disagree — so a p99 move between the runs shows
how each op's latency shape moved.
Since 0.37.0
each record also carries its sweep steps — one ops/sec and p99
per keyspace size, client count, value size and pipeline depth —
so the trend view tracks every sweep step on its own, and a step's
throughput is only ever compared with the same step in other
runs. Since 0.49.0 each recorded step also carries its
per-operation latency histograms, so the trend view shows each
step's latency shape — the same log-spaced buckets per operation
as the main run's ``histograms_by_op`` — not just its p99.
Since 0.50.0 the best/worst view shows the same per-step
treatment — each sweep step's best and worst runs by the step's
own ops/sec, with the step's per-op latency histograms from
both runs — so a step's spread reads the same way in both
views. Since 0.51.0 the ``--best-worst-json`` output carries
the same per-step sections under each backend's ``sweeps`` —
the step's best and worst runs, the deltas, and the step's
per-op histograms from both runs — so a script reading the
JSON sees what the Markdown table shows. Since 0.52.0 each
per-step section also carries the step's per-op histogram
comparison between its best and worst runs — each op's p50/p99
in the two steps, the p99 change, and the bucket drift — in
both the Markdown and JSON views, built from the same shared
rows, so the views cannot disagree; a step record carries no
per-op percentile fields, so the step's p50/p99 are read off
its histogram buckets.
Since 0.53.0 ``--trend-json`` writes the same trend as JSON —
the runs table, sparkline and first-to-last change per backend,
the per-op sections, the latest run's per-op histograms and the
first-to-last histogram comparison — with the same per-sweep-step
sections ``--best-worst-json`` carries, built from the same
shared helper, so a script can read the trend without parsing
the Markdown chart. Since 0.54.0 the trend JSON also carries
each sweep step's own trend section — the step's runs table,
sparkline and first-to-last change in ops/sec and in p99, and
the step's per-op histograms from the latest run that recorded
it — the same per-step trend sections the Markdown chart
renders, built from the same shared helper, so the JSON and
Markdown views cannot disagree. Since 0.55.0 each per-op
section in the trend JSON also carries its own first-to-last
per-op histogram comparison — that op's p50/p99 in the first
and last runs that ran it, the p99 change, and the bucket
drift — built from the same shared rows as the overall
first-to-last comparison, so the per-op numbers agree with the
overall table's row for that op.
Since 0.62.0 each sweep-step trend section also carries its own
first-to-last per-op histogram comparison — each op's p50/p99
in the first and last runs that recorded the step, the p99
change, and the bucket drift — in both the Markdown chart and
under ``histogram_comparison`` in each trend-JSON
``sweep_trends`` entry, built from the same shared sweep-step
rows the best/worst view already uses, so the two views cannot
disagree. Since 0.63.0 each sweep-step trend section also
carries the first run's per-op histogram block next to the
comparison table — drawn with the same shared helper as the
latest run's block, so the two shapes can be read side by
side — and the trend JSON carries the same first run's
histograms under ``first_histograms_by_op`` in each
``sweep_trends`` entry. Since 0.64.0 each per-op trend
section also carries the first run's per-op histogram block
for that op next to its comparison table — drawn with the
same shared helper as the latest run's block, so that op's
two shapes can be read side by side — and the trend JSON
carries the same first run's histograms under
``first_histograms_by_op`` in each ``per_op`` section.
Since 0.65.0 each per-op best/worst section also carries its
own per-op histogram comparison — that op's p50/p99 in its
worst and best runs, the p99 change, and the bucket drift —
in both the Markdown and JSON views, built from the same
shared rows as the overall comparison, so the per-op numbers
agree with the overall table's row for that op.
Since 0.78.0 each per-step section in the best/worst view also
carries the same pick per operation type that ran in the step —
each op's best and worst runs by that op's step ops/sec, with
the op's histogram for its own picks and the op's own
histogram comparison — in both the Markdown and JSON views,
built from the same shared picks, so the two views cannot
disagree. A step record carries no per-op ops/sec, so each
op's ops/sec is its histogram sample count over the step's
elapsed time (step ops over step ops/sec).
Since 0.79.0 each sweep-step trend section also carries the
same pick per operation type that ran in the step — each op's
best and worst runs by that op's step ops/sec, with the
percentage changes between them — in both the Markdown chart
and under ``per_op`` in each trend-JSON ``sweep_trends``
entry, built from the same shared picks, so the two views
cannot disagree. A step with no usable histograms carries no
per-op picks at all.
Since 0.80.0 each of those per-op picks also carries its own
best-vs-worst histogram comparison — that op's p50/p99 in its
worst and best runs' steps, the p99 change, and the bucket
drift — in both the Markdown chart and under
``histogram_comparison`` on each ``per_op`` pick, built from
the same shared helper the best/worst view uses for the same
op's step comparison, so the two views cannot disagree.
Since 0.81.0 each sweep-step trend section's per-op picks also
draw their best and worst runs' histogram blocks in the
Markdown chart — the op's bucket list for its own best and
worst runs, drawn with the same shared helper the best/worst
view draws them with, so the shape behind the comparison
numbers reads as bars as well as numbers; the trend JSON
already carried those bucket lists under ``histogram`` on each
pick since 0.79.0, so no JSON change was needed.
Since 0.82.0 each overall per-op trend section also carries
the same pick — each op's own best and worst runs by that
op's ops/sec, with the percentage changes between them and
the op's histogram bucket list on each pick — in both the
Markdown chart and under ``best_worst`` on each trend-JSON
``per_op`` section, built from the same shared picks, so the
two views cannot disagree and an op whose throughput swung
mid-window still names the runs that swung it; the Markdown
draws each pick's best and worst runs' histogram blocks next
to the op's first-to-last comparison, like the sweep-step
per-op sections draw them since 0.81.0, and the
first-to-last table and blocks stay as they are.
Since 0.100.0 the whole-run trend and best/worst histogram
comparison rows also carry each side's per-op error count
(``errors_from``/``errors_to``) from the picked runs' own
``per_op`` entries — the same counts those views' per-op
delta tables show, so the two tables cannot disagree — in
both the Markdown and JSON views, overall and per op; a run
recorded before 0.92.0 carries no counts and reads n/a on
that side. Since 0.101.0 the trend runs table and the
best/worst overall table also carry each run's total error
count (``errors`` in the JSON views) from the record's own
``errors`` field — the same count ``--show-history`` shows —
so a run that got faster while failing more no longer reads
as a pure win there; a record with no numeric count reads
n/a (null in JSON), not a fabricated 0. Since 0.102.0 the
sweep-step trend runs tables and best/worst step tables carry
the same total for the step, summed from its per-op counts
under ``errors_by_op`` (since 0.95.0) — a step record carries
no total of its own — in both the Markdown and JSON views; a
step recorded before 0.95.0, or one whose counts are not all
numbers, reads n/a (null in JSON) on that side. Since 0.103.0
the overall per-op trend runs tables and per-op best/worst
tables carry that op's own error count the same way, from
each run's ``per_op`` entry (since 0.92.0), in both the
Markdown and JSON views — the trend sections' embedded
best/worst picks and the standalone best/worst view alike;
a run recorded before 0.92.0 carries no count and reads n/a
(null in JSON) on that side.
"""

import json
import os
import tempfile
from datetime import datetime, timezone

from . import __version__
from .report import _bucket_drift, _histogram_comparison_rows_from, \
    _histogram_comparison_table_lines, _histogram_percentile, \
    _histograms_or_none, _histogram_or_none, _per_op_delta_table_lines, \
    _per_op_error_count, _per_op_histogram_block

DEFAULT_HISTORY_FILE = os.path.join(
    os.path.expanduser("~"), ".kvbench", "history.jsonl"
)

# Workload settings that have to match for a comparison to be
# apples-to-apples. Compared key by key; a difference is reported
# by name, not as a hard failure. This is the same key set
# ``kvbench.compare.workload_differences`` uses, so the best/worst
# workload filter and the --compare-same-workload filter agree.
_WORKLOAD_KEYS = (
    "ops",
    "duration_s",
    "clients",
    "keys",
    "value_size",
    "mix",
    "mix_label",
    "seed",
    "pipeline",
    "distribution",
    "zipf_skew",
)


def workload_matches(record_workload, reference_workload):
    """Whether a recorded run's workload matches a reference one.

    True when every compared setting is equal. A record with no
    workload dict never matches — it measured something unknown,
    so it cannot be an apples-to-apples comparison.
    """
    if not isinstance(record_workload, dict):
        return False
    if not isinstance(reference_workload, dict):
        return False
    return all(record_workload.get(key) == reference_workload.get(key)
               for key in _WORKLOAD_KEYS)


def _workload_record(workload):
    record = {
        "ops": (None if workload.duration_s is not None
                else workload.ops),
        "duration_s": workload.duration_s,
        "clients": workload.clients,
        "keys": workload.keys,
        "value_size": workload.value_size,
        "mix": {
            "set": workload.set_weight,
            "get": workload.get_weight,
            "incr": workload.incr_weight,
            # "del" belongs here too: the recorded mix must match
            # the JSON report's (_workload_dict), or
            # --compare-same-workload never matches a recorded run
            # — the two dicts differ on this key alone. Records
            # written before 0.39.0 carry no "del" and still do not
            # match; new ones do.
            "del": workload.del_weight,
        },
        "mix_label": workload.mix_label or None,
        "seed": workload.seed,
        "pipeline": workload.pipeline,
        "distribution": workload.distribution,
        "zipf_skew": (workload.zipf_skew
                      if workload.distribution == "zipfian" else None),
    }
    if workload.workload_file is not None:
        # Only a run from a config file records it: a command-line
        # run keeps the old record shape exactly. The resolved
        # values are the fields above, so the run is reproducible
        # from this record even without the file.
        record["workload_file"] = workload.workload_file
    return record


def _sweeps_record(result):
    """A run's sweep steps in trend shape, or {} when no sweep ran.

    One trimmed entry per step — the step value (``keys``,
    ``clients``, ``value_size``, ``pipeline`` or ``mix``), ops,
    ops/sec, mean and p99, plus the step's per-operation latency
    histograms (``histograms_by_op`` — the same log-spaced buckets
    per operation as the main run's, so the trend view can show
    each step's latency shape, not just its p99) and the step's
    per-op error counts (``errors_by_op`` — an op that failed
    every attempt in the step has no histogram, so its per-op
    row is built from this count instead) —
    per sweep kind that ran, keyed ``keyspace`` / ``clients`` /
    ``value_size`` / ``pipeline`` / ``mix``. The repeat detail
    stays in the JSON report; the trend only needs ops/sec, p99
    and the per-op histograms per step, the same numbers the
    overall trend tracks per run, so a sweep step's ops/sec at
    100 keys is only ever compared with the same step in other
    runs. A step that carries no ``histograms_by_op`` key — a
    hand-built result, or a run recorded before 0.49.0 —
    records none, and the trend renders a note naming that
    instead of a histogram block.
    """
    sweeps = {}
    for kind, steps, step_key in (
            ("keyspace", result.sweep, "keys"),
            ("clients", result.client_sweep, "clients"),
            ("value_size", result.value_sweep, "value_size"),
            ("pipeline", result.pipeline_sweep, "pipeline"),
            ("mix", result.mix_sweep, "mix")):
        entries = []
        for step in steps:
            entry = {step_key: step[step_key],
                     "ops": step["ops"],
                     "ops_per_sec": step["ops_per_sec"],
                     "mean_ms": step["mean_ms"],
                     "p99_ms": step["p99_ms"]}
            if "histograms_by_op" in step:
                entry["histograms_by_op"] = step["histograms_by_op"]
            if "errors_by_op" in step:
                entry["errors_by_op"] = step["errors_by_op"]
            entries.append(entry)
        if entries:
            sweeps[kind] = entries
    return sweeps


def build_record(result, workload, command_line):
    """Build one history record for a single backend result."""
    summary = result.summary
    record = {
        "tool": "kvbench",
        "version": __version__,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "command": command_line,
        "backend": result.name,
        "ops": result.ops,
        "elapsed_s": result.elapsed_s,
        "ops_per_sec": result.ops_per_sec,
        "mean_ms": summary["mean_ms"],
        "p50_ms": summary["p50_ms"],
        "p95_ms": summary["p95_ms"],
        "p99_ms": summary["p99_ms"],
        "errors": result.errors,
        # Per-op throughput and latency, so the trend view can track
        # each operation type on its own: a SET regression hides
        # inside the overall ops/sec when GETs dominate the mix.
        # Ops that never ran are left out, so a read-only mix
        # records GET alone; an op whose attempts all failed is
        # carried with 0 ops, 0 ops/sec, null latencies and its
        # error count (records since 0.94.0), so its failure is
        # visible per-op instead of only in the run's total.
        # Records written before 0.22.0 have no "per_op" key at
        # all, and the trend view skips those runs for the per-op
        # sections instead of failing.
        "per_op": {
            op: {
                "ops": entry["count"],
                "ops_per_sec": entry["ops_per_sec"],
                "mean_ms": entry["mean_ms"],
                "p50_ms": entry["p50_ms"],
                "p95_ms": entry["p95_ms"],
                "p99_ms": entry["p99_ms"],
                # The op's failed attempts, so a history record
                # shows which op failed instead of only a total;
                # records written before 0.92.0 carry no "errors"
                # key, and readers treat a missing key as 0.
                "errors": entry.get("errors", 0),
            }
            for op, entry in result.per_op_summary.items()
        },
        # Per-operation latency histograms — the same log-spaced
        # buckets per operation that ran as the JSON report's
        # ``histograms_by_op`` — so the best/worst view can show
        # each picked run's latency shape, not just its p99.
        # Records written before 0.43.0 carry no
        # "histograms_by_op" key at all, and the best/worst view
        # renders no histogram blocks for those runs instead of
        # failing.
        "histograms_by_op": result.per_op_histograms,
        "workload": _workload_record(workload),
    }
    # Sweep steps, so the trend view can track each step over
    # time: a keyspace step's ops/sec at 100 keys is only
    # comparable with the same step in other runs. Only the
    # numbers the trend needs are kept — ops, ops/sec, mean and
    # p99 — not the per-op histograms or repeat detail, which
    # already live in the JSON report. Only kinds that ran are
    # recorded, so a run with no sweep keeps the old record shape
    # exactly; records written before 0.37.0 carry no "sweeps"
    # key at all, and the trend view skips those runs for the
    # sweep sections instead of failing.
    sweeps = _sweeps_record(result)
    if sweeps:
        record["sweeps"] = sweeps
    return record


def record_run(path, results, workload, command_line):
    """Append one record per result to the history file at ``path``.

    Creates the parent directory when needed. Returns the number of
    records written.
    """
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        for result in results:
            f.write(json.dumps(
                build_record(result, workload, command_line)) + "\n")
    return len(results)


def load_history(path):
    """Load history records from ``path``, oldest first.

    Returns [] when the file does not exist. A line that is not
    valid JSON, or not a JSON object, is skipped instead of failing
    the load.
    """
    if not os.path.exists(path):
        return []
    entries = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(record, dict) and "backend" in record:
                entries.append(record)
    return entries


def _ops_sec_delta(entry, previous):
    """Ops/sec change of ``entry`` versus ``previous`` (same backend).

    Returns a string such as ``+3.2%`` or ``-12.5%``, or ``-`` when
    there is no previous run to compare against.
    """
    if previous is None:
        return "-"
    prev = previous.get("ops_per_sec")
    current = entry.get("ops_per_sec")
    # A hand-made record may carry a non-numeric ops/sec — a
    # string reads truthy, so the arithmetic below would crash
    # the whole chart on it; it reads as no delta instead.
    if (not isinstance(prev, (int, float))
            or not isinstance(current, (int, float))
            or not prev or not current):
        return "-"
    change = (current - prev) / prev * 100
    return f"{change:+.1f}%"


def _total_error_count(entry):
    """A run record's total error count, or None when unknown.

    History records carry the count under ``errors`` (the same
    field ``--show-history`` shows). A record with no numeric
    count — a hand-made record, or one whose count is not a
    number — reads None, not 0: the count is unknown, not zero,
    like the per-op counts since 0.92.0.
    """
    errors = entry.get("errors") if isinstance(entry, dict) else None
    if isinstance(errors, bool) or not isinstance(errors, (int, float)):
        return None
    return errors


def _sweep_step_total_error_count(step):
    """A sweep step's total error count, or None when unknown.

    A step record carries no total of its own; its per-op
    counts under ``errors_by_op`` (since 0.95.0) sum to one —
    an empty mapping is a step that failed nothing, so 0. A
    step recorded before 0.95.0 carries no counts at all, and
    a hand-made step may carry something else entirely or a
    count that is not a number: both read None, not 0 — the
    total is unknown, not zero, like the run total since
    0.101.0.
    """
    errors_by_op = (step.get("errors_by_op")
                    if isinstance(step, dict) else None)
    if not isinstance(errors_by_op, dict):
        return None
    total = 0
    for count in errors_by_op.values():
        if isinstance(count, bool) or not isinstance(count, (int, float)):
            return None
        total += count
    return total


def _fmt_error_count(errors):
    """A total error count for a Markdown table, or n/a."""
    return f"{errors:,}" if isinstance(errors, (int, float)) \
        and not isinstance(errors, bool) else "n/a"


def _sparkline(values):
    """Render a list of numbers as a Unicode block sparkline.

    ``▁`` is the lowest value, ``█`` the highest, oldest first.
    A single value, or values that are all equal, render as the
    middle block — there is no trend to show, only a level.
    """
    if not values:
        return "-"
    blocks = "▁▂▃▄▅▆▇█"
    low, high = min(values), max(values)
    if high == low:
        return "▅" * len(values)
    span = high - low
    return "".join(
        blocks[min(7, int((v - low) / span * 7 + 0.5))]
        for v in values)


def _p99_first_last_line(label, p99_values):
    """A p99 first-to-last change line, or None.

    ``label`` is the text before "first → last" — "p99" for the
    overall trend, "SET p99" for a per-op section, "Keyspace sweep
    — 100 keys p99" for a sweep step — and ``p99_values`` the
    recorded p99s in window order (oldest first). Fewer than two
    values means there is no change to report: a single run, or
    runs whose recorded p99 is missing, show no line. One helper
    formats the line for every trend section, so the overall,
    per-op and sweep-step views cannot disagree.
    """
    if len(p99_values) < 2:
        return None
    first, last = p99_values[0], p99_values[-1]
    change = (last - first) / first * 100 if first else 0.0
    return (f"{label} first → last: {first:.3f} → {last:.3f} ms "
            f"({change:+.1f}%)")


def _per_op_trend_lines(runs, window):
    """Per-operation trend sections for one backend.

    ``runs`` are all recorded runs of the backend (oldest first),
    ``window`` the most recent ones being rendered. Each operation
    type that ran gets its own table — ops/sec, the change versus
    the previous run of this backend that ran the same op, p99
    and that op's error count alongside (n/a for a run recorded
    before 0.92.0) — plus a sparkline and the first-to-last change in ops/sec and
    in p99, and a per-op histogram comparison table for that op —
    its p50/p99 in the first and last runs that ran it, the p99
    change and the bucket drift — built from the same shared rows
    the trend JSON carries for the op, so the chart and the JSON
    cannot disagree — followed by the first run's per-op histogram
    block for that op, drawn with the same shared helper as the
    latest run's block, so that op's two shapes can be read side
    by side next to its comparison, and by the same best/worst
    table per operation type — each op's own best and worst runs
    by that op's ops/sec, with the percentage changes between
    them, built from the same shared picks the trend JSON carries
    for the op, so an op whose throughput swung mid-window still
    names the runs that swung it — each op's table followed by
    that op's best and worst runs' histogram blocks, drawn with
    the same shared helper the best/worst view draws them with,
    so the shape behind the comparison numbers reads as bars as
    well as numbers, and by that op's own best-vs-worst histogram
    comparison table — its p50/p99 in its worst and best runs,
    the p99 change and the bucket drift, built from the same
    shared helper the trend JSON carries for the op, so the
    numbers agree with the JSON and with the overall
    comparison's row for the op — or a note naming why there is
    none. Runs recorded before 0.22.0
    carry no ``per_op`` data and are skipped for these sections;
    an op that never ran in the window gets no section at all.
    """
    lines = []
    picks = _trend_per_op_picks(window)
    for op in ("SET", "GET", "INCR", "DEL"):
        # The delta is against the previous run that actually ran
        # this op, scanning all runs so a run outside the window
        # still counts as the previous one — the same rule the
        # overall table uses.
        previous_by_id = {}
        previous = None
        for entry in runs:
            op_entry = (entry.get("per_op") or {}).get(op)
            if op_entry is None:
                previous_by_id[id(entry)] = None
                continue
            previous_by_id[id(entry)] = _ops_sec_delta(op_entry, previous)
            previous = op_entry
        values = [
            (entry.get("per_op") or {}).get(op, {}).get("ops_per_sec")
            for entry in window
        ]
        values = [v for v in values if isinstance(v, (int, float))]
        if not values:
            continue
        lines.append(f"#### {op} ops/sec trend")
        lines.append("")
        lines.append("| Time (UTC) | Ops/sec | Ops/sec vs prev | "
                     "p99 (ms) | Errors |")
        lines.append("| --- | ---: | ---: | ---: | ---: |")
        for entry in reversed(window):
            op_entry = (entry.get("per_op") or {}).get(op)
            if op_entry is None:
                continue
            timestamp = entry.get("timestamp", "")[:19].replace("T", " ")
            ops_sec = op_entry.get("ops_per_sec")
            ops_cell = (f"{ops_sec:,.0f}"
                        if isinstance(ops_sec, (int, float)) else "-")
            p99 = op_entry.get("p99_ms")
            p99_cell = (f"{p99:.3f}"
                        if isinstance(p99, (int, float)) else "-")
            lines.append(
                f"| {timestamp} | {ops_cell} | "
                f"{previous_by_id[id(entry)]} | {p99_cell} | "
                f"{_fmt_error_count(_total_error_count(op_entry))} |"
            )
        lines.append("")
        lines.append(
            f"{op} trend (oldest → newest): {_sparkline(values)}")
        if len(values) >= 2:
            first, last = values[0], values[-1]
            change = (last - first) / first * 100 if first else 0.0
            lines.append(
                f"{op} first → last: {first:,.0f} → {last:,.0f} "
                f"ops/sec ({change:+.1f}%)")
        # The p99 first-to-last change, alongside the ops/sec one:
        # an op whose tail crept up reads at a glance even when
        # its throughput moved the other way. A run that never
        # ran the op, or one whose recorded p99 is missing, is
        # skipped, like a run with no recorded ops/sec.
        p99_values = []
        for entry in window:
            op_entry = (entry.get("per_op") or {}).get(op)
            if op_entry is None:
                continue
            p99 = op_entry.get("p99_ms")
            if isinstance(p99, (int, float)):
                p99_values.append(p99)
        line = _p99_first_last_line(f"{op} p99", p99_values)
        if line is not None:
            lines.append(line)
        # The per-op histogram comparison — this op's p50/p99 in
        # the first and last runs in the window that ran it, the
        # p99 change and the bucket drift, from the same shared
        # rows the trend JSON carries for this op, so the chart's
        # numbers agree with the JSON and with the overall
        # table's row for the op. When there is nothing to
        # compare — a single run ran the op, or a run recorded
        # before 0.43.0, with no per-op latencies, or with
        # malformed histograms — a note names the reason
        # instead of a table.
        op_runs = [entry for entry in window
                   if (entry.get("per_op") or {}).get(op) is not None]
        comparison = _trend_per_op_histogram_comparison(
            op_runs[0], op_runs[-1], op)
        if comparison["rows"] is None:
            lines.extend(f"- {note}" for note in comparison["notes"])
        else:
            lines.extend(_histogram_comparison_table_lines(
                f"#### {op} histogram comparison — first vs last run",
                "first", "last", comparison["rows"]))
            # The first run's shape for this op, next to the
            # comparison table — drawn with the same shared
            # helper as the latest run's block, so the two
            # shapes can be read side by side. The comparison
            # rendered, so both runs carry usable histograms;
            # the op may still be missing from the first run's
            # map — it ran only in the last run — in which case
            # there is no first shape to draw. The table's
            # trailing blank line stays, so the block's heading
            # does not run into the last table row.
            first_entry = op_runs[0]
            first_clean = _histograms_or_none(
                first_entry.get("histograms_by_op"))
            if first_clean is not None and op in first_clean:
                first_ts = first_entry.get(
                    "timestamp", "")[:19].replace("T", " ")
                lines.extend(_per_op_histogram_block(
                    f"#### {op} per-op latency histogram — "
                    f"first run ({first_ts})",
                    {op: first_clean[op]}))
        # The same best/worst picks for this op — its own best
        # and worst runs by the op's ops/sec, with the percentage
        # changes between them — built from the same shared picks
        # the trend JSON carries for the op, so the two views
        # cannot disagree and an op whose throughput swung
        # mid-window still names the runs that swung it — each
        # followed by that op's best and worst runs' histogram
        # blocks, drawn with the same shared helper the
        # best/worst view draws them with, so the shape behind
        # the comparison numbers reads as bars as well as
        # numbers, best first, then worst. A pick with no bucket
        # list draws no block; the picks exist whenever the op
        # ran, so a run recorded before 0.43.0 simply shows its
        # table with no block for that pick. The first-to-last
        # table and blocks above stay as they are. The blocks
        # are followed by that op's own best-vs-worst histogram
        # comparison — its p50/p99 in its worst and best runs,
        # the p99 change and the bucket drift, from the same
        # shared helper the best/worst view and the trend JSON
        # carry for the op, so the table's numbers agree with
        # the JSON and with the overall comparison's row for
        # the op — or a note naming why there is none.
        pick = picks.get(op)
        if pick is not None:
            (op_best, op_worst, op_ops_delta, op_p99_delta,
             _op_best_entry, _op_worst_entry,
             op_comparison) = pick
            lines.extend(_best_worst_lines(
                f"{op} — best vs worst run",
                op_best, op_worst, op_ops_delta, op_p99_delta))
            for pick_label, op_numbers in (
                    ("best", op_best), ("worst", op_worst)):
                histogram = op_numbers.get("histogram")
                if histogram is None:
                    continue
                lines.extend(_per_op_histogram_block(
                    f"#### {op} — latency histogram "
                    f"({pick_label} run)",
                    {op: histogram}))
            if op_comparison["rows"] is not None:
                lines.extend(_histogram_comparison_table_lines(
                    f"#### {op} histogram comparison — best vs "
                    "worst run",
                    "worst", "best", op_comparison["rows"]))
            else:
                for note in op_comparison["notes"]:
                    lines.append(f"- {note}")
                lines.append("")
        lines.append("")
    return lines


# (history key, step key, section label, step unit) for the five
# sweep kinds, in the order the report renders their sections.
# The mix kind's step value is a "READ:WRITE" string, not a number,
# so the trend renders it as e.g. "90:10 read:write" instead of
# "90,10 read:write".
_SWEEP_KINDS = (
    ("keyspace", "keys", "Keyspace sweep", "keys"),
    ("clients", "clients", "Client sweep", "clients"),
    ("value_size", "value_size", "Value size sweep", "byte values"),
    ("pipeline", "pipeline", "Pipeline sweep", "commands"),
    ("mix", "mix", "Mix sweep", "read:write"),
)


def _sweep_step_entry(entry, kind, step_key, step_value):
    """The recorded step of one sweep kind/value in ``entry``, or None.

    A run that ran no sweep of that kind — or ran it at other step
    values — has no entry for this step, so it is skipped for this
    section instead of inventing one.
    """
    for step in (entry.get("sweeps") or {}).get(kind, []):
        if isinstance(step, dict) and step.get(step_key) == step_value:
            return step
    return None


def _sweep_step_histograms(step):
    """A sweep step's cleaned per-op histograms, or the reason there are none.

    Returns (histograms, reason): ``histograms`` is the cleaned
    per-op mapping when the step carries valid bucket lists,
    else None; ``reason`` is None then, or one of
    ``"before-0.49"``, ``"no-latencies"``, ``"malformed"`` naming
    why the step carries no drawable histograms — a step
    recorded before 0.49.0 carries no ``histograms_by_op`` key
    at all, a step recorded with no per-op latencies carries an
    empty mapping, and a hand-made history file may carry
    something else entirely. Both the Markdown and JSON views
    build their notes from this one helper, so the two views
    cannot disagree about why a step has no histograms.
    """
    histograms = step.get("histograms_by_op")
    if histograms is None:
        return None, "before-0.49"
    cleaned = _histograms_or_none(histograms)
    if cleaned is not None:
        return cleaned, None
    if not histograms:
        return None, "no-latencies"
    return None, "malformed"


_SWEEP_STEP_HISTOGRAM_REASONS = {
    "before-0.49": "this step was recorded before 0.49.0, so it "
                   "carries no per-op histograms.",
    "no-latencies": "this step recorded no per-op latencies, so "
                    "there are no histograms to show.",
    "malformed": "the recorded per-op histograms for this step "
                 "are malformed, so no histograms are shown.",
}


def _sweep_step_histogram_block(label, step_label, entry, step, pick):
    """Per-op latency histogram block for one sweep step of one run, or a note.

    ``pick`` names which run the step comes from — "latest" for
    the trend view, "best" or "worst" for the best/worst view —
    so the heading and the note name the run instead of leaving
    two blocks (or two notes) for one step indistinguishable.
    The block is drawn with the same shared helper the latest
    run's block and the single-run report use, so the views
    cannot disagree. A step recorded before 0.49.0 carries no
    ``histograms_by_op`` key at all; a step recorded with no
    per-op latencies carries an empty mapping; a hand-made
    history file may carry something else entirely — each
    renders a note naming the reason instead of a block, so the
    views never crash on a record shape they cannot draw. The
    returned lines carry no trailing blank line; the caller
    adds the section separator.
    """
    timestamp = entry.get("timestamp", "")[:19].replace("T", " ")
    heading = (f"#### {label} — {step_label} — per-op latency "
               f"histogram — {pick} run ({timestamp})")
    context = f"{label} — {step_label} ({pick} run, {timestamp})"
    cleaned, reason = _sweep_step_histograms(step)
    if cleaned is not None:
        block = _per_op_histogram_block(heading, cleaned)
        while block and block[-1] == "":
            block.pop()
        return block
    return [
        f"- {context}: {_SWEEP_STEP_HISTOGRAM_REASONS[reason]}",
    ]


def _sweep_step_histogram_lines(label, step_label, window, kind,
                                step_key, step_value):
    """Per-op latency histogram block for one sweep step, or a note.

    ``window`` is the trend window (oldest first); the block shows
    the latest run in it that recorded this step, so a step that
    stopped running still shows the shape it last measured
    instead of nothing. The block is drawn with the same shared
    helper the latest run's block and the single-run report use,
    so the views cannot disagree. A step recorded before 0.49.0
    carries no ``histograms_by_op`` key at all; a step recorded
    with no per-op latencies carries an empty mapping; a
    hand-made history file may carry something else entirely —
    each renders a note naming the reason instead of a block, so
    the trend never crashes on a record shape it cannot draw.
    The returned lines carry no trailing blank line; the caller
    adds the section separator.
    """
    latest = None
    latest_step = None
    for entry in reversed(window):
        step = _sweep_step_entry(entry, kind, step_key, step_value)
        if step is not None:
            latest = entry
            latest_step = step
            break
    if latest is None:
        return []
    return _sweep_step_histogram_block(
        label, step_label, latest, latest_step, "latest")


def _sweep_step_trend_comparison_lines(label, step_label, window,
                                       kind, step_key, step_value):
    """First-to-last per-op histogram comparison for one sweep step, or notes.

    ``window`` is the trend window (oldest first); the comparison
    runs between the first and last runs in it that recorded
    this step, so a step that stopped running still compares
    the shapes it last measured instead of nothing. The table
    is built from the same shared helper the trend JSON carries
    for this step, so the chart and the JSON cannot disagree —
    each op's p50/p99 in the first and last runs' steps, the
    p99 change, and the bucket drift, so a p99 move in the
    step shows how each op's latency shape moved between the
    first and last runs. The table is followed by the first
    run's per-op histogram block, drawn with the same shared
    helper as the latest run's block just above, so the two
    shapes can be read side by side next to the comparison
    table — like the overall trend's first-run block sits next
    to its comparison. A step recorded in only one run in
    the window, or a step recorded before 0.49.0, with no
    per-op latencies, or with malformed histograms, renders a
    note naming the reason instead of a table, and no first-run
    block — a single run's first shape is the latest run's
    block just above, so there is nothing more to show. The returned
    lines carry no trailing blank line; the caller adds the
    section separator.
    """
    step_runs = [entry for entry in window
                 if _sweep_step_entry(entry, kind, step_key,
                                      step_value) is not None]
    if not step_runs:
        return []
    first_entry, last_entry = step_runs[0], step_runs[-1]
    comparison = _trend_sweep_step_histogram_comparison(
        label, step_label, first_entry, last_entry,
        _sweep_step_entry(first_entry, kind, step_key, step_value),
        _sweep_step_entry(last_entry, kind, step_key, step_value))
    if comparison["rows"] is not None:
        lines = _histogram_comparison_table_lines(
            f"#### {label} — {step_label} — per-op histogram "
            "comparison — first vs last run",
            "first", "last", comparison["rows"])
        # The first run's shapes, next to the latest run's block
        # just above — the same shared helper draws both, so the
        # views cannot disagree. The comparison rendered, so
        # both runs carry usable histograms and the block draws
        # instead of a note. The table's trailing blank line
        # stays, so the block's heading does not run into the
        # last table row.
        lines.extend(_sweep_step_histogram_block(
            label, step_label, first_entry,
            _sweep_step_entry(first_entry, kind, step_key,
                              step_value),
            "first"))
        while lines and lines[-1] == "":
            lines.pop()
        return lines
    return [f"- {note}" for note in comparison["notes"]]


def _sweep_trend_lines(runs, window):
    """Per-sweep-step trend sections for one backend.

    ``runs`` are all recorded runs of the backend (oldest first),
    ``window`` the most recent ones being rendered. Each sweep step
    that ran — one keyspace size, one client count, one value size,
    one pipeline depth, one read:write ratio —
    gets its own table: ops/sec, the change versus the previous run
    that recorded the same step, p99 and the step's total error
    count alongside (summed from its per-op counts, n/a for a
    step recorded before 0.95.0), plus a sparkline and the
    first-to-last change in ops/sec and in p99. The table is the same shape as the
    overall and per-op trend tables, built from the same
    ``_ops_sec_delta`` and ``_sparkline`` helpers, so the views
    cannot disagree. Runs recorded before 0.37.0 carry no
    ``sweeps`` data and are skipped for these sections; a step
    that never ran in the window gets no section at all. Each
    section also ends with the step's per-operation latency
    histograms from the latest run that recorded it — drawn with
    the same shared helper as the latest run's block, so a p99
    move in a step names the op whose latency shape moved — or a
    note naming why there are none (recorded before 0.49.0, no
    per-op latencies, or malformed histograms) — and with the
    step's first-to-last per-op histogram comparison between
    the first and last runs that recorded it — each op's p50/p99
    in the two steps, the p99 change, and the bucket drift,
    built from the same shared helper the trend JSON carries for
    the step, so a p99 move in a step shows how each op's
    latency shape moved between the first and last runs — or a
    note naming why there is none (a step recorded in only one
    run in the window, or steps without usable histograms) —
    and with the first run's per-op histogram block next to the
    comparison table, drawn with the same shared helper as the
    latest run's block, so the two shapes can be read side by
    side — or no block, when there is no comparison to sit next
    to: a single run's first shape is the latest run's block just
    above, so there is nothing more to show — and with the same
    best-vs-worst table per operation type that ran in the step,
    each op's own best and worst runs by that op's step ops/sec,
    with the percentage changes between them, built from the
    same shared picks the trend JSON carries for the step, so a
    slow-write step that still won overall still shows up as
    the worst SET step — or no per-op tables, when the step
    carries no usable histograms — each op's table followed by
    that op's own best and worst runs' histogram blocks, drawn
    with the same shared helper the best/worst view draws them
    with, so the shape behind the comparison numbers reads as
    bars as well as numbers, and then by that op's own
    best-vs-worst histogram comparison, its
    p50/p99 in its worst and best runs' steps, the p99 change
    and the bucket drift, from the same shared helper the
    best/worst view and the trend JSON carry for the op, or a
    note naming why there is none — and with the step's
    per-op ops/sec and p99 deltas, first run that recorded
    the step to the last — one row per op that ran in the
    step, from the same shared helper the compare view and
    the trend JSON carry for the step, so a step whose
    throughput moved also shows which op moved — or no
    table, when the step was recorded in only one run in the
    window or a side carries no usable per-op numbers, both
    cases already named by the histogram comparison note
    above.
    """
    lines = []
    for kind, step_key, label, unit in _SWEEP_KINDS:
        steps = sorted({
            step.get(step_key)
            for entry in window
            for step in (entry.get("sweeps") or {}).get(kind, [])
            if isinstance(step, dict)
            and isinstance(step.get(step_key), (int, float, str))
        })
        for step_value in steps:
            # The delta is against the previous run that recorded
            # this same sweep step, scanning all runs so a run
            # outside the window still counts — the same rule the
            # overall and per-op tables use.
            previous_by_id = {}
            previous = None
            for entry in runs:
                step = _sweep_step_entry(entry, kind, step_key,
                                         step_value)
                if step is None:
                    previous_by_id[id(entry)] = None
                    continue
                previous_by_id[id(entry)] = _ops_sec_delta(step, previous)
                previous = step
            values = [
                _sweep_step_entry(entry, kind, step_key, step_value)
                for entry in window
            ]
            values = [step.get("ops_per_sec") for step in values
                      if step is not None
                      and isinstance(step.get("ops_per_sec"),
                                     (int, float))]
            if not values:
                continue
            if isinstance(step_value, str):
                # A mix ratio reads as "90:10 read:write", not
                # "90:10, read:write" — a string step value has no
                # thousands separator to apply.
                step_label = f"{step_value} {unit}"
            else:
                step_label = f"{step_value:,} {unit}"
            lines.append(
                f"#### {label} — {step_label} ops/sec trend")
            lines.append("")
            lines.append("| Time (UTC) | Ops/sec | Ops/sec vs prev | "
                         "p99 (ms) | Errors |")
            lines.append("| --- | ---: | ---: | ---: | ---: |")
            for entry in reversed(window):
                step = _sweep_step_entry(entry, kind, step_key,
                                         step_value)
                if step is None:
                    continue
                timestamp = entry.get("timestamp", "")[:19].replace(
                    "T", " ")
                ops_sec = step.get("ops_per_sec")
                ops_cell = (f"{ops_sec:,.0f}"
                            if isinstance(ops_sec, (int, float)) else "-")
                p99 = step.get("p99_ms")
                p99_cell = (f"{p99:.3f}"
                            if isinstance(p99, (int, float)) else "-")
                errors_cell = _fmt_error_count(
                    _sweep_step_total_error_count(step))
                lines.append(
                    f"| {timestamp} | {ops_cell} | "
                    f"{previous_by_id[id(entry)]} | {p99_cell} | "
                    f"{errors_cell} |"
                )
            lines.append("")
            lines.append(
                f"{label} — {step_label} trend (oldest → newest): "
                f"{_sparkline(values)}")
            if len(values) >= 2:
                first, last = values[0], values[-1]
                change = (last - first) / first * 100 if first else 0.0
                lines.append(
                    f"{label} — {step_label} first → last: "
                    f"{first:,.0f} → {last:,.0f} "
                    f"ops/sec ({change:+.1f}%)")
            # The p99 first-to-last change, alongside the ops/sec
            # one: a step whose tail crept up reads at a glance
            # even when its throughput moved the other way. A
            # step with no recorded p99 is skipped, like a step
            # with no recorded ops/sec.
            p99_values = []
            for entry in window:
                step = _sweep_step_entry(entry, kind, step_key,
                                         step_value)
                if step is None:
                    continue
                p99 = step.get("p99_ms")
                if isinstance(p99, (int, float)):
                    p99_values.append(p99)
            line = _p99_first_last_line(
                f"{label} — {step_label} p99", p99_values)
            if line is not None:
                lines.append(line)
            # The step's per-op latency histograms from the latest
            # run that recorded it — the same shared helper as
            # the latest run's block — so a p99 move in the step
            # names the op whose latency shape moved.
            lines.extend(_sweep_step_histogram_lines(
                label, step_label, window, kind, step_key,
                step_value))
            # The step's first-to-last per-op histogram
            # comparison — each op's p50/p99 in the first and
            # last runs that recorded this step, the p99 change
            # and the bucket drift — built from the same shared
            # helper the trend JSON carries for this step, so a
            # p99 move in the step shows how each op's latency
            # shape moved between the first and last runs.
            lines.extend(_sweep_step_trend_comparison_lines(
                label, step_label, window, kind, step_key,
                step_value))
            # The same table per operation type that ran in the
            # step — each op's own best and worst runs by that
            # op's step ops/sec, so a slow-write step that
            # still won overall still shows up as the worst SET
            # step — built from the same shared picks the trend
            # JSON carries for the step, so the two views cannot
            # disagree. A step with no usable histograms
            # carries no per-op tables at all. Each op's table
            # is followed by that op's own histogram comparison
            # — its p50/p99 in its worst and best runs' steps,
            # the p99 change and the bucket drift, from the same
            # shared helper the best/worst view and the trend
            # JSON carry for the op, so the table's numbers
            # agree with the JSON and with the step
            # comparison's row for the op — or a note naming
            # why there is none.
            per_op = _trend_sweep_step_per_op_picks(
                window, kind, step_key, step_value)
            for op in ("SET", "GET", "INCR", "DEL"):
                pick = per_op.get(op)
                if pick is None:
                    continue
                (op_best, op_worst, op_ops_delta, op_p99_delta,
                 op_best_entry, op_worst_entry) = pick
                lines.extend(_best_worst_lines(
                    f"{label} — {step_label} — {op}",
                    op_best, op_worst, op_ops_delta, op_p99_delta))
                # That op's histogram for its own best and worst
                # runs — the per-op picks are independent of the
                # overall picks, so their shapes live here, not
                # in the step's overall blocks above — drawn
                # with the same shared helper the --best-worst
                # view draws them with, so the shape behind the
                # comparison numbers reads as bars as well as
                # numbers, best first, then worst. A pick with
                # no bucket list draws no block — an op whose
                # attempts all failed in the step has no shape
                # to draw, so its pick is a table row only.
                for pick_label, op_numbers in (
                        ("best", op_best), ("worst", op_worst)):
                    histogram = op_numbers.get("histogram")
                    if histogram is None:
                        continue
                    lines.extend(_per_op_histogram_block(
                        f"#### {label} — {step_label} — {op} — "
                        f"latency histogram ({pick_label} run)",
                        {op: histogram}))
                op_comparison = \
                    _best_worst_sweep_per_op_histogram_comparison(
                        label, step_label, op_best_entry,
                        op_worst_entry,
                        _sweep_step_entry(op_best_entry, kind,
                                          step_key, step_value),
                        _sweep_step_entry(op_worst_entry, kind,
                                          step_key, step_value),
                        op)
                if op_comparison["rows"] is not None:
                    lines.extend(_histogram_comparison_table_lines(
                        f"#### {label} — {step_label} — {op} "
                        "histogram comparison — best vs worst run",
                        "worst", "best", op_comparison["rows"]))
                else:
                    for note in op_comparison["notes"]:
                        lines.append(f"- {note}")
                    lines.append("")
            # The step's per-op ops/sec and p99 deltas, first
            # run that recorded the step to the last — one row
            # per op that ran in the step, from the same shared
            # helper the trend JSON carries for the step, so a
            # step whose throughput moved also shows which op
            # moved. A step recorded in only one run in the
            # window has no first-to-last to compare, and a
            # step with no usable per-op numbers carries no
            # table; both cases are already named by the
            # histogram comparison note above.
            step_runs = [entry for entry in window
                         if _sweep_step_entry(
                             entry, kind, step_key, step_value)
                         is not None]
            first_run, last_run = step_runs[0], step_runs[-1]
            deltas = _sweep_step_first_last_per_op_deltas(
                first_run, last_run,
                _sweep_step_entry(first_run, kind, step_key,
                                  step_value),
                _sweep_step_entry(last_run, kind, step_key,
                                  step_value))
            if deltas is not None:
                lines += _per_op_delta_table_lines(
                    f"{label} — {step_label} — per-op p99 / "
                    "ops-sec deltas (first → last)",
                    deltas,
                    current_label="last", baseline_label="first")
            lines.append("")
    return lines


def _latest_run_histograms(entry):
    """A trend run's cleaned per-op histograms, or the reason there are none.

    Returns (histograms, reason): ``histograms`` is the cleaned
    per-op mapping when the run carries valid bucket lists,
    else None; ``reason`` is None then, or one of
    ``"before-0.43"``, ``"no-latencies"``, ``"malformed"`` naming
    why the run carries no drawable histograms — a run recorded
    before 0.43.0 carries no ``histograms_by_op`` key at all, a
    run recorded with no per-op latencies carries an empty
    mapping, and a hand-made history file may carry something
    else entirely. Both the Markdown and JSON views build their
    notes from this one helper, so the two views cannot disagree
    about why a run has no histograms.
    """
    histograms = entry.get("histograms_by_op")
    if histograms is None:
        return None, "before-0.43"
    cleaned = _histograms_or_none(histograms)
    if cleaned is not None:
        return cleaned, None
    if not histograms:
        return None, "no-latencies"
    return None, "malformed"


_TREND_HISTOGRAM_REASONS = {
    "before-0.43": "recorded before 0.43.0, so this run carries "
                   "no per-op histograms.",
    "no-latencies": "this run recorded no per-op latencies, so "
                    "there are no histograms to show.",
    "malformed": "the recorded per-op histograms are malformed, "
                 "so no histograms are shown.",
}


def _trend_histogram_lines(entry):
    """Per-op latency histogram block for one trend run, or a note.

    ``entry`` is the backend's latest run in the trend window —
    the last trend step — so the chart ends with where each
    op's latency sits now, not just where throughput went. The
    block is drawn with the same shared helper the best/worst
    view and the single-run report use, so the views cannot
    disagree. A run recorded before 0.43.0 carries no
    ``histograms_by_op`` key at all; a run recorded with no
    per-op latencies carries an empty mapping; a hand-made
    history file may carry something else entirely — each
    renders a note naming the reason instead of a block, so the
    trend never crashes on a record shape it cannot draw.
    """
    timestamp = entry.get("timestamp", "")[:19].replace("T", " ")
    cleaned, reason = _latest_run_histograms(entry)
    if cleaned is not None:
        return _per_op_histogram_block(
            "#### Per-op latency histogram — latest run "
            f"({timestamp})",
            cleaned)
    return [
        f"- {timestamp}: {_TREND_HISTOGRAM_REASONS[reason]}",
        "",
    ]



def _histogram_comparison_notes(first, last, first_label, last_label,
                                comparison_name):
    """Why no per-op histogram comparison is shown, or [].

    ``first``/``last`` are two history records; the labels name
    them in the note ("first"/"last" for the trend,
    "worst"/"best" for best-vs-worst) and ``comparison_name``
    names the comparison ("first-to-last" or "best-vs-worst").
    A run recorded before 0.43.0 carries no ``histograms_by_op``
    key at all; a run recorded with no per-op latencies carries
    an empty mapping; a hand-made history file may carry
    something else entirely — each renders a note naming the
    reason, so neither view crashes on a record shape it cannot
    draw. The notes carry no bullet prefix; callers add one.
    """
    notes = []
    for which, entry in ((first_label, first), (last_label, last)):
        timestamp = entry.get("timestamp", "")[:19].replace("T", " ")
        histograms = entry.get("histograms_by_op")
        if histograms is None:
            notes.append(
                f"The {which} run ({timestamp}) was recorded "
                "before 0.43.0, so this run carries no per-op "
                f"histograms — no {comparison_name} histogram "
                "comparison is shown.")
        elif not histograms:
            notes.append(
                f"The {which} run ({timestamp}) recorded no "
                "per-op latencies, so there are no histograms to "
                f"show — no {comparison_name} histogram "
                "comparison is shown.")
        elif _histograms_or_none(histograms) is None:
            notes.append(
                f"The {which} run's ({timestamp}) recorded "
                "per-op histograms are malformed, so no "
                f"histograms are shown — no {comparison_name} "
                "histogram comparison is shown.")
    return notes



def _histogram_comparison_rows(first, last):
    """Per-op comparison rows between two runs' histograms.

    One row per op that ran in either run: each op's p50 and p99
    in the first and second runs, the p99 percentage change from
    the first run to the second, and the bucket drift (the
    largest single-bucket share move, in percentage points, with
    the bucket it moved in — see :func:`_bucket_drift`). The
    p50/p99 shift reads from each run's ``per_op`` entry
    (records since 0.22.0); an op that never ran in one of the
    runs shows None for that side, and the p99 change is None
    when either side has no p99 or the first p99 is zero. Each
    row also carries each side's per-op error count
    (``errors_from`` for the first run, ``errors_to`` for the
    second) from the same two runs' ``per_op`` entries (see
    :func:`_per_op_error_count`) — the same counts the trend
    and best/worst per-op delta tables show for those runs, so
    the two tables cannot disagree, and a shape move that came
    with failures reads as one. A run recorded before 0.92.0
    carries no per-op error counts and reads None, not 0: the
    count is unknown, not zero, and the shared Markdown table
    shows n/a for it; an op that never ran on a side reads
    None there too, while an op that failed every attempt on
    one side still gets a row from the other side's histogram,
    carrying its error count (records since 0.94.0 carry such
    an op in ``per_op``). An op that failed every attempt on
    both sides has a histogram on neither, so it has no row
    here — it is named only in the per-op delta table. The
    rows name their sides "from" and "to" — the trend compares
    from the first run to the last, best-vs-worst from the worst
    run to the best — so one shape serves both views and they
    cannot disagree. Returns None when either run carries no
    usable histograms; callers check
    :func:`_histogram_comparison_notes` first, which names the
    reason. The rows themselves come from the shared
    :func:`_histogram_comparison_rows_from`, which the sweep-step
    comparison uses too.
    """
    first_clean = _histograms_or_none(first.get("histograms_by_op"))
    last_clean = _histograms_or_none(last.get("histograms_by_op"))
    if first_clean is None or last_clean is None:
        return None
    rows = _histogram_comparison_rows_from(
        first_clean, last_clean,
        first.get("per_op") or {}, last.get("per_op") or {})
    for row in rows:
        row["errors_from"] = _per_op_error_count(
            first.get("per_op"), row["op"])
        row["errors_to"] = _per_op_error_count(
            last.get("per_op"), row["op"])
    return rows



def _trend_histogram_comparison(first, last):
    """The first-to-last per-op histogram comparison for one backend, as data.

    Returns a JSON-serializable dict with ``"from": "first"`` and
    ``"to": "last"``: ``rows`` is the shared
    :func:`_histogram_comparison_rows` table — each op's p50/p99
    in the first and last runs, the p99 change, the bucket
    drift, and each side's per-op error count (``errors_from``
    for the first run, ``errors_to`` for the last) — with
    ``notes`` empty, or ``rows`` is None and
    ``notes`` names why there is no comparison: the first and
    last runs are the same run (a single run in the window), or
    one of them was recorded before 0.43.0, recorded no per-op
    latencies, or carries malformed histograms. The Markdown
    view renders the same comparison from this one helper, so
    the two views cannot disagree.
    """
    if first is last:
        return {
            "from": "first",
            "to": "last",
            "rows": None,
            "notes": ["Only one run in the trend window, so there "
                      "is no first-to-last histogram comparison."],
        }
    notes = _histogram_comparison_notes(
        first, last, "first", "last", "first-to-last")
    if notes:
        return {
            "from": "first",
            "to": "last",
            "rows": None,
            "notes": notes,
        }
    return {
        "from": "first",
        "to": "last",
        "rows": _histogram_comparison_rows(first, last),
        "notes": [],
    }


def _trend_per_op_histogram_comparison(first, last, op):
    """The first-to-last histogram comparison for one op, as data.

    ``first``/``last`` are the first and last runs in the trend
    window that ran ``op``. Returns a JSON-serializable dict with
    ``"from": "first"`` and ``"to": "last"``: ``rows`` is the
    shared :func:`_histogram_comparison_rows` table filtered to
    ``op`` — that op's p50/p99 in the first and last runs, the
    p99 change, the bucket drift, and each side's error count
    for the op — with ``notes`` empty, or
    ``rows`` is None and ``notes`` names why there is no
    comparison: the same run is both first and last (only one
    run in the window ran the op), one of them was recorded
    before 0.43.0, recorded no per-op latencies, or carries
    malformed histograms, or the op's buckets are missing from
    both sides' recorded histograms. The Markdown per-op trend
    sections render the same comparison from this one helper,
    so the chart and the JSON cannot disagree — and a script
    reading the JSON sees the same numbers the overall table
    shows for that op.
    """
    if first is last:
        return {
            "from": "first",
            "to": "last",
            "rows": None,
            "notes": [f"Only one run in the trend window ran {op}, "
                      "so there is no first-to-last histogram "
                      f"comparison for {op}."],
        }
    notes = _histogram_comparison_notes(
        first, last, "first", "last", "first-to-last")
    if notes:
        return {
            "from": "first",
            "to": "last",
            "rows": None,
            "notes": notes,
        }
    rows = [row for row in _histogram_comparison_rows(first, last)
            if row["op"] == op]
    if not rows:
        return {
            "from": "first",
            "to": "last",
            "rows": None,
            "notes": [f"Neither the first nor the last run's "
                      "recorded histograms carry buckets for "
                      f"{op}, so there is no first-to-last "
                      f"histogram comparison for {op}."],
        }
    return {
        "from": "first",
        "to": "last",
        "rows": rows,
        "notes": [],
    }


def _trend_histogram_comparison_lines(first, last):
    """Per-op histogram comparison between the trend's first and last runs.

    A per-op table — each op's p50 and p99 in the first and last
    runs, the p99 change, and the bucket drift (the largest
    single-bucket share move, in percentage points, with the
    bucket it moved in) — followed by the first run's per-op
    histogram block, drawn with the same shared helper as the
    latest run's block just above, so the two shapes can be read
    side by side. The p50/p99 shift reads from each run's
    ``per_op`` entry (records since 0.22.0); an op that never ran
    in one of the runs, or a record with no per-op data, shows
    ``-`` for that side instead of a number. A run recorded
    before 0.43.0 carries no ``histograms_by_op`` key at all; a
    run recorded with no per-op latencies carries an empty
    mapping; a hand-made history file may carry something else
    entirely — each renders a note naming the reason instead of
    a comparison, the same notes the latest-run block uses, so
    the trend never crashes on a record shape it cannot draw.
    The table itself is built by the shared
    :func:`_histogram_comparison_rows` /
    :func:`_histogram_comparison_table_lines` helpers, so the
    best-vs-worst view renders the same table from the same
    rows and the views cannot disagree — and the JSON view
    carries the same comparison from
    :func:`_trend_histogram_comparison`, so a script reading it
    sees what the table shows.
    """
    first_ts = first.get("timestamp", "")[:19].replace("T", " ")
    comparison = _trend_histogram_comparison(first, last)
    if comparison["rows"] is None:
        return [f"- {note}" for note in comparison["notes"]] + [""]
    lines = _histogram_comparison_table_lines(
        "#### Per-op histogram comparison — first vs last run",
        "first", "last", comparison["rows"])
    # The first run's shapes, next to the latest run's block just
    # above — the same shared helper draws both, so the views
    # cannot disagree.
    lines.extend(_per_op_histogram_block(
        f"#### Per-op latency histogram — first run ({first_ts})",
        _histograms_or_none(first["histograms_by_op"])))
    return lines


def format_trend(entries, limit=20):
    """Render an ops/sec-over-time trend chart per backend.

    ``entries`` are in file order (oldest first). Each backend gets
    its own section: a table of its most recent ``limit`` runs with
    ops/sec, the change versus the previous run of that backend,
    p99 and the run's total error count alongside (n/a for a
    record with no numeric count), plus a sparkline of ops/sec over those runs
    (oldest to newest) and the first-to-last change in ops/sec and
    in p99, followed by the per-op ops/sec and p99 delta table —
    one row per op that ran, first run in the window to the last,
    built from the same shared helper the trend JSON carries, so
    an overall move also shows which op moved — followed by
    the same chart per operation type (SET, GET, INCR, DEL) for the ops
    that ran, so each op's throughput trend reads on its own, with
    a p99 first-to-last change per op beside the ops/sec one, and
    each per-op section ends with that op's first-to-last
    histogram comparison table — its p50/p99 shift and bucket
    drift, from the same shared rows the trend JSON carries —
    and with the first run's per-op histogram block for that op
    next to the comparison table, so that op's two shapes can be
    read side by side, and with the same best/worst table per
    operation type — each op's own best and worst runs by that
    op's ops/sec, with the percentage changes between them, each
    followed by that op's best and worst runs' histogram blocks,
    so an op whose throughput swung mid-window still names the
    runs that swung it,
    and the same chart per sweep step (keyspace size, client count,
    value size, pipeline depth, read:write ratio) for the steps
    that ran — each step's table carrying its total error count
    alongside (summed from its per-op counts, n/a for a step
    recorded before 0.95.0) — so a step's throughput trend reads
    on its own too,
    with a p99 first-to-last change per step beside the ops/sec
    one, so a step whose tail crept up reads at a glance,
    and each sweep-step section ends with that step's
    per-operation latency histograms from the latest run that
    recorded it — or a note naming why there are none — so a p99
    move in a step names the op whose latency shape moved,
    and with the step's first-to-last per-op histogram
    comparison — each op's p50/p99 in the first and last runs
    that recorded the step, the p99 change, and the bucket
    drift, built from the same shared rows the trend JSON
    carries for the step, or a note naming why there is none —
    so a p99 move in a step shows how each op's latency shape
    moved between the first and last runs, and with the first
    run's per-op histogram block next to the comparison table,
    so the two shapes can be read side by side,
    and the latest run's per-operation latency histograms, so a
    p99 move in the trend names the op whose latency shape moved,
    plus a per-op histogram comparison between the first and
    last runs in the window — each op's p50/p99 shift and bucket
    drift, with the first run's histogram block drawn with the
    same shared helper — so a p99 move shows how each op's
    latency shape moved. Runs recorded before 0.43.0 carry no
    per-op histograms and render a note naming that instead of
    histogram blocks, as do runs recorded with no per-op
    latencies and records whose histograms are malformed. A
    corrupt line never reaches here — ``load_history`` already
    skips it — and a backend with a single recorded run shows no
    delta, just its one value, and no first-to-last comparison.
    """
    if not entries:
        return "No runs recorded yet. Re-run a benchmark with --history."
    # Group runs per backend, keeping first-seen backend order.
    by_backend = {}
    for entry in entries:
        by_backend.setdefault(entry.get("backend", "?"), []).append(entry)
    sections = ["## kvbench ops/sec trend", ""]
    for backend, runs in by_backend.items():
        window = runs[-limit:]
        # Ops/sec change versus the previous run of this backend.
        previous_by_id = {}
        previous = None
        for entry in runs:
            previous_by_id[id(entry)] = _ops_sec_delta(entry, previous)
            previous = entry
        values = [e.get("ops_per_sec") for e in window
                  if isinstance(e.get("ops_per_sec"), (int, float))]
        sections.append(f"### {backend}")
        sections.append("")
        sections.append("| Time (UTC) | Ops/sec | Ops/sec vs prev | "
                        "p99 (ms) | Errors |")
        sections.append("| --- | ---: | ---: | ---: | ---: |")
        for entry in reversed(window):
            timestamp = entry.get("timestamp", "")[:19].replace("T", " ")
            ops_sec = entry.get("ops_per_sec")
            ops_cell = (f"{ops_sec:,.0f}"
                        if isinstance(ops_sec, (int, float)) else "-")
            p99 = entry.get("p99_ms")
            p99_cell = (f"{p99:.3f}"
                        if isinstance(p99, (int, float)) else "-")
            sections.append(
                f"| {timestamp} | {ops_cell} | "
                f"{previous_by_id[id(entry)]} | {p99_cell} | "
                f"{_fmt_error_count(_total_error_count(entry))} |"
            )
        sections.append("")
        sections.append(f"Trend (oldest → newest): {_sparkline(values)}")
        if len(values) >= 2:
            first, last = values[0], values[-1]
            change = (last - first) / first * 100 if first else 0.0
            sections.append(
                f"First → last: {first:,.0f} → {last:,.0f} ops/sec "
                f"({change:+.1f}%)")
        # The p99 first-to-last change, alongside the ops/sec one:
        # a backend whose tail crept up reads at a glance even
        # when its throughput moved the other way. A run whose
        # recorded p99 is missing is skipped, like a run with no
        # recorded ops/sec.
        p99_values = [e.get("p99_ms") for e in window
                      if isinstance(e.get("p99_ms"), (int, float))]
        line = _p99_first_last_line("p99", p99_values)
        if line is not None:
            sections.append(line)
        # The per-op ops/sec and p99 deltas, first run in the
        # window to the last — one row per op that ran, from the
        # same shared helper the trend JSON carries, so an overall
        # move also shows which op moved. A backend with a single
        # run in the window has no first-to-last to compare, and
        # a run with no usable per-op numbers carries no table;
        # both cases are already named by the histogram comparison
        # note below.
        deltas = _first_last_per_op_deltas(window[0], window[-1])
        if deltas is not None:
            sections += _per_op_delta_table_lines(
                "Per-op p99 / ops-sec deltas (first → last)", deltas,
                current_label="last", baseline_label="first")
        sections.append("")
        # Per-op trend, same shape as the overall chart, one section
        # per operation type that ran in this window.
        sections.extend(_per_op_trend_lines(runs, window))
        # Per-sweep-step trend, same shape again, one section per
        # sweep step that ran in this window.
        sections.extend(_sweep_trend_lines(runs, window))
        # Per-op latency histograms for the backend's latest run
        # in the window — the last trend step — so the chart ends
        # with where each op's latency sits now.
        sections.extend(_trend_histogram_lines(window[-1]))
        # Per-op histogram comparison between the first and last
        # runs in the window, so a p99 move shows how each op's
        # latency shape moved between them.
        sections.extend(
            _trend_histogram_comparison_lines(window[0], window[-1]))
    return "\n".join(sections)


def write_trend(path, entries, limit=20):
    """Render the ops/sec trend chart and write it to ``path``.

    Creates the parent directory when needed. Returns the rendered
    text — the same text ``--trend`` prints to stdout — so the file
    can be committed or attached to a report.
    """
    text = format_trend(entries, limit=limit)
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
        if not text.endswith("\n"):
            f.write("\n")
    return text


def _trend_first_to_last(values):
    """First-to-last change over ``values`` (oldest first), or None.

    ``values`` are the recorded numbers in window order; fewer
    than two means there is no change to report. Returns the
    first and last values and the percentage change between
    them — the same numbers the Markdown first-to-last lines
    render, so the JSON and Markdown views cannot disagree.
    """
    if len(values) < 2:
        return None
    first, last = values[0], values[-1]
    return {
        "first": first,
        "last": last,
        "delta_pct": (last - first) / first * 100 if first else 0.0,
    }


def _trend_table_rows(runs, window, pick, error_count=None):
    """One trend table as JSON data, in window order (oldest first).

    ``pick(entry)`` returns the numbers source for a run — the
    run itself for the overall table, its per-op entry for a
    per-op table — or None when the run did not measure it.
    Each row carries the timestamp, ops/sec, the numeric change
    versus the previous run that measured the same thing
    (scanning all runs, so a run outside the window still
    counts — the same rule the Markdown tables use), and p99.
    A run whose ops/sec or p99 is not a number still gets a
    row, with None in its place — the Markdown table shows "-"
    for it. With ``error_count`` (the overall table, the
    sweep-step tables since 0.102.0 and the per-op tables
    since 0.103.0) each row also carries the error count
    ``error_count(source)`` returns under ``errors`` — the
    run's own total overall, the step's per-op counts summed
    for a sweep step, that op's own count for a per-op table,
    None when any of them is unknown — the same count the
    Markdown table's Errors column shows.
    """
    previous_by_id = {}
    previous = None
    for entry in runs:
        source = pick(entry)
        if source is None:
            previous_by_id[id(entry)] = None
            continue
        previous_by_id[id(entry)] = previous
        previous = source
    rows = []
    for entry in window:
        source = pick(entry)
        if source is None:
            continue
        ops_sec = source.get("ops_per_sec")
        prev = previous_by_id[id(entry)]
        delta = None
        if (prev is not None
                and isinstance(ops_sec, (int, float))
                and isinstance(prev.get("ops_per_sec"), (int, float))
                and prev["ops_per_sec"]):
            delta = ((ops_sec - prev["ops_per_sec"])
                     / prev["ops_per_sec"] * 100)
        p99 = source.get("p99_ms")
        row = {
            "timestamp": entry.get("timestamp", "")[:19].replace(
                "T", " "),
            "ops_per_sec": (ops_sec
                            if isinstance(ops_sec, (int, float))
                            else None),
            "ops_sec_delta_pct": delta,
            "p99_ms": p99 if isinstance(p99, (int, float)) else None,
        }
        if error_count is not None:
            row["errors"] = error_count(source)
        rows.append(row)
    return rows


def _trend_section_data(runs, window, pick, error_count=None):
    """One trend section as JSON data: its table plus first-to-last.

    ``pick`` is the same selector :func:`_trend_table_rows`
    takes. Returns the section's rows and the first-to-last
    change in ops/sec and in p99 over the rows' numeric values
    — None for a side with fewer than two values, so a single
    run carries no change to report, like the Markdown view.
    """
    rows = _trend_table_rows(runs, window, pick,
                             error_count=error_count)
    return {
        "runs": rows,
        "first_to_last": {
            "ops_per_sec": _trend_first_to_last(
                [row["ops_per_sec"] for row in rows
                 if row["ops_per_sec"] is not None]),
            "p99_ms": _trend_first_to_last(
                [row["p99_ms"] for row in rows
                 if row["p99_ms"] is not None]),
        },
    }


def _sweep_trend_entries(runs, window):
    """Per-sweep-step trend sections for one backend, as data.

    ``runs`` are all recorded runs of the backend (oldest
    first), ``window`` the most recent ones being rendered.
    One entry per sweep step that ran in the window — one
    keyspace size, one client count, one value size, one
    pipeline depth, one read:write ratio — with the step's
    kind, label and raw value, the step label the Markdown
    view renders, the step's runs table (timestamp, ops/sec,
    the change versus the previous run that recorded the
    same step, p99 and the step's total error count under
    ``errors`` — its per-op counts summed, None for a step
    recorded before 0.95.0), the sparkline and the first-to-last
    change in ops/sec and in p99, plus the step's per-op
    latency histograms from the latest run that recorded it
    — or a note naming why there are none. The table is the
    same shape as the overall and per-op trend sections,
    built from the same :func:`_trend_section_data` helper
    the Markdown view's :func:`_sweep_trend_lines` builds
    its tables from, so a script reading the JSON sees what
    the Markdown chart shows. Each entry also carries the
    step's first-to-last per-op histogram comparison under
    ``histogram_comparison`` — each op's p50/p99 in the first
    and last runs that recorded the step, the p99 change, and
    the bucket drift, or a note naming why there is none —
    built from the same shared helper as the Markdown view's
    per-step comparison table, so the JSON and Markdown views
    cannot disagree. Each entry also carries the step's
    per-op ops/sec and p99 deltas, first run that recorded
    the step to the last, under ``per_op_deltas`` — one row
    per op that ran in the step, with the first and last
    runs' ops/sec and p99 and the percentage change of each,
    from the same shared helper the Markdown view renders
    for the step, so a step whose throughput moved also
    shows which op moved; None when the step was recorded in
    only one run in the window, or a side carries no usable
    per-op numbers. Each entry also carries the same pick per
    operation type that ran in the step under ``per_op`` —
    each op's best and worst runs by that op's step ops/sec,
    the percentage changes between them, the op's
    histogram bucket list on each pick, and that op's own
    best-vs-worst histogram comparison under
    ``histogram_comparison`` on each pick — the same per-op
    sections the Markdown view renders, built from the same
    shared picks, so the two views cannot disagree; a step
    with no usable histograms carries an empty ``per_op``.
    Runs recorded before 0.37.0
    carry no ``sweeps`` data and contribute no sections; a
    step with no numeric ops/sec in the window gets no
    section at all. A step recorded before 0.49.0, one
    recorded with no per-op latencies, or one whose recorded
    histograms are malformed contributes a note naming the
    reason instead of a histogram map, built from the same
    shared helper as the Markdown view's note. Each entry also
    carries the first run's per-op histograms under
    ``first_histograms_by_op`` — the same shapes the Markdown
    chart draws next to the comparison table — present exactly
    when the chart shows a first-run block, so a step recorded
    in only one run in the window carries none.
    """
    entries = []
    for kind, step_key, label, unit in _SWEEP_KINDS:
        steps = sorted({
            step.get(step_key)
            for entry in window
            for step in (entry.get("sweeps") or {}).get(kind, [])
            if isinstance(step, dict)
            and isinstance(step.get(step_key), (int, float, str))
        })
        for step_value in steps:
            section = _trend_section_data(
                runs, window,
                lambda e, kind=kind, step_key=step_key,
                step_value=step_value: _sweep_step_entry(
                    e, kind, step_key, step_value),
                error_count=_sweep_step_total_error_count)
            values = [row["ops_per_sec"] for row in section["runs"]
                      if row["ops_per_sec"] is not None]
            if not values:
                continue
            if isinstance(step_value, str):
                step_label = f"{step_value} {unit}"
            else:
                step_label = f"{step_value:,} {unit}"
            notes = []
            entry = {
                "kind": kind,
                "label": label,
                "step": step_value,
                "step_label": step_label,
                "runs": section["runs"],
                "sparkline": _sparkline(values),
                "first_to_last": section["first_to_last"],
                "notes": notes,
            }
            latest = None
            latest_step = None
            for run in reversed(window):
                step = _sweep_step_entry(run, kind, step_key,
                                         step_value)
                if step is not None:
                    latest = run
                    latest_step = step
                    break
            if latest_step is not None:
                cleaned, reason = _sweep_step_histograms(latest_step)
                if cleaned is not None:
                    entry["histograms_by_op"] = cleaned
                else:
                    timestamp = latest.get(
                        "timestamp", "")[:19].replace("T", " ")
                    notes.append(
                        f"{label} — {step_label} (latest run, "
                        f"{timestamp}): "
                        f"{_SWEEP_STEP_HISTOGRAM_REASONS[reason]}")
            # The step's first-to-last per-op histogram
            # comparison — each op's p50/p99 in the first and
            # last runs that recorded this step, the p99 change,
            # and the bucket drift, or a note naming why there
            # is none — built from the same shared helper as
            # the Markdown view's per-step comparison table, so
            # a script reading the JSON sees what the chart
            # shows for the same step.
            step_runs = [run for run in window
                         if _sweep_step_entry(run, kind, step_key,
                                              step_value)
                         is not None]
            first_run, last_run = step_runs[0], step_runs[-1]
            first_step = _sweep_step_entry(first_run, kind, step_key,
                                           step_value)
            entry["histogram_comparison"] = \
                _trend_sweep_step_histogram_comparison(
                    label, step_label, first_run, last_run,
                    first_step,
                    _sweep_step_entry(last_run, kind, step_key,
                                      step_value))
            # The step's per-op ops/sec and p99 deltas, first
            # run that recorded the step to the last — one row
            # per op that ran in the step, from the same shared
            # helper the Markdown view renders for the step, so
            # a script reading the JSON sees what the chart
            # shows. None when the step was recorded in only
            # one run in the window, or a side carries no
            # usable per-op numbers; the histogram comparison
            # on the same entry already names the reason.
            entry["per_op_deltas"] = \
                _sweep_step_first_last_per_op_deltas(
                    first_run, last_run, first_step,
                    _sweep_step_entry(last_run, kind, step_key,
                                      step_value))
            # The first run's per-op histograms, next to the
            # latest run's under ``histograms_by_op`` — the same
            # shapes the Markdown chart draws side by side
            # next to the comparison table, cleaned by the same
            # shared helper, so a script reading the JSON sees
            # what the chart shows. Only present when the
            # comparison rendered — the first and last runs
            # that recorded the step are different runs with
            # usable histograms — so the field is absent exactly
            # when the chart shows no first-run block: a step
            # recorded in only one run in the window has the
            # latest run's histograms as its first run's, and a
            # step without usable histograms has the comparison
            # notes naming why instead.
            if entry["histogram_comparison"]["rows"] is not None:
                cleaned, _reason = _sweep_step_histograms(first_step)
                if cleaned is not None:
                    entry["first_histograms_by_op"] = cleaned
            # The same pick per operation type that ran in the
            # step under ``per_op`` — each op's best and worst
            # runs by that op's step ops/sec, the percentage
            # changes between them, and the op's histogram
            # bucket list on each pick under ``histogram`` —
            # the same per-op sections the Markdown view
            # renders, built from the same shared picks, so
            # the two views cannot disagree; the Markdown view
            # draws each pick's best and worst runs' histogram
            # blocks from those same bucket lists. A step with no
            # usable histograms carries no per-op picks at
            # all, so ``per_op`` is empty then.
            per_op = {}
            for op, (op_best, op_worst, op_ops_delta,
                     op_p99_delta, op_best_entry,
                     op_worst_entry) in \
                    _trend_sweep_step_per_op_picks(
                        window, kind, step_key,
                        step_value).items():
                per_op[op] = {
                    "best": dict(op_best),
                    "worst": dict(op_worst),
                    "ops_sec_delta_pct": op_ops_delta,
                    "p99_delta_pct": op_p99_delta,
                    # That op's own best-vs-worst histogram
                    # comparison — its p50/p99 in its worst and
                    # best runs' steps, the p99 change and the
                    # bucket drift, or a note naming why there
                    # is none — built from the same shared
                    # helper as the Markdown view's per-op
                    # comparison table and the best/worst view's
                    # per-op comparison, so the views cannot
                    # disagree.
                    "histogram_comparison":
                        _best_worst_sweep_per_op_histogram_comparison(
                            label, step_label, op_best_entry,
                            op_worst_entry,
                            _sweep_step_entry(op_best_entry, kind,
                                              step_key, step_value),
                            _sweep_step_entry(op_worst_entry, kind,
                                              step_key, step_value),
                            op),
                }
            entry["per_op"] = per_op
            entries.append(entry)
    return entries


def trend_comparison(entries, limit=20):
    """Ops/sec trend per backend, as JSON-serializable data.

    ``entries`` are in file order (oldest first). Each backend
    gets the same trend the Markdown view renders, as data: its
    most recent ``limit`` runs with ops/sec, the change versus
    the previous run, p99 and each run's total error count
    under ``errors`` (None for a record with no numeric
    count), plus the sparkline and the
    first-to-last change in ops/sec and in p99, plus the per-op
    ops/sec and p99 deltas, first run in the window to the last,
    under ``per_op_deltas`` — one row per op that ran, or None
    when the backend was recorded in only one run in the window
    or a side carries no usable per-op numbers, built from the
    same shared helper the Markdown chart renders for the
    overall section, so a script reading the JSON sees what the
    chart shows — plus the same table
    per operation type (SET, GET, INCR, DEL) that ran (each
    run row carrying that op's error count under ``errors``,
    None for a run recorded before 0.92.0) — each
    with its own first-to-last per-op histogram comparison
    under ``histogram_comparison`` — the latest run's
    per-operation latency histograms — or a note
    naming why there are none — and the per-op histogram
    comparison between the first and last runs in the window.
    Each per-op section also carries the first run's per-op
    histograms for that op under ``first_histograms_by_op`` —
    the same shapes the Markdown chart draws next to the
    section's comparison table — present exactly when the
    chart shows a first-run block for that op, so a section
    whose op ran in only one run in the window, or whose
    first run carries no buckets for the op, carries none —
    and the same best/worst picks for that op under
    ``best_worst`` — the op's own best and worst runs by its
    ops/sec, with the percentage changes between them, that
    op's error count under ``errors`` on each pick (None for
    a run recorded before 0.92.0) and the
    op's histogram bucket list on each pick, plus that op's own
    best-vs-worst histogram comparison under
    ``histogram_comparison`` on the pick — the same comparison
    the Markdown chart renders in the op's section, built from
    the same shared helper, so a script reading the trend JSON
    sees what the chart shows for the same op.
    Each backend also carries a ``sweep_trends`` list — one
    entry per sweep step that ran in the window, with the
    step's runs table (each row carrying the step's total
    error count under ``errors``, None for a step recorded
    before 0.95.0), sparkline and first-to-last change in
    ops/sec and in p99, and the step's per-op latency
    histograms from the latest run that recorded it — the
    same per-step trend sections the Markdown view renders,
    built from the same shared helper, so a script reading
    the JSON sees what the chart shows — plus the step's
    first-to-last per-op ops/sec and p99 deltas under
    ``per_op_deltas`` on each entry, one row per op that ran
    in the step, or None when the step was recorded in only
    one run in the window or a side carries no usable
    per-op numbers — plus the step's
    first-to-last per-op histogram comparison under
    ``histogram_comparison`` on each entry, with ``rows``
    carrying the same per-op numbers the Markdown table
    shows or ``notes`` naming why there is none, plus the
    first run's per-op histograms under
    ``first_histograms_by_op`` on each entry, the same shapes
    the Markdown chart draws next to the comparison table,
    plus the same pick per operation type that ran in the
    step under ``per_op`` on each entry — each op's best and
    worst runs by that op's step ops/sec, with the percentage
    changes between them, and that op's own best-vs-worst
    histogram comparison under ``histogram_comparison`` on
    each pick — the same per-op sections the
    Markdown chart renders, built from the same shared picks.
    Each backend also carries a ``sweeps`` list — one entry per sweep step
    that ran in the window, with the step's best and worst
    runs by the step's own ops/sec, the percentage changes
    between them, and the step's per-op latency histograms
    from both runs, plus the step's per-op histogram
    comparison —
    the same per-step sections ``--best-worst-json`` carries,
    built from the same shared
    :func:`_best_worst_sweep_entries` helper, so a script
    reading the trend JSON sees what the best/worst views show
    for the same step. An empty history carries no backends.

    Returns a JSON-serializable dict with a ``backends`` list.
    """
    if not entries:
        return {"backends": []}
    by_backend = {}
    for entry in entries:
        by_backend.setdefault(entry.get("backend", "?"), []).append(entry)
    backends = []
    for backend, runs in by_backend.items():
        window = runs[-limit:]
        overall = _trend_section_data(
            runs, window, lambda e: e,
            error_count=_total_error_count)
        values = [row["ops_per_sec"] for row in overall["runs"]
                  if row["ops_per_sec"] is not None]
        per_op = {}
        picks = _trend_per_op_picks(window)
        for op in ("SET", "GET", "INCR", "DEL"):
            section = _trend_section_data(
                runs, window,
                lambda e, op=op: (e.get("per_op") or {}).get(op),
                error_count=_total_error_count)
            if section["runs"]:
                # The comparison runs between the first and last
                # runs in the window that ran this op — not
                # necessarily the window's first and last runs,
                # when a run in between never ran the op — built
                # from the same shared rows as the overall
                # first-to-last comparison, so the per-op numbers
                # agree with the overall table's row for the op.
                op_runs = [entry for entry in window
                           if (entry.get("per_op") or {}).get(op)
                           is not None]
                section["histogram_comparison"] = \
                    _trend_per_op_histogram_comparison(
                        op_runs[0], op_runs[-1], op)
                # The first run's histograms for this op, next to
                # the comparison — the same shapes the Markdown
                # chart draws side by side next to the section's
                # comparison table, cleaned by the same shared
                # helper, so a script reading the JSON sees what
                # the chart shows. Only present when the
                # comparison rendered and the first run that ran
                # the op carries buckets for it — the field is
                # absent exactly when the chart shows no
                # first-run block for the op: the op ran in only
                # one run in the window, or it ran only in the
                # last run, so there is no first shape to show.
                if section["histogram_comparison"]["rows"] is not None:
                    first_clean = _histograms_or_none(
                        op_runs[0].get("histograms_by_op"))
                    if first_clean is not None and op in first_clean:
                        section["first_histograms_by_op"] = {
                            op: first_clean[op]}
                # The same best/worst picks for this op — its
                # own best and worst runs by the op's ops/sec,
                # with the percentage changes between them and
                # the op's histogram bucket list on each pick —
                # the same picks the Markdown chart renders in
                # the op's section, built from the same shared
                # helper, so the two views cannot disagree. The
                # Markdown draws each pick's histogram blocks
                # from those same bucket lists.
                if op in picks:
                    (op_best, op_worst, op_ops_delta,
                     op_p99_delta, _best_entry,
                     _worst_entry, op_comparison) = picks[op]
                    section["best_worst"] = {
                        "best": dict(op_best),
                        "worst": dict(op_worst),
                        "ops_sec_delta_pct": op_ops_delta,
                        "p99_delta_pct": op_p99_delta,
                        # That op's own best-vs-worst histogram
                        # comparison — its p50/p99 in its worst
                        # and best runs, the p99 change and the
                        # bucket drift — the same comparison the
                        # Markdown chart renders in the op's
                        # section, built from the same shared
                        # helper, so the two views cannot
                        # disagree.
                        "histogram_comparison": op_comparison,
                    }
                per_op[op] = section
        latest = window[-1]
        timestamp = latest.get("timestamp", "")[:19].replace("T", " ")
        histograms, reason = _latest_run_histograms(latest)
        notes = []
        if reason is not None:
            notes.append(
                f"{timestamp}: {_TREND_HISTOGRAM_REASONS[reason]}")
        backends.append({
            "backend": backend,
            "runs": overall["runs"],
            "sparkline": _sparkline(values),
            "first_to_last": overall["first_to_last"],
            # The per-op ops/sec and p99 deltas, first run in the
            # window to the last — one row per op that ran, from
            # the same shared helper the Markdown chart renders
            # for the overall section, so a script reading the
            # JSON sees what the chart shows. None when the
            # backend was recorded in only one run in the window,
            # or a side carries no usable per-op numbers; the
            # histogram comparison on the same entry already
            # names the reason.
            "per_op_deltas": _first_last_per_op_deltas(
                window[0], window[-1]),
            "per_op": per_op,
            "sweeps": _best_worst_sweep_entries(window),
            "sweep_trends": _sweep_trend_entries(runs, window),
            "histograms_by_op": histograms,
            "notes": notes,
            "histogram_comparison": _trend_histogram_comparison(
                window[0], window[-1]),
        })
    return {"backends": backends}


def write_trend_json(path, entries, limit=20):
    """Write the ops/sec trend as JSON to ``path``.

    Creates the parent directory when needed. Returns the
    comparison dict — the same shape :func:`trend_comparison`
    returns — so a script can read the trend without parsing
    the Markdown chart. Each backend's per-op ops/sec and p99
    deltas, first run in the window to the last, sit under
    ``per_op_deltas`` — one row per op that ran, or None when
    the backend was recorded in only one run in the window or
    a side carries no usable per-op numbers — the same rows the
    Markdown chart renders for the overall section. Each
    backend's per-op sections under ``per_op`` carry their own
    first-to-last per-op histogram comparison under
    ``histogram_comparison`` — each op's
    p50/p99 in the first and last runs that ran it, the p99
    change, and the bucket drift — built from the same shared
    rows as the overall comparison — and the first run's
    per-op histograms for that op under
    ``first_histograms_by_op``, present exactly when the
    Markdown chart shows a first-run block for the op, and the
    same best/worst picks for that op under ``best_worst`` —
    the op's own best and worst runs by its ops/sec, with the
    percentage changes between them and the op's histogram
    bucket list on each pick, plus that op's own best-vs-worst
    histogram comparison under ``histogram_comparison`` on the
    pick — the same comparison the Markdown chart renders in
    the op's section.
    Each backend carries its per-step sweep
    sections under ``sweeps`` — one entry per step that ran in
    the window, with the step's best and worst runs, the deltas,
    the step's per-op histograms from both runs, and the step's
    per-op histogram comparison between them — the same sections
    ``--best-worst-json`` carries. Each backend also carries its
    per-step trend sections under ``sweep_trends`` — one entry
    per step that ran in the window, with the step's runs table,
    sparkline and first-to-last change in ops/sec and in p99,
    the step's per-op histograms from the latest run that
    recorded it, and the step's first-to-last per-op histogram
    comparison under ``histogram_comparison`` — the same
    sections the Markdown ``--trend`` chart renders, plus the
    first run's per-op histograms under
    ``first_histograms_by_op`` in each sweep-step entry, the
    same shapes the chart draws next to the comparison table,
    plus the same pick per operation type that ran in the step
    under ``per_op`` in each sweep-step entry — each op's best
    and worst runs by that op's step ops/sec, with the
    percentage changes between them, and that op's own
    best-vs-worst histogram comparison under
    ``histogram_comparison`` on each pick — the same per-op sections
    the Markdown chart renders.
    """
    comparison = trend_comparison(entries, limit=limit)
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(comparison, f, indent=2)
        f.write("\n")
    return comparison




def _run_numbers(entry, histograms=None, error_count=None):
    """A run's headline numbers as a small dict, or None.

    The timestamp is kept for the table; a run with no numeric
    ops/sec cannot be ranked, so it is skipped instead of
    crashing the comparison. ``histograms`` is the run's
    per-operation latency histograms (op name to bucket list),
    carried only when the run has them — the best/worst tables
    show the picked runs' latency shapes alongside their p99.
    With ``error_count`` (the overall best/worst pick, the
    sweep-step picks since 0.102.0 and the overall per-op
    picks since 0.103.0) the numbers also carry the error
    count ``error_count(entry)`` returns under ``errors`` —
    the run's own total overall, the step's per-op counts
    summed for a sweep step, that op's own count for a
    per-op pick (its ``per_op`` entry is the ``entry`` here),
    None when any of them is unknown.
    """
    ops_sec = entry.get("ops_per_sec")
    if not isinstance(ops_sec, (int, float)):
        return None
    p99 = entry.get("p99_ms")
    numbers = {
        "timestamp": entry.get("timestamp", "")[:19].replace("T", " "),
        "ops_per_sec": ops_sec,
        "p99_ms": p99 if isinstance(p99, (int, float)) else None,
    }
    if histograms is not None:
        numbers["histograms_by_op"] = histograms
    if error_count is not None:
        numbers["errors"] = error_count(entry)
    return numbers


def _delta_pct(best, worst):
    """Percentage change of ``best`` versus ``worst``.

    None when either value is missing or not a number, or when
    the worst value is zero — there is no meaningful percentage
    change from nothing, or to a percentile the histogram
    buckets cannot report (a rank that lands in the overflow
    bucket has no upper edge).
    """
    if (not isinstance(best, (int, float))
            or not isinstance(worst, (int, float))
            or not worst):
        return None
    return (best - worst) / worst * 100


def _best_worst_pair(runs):
    """The best and worst runs of ``runs`` by ops/sec.

    ``runs`` are (entry, numbers) pairs. Best is the highest
    ops/sec, worst the lowest; ties keep the earliest run, so
    the pick is stable. Returns (best_numbers, worst_numbers,
    ops_sec_delta_pct, p99_delta_pct), or None when there are
    no usable runs.
    """
    if not runs:
        return None
    best = max(runs, key=lambda pair: pair[1]["ops_per_sec"])
    worst = min(runs, key=lambda pair: pair[1]["ops_per_sec"])
    return (
        best[1],
        worst[1],
        _delta_pct(best[1]["ops_per_sec"], worst[1]["ops_per_sec"]),
        _delta_pct(best[1]["p99_ms"], worst[1]["p99_ms"]),
    )


def _best_worst_histogram_comparison(usable, best, worst):
    """The best-vs-worst per-op histogram comparison for one backend.

    ``usable`` are (entry, numbers) pairs and ``best``/``worst``
    the picked numbers dicts. Returns a JSON-serializable dict
    with ``"from": "worst"`` and ``"to": "best"``: ``rows`` is
    the shared :func:`_histogram_comparison_rows` table — each
    op's p50/p99 in the worst and best runs, the p99 change, the
    bucket drift, and each side's per-op error count
    (``errors_from`` for the worst run, ``errors_to`` for the
    best) — with ``notes`` empty, or ``rows`` is None
    and ``notes`` names why there is no comparison: the best and
    worst runs are the same run (a single recorded run), or one
    of them was recorded before 0.43.0, recorded no per-op
    latencies, or carries malformed histograms.
    """
    best_entry = next(entry for entry, numbers in usable
                      if numbers is best)
    worst_entry = next(entry for entry, numbers in usable
                       if numbers is worst)
    if best_entry is worst_entry:
        return {
            "from": "worst",
            "to": "best",
            "rows": None,
            "notes": ["The best and worst runs are the same run, "
                      "so there is no best-vs-worst histogram "
                      "comparison."],
        }
    notes = _histogram_comparison_notes(
        worst_entry, best_entry, "worst", "best", "best-vs-worst")
    if notes:
        return {
            "from": "worst",
            "to": "best",
            "rows": None,
            "notes": notes,
        }
    return {
        "from": "worst",
        "to": "best",
        "rows": _histogram_comparison_rows(worst_entry, best_entry),
        "notes": [],
    }


def _best_worst_per_op_histogram_comparison(op_runs, best, worst, op):
    """The best-vs-worst histogram comparison for one op, as data.

    ``op_runs`` are (entry, numbers) pairs for the runs that ran
    ``op``; ``best``/``worst`` the picked numbers dicts. Returns
    a JSON-serializable dict with ``"from": "worst"`` and
    ``"to": "best"``: ``rows`` is the shared
    :func:`_histogram_comparison_rows` table filtered to ``op`` —
    that op's p50/p99 in its worst and best runs, the p99
    change, the bucket drift, and each side's error count for
    the op — with ``notes`` empty, or
    ``rows`` is None and ``notes`` names why there is no
    comparison: the same run is both best and worst (only one
    run ran the op, or every run's ops/sec for the op is
    identical), one of them was recorded before 0.43.0,
    recorded no per-op latencies, or carries malformed
    histograms, or the op's buckets are missing from both
    sides' recorded histograms. The Markdown per-op
    best/worst sections render the same comparison from this
    one helper, so the chart and the JSON cannot disagree —
    and a script reading the JSON sees the same numbers the
    overall comparison's row for that op shows.
    """
    best_entry = next(entry for entry, numbers in op_runs
                      if numbers is best)
    worst_entry = next(entry for entry, numbers in op_runs
                       if numbers is worst)
    if best_entry is worst_entry:
        return {
            "from": "worst",
            "to": "best",
            "rows": None,
            "notes": [f"The best and worst runs for {op} are the "
                      "same run, so there is no best-vs-worst "
                      f"histogram comparison for {op}."],
        }
    notes = _histogram_comparison_notes(
        worst_entry, best_entry, "worst", "best", "best-vs-worst")
    if notes:
        return {
            "from": "worst",
            "to": "best",
            "rows": None,
            "notes": notes,
        }
    rows = [row for row in _histogram_comparison_rows(
        worst_entry, best_entry) if row["op"] == op]
    if not rows:
        return {
            "from": "worst",
            "to": "best",
            "rows": None,
            "notes": [f"Neither the worst nor the best run for "
                      f"{op} carries histogram buckets for {op}, "
                      "so there is no best-vs-worst histogram "
                      f"comparison for {op}."],
        }
    return {
        "from": "worst",
        "to": "best",
        "rows": rows,
        "notes": [],
    }


def _sweep_step_per_op(histograms):
    """Per-op p50/p99 read off a sweep step's cleaned histograms.

    ``histograms`` is the step's cleaned ``histograms_by_op``
    map. A sweep step record carries no per-op percentile
    fields — only the step's overall p99 and the per-op bucket
    lists — so each op's p50 and p99 are read off its own
    buckets with :func:`_histogram_percentile`: the upper edge
    of the bucket holding the percentile rank, an upper bound on
    the true percentile, or None when the rank lands in the
    overflow bucket (no upper edge to report).
    """
    return {op: {"p50_ms": _histogram_percentile(buckets, 50),
                 "p99_ms": _histogram_percentile(buckets, 99)}
            for op, buckets in histograms.items()}


def _step_op_error_count(errors_by_op, op):
    """One op's failed attempts in a sweep step, or None.

    ``errors_by_op`` is the step's per-op count mapping, or
    None when the step carries none (recorded before
    0.95.0). An op absent from the mapping never failed, so
    0; a recorded count that is not a number is unknown, so
    None — the same rule the step total uses, so the per-op
    rows and the total cannot disagree about a malformed
    count.
    """
    if errors_by_op is None:
        return None
    errors = errors_by_op.get(op, 0)
    if isinstance(errors, bool) or not isinstance(errors, (int, float)):
        return None
    return errors


def _sweep_step_op_numbers(step, timestamp):
    """Per-op throughput numbers for one sweep step, derived from its histograms.

    A step record carries no per-op ops/sec — only its overall
    ops/sec and the per-op histogram bucket lists — so each op's
    ops/sec is the op's sample count (the bucket counts sum to
    the op's op count, one latency sample per op) over the step's
    elapsed time (step ops over step ops/sec), and its p99 is
    read off its own buckets with :func:`_sweep_step_per_op`.
    Returns ``{op: numbers}`` with the run's timestamp, the op's
    ops/sec and p99, the op's bucket list under
    ``"histogram"``, and the op's failed attempts under
    ``"errors"`` — None when the step carries no
    ``errors_by_op`` (a step recorded before 0.95.0) or the
    recorded count is not a number, 0 for an
    op that never failed — or None when the step carries no
    usable per-op numbers at all: a step recorded before 0.49.0
    with no error counts either, one recorded with no per-op
    latencies and no errors, or one with malformed histograms
    and no errors. An op with no samples in its buckets is left
    out — except an op whose attempts all failed: it has no
    histogram, so it is carried with 0 ops/sec, a null p99 and
    no bucket list (``"histogram"`` None), plus its error count,
    so a step that fails every SET still names SET per-op
    instead of only in the step's total. An op that never ran
    in the step at all is still left out.
    """
    ops = step.get("ops")
    ops_per_sec = step.get("ops_per_sec")
    if (not isinstance(ops, (int, float))
            or not isinstance(ops_per_sec, (int, float))
            or not ops_per_sec):
        return None
    elapsed_s = ops / ops_per_sec
    if not elapsed_s:
        return None
    cleaned, _reason = _sweep_step_histograms(step)
    errors_by_op = step.get("errors_by_op")
    if not isinstance(errors_by_op, dict):
        errors_by_op = None
    numbers = {}
    if cleaned is not None:
        per_op = _sweep_step_per_op(cleaned)
        for op, buckets in cleaned.items():
            count = sum(bucket["count"] for bucket in buckets)
            if not count:
                continue
            numbers[op] = {
                "timestamp": timestamp,
                "ops_per_sec": count / elapsed_s,
                "p99_ms": per_op[op]["p99_ms"],
                "histogram": buckets,
                "errors": _step_op_error_count(errors_by_op, op),
            }
    if errors_by_op is not None:
        for op in ("SET", "GET", "INCR", "DEL"):
            errors = _step_op_error_count(errors_by_op, op)
            if op in numbers or not errors:
                continue
            numbers[op] = {
                "timestamp": timestamp,
                "ops_per_sec": 0.0,
                "p99_ms": None,
                "histogram": None,
                "errors": errors,
            }
    return numbers or None


def _sweep_step_histogram_comparison_rows(from_clean, to_clean,
                                          from_step, to_step):
    """Per-op histogram comparison rows for two sweep steps, with error counts.

    The shared :func:`_histogram_comparison_rows_from` table — each
    op's p50/p99 on both sides, the p99 change, and the bucket drift —
    plus each side's per-op error count (``errors_from`` for the
    ``from`` side, ``errors_to`` for the ``to`` side) from the steps'
    own per-op numbers (see :func:`_sweep_step_op_numbers`), so a
    shape move that came with failures reads as one — the same
    counts the step's per-op delta table shows, so the two tables
    cannot disagree. A side recorded before 0.95.0 carries no
    ``errors_by_op`` and reads None, not 0: the count is unknown,
    not zero, and the shared Markdown table shows n/a for it. An
    op that failed every attempt on both sides has a histogram on
    neither, so it has no row here — it is named only in the
    step's per-op delta table, like the whole-run tables since
    0.94.0; an op that failed every attempt on one side still
    gets a row from the other side's histogram, carrying its
    error count. The compare, trend and best/worst sweep-step
    comparisons all build from this one helper, so the three
    views cannot disagree.
    """
    rows = _histogram_comparison_rows_from(
        from_clean, to_clean,
        _sweep_step_per_op(from_clean), _sweep_step_per_op(to_clean))
    from_numbers = _sweep_step_op_numbers(from_step, "")
    to_numbers = _sweep_step_op_numbers(to_step, "")
    for row in rows:
        row["errors_from"] = (
            (from_numbers or {}).get(row["op"]) or {}).get("errors")
        row["errors_to"] = (
            (to_numbers or {}).get(row["op"]) or {}).get("errors")
    return rows


def _trend_sweep_step_per_op_picks(window, kind, step_key, step_value):
    """Per-op best/worst picks for one sweep step in the trend window.

    ``window`` is the trend window (oldest first); the picks run
    over the runs in it that recorded this step, so a step that
    stopped running still picks from the runs that measured it.
    Returns ``{op: (best, worst, ops_delta, p99_delta,
    best_entry, worst_entry)}`` — each op's best and worst runs
    by that op's step ops/sec, derived from the step's per-op
    histograms (see :func:`_sweep_step_op_numbers`), with the
    percentage changes between them — the same picks the
    Markdown trend view renders per op and the trend JSON
    carries under ``per_op`` on the step's ``sweep_trends``
    entry, so the two views cannot disagree. A step recorded
    before 0.49.0 with no error counts either, one recorded
    with no per-op latencies and no errors, or one whose
    recorded histograms are malformed and which carries no
    errors, carries no per-op picks; an op with no samples in
    a step's buckets is left out, except an op whose attempts
    all failed — it is picked by its 0 ops/sec, with no
    histogram block to draw. A step recorded in only one run
    in the window has that run as both best and worst for each
    op, with 0.0% deltas — the same rule the best/worst view
    uses.
    """
    op_runs = {}
    for entry in window:
        step = _sweep_step_entry(entry, kind, step_key, step_value)
        if step is None:
            continue
        timestamp = entry.get("timestamp", "")[:19].replace("T", " ")
        op_numbers = _sweep_step_op_numbers(step, timestamp)
        if op_numbers is None:
            continue
        for op, numbers in op_numbers.items():
            op_runs.setdefault(op, []).append((entry, numbers))
    picks = {}
    for op in ("SET", "GET", "INCR", "DEL"):
        if op not in op_runs:
            continue
        pair = _best_worst_pair(op_runs[op])
        if pair is None:
            continue
        best, worst, ops_delta, p99_delta = pair
        best_entry = next(entry for entry, numbers in op_runs[op]
                          if numbers is best)
        worst_entry = next(entry for entry, numbers in op_runs[op]
                           if numbers is worst)
        picks[op] = (best, worst, ops_delta, p99_delta,
                     best_entry, worst_entry)
    return picks


def _trend_per_op_picks(window):
    """Per-op best/worst picks for the trend window's overall per-op sections.

    ``window`` is the trend window (oldest first); the picks run
    over the runs in it that ran each op. Returns ``{op: (best,
    worst, ops_delta, p99_delta, best_entry, worst_entry,
    histogram_comparison)}`` — each op's best and worst runs by
    that op's ops/sec, with the percentage changes between them,
    that op's error count under ``errors`` on each pick (None
    for a run recorded before 0.92.0)
    and the op's histogram bucket list on each pick, plus that
    op's own best-vs-worst histogram comparison — its p50/p99
    in its worst and best runs, the p99 change, and the bucket
    drift, built from the same shared helper the best/worst view
    uses, so the two views cannot disagree — the same picks the
    Markdown per-op sections render and the trend JSON carries
    under ``best_worst`` on each ``per_op`` section, built from
    the same shared :func:`_best_worst_pair` the sweep-step picks
    and the best/worst view use, so the views cannot disagree.
    A run recorded before 0.22.0 carries no ``per_op`` data and
    contributes no pick; a pick whose run carries no buckets for
    the op carries no ``histogram`` — a run recorded before
    0.43.0, or one whose recorded histograms are malformed —
    and the Markdown draws no block for it. An op that ran in
    only one run in the window has that run as both best and
    worst, with 0.0% deltas — the same rule the best/worst view
    uses.
    """
    op_runs = {}
    for entry in window:
        for op in ("SET", "GET", "INCR", "DEL"):
            op_entry = (entry.get("per_op") or {}).get(op)
            if not isinstance(op_entry, dict):
                continue
            numbers = _run_numbers(
                op_entry, error_count=_total_error_count)
            if numbers is None:
                continue
            # A per-op entry carries no timestamp of its own;
            # the table shows the run it came from.
            numbers["timestamp"] = entry.get(
                "timestamp", "")[:19].replace("T", " ")
            # The op's histogram lives on the record, not on
            # the per-op entry — the same buckets the overall
            # run's map carries for this op, so the per-op
            # pick's shape cannot disagree with the run's.
            histograms = _histograms_or_none(
                entry.get("histograms_by_op"))
            if histograms is not None and op in histograms:
                numbers["histogram"] = histograms[op]
            op_runs.setdefault(op, []).append((entry, numbers))
    picks = {}
    for op in ("SET", "GET", "INCR", "DEL"):
        if op not in op_runs:
            continue
        pair = _best_worst_pair(op_runs[op])
        if pair is None:
            continue
        best, worst, ops_delta, p99_delta = pair
        best_entry = next(entry for entry, numbers in op_runs[op]
                          if numbers is best)
        worst_entry = next(entry for entry, numbers in op_runs[op]
                           if numbers is worst)
        picks[op] = (best, worst, ops_delta, p99_delta,
                     best_entry, worst_entry,
                     _best_worst_per_op_histogram_comparison(
                         op_runs[op], best, worst, op))
    return picks


def _best_worst_sweep_histogram_comparison(label, step_label,
                                           best_entry, worst_entry,
                                           best_step, worst_step):
    """The best-vs-worst per-op histogram comparison for one sweep step.

    ``best_step``/``worst_step`` are the step dicts from the
    step's best and worst runs (see
    :func:`_best_worst_sweep_pairs`); ``label``/``step_label``
    name the step in the notes. Returns a JSON-serializable
    dict with ``"from": "worst"`` and ``"to": "best"``: ``rows``
    is the shared :func:`_sweep_step_histogram_comparison_rows`
    table — each op's p50/p99 in the worst and best runs'
    steps, the p99 change, and the bucket drift — plus each
    side's per-op error count, so a shape move that came with
    failures reads as one — with ``notes`` empty and
    ``percentiles_from_histograms`` True, or ``rows`` is None
    and ``notes`` names why there is no comparison: the step's
    best and worst runs are the same run (a step recorded in
    only one run), or one of the steps was recorded before
    0.49.0, recorded no per-op latencies, or carries malformed
    histograms. The Markdown and JSON views both build from
    this one helper, so the two views cannot disagree. The
    p50/p99 in the rows are read off the steps' histogram
    buckets (see :func:`_sweep_step_per_op`), because a step
    record carries no per-op percentile fields — the flag says
    so, so a script reading the JSON does not mistake them for
    the exact percentiles a whole run's ``per_op`` carries.
    """
    if best_entry is worst_entry:
        return {
            "from": "worst",
            "to": "best",
            "rows": None,
            "notes": [f"The best and worst runs for {label} — "
                      f"{step_label} are the same run, so there "
                      "is no best-vs-worst histogram comparison "
                      "for this step."],
        }
    notes = []
    cleaned = {}
    for pick, entry, step in (("best", best_entry, best_step),
                              ("worst", worst_entry, worst_step)):
        step_cleaned, reason = _sweep_step_histograms(step)
        if step_cleaned is not None:
            cleaned[pick] = step_cleaned
            continue
        timestamp = entry.get("timestamp", "")[:19].replace("T", " ")
        notes.append(
            f"{label} — {step_label} ({pick} run, {timestamp}): "
            f"{_SWEEP_STEP_HISTOGRAM_REASONS[reason]} No "
            "best-vs-worst histogram comparison is shown for "
            "this step.")
    if notes:
        return {
            "from": "worst",
            "to": "best",
            "rows": None,
            "notes": notes,
        }
    return {
        "from": "worst",
        "to": "best",
        "rows": _sweep_step_histogram_comparison_rows(
            cleaned["worst"], cleaned["best"],
            worst_step, best_step),
        "notes": [],
        "percentiles_from_histograms": True,
    }


def _best_worst_sweep_per_op_histogram_comparison(
        label, step_label, best_entry, worst_entry,
        best_step, worst_step, op):
    """The best-vs-worst histogram comparison for one op in one sweep step.

    ``best_step``/``worst_step`` are the step dicts from the
    op's best and worst runs for this step (see
    :func:`_best_worst_sweep_pairs`); ``label``/``step_label``
    name the step in the notes. Returns a JSON-serializable
    dict with ``"from": "worst"`` and ``"to": "best"``: ``rows``
    is the shared :func:`_sweep_step_histogram_comparison_rows`
    table filtered to ``op`` — that op's p50/p99 in its worst
    and best runs' steps, the p99 change, and the bucket drift —
    plus each side's per-op error count, so a shape move that
    came with failures reads as one — with ``notes`` empty and
    ``percentiles_from_histograms`` True, or ``rows`` is None
    and ``notes`` names why there is no comparison: the op's
    best and worst runs are the same run (a step recorded in
    only one run, or every run's ops/sec for the op is
    identical), or one of the steps was recorded before
    0.49.0, recorded no per-op latencies, or carries malformed
    histograms, or neither run carries histogram buckets for
    the op. The Markdown and JSON views both build from this
    one helper, so the two views cannot disagree. The p50/p99
    in the rows are read off the steps' histogram buckets
    (see :func:`_sweep_step_per_op`), because a step record
    carries no per-op percentile fields — the flag says so,
    so a script reading the JSON does not mistake them for
    the exact percentiles a whole run's ``per_op`` carries.
    """
    if best_entry is worst_entry:
        return {
            "from": "worst",
            "to": "best",
            "rows": None,
            "notes": [f"The best and worst runs for {op} in "
                      f"{label} — {step_label} are the same run, "
                      "so there is no best-vs-worst histogram "
                      f"comparison for {op} in this step."],
        }
    notes = []
    cleaned = {}
    for pick, entry, step in (("best", best_entry, best_step),
                              ("worst", worst_entry, worst_step)):
        step_cleaned, reason = _sweep_step_histograms(step)
        if step_cleaned is not None:
            cleaned[pick] = step_cleaned
            continue
        timestamp = entry.get("timestamp", "")[:19].replace("T", " ")
        notes.append(
            f"{label} — {step_label} — {op} ({pick} run, "
            f"{timestamp}): "
            f"{_SWEEP_STEP_HISTOGRAM_REASONS[reason]} No "
            "best-vs-worst histogram comparison is shown for "
            f"{op} in this step.")
    if notes:
        return {
            "from": "worst",
            "to": "best",
            "rows": None,
            "notes": notes,
        }
    rows = [row for row in _sweep_step_histogram_comparison_rows(
        cleaned["worst"], cleaned["best"], worst_step, best_step)
        if row["op"] == op]
    if not rows:
        return {
            "from": "worst",
            "to": "best",
            "rows": None,
            "notes": [f"Neither the worst nor the best run for "
                      f"{op} in {label} — {step_label} carries "
                      f"histogram buckets for {op}, so there is "
                      "no best-vs-worst histogram comparison "
                      f"for {op} in this step."],
        }
    return {
        "from": "worst",
        "to": "best",
        "rows": rows,
        "notes": [],
        "percentiles_from_histograms": True,
    }


def _trend_sweep_step_histogram_comparison(label, step_label,
                                           first_entry, last_entry,
                                           first_step, last_step):
    """The first-to-last per-op histogram comparison for one sweep step.

    ``first_step``/``last_step`` are the step dicts from the
    step's first and last runs in the trend window (see
    :func:`_sweep_trend_lines`); ``label``/``step_label`` name
    the step in the notes. Returns a JSON-serializable dict
    with ``"from": "first"`` and ``"to": "last"``: ``rows`` is
    the shared :func:`_sweep_step_histogram_comparison_rows`
    table — each op's p50/p99 in the first and last runs'
    steps, the p99 change, and the bucket drift — plus each
    side's per-op error count, so a shape move that came with
    failures reads as one — with ``notes`` empty and
    ``percentiles_from_histograms`` True, or ``rows`` is None
    and ``notes`` names why there is no comparison: the step's
    first and last runs are the same run (a step recorded in
    only one run in the window), or one of the steps was
    recorded before 0.49.0, recorded no per-op latencies, or
    carries malformed histograms. The Markdown and JSON views
    both build from this one helper, so the two views cannot
    disagree. The p50/p99 in the rows are read off the steps'
    histogram buckets (see :func:`_sweep_step_per_op`),
    because a step record carries no per-op percentile
    fields — the flag says so, so a script reading the JSON
    does not mistake them for the exact percentiles a whole
    run's ``per_op`` carries.
    """
    if first_entry is last_entry:
        return {
            "from": "first",
            "to": "last",
            "rows": None,
            "notes": [f"The first and last runs for {label} — "
                      f"{step_label} are the same run, so there "
                      "is no first-to-last histogram comparison "
                      "for this step."],
        }
    notes = []
    cleaned = {}
    for pick, entry, step in (("first", first_entry, first_step),
                              ("last", last_entry, last_step)):
        step_cleaned, reason = _sweep_step_histograms(step)
        if step_cleaned is not None:
            cleaned[pick] = step_cleaned
            continue
        timestamp = entry.get("timestamp", "")[:19].replace("T", " ")
        notes.append(
            f"{label} — {step_label} ({pick} run, {timestamp}): "
            f"{_SWEEP_STEP_HISTOGRAM_REASONS[reason]} No "
            "first-to-last histogram comparison is shown for "
            "this step.")
    if notes:
        return {
            "from": "first",
            "to": "last",
            "rows": None,
            "notes": notes,
        }
    return {
        "from": "first",
        "to": "last",
        "rows": _sweep_step_histogram_comparison_rows(
            cleaned["first"], cleaned["last"],
            first_step, last_step),
        "notes": [],
        "percentiles_from_histograms": True,
    }


def _first_last_per_op_deltas(first_entry, last_entry):
    """Per-op ops/sec and p99 deltas for one backend, first to last run.

    ``first_entry``/``last_entry`` are the first and last runs in
    the trend window. Returns the same row list
    :func:`kvbench.compare._per_op_deltas` returns for the compare
    view — one row per op that ran in the last run, with the first
    run as the baseline, so an op the first run never ran carries
    its current numbers with n/a deltas — or None when the first
    and last runs are the same run (a backend with a single run in
    the window) or a side carries no usable per-op numbers (a run
    recorded before 0.22.0, which carries no ``per_op`` at all, or
    a hand-made record with non-numeric per-op stats). The
    Markdown and JSON trend views both build from this one helper,
    so the two views cannot disagree — and the trend table agrees
    with the compare view's table for the same two runs, since
    both come from the same rows. The import is local: compare
    imports this module, so a top-level import would be circular.
    """
    if first_entry is last_entry:
        return None
    from .compare import _per_op_deltas, _per_op_or_none
    first_per_op = _per_op_or_none(first_entry.get("per_op"))
    last_per_op = _per_op_or_none(last_entry.get("per_op"))
    if first_per_op is None or last_per_op is None:
        return None
    # _per_op_deltas reads the last run's p50_ms directly, so a
    # hand-made record without it carries no usable per-op
    # numbers; the first run's p50 is optional there, read
    # through _numeric_or_none. A null p50 is usable too — an
    # error-only op (records since 0.94.0) has no successful
    # samples and no p50 to report — so only a non-null p50 that
    # is not a number invalidates the table. History records key
    # the op count "ops", not "count" — the row shape's "ops"
    # field — and the rows read in SET/GET/INCR/DEL order, so a
    # hand-made record's key order cannot shuffle the table.
    if any(entry.get("p50_ms") is not None
           and not isinstance(entry.get("p50_ms"), (int, float))
           for entry in last_per_op.values()):
        return None

    def _normalized(per_op):
        ordered = {}
        for op in ("SET", "GET", "INCR", "DEL"):
            if op in per_op:
                ordered[op] = dict(per_op[op],
                                   count=per_op[op].get("ops"))
        for op, entry in per_op.items():
            if op not in ordered:
                ordered[op] = dict(entry, count=entry.get("ops"))
        return ordered

    return _per_op_deltas(_normalized(last_per_op),
                          _normalized(first_per_op))


def _sweep_step_first_last_per_op_deltas(first_entry, last_entry,
                                         first_step, last_step):
    """Per-op ops/sec and p99 deltas for one sweep step, first to last run.

    ``first_entry``/``last_entry`` are the first and last runs in
    the trend window that recorded the step, ``first_step``/
    ``last_step`` their step dicts (see
    :func:`_trend_sweep_step_histogram_comparison`). Returns the
    same row list
    :func:`kvbench.compare._sweep_step_per_op_deltas` returns for
    the compare view — one row per op that ran in the last run's
    step, with the first run's step as the baseline, so an op the
    first run never ran carries its current numbers with n/a
    deltas — or None when the first and last runs are the same
    run (a step recorded in only one run in the window) or a
    side carries no usable per-op numbers. The Markdown and JSON
    trend views both build from this one helper, so the two
    views cannot disagree — and the trend table agrees with the
    compare view's table for the same two runs, since both come
    from the same rows. The import is local: compare imports
    this module, so a top-level import would be circular.
    """
    if first_entry is last_entry:
        return None
    from .compare import _sweep_step_per_op_deltas
    return _sweep_step_per_op_deltas(last_step, first_step)


def _best_worst_sweep_step_per_op_deltas(best_entry, worst_entry,
                                         best_step, worst_step):
    """Per-op ops/sec and p99 deltas for one sweep step, best to worst.

    ``best_entry``/``worst_entry`` are the step's best and worst
    runs, ``best_step``/``worst_step`` their step dicts (see
    :func:`_trend_sweep_step_histogram_comparison`). Returns the
    same row list
    :func:`kvbench.compare._sweep_step_per_op_deltas` returns for
    the compare view — one row per op that ran in the best run's
    step, with the best run's step as the current side and the
    worst run's as the baseline, so an op the worst run never
    ran carries its best-run numbers with n/a deltas — or None
    when the best and worst runs are the same run (a step
    recorded in only one run) or a side carries no usable
    per-op numbers. The Markdown and JSON best-worst views
    both build from this one helper, so the two views cannot
    disagree — and the table agrees with the trend view's
    table for the same step, since both come from the same
    rows. The import is local: compare imports this module,
    so a top-level import would be circular.
    """
    if best_entry is worst_entry:
        return None
    from .compare import _sweep_step_per_op_deltas
    return _sweep_step_per_op_deltas(best_step, worst_step)


def _best_worst_per_op_deltas(best_entry, worst_entry):
    """Per-op ops/sec and p99 deltas for one backend, best to worst.

    ``best_entry``/``worst_entry`` are the backend's best and
    worst runs by ops/sec. Returns the same row list
    :func:`kvbench.compare._per_op_deltas` returns for the
    compare view — one row per op that ran in the best run, with
    the best run as the current side and the worst run as the
    baseline, so an op the worst run never ran carries its
    best-run numbers with n/a deltas — or None when the best and
    worst runs are the same run (a backend with a single run) or
    a side carries no usable per-op numbers (a run recorded
    before 0.22.0, which carries no ``per_op`` at all, or a
    hand-made record with non-numeric per-op stats). The
    Markdown and JSON best-worst views both build from this one
    helper, so the two views cannot disagree — and the table
    agrees with the trend view's table for the same two runs,
    since both come from the same rows. The import is local:
    compare imports this module, so a top-level import would be
    circular.
    """
    if best_entry is worst_entry:
        return None
    from .compare import _per_op_deltas, _per_op_or_none
    best_per_op = _per_op_or_none(best_entry.get("per_op"))
    worst_per_op = _per_op_or_none(worst_entry.get("per_op"))
    if best_per_op is None or worst_per_op is None:
        return None
    # _per_op_deltas reads the best run's p50_ms directly, so a
    # hand-made record without it carries no usable per-op
    # numbers; the worst run's p50 is optional there, read
    # through _numeric_or_none. A null p50 is usable too — an
    # error-only op (records since 0.94.0) has no successful
    # samples and no p50 to report — so only a non-null p50 that
    # is not a number invalidates the table. History records key
    # the op count "ops", not "count" — the row shape's "ops"
    # field — and the rows read in SET/GET/INCR/DEL order, so a
    # hand-made record's key order cannot shuffle the table.
    if any(entry.get("p50_ms") is not None
           and not isinstance(entry.get("p50_ms"), (int, float))
           for entry in best_per_op.values()):
        return None

    def _normalized(per_op):
        ordered = {}
        for op in ("SET", "GET", "INCR", "DEL"):
            if op in per_op:
                ordered[op] = dict(per_op[op],
                                   count=per_op[op].get("ops"))
        for op, entry in per_op.items():
            if op not in ordered:
                ordered[op] = dict(entry, count=entry.get("ops"))
        return ordered

    return _per_op_deltas(_normalized(best_per_op),
                          _normalized(worst_per_op))


def _best_worst_sweep_pairs(runs):
    """Per-sweep-step best-vs-worst picks for one backend, as data.

    ``runs`` are the backend's recorded runs (oldest first).
    Yields one tuple per sweep step that ran — one keyspace size,
    one client count, one value size, one pipeline depth, one
    read:write ratio — with the step's kind, step key, label and
    unit, its raw value and the step label the report renders,
    the best and worst runs for that step by the step's own
    ops/sec with the percentage changes between them, each
    pick carrying the step's total error count under
    ``errors`` (its per-op counts summed, None for a step
    recorded before 0.95.0), and the
    history entries those picks came from — plus the same pick
    per operation type that ran in the step, under ``per_op``
    (op name to best/worst numbers, the percentage changes
    between them, and the history entries those picks came
    from): each op's best and worst runs by that op's step
    ops/sec, derived from the step's per-op histograms (see
    :func:`_sweep_step_op_numbers`), so a slow-write step that
    still won overall still shows up as the worst SET step.
    The Markdown and JSON views both build from these picks, so
    the two views cannot disagree. A step recorded in only one
    run has that run as both best and worst, with 0.0% deltas;
    a step that never ran gets no entry at all, and a step
    whose recorded ops/sec is not a number is skipped instead
    of crashing the comparison. A step recorded before 0.49.0
    with no error counts either, one recorded with no per-op
    latencies and no errors, or one whose recorded histograms
    are malformed and which carries no errors, carries no
    per-op picks; an op whose attempts all failed is picked by
    its 0 ops/sec, with no histogram block to draw.
    """
    for kind, step_key, label, unit in _SWEEP_KINDS:
        steps = sorted({
            step.get(step_key)
            for entry in runs
            for step in (entry.get("sweeps") or {}).get(kind, [])
            if isinstance(step, dict)
            and isinstance(step.get(step_key), (int, float, str))
        })
        for step_value in steps:
            if isinstance(step_value, str):
                # A mix ratio reads as "90:10 read:write", not
                # "90:10, read:write" — a string step value has no
                # thousands separator to apply.
                step_label = f"{step_value} {unit}"
            else:
                step_label = f"{step_value:,} {unit}"
            pairs = []
            op_runs = {}
            for entry in runs:
                step = _sweep_step_entry(entry, kind, step_key,
                                         step_value)
                if step is None:
                    continue
                numbers = _run_numbers(
                    step,
                    error_count=_sweep_step_total_error_count)
                if numbers is None:
                    continue
                # A step carries no timestamp of its own; the
                # table shows the run it came from.
                numbers["timestamp"] = entry.get(
                    "timestamp", "")[:19].replace("T", " ")
                pairs.append((entry, numbers))
                # Per-op numbers for this step, derived from
                # its per-op histograms — a step record carries
                # no per-op ops/sec of its own — so each op's
                # best and worst runs are picked by that op's
                # step ops/sec, independently of the overall
                # pick. A step with no usable histograms
                # contributes no per-op runs.
                op_numbers = _sweep_step_op_numbers(
                    step, numbers["timestamp"])
                if op_numbers is None:
                    continue
                for op, op_number in op_numbers.items():
                    op_runs.setdefault(op, []).append(
                        (entry, op_number))
            pair = _best_worst_pair(pairs)
            if pair is None:
                continue
            best, worst, ops_delta, p99_delta = pair
            best_entry = next(entry for entry, numbers in pairs
                              if numbers is best)
            worst_entry = next(entry for entry, numbers in pairs
                               if numbers is worst)
            per_op = {}
            for op in ("SET", "GET", "INCR", "DEL"):
                if op not in op_runs:
                    continue
                op_pair = _best_worst_pair(op_runs[op])
                if op_pair is None:
                    continue
                op_best, op_worst, op_ops_delta, op_p99_delta = \
                    op_pair
                op_best_entry = next(
                    entry for entry, numbers in op_runs[op]
                    if numbers is op_best)
                op_worst_entry = next(
                    entry for entry, numbers in op_runs[op]
                    if numbers is op_worst)
                per_op[op] = (op_best, op_worst, op_ops_delta,
                              op_p99_delta, op_best_entry,
                              op_worst_entry)
            yield (kind, step_key, label, unit, step_value,
                   step_label, best, worst, ops_delta, p99_delta,
                   best_entry, worst_entry, per_op)


def _best_worst_sweep_lines(runs):
    """Per-sweep-step best-vs-worst sections for one backend.

    ``runs`` are the backend's recorded runs (oldest first).
    Each sweep step that ran — one keyspace size, one client
    count, one value size, one pipeline depth, one read:write
    ratio — gets its own best-vs-worst table: the best and worst
    runs for that step by the step's own ops/sec, with the p99
    and the step's total error count for each (summed from its
    per-op counts, n/a for a step recorded before 0.95.0) and
    the percentage change between them — the same
    table shape as the overall and per-op best/worst tables,
    built from the same ``_best_worst_lines`` helper, so the
    views cannot disagree — followed by the step's per-op
    latency histograms from its best and worst runs, drawn with
    the same shared helper the trend's per-step blocks use, so
    a p99 move in a step names the op whose latency shape
    moved — followed by the step's per-op histogram comparison
    between its best and worst runs (each op's p50/p99 in the
    two steps, the p99 change, and the bucket drift), built
    from the same shared helper the JSON view uses, so the
    views cannot disagree — followed by the same table per
    operation type that ran in the step, each followed by that
    op's histograms for its own best and worst runs — the
    per-op picks are independent of the overall pick, so a
    slow-write step that still won overall shows its own shape
    — and that op's own per-op histogram comparison table, or
    a note naming why there is no comparison for the op — and
    the step's per-op ops/sec and p99 delta table, best run to
    worst, one row per op that ran in the step, from the same
    shared helper the JSON carries for the step, so a step
    whose throughput moved also shows which op moved. The
    picks come from the shared ``_best_worst_sweep_pairs``
    helper the JSON view uses too.
    A step recorded in only one run has that run as both
    best and worst, with 0.0% deltas, and renders a note
    naming that instead of a comparison table; a step recorded
    before 0.49.0, one recorded with no per-op latencies, or
    one whose recorded histograms are malformed renders a note
    naming the reason instead of a block or a table, and
    carries no per-op sections at all. A step
    that never ran gets no section at all, and a step whose
    recorded ops/sec is not a number is skipped instead of
    crashing the comparison.
    """
    lines = []
    for (kind, step_key, label, unit, step_value, step_label,
         best, worst, ops_delta, p99_delta,
         best_entry, worst_entry, per_op) in \
            _best_worst_sweep_pairs(runs):
        lines.extend(_best_worst_lines(
            f"{label} — {step_label}", best, worst,
            ops_delta, p99_delta))
        best_step = _sweep_step_entry(best_entry, kind, step_key,
                                      step_value)
        worst_step = _sweep_step_entry(worst_entry, kind, step_key,
                                       step_value)
        # The step's per-op latency histograms from its best
        # and worst runs — the same shared helper the
        # trend's per-step blocks use, so a p99 move in the
        # step names the op whose latency shape moved.
        lines.extend(_sweep_step_histogram_block(
            label, step_label, best_entry, best_step, "best"))
        lines.append("")
        lines.extend(_sweep_step_histogram_block(
            label, step_label, worst_entry, worst_step, "worst"))
        lines.append("")
        # The step's per-op histogram comparison between its
        # best and worst runs — the same table the overall
        # best-vs-worst comparison renders, built from the same
        # shared rows, so a p99 move in a step shows how each
        # op's latency shape moved. A step with a single run,
        # or steps without usable histograms, gets a note
        # naming the reason instead of a table.
        comparison = _best_worst_sweep_histogram_comparison(
            label, step_label, best_entry, worst_entry,
            best_step, worst_step)
        if comparison["rows"] is not None:
            lines.extend(_histogram_comparison_table_lines(
                f"#### {label} — {step_label} — per-op histogram "
                "comparison — best vs worst run",
                "worst", "best", comparison["rows"]))
        else:
            for note in comparison["notes"]:
                lines.append(f"- {note}")
            lines.append("")
        # The same table per operation type that ran in the
        # step — each op's own best and worst runs by that op's
        # step ops/sec, so a slow-write step that still won
        # overall still shows up as the worst SET step — each
        # followed by that op's histograms for its own best and
        # worst runs, and that op's own histogram comparison
        # table, or a note naming why there is none.
        for op in ("SET", "GET", "INCR", "DEL"):
            pick = per_op.get(op)
            if pick is None:
                continue
            (op_best, op_worst, op_ops_delta, op_p99_delta,
             op_best_entry, op_worst_entry) = pick
            lines.extend(_best_worst_lines(
                f"{label} — {step_label} — {op}",
                op_best, op_worst, op_ops_delta, op_p99_delta))
            # That op's histogram for its own best and worst
            # runs — the per-op picks are independent of the
            # overall picks, so their shapes live here, not in
            # the overall blocks above.
            for pick_label, op_numbers in (
                    ("best", op_best), ("worst", op_worst)):
                histogram = op_numbers.get("histogram")
                if histogram is None:
                    continue
                lines.extend(_per_op_histogram_block(
                    f"#### {label} — {step_label} — {op} — "
                    f"latency histogram ({pick_label} run)",
                    {op: histogram}))
            # That op's own histogram comparison — its p50/p99
            # in its worst and best runs' steps, the p99 change
            # and the bucket drift, from the same shared helper
            # the JSON carries for the op, so the table's
            # numbers agree with the JSON and with the step
            # comparison's row for the op. When there is
            # nothing to compare — the same run is both best
            # and worst for the op, or a step recorded before
            # 0.49.0, with no per-op latencies, or with
            # malformed histograms — a note names the reason
            # instead of a table.
            op_comparison = \
                _best_worst_sweep_per_op_histogram_comparison(
                    label, step_label, op_best_entry,
                    op_worst_entry,
                    _sweep_step_entry(op_best_entry, kind,
                                      step_key, step_value),
                    _sweep_step_entry(op_worst_entry, kind,
                                      step_key, step_value),
                    op)
            if op_comparison["rows"] is not None:
                lines.extend(_histogram_comparison_table_lines(
                    f"#### {label} — {step_label} — {op} "
                    "histogram comparison — best vs worst run",
                    "worst", "best", op_comparison["rows"]))
            else:
                for note in op_comparison["notes"]:
                    lines.append(f"- {note}")
                lines.append("")
        # The step's per-op ops/sec and p99 deltas, best run to
        # worst — one row per op that ran in the step, from the
        # same shared helper the JSON carries for the step, so
        # a step whose throughput moved also shows which op
        # moved. A step recorded in only one run has no
        # best-vs-worst to compare, and a step with no usable
        # per-op numbers carries no table; both cases are
        # already named by the histogram comparison note above.
        deltas = _best_worst_sweep_step_per_op_deltas(
            best_entry, worst_entry, best_step, worst_step)
        if deltas is not None:
            lines += _per_op_delta_table_lines(
                f"{label} — {step_label} — per-op p99 / "
                "ops-sec deltas (best vs worst)",
                deltas,
                current_label="best", baseline_label="worst")
        lines.append("")
    return lines


def _best_worst_sweep_entries(runs):
    """Per-sweep-step best-vs-worst sections for one backend, as data.

    ``runs`` are the backend's recorded runs (oldest first).
    One entry per sweep step that ran — one keyspace size, one
    client count, one value size, one pipeline depth, one
    read:write ratio — with the step's kind, label and raw value,
    the step label the Markdown view renders, the best and worst
    runs for that step by the step's own ops/sec with the
    percentage changes between them and each pick's step total
    error count under ``errors`` (its per-op counts summed,
    None for a step recorded before 0.95.0), and the step's per-op
    latency histograms from both runs under ``histograms_by_op``
    on the best and worst numbers — plus the step's per-op
    histogram comparison under ``histogram_comparison`` (each
    op's p50/p99 in the worst and best runs' steps, the p99
    change, and the bucket drift, or notes naming why there is
    none — the same comparison the Markdown view renders, built
    from the same shared helper). Each entry also carries the
    step's per-op ops/sec and p99 deltas, best run to worst,
    under ``per_op_deltas`` — one row per op that ran in the
    step, with the best and worst runs' step ops/sec and p99
    and the percentage change of each, or None when the step
    was recorded in only one run or a side carries no usable
    per-op numbers — the same rows the Markdown view renders
    for the step, built from the same shared helper, so a
    script reading the JSON sees what the table shows. Each
    entry also carries the
    same pick per operation type that ran in the step under
    ``per_op`` — op name to the best and worst runs by that
    op's step ops/sec, the percentage changes between them,
    the op's histogram bucket list on each pick under
    ``histogram``, and the op's own histogram comparison under
    ``histogram_comparison`` — the same per-op sections the
    Markdown view renders, built from the same shared picks,
    so the two views cannot disagree. A pick whose step carries
    no drawable histograms contributes a note under ``notes``
    naming the reason instead — recorded before 0.49.0, no
    per-op latencies, or malformed histograms — the same reasons
    the Markdown view renders, built from the same shared
    helper, so a script reading the JSON sees what the table
    shows. A step with no usable histograms carries no
    ``per_op`` picks at all. The picks come from the shared
    ``_best_worst_sweep_pairs`` helper the Markdown view uses
    too, so the two views cannot disagree.
    """
    entries = []
    for (kind, step_key, label, unit, step_value, step_label,
         best, worst, ops_delta, p99_delta,
         best_entry, worst_entry, per_op_pairs) in \
            _best_worst_sweep_pairs(runs):
        best_numbers = dict(best)
        worst_numbers = dict(worst)
        notes = []
        best_step = _sweep_step_entry(best_entry, kind, step_key,
                                      step_value)
        worst_step = _sweep_step_entry(worst_entry, kind, step_key,
                                       step_value)
        for pick, numbers, entry, step in (
                ("best", best_numbers, best_entry, best_step),
                ("worst", worst_numbers, worst_entry, worst_step)):
            cleaned, reason = _sweep_step_histograms(step)
            if cleaned is not None:
                numbers["histograms_by_op"] = cleaned
            else:
                timestamp = entry.get("timestamp", "")[:19].replace(
                    "T", " ")
                notes.append(
                    f"{label} — {step_label} ({pick} run, "
                    f"{timestamp}): "
                    f"{_SWEEP_STEP_HISTOGRAM_REASONS[reason]}")
        per_op = {}
        for op, (op_best, op_worst, op_ops_delta, op_p99_delta,
                 op_best_entry, op_worst_entry) in \
                per_op_pairs.items():
            per_op[op] = {
                "best": op_best,
                "worst": op_worst,
                "ops_sec_delta_pct": op_ops_delta,
                "p99_delta_pct": op_p99_delta,
                "histogram_comparison":
                    _best_worst_sweep_per_op_histogram_comparison(
                        label, step_label, op_best_entry,
                        op_worst_entry,
                        _sweep_step_entry(op_best_entry, kind,
                                          step_key, step_value),
                        _sweep_step_entry(op_worst_entry, kind,
                                          step_key, step_value),
                        op),
            }
        entries.append({
            "kind": kind,
            "label": label,
            "step": step_value,
            "step_label": step_label,
            "best": best_numbers,
            "worst": worst_numbers,
            "ops_sec_delta_pct": ops_delta,
            "p99_delta_pct": p99_delta,
            "per_op": per_op,
            "histogram_comparison": _best_worst_sweep_histogram_comparison(
                label, step_label, best_entry, worst_entry,
                best_step, worst_step),
            "per_op_deltas": _best_worst_sweep_step_per_op_deltas(
                best_entry, worst_entry, best_step, worst_step),
            "notes": notes,
        })
    return entries


def best_worst_comparison(entries, workload=None):
    """Best-run vs worst-run comparison per backend.

    ``entries`` are in file order (oldest first). Each backend
    gets its best run (highest ops/sec) and its worst run
    (lowest), with ops/sec, p99 and the total error count
    (``errors``, None for a record with no numeric count) for
    each and the percentage change between them — best vs worst, so a wide spread says
    the backend's performance varies a lot run to run, while a
    narrow one says it is steady. The same pick is made per
    operation type (SET, GET, INCR, DEL) from the per-op data, so a
    slow-write run that still won overall still shows up as the
    worst SET run; each per-op pick also carries that op's
    error count under ``errors`` (None for a run recorded
    before 0.92.0), so an op that got faster while failing
    more does not read as a pure win there either. Each picked run also carries its per-operation
    latency histograms — the best and worst runs' full
    ``histograms_by_op`` maps, and each per-op pick's own
    ``histogram`` bucket list — the same log-spaced buckets the
    single-run report uses, so a p99 move names the op whose
    latency shape moved. Each per-op section also carries its
    own ``histogram_comparison`` — that op's p50/p99 in its
    worst and best runs, the p99 change, and the bucket drift,
    built from the same shared rows as the overall comparison,
    so the per-op numbers agree with the overall table's row
    for that op — under ``rows`` with ``"from": "worst"`` and
    ``"to": "best"``, or under ``notes`` naming why there is
    none (the same run is both best and worst for the op, a
    run recorded before 0.43.0, a run with no per-op
    latencies, or malformed histograms). Each backend also carries a
    ``histogram_comparison`` between its best and worst runs —
    the same per-op table the trend's first-to-last comparison
    renders (each op's p50/p99 in the worst and best runs, the
    p99 change, and the bucket drift), built from the same
    shared rows, so the two views cannot disagree — under
    ``rows`` with ``"from": "worst"`` and ``"to": "best"``, or
    under ``notes`` naming why there is none (a single run, a
    run recorded before 0.43.0, a run with no per-op latencies,
    or malformed histograms). Each backend also carries the
    per-op ops/sec and p99 deltas, best run to worst, under
    ``per_op_deltas`` — one row per op that ran, with the best
    and worst runs' ops/sec and p99 and the percentage change
    of each, or None when the backend was recorded in only one
    run or a side carries no usable per-op numbers — so a
    backend whose throughput swung also shows which op moved,
    not just its tail. Each backend also carries a
    ``sweeps`` list — one entry per sweep step that ran, with
    the step's best and worst runs by the step's own ops/sec,
    the percentage changes between them, and the step's per-op
    latency histograms from both runs (or notes naming why a
    pick has none) — plus the step's per-op histogram
    comparison under ``histogram_comparison`` (each op's p50/p99
    in the worst and best runs' steps, the p99 change, and the
    bucket drift, or notes naming why there is none) — plus
    the step's per-op ops/sec and p99 deltas, best run to
    worst, under ``per_op_deltas`` (one row per op that ran
    in the step, or None when the step was recorded in only
    one run or a side carries no usable per-op numbers) — plus
    the same pick per operation type that ran in the step
    under ``per_op`` (each op's best and worst runs by that
    op's step ops/sec, derived from the step's per-op
    histograms, with the deltas, the op's histogram bucket
    list on each pick, and the op's own histogram comparison)
    — the same sections the Markdown view renders, built from
    the same shared picks, so the JSON and Markdown views
    cannot disagree. When ``workload`` is given (a
    workload dict in the shape of a history record's
    ``workload``), only runs whose workload matches it are
    considered — the same apples-to-apples rule
    ``--compare-same-workload`` uses, so a quick smoke run
    never becomes the worst run next to a full-size one. A
    backend with a single usable run has that run as both best
    and worst, with 0.0% deltas; runs recorded before 0.22.0
    carry no ``per_op`` data and simply get no per-op sections,
    and runs recorded before 0.43.0 carry no
    ``histograms_by_op`` data and simply carry no histograms.

    Returns a JSON-serializable dict with a ``backends`` list.
    """
    if workload is not None:
        entries = [e for e in entries
                   if workload_matches(e.get("workload"), workload)]
    by_backend = {}
    for entry in entries:
        by_backend.setdefault(entry.get("backend", "?"), []).append(entry)
    backends = []
    for backend, runs in by_backend.items():
        usable = [(e, _run_numbers(
            e, _histograms_or_none(e.get("histograms_by_op")),
            error_count=_total_error_count))
            for e in runs]
        usable = [(e, n) for e, n in usable if n is not None]
        pair = _best_worst_pair(usable)
        if pair is None:
            continue
        best, worst, ops_delta, p99_delta = pair
        best_entry = next(entry for entry, numbers in usable
                          if numbers is best)
        worst_entry = next(entry for entry, numbers in usable
                           if numbers is worst)
        per_op = {}
        for op in ("SET", "GET", "INCR", "DEL"):
            op_runs = []
            for entry in runs:
                op_entry = (entry.get("per_op") or {}).get(op)
                if not isinstance(op_entry, dict):
                    continue
                numbers = _run_numbers(
                op_entry, error_count=_total_error_count)
                if numbers is None:
                    continue
                # A per-op entry carries no timestamp of its own;
                # the table shows the run it came from.
                numbers["timestamp"] = entry.get(
                    "timestamp", "")[:19].replace("T", " ")
                # The op's histogram lives on the record, not on
                # the per-op entry — the same buckets the overall
                # run's map carries for this op, so the per-op
                # pick's shape cannot disagree with the run's.
                histograms = _histograms_or_none(
                    entry.get("histograms_by_op"))
                if histograms is not None and op in histograms:
                    numbers["histogram"] = histograms[op]
                op_runs.append((entry, numbers))
            op_pair = _best_worst_pair(op_runs)
            if op_pair is None:
                continue
            op_best, op_worst, op_ops_delta, op_p99_delta = op_pair
            per_op[op] = {
                "best": op_best,
                "worst": op_worst,
                "ops_sec_delta_pct": op_ops_delta,
                "p99_delta_pct": op_p99_delta,
                # That op's own histogram comparison — its
                # p50/p99 in its worst and best runs, the p99
                # change and the bucket drift — built from the
                # same shared rows as the overall comparison,
                # so the per-op numbers agree with the overall
                # table's row for the op.
                "histogram_comparison":
                    _best_worst_per_op_histogram_comparison(
                        op_runs, op_best, op_worst, op),
            }
        backends.append({
            "backend": backend,
            "runs": len(usable),
            "best": best,
            "worst": worst,
            "ops_sec_delta_pct": ops_delta,
            "p99_delta_pct": p99_delta,
            "per_op": per_op,
            "per_op_deltas": _best_worst_per_op_deltas(
                best_entry, worst_entry),
            "histogram_comparison": _best_worst_histogram_comparison(
                usable, best, worst),
            "sweeps": _best_worst_sweep_entries(runs),
        })
    return {
        "workload": workload,
        "backends": backends,
    }


def _fmt_ops_sec(value):
    return f"{value:,.0f}" if isinstance(value, (int, float)) else "-"


def _fmt_p99(value):
    return f"{value:.3f}" if isinstance(value, (int, float)) else "-"


def _fmt_delta(value):
    return f"{value:+.1f}%" if value is not None else "n/a"


def _best_worst_lines(title, best, worst, ops_delta, p99_delta):
    """One best-vs-worst table: ops/sec and p99 side by side.

    When either pick carries an error count (the overall
    pick since 0.101.0, the sweep-step pick since 0.102.0,
    each sweep step's per-op picks, and the overall per-op
    picks since 0.103.0, whose numbers carry that op's count)
    an Errors row follows the p99 row — n/a for a
    side whose count is unknown, and no percentage change,
    since a count that rose from 0 has none.
    """
    lines = [
        f"#### {title}",
        "",
        "| | Best run | Worst run | Best vs worst |",
        "| --- | ---: | ---: | ---: |",
        f"| Time (UTC) | {best['timestamp']} | "
        f"{worst['timestamp']} | |",
        f"| Ops/sec | {_fmt_ops_sec(best['ops_per_sec'])} | "
        f"{_fmt_ops_sec(worst['ops_per_sec'])} | "
        f"{_fmt_delta(ops_delta)} |",
        f"| p99 (ms) | {_fmt_p99(best['p99_ms'])} | "
        f"{_fmt_p99(worst['p99_ms'])} | "
        f"{_fmt_delta(p99_delta)} |",
    ]
    if "errors" in best or "errors" in worst:
        lines.append(
            f"| Errors | {_fmt_error_count(best.get('errors'))} | "
            f"{_fmt_error_count(worst.get('errors'))} | |")
    lines.append("")
    return lines


def _describe_workload(workload):
    """A one-line summary of a workload dict for the filter note."""
    if not isinstance(workload, dict):
        return ""
    mix = workload.get("mix") or {}
    parts = []
    if workload.get("ops") is not None:
        parts.append(f"ops={workload['ops']:,}")
    if workload.get("duration_s") is not None:
        parts.append(f"duration={workload['duration_s']}s")
    parts.append(f"clients={workload.get('clients')}")
    parts.append(f"keys={workload.get('keys')}")
    parts.append(
        f"mix={mix.get('set')}:{mix.get('get')}:{mix.get('incr')}")
    parts.append(f"pipeline={workload.get('pipeline')}")
    if workload.get("distribution") not in (None, "uniform"):
        parts.append(f"distribution={workload['distribution']}")
    return ", ".join(parts)


def format_best_worst(entries, workload=None):
    """Render the best-vs-worst comparison as Markdown.

    One section per backend: a table with the best and worst
    runs' ops/sec, p99 and total error counts and the
    percentage change between them, then a per-op ops/sec and p99 delta table between the
    best and worst runs — one row per op that ran, built from
    the same shared helper the JSON carries, so a backend whose
    throughput swung also shows which op moved — then the
    per-operation latency histograms of the best and worst runs,
    then a per-op histogram comparison between the two runs — each op's p50/p99 in the worst and best runs,
    the p99 change, and the bucket drift, built from the same
    shared rows as the trend's first-to-last comparison, so the
    views cannot disagree — then the same table per operation
    type that ran, each pick carrying that op's error count in
    an Errors row (n/a for a run recorded before 0.92.0), each
    followed by that op's histograms for its
    own best and worst runs — the per-op picks are independent of the
    overall picks, so a slow-write run that still won overall
    shows its own shape — and that op's own per-op histogram
    comparison table — its p50/p99 in its worst and best runs,
    the p99 change, and the bucket drift, built from the same
    shared rows as the overall comparison, so the per-op numbers
    agree with the overall table's row for the op — or a note
    naming why there is no comparison for the op. Each sweep step that ran then gets its
    own best-vs-worst section — the best and worst runs for that
    step by the step's own ops/sec, each pick's step total error
    count alongside (summed from its per-op counts, n/a for a
    step recorded before 0.95.0), with the step's per-op
    latency histograms from both runs, drawn with the same
    shared helper the trend's per-step blocks use, so a p99 move
    in a step names the op whose latency shape moved — followed
    by the step's per-op histogram comparison between its best
    and worst runs, built from the same shared helper the JSON
    view uses — followed by the same table per operation type
    that ran in the step, each followed by that op's histograms
    for its own best and worst runs by that op's step ops/sec
    and that op's own histogram comparison table, or a note
    naming why there is none. A backend
    with a single run, or runs without usable histograms, gets a
    note naming the reason instead of a comparison table. When
    ``workload`` is given, only runs matching it were compared,
    and the header says which workload that was. An empty history
    — or a filter that matches nothing — prints the same "No runs
    recorded yet" message as ``--trend``. Runs recorded before
    0.43.0 carry no per-op histograms and render a note instead
    of histogram blocks; a sweep step recorded before 0.49.0
    carries no per-step histograms and renders a note instead
    of a block.
    """
    comparison = best_worst_comparison(entries, workload=workload)
    if not comparison["backends"]:
        return "No runs recorded yet. Re-run a benchmark with --history."
    sections = ["## kvbench best vs worst run", ""]
    if workload is not None:
        sections.append(
            "Only runs with the same workload as the latest "
            "recorded run are compared "
            f"({_describe_workload(workload)}).")
        sections.append("")
        entries = [e for e in entries
                   if workload_matches(e.get("workload"), workload)]
    by_backend = {}
    for entry in entries:
        by_backend.setdefault(entry.get("backend", "?"), []).append(entry)
    for backend in comparison["backends"]:
        sections.append(f"### {backend['backend']}")
        sections.append("")
        if backend["runs"] == 1:
            sections.append(
                "A single recorded run is both the best and the "
                "worst — there is no spread to compare yet.")
            sections.append("")
        sections.extend(_best_worst_lines(
            "Overall", backend["best"], backend["worst"],
            backend["ops_sec_delta_pct"], backend["p99_delta_pct"]))
        # The per-op ops/sec and p99 deltas, best run to worst
        # — one row per op that ran, from the same shared helper
        # the JSON carries for the backend, so a backend whose
        # throughput swung also shows which op moved. A backend
        # with a single run has no best-vs-worst to compare, and
        # a run with no usable per-op numbers carries no table;
        # both cases are already named by the histogram
        # comparison note below.
        deltas = backend["per_op_deltas"]
        if deltas is not None:
            sections.extend(_per_op_delta_table_lines(
                "Per-op p99 / ops-sec deltas (best vs worst)",
                deltas,
                current_label="best", baseline_label="worst"))
        # Per-operation latency histograms for the best and worst
        # runs — the same shared histogram-block helper the
        # single-run report and the compare view use, so the
        # shapes cannot disagree. Runs recorded before 0.43.0
        # carry no histograms, so those backends get a note
        # instead of blocks.
        sections.extend(_per_op_histogram_block(
            "#### Per-op latency histogram — best run",
            backend["best"].get("histograms_by_op")))
        sections.extend(_per_op_histogram_block(
            "#### Per-op latency histogram — worst run",
            backend["worst"].get("histograms_by_op")))
        if (not backend["best"].get("histograms_by_op")
                and not backend["worst"].get("histograms_by_op")):
            sections.append(
                f"- {backend['backend']}: the history file carries "
                "no per-op histograms, so no histograms are shown.")
            sections.append("")
        # Per-op histogram comparison between the best and worst
        # runs — the same table the trend's first-to-last
        # comparison renders, built from the same shared rows,
        # so a p99 move between the runs shows how each op's
        # latency shape moved. A backend with a single run, or
        # runs without usable histograms, gets a note naming the
        # reason instead of a table.
        histogram_comparison = backend["histogram_comparison"]
        if histogram_comparison["rows"] is not None:
            sections.extend(_histogram_comparison_table_lines(
                "#### Per-op histogram comparison — best vs worst run",
                "worst", "best", histogram_comparison["rows"]))
        else:
            for note in histogram_comparison["notes"]:
                sections.append(f"- {note}")
            sections.append("")
        for op in ("SET", "GET", "INCR", "DEL"):
            op_entry = backend["per_op"].get(op)
            if op_entry is None:
                continue
            sections.extend(_best_worst_lines(
                f"{op}", op_entry["best"], op_entry["worst"],
                op_entry["ops_sec_delta_pct"],
                op_entry["p99_delta_pct"]))
            # That op's histogram for its own best and worst
            # runs — the per-op picks are independent of the
            # overall picks, so their shapes live here, not in
            # the overall blocks above.
            for label, pick in (("best", op_entry["best"]),
                                ("worst", op_entry["worst"])):
                histogram = pick.get("histogram")
                if histogram is None:
                    continue
                sections.extend(_per_op_histogram_block(
                    f"#### {op} — latency histogram ({label} run)",
                    {op: histogram}))
            # That op's own histogram comparison — its p50/p99
            # in its worst and best runs, the p99 change and
            # the bucket drift, from the same shared rows the
            # JSON carries for the op, so the table's numbers
            # agree with the JSON and with the overall
            # comparison's row for the op. When there is
            # nothing to compare — the same run is both best
            # and worst for the op, or a run recorded before
            # 0.43.0, with no per-op latencies, or with
            # malformed histograms — a note names the reason
            # instead of a table.
            comparison = op_entry["histogram_comparison"]
            if comparison["rows"] is not None:
                sections.extend(_histogram_comparison_table_lines(
                    f"#### {op} histogram comparison — "
                    "best vs worst run",
                    "worst", "best", comparison["rows"]))
            else:
                for note in comparison["notes"]:
                    sections.append(f"- {note}")
                sections.append("")
        # Per-sweep-step best-vs-worst: each step that ran gets
        # its own table and the step's per-op histograms from
        # its best and worst runs — the same shared helper the
        # trend's per-step blocks use — so a p99 move in a step
        # names the op whose latency shape moved.
        sections.extend(_best_worst_sweep_lines(
            by_backend.get(backend["backend"], [])))
    return "\n".join(sections)


def write_best_worst(path, entries, workload=None):
    """Render the best-vs-worst comparison and write it to ``path``.

    Creates the parent directory when needed. Returns the rendered
    text — the same text ``--best-worst`` prints to stdout — so
    the file can be committed or attached to a report.
    """
    text = format_best_worst(entries, workload=workload)
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
        if not text.endswith("\n"):
            f.write("\n")
    return text


def write_best_worst_json(path, entries, workload=None):
    """Write the best-vs-worst comparison as JSON to ``path``.

    Creates the parent directory when needed. Returns the
    comparison dict — the same shape ``best_worst_comparison``
    returns — so a script can read the spread without parsing
    the Markdown table. Each backend carries its per-op
    ops/sec and p99 deltas under ``per_op_deltas`` — one row
    per op that ran, with the best and worst runs' ops/sec and
    p99 and the percentage change of each, or None when the
    backend was recorded in only one run or a side carries no
    usable per-op numbers — and its per-op sections under
    ``per_op`` — each op's best and worst runs,
    the deltas, the op's histogram from both runs, and the
    op's own per-op histogram comparison under
    ``histogram_comparison`` — and its per-step sweep sections
    under ``sweeps`` — one entry per step that ran,
    with the step's best and worst runs, the deltas, the step's
    per-op histograms from both runs, the step's per-op
    histogram comparison between them, and the step's per-op
    ops/sec and p99 deltas under ``per_op_deltas`` — the same
    sections the Markdown view renders.
    """
    comparison = best_worst_comparison(entries, workload=workload)
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(comparison, f, indent=2)
        f.write("\n")
    return comparison


def _parse_record_timestamp(record):
    """A record's timestamp as an aware datetime, or None.

    Records written by kvbench carry ISO timestamps with a UTC
    offset; a record with a missing or unparseable timestamp
    cannot be dated, so pruning by age leaves it alone rather
    than guessing.
    """
    text = record.get("timestamp")
    if not isinstance(text, str):
        return None
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def prune_history(path, keep=None, before=None, backends=None,
                  allow_all=False, dry_run=False):
    """Prune old runs from the history file, per backend.

    ``keep`` keeps the N most recent runs of each backend;
    ``before`` (an aware datetime) drops runs older than that
    time; both may be given, and a run must pass both to stay.
    ``backends`` limits the prune to the named backends — other
    backends are left alone entirely. With ``allow_all`` every
    run of the selected backends is removed (``keep`` and
    ``before`` must be None then); without it a backend is never
    left with zero runs, so a prune that would empty a backend
    raises ValueError instead of deleting its whole history —
    pass ``allow_all`` explicitly to clear a backend out. A dry
    run computes the same selection but writes nothing.

    Returns a summary dict: total removed and kept counts, and
    per backend the removed and kept counts plus the timestamp
    range of the removed runs (oldest to newest, or None when
    nothing was removed for that backend). The file is rewritten
    atomically (temp file + rename), keeping the surviving runs
    in their original order; corrupt lines are dropped on
    rewrite, since ``load_history`` already skips them.
    """
    entries = load_history(path)
    if not entries:
        return {"removed": 0, "kept": 0, "backends": {},
                "dry_run": dry_run}
    # Group runs per backend, keeping first-seen backend order;
    # the selection is per backend, so a busy backend never
    # crowds a quiet one out of the history.
    by_backend = {}
    for entry in entries:
        by_backend.setdefault(entry.get("backend", "?"), []).append(entry)
    selected = set(backends) if backends else None
    kept_ids = set()
    summary_backends = {}
    for backend, runs in by_backend.items():
        if selected is not None and backend not in selected:
            for entry in runs:
                kept_ids.add(id(entry))
            summary_backends[backend] = {
                "removed": 0, "kept": len(runs), "removed_range": None,
            }
            continue
        if allow_all:
            remove = list(runs)
        else:
            remove = []
            keep_from = len(runs) - keep if keep is not None else 0
            for index, entry in enumerate(runs):
                if index < keep_from:
                    remove.append(entry)
                    continue
                timestamp = _parse_record_timestamp(entry)
                if (before is not None and timestamp is not None
                        and timestamp < before):
                    remove.append(entry)
        remove_ids = {id(entry) for entry in remove}
        kept = [entry for entry in runs
                if id(entry) not in remove_ids]
        if not allow_all and not kept:
            raise ValueError(
                f"pruning would remove every recorded run of "
                f"{backend!r}: pass --prune-all to clear a backend "
                f"out entirely")
        for entry in kept:
            kept_ids.add(id(entry))
        timestamps = sorted(str(e.get("timestamp", "")) for e in remove)
        summary_backends[backend] = {
            "removed": len(remove),
            "kept": len(kept),
            "removed_range": (
                (timestamps[0][:19].replace("T", " "),
                 timestamps[-1][:19].replace("T", " "))
                if timestamps else None),
        }
    removed = sum(b["removed"] for b in summary_backends.values())
    kept_total = sum(b["kept"] for b in summary_backends.values())
    if removed and not dry_run:
        kept_entries = [entry for entry in entries
                        if id(entry) in kept_ids]
        directory = os.path.dirname(os.path.abspath(path))
        os.makedirs(directory, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(
            dir=directory, prefix=".history-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                for entry in kept_entries:
                    f.write(json.dumps(entry) + "\n")
            os.replace(tmp_path, path)
        except BaseException:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            raise
    return {"removed": removed, "kept": kept_total,
            "backends": summary_backends, "dry_run": dry_run}


def format_prune(summary, path):
    """Render a prune summary as text.

    One line per backend — how many runs were removed (with the
    timestamp range of the removed runs) and how many were kept —
    plus a total. A dry run says so up front and reports what
    would be removed; an empty history prints the same "No runs
    recorded yet" message as ``--show-history``.
    """
    if not summary["backends"]:
        return "No runs recorded yet. Re-run a benchmark with --history."
    verb = "would remove" if summary["dry_run"] else "removed"
    lines = []
    if summary["dry_run"]:
        lines.append(f"Dry run — nothing was removed from {path}:")
    else:
        lines.append(f"Pruned {path}:")
    lines.append("")
    for backend, counts in summary["backends"].items():
        removed = counts["removed"]
        kept = counts["kept"]
        if removed:
            oldest, newest = counts["removed_range"]
            lines.append(
                f"- {backend}: {verb} {removed} run(s) "
                f"({oldest} to {newest}), kept {kept} run(s)")
        else:
            lines.append(
                f"- {backend}: nothing to prune, kept {kept} run(s)")
    lines.append("")
    if summary["removed"]:
        lines.append(
            f"{'Would remove' if summary['dry_run'] else 'Removed'} "
            f"{summary['removed']} run(s), kept {summary['kept']} "
            f"run(s) in total.")
    else:
        lines.append("Nothing to prune.")
    return "\n".join(lines)


def export_history(path, entries, backends=None):
    """Write history entries as portable JSON to ``path``.

    The file is one JSON document — ``{"tool": "kvbench",
    "version": ..., "exported_at": ..., "records": [...]}`` — so
    a history can move between machines and be merged back with
    ``import_history``. ``backends`` limits the export to the
    named backends; None exports every backend. Creates the
    parent directory when needed. Returns the exported document.
    """
    selected = set(backends) if backends else None
    records = [entry for entry in entries
               if selected is None
               or entry.get("backend") in selected]
    document = {
        "tool": "kvbench",
        "version": __version__,
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "records": records,
    }
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(document, f, indent=2)
        f.write("\n")
    return document


def load_export(path):
    """Load an exported history file, or raise ValueError.

    Validates the file shape: it must be a JSON object with a
    ``records`` list, and every record must be an object carrying
    a ``backend`` and a ``timestamp`` — the (backend, timestamp)
    pair ``import_history`` merges on. A missing or unreadable
    file, invalid JSON, or a record without those fields is bad
    input, so nothing is imported from it.
    """
    try:
        with open(path, encoding="utf-8") as f:
            document = json.load(f)
    except OSError as exc:
        raise ValueError(
            f"cannot read history export {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"history export {path} is not valid JSON: {exc}") from exc
    if not isinstance(document, dict):
        raise ValueError(
            f"history export {path} must be a JSON object with a "
            f"'records' list")
    records = document.get("records")
    if not isinstance(records, list):
        raise ValueError(
            f"history export {path} must carry a 'records' list")
    for record in records:
        if not isinstance(record, dict):
            raise ValueError(
                f"history export {path} holds a record that is not "
                f"a JSON object")
        backend = record.get("backend")
        timestamp = record.get("timestamp")
        if not isinstance(backend, str) or not backend:
            raise ValueError(
                f"history export {path} holds a record with no "
                f"'backend'")
        if not isinstance(timestamp, str) or not timestamp:
            raise ValueError(
                f"history export {path} holds a record with no "
                f"'timestamp'")
    return records


def import_history(path, history_path):
    """Merge an exported history file into the history file.

    ``path`` is an export written by ``export_history`` (validated
    by ``load_export`` first — a bad file raises ValueError and
    nothing is merged). Records merge by (backend, timestamp): a
    record whose key is not in the history is appended; one whose
    key exists and is identical is skipped as a duplicate; one
    whose key exists but differs is a conflict — the existing
    record is kept and the imported one dropped, so an import
    never overwrites a recorded run. The file is rewritten
    atomically (temp file + rename) only when new records were
    added, keeping the surviving runs in their original order
    with new records appended in export order; corrupt lines are
    dropped on rewrite, since ``load_history`` already skips them.

    Returns a summary dict: added, duplicates and conflicts
    counts.
    """
    imported = load_export(path)
    existing = load_history(history_path)
    by_key = {}
    for entry in existing:
        by_key[(entry.get("backend"), entry.get("timestamp"))] = entry
    added = duplicates = conflicts = 0
    new_entries = []
    for record in imported:
        key = (record.get("backend"), record.get("timestamp"))
        current = by_key.get(key)
        if current is None:
            new_entries.append(record)
            by_key[key] = record
            added += 1
        elif current == record:
            duplicates += 1
        else:
            conflicts += 1
    if new_entries:
        directory = os.path.dirname(os.path.abspath(history_path))
        os.makedirs(directory, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(
            dir=directory, prefix=".history-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                for entry in existing + new_entries:
                    f.write(json.dumps(entry) + "\n")
            os.replace(tmp_path, history_path)
        except BaseException:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            raise
    return {"added": added, "duplicates": duplicates,
            "conflicts": conflicts}


def format_import(summary, export_path, history_path):
    """Render an import summary as text.

    One line per outcome — how many runs were added, how many
    were already recorded (duplicates), and how many conflicted
    with an existing run (the existing record was kept). An
    export that held no new runs says so instead of reporting
    zeroes.
    """
    lines = [f"Imported {export_path} into {history_path}:"]
    lines.append("")
    if summary["added"]:
        lines.append(f"- added {summary['added']} run(s)")
    if summary["duplicates"]:
        lines.append(
            f"- skipped {summary['duplicates']} duplicate run(s) "
            f"already in the history")
    if summary["conflicts"]:
        lines.append(
            f"- kept the existing record for "
            f"{summary['conflicts']} conflicting run(s) (same "
            f"backend and timestamp, different content)")
    if not (summary["added"] or summary["duplicates"]
            or summary["conflicts"]):
        lines.append("- nothing new to import: the export held no "
                     "records")
    lines.append("")
    return "\n".join(lines)


def format_history(entries, limit=20):
    """Render history entries as a trend table (most recent first).

    ``entries`` are in file order (oldest first); the table shows the
    newest ``limit`` entries, newest first, with the ops/sec change
    versus the previous run of the same backend.
    """
    if not entries:
        return "No runs recorded yet. Re-run a benchmark with --history."
    window = entries[-limit:]
    # Previous run per backend, scanning in file order so the delta
    # is always against the run that came immediately before.
    previous_by_backend = {}
    deltas = {}
    for entry in entries:
        backend = entry.get("backend")
        deltas[id(entry)] = _ops_sec_delta(
            entry, previous_by_backend.get(backend))
        previous_by_backend[backend] = entry
    lines = [
        "## kvbench history",
        "",
        "| Time (UTC) | Backend | Ops | Ops/sec | p99 (ms) | "
        "Errors | Ops/sec vs prev |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for entry in reversed(window):
        timestamp = entry.get("timestamp", "")[:19].replace("T", " ")
        lines.append(
            f"| {timestamp} | {entry.get('backend', '?')} | "
            f"{entry.get('ops', 0)} | "
            f"{entry.get('ops_per_sec', 0):,.0f} | "
            f"{entry.get('p99_ms', 0):.3f} | "
            f"{entry.get('errors', 0)} | "
            f"{deltas[id(entry)]} |"
        )
    lines.append("")
    return "\n".join(lines)
