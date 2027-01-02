# kvbench

A benchmark CLI for Redis-compatible key-value stores — built to measure
[cinder](https://github.com/muhammadrashid4587/cinder), the Redis clone in
C. Pure Python 3 standard library, no dependencies.

## What it is

- A small RESP client (`kvbench/resp.py`) that talks to any
  Redis-compatible server over a socket. The connect and read
  timeout is 5 seconds by default; `--timeout SECONDS` raises it
  for a loaded or remote server, or lowers it to fail fast on a
  dead one. The timeout is recorded in both reports, so a run
  that timed out can be told apart from one that was just slow.
  With `--password` the client sends AUTH on connect (`AUTH
  username password` with `--username`, the Redis 6 ACL form),
  so a password-protected server can be benchmarked — a wrong
  password fails the run (exit 1) before any op is counted, and
  the password itself is never written to the reports or the
  history: the recorded command line shows `***` in its place,
  while both reports record that the run authenticated.
- A workload runner (`kvbench/bench.py`) that runs a configurable
  SET/GET/INCR/DEL mix across N threads, measuring per-op latency.
  With `--pipeline N` it sends N commands per round trip instead of
  one, so throughput under pipelining is measured the same way.
  With `--duration 10s` (or `2m`) it runs for a fixed wall-clock
  time instead of a fixed op count, and reports the total ops
  completed and ops/sec over the actual elapsed time — useful for
  soaking a server at steady load rather than racing a fixed
  number of ops.
  The mix is set with `--mix`: explicit weights (`45:40:10:5`), a
  read:write ratio (`80:20`), or a named preset (`read-heavy`,
  `balanced`, `write-heavy`). DEL deletes a key the workload SET
  earlier (deleting a missing key replies 0, not an error, so it
  measures like any other op); the default mix carries a small
  5% DEL share, like a real cache workload where deletes are rare
  next to reads and writes. The report splits ops/sec and latency
  percentiles per operation (SET vs GET vs INCR vs DEL), so a
  read-heavy mix shows whether reads or writes dominate the tail.
  Keys are picked uniformly by default, or with `--distribution
  zipfian` from a Zipfian distribution (`--zipf-skew`, default 1.0):
  a small hot set of keys takes most of the traffic, like a real
  workload — with 1000 keys the hottest 1% take about 39% of ops.
  The report records the expected hot-set share and the measured
  hot-set hit rate per backend, so a run shows whether the skewed
  traffic actually landed on hot keys.
  With `--warmup 2s` (or `1m`) the runner first runs the same
  workload for that long and throws it away — warming caches,
  connections and JITs — so the cold first seconds do not drag the
  percentiles down. Warmup ops and latencies never reach the
  results, and the measured phase is re-seeded, so its keys and op
  mix are identical to a run with no warmup at all.
  With `--hot-keys N` (default 5) the reports show per-key latency
  stats — count, mean, p50, p95 and p99 — for the N hottest keys
  by access count, so a hot key slower than the overall p99 points
  at contention on that key rather than the server as a whole.
  Under a zipfian distribution these are the keys the skew
  concentrates on; counters report under their own key
  (`<prefix>:counter:<rank>`).
  With `--key-prefix NAME` (default `kvbench`) every key is
  prefixed with that name (`<prefix>:<rank>` for SET/GET,
  `<prefix>:counter:<rank>` for INCR), so runs against a shared
  store do not collide with each other — or with another tool's
  keys — and the prefix is recorded in both reports, so a report
  shows which keys the run touched.
  With `--sweep-keyspace 100,1000,10000,100000` the same workload
  is re-run once per keyspace size, and the reports show ops/sec
  and p99 per size, plus a per-operation latency histogram per
  size, so a run shows how keyspace size affects throughput — a
  hash-table resize or a cache that stops fitting shows up as a
  step down in the sweep table.
  With `--sweep-clients 1,2,4,8` the same workload is re-run once
  per client count, and the reports show ops/sec and p99 per
  count, plus a per-operation latency histogram per count, so a run
  shows how concurrency affects throughput — where adding clients
  stops helping and the server saturates.
  With `--sweep-value-size 32,128,1024` the same workload is
  re-run once per value size in bytes, and the reports show ops/sec
  and p99 per size, plus a per-operation latency histogram per
  size, so a run shows how value size affects throughput — a store
  that copies values on every SET slows as values grow, while one
  that only moves pointers does not.
  With `--sweep-pipeline 1,5,10` the same workload is re-run once
  per pipeline depth, and the reports show ops/sec and p99 per
  depth, plus a per-operation latency histogram per depth, so a run
  shows how pipelining affects throughput — where batching more
  commands per round trip stops helping.
  With `--sweep-mix 100:0,90:10,50:50,10:90` the same workload is
  re-run once per read:write ratio, and the reports show ops/sec
  and p99 per ratio, plus a per-operation latency histogram per
  ratio, so a run shows how the read:write mix affects throughput
  — where a store's writes start costing more than its reads.
  Each ratio is a read:write split — reads are GETs, writes are
  SETs, with no INCRs or DELs, the same meaning as a two-part
  `--mix` — so `100:0` is a read-only run and `0:100` a
  write-only one, and the ratios run read-heaviest first.
  Each sweep summary table also carries the step's total error
  count (an Errors column, its per-op counts summed; the same
  total under `errors` on the step in JSON, n/a/null for a step
  with no usable counts), and each per-step line printed to
  stdout during a sweep carries it too (`errors N`, n/a for a
  step with no usable counts), so a step that got faster while
  failing more does not read as a pure win in the reports or
  on the terminal; with `--repeat` the count is the
  representative run's, while the per-step repeat table shows
  every run's.
  When the tail is high the reports attribute it: slow ops (at or
  above the overall p99) are broken down by operation type, by
  client, by hot vs cold keys, and by second, and the finding
  names the factor that dominates the tail — one slow op type, one
  slow client, hot or cold keys, or a single slow second — or says
  no single factor does, so a high p99 points at the cause instead
  of just the number.
- Latency stats (`kvbench/stats.py`): ops/sec, mean, p50, p95, p99,
  plus a log-spaced latency histogram, overall and per operation,
  and a per-second time series
  (ops, mean, max, p99, p95, p50, min, spread and
  standard deviation latency and failed ops per second)
  to spot stalls and failure seconds.
- A Markdown report writer (`kvbench/report.py`).
- An SLO gate (`kvbench/slo.py`): `--slo-p99-ms` and
  `--slo-error-rate` cap the measured p99 latency and error rate,
  and fail the run (exit code 4) when a backend breaches either
  threshold, with the gate verdict in both reports — so a
  benchmark in CI stays green only while the server stays fast
  and reliable enough. With `--slo-op OP:P99,ERR` (repeatable)
  each operation type carries its own p99 and error-rate
  thresholds — e.g. `--slo-op SET:5,0.1` gates SET ops on p99
  5 ms and error rate 0.1% — with per-op verdicts in both
  reports, on top of the global gate, so a slow write fails the
  run even when the overall p99 is fine. Each SLO entry also
  carries the raw error total behind its rate (`errors` in
  JSON, an Errors column in both Markdown SLO tables, and
  `errors N` on the CLI verdict line, with a breaching op's own
  total the same way), so 1 error in 10 ops and 1,000 in
  10,000 do not read the same; the gate still judges the rate
  alone.
  With `--slo-preset PATH` the thresholds live in a JSON file
  instead of on the command line — `{"p99_ms": 1,
  "error_rate_pct": 1, "per_op": {"SET": {"p99_ms": 5,
  "error_rate_pct": 0.1}}}` — so CI can share one budget across
  runs; every key is optional, and CLI flags
  (`--slo-p99-ms`, `--slo-error-rate`, `--slo-op`) override the
  preset values. A missing, unreadable or invalid preset file
  fails the run (exit 2) before any benchmark starts, and both
  reports name the preset file the thresholds came from.
- A baseline mode that runs the exact same workload against an
  in-process Python dict, so the report can compare the server with a
  no-network upper bound on the same machine.
- A compare mode (`--compare HOST:PORT`, repeatable) that runs the
  same workload against a second server — cinder vs real Redis, or
  two cinder builds — and puts both in one report, side by side.

## What it is not

- Not a Redis benchmark replacement (redis-benchmark exists). This is a
  small, readable tool for measuring cinder during development.
- Not a correctness tester for Redis semantics. It checks that commands
  succeed, not that every edge case matches Redis.
- Not a load generator for production. It opens one connection per
  thread; the pipeline depth is configurable, but there is no
  connection pooling or TLS.

## Usage

Start cinder (or any Redis-compatible server) first:

```sh
# in the cinder repo
./cinder --port 6379
```

Then, from this repo:

```sh
# 20k ops, 4 clients, default 45:40:10:5 SET:GET:INCR:DEL mix
python -m kvbench.cli --host 127.0.0.1 --port 6379 --ops 20000 --clients 4

# same run plus the in-process dict baseline, for comparison
python -m kvbench.cli --host 127.0.0.1 --port 6379 --ops 20000 --clients 4 \
    --baseline --output report.md

# different mix and value size
python -m kvbench.cli --ops 50000 --clients 8 --mix 80:15:5 --value-size 128

# read-heavy preset, or an explicit 80:20 read:write ratio
python -m kvbench.cli --ops 20000 --clients 4 --mix read-heavy
python -m kvbench.cli --ops 20000 --clients 4 --mix 80:20

# pipelined mode: 10 commands per round trip
python -m kvbench.cli --ops 20000 --clients 4 --pipeline 10

# duration mode: run for 10 seconds instead of a fixed op count
python -m kvbench.cli --duration 10s --clients 4

# workload from a JSON config file, so the benchmark can be checked
# in and re-run exactly — a config file and command-line workload
# flags conflict, so pass one or the other, not both
python -m kvbench.cli --host 127.0.0.1 --port 6379 --workload workload.json

# compare two servers with the same workload, one report
python -m kvbench.cli --host 127.0.0.1 --port 6379 \
    --compare 127.0.0.1:6380 --ops 20000 --clients 4

# skewed workload: Zipfian key distribution, hottest 1% of keys
# take most of the traffic (skew 1.0 is the classic YCSB default)
python -m kvbench.cli --ops 20000 --clients 4 \
    --distribution zipfian --zipf-skew 1.0

# warm up for 2 seconds before measuring, so the cold first
# seconds do not drag the percentiles down
python -m kvbench.cli --ops 20000 --clients 4 --warmup 2s

# sweep the keyspace: the same workload re-run at 100, 1000,
# 10000 and 100000 keys, with ops/sec and p99 per size
python -m kvbench.cli --ops 20000 --clients 4 \
    --sweep-keyspace 100,1000,10000,100000

# sweep the client count: the same workload re-run at 1, 2, 4
# and 8 clients, with ops/sec and p99 per count
python -m kvbench.cli --ops 20000 --sweep-clients 1,2,4,8

# sweep the value size: the same workload re-run at 32, 128 and
# 1024 byte values, with ops/sec and p99 per size
python -m kvbench.cli --ops 20000 --clients 4 \
    --sweep-value-size 32,128,1024

# sweep the pipeline depth: the same workload re-run at 1, 5 and
# 10 commands per round trip, with ops/sec and p99 per depth
python -m kvbench.cli --ops 20000 --clients 4 \
    --sweep-pipeline 1,5,10

# sweep the read:write mix: the same workload re-run at 100:0,
# 90:10, 50:50 and 10:90 read:write, with ops/sec and p99 per ratio
python -m kvbench.cli --ops 20000 --clients 4 \
    --sweep-mix 100:0,90:10,50:50,10:90

# record the run in the history file, then look at the ops/sec
# trend over time (default file: ~/.kvbench/history.jsonl)
python -m kvbench.cli --ops 20000 --clients 4 --history
python -m kvbench.cli --show-history

# ops/sec trend chart per backend, with sparklines, from the
# same history file
python -m kvbench.cli --trend

# a sweep run recorded the same way also records each sweep step,
# so --trend shows one trend section per step that ran
python -m kvbench.cli --ops 20000 --clients 4 \
    --sweep-keyspace 100,1000 --history
python -m kvbench.cli --trend

# prune old runs from the history file, per backend — keep the
# 20 most recent runs of each backend, or drop runs older than
# a date; --dry-run shows what would be removed first
python -m kvbench.cli --prune --prune-keep 20
python -m kvbench.cli --prune --prune-before 2026-11-01T00:00:00Z \
    --dry-run

# export the history as portable JSON, and merge an export back
# into the history on another machine — identical runs are
# skipped, conflicting runs keep the existing record
python -m kvbench.cli --history-export history.json
python -m kvbench.cli --history-import history.json

# same trend chart, written to a Markdown file as well, so it
# can be committed or attached to a report
python -m kvbench.cli --trend --trend-out trend.md

# same trend chart, written as JSON as well, so a script can
# read the trend — the runs, the sparkline, the first-to-last
# change, the per-op ops/sec and p99 delta table, the per-op
# sections (each with its own first-to-last histogram
# comparison) and the per-step sweep sections (each with its
# own per-op ops/sec and p99 delta table) —
# without parsing the Markdown chart
python -m kvbench.cli --trend --trend-json trend.json

# compare this run against a previous run's JSON report, side by
# side, and fail the run when it regressed past 5%
python -m kvbench.cli --ops 20000 --clients 4 \
    --compare-file report.json --regression-threshold 5

# same comparison, but against a run recorded in the history file
# instead of a report file — -1 is the most recent recorded run,
# 0 the oldest, or give an ISO timestamp for the latest run at or
# before that time
python -m kvbench.cli --ops 20000 --clients 4 \
    --compare-history -1 --regression-threshold 5
python -m kvbench.cli --ops 20000 --clients 4 \
    --compare-history 2026-11-22T15:00:00Z

# same comparison, but only against a recorded run that used the
# same workload as this run — the latest matching run per backend
python -m kvbench.cli --ops 20000 --clients 4 \
    --compare-history -1 --compare-same-workload \
    --regression-threshold 5

# same comparison, but also written out as a standalone JSON file
# — the exact comparison the run's JSON report carries under
# "comparison", so a script can read it without parsing the report
python -m kvbench.cli --ops 20000 --clients 4 \
    --compare-history -1 --compare-history-json comparison.json

# same standalone export, but for a comparison against a previous
# run's JSON report instead of a history run
python -m kvbench.cli --ops 20000 --clients 4 \
    --compare-file report.json --compare-file-json comparison.json

# SLO gate: fail the run (exit 4) when p99 is above 1 ms or more
# than 1% of ops error — the verdict lands in both reports
python -m kvbench.cli --ops 20000 --clients 4 \
    --slo-p99-ms 1 --slo-error-rate 1

# per-operation SLOs: SET ops get their own p99 and error-rate
# budgets, on top of the global gate — either threshold may be
# left empty (SET:5, gates p99 only)
python -m kvbench.cli --ops 20000 --clients 4 \
    --slo-op SET:5,0.1 --slo-op GET:2,0.1

# SLO preset file: thresholds live in a JSON file (see below for
# the format) instead of on the command line — CLI flags still
# override the preset values
python -m kvbench.cli --ops 20000 --clients 4 \
    --slo-preset slo.json

# also write a per-second throughput CSV for plotting, with one
# column per op that ran or failed (set_ops, get_ops, incr_ops,
# del_ops) carrying that op's successful ops in each second, an
# errors column with
# that second's failed ops, one column per op
# (set_errors, get_errors, incr_errors, del_errors) splitting
# those failures by operation, one column per client
# (client_0_errors, ...) splitting them by client, and one
# column per client (client_0_ops, ...) splitting the second's
# successful ops by client, and one column per op
# (set_mean_ms, get_mean_ms, incr_mean_ms, del_mean_ms) carrying
# that op's mean latency in each second, a p99_ms column with
# that second's overall p99 latency, and one column per op
# (set_p99_ms, get_p99_ms, incr_p99_ms, del_p99_ms) carrying
# that op's p99 latency in each second, and one column per
# client (client_0_p99_ms, ...) carrying that client's p99
# latency in each second, a p95_ms column with that second's
# overall p95 latency, one column per op
# (set_p95_ms, get_p95_ms, incr_p95_ms, del_p95_ms) carrying
# that op's p95 latency in each second, and one column per
# client (client_0_p95_ms, ...) carrying that client's p95
# latency in each second, a p50_ms column with that second's
# overall p50 latency, one column per op
# (set_p50_ms, get_p50_ms, incr_p50_ms, del_p50_ms) carrying
# that op's p50 latency in each second, and one column per
# client (client_0_p50_ms, ...) carrying that client's p50
# latency in each second, a min_ms column with that
# second's overall min latency, and one column per op
# (set_min_ms, get_min_ms, incr_min_ms, del_min_ms) carrying
# that op's min latency in each second, and one column per
# client (client_0_min_ms, ...) carrying that client's min
# latency in each second, a spread_ms column with that
# second's overall latency spread (max minus min), and one
# column per op (set_spread_ms, get_spread_ms,
# incr_spread_ms, del_spread_ms) carrying that op's latency
# spread in each second, and one column per client
# (client_0_spread_ms, ...) carrying that client's latency
# spread in each second, a stddev_ms column with that
# second's overall latency standard deviation, and one
# column per op (set_stddev_ms, get_stddev_ms,
# incr_stddev_ms, del_stddev_ms) carrying that op's
# latency standard deviation in each second, and one
# column per client (client_0_stddev_ms, ...) carrying
# that client's latency standard deviation in each
# second, a p90_ms column with that second's
# overall p90 latency, one column per op
# (set_p90_ms, get_p90_ms, incr_p90_ms, del_p90_ms)
# carrying that op's p90 latency in each second, and
# one column per client (client_0_p90_ms, ...)
# carrying that client's p90 latency in each second,
# and a p75_ms column with that second's overall
# p75 latency, one column per op
# (set_p75_ms, get_p75_ms, incr_p75_ms, del_p75_ms)
# carrying that op's p75 latency in each second, and
# one column per client (client_0_p75_ms, ...)
# carrying that client's p75 latency in each second,
# and a p25_ms column with that second's overall
# p25 latency, and one column per op
# (set_p25_ms, get_p25_ms, incr_p25_ms, del_p25_ms)
# carrying that op's p25 latency in each second, and
# one column per client (client_0_p25_ms, ...)
# carrying that client's p25 latency in each second,
# and a p10_ms column with that second's overall
# p10 latency, and one column per op
# (set_p10_ms, get_p10_ms, incr_p10_ms, del_p10_ms)
# carrying that op's p10 latency in each second, and
# one column per client (client_0_p10_ms, ...)
# carrying that client's p10 latency in each second,
# and a p5_ms column with that second's overall
# p5 latency, and one column per op
# (set_p5_ms, get_p5_ms, incr_p5_ms, del_p5_ms)
# carrying that op's p5 latency in each second, and
# one column per client (client_0_p5_ms, ...)
# carrying that client's p5 latency in each second,
# and a p1_ms column with that second's overall
# p1 latency, and one column per op
# (set_p1_ms, get_p1_ms, incr_p1_ms, del_p1_ms)
# carrying that op's p1 latency in each second, and
# one column per client (client_0_p1_ms, ...)
# carrying that client's p1 latency in each second,
# and a p99_9_ms column with that second's overall
# p99.9 latency, and one column per op
# (set_p99_9_ms, get_p99_9_ms, incr_p99_9_ms,
# del_p99_9_ms) carrying that op's p99.9 latency in
# each second, and one column per client
# (client_0_p99_9_ms, ...) carrying that client's
# p99.9 latency in each second, and a p99_99_ms
# column with that second's overall p99.99 latency,
# and one column per op
# (set_p99_99_ms, get_p99_99_ms, incr_p99_99_ms,
# del_p99_99_ms) carrying that op's p99.99 latency in
# each second, and one column per client
# (client_0_p99_99_ms, ...) carrying that client's
# p99.99 latency in each second, and a p99_999_ms
# column with that second's overall p99.999 latency,
# and one column per op
# (set_p99_999_ms, get_p99_999_ms, incr_p99_999_ms,
# del_p99_999_ms) carrying that op's p99.999 latency in
# each second, and one column per client
# (client_0_p99_999_ms, ...) carrying that client's
# p99.999 latency in each second, and an iqr_ms
# column with that second's overall interquartile
# range (p75 minus p25), and one column per op
# (set_iqr_ms, get_iqr_ms, incr_iqr_ms, del_iqr_ms)
# carrying that op's interquartile range in each
# second, and one column per client
# (client_0_iqr_ms, ...) carrying that client's
# interquartile range in each second, and a mad_ms
# column with that second's overall median absolute
# deviation (median of |latency - p50|), and one
# column per op (set_mad_ms, get_mad_ms, incr_mad_ms,
# del_mad_ms) carrying that op's median absolute
# deviation in each second, and one column per client
# (client_0_mad_ms, ...) carrying that client's median
# absolute deviation in each second, a geomean_ms
# column with that second's overall geometric mean
# latency (exp of the mean of log latencies), and one
# column per op (set_geomean_ms, get_geomean_ms,
# incr_geomean_ms, del_geomean_ms) carrying that op's
# geometric mean latency in each second, and one column
# per client (client_0_geomean_ms, ...) carrying that
# client's geometric mean latency in each second, and
# a harmonic_ms column with that second's overall
# harmonic mean latency (the reciprocal of the mean of
# the reciprocal latencies), and one column per op
# (set_harmonic_ms, get_harmonic_ms, incr_harmonic_ms,
# del_harmonic_ms) carrying that op's harmonic mean
# latency in each second, and one column per client
# (client_0_harmonic_ms, ...) carrying that client's
# harmonic mean latency in each second, and an rms_ms
# column with that second's overall root mean square
# latency (the square root of the mean of the squared
# latencies), one column per op (set_rms_ms,
# get_rms_ms, incr_rms_ms, del_rms_ms) carrying that
# op's root mean square latency in each second, and
# one column per client (client_0_rms_ms,
# client_1_rms_ms, ...) carrying that client's root
# mean square latency in each second, and a
# trimean_ms column with that second's overall
# trimean latency ((p25 + 2*p50 + p75) / 4), and one
# column per op (set_trimean_ms, get_trimean_ms,
# incr_trimean_ms, del_trimean_ms) carrying that op's
# trimean latency in each second, and one column per
# client (client_0_trimean_ms, ...) carrying that
# client's trimean latency in each second, and a
# midhinge_ms column with that second's overall
# midhinge latency ((p25 + p75) / 2), and one column
# per op (set_midhinge_ms, get_midhinge_ms,
# incr_midhinge_ms, del_midhinge_ms) carrying that
# op's midhinge latency in each second, and one
# column per client (client_0_midhinge_ms, ...)
# carrying that client's midhinge latency in each
# second, and a midrange_ms column with that
# second's overall midrange latency ((min + max) / 2),
# and one column per op (set_midrange_ms,
# get_midrange_ms, incr_midrange_ms, del_midrange_ms)
# carrying that op's midrange latency in each second,
# and one column per client (client_0_midrange_ms, ...)
# carrying that client's midrange latency in each
# second
python -m kvbench.cli --ops 20000 --clients 4 --duration 10s \
    --csv timeseries.csv

# a loaded or remote server may need more than the 5 s default
# before a reply counts as a timeout — or fail fast on a dead one
python -m kvbench.cli --ops 20000 --clients 4 --timeout 30
python -m kvbench.cli --ops 20000 --clients 4 --timeout 1

# benchmark a password-protected server (real Redis with
# requirepass): AUTH on connect, and the password never lands in
# the reports or the history — the recorded command line shows ***
# in its place
python -m kvbench.cli --ops 20000 --clients 4 --password secret
# ACL-style auth: AUTH username password
python -m kvbench.cli --ops 20000 --clients 4 \
    --username alice --password secret

# run the same benchmark 3 times and report the median ops/sec and
# p99 over the 3 runs, so one noisy run does not set the numbers —
# the per-run values land in the JSON report under
# results[].repeat.runs, each run with its own per-operation
# latency histograms and its own per-op error counts, and the
# Markdown report shows a per-run per-op histogram block under
# the Repeat runs table — plus a spread summary (min, max, spread
# and spread as a percentage of the median, overall and per
# operation) under results[].repeat.spread in JSON and in a table
# in Markdown — plus a fastest-vs-slowest comparison of the
# repeat runs (overall p50/p99 and p99 change, and a per-op table
# with p50, p99, p99 change and bucket drift) under
# results[].repeat.histogram_comparison in JSON and in a section
# in Markdown, so a noisy repeat run shows which op's latency
# shape moved — the comparison's per-op ops/sec and p99 delta
# table also shows an Errors column per side, from the runs'
# per-op error counts, so it shows whether the op that moved
# also started failing — the comparison also carries the fastest
# and slowest runs' per-op histograms under
# fastest_histograms_by_op and slowest_histograms_by_op, the
# same runs the Repeat runs section already draws a per-op
# block for — plus a per-op fastest-vs-slowest comparison for
# each op that ran, under repeat.histogram_comparison.per_op in
# JSON and as a section per op in the Repeat runs section in
# Markdown, so a repeat run where one op's runs swing while the
# overall winner stays steady still names the op — plus the
# fastest and slowest runs' histogram blocks for that op next to
# each per-op section, the two runs' latency shapes for the op
# alone drawn with the same shared helper as the per-op blocks,
# from the bucket lists the comparison already carries under
# fastest_histogram and slowest_histogram for the op, so the
# shape move reads as bars as well as numbers; a single
# repeat run renders a note naming the
# reason instead of a comparison
python -m kvbench.cli --ops 20000 --clients 4 --repeat 3

# repeat composes with the sweeps: each sweep step runs 3 times
# and reports the median ops/sec and p99 per step, so one noisy
# step does not set the numbers — the per-run values and the
# spread land under each step's repeat key in JSON, and the
# Markdown report shows a per-step repeat block under each sweep
# table — plus each step's own fastest-vs-slowest repeat-run
# histogram comparison (overall p50/p99 and p99 change, and a
# per-op table with p50, p99, p99 change and bucket drift) under
# each step's repeat.histogram_comparison in JSON and in the
# per-step repeat block in Markdown, so a noisy step shows which
# op's latency shape moved — plus the fastest and slowest runs'
# per-op histogram blocks next to each step's comparison table,
# the two runs' latency shapes drawn with the same shared helper
# as the step's own per-op blocks, so the shape move reads as
# bars as well as numbers, with the same two maps under
# fastest_histograms_by_op and slowest_histograms_by_op in the
# step's repeat.histogram_comparison in JSON — plus a per-op
# fastest-vs-slowest comparison for each op that ran, under
# repeat.histogram_comparison.per_op in JSON and as a section per
# op in the per-step repeat block in Markdown, so a step where
# one op's runs swing while the overall winner stays steady still
# names the op — plus the fastest and slowest runs' histogram
# blocks for that op next to each per-op section, the two runs'
# latency shapes for the op alone drawn with the same shared
# helper, from the bucket lists under fastest_histogram and
# slowest_histogram for the op; a step whose runs are not
# comparable renders a note naming the reason instead, and no
# blocks
python -m kvbench.cli --ops 20000 --clients 4 --repeat 3 \
    --sweep-keyspace 100,1000,10000

# prefix all keys, so a run against a shared store does not collide
# with another run's keys (or another tool's)
python -m kvbench.cli --ops 20000 --clients 4 --key-prefix nightly
```

Pipelined latencies are the batch round-trip time divided by the batch
size, so they measure amortized per-op cost under pipelining, not the
latency of any single reply. The report records the pipeline depth in
its workload settings, and the JSON report carries it under
`workload.pipeline`.

Options: `--host` (default 127.0.0.1), `--port` (default 6379),
`--timeout` (default 5.0, socket timeout in seconds for the
server connection — connect and read; raise it for a loaded or
remote server, lower it to fail fast on a dead one; a non-positive
value is rejected),
`--password` (authenticate on connect with AUTH before
benchmarking, for a password-protected server; a wrong password
fails the run (exit 1) before any op runs; the password is never
written to the reports or the history — the recorded command line
shows `***` in its place),
`--username` (with `--password`, authenticate as this user — AUTH
username password, the Redis 6 ACL form; needs `--password`),
`--repeat` (default 1, how many times to run the benchmark: above
1 the reported ops/sec and p99 are the medians over the runs,
per operation as well as overall, and the per-run values are
recorded in the JSON report; each sweep step runs that many times
too and reports the median ops/sec and p99 per step, with its
per-run values and spread under the step's `repeat` key; a
non-positive value is rejected),
`--ops` (default 10000), `--duration` (e.g. `10s` or `2m`; a fixed
wall-clock run instead of a fixed op count — mutually exclusive
with `--ops`), `--clients` (default 4), `--keys` (default
1000), `--key-prefix` (default `kvbench` — every key is
`<prefix>:<rank>` for SET/GET and `<prefix>:counter:<rank>` for
INCR; a different prefix keeps runs against a shared store from
colliding, and the prefix is recorded in both reports; an empty
prefix is rejected), `--value-size` (default 32), `--mix` (default 45:40:10:5 — a
`SET:GET:INCR:DEL` weight quadruple (a `SET:GET:INCR` triple is
accepted too, with DEL weight 0), a `READ:WRITE` ratio such as
`80:20`, or a preset: `read-heavy` 15:75:5:5, `balanced`
40:45:10:5, `write-heavy` 75:15:5:5), `--pipeline` (default 1, sequential),
`--distribution` (`uniform` or `zipfian`, default `uniform`),
`--zipf-skew` (default 1.0, the Zipf exponent for zipfian key
picking; 0 is uniform), `--hot-keys` (default 5, how many of the
hottest keys by access count get per-key latency stats in the
reports; 0 disables), `--warmup` (e.g. `2s` or `1m`; run the
workload for this long before measurement, warming caches and
connections — warmup ops and latencies are excluded from the
results, and in duration mode the duration clock starts after
warmup ends),
`--seed` (default 1234), `--baseline`, `--compare HOST:PORT`
(repeatable: also run the same workload against another server and
add it to the report), `--sweep-keyspace` (comma-separated keyspace
sizes, e.g. `100,1000,10000,100000`: re-run the same workload once
per size and report ops/sec and p99 per size in both reports),
`--sweep-clients` (comma-separated client counts, e.g. `1,2,4,8`:
re-run the same workload once per count and report ops/sec and p99
per count in both reports),
`--sweep-value-size` (comma-separated value sizes in bytes, e.g.
`32,128,1024`: re-run the same workload once per size and report
ops/sec and p99 per size in both reports),
`--sweep-pipeline` (comma-separated pipeline depths, e.g.
`1,5,10`: re-run the same workload once per depth and report
ops/sec and p99 per depth in both reports),
`--sweep-mix` (comma-separated read:write ratios, e.g.
`100:0,90:10,50:50,10:90`: re-run the same workload once per
ratio — reads are GETs, writes are SETs, no INCRs or DELs — and
report ops/sec and p99 per ratio in both reports, read-heaviest
first),
`--output` (default report.md), `--json`
(default: same name as `--output` with a `.json` extension),
`--csv` (write a per-second throughput CSV alongside the reports:
one row per backend per second with ops, ops/sec, mean, max,
p99 and p95 latency, plus one column per operation type that
ran
or failed
(`set_ops`, `get_ops`, `incr_ops`, `del_ops`) carrying that op's
successful ops in the same second, an `errors` column with that
second's
failed ops, and one column per op (`set_errors`, `get_errors`,
`incr_errors`, `del_errors`) splitting those failures by
operation, one column per client (`client_0_errors`,
`client_1_errors`, ...) splitting them by client, one
column per client (`client_0_ops`, `client_1_ops`, ...)
splitting the second's successful ops by client, and one
column per op (`set_mean_ms`, `get_mean_ms`, `incr_mean_ms`,
`del_mean_ms`) carrying that op's mean latency in the same
second, a `p99_ms` column with that second's overall p99
latency, and one column per op (`set_p99_ms`, `get_p99_ms`,
`incr_p99_ms`, `del_p99_ms`) carrying that op's p99 latency
in the same second, and one column per client
(`client_0_p99_ms`, `client_1_p99_ms`, ...) carrying that
client's p99 latency in the same second, a `p95_ms`
column with that second's overall p95 latency, one
column per op (`set_p95_ms`, `get_p95_ms`, `incr_p95_ms`,
`del_p95_ms`) carrying that op's p95 latency in the same
second, and one column per client (`client_0_p95_ms`,
`client_1_p95_ms`, ...) carrying that client's p95
latency in the same second, a `p50_ms` column with that
second's overall p50 latency, one column per op
(`set_p50_ms`, `get_p50_ms`, `incr_p50_ms`, `del_p50_ms`)
carrying that op's p50 latency in the same second, and
one column per client (`client_0_p50_ms`,
`client_1_p50_ms`, ...) carrying that client's p50
latency in the same second, a `min_ms` column with
that second's overall min latency, and one column per op
(`set_min_ms`, `get_min_ms`, `incr_min_ms`, `del_min_ms`)
carrying that op's min latency in the same second, and
one column per client (`client_0_min_ms`,
`client_1_min_ms`, ...) carrying that client's min
latency in the same second, a `spread_ms` column
with that second's overall latency spread (max minus
min), one column per op (`set_spread_ms`,
`get_spread_ms`, `incr_spread_ms`, `del_spread_ms`)
carrying that op's latency spread in the same second, and
one column per client (`client_0_spread_ms`,
`client_1_spread_ms`, ...) carrying that client's latency
spread in the same second, a `stddev_ms` column
with that second's overall latency standard deviation
(population standard deviation around that second's
mean), and one column per op (`set_stddev_ms`,
`get_stddev_ms`, `incr_stddev_ms`, `del_stddev_ms`)
carrying that op's latency standard deviation in the
same second, and one column per client
(`client_0_stddev_ms`, `client_1_stddev_ms`, ...)
carrying that client's latency standard deviation in
the same second, a `p90_ms` column with that
second's overall p90 latency, and one column per op
(`set_p90_ms`, `get_p90_ms`, `incr_p90_ms`,
`del_p90_ms`) carrying that op's p90 latency in the
same second, one column per client
(`client_0_p90_ms`, `client_1_p90_ms`, ...) carrying
that client's p90 latency in the same second, and a
`p75_ms` column with that second's overall p75
latency, one column per op (`set_p75_ms`,
`get_p75_ms`, `incr_p75_ms`, `del_p75_ms`) carrying
that op's p75 latency in the same second, and one
column per client (`client_0_p75_ms`,
`client_1_p75_ms`, ...) carrying that client's p75
latency in the same second, and a `p25_ms` column
with that second's overall p25 latency, and one
column per op (`set_p25_ms`, `get_p25_ms`,
`incr_p25_ms`, `del_p25_ms`) carrying that op's p25
latency in the same second, and one column per client
(`client_0_p25_ms`, `client_1_p25_ms`, ...) carrying
that client's p25 latency in the same second, and a
`p10_ms` column with that second's overall p10
latency, and one column per op (`set_p10_ms`,
`get_p10_ms`, `incr_p10_ms`, `del_p10_ms`) carrying
that op's p10 latency in the same second, and one
column per client (`client_0_p10_ms`,
`client_1_p10_ms`, ...) carrying that client's p10
latency in the same second, and a `p5_ms` column
with that second's overall p5 latency, and one
column per op (`set_p5_ms`, `get_p5_ms`,
`incr_p5_ms`, `del_p5_ms`) carrying that op's p5
latency in the same second, and one column per client
(`client_0_p5_ms`, `client_1_p5_ms`, ...) carrying
that client's p5 latency in the same second, and a
`p1_ms` column with that second's overall p1
latency, and one column per op (`set_p1_ms`,
`get_p1_ms`, `incr_p1_ms`, `del_p1_ms`) carrying
that op's p1 latency in the same second, and one
column per client (`client_0_p1_ms`,
`client_1_p1_ms`, ...) carrying that client's p1
latency in the same second, and a `p99_9_ms` column
with that second's overall p99.9 latency, and one
column per op (`set_p99_9_ms`, `get_p99_9_ms`,
`incr_p99_9_ms`, `del_p99_9_ms`) carrying that op's
p99.9 latency in the same second, and one column per
client (`client_0_p99_9_ms`, `client_1_p99_9_ms`,
...) carrying that client's p99.9 latency in the
same second, and a `p99_99_ms` column with that
second's overall p99.99 latency, and one column per
op (`set_p99_99_ms`, `get_p99_99_ms`,
`incr_p99_99_ms`, `del_p99_99_ms`) carrying that op's
p99.99 latency in the same second, and one column per
client (`client_0_p99_99_ms`, `client_1_p99_99_ms`,
...) carrying that client's p99.99 latency in the
same second, and a `p99_999_ms` column with that
second's overall p99.999 latency, and one column per
op (`set_p99_999_ms`, `get_p99_999_ms`,
`incr_p99_999_ms`, `del_p99_999_ms`) carrying that op's
p99.999 latency in the same second, and one column per
client (`client_0_p99_999_ms`, `client_1_p99_999_ms`,
...) carrying that client's p99.999 latency in the
same second, and an `iqr_ms` column with that
second's overall interquartile range (p75 minus
p25), and one column per op (`set_iqr_ms`,
`get_iqr_ms`, `incr_iqr_ms`, `del_iqr_ms`) carrying
that op's interquartile range in the same second, and
one column per client (`client_0_iqr_ms`,
`client_1_iqr_ms`, ...) carrying that client's
interquartile range in the same second, and a
`mad_ms` column with that second's overall median
absolute deviation (median of |latency - p50|), and
one column per op (`set_mad_ms`, `get_mad_ms`,
`incr_mad_ms`, `del_mad_ms`) carrying that op's
median absolute deviation in the same second, and
one column per client (`client_0_mad_ms`,
`client_1_mad_ms`, ...) carrying that client's
median absolute deviation in the same second, and a
`geomean_ms` column with that second's overall
geometric mean latency (exp of the mean of log
latencies), and one column per op (`set_geomean_ms`,
`get_geomean_ms`, `incr_geomean_ms`,
`del_geomean_ms`) carrying that op's geometric mean
latency in the same second, and one column per client
(`client_0_geomean_ms`, `client_1_geomean_ms`, ...)
carrying that client's geometric mean latency in the
same second, and a `harmonic_ms` column with that
second's overall harmonic mean latency (the
reciprocal of the mean of the reciprocal latencies),
and one column per op (`set_harmonic_ms`,
`get_harmonic_ms`, `incr_harmonic_ms`,
`del_harmonic_ms`) carrying that op's harmonic mean
latency in the same second, and one column per client
(`client_0_harmonic_ms`, `client_1_harmonic_ms`, ...)
carrying that client's harmonic mean latency in the
same second, and an `rms_ms` column with that
second's overall root mean square latency (the
square root of the mean of the squared latencies),
one column per op (`set_rms_ms`, `get_rms_ms`,
`incr_rms_ms`, `del_rms_ms`) carrying that op's root
mean square latency in the same second, and one
column per client (`client_0_rms_ms`,
`client_1_rms_ms`, ...) carrying that client's root
mean square latency in the same second, and a
`trimean_ms` column with that second's overall
trimean latency ((p25 + 2*p50 + p75) / 4), and one
column per op (`set_trimean_ms`, `get_trimean_ms`,
`incr_trimean_ms`, `del_trimean_ms`) carrying that
op's trimean latency in the same second, and one
column per client (`client_0_trimean_ms`,
`client_1_trimean_ms`, ...) carrying that client's
trimean latency in the same second, and a
`midhinge_ms` column with that second's overall
midhinge latency ((p25 + p75) / 2), and one column
per op (`set_midhinge_ms`, `get_midhinge_ms`,
`incr_midhinge_ms`, `del_midhinge_ms`) carrying that
op's midhinge latency in the same second, and one
column per client (`client_0_midhinge_ms`,
`client_1_midhinge_ms`, ...) carrying that client's
midhinge latency in the same second, and a
`midrange_ms` column with that second's overall
midrange latency ((min + max) / 2), and one column
per op (`set_midrange_ms`, `get_midrange_ms`,
`incr_midrange_ms`, `del_midrange_ms`) carrying that
op's midrange latency in the same second, and one
column per client (`client_0_midrange_ms`,
`client_1_midrange_ms`, ...) carrying that client's
midrange latency in the same second
— see below),
`--history` (record this run in the history file so later runs can
be compared against it), `--history-file` (where the history lives,
default `~/.kvbench/history.jsonl`), `--show-history` (print the
recorded run history and exit, no benchmark is run),
`--trend` (print an ops/sec trend chart per backend from the
recorded run history and exit, no benchmark is run),
`--trend-out PATH` (with `--trend`, also write the trend chart to
a Markdown file — the same text printed to stdout — so it can be
committed or attached to a report; needs `--trend`),
`--trend-json PATH` (with `--trend`, also write the trend chart
as JSON to this file, so a script can read the trend without
parsing the Markdown chart; needs `--trend`),
`--best-worst` (print a best-run vs worst-run comparison per
backend from the recorded run history and exit, no benchmark is
run — ops/sec and p99 for the best and worst runs, overall and
per operation, with the percentage change between them, plus
each picked run's per-operation latency histograms),
`--best-worst-out PATH` (with `--best-worst`, also write the
comparison to a Markdown file; needs `--best-worst`),
`--best-worst-json PATH` (with `--best-worst`, also write the
comparison as JSON; needs `--best-worst`),
`--history-limit` (how many recent runs `--show-history` and
default 20),
`--history-export PATH` (export the recorded run history as
portable JSON to this file and exit, no benchmark is run — all
backends, or only the ones named with `--history-export-backend`),
`--history-export-backend NAME` (with `--history-export`, only
export runs of this backend, e.g. `cinder (127.0.0.1:6379)`;
repeatable, other backends are left out),
`--history-import PATH` (import a history export — see
`--history-export` — into the history file and exit, no
benchmark is run: new runs are appended, identical runs are
skipped, and runs that conflict with a recorded run keep the
existing record; a bad export file fails with exit 2 and the
history is left untouched),
`--prune` (prune old runs from the history file and exit, no
benchmark is run — see below),
`--prune-keep N` (with `--prune`, keep the N most recent runs
of each backend and drop the rest, e.g. `--prune-keep 20`),
`--prune-before TIMESTAMP` (with `--prune`, drop runs older
than this ISO timestamp, e.g. `2026-11-01T00:00:00Z`; a
timestamp with no timezone is read as UTC),
`--prune-backend NAME` (with `--prune`, only prune runs of
this backend, e.g. `cinder (127.0.0.1:6379)`; repeatable, other
backends are left alone),
`--prune-all` (with `--prune`, remove every run of the selected
backends — the explicit flag for clearing a backend's history
out entirely; it cannot be combined with `--prune-keep` or
`--prune-before`),
`--dry-run` (with `--prune`, show what would be removed
without changing the history file),
`--compare-file` (compare this run against a previous run's JSON
report — ops/sec and p99 side by side per backend, with the
percentage change and a verdict in both reports; see below),
`--compare-history` (compare this run against a run recorded in
the history file instead of a JSON report — pick it by index, `0`
for the oldest run, `-1` or `latest` for the most recent, or by
ISO timestamp for the latest run at or before that time, e.g.
`--compare-history -1`; the history file is `--history-file`,
default `~/.kvbench/history.jsonl`; mutually exclusive with
`--compare-file`),
`--compare-history-json PATH` (with `--compare-history`, also
write the comparison as a standalone JSON file — the exact
comparison the run's JSON report carries under `comparison`,
same entries, per-op deltas and per-op histograms, so a script
can read it without parsing the report; needs
`--compare-history`),
`--compare-file-json PATH` (with `--compare-file`, also
write the comparison as a standalone JSON file — the exact
comparison the run's JSON report carries under `comparison`,
same entries, per-op deltas and per-op histograms, so a script
can read it without parsing the report; needs
`--compare-file`),
`--compare-same-workload` (with `--compare-history`, only
consider recorded runs whose workload matches this run's, so the
baseline is the latest run that measured the same workload; with
`--best-worst`, only consider runs whose workload matches the
latest recorded run's),
`--regression-threshold` (with `--compare-file` or
`--compare-history`, exit 3 when any backend's ops/sec fell by
more than that many percent, or its p99 rose by more than that
many percent, versus the baseline run),
`--slo-p99-ms` (SLO gate: exit 4 when any backend's measured p99
latency is above that many milliseconds),
`--slo-error-rate` (SLO gate: exit 4 when any backend's error rate
is above that many percent of attempted ops),
`--slo-op OP:P99,ERR` (repeatable: per-operation SLO gate — gate
one operation type on its own p99 and error-rate thresholds, e.g.
`SET:5,0.1` means SET ops breach when their p99 is above 5 ms or
their error rate is above 0.1%; either threshold may be left empty,
e.g. `SET:5,` gates p99 only; a later entry for the same op
replaces the earlier one).
`--slo-preset PATH` (load SLO thresholds from a JSON preset file
instead of passing them on the command line — see the SLO gate
section for the format; CLI flags override preset values).
`--workload FILE` (load the workload from a JSON config file
instead of the command line — see the Workload config file section
for the format; a config file and command-line workload flags
conflict, so pass one or the other, not both).

## Workload config file

With `--workload FILE` the workload comes from a JSON file instead
of the command line, so a benchmark can be checked in and re-run
exactly — the same file, the same workload, on any machine. Every
key is optional; a key the file does not set keeps the command-line
default:

```json
{
  "ops": 20000,
  "clients": 4,
  "keys": 1000,
  "key_prefix": "kvbench",
  "value_size": 32,
  "mix": "45:40:10:5",
  "pipeline": 1,
  "distribution": "uniform",
  "zipf_skew": 1.0,
  "hot_keys": 5,
  "seed": 1234,
  "timeout": 5.0,
  "duration": "10s",
  "warmup": "2s",
  "repeat": 1,
  "sweep_keyspace": [100, 1000],
  "sweep_clients": [1, 2, 4],
  "sweep_value_size": [32, 128],
  "sweep_pipeline": [1, 5],
  "sweep_mix": ["100:0", "90:10"]
}
```

`mix` takes the same forms as `--mix` (`SET:GET:INCR:DEL` weights,
a `SET:GET:INCR` triple, a `READ:WRITE` ratio, or a preset name);
`duration` and `warmup` take the same forms as `--duration`
(`10s`, `2m`, or a bare number of seconds — a JSON number is
seconds directly, so `"duration": 10` means 10 seconds); the
sweeps are JSON arrays of positive integers, sorted and
deduplicated like the comma-separated flags. `sweep_mix` is a list
of `"READ:WRITE"` ratio strings, parsed like the `--sweep-mix`
flag (read-heaviest first, duplicates dropped). `ops` and `duration`
are mutually exclusive, like the flags.

A config file and command-line workload flags conflict: passing
`--workload` together with `--ops`, `--duration`, `--warmup`,
`--clients`, `--keys`, `--key-prefix`, `--value-size`, `--mix`,
`--pipeline`, `--distribution`, `--zipf-skew`, `--hot-keys`,
`--seed`, `--timeout`, `--repeat`, or any `--sweep-*` flag fails
the run with exit 2 instead of silently merging the two. Server,
target, output, comparison, SLO and history flags are not workload
flags and still combine with `--workload` (`--baseline`,
`--compare`, `--history`, `--slo-preset` and the rest all work the
same way). A missing, unreadable, invalid, or out-of-range config
file also fails with exit 2 before any benchmark starts.

Both reports record the workload the file declared: the JSON
report carries the config path under `workload.workload_file`
alongside the resolved values, the Markdown report names the file
in its Workload section, and a run recorded with `--history`
carries both in its history record — so a run is reproducible
from its record even without the file. Two runs with the same
resolved values are the same workload for `--compare-same-workload`,
whether one was declared in a file and the other on the command
line. The checked-in `workload.json` is an example file with the
defaults.

Every run writes a JSON report alongside the Markdown one, with the
same workload settings and per-backend results (ops, ops/sec, elapsed,
errors, first error, and the full latency summary) in a machine-readable
form. Use `--json path.json` to put it somewhere else. The JSON
workload section carries the key distribution (`distribution` and
`zipf_skew`, null for uniform), and each result carries its measured
hot-set hit rate (`hot_hit_rate`: the share of ops that hit the
hottest 1% of keys).

## Run history

With `--history` every run appends one JSON record per backend to
`~/.kvbench/history.jsonl` (use `--history-file PATH` to put it
somewhere else): timestamp, backend, ops, ops/sec, mean/p50/p95/p99
latency, errors, and the workload settings. `python -m kvbench.cli
--show-history` prints the most recent runs (20 by default,
`--history-limit N` to change it) as a table with the ops/sec change
versus the previous run of the same backend, so a cinder speedup —
or a regression — reads at a glance. The history file is plain
JSONL, one record per line, and a corrupt line is skipped on load
rather than failing the trend view.

With `--trend` the same history renders as an ops/sec-over-time
chart, one section per backend: a table of the most recent runs
(20 by default, `--history-limit N` to change it) with ops/sec,
the change versus the previous run of that backend, p99 and
the run's total error count alongside (an Errors column, n/a
for a record with no numeric count), plus a sparkline of ops/sec over those runs (oldest to
newest) and the first-to-last change in ops/sec and in p99 — a
backend whose tail crept up reads at a glance even when its
throughput moved the other way — plus a per-op ops/sec and p99
delta table, first run to last, one row per op that ran, with
the first and last runs' ops/sec and p99 and the percentage
change of each, plus an Errors column per side with each side's
per-op error count (n/a for a side recorded before 0.92.0, when
records carried no per-op error counts), so an overall move also
shows which op moved, not just its tail, and whether it also
started failing. An op that failed every attempt on one side
still gets a row there (records since 0.94.0): 0 ops/sec, a
n/a p99 and a n/a p99 delta, with its error count on that side.
Runs recorded before 0.22.0 carry no per-op
data and show no table, and a backend with a single run in the
window has no first-to-last to compare and shows none either.
A backend with a single
recorded run shows its one value with no delta and a single
block, and no first-to-last lines; an empty history prints the
same "No runs recorded yet"
message as `--show-history`. Below the overall chart each backend
also gets a per-operation trend section — one table per op (SET,
GET, INCR, DEL) that ran, with that op's ops/sec, its change versus
the previous run that ran the same op, its p99 and that op's
error count alongside (an Errors column, n/a for a run recorded
before 0.92.0, when records carried no per-op error counts),
plus its own
sparkline and first-to-last change in ops/sec and in p99 — so a
SET regression reads
at a glance even when GETs dominate the mix, and a SET tail that
crept up reads at a glance even when SET throughput moved the
other way. Runs recorded
before 0.22.0 carry no per-op data and simply show no per-op
sections; a run that never ran an op (a read-only mix has no
SET) leaves that op out of its own table. Each per-op section
ends with that op's first-to-last histogram comparison — that
op's p50/p99 in the first and last runs that ran it, the p99
change, the bucket drift, and an Errors column per side with
each side's error count for the op (n/a for a run recorded
before 0.92.0) — plus the first run's histogram
block for that op, drawn with the same shared helper as the
latest run's block, so that op's two shapes can be read side
by side next to its comparison; a section whose op ran in
only one run in the window, or whose first or last run that
ran the op was recorded before 0.43.0, recorded no per-op
latencies, or carries malformed histograms, renders a note
naming the reason instead of a table, and no first-run block.
Each per-op section also ends with that op's own best and
worst runs by that op's ops/sec, with the percentage changes
between them and each pick's error count for that op in an
Errors row (n/a for a run recorded before 0.92.0), plus its
best and worst runs' histogram blocks
next to its first-to-last comparison, drawn with the same
shared helper as the best/worst view's blocks, so an op whose
throughput swung mid-window still names the runs that swung
it, plus that op's own best-vs-worst histogram comparison
table — its p50/p99 in its worst and best runs, the p99
change, the bucket drift, and an Errors column per side,
built from the same shared helper
the best/worst view uses, so a p99 move between the op's best
and worst runs shows how its latency shape moved; a section
whose op's best and worst runs are the same run, or whose
best or worst run was recorded before 0.43.0, recorded no
per-op latencies, or carries malformed histograms, renders a
note naming the reason instead of a table. The first-to-last
table and blocks stay as they are.
Each backend's trend
also ends with the latest run's per-operation latency
histograms — the same log-spaced buckets per operation that ran
as the regular run's `histograms_by_op`, drawn with the same
shared helper as the `--best-worst` output and the single-run
report, so the views cannot disagree — so a p99 move in the
trend names the op whose latency shape moved. History records
carry the histograms since 0.43.0; a latest run recorded before
that, one recorded with no per-op latencies, or one whose
recorded histograms are malformed shows a note naming the
reason instead of a histogram block. Below the latest run's
histograms each backend also gets a per-op histogram comparison
between the first and last runs in the trend — a table with each
op's p50 and p99 in the first and last runs, the p99 change,
the bucket drift (the largest single-bucket share move, in
percentage points, with the bucket it moved in), and an Errors
column per side with each side's per-op error count (n/a for
a run recorded before 0.92.0, when records carried no per-op
error counts) — plus the first
run's per-op histogram block, drawn with the same shared helper
as the latest run's, so the two shapes can be read side by side
and a p99 move shows how each op's latency shape moved between
the first and last runs. A backend with a single run in the
window has no comparison; a first or last run recorded before
0.43.0, one recorded with no per-op latencies, or one whose
recorded histograms are malformed shows a note naming the reason
instead of a comparison.

A sweep run recorded with `--history` also records each sweep
step — one ops/sec and p99 per keyspace size, client count, value
size, pipeline depth and read:write ratio, plus the step's
per-operation latency histograms — and below the per-op sections each backend gets one
trend section per step that ran, with the same table, delta,
sparkline and first-to-last change as the overall chart — the
table carrying the step's total error count in an Errors
column, summed from its per-op counts (n/a for a step recorded
before 0.95.0, when steps carried no per-op counts) — plus a
p99 first-to-last change per step, and the step's per-operation
latency histograms from the latest run that recorded it, drawn
with the same shared helper as the latest run's block, and the
step's first-to-last per-op histogram comparison — each op's
p50/p99 in the first and last runs that recorded the step, the
p99 change, and the bucket drift, plus an Errors column per
side when the steps carry per-op error counts (steps recorded
since 0.95.0 do — a step recorded before that reads n/a on its
side), built from the same shared
sweep-step rows the best/worst view already uses, and the first
run's per-op histogram block next to the comparison table,
drawn with the same shared helper as the latest run's block, so
the two shapes can be read side by side — and the same table
per operation type that ran in the step, each op's own best and
worst runs by that op's step ops/sec, with the percentage
changes between them, each op's table followed by that op's own
best-vs-worst histogram comparison — its p50/p99 in its worst
and best runs' steps, the p99 change and the bucket drift — and
the step's per-op ops/sec and p99 delta table, first run that
recorded the step to the last — one row per op that ran in the
step, with the first and last runs' ops/sec and p99 and the
percentage change of each, so a step whose throughput moved
also shows which op moved, not just its tail — so a slow-write step that still won
overall still shows up as the worst SET step — a keyspace
step's ops/sec at 100 keys is only ever compared with the same
step in other runs, so a step that slows down reads at a glance
even when the overall ops/sec moved the other way, and a step
whose tail crept up reads at a glance even when its ops/sec
moved the other way, and a p99 move in a step names the op whose
latency shape moved, and shows how that shape moved between the
first and last runs. Runs recorded before 0.37.0 carry no sweep
data and simply show no sweep sections; a step that never ran in
the window gets no section at all. A step recorded before 0.49.0
carries no per-op histograms, a step recorded with no per-op
latencies carries an empty mapping, and a step whose recorded
histograms are malformed carries something else — each renders a
note naming the reason instead of a histogram block or a
comparison table, and a step recorded in only one run in the
window renders a note instead of a comparison table, and no
first-run block — a single run's first shape is the latest
run's block just above, so there is nothing more to show.

With `--trend-out PATH` the same chart is also written to a
Markdown file — the exact text printed to stdout — so the trend
can be committed next to a report or attached to one instead of
being re-rendered from the history file each time. The parent
directory is created when needed, and `--trend-out` without
`--trend` is rejected (exit 2), since there is no chart to
write without it.

With `--trend-json PATH` the same trend is also written as JSON
— one entry per backend under `backends`, with the runs in the
window (timestamp, ops/sec, the change versus the previous run,
p99 and the run's total error count under `errors`, null for
a record with no numeric count), the sparkline, the first-to-last change in ops/sec and
in p99, the per-op ops/sec and p99 deltas, first run to last,
under `per_op_deltas` — one row per op that ran, with the first
and last runs' ops/sec and p99 and the percentage change of
each, plus each side's per-op error count under `errors` and
`baseline_errors` (null for a side recorded before 0.92.0), or
None when the backend was recorded in only one run in the
window or a side carries no usable per-op numbers — the
same table per operation type that ran under
`per_op` (each run row carrying that op's error count under
`errors`, null for a run recorded before 0.92.0) — each op's
section also carrying its own
first-to-last per-op histogram comparison under
`histogram_comparison` (that op's p50/p99 in the first and
last runs that ran it, the p99 change, the bucket drift, and
each side's error count for the op under `errors_from` and
`errors_to`, null for a side recorded before 0.92.0, or a
note naming why there is none), and the first run's
histograms for that op under `first_histograms_by_op`,
present exactly when the Markdown chart shows a first-run
block for the op, and the same best/worst picks for that op
under `best_worst` — the op's own best and worst runs by its
ops/sec, with the percentage changes between them, that op's
error count under `errors` on each pick (null for a run
recorded before 0.92.0) and the
op's histogram bucket list on each pick, plus that op's own
best-vs-worst histogram comparison under
`histogram_comparison` on the pick — the latest run's
per-operation latency histograms under
`histograms_by_op` (or a note under `notes` naming why there are
none), and the per-op histogram comparison between the first and
last runs under `histogram_comparison` (its rows carrying
each side's per-op error count under `errors_from` and
`errors_to` too) — plus one per-step trend
section per sweep step that ran in the window under
`sweep_trends`: the step's runs table (each row carrying the
step's total error count under `errors`, its per-op counts
summed, null for a step recorded before 0.95.0), sparkline and
first-to-last change in ops/sec and in p99, and the step's per-op latency
histograms from the latest run that recorded it (or a note under
`notes` naming why there are none), and the step's first-to-last
per-op histogram comparison under `histogram_comparison` (each
op's p50/p99 in the first and last runs that recorded the step,
the p99 change, and the bucket drift, plus each side's per-op
error count, or a note naming why there is none), and the first run's per-op histograms under
`first_histograms_by_op` — the same shapes the Markdown chart
draws next to the comparison table, present exactly when the
chart shows a first-run block — and the same pick per operation
type that ran in the step under `per_op` on each trend entry —
each op's best and worst runs by that op's step ops/sec, with
the percentage changes between them, and that op's own
best-vs-worst histogram comparison under
`histogram_comparison` on each pick — and the step's per-op
ops/sec and p99 deltas, first run that recorded the step to
the last, under `per_op_deltas` on each trend entry — one row
per op that ran in the step, with the first and last runs'
ops/sec and p99 and the percentage change of each, or None
when the step was recorded in only one run in the window or a
side carries no usable per-op numbers — the same per-step trend sections the Markdown chart
renders, built from the same shared helper, so a script reading
the trend JSON sees what the chart shows for the same step — plus one per-step sweep section per sweep step that ran in the window under `sweeps`:
the step's best and worst runs by the step's own ops/sec, the
percentage changes between them, each pick's step total error
count under `errors` (its per-op counts summed, null for a
step recorded before 0.95.0), and the step's per-op latency
histograms from both runs — or notes naming why a pick has none
— plus the step's per-op histogram comparison under
`histogram_comparison` on each sweep entry, with `rows` carrying
the same per-op numbers or `notes` naming why there is none —
plus the same pick per operation type that ran in the step
under `per_op` on each sweep entry — the same per-step
sections `--best-worst-json` carries, built
from the same shared helper, so a script reading the trend JSON
sees what the best/worst views show for the same step. Like
`--trend-out`, `--trend-json` without `--trend` is rejected
(exit 2).

With `--best-worst` the same history renders as a best-run vs
worst-run comparison, one section per backend: a table with the
best and worst runs' ops/sec and p99 side by side, each run's
total error count (an Errors row, n/a for a record with no
numeric count), and the percentage change between them, so a backend whose throughput
swings run to run reads at a glance — a wide spread says the
runs vary a lot, a narrow one says the backend is steady. Each
backend also gets the same table per operation type (SET, GET,
INCR, DEL) that ran, picked independently by that op's ops/sec, so a
slow-write run that still won overall still shows up as the
worst SET run, each pick carrying that op's error count in an
Errors row (n/a for a run recorded before 0.92.0), so an op
that got faster while failing more does not read as a pure
win there either. Each picked run also carries its per-operation
latency histograms — the best and worst runs' full per-op
histogram blocks under the overall table, and each per-op
pick's own histogram under that op's table — the same
log-spaced buckets as the regular run's `histograms_by_op`,
drawn with the same shared helper as the single-run report
and the `--compare` output, so a p99 move names the op whose
latency shape moved. Each per-op section also carries its own
per-op histogram comparison table — that op's p50 and p99 in
its worst and best runs, the p99 change, the bucket drift,
and an Errors column per side with each side's error count
for the op (n/a for a run recorded before 0.92.0)
— built from the same shared rows as the overall comparison's
row for that op, so the per-op numbers agree with the overall
table, and a note naming the reason instead when the op's
best and worst runs are the same run, or a run was recorded
before 0.43.0, with no per-op latencies, or with malformed
histograms. Below the best and worst runs' histogram
blocks each backend also gets a per-op histogram comparison
between the two runs — a table with each op's p50 and p99 in
the worst and best runs, the p99 change, the bucket drift
(the largest single-bucket share move, in percentage points,
with the bucket it moved in), and an Errors column per side
with each side's per-op error count (n/a for a run recorded
before 0.92.0) — the same table the `--trend`
view renders for its first and last runs, built from the same
shared rows, so a p99 move between the runs shows how each
op's latency shape moved. History records carry the histograms
since 0.43.0; runs recorded before that show a note instead of
histogram blocks. A backend with a single recorded run has that run
as both best and worst, with 0.0% deltas and no histogram
comparison, and a best or worst run recorded before 0.43.0,
one recorded with no per-op latencies, or one whose recorded
histograms are malformed renders a note naming the reason
instead of a comparison table. Below the per-op sections each
backend also gets one best-vs-worst section per sweep step that
ran — the best and worst runs for that step by the step's own
ops/sec, with each pick's step total error count in an Errors
row (summed from its per-op counts, n/a for a step recorded
before 0.95.0) and the step's per-operation latency histograms
from both runs, drawn with the same shared helper as the `--trend`
view's per-step blocks, so the two views cannot disagree. The
step's best and worst runs are picked independently of the
overall pick, so a step that slowed down in the run that won
overall still shows its own shape. Each step's section ends
with a per-op histogram comparison between its best and worst
runs — each op's p50 and p99 in the two steps, the p99 change,
and the bucket drift, plus an Errors column per side when the
steps carry per-op error counts (steps recorded since 0.95.0
do — a step recorded before that reads n/a on its side) —
built from the same shared rows as the
overall comparison, so a p99 move in a step shows how each
op's latency shape moved — followed by the same table per
operation type that ran in the step: each op's own best and
worst runs by that op's step ops/sec, so a slow-write step
that still won overall still shows up as the worst SET step,
each followed by that op's histograms for its own best and
worst runs and that op's own histogram comparison table. Each
step's section also ends with a per-op ops/sec and p99 delta
table, best run to worst — one row per op that ran in the step,
with the best and worst runs' step ops/sec and p99 and the
percentage change of each — so a step whose throughput moved
also shows which op moved, not just its tail. A step recorded
in only one run, or one with no usable per-op numbers on
either side, carries no table — the histogram comparison note
already names the reason — and an op the worst run never ran
carries its best-run numbers with n/a deltas. A
step record carries no per-op ops/sec, so each op's step
ops/sec is its histogram sample count over the step's elapsed
time (step ops over step ops/sec). A step record carries no per-op
percentile fields, so the step's p50 and p99 are read off its
histogram buckets (the upper edge of the bucket holding the
percentile rank). A step recorded before
0.49.0 carries no per-step histograms, a step recorded with no
per-op latencies carries an empty mapping, and a step whose
recorded histograms are malformed carries something else — each
renders a note naming the reason instead of a block, and a step
recorded in only one run renders a note instead of a
comparison table — and a step with no usable histograms
carries no per-op sections at all. With
`--compare-same-workload` only runs whose workload matches the
latest recorded run's are considered — the same
apples-to-apples rule `--compare-history` uses, so a quick smoke
run never becomes the worst run next to a full-size one — and
the header names the workload that was matched.
`--best-worst-out PATH` writes the same comparison to a Markdown
file (the exact text printed to stdout), and
`--best-worst-json PATH` writes it as JSON (best and worst run
per backend and per op, with ops/sec, p99, the overall picks'
total error count and each per-op pick's error count for that
op under `errors` (null for a record with no
numeric count, or a per-op pick recorded before 0.92.0), the
deltas, and the
per-op histograms — `histograms_by_op` on the best and worst
runs, `histogram` on each per-op pick — plus each per-op
section's own histogram comparison under
`per_op.<OP>.histogram_comparison`, with `rows` carrying that
op's p50/p99 in its worst and best runs, the p99 change, the
bucket drift, and each side's error count for the op under
`errors_from` and `errors_to` (null for a side recorded
before 0.92.0), or `notes` naming why there is none — plus the per-op
histogram comparison under `histogram_comparison`, with `rows`
carrying each op's p50/p99 in the worst and best runs, the p99
change, the bucket drift, and each side's per-op error count,
or `notes` naming why there is
none — plus one per-step sweep section per sweep step that ran
under `sweeps`: the step's best and worst runs by the step's
own ops/sec, the deltas, each pick's step total error count
under `errors` (its per-op counts summed, null for a step
recorded before 0.95.0), and the step's per-op histograms from
both runs — `histograms_by_op` on the best and worst step
picks — or `notes` naming why a pick has none — plus the
step's per-op histogram comparison under `histogram_comparison`
on each sweep entry, with `rows` carrying the same per-op
numbers or `notes` naming why there is none — plus the
step's per-op ops/sec and p99 deltas under `per_op_deltas`
on each sweep entry, one row per op that ran in the step with
the best and worst runs' step ops/sec and p99 and the
percentage change of each, or None when the step was recorded
in only one run or a side carries no usable per-op numbers —
plus the same pick per operation type that ran in the step under `per_op`
on each sweep entry, with the best and worst runs by that op's
step ops/sec, the deltas, the op's histogram bucket list on
each pick under `histogram`, and the op's own histogram
comparison under `histogram_comparison`, so a script
reading the JSON sees what the Markdown table shows), so a
script can read the spread without parsing the table. Both need
`--best-worst` (exit 2 otherwise), like `--trend-out` needs
`--trend`.

With `--prune` old runs are removed from the history file, per
backend, so a history that grows by a run a day stays small
enough to read: `--prune-keep N` keeps the N most recent runs
of each backend and drops the rest, `--prune-before TIMESTAMP`
drops runs older than that ISO timestamp (a timestamp with no
timezone is read as UTC, the same rule `--compare-history`
uses), and both may be given — a run must pass both to stay.
`--prune-backend NAME` (repeatable) limits the prune to the
named backends; other backends are left alone entirely. A
prune never empties a backend on its own: a selection that
would remove every recorded run of a backend is refused (exit
2) unless `--prune-all` is given — the explicit flag for
clearing a backend's history out entirely, which cannot be
combined with `--prune-keep` or `--prune-before`. With
`--dry-run` the same selection is computed and printed — one
line per backend with how many runs would be removed, the
timestamp range of those runs, and how many would be kept —
but the file is not changed. The prune rewrites the file
atomically (temp file + rename) and keeps the surviving runs in
their original order; corrupt lines are dropped on rewrite,
since loading already skips them, and a run whose timestamp
cannot be parsed is kept by `--prune-before` — its age cannot
be known, so the prune does not guess.

With `--history-export PATH` the same history is written out as
portable JSON — one document with a `records` list, the tool and
version that wrote it, and the export time — so a history can
move between machines: `--history-export-backend NAME`
(repeatable) exports only that backend's runs, and an empty
history exports an empty records list. With `--history-import
PATH` an export is merged back into the history file
(`--history-file`, default `~/.kvbench/history.jsonl`): records
merge by (backend, timestamp), so a record already in the
history with identical content is skipped as a duplicate, a
record with the same backend and timestamp but different
content is a conflict — the existing record is kept and the
imported one dropped, so an import never overwrites a recorded
run — and new records are appended in export order. The import
prints how many runs were added, skipped as duplicates, and
kept over conflicts. A missing, unreadable or malformed export
file — not JSON, no `records` list, or a record with no backend
or timestamp — fails the run (exit 2) before the history file
is touched, so a bad import never half-merges.

## Comparing against a previous run

With `--compare-file PATH` the run is compared against a previous
run's JSON report (the `--json` output of an earlier run, usually
the last one): each backend is matched by name, and both reports
gain a Comparison with previous run section with ops/sec and p99
side by side, the percentage change of each, an Errors column
per side with that side's total error count (under `errors` /
`baseline_errors` on the entry in JSON; n/a/null for a baseline
with no numeric count, e.g. one recorded before error
tracking), and a verdict per
backend — `faster`, `slower`, `about the same` (within 1%), or
`regression` when a threshold was given and passed. The
one-line verdict printed to stdout carries the same totals
(`errors now N, prev M`, n/a for a side with no numeric
count), so a terminal-only run that got faster while failing
more does not read as a pure win there either; the totals are
context only and do not change the verdict or the regression
gate, which still judge ops/sec and p99 alone. Each compared
backend also carries a per-operation p99 / ops-sec delta table —
one row per op that ran, with the current and baseline ops/sec and
p99 and the percentage change of each, plus an Errors column per
side with each side's per-op error count — n/a when a side
carries none (a baseline written before 0.92.0, or an op the
baseline never ran) — under
`comparison.entries[].per_op` in JSON, so a p99 move names the op
that moved, not just that the p99 moved, and a comparison shows
whether the op that got slower also started failing. Each compared backend
also carries a best/worst op section — the op whose ops/sec rose
most and the op whose p99 fell most, and the other end of each —
under `comparison.entries[].best_worst` in JSON and as a table
under the per-op table in Markdown, built from the same per-op
deltas, so the two views cannot disagree and the op that moved
most reads at a glance. Each best/worst op also carries its
per-operation latency histogram from both runs — the current
run's buckets under `histogram` and the baseline run's under
`baseline_histogram` on each pick — drawn as now/prev blocks
under the table in Markdown, so the op that moved most also
shows how its latency shape moved; the same op picked on both
measures renders once, and a baseline that carries no per-op
histograms renders only this run's shape. Below the histogram
blocks the best/worst section also carries a per-op histogram
comparison table for the picked ops — each op's p50 and p99 in
both runs, the p99 change, and the bucket drift, plus an Errors
column per side with each side's per-op error count (n/a when a
side carries none, e.g. a baseline written before 0.92.0) — under
`comparison.entries[].best_worst.histogram_comparison` in JSON,
built from the same shared pick dicts, so the shape move reads
as numbers as well as bars; a baseline that carries no per-op
histograms renders a note naming the reason instead of a table,
and the per-op delta rows carry each side's p50 as well, so the
table's numbers agree with the delta table just above it. Each
compared backend also carries a per-op histogram comparison table
for every op that ran — one row per op, with each op's p50 and p99
in both runs, the p99 change, and the bucket drift, plus an Errors
column per side with each side's per-op error count (n/a when a
side carries none, e.g. a baseline written before 0.92.0) — under
`comparison.entries[].per_op_histogram_comparison` in JSON and as
a table under the per-op delta table in Markdown, built from the
same per-op rows and both runs' histograms, so an op that moved
while another op moved more still shows how its latency shape
moved, and a shape move that came with failures reads as one; a baseline that carries no per-op histograms renders a
note naming the reason instead of a table. A run that swept
(keyspace, clients, value size, pipeline or mix) also carries a
per-step sweep comparison for every kind it swept — one row per
step, matched by step value, with the current and baseline
ops/sec and p99 and the percentage change of each, plus an
Errors column per side with that side's total error count (its
per-op counts summed, under `errors` / `baseline_errors` on
the row in JSON; n/a/null for a side with no usable counts,
e.g. a step recorded before 0.95.0, and for a step the
baseline never ran on the baseline side), so a step that got
faster than the baseline while failing more does not read as
a pure win — under
`comparison.entries[].sweeps` in JSON and as a table per kind in
Markdown, so a step that slowed down reads at a glance even when
the overall ops/sec moved the other way; each step's row also
carries a per-op ops/sec and p99 delta table — one row per op
that ran in the step, with the current and baseline ops/sec and
p99 and the percentage change of each, under `per_op` on the row
in JSON and as a table under the step's sweep table in Markdown,
built from the step's own per-op numbers (each op's ops/sec from
its histogram sample count over the step's elapsed time, its
p50/p99 read off its buckets), so a step that slowed down also
shows which op's throughput moved; the step's table carries
an Errors column per side when the steps carry per-op error
counts (steps recorded since 0.95.0 do — a step recorded
before that reads n/a on its side, and an op that failed
every attempt in the step still gets a row, with 0 ops/sec,
n/a p99 and its error count); each step's row also
carries a per-op histogram comparison for that step — each op's
p50 and p99 in the previous and current runs' steps, the p99
change, and the bucket drift, with an Errors column per side
when the steps carry per-op error counts (steps recorded since
0.95.0 do — a step recorded before that reads n/a on its side),
read off the steps' per-op
histograms (the p50/p99 are bucket upper edges, since a step
carries no per-op percentile fields) — under
`per_op_histogram_comparison` on the row in JSON and as a table
per step under the sweep table in Markdown, so a step that slowed
down also shows which op's latency shape moved; each step's row
also carries the same best/worst op picks for that step — the op
whose ops/sec rose most and the op whose p99 fell most within
that step, and the other end of each, with each picked op's
histograms from both runs and a per-op histogram comparison
table for the picked ops, with an Errors column per side when
the steps carry per-op error counts (steps recorded since
0.95.0 do — a step recorded before that reads n/a on its
side) — under `best_worst` on the row in
JSON and as a section under the step's blocks in Markdown, so a
step that slowed down also names the op that moved most; a step
the baseline never ran carries no best/worst picks but still
shows its per-op numbers with n/a deltas, and a step that
carries no per-op histograms (a report written before 0.33.0,
or a history record before 0.49.0) renders a note naming the
reason instead of a table.
A history baseline
compares steps the same way when its record carries them
(records since 0.37.0 do), a kind the baseline never swept
carries a note naming the reason instead of rows, and a run that
swept nothing renders no sweep tables. The regression gate still
applies to the main run only, not to individual steps. A comparison with a single op, or two
identical runs, carries a note saying so instead of a spread, and
a baseline that carries no per-op stats carries a note saying
there is no best or worst op. A history baseline
compares per op the same way when its record carries per-op stats
(records since 0.22.0 do); a baseline that carries none still
shows this run's per-op numbers with n/a deltas, and a note
saying why the baseline's are missing. Each compared
backend also carries its per-operation latency histograms — the
current run's, and the baseline run's when the baseline carries
them (JSON reports since 0.32.0 do, and history records since
0.43.0 do) — under
`comparison.entries[].histograms_by_op` and
`baseline_histograms_by_op` in JSON, and as blocks under the
comparison table in Markdown, so a p99 move names the op whose
latency shape moved. Backends in
only one of the two runs are named rather than silently dropped,
and when the workload differs from the baseline run's (ops,
clients, keys, mix, pipeline, ...) the reports warn that the
comparison is approximate, so a comparison only means something
when both runs used the same workload. The JSON report carries the
same comparison under `comparison`, with the baseline file, its
generation time, the workload differences, and the per-backend
entries.

With `--regression-threshold PCT` the comparison becomes a gate:
the run exits 3 when any backend's ops/sec fell by more than PCT
percent, or its p99 rose by more than PCT percent, versus the
baseline run — after the reports are written, so the regression
is visible in them. A missing or unreadable baseline file fails
the run before any benchmark starts. `--regression-threshold`
without `--compare-file` or `--compare-history` is rejected.
Small runs are noisy on a shared machine, so use a threshold well
above run-to-run jitter for the workload you gate on.

With `--compare-history SELECTOR` the baseline comes from the
history file (`--history-file`, default
`~/.kvbench/history.jsonl`) instead of a JSON report: one recorded
run per backend is picked out of the history and compared the same
way — same side-by-side table, same verdicts, same regression
gate, same workload-difference warning. The selector is per
backend, since a run is recorded once per backend:

- `latest`, or a negative index: count back from the most recent
  run of that backend (`-1` is the latest, `-2` the one before).
- a non-negative index: count forward from the oldest run (`0`
  is the first run ever recorded for that backend).
- an ISO timestamp (`2026-11-22T15:00:00Z`, or `2026-11-22
  15:00` — a timestamp with no timezone is read as UTC): the
  latest run of that backend at or before that time.

A backend with no run matching the selector — an index past how
many runs it has, or a timestamp before its first run — is left
out of the comparison rather than invented, and shows up as an
unmatched backend in the reports; a selector that matches no
backend at all fails the run before any benchmark starts, as does
a missing history file or an invalid selector. The reports name
the history file and the selector as the baseline, and the JSON
report carries the baseline under `comparison` with
`"source": "history"` (a report-file baseline carries
`"source": "report"`). `--compare-file` and `--compare-history`
together are rejected — pick one baseline. With
`--compare-history-json PATH` the same comparison is also
written as a standalone JSON file — the exact `comparison` dict
the run's JSON report carries, written through the shared helper
in `compare.py`, so the file and the report cannot disagree; a
script can read the comparison without parsing the report. Like
`--trend-json`, it needs its mode: without `--compare-history`
it is rejected (exit 2). The same export exists for a
report-file baseline: `--compare-file-json PATH` writes that
comparison the same way, through the same shared helper, and
needs `--compare-file` (exit 2 without it).

With `--compare-same-workload` the selector only sees recorded
runs whose workload matches this run's (same ops, clients, keys,
mix, pipeline, distribution and seed — the same settings the
workload-difference warning checks), so the baseline per backend
is the latest run that measured the same workload. The selector
then counts within the matching runs only: `-1` is the latest
matching run, `0` the oldest matching run, and a timestamp picks
the latest matching run at or before that time. A history file
that mixes workloads — a quick 100-op smoke run recorded next to
the nightly 20k-op run — no longer makes the regression gate
compare against the wrong run; without the flag the latest run
wins whatever its workload was, and the reports warn. When no
recorded run has the same workload the run fails before any
benchmark starts, and the reports name the baseline as e.g.
`history.jsonl (history run -1, same workload)`. The flag needs
`--compare-history`; on its own it is rejected.

## SLO gate

With `--slo-p99-ms MS` the run is gated on absolute latency: any
backend whose measured p99 is above MS milliseconds breaches the
gate. With `--slo-error-rate PCT` it is gated on reliability: any
backend whose error rate — failed ops as a share of all ops
attempted — is above PCT percent breaches it. Either flag on its
own is a gate; both together gate on both, and a backend only
needs to breach one of them to fail. Exactly at the threshold
still passes, so a threshold of 0 only fails when something
actually went wrong.

With `--slo-op OP:P99,ERR` (repeatable) each operation type gets
its own budgets on top of the global gate: `SET:5,0.1` gates SET
ops on p99 5 ms and error rate 0.1%, so a slow write fails the run
even when the overall p99 is fine. Either threshold may be left
empty (`SET:5,` gates p99 only, `SET:,0.1` gates the error rate
only); a later entry for the same op replaces the earlier one.
An op that never ran in the mix has no per-op verdict — there is
nothing to gate.

Both reports carry the gate: the Markdown report gains an SLO
gate section with the thresholds, the measured p99 and error rate
per backend, and a `pass`/`breach` verdict, plus a per-operation
table with the same verdicts per op when `--slo-op` was given,
and the JSON report carries the same gate under `slo` (with the
thresholds also recorded under `workload`, and the per-op entries
under each backend's `per_op`).

With `--slo-preset PATH` the thresholds come from a JSON file
instead of the command line, so one budget can be shared across
runs and checked into CI:

```json
{
  "p99_ms": 1,
  "error_rate_pct": 1,
  "per_op": {
    "SET": {"p99_ms": 5, "error_rate_pct": 0.1},
    "GET": {"p99_ms": 2}
  }
}
```

Every key is optional — a preset may set only the global p99, only
per-op thresholds, or any combination — and a per-op entry may set
either threshold or both, but at least one. The same ranges apply
as on the command line: p99 non-negative, error rate between 0
and 100. CLI flags override the preset: `--slo-p99-ms` replaces
the preset's global p99, `--slo-error-rate` its error rate, and
`--slo-op` replaces the preset's entry for that op, leaving the
rest of the preset in place. Both reports name the preset file
(`workload.slo_preset` and `slo.preset` in JSON, a line in the
Markdown SLO gate section), so a report shows where its budgets
came from. A missing, unreadable, invalid, or out-of-range preset
file fails the run with exit 2 before any benchmark starts. The gate is evaluated after the
reports are written, so a breached run still leaves a report
showing the verdict — and then the process exits 4, a distinct
code from the regression gate's 3. A run that breaches both gates
exits 4: the SLO gate is the run's own explicit budget, so it
takes precedence. Negative thresholds are rejected, and the error
rate must be between 0 and 100.

Unlike the regression gate, the SLO gate needs no baseline file:
it checks the run against budgets you choose, so it works on a
first run and in CI, where the question is not "did we get
slower than last time" but "is this fast and reliable enough to
ship".

## Continuous benchmarking

`.github/workflows/bench.yml` runs kvbench against cinder on every
push to this repo (and on manual dispatch): it checks out cinder,
builds it with `make`, starts it on port 6379, and runs

```sh
python3 -m kvbench.cli --host 127.0.0.1 --port 6379 \
    --ops 20000 --clients 4 --slo-preset slo.json --output report.md
```

The SLO gate is the gate: kvbench exits 4 when a backend breaches
the preset, which fails the workflow, so a push that makes cinder
too slow or too error-prone goes red. Both reports are uploaded as
the `kvbench-report` artifact even when the gate fails, so a failed
run still leaves its report behind to look at.

The budgets live in `slo.json`, the checked-in preset: global p99
at most 5 ms, error rate at most 1%, SET p99 at most 10 ms and
GET p99 at most 5 ms (each with error rate at most 0.1%). The
numbers are deliberately loose — about 4x the p99 measured on a
dev VM (~1 ms), where run-to-run jitter alone moves p99 between
0.8 and 1.2 ms — so the gate catches a real regression, not
runner noise. Tighten them only from numbers measured on the
runner itself.

The workflow itself cannot be executed end-to-end from a dev VM
(there is no GitHub Actions runner there); the exact commands it
runs are verified locally instead — build cinder, start it, run
the command above — and `tests/test_workflow.py` checks the
workflow file parses, triggers on push, checks out the real
cinder repo, and passes only flags the real CLI parser accepts.
To run what CI runs, locally:

```sh
# in the cinder repo
make
./cinder --port 6379 --data-dir ./data --aof-fsync everysec &
# in this repo
python3 -m kvbench.cli --host 127.0.0.1 --port 6379 \
    --ops 20000 --clients 4 --slo-preset slo.json --output report.md
```

## Report format

`report.md` contains the workload settings and one row per backend:

| Backend | Ops | Ops/sec | Mean (ms) | p50 (ms) | p95 (ms) | p99 (ms) | Errors |

The baseline row is labelled `baseline (dict)`.

In duration mode the workload section shows the run length
(`Duration: 10s`) instead of a total op count, and the results table
still shows the ops completed and ops/sec over the actual elapsed
time. The JSON report carries the duration under
`workload.duration_s` (with `workload.ops` null).

Below the table, each backend gets a latency histogram section: the
share of ops in each log-spaced bucket (`<= 0.1 ms`, `<= 0.25 ms`,
`<= 0.5 ms`, `1 ms`, `2 ms`, `5 ms`, `10 ms`, `25 ms`, `50 ms`,
`100 ms`, `250 ms`, `500 ms`, `1000 ms`, and an overflow bucket for
anything slower), drawn as text bars. The JSON report carries the
same buckets per result under `histogram`.

Each backend also gets a per-operation latency histogram section:
the same log-spaced buckets drawn separately for each operation
that ran (SET, GET, INCR, DEL), each scaled to its own largest
bucket, so a slow op type's latency shape shows separately from the
overall distribution instead of being swamped by the fast ops. The
JSON report carries the same buckets per result under
`histograms_by_op`.

With `--sweep-keyspace` the report has a Keyspace sweep section
right below the results table: one table per backend with a row per
swept size — keys, ops, ops/sec, mean and p99 — so the effect of
keyspace size on throughput reads at a glance. Each swept size also
gets its own per-operation latency histogram block under the table,
with the same log-spaced buckets per op as the regular run's
per-op histograms, so a size where one op type slows down names
the op. The JSON report
carries the same rows per result under `keyspace_sweep`, with the
per-op buckets per step under `histograms_by_op`, and the
workload section carries the swept sizes under `sweep_keyspace`.

With `--sweep-clients` the report has a Client sweep section right
below the Keyspace sweep (or the results table, when there is no
keyspace sweep): one table per backend with a row per swept count
— clients, ops, ops/sec, mean and p99 — so the effect of
concurrency on throughput reads at a glance. Each swept count also
gets its own per-operation latency histogram block under the table.
The JSON report
carries the same rows per result under `client_sweep`, with the
per-op buckets per step under `histograms_by_op`, and the
workload section carries the swept counts under `sweep_clients`.

With `--sweep-value-size` the report has a Value size sweep section
right below the Client sweep (or the Keyspace sweep, or the results
table, when there is no client sweep): one table per backend with a
row per swept size — value size in bytes, ops, ops/sec, mean and
p99 — so the effect of value size on throughput reads at a glance:
a store that copies values on every SET slows as values grow, while
one that only moves pointers does not. Each swept size also gets
its own per-operation latency histogram block under the table. The JSON report carries the
same rows per result under `value_size_sweep`, with the
per-op buckets per step under `histograms_by_op`, and the
workload section carries the swept sizes under `sweep_value_size`.

With `--sweep-pipeline` the report has a Pipeline sweep section
right below the Value size sweep (or the Client sweep, the
Keyspace sweep, or the results table, when there is no value-size
sweep): one table per backend with a row per swept depth —
pipeline depth in commands per round trip, ops, ops/sec, mean and
p99 — so the effect of pipelining on throughput reads at a glance:
where batching more commands per round trip stops helping. Each
swept depth also gets its own per-operation latency histogram block
under the table. The JSON report carries the same rows per result
under `pipeline_sweep`, with the per-op buckets per step under
`histograms_by_op`, and the workload section carries the swept
depths under `sweep_pipeline`.

With `--sweep-mix` the report has a Mix sweep section right below
the Pipeline sweep (or the Value size sweep, the Client sweep, the
Keyspace sweep, or the results table, when there is no pipeline
sweep): one table per backend with a row per swept ratio — mix as
a read:write ratio, ops, ops/sec, mean and p99 — so the effect of
the read:write mix on throughput reads at a glance: where a
store's writes start costing more than its reads. Each swept ratio
also gets its own per-operation latency histogram block under the
table. The JSON report carries the same rows per result under
`mix_sweep`, with the per-op buckets per step under
`histograms_by_op`, and the workload section carries the swept
ratios under `sweep_mix`.

With `--repeat N` and any sweep, each sweep step runs N times and
its table row shows the median ops/sec and p99 over the runs, with
a per-step repeat block below the table listing each run's ops/sec,
p99 and total error count (an Errors column, like the main run's
repeat table, n/a for a run summary with no numeric count) and the
spread of each as a percentage of its median, plus
the step's fastest-vs-slowest repeat-run histogram comparison —
the step's fastest and slowest runs by ops/sec, their overall
p50/p99 and the p99 change between them, and a per-op table with
each op's p50 and p99 in both runs, the p99 change and the bucket
drift, built from the same shared rows the single-run repeat
comparison uses, so a noisy step shows which op's latency shape
moved; a step whose runs are not comparable renders a note naming
the reason instead of a table. The JSON report carries the same
per-run values and spread under each step's `repeat` key (`runs`
and `spread`, the same shapes as the main run's `repeat`, each run
carrying its error count under `errors`, null when the count is
unknown), plus
the comparison under each step's `repeat.histogram_comparison`.
Each step's repeat block also carries a per-op fastest-vs-slowest
comparison for each op that ran — the op's own fastest and
slowest runs by that op's ops/sec, with the op's own histogram
comparison table, so a step where one op's runs swing while the
overall winner stays steady still names the op — under
`repeat.histogram_comparison.per_op` in JSON, with the picked
runs' bucket lists for the op under `fastest_histogram` and
`slowest_histogram`, and the Markdown per-op section draws the
two runs' histogram blocks for the op next to the table from
those same bucket lists; an op whose runs are not comparable renders
a note naming the reason instead of a table, and no blocks.
A sweep with `--repeat 1` keeps the old shape exactly — no
`repeat` key on any step.

With `--repeat N` the report has a Repeat runs section: one table
per backend with a row per run — ops, ops/sec, mean and p99 — so
the spread behind the reported medians reads at a glance. Below
the table a spread summary table lists, for ops/sec and p99
overall and per operation, the min, median, max, spread (max -
min) and spread as a percentage of the median, so a run that
swings wildly reads at a glance; a single run has no spread, so
the table is absent for `--repeat 1`. Each run also gets its own
per-operation latency histogram block under the table, with the
same log-spaced buckets per op as the regular run's per-op
histograms, so a run where one op type slows down names the op.
Below the histogram blocks a fastest-vs-slowest comparison
compares the fastest and slowest repeat runs by ops/sec — the
two runs' overall p50 and p99 and the p99 change between them,
plus a per-op ops/sec and p99 delta table — one row per op,
with the fastest and slowest runs' ops/sec and p99 and the
percentage change of each — so a noisy repeat run shows which
op's throughput moved as well as its tail — the table has no
Errors columns, since the per-run summaries record no per-op
error counts — plus a per-op table
with each op's p50 and p99 in both runs,
the p99 change and the bucket drift, built from the same shared
rows the trend and best/worst views use, so a noisy repeat run
shows which op's latency shape moved; a single repeat run, or
runs whose ops/sec are all identical, renders a note naming
the reason instead of a comparison. The JSON report carries
the delta table under
`repeat.histogram_comparison.per_op_deltas`, and each sweep
step's repeat block carries the same comparison — delta table
included — for that step's fastest and slowest runs. Below the comparison each
op that ran gets its own fastest-vs-slowest section — the op's
own fastest and slowest runs by that op's ops/sec, with the
op's own histogram comparison table, so a repeat run where one
op's runs swing while the overall winner stays steady still
names the op — plus the fastest and slowest runs' histogram
blocks for that op alone next to the table, drawn with the same
shared helper from the bucket lists the comparison carries under
`fastest_histogram` and `slowest_histogram` for the op, so the
shape move reads as bars as well as numbers; an op whose runs are
not comparable renders a note naming the reason instead of a
table, and no blocks. The JSON report
carries the same rows per result under `repeat.runs`, with the
per-op buckets per run under `histograms_by_op`, the spread
summary under `repeat.spread`, and the comparison under
`repeat.histogram_comparison`, with the per-op comparisons
under `repeat.histogram_comparison.per_op`.

Below the table, each backend gets a per-operation stats table:
ops, ops/sec, mean, p50, p95 and p99 latency split by SET, GET,
INCR and DEL, plus an Errors column carrying each op's failed
attempts — so a run with errors shows which op failed instead of
only a total. Ops that never ran (e.g. INCR in an `80:20` read:write mix)
are left out, but an op whose attempts all failed is carried with
0 ops, 0 ops/sec, n/a latencies and its error count, so a run that
fails every SET still names SET in the table. The JSON report carries the same split per result
under `per_op`, with the error-only op's latencies as null.

Below that, each backend gets a tail-latency attribution section:
a finding naming the factor the slowest ops come from — one
operation type, one client, hot or cold keys, or a single slow
second — or that no single factor dominates the tail, plus the
tables the finding is drawn from: per-op p99 and slow-op share,
per-client p99 and slow-op share, hot vs cold p99 and slow-op
share, and whether slow ops cluster in one second or spread over
the run. Slow ops are the ops at or above the overall p99
latency. A factor only counts as dominant when slow ops land on
it far more often than its share of all ops would predict (at
least 10 points more) and it is genuinely slower than the rest of
its dimension (p99 at least twice the p99 of everything else in
that dimension, over at least 10 samples). The JSON report carries
the same breakdown per result under `tail`.

Below that, each backend gets a per-key latency table: count,
mean, p50, p95 and p99 for the hottest keys by access count (top
5 by default, `--hot-keys` to change it, 0 to disable). The JSON
report carries the same entries per result under `hot_keys`, and
the workload section carries the count under `hot_keys`.

Below the histograms, each backend gets a latency-over-time table:
one row per second of the run with the ops completed in that second,
their mean and max latency, and an Errors column carrying how many
ops failed in that second — the same per-second counts the CSV
export carries, from the error completion times the runner records,
so a stall second that was also a failure second does not read as
pure slowness here either. One column per op that ran or failed
(`SET errors`, `GET errors`, `INCR errors`, `DEL errors`) follows
it, splitting that second's failures by operation from the error
times the runner records by op, so a second where every SET failed
while GETs sailed on does not read as uniform failures; the per-op
counts sum to the Errors column. One column per client that ran or
failed (`Client 0 errors`, `Client 1 errors`, ...) follows those,
splitting that second's failures by client from the error times the
runner records by client, so a second where one client lost its
connection while the rest sailed on does not read as a server-wide
failure second; the per-client counts also sum to the Errors column.
One column per such client (`Client 0 ops`, `Client 1 ops`, ...)
follows those, splitting that second's successful ops by client
from the completion times the runner records by client, so a
second where one client stalled while the rest carried the
throughput does not read as uniform progress; the per-client
counts sum to the Ops column. One column per op that ran or
failed (`SET ops`, `GET ops`, `INCR ops`, `DEL ops`) follows
those, splitting that second's successful ops by operation from
the per-op completion times the runner records, so a second
carried by GETs while SETs stalled does not read as uniform
progress either; the per-op counts also sum to the Ops column.
One column per such op (`SET mean (ms)`, `GET mean (ms)`,
`INCR mean (ms)`, `DEL mean (ms)`) follows those, carrying
that op's mean latency in the second from the per-op
latencies, parallel to the per-op completion times, so a
second where SETs slowed while GETs stayed fast does not read
as uniform slowness; weighting each op's mean by its count
reproduces the second's overall mean, and an op that
completed nothing that second reads `n/a` there, not 0.000 —
a mean over no ops is undefined. One column per client that
ran or failed (`Client 0 mean (ms)`, `Client 1 mean (ms)`,
...) follows those, carrying that client's mean latency in
the second from the per-client latencies, parallel to the
per-client completion times, so a second where one client
slowed while the rest stayed fast does not read as uniform
slowness either; weighting each client's mean by its count
also reproduces the second's overall mean, and a client
that completed nothing that second reads `n/a` there, not
0.000. One column per op that ran or failed (`SET max
(ms)`, `GET max (ms)`, `INCR max (ms)`, `DEL max (ms)`)
follows those, carrying that op's max latency in the
second from the per-op latencies, so a spike second names
which op spiked instead of reading as uniform spikiness;
the largest per-op max is the second's overall max, and
an op that completed nothing that second reads `n/a`
there, not 0.000 — a max over no ops is undefined. One
column per client that ran or failed (`Client 0 max
(ms)`, `Client 1 max (ms)`, ...) follows those, carrying
that client's max latency in the second from the
per-client latencies, so a spike second names which
client spiked instead of reading as uniform spikiness
either; the largest per-client max is also the second's
overall max, and a client that completed nothing that
second reads `n/a` there, not 0.000. A `p99 (ms)`
column follows those, carrying that second's overall
nearest-rank p99 latency from the same per-second samples,
so one outlier and a broadly slow second do not read the
same from mean/max alone; a second with no ops reads
0.000 there, like the Mean and Max columns. One column
per op that ran or failed (`SET p99 (ms)`, `GET p99
(ms)`, `INCR p99 (ms)`, `DEL p99 (ms)`) follows that,
carrying that op's nearest-rank p99 latency in the
second from the per-op latencies, so which op was
broadly slow does not read as uniform slowness; an op
that completed nothing that second reads `n/a` there,
not 0.000 — a p99 over no ops is undefined. One column
per client that ran or failed (`Client 0 p99 (ms)`,
`Client 1 p99 (ms)`, ...) follows those, carrying that
client's nearest-rank p99 latency in the second from the
per-client latencies, so which client was broadly slow
does not read as uniform slowness either; a client that
completed nothing that second reads `n/a` there, not
0.000. A `p95 (ms)` column follows those, carrying
that second's overall nearest-rank p95 latency from the
same per-second samples, so the shape between the mean
and the p99 reads per second too; a second with no ops
reads 0.000 there, like the Mean, Max and p99 columns.
One column per op that ran or failed (`SET p95 (ms)`,
`GET p95 (ms)`, `INCR p95 (ms)`, `DEL p95 (ms)`) follows
that, carrying that op's nearest-rank p95 latency in the
second from the per-op latencies, so which op was
broadly slow does not read as uniform slowness at the
95th percentile either; an op that completed nothing
that second reads `n/a` there, not 0.000 — a p95 over
no ops is undefined. One column per client that ran or
failed (`Client 0 p95 (ms)`, `Client 1 p95 (ms)`, ...)
follows those, carrying that client's nearest-rank p95
latency in the second from the per-client latencies, so
which client was broadly slow does not read as uniform
slowness at the 95th percentile either; a client that
completed nothing that second reads `n/a` there, not
0.000. A `p50 (ms)` column follows those, carrying
that second's overall nearest-rank p50 latency from the
same per-second samples, so the typical op reads apart
from the tail per second too; a second with no ops
reads 0.000 there, like the Mean, Max, p99 and p95
columns. One column per op that ran or failed (`SET p50
(ms)`, `GET p50 (ms)`, `INCR p50 (ms)`, `DEL p50 (ms)`)
follows that, carrying that op's nearest-rank p50
latency in the second from the per-op latencies, so
which op's typical latency moved does not read as
uniform slowness; an op that completed nothing that
second reads `n/a` there, not 0.000 — a p50 over no ops
is undefined. One column per client that ran or failed
(`Client 0 p50 (ms)`, `Client 1 p50 (ms)`, ...) follows
those, carrying that client's nearest-rank p50 latency
in the second from the per-client latencies, so which
client's typical latency moved does not read as uniform
slowness either; a client that completed nothing that
second reads `n/a` there, not 0.000. A `min (ms)`
column follows those, carrying that second's overall
min latency from the same per-second samples, so the
fastest op reads apart from the typical op and the
tail per second too; a second with no ops reads 0.000
there, like the Mean, Max, p99, p95 and p50 columns.
One column per op that ran or failed (`SET min (ms)`,
`GET min (ms)`, `INCR min (ms)`, `DEL min (ms)`) follows
that, carrying that op's min latency in the second from
the per-op latencies, so which op's fastest latency
moved does not read as uniform speed — the smallest
per-op min is the min column; an op that completed
nothing that second reads `n/a` there, not 0.000 — a
min over no ops is undefined. One column per client that
ran or failed (`Client 0 min (ms)`, `Client 1 min (ms)`,
...) follows those, carrying that client's min latency
in the second from the per-client latencies, so which
client's fastest latency moved does not read as uniform
speed either — the smallest per-client min is the min
column; a client that completed nothing that second
reads `n/a` there, not 0.000. A `spread (ms)` column
follows those, carrying that second's overall latency
spread (max minus min) from the same per-second
samples, so a second whose floor and ceiling pulled
apart reads apart from one that merely shifted; a
second with no ops reads 0.000 there, like the Mean,
Max, p99, p95, p50 and min columns. One column per op
that ran or failed (`SET spread (ms)`, `GET spread
(ms)`, `INCR spread (ms)`, `DEL spread (ms)`) follows
that, carrying that op's latency spread in the second
from the per-op latencies, so which op's floor and
ceiling pulled apart does not read as uniform widening
— each per-op spread is that op's max minus min; an op
that completed nothing that second reads `n/a` there,
not 0.000 — a spread over no ops is undefined. One
column per client that ran or failed (`Client 0 spread
(ms)`, `Client 1 spread (ms)`, ...) follows those,
carrying that client's latency spread in the second
from the per-client latencies, so which client's floor
and ceiling pulled apart does not read as uniform
widening — each per-client spread is that client's max
minus min; a client that completed nothing that second
reads `n/a` there, not 0.000. A `stddev (ms)`
column follows those, carrying that second's overall
latency standard deviation (population standard
deviation around that second's mean) from the same
per-second samples, so a second whose samples scatter
around the mean reads apart from one with a single
outlier stretching the spread; a second with no ops
reads 0.000 there, like the Mean, Max, p99, p95, p50,
min and spread columns, and a bucket built before
stddev was kept whose max differs from its min reads
`n/a` there, not 0.000. One column per op that ran or
failed (`SET stddev (ms)`, `GET stddev (ms)`, `INCR
stddev (ms)`, `DEL stddev (ms)`) follows that, carrying
that op's latency standard deviation in the second from
the per-op latencies, so which op's samples scatter
does not read as uniform jitter — each per-op stddev is
the population standard deviation around that op's
mean; an op that completed nothing that second reads
`n/a` there, not 0.000 — a stddev over no ops is
undefined. One column per client that ran or failed
(`Client 0 stddev (ms)`, `Client 1 stddev (ms)`, ...)
follows those, carrying that client's latency standard
deviation in the second from the per-client latencies,
so which client's samples scatter does not read as
uniform jitter — each per-client stddev is the
population standard deviation around that client's
mean; a client that completed nothing that second reads
`n/a` there, not 0.000. A `p90 (ms)` column
follows those, carrying that second's overall
nearest-rank p90 latency from the same per-second
samples, so the shape between the p50 and the p95
reads per second too; a second with no ops reads 0.000
there, like the Mean, Max, p99, p95, p50, min, spread
and stddev columns, and a bucket built before p90 was
kept whose max differs from its min reads `n/a` there,
not 0.000. One column per op that ran or failed
(`SET p90 (ms)`, `GET p90 (ms)`, `INCR p90 (ms)`,
`DEL p90 (ms)`) follows that, carrying that op's
nearest-rank p90 latency in the second from the
per-op latencies, so which op's shape between its p50
and its p95 moved does not read as uniform; an op
that completed nothing that second reads `n/a` there,
not 0.000 — a p90 over no ops is undefined. One
column per client that ran or failed (`Client 0 p90
(ms)`, `Client 1 p90 (ms)`, ...) follows those,
carrying that client's nearest-rank p90 latency in
the second from the per-client latencies, so which
client's shape between its p50 and its p95 moved does
not read as uniform either; a client that completed
nothing that second reads `n/a` there, not 0.000. A
`p75 (ms)` column follows those, carrying that
second's overall nearest-rank p75 latency from the
same per-second samples, so the shape between the
p50 and the p90 reads per second too; a second with
no ops reads 0.000 there, like the Mean, Max, p99,
p95, p50, min, spread, stddev and p90 columns, and a
bucket built before p75 was kept whose max differs
from its min reads `n/a` there, not 0.000. One column
per op that ran or failed (`SET p75 (ms)`, `GET p75
(ms)`, `INCR p75 (ms)`, `DEL p75 (ms)`) follows that,
carrying that op's nearest-rank p75 latency in the
second from the per-op latencies, so which op's shape
between its p50 and its p90 moved does not read as
uniform; an op that completed nothing that second
reads `n/a` there, not 0.000 — a p75 over no ops is
undefined. One column per client that ran or failed
(`Client 0 p75 (ms)`, `Client 1 p75 (ms)`, ...)
follows those, carrying that client's nearest-rank
p75 latency in the second from the per-client
latencies, so which client's shape between its p50
and its p90 moved does not read as uniform either; a
client that completed nothing that second reads
`n/a` there, not 0.000. A `p25 (ms)` column
follows those, carrying that second's overall
nearest-rank p25 latency from the same per-second
samples, so the shape between the min and the p50
reads per second too; a second with no ops reads
0.000 there, like the Mean, Max, p99, p95, p50, min,
spread, stddev, p90 and p75 columns, and a bucket
built before p25 was kept whose max differs from its
min reads `n/a` there, not 0.000. One column per op
that ran or failed (`SET p25 (ms)`, `GET p25 (ms)`,
`INCR p25 (ms)`, `DEL p25 (ms)`) follows that,
carrying that op's nearest-rank p25 latency in the
second from the per-op latencies, so which op's shape
between its min and its p50 moved does not read as
uniform; an op that completed nothing that second
reads `n/a` there, not 0.000 — a p25 over no ops is
undefined. One column per client that ran or failed
(`Client 0 p25 (ms)`, `Client 1 p25 (ms)`, ...)
follows those, carrying that client's nearest-rank
p25 latency in the second from the per-client
latencies, so which client's shape between its min
and its p50 moved does not read as uniform either; a
client that completed nothing that second reads
`n/a` there, not 0.000. A `p10 (ms)` column
follows those, carrying that second's overall
nearest-rank p10 latency from the same per-second
samples, so the shape between the min and the p25
reads per second too; a second with no ops reads
0.000 there, like the Mean, Max, p99, p95, p50, min,
spread, stddev, p90, p75 and p25 columns, and a bucket
built before p10 was kept whose max differs from its
min reads `n/a` there, not 0.000. One column per op
that ran or failed (`SET p10 (ms)`, `GET p10 (ms)`,
`INCR p10 (ms)`, `DEL p10 (ms)`) follows that,
carrying that op's nearest-rank p10 latency in the
second from the per-op latencies, so which op's shape
between its min and its p25 moved does not read as
uniform; an op that completed nothing that second
reads `n/a` there, not 0.000 — a p10 over no ops is
undefined. One column per client that ran or failed
(`Client 0 p10 (ms)`, `Client 1 p10 (ms)`, ...)
follows those, carrying that client's nearest-rank
p10 latency in the second from the per-client
latencies, so which client's shape between its min
and its p25 moved does not read as uniform either; a
client that completed nothing that second reads
`n/a` there, not 0.000. A `p5 (ms)` column
follows those, carrying that second's overall
nearest-rank p5 latency from the same per-second
samples, so the shape between the min and the p10
reads per second too; a second with no ops reads
0.000 there, like the Mean, Max, p99, p95, p50, min,
spread, stddev, p90, p75, p25 and p10 columns, and a
bucket built before p5 was kept whose max differs
from its min reads `n/a` there, not 0.000. One column
per op that ran or failed (`SET p5 (ms)`, `GET p5
(ms)`, `INCR p5 (ms)`, `DEL p5 (ms)`) follows that,
carrying that op's nearest-rank p5 latency in the
second from the per-op latencies, so which op's shape
between its min and its p10 moved does not read as
uniform; an op that completed nothing that second
reads `n/a` there, not 0.000 — a p5 over no ops is
undefined. One column per client that ran or failed
(`Client 0 p5 (ms)`, `Client 1 p5 (ms)`, ...)
follows those, carrying that client's nearest-rank
p5 latency in the second from the per-client
latencies, so which client's shape between its min
and its p10 moved does not read as uniform either; a
client that completed nothing that second reads
`n/a` there, not 0.000. A `p1 (ms)` column
follows those, carrying that second's overall
nearest-rank p1 latency from the same per-second
samples, so the shape between the min and the p5
reads per second too; a second with no ops reads
0.000 there, like the Mean, Max, p99, p95, p50, min,
spread, stddev, p90, p75, p25, p10 and p5 columns, and a
bucket built before p1 was kept whose max differs
from its min reads `n/a` there, not 0.000. One column
per op that ran or failed (`SET p1 (ms)`, `GET p1
(ms)`, `INCR p1 (ms)`, `DEL p1 (ms)`) follows that,
carrying that op's nearest-rank p1 latency in the
second from the per-op latencies, so which op's shape
between its min and its p5 moved does not read as
uniform; an op that completed nothing that second
reads `n/a` there, not 0.000 — a p1 over no ops is
undefined. One column per client that ran or failed
(`Client 0 p1 (ms)` and so on) follows those,
carrying that client's nearest-rank p1 latency in
the second from the per-client latencies, so which
client's shape between its min and its p5 moved does
not read as uniform either; a client that completed
nothing that second reads `n/a` there, not 0.000. A
`p99.9 (ms)` column follows those, carrying that
second's overall nearest-rank p99.9 latency from the
same per-second samples, so the shape between the
p99 and the max reads per second too; a second with
no ops reads 0.000 there, like the Mean, Max, p99,
p95, p50, min, spread, stddev, p90, p75, p25, p10,
p5 and p1 columns, and a bucket built before p99.9
was kept whose max differs from its min reads `n/a`
there, not 0.000. One column per op that ran or
failed (`SET p99.9 (ms)`, `GET p99.9 (ms)`, `INCR
p99.9 (ms)`, `DEL p99.9 (ms)`) follows that, carrying
that op's nearest-rank p99.9 latency in the second
from the per-op latencies, so which op's shape
between its p99 and its max moved does not read as
uniform; an op that completed nothing that second
reads `n/a` there, not 0.000 — a p99.9 over no ops is
undefined. One column per client that ran or failed
(`Client 0 p99.9 (ms)`, `Client 1 p99.9 (ms)`, ...)
follows those, carrying that client's nearest-rank
p99.9 latency in the second from the per-client
latencies, so which client's shape between its p99
and its max moved does not read as uniform either; a
client that completed nothing that second reads `n/a`
there, not 0.000. A `p99.99 (ms)` column follows
those, carrying that second's overall nearest-rank
p99.99 latency from the same per-second samples, so
the shape between the p99.9 and the max reads per
second too; a second with no ops reads 0.000 there,
like the Mean, Max, p99, p95, p50, min, spread,
stddev, p90, p75, p25, p10, p5, p1 and p99.9
columns, and a bucket built before p99.99 was kept
whose max differs from its min reads `n/a` there, not
0.000. One column per op that ran or failed (`SET
p99.99 (ms)`, `GET p99.99 (ms)`, `INCR p99.99 (ms)`,
`DEL p99.99 (ms)`) follows that, carrying that op's
nearest-rank p99.99 latency in the second from the
per-op latencies, so which op's shape between its
p99.9 and its max moved does not read as uniform; an
op that completed nothing that second reads `n/a`
there, not 0.000 — a p99.99 over no ops is undefined.
One column per client that ran or failed
(`Client 0 p99.99 (ms)`, `Client 1 p99.99 (ms)`, ...)
follows those, carrying that client's nearest-rank
p99.99 latency in the second from the per-client
latencies, so which client's shape between its p99.9
and its max moved does not read as uniform either; a
client that completed nothing that second reads `n/a`
there, not 0.000. A `p99.999 (ms)` column follows
those, carrying that second's overall nearest-rank
p99.999 latency from the same per-second samples, so
the shape between the p99.99 and the max reads per
second too; a second with no ops reads 0.000 there,
like the Mean, Max, p99, p95, p50, min, spread,
stddev, p90, p75, p25, p10, p5, p1, p99.9 and p99.99
columns, and a bucket built before p99.999 was kept
whose max differs from its min reads `n/a` there, not
0.000. One column per op that ran or failed (`SET
p99.999 (ms)`, `GET p99.999 (ms)`, `INCR p99.999 (ms)`,
`DEL p99.999 (ms)`) follows that, carrying that op's
nearest-rank p99.999 latency in the second from the
per-op latencies, so which op's shape between its
p99.99 and its max moved does not read as uniform; an
op that completed nothing that second reads `n/a`
there, not 0.000 — a p99.999 over no ops is undefined.
One column per client that ran or failed
(`Client 0 p99.999 (ms)`, `Client 1 p99.999 (ms)`, ...)
follows those, carrying that client's nearest-rank
p99.999 latency in the second from the per-client
latencies, so which client's shape between its p99.99
and its max moved does not read as uniform either; a
client that completed nothing that second reads `n/a`
there, not 0.000. An `IQR (ms)` column follows those,
carrying that second's overall interquartile range
(p75 minus p25) from the same per-second samples, so
the middle half's width reads per second apart from
the full spread; a second with no ops reads 0.000
there, like the Mean, Max, p99, p95, p50, min,
spread, stddev, p90, p75, p25, p10, p5, p1, p99.9,
p99.99 and p99.999 columns, and a bucket built before
p75/p25 were kept whose max differs from its min
reads `n/a` there, not 0.000. One column per op that
ran or failed (`SET IQR (ms)`, `GET IQR (ms)`,
`INCR IQR (ms)`, `DEL IQR (ms)`) follows that,
carrying that op's interquartile range (its p75
minus its p25) in the second from the per-op
latencies, so which op's middle half widened does
not read as uniform; an op that completed nothing
that second reads `n/a` there, not 0.000 — an IQR
over no ops is undefined. One column per client that
ran or failed (`Client 0 IQR (ms)` and so on) follows
those, carrying that client's interquartile range
(its p75 minus its p25) in the second from the
per-client latencies, so which client's middle half
widened does not read as uniform either; a client
that completed nothing that second reads `n/a` there,
not 0.000 — an IQR over no ops is undefined. A
`MAD (ms)` column follows those, carrying that
second's overall median absolute deviation (the
median of |latency - p50|) from the same per-second
samples, so a robust spread around the typical op
reads per second apart from the stddev; a second with
no ops reads 0.000 there, like the Mean, Max, p99,
p95, p50, min, spread, stddev, p90, p75, p25, p10,
p5, p1, p99.9, p99.99, p99.999 and IQR columns, and
a bucket built before mad was kept whose max differs
from its min reads `n/a` there, not 0.000. One column
per op that ran or failed (`SET MAD (ms)`,
`GET MAD (ms)`, `INCR MAD (ms)`, `DEL MAD (ms)`)
follows that, carrying that op's median absolute
deviation (the median of |latency - its p50|) in the
second from the per-op latencies, so which op's
robust spread widened does not read as uniform; an op
that completed nothing that second reads `n/a` there,
not 0.000 — a MAD over no ops is undefined. One column
per client that ran or failed (`Client 0 MAD (ms)` and
so on) follows those, carrying that client's median
absolute deviation (the median of |latency - its p50|)
in the second from the per-client latencies, so which
client's robust spread widened does not read as
uniform either; a client that completed nothing that
second reads `n/a` there, not 0.000 — a MAD over no
ops is undefined. A `geomean (ms)` column follows
those, carrying that second's overall geometric mean
latency (exp of the mean of log latencies) from the
same per-second samples, so a multiplicative centre
reads per second apart from the arithmetic mean; a
second with no ops reads 0.000 there, like the Mean,
Max, p99, p95, p50, min, spread, stddev, p90, p75,
p25, p10, p5, p1, p99.9, p99.99, p99.999, IQR and
MAD columns, and a bucket built before geomean was
kept whose max differs from its min reads `n/a`
there, not 0.000. One column per op that ran or
failed (`SET geomean (ms)` and so on) follows that,
carrying that op's geometric mean latency (exp of
the mean of its log latencies) in the second from
the per-op latencies, so which op's multiplicative
centre moved does not read as uniform; an op that
completed nothing that second reads `n/a` there, not
0.000 — a geomean over no ops is undefined. One column
per client that ran or failed (`Client 0 geomean (ms)`
and so on) follows those, carrying that client's
geometric mean latency (exp of the mean of its log
latencies) in the second from the per-client
latencies, so which client's multiplicative centre
moved does not read as uniform either; a client that
completed nothing that second reads `n/a` there, not
0.000 — a geomean over no ops is undefined. A
`harmonic (ms)` column follows those, carrying that
second's overall harmonic mean latency (the
reciprocal of the mean of the reciprocal latencies)
from the same per-second samples, so a centre
weighted toward the fastest ops reads per second
apart from the arithmetic and geometric means; a
second with no ops (or with a zero sample) reads
0.000 there, like the Mean, Max, p99, p95, p50, min,
spread, stddev, p90, p75, p25, p10, p5, p1, p99.9,
p99.99, p99.999, IQR, MAD and geomean columns, and a
bucket built before harmonic was kept whose max
differs from its min reads `n/a` there, not 0.000.
One column per op that ran or failed
(`SET harmonic (ms)` and so on) follows that,
carrying that op's harmonic mean latency (the
reciprocal of the mean of its reciprocal latencies)
in the second from the per-op latencies, so which
op's fastest-weighted centre moved does not read as
uniform; an op that completed nothing that second
reads `n/a` there, not 0.000 — a harmonic mean over
no ops is undefined. One column per client that ran
or failed (`Client 0 harmonic (ms)` and so on)
follows those, carrying that client's harmonic mean
latency (the reciprocal of the mean of its
reciprocal latencies) in the second from the
per-client latencies, so which client's
fastest-weighted centre moved does not read as
uniform either; a client that completed nothing that
second reads `n/a` there, not 0.000 — a harmonic
mean over no ops is undefined. An `rms (ms)` column
follows those, carrying that second's overall root
mean square latency (the square root of the mean of
the squared latencies) from the same per-second
samples, so a centre weighted toward the slowest
ops reads per second apart from the arithmetic,
geometric and harmonic means; a second with no ops
reads 0.000 there, like the Mean, Max, p99, p95,
p50, min, spread, stddev, p90, p75, p25, p10, p5,
p1, p99.9, p99.99, p99.999, IQR, MAD, geomean and
harmonic columns, and a bucket built before rms
was kept whose max differs from its min reads
`n/a` there, not 0.000. One column per op that ran
or failed (`SET rms (ms)` and so on) follows that,
carrying that op's root mean square latency (the
square root of the mean of its squared latencies)
in the second from the per-op latencies, so which
op's slowest-weighted centre moved does not read as
uniform; an op that completed nothing that second
reads `n/a` there, not 0.000 — a root mean square
over no ops is undefined. One column per client
that ran or failed (`Client 0 rms (ms)` and so on)
follows those, carrying that client's root mean
square latency (the square root of the mean of its
squared latencies) in the second from the
per-client latencies, so which client's
slowest-weighted centre moved does not read as
uniform; a client that completed nothing that
second reads `n/a` there, not 0.000. A
`trimean (ms)` column follows those, carrying that
second's overall trimean latency
((p25 + 2*p50 + p75) / 4 over the nearest-rank
quartiles) from the same per-second samples, so a
robust centre between the median and the quartiles
reads per second apart from the arithmetic mean,
which a single outlier inflates; a second with no
ops reads 0.000 there, like the Mean, Max, p99,
p95, p50, min, spread, stddev, p90, p75, p25, p10,
p5, p1, p99.9, p99.99, p99.999, IQR, MAD, geomean,
harmonic and rms columns, and a bucket built
before trimean was kept whose quartiles cannot be
derived reads `n/a` there, not 0.000. One column per
op that ran or failed (`SET trimean (ms)` and so on)
follows that, carrying that op's trimean latency
((p25 + 2*p50 + p75) / 4 over its nearest-rank
quartiles) in the second from the per-op latencies,
so which op's robust centre moved does not read as
uniform; an op that completed nothing that second
reads `n/a` there, not 0.000 — a trimean over no ops
is undefined. One column per client that ran or
failed (`Client 0 trimean (ms)` and so on) follows
those, carrying that client's trimean latency
((p25 + 2*p50 + p75) / 4 over its nearest-rank
quartiles) in the second from the per-client
latencies, so which client's robust centre moved
does not read as uniform; a client that completed
nothing that second reads `n/a` there, not 0.000. A
`midhinge (ms)` column follows those, carrying that
second's overall midhinge latency
((p25 + p75) / 2 over the nearest-rank quartiles)
from the same per-second samples, so a robust
centre between the quartiles reads per second apart
from the trimean and the arithmetic mean; a second
with no ops reads 0.000 there, like the Mean, Max,
p99, p95, p50, min, spread, stddev, p90, p75, p25,
p10, p5, p1, p99.9, p99.99, p99.999, IQR, MAD,
geomean, harmonic, rms and trimean columns, and a
bucket built before midhinge was kept whose
quartiles cannot be derived reads `n/a` there, not
0.000. One column per op that ran or failed
(`SET midhinge (ms)` and so on) follows that,
carrying that op's midhinge latency
((p25 + p75) / 2 over its nearest-rank quartiles)
in the second from the per-op latencies, so which
op's robust centre moved does not read as uniform;
an op that completed nothing that second reads
`n/a` there, not 0.000 — a midhinge over no ops is
undefined. One column per client that ran or failed
(`Client 0 midhinge (ms)` and so on) follows those,
carrying that client's midhinge latency
((p25 + p75) / 2 over its nearest-rank quartiles)
in the second from the per-client latencies, so
which client's robust centre moved does not read as
uniform; a client that completed nothing that
second reads `n/a` there, not 0.000 — a midhinge
over no ops is undefined. A `midrange (ms)` column
follows those, carrying that second's overall
midrange latency ((min + max) / 2 over that
second's samples), so the centre of that second's
extremes reads per second apart from the midhinge
and the arithmetic mean; a second with no ops reads
0.000 there, like the Mean, Max, p99, p95, p50, min,
spread, stddev, p90, p75, p25, p10, p5, p1, p99.9,
p99.99, p99.999, IQR, MAD, geomean, harmonic, rms,
trimean and midhinge columns, and a bucket built
before midrange was kept whose min/max cannot be
derived reads `n/a` there, not 0.000. One column per
op that ran or failed (`SET midrange (ms)` and so
on) follows that, carrying that op's midrange
latency ((min + max) / 2 over its samples) in the
second from the per-op latencies, so which op's
extremes centred where does not read as uniform; an
op that completed nothing that second reads `n/a`
there, not 0.000 — a midrange over no ops is
undefined. One column per client that ran or failed
(`Client 0 midrange (ms)` and so on) follows those,
carrying that client's midrange latency
((min + max) / 2 over its samples) in the second
from the per-client latencies, so which client's
extremes centred where does not read as uniform; a
client that completed nothing that second reads
`n/a` there, not 0.000 — a midrange over no ops is
undefined.
A second with 0 ops marks a stall
— the workload made no progress in that second. Errors landing
after the last successful op (or in a run where nothing succeeded)
still get their rows, so the columns sum to the run's error total;
a recorded run with no failures reads 0 in every second, while a
result built before error times were kept reads `n/a`, not a
fabricated 0 — and one that kept some of those times but not
others keeps the splits it kept with `n/a` in the rest, the
per-client and per-op ops columns included (a recorded
client or op that completed nothing — every attempt failed,
or an error-only second past the last successful op —
reads a real 0 there, and `n/a` in its mean, max,
p99, p95, p50, min, spread, stddev, p90, p75, p25,
p10, p5, p1, p99.9, p99.99, p99.999, IQR, MAD,
geomean, harmonic, rms, trimean, midhinge and
midrange columns; a
result whose per-op or per-client latencies do not
line up with its per-op or per-client times reads
`n/a` in that mean, max, p99, p95, p50, min, spread,
stddev, p90, p75, p25, p10, p5, p1, p99.9, p99.99,
p99.999, IQR, MAD, geomean, harmonic, rms,
trimean, midhinge and midrange split too, while
its counts still show).
The JSON report carries the same series per result under
`time_series`, each bucket carrying its count under `errors`, its
per-op split under `errors_by_op`, its per-client error split
under `errors_by_client`, its per-client op split under
`ops_by_client` (client indices as strings), its per-op
op split under `ops_by_op`, its per-op mean latencies
under `mean_ms_by_op`, its per-client mean latencies
under `mean_ms_by_client` (client indices as strings),
its per-op max latencies under `max_ms_by_op`, its
per-client max latencies under `max_ms_by_client` (client
indices as strings; null where the table reads `n/a`,
including an op or client that completed nothing that
second), its overall per-second p99 latency under
`p99_ms` (nearest-rank, 0.0 in a second with no ops, like
the mean and max), its per-op p99 latencies under
`p99_ms_by_op` (nearest-rank; null where the table reads
`n/a`) and its per-client p99 latencies under
`p99_ms_by_client` (client indices as strings,
nearest-rank; null where the table reads `n/a`) and its
overall per-second p95 latency under `p95_ms`
(nearest-rank, 0.0 in a second with no ops, like the
mean, max and p99), its per-op p95 latencies under
`p95_ms_by_op` (nearest-rank; null where the table reads
`n/a`) and its per-client p95 latencies under
`p95_ms_by_client` (client indices as strings,
nearest-rank; null where the table reads `n/a`) and its
overall per-second p50 latency under `p50_ms`
(nearest-rank, 0.0 in a second with no ops, like the
mean, max, p99 and p95) and its per-op p50 latencies
under `p50_ms_by_op` (nearest-rank; null where the
table reads `n/a`) and its per-client p50 latencies
under `p50_ms_by_client` (client indices as strings,
nearest-rank; null where the table reads `n/a`) and its
overall per-second min latency under `min_ms` (that
second's fastest op, 0.0 in a second with no ops, like
the mean, max, p99, p95 and p50) and its per-op min
latencies under `min_ms_by_op` (null where the table
reads `n/a`; the smallest per-op min is the overall
min) and its per-client min latencies under
`min_ms_by_client` (client indices as strings, null
where the table reads `n/a`; the smallest per-client
min is likewise the overall min) and its overall
per-second latency spread under `spread_ms` (that
second's max minus min, 0.0 in a second with no ops,
like the mean, max, p99, p95, p50 and min) and its
per-op latency spreads under `spread_ms_by_op` (null
where the table reads `n/a`; each is that op's max
minus min) and its per-client latency spreads under
`spread_ms_by_client` (client indices as strings, null
where the table reads `n/a`; each is that client's max
minus min) and its overall per-second latency standard
deviation under `stddev_ms` (population standard
deviation around that second's mean, 0.0 in a second
with no ops, like the mean, max, p99, p95, p50, min
and spread; null for a bucket built before stddev was
kept whose max differs from its min, where it cannot
be derived from the other fields) and its per-op
latency standard deviations under `stddev_ms_by_op`
(null where the table reads `n/a`; each is the
population standard deviation around that op's mean)
and its per-client latency standard deviations under
`stddev_ms_by_client` (client indices as strings, null
where the table reads `n/a`; each is the population
standard deviation around that client's mean) and its
overall per-second p90 latency under `p90_ms`
(nearest-rank, 0.0 in a second with no ops, like the
mean, max, p99, p95, p50, min, spread and stddev; null
for a bucket built before p90 was kept whose max
differs from its min, where it cannot be derived from
the other fields) and its per-op p90 latencies under
`p90_ms_by_op` (nearest-rank; null where the table
reads `n/a`) and its per-client p90 latencies under
`p90_ms_by_client` (client indices as strings,
nearest-rank; null where the table reads `n/a`) and
its overall per-second p75 latency under `p75_ms`
(nearest-rank, 0.0 in a second with no ops, like the
mean, max, p99, p95, p50, min, spread, stddev and
p90; null for a bucket built before p75 was kept
whose max differs from its min, where it cannot be
derived from the other fields) and its per-op p75
latencies under `p75_ms_by_op` (nearest-rank; null
where the table reads `n/a`) and its per-client p75
latencies under `p75_ms_by_client` (client indices
as strings, nearest-rank; null where the table
reads `n/a`) and its overall per-second p25 latency
under `p25_ms` (nearest-rank, 0.0 in a second with
no ops, like the mean, max, p99, p95, p50, min,
spread, stddev, p90 and p75; null for a bucket built
before p25 was kept whose max differs from its min,
where it cannot be derived from the other fields)
and its per-op p25 latencies under `p25_ms_by_op`
(nearest-rank; null where the table reads `n/a`) and
its per-client p25 latencies under `p25_ms_by_client`
(client indices as strings, nearest-rank; null where
the table reads `n/a`) and its overall per-second p10
latency under `p10_ms` (nearest-rank, 0.0 in a second
with no ops, like the mean, max, p99, p95, p50, min,
spread, stddev, p90, p75 and p25; null for a bucket
built before p10 was kept whose max differs from its
min, where it cannot be derived from the other
fields) and its per-op p10 latencies under
`p10_ms_by_op` (nearest-rank; null where the table
reads `n/a`) and its per-client p10 latencies under
`p10_ms_by_client` (client indices as strings,
nearest-rank; null where the table reads `n/a`) and
its overall per-second p5 latency under `p5_ms`
(nearest-rank, 0.0 in a second with no ops, like the
mean, max, p99, p95, p50, min, spread, stddev, p90,
p75, p25 and p10; null for a bucket built before p5
was kept whose max differs from its min, where it
cannot be derived from the other fields) and its
per-op p5 latencies under `p5_ms_by_op`
(nearest-rank; null where the table reads `n/a`) and
its per-client p5 latencies under `p5_ms_by_client`
(client indices as strings, nearest-rank; null where
the table reads `n/a`) and its overall per-second p1
latency under `p1_ms` (nearest-rank, 0.0 in a second
with no ops, like the mean, max, p99, p95, p50, min,
spread, stddev, p90, p75, p25, p10 and p5; null for a bucket built before p1
was kept whose max differs from its min, where it
cannot be derived from the other fields) and its
per-op p1 latencies under `p1_ms_by_op`
(nearest-rank; null where the table reads `n/a`) and
its per-client p1 latencies under `p1_ms_by_client`
(client indices as strings, nearest-rank; null
where the table reads `n/a`) and its overall
per-second p99.9 latency under `p99_9_ms`
(nearest-rank, 0.0 in a second with no ops, like the
mean, max, p99, p95, p50, min, spread, stddev, p90,
p75, p25, p10, p5 and p1; null for a bucket built
before p99.9 was kept whose max differs from its
min, where it cannot be derived from the other
fields) and its per-op p99.9 latencies under
`p99_9_ms_by_op` (nearest-rank; null where the table
reads `n/a`) and its per-client p99.9 latencies under
`p99_9_ms_by_client` (client indices as strings,
nearest-rank; null where the table reads `n/a`) and
its overall per-second p99.99 latency under
`p99_99_ms` (nearest-rank, 0.0 in a second with no
ops, like the mean, max, p99, p95, p50, min, spread,
stddev, p90, p75, p25, p10, p5, p1 and p99.9; null
for a bucket built before p99.99 was kept whose max
differs from its min, where it cannot be derived
from the other fields) and its per-op p99.99
latencies under `p99_99_ms_by_op` (nearest-rank; null
where the table reads `n/a`) and its per-client
p99.99 latencies under `p99_99_ms_by_client` (client
indices as strings, nearest-rank; null where the
table reads `n/a`) and its overall per-second p99.999
latency under `p99_999_ms` (nearest-rank, 0.0 in a
second with no ops, like the mean, max, p99, p95,
p50, min, spread, stddev, p90, p75, p25, p10, p5, p1,
p99.9 and p99.99; null for a bucket built before
p99.999 was kept whose max differs from its min, where
it cannot be derived from the other fields) and its
per-op p99.999 latencies under `p99_999_ms_by_op`
(nearest-rank; null where the table reads `n/a`) and
its per-client p99.999 latencies under
`p99_999_ms_by_client` (client indices as strings,
nearest-rank; null where the table reads `n/a`) and
its overall per-second interquartile range under
`iqr_ms` (p75 minus p25, 0.0 in a second with no
ops, like the mean, max, p99, p95, p50, min, spread,
stddev, p90, p75, p25, p10, p5, p1, p99.9, p99.99
and p99.999; null for a bucket built before p75/p25
were kept whose max differs from its min, where it
cannot be derived from the other fields) and its
per-op interquartile ranges under `iqr_ms_by_op`
(that op's p75 minus its p25; null where the table
reads `n/a`) and its per-client interquartile ranges
under `iqr_ms_by_client` (client indices as strings,
that client's p75 minus its p25; null where the table
reads `n/a`) and its overall per-second median
absolute deviation under `mad_ms` (the median of
|latency - p50|, 0.0 in a second with no ops, like
the mean, max, p99, p95, p50, min, spread, stddev,
p90, p75, p25, p10, p5, p1, p99.9, p99.99, p99.999
and iqr; null for a bucket built before mad was kept
whose max differs from its min, where it cannot be
derived from the other fields) and its per-op median
absolute deviations under `mad_ms_by_op` (that op's
median of |latency - its p50|; null where the table
reads `n/a`) and its per-client median absolute
deviations under `mad_ms_by_client` (client indices
as strings, that client's median of
|latency - its p50|; null where the table reads
`n/a`) and its overall per-second geometric mean
latency under `geomean_ms` (exp of the mean of log
latencies, 0.0 in a second with no ops, like the
mean, max, p99, p95, p50, min, spread, stddev, p90,
p75, p25, p10, p5, p1, p99.9, p99.99, p99.999, iqr
and mad; null for a bucket built before geomean was
kept whose max differs from its min, where it cannot
be derived from the other fields) and its per-op
geometric mean latencies under `geomean_ms_by_op`
(that op's exp of the mean of its log latencies;
null where the table reads `n/a`) and its per-client
geometric mean latencies under `geomean_ms_by_client`
(client indices as strings, that client's exp of the
mean of its log latencies; null where the table reads
`n/a`) and its overall per-second harmonic mean
latency under `harmonic_ms` (the reciprocal of the
mean of the reciprocal latencies, 0.0 in a second
with no ops or with a zero sample, like the mean,
max, p99, p95, p50, min, spread, stddev, p90, p75,
p25, p10, p5, p1, p99.9, p99.99, p99.999, iqr, mad
and geomean; null for a bucket built before harmonic
was kept whose max differs from its min, where it
cannot be derived from the other fields) and its
per-op harmonic mean latencies under
`harmonic_ms_by_op` (that op's reciprocal of the
mean of its reciprocal latencies; null where the
table reads `n/a`) and its per-client harmonic mean
latencies under `harmonic_ms_by_client` (client
indices as strings, that client's reciprocal of the
mean of its reciprocal latencies; null where the
table reads `n/a`) and its overall per-second root
mean square latency under `rms_ms` (the square
root of the mean of the squared latencies, 0.0 in
a second with no ops, like the mean, max, p99,
p95, p50, min, spread, stddev, p90, p75, p25, p10,
p5, p1, p99.9, p99.99, p99.999, iqr, mad, geomean
and harmonic; null for a bucket built before rms
was kept whose max differs from its min, where it
cannot be derived from the other fields) and its
per-op root mean square latencies under
`rms_ms_by_op` (that op's square root of the mean
of its squared latencies; null where the table
reads `n/a`) and its per-client root mean square
latencies under `rms_ms_by_client` (client indices
as strings, that client's square root of the mean
of its squared latencies; null where the table
reads `n/a`) and its overall per-second trimean
latency under `trimean_ms` ((p25 + 2*p50 + p75) / 4
over the nearest-rank quartiles, 0.0 in a second
with no ops, like the mean, max, p99, p95, p50,
min, spread, stddev, p90, p75, p25, p10, p5, p1,
p99.9, p99.99, p99.999, iqr, mad, geomean, harmonic
and rms; null for a bucket built before trimean was
kept whose quartiles cannot be derived) and its
per-op trimean latencies under `trimean_ms_by_op`
(that op's (p25 + 2*p50 + p75) / 4 over its
nearest-rank quartiles; null where the table reads
`n/a`) and its per-client trimean latencies under
`trimean_ms_by_client` (client indices as strings,
that client's (p25 + 2*p50 + p75) / 4 over its
nearest-rank quartiles; null where the table reads
`n/a`) and its overall per-second midhinge latency
under `midhinge_ms` ((p25 + p75) / 2 over the
nearest-rank quartiles, 0.0 in a second with no
ops, like the mean, max, p99, p95, p50, min,
spread, stddev, p90, p75, p25, p10, p5, p1, p99.9,
p99.99, p99.999, iqr, mad, geomean, harmonic, rms
and trimean; null for a bucket built before
midhinge was kept whose quartiles cannot be
derived), its per-op midhinge latencies under
`midhinge_ms_by_op` (that op's (p25 + p75) / 2 over
its nearest-rank quartiles; null where the table
reads `n/a`) and its per-client midhinge latencies
under `midhinge_ms_by_client` (client indices as
strings, that client's (p25 + p75) / 2 over its
nearest-rank quartiles; null where the table reads
`n/a`) and its overall per-second midrange latency
under `midrange_ms` ((min + max) / 2 over that
second's samples, 0.0 in a second with no ops, like
the mean, max, p99, p95, p50, min, spread, stddev,
p90, p75, p25, p10, p5, p1, p99.9, p99.99, p99.999,
iqr, mad, geomean, harmonic, rms, trimean and
midhinge; null for a bucket built before midrange
was kept whose min/max cannot be derived) and its
per-op midrange latencies under `midrange_ms_by_op`
(that op's (min + max) / 2 over its samples; null
where the table reads `n/a`) and its per-client
midrange latencies under `midrange_ms_by_client`
(client indices as strings, that client's
(min + max) / 2 over its samples; null where the
table reads `n/a`).

With `--csv PATH` the same per-second series is also written as a
plain CSV, one row per backend per second: `backend,second,ops,
ops_per_sec,mean_ms,max_ms`, plus a `p99_ms` column,
per-op and per-client p99 columns after it, a `p95_ms`
column, per-op and per-client p95 columns after it, a
`p50_ms` column, per-op and per-client p50 columns
after it, a `min_ms` column after those, per-op
min columns after that, per-client min columns
after those, a `spread_ms` column after those,
per-op spread columns after that, per-client
spread columns after those, a `stddev_ms` column
after those, per-op stddev columns after that,
per-client stddev columns after those, a `p90_ms`
column after those, per-op p90 columns after that,
per-client p90 columns after those, a `p75_ms`
column after those, per-op p75 columns after that,
per-client p75 columns after those, a `p25_ms`
column after those, per-op p25 columns after that,
per-client p25 columns after those, a `p10_ms`
column after those, per-op p10 columns after that,
per-client p10 columns after those, a `p5_ms`
column after those, per-op p5 columns after that,
per-client p5 columns after those, a `p1_ms`
column after those, per-op p1 columns after that,
per-client p1 columns after those, and a `p99_9_ms`
column after those, per-op p99.9 columns after that,
per-client p99.9 columns after those, and a
`p99_99_ms` column after those, per-op p99.99 columns
after that, per-client p99.99 columns after those,
and a `p99_999_ms` column after those, per-op p99.999
columns after that, per-client p99.999 columns after
those, and an `iqr_ms` column after those, per-op
IQR columns after that, per-client IQR columns after
those, and a `mad_ms` column after those, per-op
MAD columns after that, per-client MAD columns after
those, a `geomean_ms` column after those, per-op
geomean columns after that, per-client geomean
columns after those, and a `harmonic_ms` column
after those, per-op harmonic columns after that,
per-client harmonic columns after those, and an
`rms_ms` column after those, per-op rms columns
after that, per-client rms columns after those, and
a `trimean_ms` column after those, per-op trimean
columns after that, per-client trimean columns
after those, and a `midhinge_ms` column after those,
per-op midhinge columns after that, per-client
midhinge columns after those, and a `midrange_ms`
column after those, per-op midrange columns after
that, per-client midrange columns after those
(see below)
and one
column per operation type
that ran or failed in any result
(`set_ops,get_ops,incr_ops,del_ops`) carrying that op's
successful ops in the same second, so per-op throughput over
time plots directly too — the same split the JSON buckets carry
under `ops_by_op` and the Markdown table's per-op ops columns
show; the per-op counts sum to `ops`, a recorded op that
completed nothing (every attempt failed) reads a real 0, and a
result built before completion times were kept by op reads
`n/a` there. The `errors` column carries how many ops
failed in that second — the runner records each failed op's
completion time alongside the successful ops' — so a stall second
that was also a failure second does not read as pure slowness in a
plot; a recorded run with no failures reads 0 in every second,
while a result built before error times were kept reads `n/a`,
not a fabricated 0, and errors landing after the last successful
op (or in a run where nothing succeeded) still get their rows.
After `errors`, one column per op that ran or failed in any result
(`set_errors,get_errors,incr_errors,del_errors`) carries that op's
failed ops in the same second, next to its `*_ops` count, so which
op failed in a second plots too; the per-op counts sum to
`errors`, a recorded op that failed nothing reads 0, and a result
built before error times were kept by op reads `n/a` there.
After the per-op error columns, one column per client that ran or
failed in any result (`client_0_errors`, `client_1_errors`, ...)
carries that client's failed ops in the same second, so which
client failed in a second plots too; the per-client counts sum to
`errors`, a recorded client that failed nothing reads 0, and a
result built before error times were kept by client reads `n/a`
there. After the per-client error columns, one column per such
client (`client_0_ops`, `client_1_ops`, ...) carries that
client's successful ops in the same second, so which client
carried a second — and which stalled — plots too; the
per-client counts sum to `ops`, a recorded client that
completed nothing reads 0, and a result built before completion
times were kept by client reads `n/a` there.
After those, one column per op that ran or failed in any
result (`set_mean_ms`, `get_mean_ms`, `incr_mean_ms`,
`del_mean_ms`) carries that op's mean latency in the same
second — the same split the JSON buckets carry under
`mean_ms_by_op` and the Markdown table's per-op mean columns
show — so which op slowed plots too; weighting each op's
mean by its `*_ops` count reproduces `mean_ms`, an op that
completed nothing that second reads `n/a` (not 0.000), and a
result built before per-op completion times were kept, or
whose per-op latencies do not line up with them, reads `n/a`
there. After those, one column per client that ran or
failed in any result (`client_0_mean_ms`,
`client_1_mean_ms`, ...) carries that client's mean
latency in the same second — the same split the JSON
buckets carry under `mean_ms_by_client` and the Markdown
table's per-client mean columns show — so which client
slowed plots too; weighting each client's mean by its
`client_*_ops` count reproduces `mean_ms`, a client that
completed nothing that second reads `n/a` (not 0.000), and
a result built before per-client completion times were
kept, or whose per-client latencies do not line up with
them, reads `n/a` there. After those, one column per op
that ran or failed in any result (`set_max_ms`,
`get_max_ms`, `incr_max_ms`, `del_max_ms`) carries that
op's max latency in the same second — the same split the
JSON buckets carry under `max_ms_by_op` and the Markdown
table's per-op max columns show — so which op spiked
plots too; the largest per-op max reproduces `max_ms`,
an op that completed nothing that second reads `n/a`
(not 0.000), and a result built before per-op completion
times were kept, or whose per-op latencies do not line
up with them, reads `n/a` there. After those, one column
per client that ran or failed in any result
(`client_0_max_ms`, `client_1_max_ms`, ...) carries that
client's max latency in the same second — the same split
the JSON buckets carry under `max_ms_by_client` and the
Markdown table's per-client max columns show — so which
client spiked plots too; the largest per-client max
reproduces `max_ms`, a client that completed nothing
that second reads `n/a` (not 0.000), and a result built
before per-client completion times were kept, or whose
per-client latencies do not line up with them, reads
`n/a` there. After those, a `p99_ms` column carries
that second's overall nearest-rank p99 latency — the same
value the JSON buckets carry under `p99_ms` and the
Markdown table's p99 column shows — so one outlier and a
broadly slow second plot differently; a second with no ops
reads 0.000 there, like `mean_ms`/`max_ms`, and the column
is appended after the max columns so existing positions
do not move. After that, one column per op that ran or
failed in any result (`set_p99_ms`, `get_p99_ms`,
`incr_p99_ms`, `del_p99_ms`) carries that op's
nearest-rank p99 latency in the same second — the same
split the JSON buckets carry under `p99_ms_by_op` and
the Markdown table's per-op p99 columns show — so which
op was broadly slow plots too; an op that completed
nothing that second reads `n/a` (not 0.000), and a
result built before per-op completion times were kept,
or whose per-op latencies do not line up with them,
reads `n/a` there. After those, one column per client
that ran or failed in any result (`client_0_p99_ms`,
`client_1_p99_ms`, ...) carries that client's
nearest-rank p99 latency in the same second — the same
split the JSON buckets carry under `p99_ms_by_client`
and the Markdown table's per-client p99 columns show —
so which client was broadly slow plots too; a client
that completed nothing that second reads `n/a` (not
0.000), and a result built before per-client completion
times were kept, or whose per-client latencies do not
line up with them, reads `n/a` there. After those, a `p95_ms` column carries
that second's overall nearest-rank p95 latency — the same
value the JSON buckets carry under `p95_ms` and the
Markdown table's p95 column shows — so the shape between
the mean and the p99 plots per second too; a second with
no ops reads 0.000 there, like `mean_ms`/`max_ms`/`p99_ms`,
and the column is appended after the per-client p99
columns so existing positions do not move. After that,
one column per op that ran or failed in any result
(`set_p95_ms`, `get_p95_ms`, `incr_p95_ms`, `del_p95_ms`)
carries that op's nearest-rank p95 latency in the same
second — the same split the JSON buckets carry under
`p95_ms_by_op` and the Markdown table's per-op p95
columns show — so which op was broadly slow plots at
the 95th percentile too; an op that completed nothing
that second reads `n/a` (not 0.000), and a result built
before per-op completion times were kept, or whose
per-op latencies do not line up with them, reads `n/a`
there. After those, one column per client that ran or
failed in any result (`client_0_p95_ms`,
`client_1_p95_ms`, ...) carries that client's
nearest-rank p95 latency in the same second — the same
split the JSON buckets carry under `p95_ms_by_client`
and the Markdown table's per-client p95 columns show —
so which client was broadly slow plots at the 95th
percentile too; a client that completed nothing that
second reads `n/a` (not 0.000), and a result built
before per-client completion times were kept, or whose
per-client latencies do not line up with them, reads
`n/a` there. After those, a `p50_ms` column
carries that second's overall nearest-rank p50 latency
— the same value the JSON buckets carry under `p50_ms`
and the Markdown table's p50 column shows — so the
typical op plots apart from the tail per second too; a
second with no ops reads 0.000 there, like
`mean_ms`/`max_ms`/`p99_ms`/`p95_ms`, and the column is
appended after the per-client p95 columns so existing
positions do not move. After that, one column per op
that ran or failed in any result (`set_p50_ms`,
`get_p50_ms`, `incr_p50_ms`, `del_p50_ms`) carries that
op's nearest-rank p50 latency in the same second — the
same split the JSON buckets carry under `p50_ms_by_op`
and the Markdown table's per-op p50 columns show — so
which op's typical latency moved plots too; an op that
completed nothing that second reads `n/a` (not 0.000),
and a result built before per-op completion times were
kept, or whose per-op latencies do not line up with
them, reads `n/a` there. After those, one column per
client that ran or failed in any result
(`client_0_p50_ms`, `client_1_p50_ms`, ...) carries that
client's nearest-rank p50 latency in the same second —
the same split the JSON buckets carry under
`p50_ms_by_client` and the Markdown table's per-client
p50 columns show — so which client's typical latency
moved plots too; a client that completed nothing that
second reads `n/a` (not 0.000), and a result built
before per-client completion times were kept, or whose
per-client latencies do not line up with them, reads
`n/a` there. After those, a `min_ms` column carries
that second's overall min latency — the same value
the JSON buckets carry under `min_ms` and the
Markdown table's min column shows — so the fastest
op plots apart from the typical op and the tail per
second too; a second with no ops reads 0.000 there,
like `mean_ms`/`max_ms`/`p99_ms`/`p95_ms`/`p50_ms`, and
the column is appended after the per-client p50
columns so existing positions do not move. After that,
one column per op that ran or failed in any result
(`set_min_ms`, `get_min_ms`, `incr_min_ms`, `del_min_ms`)
carries that op's min latency in the same second — the
same split the JSON buckets carry under `min_ms_by_op`
and the Markdown table's per-op min columns show — so
which op's fastest latency moved plots too; the
smallest per-op min reproduces `min_ms`, an op that
completed nothing that second reads `n/a` (not 0.000),
and a result built before per-op completion times were
kept, or whose per-op latencies do not line up with
them, reads `n/a` there. After those, one column per
client that ran or failed in any result
(`client_0_min_ms`, `client_1_min_ms`, ...) carries that
client's min latency in the same second — the same
split the JSON buckets carry under `min_ms_by_client`
and the Markdown table's per-client min columns show —
so which client's fastest latency moved plots too; the
smallest per-client min reproduces `min_ms`, a client
that completed nothing that second reads `n/a` (not
0.000), and a result built before per-client completion
times were kept, or whose per-client latencies do not
line up with them, reads `n/a` there. After those, a
`spread_ms` column carries that second's overall
latency spread (max minus min) — the same value the
JSON buckets carry under `spread_ms` and the Markdown
table's spread column shows — so a second whose floor
and ceiling pulled apart plots apart from one that
merely shifted; a second with no ops reads 0.000
there, like
`mean_ms`/`max_ms`/`p99_ms`/`p95_ms`/`p50_ms`/`min_ms`,
and the column is appended after the per-client min
columns so existing positions do not move. After that,
one column per op that ran or failed in any result
(`set_spread_ms`, `get_spread_ms`, `incr_spread_ms`,
`del_spread_ms`) carries that op's latency spread in
the same second — the same split the JSON buckets
carry under `spread_ms_by_op` and the Markdown table's
per-op spread columns show — so which op's floor and
ceiling pulled apart plots too; each per-op spread is
that op's max minus min, an op that completed nothing
that second reads `n/a` (not 0.000), and a result built
before per-op completion times were kept, or whose
per-op latencies do not line up with them, reads `n/a`
there. After those, one column per client that ran or
failed in any result (`client_0_spread_ms`,
`client_1_spread_ms`, ...) carries that client's
latency spread in the same second — the same split the
JSON buckets carry under `spread_ms_by_client` and the
Markdown table's per-client spread columns show — so
which client's floor and ceiling pulled apart plots
too; each per-client spread is that client's max minus
min, a client that completed nothing that second reads
`n/a` (not 0.000), and a result built before per-client
completion times were kept, or whose per-client
latencies do not line up with them, reads `n/a` there.
After those, a final `stddev_ms` column carries that
second's overall latency standard deviation
(population standard deviation around that second's
mean) — the same value the JSON buckets carry under
`stddev_ms` and the Markdown table's stddev column
shows — so a second whose samples scatter around the
mean plots apart from one with a single outlier
stretching the spread; a second with no ops reads
0.000 there, like
`mean_ms`/`max_ms`/`p99_ms`/`p95_ms`/`p50_ms`/`min_ms`/`spread_ms`,
a bucket built before stddev was kept whose max
differs from its min reads `n/a` there, and the column
is appended after the per-client spread columns so
existing positions do not move. After that, one column
per op that ran or failed in any result
(`set_stddev_ms`, `get_stddev_ms`, `incr_stddev_ms`,
`del_stddev_ms`) carries that op's latency standard
deviation in the same second — the same split the JSON
buckets carry under `stddev_ms_by_op` and the Markdown
table's per-op stddev columns show — so which op's
samples scatter plots too; each per-op stddev is the
population standard deviation around that op's mean,
an op that completed nothing that second reads `n/a`
(not 0.000), and a result built before per-op
completion times were kept, or whose per-op latencies
do not line up with them, reads `n/a` there. After
those, one column per client that ran or failed in any
result (`client_0_stddev_ms`, `client_1_stddev_ms`,
...) carries that client's latency standard deviation
in the same second — the same split the JSON buckets
carry under `stddev_ms_by_client` and the Markdown
table's per-client stddev columns show — so which
client's samples scatter plots too; each per-client
stddev is the population standard deviation around
that client's mean, a client that completed nothing
that second reads `n/a` (not 0.000), and a result built
before per-client completion times were kept, or whose
per-client latencies do not line up with them, reads
`n/a` there. After those, a `p90_ms` column
carries that second's overall nearest-rank p90 latency
— the same value the JSON buckets carry under `p90_ms`
and the Markdown table's p90 column shows — so the
shape between the p50 and the p95 plots per second
too; a second with no ops reads 0.000 there, like
`mean_ms`/`max_ms`/`p99_ms`/`p95_ms`/`p50_ms`/`min_ms`/`spread_ms`/`stddev_ms`,
a bucket built before p90 was kept whose max differs
from its min reads `n/a` there, and the column is
appended after the per-client stddev columns so
existing positions do not move. After that, one
column per op that ran or failed in any result
(`set_p90_ms`, `get_p90_ms`, `incr_p90_ms`,
`del_p90_ms`) carries that op's nearest-rank p90
latency in the same second — the same split the JSON
buckets carry under `p90_ms_by_op` and the Markdown
table's per-op p90 columns show — so which op's shape
between its p50 and its p95 moved plots too; an op
that completed nothing that second reads `n/a` (not
0.000), and a result built before per-op completion
times were kept, or whose per-op latencies do not
line up with them, reads `n/a` there. After those,
one column per client that ran or failed in any
result (`client_0_p90_ms`, `client_1_p90_ms`,
...) carries that client's nearest-rank p90 latency
in the same second — the same split the JSON buckets
carry under `p90_ms_by_client` and the Markdown
table's per-client p90 columns show — so which
client's shape between its p50 and its p95 moved
plots too; a client that completed nothing that
second reads `n/a` (not 0.000), and a result built
before per-client completion times were kept, or
whose per-client latencies do not line up with them,
reads `n/a` there. After those, a `p75_ms` column carries that
second's overall nearest-rank p75 latency — the same
value the JSON buckets carry under `p75_ms` and the
Markdown table's p75 column shows — so the shape
between the p50 and the p90 plots per second too; a
second with no ops reads 0.000 there, like
`mean_ms`/`max_ms`/`p99_ms`/`p95_ms`/`p50_ms`/`min_ms`/`spread_ms`/`stddev_ms`/`p90_ms`,
a bucket built before p75 was kept whose max differs
from its min reads `n/a` there, and the column is
appended after the per-client p90 columns so existing
positions do not move. After that, one column per op
that ran or failed in any result (`set_p75_ms`,
`get_p75_ms`, `incr_p75_ms`, `del_p75_ms`) carries
that op's nearest-rank p75 latency in the same second
— the same split the JSON buckets carry under
`p75_ms_by_op` and the Markdown table's per-op p75
columns show — so which op's shape between its p50
and its p90 moved plots too; an op that completed
nothing that second reads `n/a` (not 0.000), and a
result built before per-op completion times were
kept, or whose per-op latencies do not line up with
them, reads `n/a` there. After those, one column
per client that ran or failed in any result
(`client_0_p75_ms`, `client_1_p75_ms`, ...) carries
that client's nearest-rank p75 latency in the same
second — the same split the JSON buckets carry under
`p75_ms_by_client` and the Markdown table's
per-client p75 columns show — so which client's
shape between its p50 and its p90 moved plots too; a
client that completed nothing that second reads
`n/a` (not 0.000), and a result built before
per-client completion times were kept, or whose
per-client latencies do not line up with them, reads
`n/a` there. After those, a `p25_ms` column carries that second's overall nearest-rank p25
latency — the same value the JSON buckets carry
under `p25_ms` and the Markdown table's p25 column
shows — so the shape between the min and the p50
plots per second too; a second with no ops reads
0.000 there, like
`mean_ms`/`max_ms`/`p99_ms`/`p95_ms`/`p50_ms`/`min_ms`/`spread_ms`/`stddev_ms`/`p90_ms`/`p75_ms`,
a bucket built before p25 was kept whose max differs
from its min reads `n/a` there, and the column is
appended after the per-client p75 columns so existing
positions do not move. After that, one column per op
that ran or failed in any result (`set_p25_ms`,
`get_p25_ms`, `incr_p25_ms`, `del_p25_ms`) carries
that op's nearest-rank p25 latency in the same second
— the same split the JSON buckets carry under
`p25_ms_by_op` and the Markdown table's per-op p25
columns show — so which op's shape between its min
and its p50 moved plots too; an op that completed
nothing that second reads `n/a` (not 0.000), and a
result built before per-op completion times were
kept, or whose per-op latencies do not line up with
them, reads `n/a` there. After those, one column
per client that ran or failed in any result
(`client_0_p25_ms`, `client_1_p25_ms`, ...) carries
that client's nearest-rank p25 latency in the same
second — the same split the JSON buckets carry under
`p25_ms_by_client` and the Markdown table's
per-client p25 columns show — so which client's
shape between its min and its p50 moved plots too; a
client that completed nothing that second reads
`n/a` (not 0.000), and a result built before
per-client completion times were kept, or whose
per-client latencies do not line up with them, reads
`n/a` there. After those, a `p10_ms` column
carries that second's overall nearest-rank p10
latency — the same value the JSON buckets carry under
`p10_ms` and the Markdown table's p10 column shows —
so the shape between the min and the p25 plots per
second too; a second with no ops reads 0.000 there,
like
`mean_ms`/`max_ms`/`p99_ms`/`p95_ms`/`p50_ms`/`min_ms`/`spread_ms`/`stddev_ms`/`p90_ms`/`p75_ms`/`p25_ms`,
a bucket built before p10 was kept whose max differs
from its min reads `n/a` there, and the column is
appended after the per-client p25 columns so existing
positions do not move. After that, one column per op
that ran or failed in any result (`set_p10_ms`,
`get_p10_ms`, `incr_p10_ms`, `del_p10_ms`) carries
that op's nearest-rank p10 latency in the same second
— the same split the JSON buckets carry under
`p10_ms_by_op` and the Markdown table's per-op p10
columns show — so which op's shape between its min
and its p25 moved plots too; an op that completed
nothing that second reads `n/a` (not 0.000), and a
result built before per-op completion times were
kept, or whose per-op latencies do not line up with
them, reads `n/a` there. After those, one column
per client that ran or failed in any result
(`client_0_p10_ms`, `client_1_p10_ms`, ...) carries
that client's nearest-rank p10 latency in the same
second — the same split the JSON buckets carry under
`p10_ms_by_client` and the Markdown table's
per-client p10 columns show — so which client's
shape between its min and its p25 moved plots too; a
client that completed nothing that second reads
`n/a` (not 0.000), and a result built before
per-client completion times were kept, or whose
per-client latencies do not line up with them, reads

`n/a` there. After those, a `p5_ms` column
carries that second's overall nearest-rank p5
latency — the same value the JSON buckets carry under
`p5_ms` and the Markdown table's p5 column shows —
so the shape between the min and the p10 plots per
second too; a second with no ops reads 0.000 there,
like
`mean_ms`/`max_ms`/`p99_ms`/`p95_ms`/`p50_ms`/`min_ms`/`spread_ms`/`stddev_ms`/`p90_ms`/`p75_ms`/`p25_ms`/`p10_ms`,
a bucket built before p5 was kept whose max differs
from its min reads `n/a` there, and the column is
appended after the per-client p10 columns so existing
positions do not move. After that, one column per op
that ran or failed in any result (`set_p5_ms`,
`get_p5_ms`, `incr_p5_ms`, `del_p5_ms`) carries that
op's nearest-rank p5 latency in the same second — the
same split the JSON buckets carry under `p5_ms_by_op`
and the Markdown table's per-op p5 columns show — so
which op's shape between its min and its p10 moved
plots too; an op that completed nothing that second
reads `n/a` (not 0.000), and a result built before
per-op completion times were kept, or whose per-op
latencies do not line up with them, reads `n/a`
there. After those, one column per client that ran
or failed in any result (`client_0_p5_ms`,
`client_1_p5_ms`, ...) carries that client's
nearest-rank p5 latency in the same second — the
same split the JSON buckets carry under
`p5_ms_by_client` and the Markdown table's
per-client p5 columns show — so which client's
shape between its min and its p10 moved plots too; a
client that completed nothing that second reads
`n/a` (not 0.000), and a result built before
per-client completion times were kept, or whose
per-client latencies do not line up with them, reads
`n/a` there. After those, a `p1_ms` column
carries that second's overall nearest-rank p1
latency — the same value the JSON buckets carry under
`p1_ms` and the Markdown table's p1 column shows —
so the shape between the min and the p5 plots per
second too; a second with no ops reads 0.000 there,
like
`mean_ms`/`max_ms`/`p99_ms`/`p95_ms`/`p50_ms`/`min_ms`/`spread_ms`/`stddev_ms`/`p90_ms`/`p75_ms`/`p25_ms`/`p10_ms`/`p5_ms`,
a bucket built before p1 was kept whose max differs
from its min reads `n/a` there, and the column is
appended after the per-client p5 columns so existing
positions do not move. After that, one column per op
that ran or failed in any result (`set_p1_ms`,
`get_p1_ms`, `incr_p1_ms`, `del_p1_ms`) carries that
op's nearest-rank p1 latency in the same second — the
same split the JSON buckets carry under `p1_ms_by_op`
and the Markdown table's per-op p1 columns show — so
which op's shape between its min and its p5 moved
plots too; an op that completed nothing that second
reads `n/a` (not 0.000), and a result built before
per-op completion times were kept, or whose per-op
latencies do not line up with them, reads `n/a`
there. After those, one column per client that ran
or failed in any result (`client_0_p1_ms`,
`client_1_p1_ms`, ...) carries that client's
nearest-rank p1 latency in the same second — the
same split the JSON buckets carry under
`p1_ms_by_client` and the Markdown table's
per-client p1 columns show — so which client's shape
between its min and its p5 moved plots too; a client
that completed nothing that second reads `n/a` (not
0.000), and a result built before per-client
completion times were kept, or whose per-client
latencies do not line up with them, reads `n/a`
there. After those, a `p99_9_ms` column carries that
second's overall nearest-rank p99.9 latency — the
same value the JSON buckets carry under `p99_9_ms`
and the Markdown table's p99.9 column shows — so the
shape between the p99 and the max plots per second
too; a second with no ops reads 0.000 there, like
`mean_ms`/`max_ms`/`p99_ms`/`p95_ms`/`p50_ms`/`min_ms`/`spread_ms`/`stddev_ms`/`p90_ms`/`p75_ms`/`p25_ms`/`p10_ms`/`p5_ms`/`p1_ms`,
a bucket built before p99.9 was kept whose max
differs from its min reads `n/a` there, and the
column is appended after the per-client p1 columns
so existing positions do not move. After that, one
column per op that ran or failed in any result
(`set_p99_9_ms`, `get_p99_9_ms`, `incr_p99_9_ms`,
`del_p99_9_ms`) carries that op's nearest-rank p99.9
latency in the same second — the same split the JSON
buckets carry under `p99_9_ms_by_op` and the Markdown
table's per-op p99.9 columns show — so which op's
shape between its p99 and its max moved plots too; an
op that completed nothing that second reads `n/a`
(not 0.000), and a result built before per-op
completion times were kept, or whose per-op
latencies do not line up with them, reads `n/a`
there. After those, one column per client that ran or
failed in any result (`client_0_p99_9_ms`,
`client_1_p99_9_ms`, ...) carries that client's
nearest-rank p99.9 latency in the same second — the
same split the JSON buckets carry under
`p99_9_ms_by_client` and the Markdown table's
per-client p99.9 columns show — so which client's
shape between its p99 and its max moved plots too; a
client that completed nothing that second reads `n/a`
(not 0.000), and a result built before per-client
completion times were kept, or whose per-client
latencies do not line up with them, reads `n/a`
there. After those, a `p99_99_ms` column carries that
second's overall nearest-rank p99.99 latency — the
same value the JSON buckets carry under `p99_99_ms`
and the Markdown table's p99.99 column shows — so the
shape between the p99.9 and the max plots per second
too; a second with no ops reads 0.000 there, like
`mean_ms`/`max_ms`/`p99_ms`/`p95_ms`/`p50_ms`/`min_ms`/`spread_ms`/`stddev_ms`/`p90_ms`/`p75_ms`/`p25_ms`/`p10_ms`/`p5_ms`/`p1_ms`/`p99_9_ms`,
a bucket built before p99.99 was kept whose max
differs from its min reads `n/a` there, and the
column is appended after the per-client p99.9
columns so existing positions do not move. After
that, one column per op that ran or failed in any
result (`set_p99_99_ms`, `get_p99_99_ms`,
`incr_p99_99_ms`, `del_p99_99_ms`) carries that op's
nearest-rank p99.99 latency in the same second — the
same split the JSON buckets carry under
`p99_99_ms_by_op` and the Markdown table's per-op
p99.99 columns show — so which op's shape between its
p99.9 and its max moved plots too; an op that
completed nothing that second reads `n/a` (not
0.000), and a result built before per-op completion
times were kept, or whose per-op latencies do not
line up with them, reads `n/a` there. After those,
one column per client that ran or failed in any
result (`client_0_p99_99_ms`, `client_1_p99_99_ms`,
...) carries that client's nearest-rank p99.99
latency in the same second — the same split the JSON
buckets carry under `p99_99_ms_by_client` and the
Markdown table's per-client p99.99 columns show — so
which client's shape between its p99.9 and its max
moved plots too; a client that completed nothing that
second reads `n/a` (not 0.000), and a result built
before per-client completion times were kept, or whose
per-client latencies do not line up with them, reads
`n/a` there. After those, a `p99_999_ms` column carries
that second's overall nearest-rank p99.999 latency —
the same value the JSON buckets carry under
`p99_999_ms` and the Markdown table's p99.999 column
shows — so the shape between the p99.99 and the max
plots per second too; a second with no ops reads 0.000
there, like
`mean_ms`/`max_ms`/`p99_ms`/`p95_ms`/`p50_ms`/`min_ms`/`spread_ms`/`stddev_ms`/`p90_ms`/`p75_ms`/`p25_ms`/`p10_ms`/`p5_ms`/`p1_ms`/`p99_9_ms`/`p99_99_ms`,
a bucket built before p99.999 was kept whose max
differs from its min reads `n/a` there, and the column
is appended after the per-client p99.99 columns so
existing positions do not move. After that, one column
per op that ran or failed in any result
(`set_p99_999_ms`, `get_p99_999_ms`,
`incr_p99_999_ms`, `del_p99_999_ms`) carries that op's
nearest-rank p99.999 latency in the same second — the
same split the JSON buckets carry under
`p99_999_ms_by_op` and the Markdown table's per-op
p99.999 columns show — so which op's shape between its
p99.99 and its max moved plots too; an op that
completed nothing that second reads `n/a` (not
0.000), and a result built before per-op completion
times were kept, or whose per-op latencies do not
line up with them, reads `n/a` there. After those,
one column per client that ran or failed in any
result (`client_0_p99_999_ms`, `client_1_p99_999_ms`,
...) carries that client's nearest-rank p99.999
latency in the same second — the same split the JSON
buckets carry under `p99_999_ms_by_client` and the
Markdown table's per-client p99.999 columns show — so
which client's shape between its p99.99 and its max
moved plots too; a client that completed nothing that
second reads `n/a` (not 0.000), and a result built
before per-client completion times were kept, or whose
per-client latencies do not line up with them, reads
`n/a` there. After those, an `iqr_ms` column carries
that second's overall interquartile range (p75 minus
p25) — the same value the JSON buckets carry under
`iqr_ms` and the Markdown table's IQR column shows —
so the middle half's width plots per second apart
from the full spread; a second with no ops reads
0.000 there, like
`mean_ms`/`max_ms`/`p99_ms`/`p95_ms`/`p50_ms`/`min_ms`/`spread_ms`/`stddev_ms`/`p90_ms`/`p75_ms`/`p25_ms`/`p10_ms`/`p5_ms`/`p1_ms`/`p99_9_ms`/`p99_99_ms`/`p99_999_ms`,
a bucket built before p75/p25 were kept whose max
differs from its min reads `n/a` there, and the
column is appended after the per-client p99.999
columns so existing positions do not move. After
those, one column per op that ran or failed in any
result (`set_iqr_ms`, `get_iqr_ms`, `incr_iqr_ms`,
`del_iqr_ms`) carries that op's interquartile range
(its p75 minus its p25) in the same second — the
same split the JSON buckets carry under
`iqr_ms_by_op` and the Markdown table's per-op IQR
columns show — so which op's middle half widened
plots too; an op that completed nothing that second
reads `n/a` (not 0.000), and a result built before
per-op completion times were kept, or whose per-op
latencies do not line up with them, reads `n/a`
there. After those, one column per client that ran or
failed in any result (`client_0_iqr_ms`,
`client_1_iqr_ms`, ...) carries that client's
interquartile range (its p75 minus its p25) in the
same second — the same split the JSON buckets carry
under `iqr_ms_by_client` and the Markdown table's
per-client IQR columns show — so which client's
middle half widened plots too; a client that
completed nothing that second reads `n/a` (not
0.000), and a result built before per-client
completion times were kept, or whose per-client
latencies do not line up with them, reads `n/a`
there. After those, a `mad_ms` column carries that
second's overall median absolute deviation (the
median of |latency - p50|) — the same value the JSON
buckets carry under `mad_ms` and the Markdown table's
MAD column shows — so a robust spread around the
typical op plots per second apart from the stddev; a
second with no ops reads 0.000 there, like
`mean_ms`/`max_ms`/`p99_ms`/`p95_ms`/`p50_ms`/`min_ms`/`spread_ms`/`stddev_ms`/`p90_ms`/`p75_ms`/`p25_ms`/`p10_ms`/`p5_ms`/`p1_ms`/`p99_9_ms`/`p99_99_ms`/`p99_999_ms`/`iqr_ms`,
a bucket built before mad was kept whose max differs
from its min reads `n/a` there, and the column is
appended after the per-client IQR columns so
existing positions do not move. After that, one
column per op that ran or failed in any result
(`set_mad_ms`, `get_mad_ms`, ...) carries that op's
median absolute deviation (the median of
|latency - its p50|) in the same second — the same
split the JSON buckets carry under `mad_ms_by_op`
and the Markdown table's per-op MAD columns show —
so which op's robust spread widened plots too; an op
that completed nothing that second reads `n/a` (not
0.000), and a result built before per-op completion
times were kept, or whose per-op latencies do not
line up with them, reads `n/a` there. After those, one
column per client that ran or failed in any result
(`client_0_mad_ms`, `client_1_mad_ms`, ...) carries
that client's median absolute deviation (the median of
|latency - its p50|) in the same second — the same
split the JSON buckets carry under `mad_ms_by_client`
and the Markdown table's per-client MAD columns show —
so which client's robust spread widened plots too; a
client that completed nothing that second reads `n/a`
(not 0.000), and a result built before per-client
completion times were kept, or whose per-client
latencies do not line up with them, reads `n/a` there.
After those, a `geomean_ms` column carries that
second's overall geometric mean latency (exp of the
mean of log latencies) — the same value the JSON
buckets carry under `geomean_ms` and the Markdown
table's geomean column shows — so a multiplicative
centre plots per second apart from the arithmetic
mean; a second with no ops reads 0.000 there, like
`mean_ms`/`max_ms`/`p99_ms`/`p95_ms`/`p50_ms`/`min_ms`/`spread_ms`/`stddev_ms`/`p90_ms`/`p75_ms`/`p25_ms`/`p10_ms`/`p5_ms`/`p1_ms`/`p99_9_ms`/`p99_99_ms`/`p99_999_ms`/`iqr_ms`/`mad_ms`,
a bucket built before geomean was kept whose max
differs from its min reads `n/a` there, and the
column is appended after the per-client MAD columns
so existing positions do not move. After those, one
column per op that ran or failed (`set_geomean_ms`,
`get_geomean_ms`, `incr_geomean_ms`,
`del_geomean_ms`) carries that op's geometric mean
latency (exp of the mean of its log latencies) in
the same second — the same split the JSON buckets
carry under `geomean_ms_by_op` and the Markdown
table's per-op geomean columns show — so which op's
multiplicative centre moved plots too; an op that
completed nothing that second reads `n/a` (not
0.000), and a result built before per-op completion
times were kept, or whose per-op latencies do not
line up with them, reads `n/a` there. After those, one
column per client that ran or failed in any result
(`client_0_geomean_ms`, `client_1_geomean_ms`, ...)
carries that client's geometric mean latency (exp of
the mean of its log latencies) in the same second —
the same split the JSON buckets carry under
`geomean_ms_by_client` and the Markdown table's
per-client geomean columns show — so which client's
multiplicative centre moved plots too; a client that
completed nothing that second reads `n/a` (not
0.000), and a result built before per-client
completion times were kept, or whose per-client
latencies do not line up with them, reads `n/a`
there. After those, a `harmonic_ms` column carries
that second's overall harmonic mean latency (the
reciprocal of the mean of the reciprocal latencies)
— the same value the JSON buckets carry under
`harmonic_ms` and the Markdown table's harmonic
column shows — so a centre weighted toward the
fastest ops plots per second apart from the
arithmetic and geometric means; a second with no ops
(or with a zero sample) reads 0.000 there, like
`mean_ms`/`max_ms`/`p99_ms`/`p95_ms`/`p50_ms`/`min_ms`/`spread_ms`/`stddev_ms`/`p90_ms`/`p75_ms`/`p25_ms`/`p10_ms`/`p5_ms`/`p1_ms`/`p99_9_ms`/`p99_99_ms`/`p99_999_ms`/`iqr_ms`/`mad_ms`/`geomean_ms`,
a bucket built before harmonic was kept whose max
differs from its min reads `n/a` there, and the
column is appended after the per-client geomean
columns so existing positions do not move. After
those, one column per op that ran or failed
(`set_harmonic_ms`, `get_harmonic_ms`,
`incr_harmonic_ms`, `del_harmonic_ms`) carries that
op's harmonic mean latency (the reciprocal of the
mean of its reciprocal latencies) in the same
second — the same split the JSON buckets carry under
`harmonic_ms_by_op` and the Markdown table's per-op
harmonic columns show — so which op's
fastest-weighted centre moved plots too; an op that
completed nothing that second reads `n/a` (not
0.000), and a result built before per-op completion
times were kept, or whose per-op latencies do not
line up with them, reads `n/a` there. After those,
one column per client that ran or failed
(`client_0_harmonic_ms`, `client_1_harmonic_ms`,
...) carries that client's harmonic mean latency
(the reciprocal of the mean of its reciprocal
latencies) in the same second — the same split the
JSON buckets carry under `harmonic_ms_by_client`
and the Markdown table's per-client harmonic columns
show — so which client's fastest-weighted centre
moved plots too; a client that completed nothing
that second reads `n/a` (not 0.000), and a result
built before per-client completion times were kept,
or whose per-client latencies do not line up with
them, reads `n/a` there. After those, an `rms_ms`
column carries that second's overall root mean
square latency (the square root of the mean of the
squared latencies) — the same value the JSON bucket
carries under `rms_ms` and the Markdown table's rms
column shows — so a centre weighted toward the
slowest ops plots per second apart from the
arithmetic, geometric and harmonic means; a second
with no ops reads 0.000 there, and a bucket built
before rms was kept whose max differs from its min
reads `n/a` there. The column is appended after the
per-client harmonic columns so existing positions
do not move. After that, one column per op that ran
or failed (`set_rms_ms`, `get_rms_ms`,
`incr_rms_ms`, `del_rms_ms`) carries that op's root
mean square latency (the square root of the mean of
its squared latencies) in the same second — the
same split the JSON buckets carry under
`rms_ms_by_op` and the Markdown table's per-op rms
columns show — so which op's slowest-weighted
centre moved plots too; an op that completed
nothing that second reads `n/a` (not 0.000), and a
result built before per-op completion times were
kept, or whose per-op latencies do not line up
with them, reads `n/a` there. After those, one
column per client that ran or failed
(`client_0_rms_ms`, `client_1_rms_ms`, ...) carries
that client's root mean square latency (the square
root of the mean of its squared latencies) in the
same second — the same split the JSON buckets
carry under `rms_ms_by_client` and the Markdown
table's per-client rms columns show — so which
client's slowest-weighted centre moved plots too; a
client that completed nothing that second reads
`n/a` (not 0.000), and a result built before
per-client completion times were kept, or whose
per-client latencies do not line up with them,
reads `n/a` there. After those, a `trimean_ms`
column carries that second's overall trimean
latency ((p25 + 2*p50 + p75) / 4 over the
nearest-rank quartiles) — the same value the JSON
bucket carries under `trimean_ms` and the Markdown
table's trimean column shows — so a robust centre
between the median and the quartiles plots per
second apart from the arithmetic mean, which a
single outlier inflates; a second with no ops
reads 0.000 there, and a bucket built before
trimean was kept whose quartiles cannot be derived
reads `n/a` there. The column is appended after
the per-client rms columns so existing positions
do not move. After that, one column per op that ran
or failed (`set_trimean_ms`, `get_trimean_ms`,
`incr_trimean_ms`, `del_trimean_ms`) carries that
op's trimean latency ((p25 + 2*p50 + p75) / 4 over
its nearest-rank quartiles) in the same second —
the same split the JSON buckets carry under
`trimean_ms_by_op` and the Markdown table's per-op
trimean columns show — so which op's robust centre
moved plots too; an op that completed nothing that
second reads `n/a` (not 0.000), and a result built
before per-op completion times were kept, or whose
per-op latencies do not line up with them, reads
`n/a` there. After those, one column per client
that ran or failed (`client_0_trimean_ms`,
`client_1_trimean_ms`, ...) carries that client's
trimean latency ((p25 + 2*p50 + p75) / 4 over its
nearest-rank quartiles) in the same second — the
same split the JSON buckets carry under
`trimean_ms_by_client` and the Markdown table's
per-client trimean columns show — so which client's
robust centre moved plots too; a client that
completed nothing that second reads `n/a` (not
0.000), and a result built before per-client
completion times were kept, or whose per-client
latencies do not line up with them, reads `n/a`
there. After those, a `midhinge_ms` column carries
that second's overall midhinge latency
((p25 + p75) / 2 over the nearest-rank quartiles)
— the same value the JSON bucket carries under
`midhinge_ms` and the Markdown table's midhinge
column shows — so a robust centre between the
quartiles plots per second apart from the trimean
and the arithmetic mean; a second with no ops
reads 0.000 there, and a bucket built before
midhinge was kept whose quartiles cannot be
derived reads `n/a` there. The column is appended
after the per-client trimean columns so existing
positions do not move. After that, one column per
op that ran or failed (`set_midhinge_ms`,
`get_midhinge_ms`, `incr_midhinge_ms`,
`del_midhinge_ms`) carries that op's midhinge
latency ((p25 + p75) / 2 over its nearest-rank
quartiles) in the same second — the same split the
JSON buckets carry under `midhinge_ms_by_op` and
the Markdown table's per-op midhinge columns show
— so which op's robust centre moved plots too; an
op that completed nothing that second reads `n/a`
(not 0.000), and a result built before per-op
completion times were kept, or whose per-op
latencies do not line up with them, reads `n/a`
there. After those, one column per client that ran
or failed (`client_0_midhinge_ms`,
`client_1_midhinge_ms`, ...) carries that client's
midhinge latency ((p25 + p75) / 2 over its
nearest-rank quartiles) in the same second — the
same split the JSON buckets carry under
`midhinge_ms_by_client` and the Markdown table's
per-client midhinge columns show — so which
client's robust centre moved plots too; a client
that completed nothing that second reads `n/a`
(not 0.000), and a result built before per-client
completion times were kept, or whose per-client
latencies do not line up with them, reads `n/a`
there. After those, a `midrange_ms` column
carries that second's overall midrange latency
((min + max) / 2 over that second's samples) — the
same value the JSON bucket carries under
`midrange_ms` and the Markdown table's midrange
column shows — so the centre of that second's
extremes plots per second apart from the midhinge
and the arithmetic mean; a second with no ops reads
0.000 there, and a bucket built before midrange was
kept whose min/max cannot be derived reads `n/a`
there. The column is appended after the per-client
midhinge columns so existing positions do not move.
After that, one column per op that ran or failed
(`set_midrange_ms`, `get_midrange_ms`,
`incr_midrange_ms`, `del_midrange_ms`) carries that
op's midrange latency ((min + max) / 2 over its
samples) in the same second — the same split the
JSON buckets carry under `midrange_ms_by_op` and
the Markdown table's per-op midrange columns show
— so which op's extremes centred where plots too;
an op that completed nothing that second reads
`n/a` (not 0.000), and a result built before per-op
completion times were kept, or whose per-op
latencies do not line up with them, reads `n/a`
there. After those, one column per client that ran
or failed (`client_0_midrange_ms`,
`client_1_midrange_ms`, ...) carries that client's
midrange latency ((min + max) / 2 over its samples)
in the same second — the same split the JSON buckets
carry under `midrange_ms_by_client` and the Markdown
table's per-client midrange columns show — so which
client's extremes centred where plots too; a client
that completed nothing that second reads `n/a`
(not 0.000), and a result built before per-client
completion times were kept, or whose per-client
latencies do not line up with them, reads `n/a`
there.
Each row covers exactly one second, so `ops_per_sec` is the ops
completed in that second; a row with 0 ops is a stall second. The
file plots directly — ops/sec over time in a spreadsheet or with
matplotlib — without parsing the Markdown report. The CSV is
opt-in only; without `--csv` no CSV file is written.

With `--distribution zipfian` the workload section shows the skew
and the expected hot-set share, and the notes list the measured
hot-set hit rate per backend: the share of ops that hit the hottest
1% of keys.

With `--warmup` the workload section shows the warmup length, and
the notes list how many warmup ops each backend ran: those ops and
their latencies are excluded from the results, and the elapsed time
covers the measured phase only. The JSON report carries the warmup
under `workload.warmup_s` and each result's warmup op count under
`warmup_ops`.

## Reproducing numbers

Numbers are machine-dependent. To reproduce a report, run the exact
command printed in the report (`Command:` line) on the same machine,
with the same server build and the same server flags. The report also
records the Python version and platform. The baseline is an in-process
dict — no network, no persistence, no expiry — so treat it as an upper
bound on what the workload can do on this machine, not as a fair
head-to-head with a real server.

## Tests

```sh
make test
# or: python3 -m unittest discover -s tests -v
```

## Roadmap

- Best/worst op section in the `--compare` output
  (`--compare-file` / `--compare-history`): each compared
  backend carries a best/worst op section — the op whose ops/sec
  rose most and the op whose p99 fell most, and the other end of
  each — under `comparison.entries[].best_worst` in JSON and as
  a table under the per-op delta table in Markdown, built by one
  shared helper in `compare.py` from the entry's own per-op
  deltas, so the JSON and Markdown views cannot disagree and
  the op that moved most reads at a glance; the
  `--compare-file-json` export carries it too, since it writes
  the same comparison dict. A comparison with a single op, or
  two identical runs, carries a note saying so instead of a
  spread, an op the baseline never ran is left out of the picks
  with a note naming it, and a baseline that carries no per-op
  stats carries a note saying there is no best or worst op.
  Done in 0.58.0. Each best/worst op also carries its
  per-operation latency histogram from both runs — the current
  run's buckets under `histogram` and the baseline run's under
  `baseline_histogram` on each pick, drawn as now/prev blocks
  under the best/worst table in Markdown, built by the same
  shared helper so the JSON and Markdown views cannot disagree
  and the op that moved most also shows how its latency shape
  moved; the same op picked on both measures renders once, and
  a baseline that carries no per-op histograms (a report before
  0.32.0, or a history record before 0.43.0) renders only this run's shape.
  Done in 0.59.0. A per-op histogram comparison table for the
  best/worst ops — each picked op's p50/p99 in both runs, the
  p99 change and the bucket drift, like the trend view's
  histogram comparison — under the best/worst histogram blocks
  in Markdown and under `comparison.entries[].best_worst.
  histogram_comparison` in JSON, built from the same shared
  pick dicts so the JSON and Markdown views cannot disagree
  and the shape move reads as numbers as well as bars; the
  per-op delta rows also carry each side's p50 now, so the
  table's numbers agree with the delta table just above it,
  and a baseline that carries no per-op histograms (a report
  before 0.32.0, or a history record before 0.43.0) renders a note naming
  the reason instead of a table. The `--compare-file-json`
  export carries it too, since it writes the same comparison
  dict. Done in 0.60.0. A per-op histogram comparison table in
  the Markdown per-op trend sections — each op's section ends
  with its first-to-last comparison, that op's p50/p99 in the
  first and last runs that ran it, the p99 change and the bucket
  drift, rendered from the same shared rows the trend JSON
  carries for the op, so a reader of the chart sees the per-op
  numbers without parsing JSON and the two views cannot
  disagree; a section whose op ran in only one run in the
  window, or whose first or last run that ran the op was
  recorded before 0.43.0, recorded no per-op latencies, or
  carries malformed histograms, renders a note naming the
  reason instead of a table. Done in 0.61.0. A per-op histogram
  comparison table in each sweep-step trend section — each step's
  section ends with its first-to-last comparison, each op's
  p50/p99 in the first and last runs that recorded the step, the
  p99 change and the bucket drift, rendered from the same shared
  sweep-step rows the best/worst view already uses, so the chart
  and the trend JSON (under `histogram_comparison` in each
  `sweep_trends` entry) cannot disagree; a step recorded in only
  one run in the window, or whose first or last run that recorded
  it was recorded before 0.49.0, recorded no per-op latencies, or
  carries malformed histograms, renders a note naming the reason
  instead of a table. The step's p50 and p99 are read off its
  histogram buckets (the upper edge of the bucket holding the
  percentile rank), and the JSON flags that with
  `percentiles_from_histograms`. Done in 0.62.0. Each sweep-step
  trend section also carries the first run's per-op histogram
  block next to the comparison table, drawn with the same shared
  helper as the latest run's block, so the two shapes can be read
  side by side next to the comparison table, like the overall
  trend's first-run block sits next to its comparison — and the
  trend JSON carries the same first run's histograms under
  `first_histograms_by_op` in each `sweep_trends` entry, present
  exactly when the chart shows a first-run block, so a script
  reading the JSON sees what the chart shows. A step recorded in
  only one run in the window carries no first-run block and no
  field — its first shape is the latest run's block just above.
  Done in 0.63.0. Each per-op trend section also carries the
  first run's per-op histogram block for that op next to its
  comparison table — that op's buckets from the first run that
  ran it, drawn with the same shared helper as the latest run's
  block, so that op's two shapes can be read side by side next
  to its comparison, like each sweep-step section's first-run
  block sits next to its own comparison — and the trend JSON
  carries the same first run's histograms under
  `first_histograms_by_op` in each `per_op` section, present
  exactly when the chart shows a first-run block for the op, so
  a script reading the JSON sees what the chart shows. A
  section whose op ran in only one run in the window carries no
  first-run block and no field — its first shape is the latest
  run's block — and a first or last run recorded before 0.43.0,
  with no per-op latencies, or with malformed histograms
  renders a note naming the reason instead of a comparison,
  and no first-run block; an op that ran only in the last run
  still compares, but carries no first shape to draw. Done in
  0.64.0. Next: a per-op histogram comparison table in each
  per-op best/worst section — that op's p50/p99 in its best and
  worst runs, the p99 change and the bucket drift, rendered
  from the same shared rows the best/worst JSON carries for the
  op, so a reader of the comparison sees the per-op numbers
  without parsing JSON and the two views cannot disagree. Done
  in 0.65.0. Next: the same per-op histogram comparison in the
  repeat-run section of a single-run report — the fastest vs
  slowest repeat run's p50/p99 per op, the p99 change and the
  bucket drift, from the same shared rows, so a noisy repeat
  run shows which op's latency shape moved. Done in 0.66.0.
  Next: the same fastest-vs-slowest comparison in each
  sweep-step repeat block — a step that ran `--repeat` more
  than once compares its own fastest and slowest runs the same
  way, from the same shared rows. Done in 0.67.0.
  Next: the fastest and slowest runs' per-op histogram blocks
  next to each sweep-step repeat comparison table — the two
  runs' latency shapes drawn with the same shared helper as
  the step's own per-op blocks, so the shape move reads as
  bars as well as numbers; the comparison also carries the two
  runs' per-op histograms under `fastest_histograms_by_op`
  and `slowest_histograms_by_op` in JSON, the same maps the
  Markdown blocks draw, present exactly when the blocks show
  — and the main repeat section's comparison carries them too,
  since it shares the helper, though it draws no dedicated
  blocks because it already draws every run's per-op block. A
  step whose runs are not comparable renders a note naming the
  reason instead, and no blocks. Done in 0.68.0.
  Next: a per-op fastest-vs-slowest repeat-run comparison in
  each sweep-step repeat block — each op's own fastest and
  slowest runs by that op's ops/sec, with its own histogram
  comparison table, so a step where one op's runs swing while
  the overall winner stays steady still names the op. Done in
  0.69.0.
  Next: the same per-op fastest-vs-slowest repeat-run
  comparison in the main repeat section — each op's own fastest
  and slowest runs by that op's ops/sec, with its own histogram
  comparison table, so a repeat run where one op's runs swing
  while the overall winner stays steady still names the op. Done
  in 0.70.0.
  Next: the fastest and slowest runs' histogram blocks for that
  op next to each per-op fastest-vs-slowest section — in the
  main repeat section and in each sweep-step repeat block — the
  two runs' latency shapes for the op alone, drawn with the
  same shared helper as the per-op blocks, from the bucket
  lists the comparison already carries under
  `fastest_histogram` and `slowest_histogram` for the op, so
  the shape move reads as bars as well as numbers next to the
  per-op table. Done in 0.71.0.
  Next: a per-op histogram comparison table for every op that
  ran in the `--compare` output — one row per op, each op's
  p50/p99 in both runs, the p99 change and the bucket drift,
  under `comparison.entries[].per_op_histogram_comparison` in
  JSON and as a table under the per-op delta table in Markdown,
  built by one shared helper in `compare.py` from the entry's
  own per-op rows and both runs' histograms, so the JSON and
  Markdown views cannot disagree and an op that moved while
  another op moved more still shows how its latency shape
  moved; the `--compare-file-json` export carries it too, since
  it writes the same comparison dict. A baseline that carries
  no per-op stats, or no per-op histograms, renders a note
  naming the reason instead of a table. Done in 0.72.0.
  Next: the history baseline carries the recorded run's
  per-op histograms too — history records carry
  `histograms_by_op` since 0.43.0, but the history baseline
  loader dropped them, so every `--compare-history` run
  rendered the notes saying the history file carries no
  per-op histograms even when the record had them; passing
  them through the same shared helper lights up the
  baseline's histogram blocks, the best/worst picks'
  baseline shapes, and both histogram comparison tables for
  a history baseline, in both Markdown and JSON, with the
  `--compare-history-json` export carrying them too, since it
  writes the same comparison dict. A record before 0.43.0,
  or one whose recorded histograms are malformed, still
  renders a note naming the reason instead. Done in 0.73.0.
  Next: per-op columns in the `--csv` throughput export — one
  column per operation type that ran in any result (`set_ops`,
  `get_ops`, `incr_ops`, `del_ops`), carrying that op's ops in the
  same second, built from per-op completion times the runner
  records alongside the per-op latencies, so the per-op counts in
  a row add up to the row's overall ops; a backend that never ran
  an op counts 0 there, and a run whose results carry no per-op
  times keeps the old header exactly. Done in 0.74.0.
  Next: a per-step sweep comparison in the `--compare` output
  — when a run that swept (keyspace, clients, value size,
  pipeline or mix) is compared against a baseline that ran
  the same sweep, each compared backend carries one row per
  step, matched by step value, with the current and baseline
  ops/sec and p99 and the percentage change of each, under
  `comparison.entries[].sweeps` in JSON (one `{"rows",
  "notes"}` per kind) and as a table per kind under the
  per-op tables in Markdown, built by one shared helper in
  `compare.py` from the entry's own sweep lists, so the JSON
  and Markdown views cannot disagree and a step that slowed
  down reads at a glance even when the overall ops/sec moved
  the other way; the `--compare-file-json` and
  `--compare-history-json` exports carry it too, since they
  write the same comparison dict, and a history baseline
  passes its recorded steps through the same way (records
  since 0.37.0 carry them under `sweeps`), so both baseline
  kinds compare steps. A kind the baseline never swept
  carries a note naming the reason instead of rows, a step
  that ran in only one of the two runs keeps its current
  numbers with n/a deltas and a note naming it, and a run
  that swept nothing carries `{}` and renders no tables. The
  regression gate still applies to the main run only, not to
  individual steps. Done in 0.75.0.
  Next: a per-op histogram comparison per sweep step in the
  `--compare` output — each row of each sweep kind's
  comparison carries a per-op histogram comparison for that
  step, each op's p50/p99 in the previous and current runs'
  steps, the p99 change and the bucket drift, under
  `per_op_histogram_comparison` on the row in JSON and as a
  table per step under the sweep table in Markdown, built by
  the same shared helper in `compare.py` from the steps'
  per-op histograms, so the JSON and Markdown views cannot
  disagree and a step that slowed down also shows which op's
  latency shape moved; the `--compare-file-json` and
  `--compare-history-json` exports carry it too, since they
  write the same comparison dict, and a history baseline
  passes its recorded step histograms through the same way
  (records since 0.49.0 carry them), so both baseline kinds
  compare steps per op. A step that ran in only one of the
  two runs, or a step that carries no per-op histograms (a
  report written before 0.33.0, or a history record before
  0.49.0), carries a note naming the reason instead of a
  table; the p50/p99 are read off the steps' histogram
  buckets (the upper edge of the bucket holding the
  percentile rank), and the JSON flags that with
  `percentiles_from_histograms`. Done in 0.76.0.
  Next: the two runs' per-op histogram blocks for each sweep
  step in the `--compare` output — the current and baseline
  runs' shapes for the step, drawn with the same shared helper
  as the main comparison's per-op blocks, next to the step's
  per-op comparison table, from the step's comparison dict's
  own `now_histograms_by_op` and `prev_histograms_by_op` in
  JSON, so the `--compare-file-json` and
  `--compare-history-json` exports carry them too, since they
  write the same comparison dict, and a history baseline passes
  its recorded step histograms through the same way; a step
  with only one side's histograms draws no blocks — a step the
  baseline never ran already has its block in the single-run
  report's per-step section — and a step with no histograms on
  either side keeps its note instead. Done in 0.77.0.
  Next: the same per-op best/worst picks within a sweep step in
  the `--trend` output — each sweep-step trend section also
  carries the same table per operation type that ran in the
  step, each op's own best and worst runs by that op's step
  ops/sec, with the percentage changes between them, in the
  Markdown chart and under `per_op` in each trend-JSON
  `sweep_trends` entry, built from the same shared picks, so
  the two views cannot disagree and a slow-write step that
  still won overall still shows up as the worst SET step; each
  op's step ops/sec is its histogram sample count over the
  step's elapsed time, the same derivation the `--best-worst`
  per-op picks use since 0.78.0, and a step with no usable
  histograms carries no per-op sections at all. Done in 0.79.0.
  Next: the same per-op histogram comparison table in each
  sweep-step trend section — each op's table in the step's
  section is followed by that op's own best-vs-worst histogram
  comparison, that op's p50/p99 in its worst and best runs'
  steps, the p99 change and the bucket drift, in the Markdown
  chart and under `histogram_comparison` on each op's pick in
  the trend-JSON `sweep_trends` entries, built from the same
  shared helper the `--best-worst` view uses for the same op's
  step comparison, so the two views cannot disagree and the
  table's numbers agree with the step comparison's row for the
  op; a step recorded in only one run in the window, or an op
  whose best and worst runs are the same run, carries a note
  naming the reason instead of a table. Done in 0.80.0.
  Next: each op's best/worst histogram blocks in the trend
  sweep-step per-op sections — the op's bucket list for its own
  best and worst runs drawn next to its comparison table, like
  the `--best-worst` view draws them, so the shape behind the
  comparison numbers reads at a glance in the chart too; the
  trend JSON already carried those bucket lists under
  `histogram` on each pick since 0.79.0, so no JSON change was
  needed. Done in 0.81.0.
  Next: the same best/worst picks in the trend's overall per-op
  sections — each op's own best and worst runs by that op's
  ops/sec, with the percentage changes between them and its
  best and worst runs' histogram blocks next to its
  first-to-last comparison, like the sweep-step per-op sections
  draw them since 0.81.0, so an op whose throughput swung
  mid-window still names the runs that swung it; the
  first-to-last table and blocks stay as they are. Done in
  0.82.0. Next: the same per-op best-vs-worst histogram
  comparison table in the trend's overall per-op sections —
  each op's p50/p99 in its worst and best runs, the p99 change
  and the bucket drift, in the Markdown chart and under
  `histogram_comparison` on each op's `best_worst` pick in the
  trend-JSON `per_op` sections, built from the same shared
  helper the `--best-worst` view uses for the same op's
  comparison, so the two views cannot disagree and the
  table's numbers agree with the section's best/worst row for
  the op; an op whose best and worst runs are the same run
  carries a note naming the reason instead of a table. Done
  in 0.83.0. Next: the same best/worst op picks per sweep step
  in the `--compare` output — each sweep-step comparison row
  carries the op whose ops/sec rose most and the op whose p99
  fell most within that step, and the other end of each, under
  `best_worst` on the row in JSON and as a section under the
  step's per-op histogram blocks in Markdown, built by the
  same shared helper as the main comparison's best/worst op
  section from the step's own per-op numbers — each op's
  ops/sec derived from its histogram sample count over the
  step's elapsed time, its p50/p99 read off its buckets — so
  the JSON and Markdown views cannot disagree and a step that
  slowed down also names the op that moved most; the
  `--compare-file-json` and `--compare-history-json` exports
  carry it too, since they write the same comparison dict. A
  step with no usable per-op numbers, or one that ran in only
  one of the two runs, carries no picks. Done in 0.84.0.
  Next: a per-op ops/sec and p99 delta table per sweep step
  in the `--compare` output — each sweep-step comparison row
  carries one row per op that ran in the step, with the
  current and baseline ops/sec and p99 and the percentage
  change of each, under `per_op` on the row in JSON and as a
  table under the step's sweep table in Markdown, built from
  the step's own per-op numbers — each op's ops/sec derived
  from its histogram sample count over the step's elapsed
  time, its p50/p99 read off its buckets, the same rows the
  step's best/worst picks come from — so the JSON and Markdown
  views cannot disagree and a step that slowed down also shows
  which op's throughput moved, not just its tail; the
  `--compare-file-json` and `--compare-history-json` exports
  carry it too, since they write the same comparison dict. A
  step the baseline never ran carries its current numbers with
  n/a deltas, and a step with no usable per-op numbers carries
  no table. Done in 0.85.0.
  Next: the same per-op ops/sec and p99 delta table per sweep step
  in the `--trend` output — each sweep-step trend section also
  carries one row per op that ran in the step, with the first and
  last runs' ops/sec and p99 and the percentage change of each,
  in the Markdown chart and under `per_op_deltas` in each
  trend-JSON `sweep_trends` entry, built from the same shared
  helper the `--compare` output uses for the same step's table,
  so the JSON and Markdown views cannot disagree and a step
  whose throughput moved also shows which op moved, not just
  its tail; a step recorded in only one run in the window, or
  one with no usable per-op numbers on either side, carries no
  table — the histogram comparison note already names the
  reason — and an op the first run never ran carries its
  current numbers with n/a deltas. Done in 0.86.0.
  Next: the same per-op ops/sec and p99 delta table for the
  overall trend — each backend's overall section also carries
  one row per op that ran, with the first and last runs'
  ops/sec and p99 and the percentage change of each, in the
  Markdown chart and under `per_op_deltas` on each trend-JSON
  backend entry, built from the same shared helper the
  `--compare` output uses for a whole run's table, so the JSON
  and Markdown views cannot disagree and an overall move also
  shows which op moved, not just its tail; a backend recorded
  in only one run in the window, or one with no usable per-op
  numbers on either side, carries no table — the histogram
  comparison note already names the reason — and an op the
  first run never ran carries its current numbers with n/a
  deltas. Done in 0.87.0.
  Next: the same per-op ops/sec and p99 delta table per sweep step
  in the `--best-worst` output — each step's best-vs-worst
  section also carries one row per op that ran in the step,
  with the best and worst runs' step ops/sec and p99 and the
  percentage change of each, in the Markdown comparison and
  under `per_op_deltas` on each best-worst-JSON `sweeps` entry,
  built from the same shared helper the `--trend` output uses
  for the same step's table, so the JSON and Markdown views
  cannot disagree and a step that slowed down also shows which
  op moved, not just its tail; a step recorded in only one run,
  or one with no usable per-op numbers on either side, carries
  no table — the histogram comparison note already names the
  reason — and an op the worst run never ran carries its
  best-run numbers with n/a deltas. Done in 0.88.0.
  Next: the same per-op ops/sec and p99 delta table in the
  overall `--best-worst` output — each backend's best-vs-worst
  section also carries one row per op that ran, with the best
  and worst runs' ops/sec and p99 and the percentage change of
  each, in the Markdown comparison and under `per_op_deltas`
  on each best-worst-JSON backend entry, built from the same
  shared helper the `--trend` output uses for the same
  overall table, so the JSON and Markdown views cannot
  disagree and a backend whose throughput swung also shows
  which op moved, not just its tail; a backend recorded in
  only one run, or one with no usable per-op numbers on either
  side, carries no table — the histogram comparison note
  already names the reason — and an op the worst run never ran
  carries its best-run numbers with n/a deltas. Done in
  0.89.0.
  Next: the same per-op ops/sec and p99 delta table in the
  repeat-run section — the fastest-vs-slowest comparison also
  carries one row per op that ran, with the fastest and
  slowest runs' ops/sec and p99 and the percentage change of
  each, in the Markdown repeat section and under
  `repeat.histogram_comparison.per_op_deltas` in JSON, built
  from the same shared helper the `--compare` output uses for
  a whole run's table, so the JSON and Markdown views cannot
  disagree and a noisy repeat run shows which op's throughput
  moved, not just its tail; each sweep step's repeat block
  carries the same table for that step's fastest and slowest
  runs, from the same shared helper, so a noisy step shows
  which op moved too. A single repeat run, or runs whose
  ops/sec are all identical, carries no table — the note
  already names the reason — and an op the slowest run never
  ran carries its fastest-run numbers with n/a deltas; the
  table needs only the runs' per-op stats, not their
  histograms, so it still renders when the histogram
  comparison is unavailable. Done in 0.90.0.
  Next: the per-op delta tables' column headers name the
  sides they actually compare — the `--trend` tables read
  "Ops/sec last" / "Ops/sec first" and "p99 last" / "p99
  first", and the `--best-worst` tables read "Ops/sec best" /
  "Ops/sec worst" and "p99 best" / "p99 worst" — instead of
  reusing the compare view's "now"/"prev" defaults, which
  mislabelled the columns under headings that already said
  "(first → last)" and "(best vs worst)"; the shared helper
  already took the labels, so the four history-view call
  sites now pass their own, and the compare and repeat views
  keep "now"/"prev" and "fastest"/"slowest" exactly as
  before. The JSON rows carry no labels and are unchanged.
  Done in 0.91.0.
  Next: a per-op Errors column in the Per-operation stats table —
  each op's failed attempts from the runner's `errors_by_op`,
  carried on the op's `per_op_summary` entry, so the Markdown
  table, the JSON report's `per_op` and the history record all
  show which op failed instead of only the run's total error
  count; the overall results table already had an Errors column,
  but a run with errors never said which op they came from. An
  op that never failed shows 0, an op with no successful samples
  is left out like before, and a repeated run shows its
  representative run's per-op errors, the same run its
  mean/p50/p95 come from. History records written before 0.92.0
  carry no per-op `errors` key, and readers treat a missing key
  as 0. Done in 0.92.0.
  Next: the same per-op error counts in the `--compare` per-op
  delta tables — one Errors column per side, so a comparison
  shows whether the op that got slower also started failing.
  Done in 0.93.0: the shared per-op delta rows now carry each
  side's per-op error count (`errors` for the current run,
  `baseline_errors` for the baseline — null when a side
  carries none, e.g. a baseline written before 0.92.0, or an
  op the baseline never ran), and the shared Markdown table
  renders an Errors column per side whenever the rows carry a
  count, so the `--compare`, `--trend` and `--best-worst`
  whole-run tables show them in both views from the same rows;
  sweep-step tables carry error counts since 0.95.0 (a step
  recorded before that carries none, so its side reads n/a)
  and the repeat tables carry them since 0.96.0 (a per-run
  summary built before that carries none, so its side reads
  n/a), so those tables render unchanged for older records.
  Next: an op whose attempts all failed still has no
  successful samples and is left out of the per-op tables
  entirely, so its errors are invisible per-op — carry
  error-only ops into `per_op_summary` with their error count
  and n/a latencies, so a run that fails every SET still says
  so per-op instead of only in the run's total. Done in
  0.94.0: an op with errors but no successful samples is
  carried in `per_op_summary` with 0 ops, 0 ops/sec, null
  latencies (n/a in Markdown, null in JSON — not a measured
  0 ms) and its error count, superseding the 0.92.0 rule that
  left such ops out; the Per-operation stats table, the JSON
  report's `per_op` and the history record all carry it, the
  `--compare` / `--trend` / `--best-worst` per-op delta tables
  still list it with a null p99 and null p99 delta (its
  ops/sec delta and both sides' error counts still compare),
  the per-op trend sections show 0 ops/sec with a "-" p99,
  and a repeated run carries a null median p99 for the op and
  no p99 spread for it. An op that never ran at all is still
  left out, and an error-only op has no latency shape, so it
  stays out of the per-op histograms and histogram
  comparisons. Sweep-step per-op tables are unchanged: a
  step's per-op numbers come from histogram buckets, so an
  op that failed every attempt in a step still has no
  per-op row there.
  Next: the same error-only-op visibility in the sweep-step
  per-op tables — carry the step's per-op error counts, so a
  step where an op failed every attempt still names that op
  per-op instead of only in the step's total. Done in 0.95.0:
  each sweep step carries its per-op error counts under
  `errors_by_op` (the representative run's when `--repeat`
  is above 1), recorded in the JSON report and the history
  record, and the shared step per-op numbers carry an
  error-only op with 0 ops/sec, a null p99, no histogram and
  its error count, so the `--compare`, `--trend` and
  `--best-worst` step per-op delta tables show the row with
  an Errors column per side, and the step's per-op best/worst
  picks can name it the worst op by ops/sec; a step recorded
  before 0.95.0 carries no counts and reads n/a on that side,
  an op that never ran in the step is still left out, and an
  error-only op stays out of the per-op histograms and
  histogram comparisons, like the main run since 0.94.0. A
  step where every op failed carries rows from the error
  counts alone, with no histograms to compare.
  Next: the same per-op error counts in the repeat-run
  per-op delta tables — per-run summaries record no per-op
  errors, so the repeat tables show no Errors columns;
  record each run's per-op error counts in its repeat
  summary, so a noisy repeat run shows whether the op that
  moved also started failing. Done in 0.96.0: each per-run
  summary carries its per-op error counts under
  `per_op[OP].errors` (the run's own counts, 0 for an op
  that never failed, and the count with null latencies for
  an op that failed every attempt), recorded in the JSON
  report under `results[].repeat.runs` and in each sweep
  step's `repeat.runs`, and the shared per-op delta rows
  carry each side's count, so the main repeat section's and
  each sweep-step repeat block's fastest-vs-slowest per-op
  delta tables show an Errors column per side, in both
  Markdown and JSON, from the same rows; a per-run summary
  built before 0.96.0 carries no count and reads n/a on
  that side, and the table needs only the runs' per-op
  stats, so it still renders when the histogram comparison
  is unavailable.
  Next: the same per-op error counts in the `--compare`
  histogram comparison tables — the per-op delta tables
  show whether the op that got slower also started failing,
  but the histogram comparison tables next to them show
  only the shape move; carry each side's per-op error
  count on every histogram comparison row, so a shape move
  that came with failures reads as one. Done in 0.97.0:
  the whole-run every-op and best/worst histogram
  comparison rows carry `errors_from` (the previous run)
  and `errors_to` (the current run) from the same per-op
  delta rows their p50/p99 come from, and the shared
  Markdown table renders an Errors column per side
  whenever the rows carry a count (n/a when a side
  carries none, e.g. a baseline written before 0.92.0);
  the sweep-step best/worst tables get them too, since
  they share the same builder and step delta rows carry
  errors since 0.95.0, while the trend, best/worst and
  repeat views' rows carry none and render unchanged.
  Next: the same per-op error counts in the sweep-step
  every-op histogram comparison tables, which are built
  from the steps' histogram buckets rather than the
  per-op delta rows and still show no error counts. Done
  in 0.98.0: the sweep-step every-op histogram comparison
  rows carry `errors_from` and `errors_to` from the steps'
  own per-op numbers — the same counts the step's per-op
  delta table shows, so the two tables cannot disagree —
  in the `--compare`, `--trend` and `--best-worst` views,
  in both Markdown and JSON, so a shape move that came
  with failures reads as one; a step recorded before
  0.95.0 carries no counts and reads n/a on that side, and
  an op that failed every attempt on both sides has no
  histogram and still has no row there, like the
  whole-run tables. The per-op best/worst comparison for
  one op in a step carries them too, from the same shared
  helper. The whole-run trend and best/worst histogram
  comparison rows still carry none.
  Next: the same per-op error counts in the repeat
  fastest-vs-slowest histogram comparison rows — the
  per-op delta tables there carry them since 0.96.0, but
  the histogram comparison rows built from the runs'
  histogram buckets still show no error counts. Done in
  0.99.0: the repeat fastest-vs-slowest histogram
  comparison rows carry `errors_from` (the slowest run)
  and `errors_to` (the fastest run) from the picked runs'
  own per-op entries — the same counts the repeat per-op
  delta table shows, so the two tables cannot disagree —
  in the main repeat section and each sweep-step repeat
  block, in both Markdown and JSON, and the per-op
  fastest-vs-slowest comparison for one op carries them
  too, from the same shared helpers; a per-run summary
  built before 0.96.0 carries no counts and reads n/a on
  that side, and an op that failed every attempt on both
  sides has no histogram and still has no row there, like
  the whole-run tables. The whole-run trend and best/worst
  histogram comparison rows still carry none.
  Next: the same per-op error counts in the whole-run
  trend and best/worst histogram comparison rows. Done in
  0.100.0: those rows carry `errors_from` and `errors_to`
  from the picked runs' own `per_op` entries — first to
  last in the trend, worst to best in best/worst, overall
  and in each per-op section — the same counts those
  views' per-op delta tables show, so the two tables
  cannot disagree, in both Markdown and JSON; a run
  recorded before 0.92.0 carries no counts and reads n/a
  on that side, an op that never ran on a side reads n/a
  there, an op that failed every attempt on one side
  still carries its count on the row the other side's
  histogram gives it, and an op that failed every attempt
  on both sides has no histogram and still has no row
  there, like the other tables. Every histogram
  comparison table now carries per-op error counts.
  Next: the run's total error count in the `--trend` runs
  table and the `--best-worst` overall table — history
  records carry it and `--show-history` shows it, but the
  trend and best/worst run tables show only ops/sec and
  p99, so a run that got faster while failing more reads
  as a pure win there. Done in 0.101.0: the trend runs table
  carries an Errors column and each trend-JSON run row the
  same count under `errors`, and the best/worst overall
  table carries an Errors row with the count under `errors`
  on the JSON best/worst picks, from the record's own
  `errors` field, so a run that got faster while failing
  more no longer reads as a pure win in either view; a
  record with no numeric count reads n/a (null in JSON),
  not a fabricated 0, and the per-op and sweep-step tables,
  which carry no run total, render unchanged.
  Next: the same total error count in the sweep-step trend
  runs tables and best/worst step tables — a step record
  carries no total, but its per-op counts under
  `errors_by_op` (since 0.95.0) sum to one, so a step that
  got faster while failing more reads the same way there;
  a step recorded before 0.95.0 carries no counts and reads
  n/a on that side. Done in 0.102.0: each sweep-step trend
  runs table carries an Errors column and each trend-JSON
  `sweep_trends` run row the same total under `errors`, and
  each best/worst step table carries an Errors row with the
  total under `errors` on the JSON step picks (so the trend
  JSON's `sweeps` section carries it too), summed from the
  step's per-op counts, so a step that got faster while
  failing more no longer reads as a pure win there either; a
  step recorded before 0.95.0, or one whose counts are not
  all numbers, reads n/a (null in JSON), not a fabricated 0,
  and an empty count mapping reads 0.
  Next: the same error count in the overall per-op trend
  runs tables and per-op best/worst tables — each run's
  per-op entry carries that op's count since 0.92.0, but
  those tables show only ops/sec and p99, so an op that got
  faster while failing more still reads as a pure win there
  (each sweep step's per-op tables already show it); a run
  recorded before 0.92.0 carries no count and reads n/a on
  that side. Done in 0.103.0: each overall per-op trend runs
  table carries an Errors column and each trend-JSON
  `per_op` run row the same count under `errors`, and each
  per-op best/worst table — the trend sections' embedded
  picks and the standalone best/worst view alike — carries
  an Errors row with the count under `errors` on the JSON
  picks, from the run's own `per_op` entry, so an op that
  got faster while failing more no longer reads as a pure
  win there either; a run recorded before 0.92.0 reads n/a
  (null in JSON), not a fabricated 0.
  Next: the same error count in the sweep-step repeat runs
  table — each repeat run summary carries its total under
  `errors` and the JSON report shows it under the step's
  `repeat.runs`, and the main run's repeat table already
  carries an Errors column, but the per-step repeat block's
  table shows only ops/sec and p99, so a step run that got
  faster while failing more reads as a pure win there; a
  repeat run with no numeric count reads n/a on that side.
  Done in 0.104.0: each per-step repeat runs table carries
  an Errors column with that run's total, and each JSON
  step's `repeat.runs` entry carries the same count under
  `errors`, so a step run that got faster while failing
  more no longer reads as a pure win there either; a run
  summary with no numeric count reads n/a (null in JSON),
  not a fabricated 0, and rendering leaves the result's
  own summaries untouched.
  Next: the same total error count in the sweep summary
  tables themselves — each step carries its per-op counts
  under `errors_by_op` (since 0.95.0), which sum to a
  total, but the keyspace, client, value-size, pipeline
  and mix tables show only ops/sec and p99, so a step that
  got faster while failing more still reads as a pure win
  at the top level; a step recorded before 0.95.0, or one
  whose counts are not all numbers, reads n/a on that
  side, and with `--repeat` the count is the representative
  run's, like `errors_by_op` itself, while the per-step
  repeat table shows every run's. Done in 0.105.0: each
  sweep summary table (keyspace, client, value-size,
  pipeline and mix) carries an Errors column with the
  step's total, and each JSON sweep step the same total
  under `errors`, summed from its per-op counts, so a step
  that got faster while failing more no longer reads as a
  pure win at the top level either; a step with no usable
  counts reads n/a (null in JSON), not a fabricated 0, an
  empty count mapping reads 0, and rendering leaves the
  result's own sweep entries untouched.
  Next: the same total error count in the sweep-step
  comparison tables — each step's current and baseline
  entries carry per-op counts under `errors_by_op` (since
  0.95.0) which sum to a total per side, and the summary
  tables now show it, but the `--compare-file` /
  `--compare-history` sweep tables show only ops/sec and
  p99 per side, so a step that got faster than the
  baseline while failing more still reads as a pure win
  there; a side recorded before 0.95.0, or one whose
  counts are not all numbers, reads n/a on that side.
  Done in 0.106.0: each sweep-step comparison table carries
  Errors now/prev columns with each side's total, and each
  JSON comparison row the same totals under `errors` /
  `baseline_errors`, summed from that side's per-op counts,
  so a step that got faster than the baseline while failing
  more no longer reads as a pure win there either; a side
  with no usable counts reads n/a (null in JSON), not a
  fabricated 0, an empty count mapping reads 0, a step the
  baseline never ran keeps its current total with baseline
  n/a, and a comparison row built before 0.106.0 renders
  n/a on both sides.
  Next: the same total error count in the main comparison
  table — each comparison entry already carries this run's
  total under `errors` and the baseline's under
  `baseline_errors`, and the per-op, histogram and
  sweep-step tables now show their counts, but the
  top-level backend table shows only ops/sec, p99 and the
  verdict, so a backend that got faster than the baseline
  while failing more still reads as a pure win at the top
  level; a baseline with no numeric count reads n/a on
  that side. Done in 0.107.0: the main comparison table
  carries Errors now/prev columns before the verdict, from
  the same `errors` / `baseline_errors` totals the JSON
  entry carries, so a backend that got faster than the
  baseline while failing more no longer reads as a pure win
  at the top level either; a baseline with no numeric count
  (recorded before error tracking, or a hand-made count
  that is not a number) reads n/a (null in JSON), not a
  fabricated 0, and an entry built before 0.107.0 renders
  n/a on both sides.
  Next: the same totals on the CLI verdict line — the
  comparison table and JSON now show each side's total
  error count, but the one-line verdict printed to stdout
  (`format_verdict`) shows only the ops/sec and p99
  changes, so a terminal-only run that got faster while
  failing more still reads as a pure win there; a side
  with no numeric count reads n/a on that side.
  Done in 0.108.0: the CLI verdict line carries
  `errors now N, prev M` after the ops/sec and p99
  changes (before the threshold note on a regression
  line), from the same `errors` / `baseline_errors`
  totals and the same formatting helper as the Markdown
  main table, so the terminal line cannot disagree with
  the reports; a side with no numeric count (recorded
  before error tracking, a hand-made count that is not
  a number, or an entry built before the totals were
  kept) reads n/a on that side, not a fabricated 0, and
  the totals do not change the verdict or the regression
  gate, which still judge ops/sec and p99 alone.
  Next: the same total error count on the CLI sweep
  lines — each sweep summary table and JSON step now
  carries the step's total, but the per-step lines
  printed to stdout during a sweep (keyspace, client,
  value-size, pipeline and mix) show only ops/sec and
  p99, so a terminal-only sweep step that got faster
  while failing more still reads as a pure win there;
  a step with no usable counts reads n/a on that line.
  Done in 0.109.0: every per-step sweep line printed to
  stdout (keyspace, client, value-size, pipeline and
  mix) carries `errors N` after the ops/sec and p99,
  summed from the step's per-op counts by the same
  helper the Markdown sweep summary table and the JSON
  step's `errors` use and formatted by the same helper,
  so the terminal line cannot disagree with the
  reports; a step with no usable counts reads n/a, not
  a fabricated 0, an empty count mapping reads 0, and
  with `--repeat` the median note stays on the ops/sec
  and p99, before the total, which is the
  representative run's like the reports', not a median.
  Next: the raw total error count in the SLO views —
  each SLO entry and its Markdown table and CLI verdict
  line show the error rate against its limit but not
  how many errors that rate was, so 1 error in 10 ops
  and 1,000 in 10,000 read the same there; carry each
  backend's (and breaching op's) total under `errors`
  in JSON, an Errors column in the Markdown table and
  `errors N` on the verdict line, n/a for an entry
  built before the total was kept, without changing
  the gate, which still judges the rate alone.
  Done in 0.110.0: each SLO entry carries its backend's
  raw total under `errors` in JSON and each per-op entry
  its op's, both Markdown SLO tables carry an Errors
  column from the same totals, and the CLI verdict line
  carries `errors N` for the backend and for each
  breaching op, so the same rate at a different scale no
  longer reads the same there; an entry built before the
  total was kept (or a hand-made count that is not a
  number) reads n/a in Markdown and on the verdict line,
  not a fabricated 0, and the gate still judges the
  rate alone.
  Next: an errors column in the per-second CSV export —
  each row carries that second's ops, mean/max latency
  and per-op op counts but not how many ops failed in
  that second, so a stall second that was also a failure
  second reads as pure slowness in a plot; record error
  completion times like the per-op completion times and
  carry the per-second count, 0 for a second (or a run
  recorded before error times were kept) with none.
  Done in 0.111.0: the runner records each failed op's
  completion time (a whole-batch failure stamps every op
  in the batch, warmup failures are discarded with the
  rest of warmup), and the CSV's last column, `errors`,
  carries that second's failed-op count after the per-op
  columns so existing column positions do not move; a
  recorded run with no failures reads a real 0, a result
  built before error times were kept (or with unusable
  hand-made times) reads n/a in every row rather than a
  fabricated 0, and errors after the last successful op
  — or in a run where nothing succeeded — extend the
  rows instead of being dropped, so the column sums to
  the run's error total.
  Next: the same per-second error counts in the reports'
  latency-over-time views — the Markdown table and the
  JSON `time_series` buckets still carry only ops and
  mean/max latency per second, so a failure second reads
  as pure slowness there even though the CSV now names
  it; carry `errors` on each bucket and an Errors column
  in the table from the same recorded error times, n/a
  (null in JSON) for a result built before they were
  kept.
  Done in 0.112.0: one shared helper builds the buckets
  for the JSON `time_series`, the Markdown table's new
  last Errors column and the CSV export, so the three
  views cannot disagree; errors after the last
  successful op — or in a run where nothing succeeded —
  extend the buckets/rows instead of being dropped, a
  recorded run with no failures reads a real 0, and a
  result built before error times were kept (or with
  unusable hand-made times) reads null in JSON and n/a
  in Markdown, not a fabricated 0.
  Done in 0.113.0: the runner records error completion
  times by op (a whole-batch failure stamps every op in
  the batch by op, warmup failures are discarded with the
  rest of warmup), and the shared bucket helper carries
  the split as `errors_by_op` on each JSON `time_series`
  bucket, one `SET errors`-style column per op that ran
  or failed in the Markdown table, and `set_errors`-style
  columns after `errors` in the CSV, next to the per-op
  op counts; the split sums to each second's total, an op
  that failed every attempt still gets its column, a
  recorded clean run reads a real 0, and a result built
  before error times were kept by op (or with unusable
  hand-made times) reads null in JSON and n/a in Markdown
  and CSV, not fabricated 0s, while its total counts
  still show.
  Done in 0.114.0: the runner records error completion
  times by client (one entry per client, empty for a
  client that failed nothing; warmup failures are
  discarded with the rest of warmup), and the shared
  bucket helper carries the split as `errors_by_client`
  (client indices as strings) on each JSON `time_series`
  bucket, one `Client 0 errors`-style column per client
  that ran or failed in the Markdown table, and
  `client_0_errors`-style columns after the per-op error
  columns in the CSV; the split sums to each second's
  total, a client that failed every attempt still gets
  its column, a recorded clean client reads a real 0,
  and a result built before error times were kept by
  client (or with unusable hand-made times) reads null
  in JSON and n/a in Markdown and CSV, not fabricated
  0s, while its total and per-op counts still show.
  Done in 0.115.0: the runner records successful
  completion times by client (one entry per client, empty
  for a client that completed nothing; warmup completions
  are discarded with the rest of warmup), and the shared
  bucket helper carries the split as `ops_by_client`
  (client indices as strings) on each JSON `time_series`
  bucket, one `Client 0 ops`-style column per client that
  ran or failed in the Markdown table, and
  `client_0_ops`-style columns after the per-client error
  columns in the CSV, so existing column positions do not
  move; the split sums to each second's Ops, a client that
  failed every attempt still gets its column reading a
  real 0 (including in error-only seconds past the last
  successful op), and a result built before completion
  times were kept by client (or with unusable hand-made
  times) reads null in JSON and n/a in Markdown and CSV,
  not fabricated 0s, while its other splits still show.
  Done in 0.116.0: the shared bucket helper carries the
  per-op successful-op split as `ops_by_op` on each JSON
  `time_series` bucket and one `SET ops`-style column per
  op that ran or failed at the end of the Markdown table
  (so existing column positions do not move), from the
  per-op completion times already recorded — now dense
  (every recorded op counts in every second) and judged
  like the other splits: a result built before completion
  times were kept by op (or with unusable hand-made times)
  reads null in JSON and n/a in Markdown, not fabricated
  0s, while its other splits still show. The CSV's
  `set_ops`-style columns now read from the same buckets,
  so the three views cannot disagree: they cover every op
  that ran or failed (an op that failed every attempt
  reads a real 0 there too, including in error-only
  seconds past the last successful op) and read n/a for a
  result built before per-op completion times were kept,
  where they previously read a fabricated 0.
  Done in 0.117.0: the shared bucket helper carries
  each op's per-second mean latency as `mean_ms_by_op`
  on each JSON `time_series` bucket, one `SET mean
  (ms)`-style column per op that ran or failed at the
  end of the Markdown table (so existing column
  positions do not move), and `set_mean_ms`-style
  columns at the end of the CSV, from the per-op
  latencies parallel to the per-op completion times;
  weighting each op's mean by its `ops_by_op` count
  reproduces the bucket's overall mean, a recorded op
  that completed nothing in a second reads null/n/a
  there (not 0.000 — including an op that failed every
  attempt, and error-only seconds past the last
  successful op), and a result built before per-op
  completion times were kept, or whose per-op latencies
  do not line up with its per-op times (missing, short,
  long, or samples for an op with no times), reads
  null/n/a in the mean split while its counts still
  show.
  Done in 0.118.0: the shared bucket helper carries
  each client's per-second mean latency as
  `mean_ms_by_client` (client indices as strings) on
  each JSON `time_series` bucket, one `Client 0 mean
  (ms)`-style column per client that ran or failed at
  the end of the Markdown table (so existing column
  positions do not move), and `client_0_mean_ms`-style
  columns at the end of the CSV, from the per-client
  latencies parallel to the per-client completion
  times; weighting each client's mean by its
  `ops_by_client` count reproduces the bucket's overall
  mean, a recorded client that completed nothing in a
  second reads null/n/a there (not 0.000 — including a
  client that failed every attempt, and error-only
  seconds past the last successful op), and a result
  built before per-client completion times were kept,
  or whose per-client latencies do not line up with
  its per-client times (missing, short, long, or
  samples for a client with no times), reads null/n/a
  in the mean split while its counts still show.
  Done in 0.119.0: the shared bucket helper carries
  each op's per-second max latency as `max_ms_by_op`
  on each JSON `time_series` bucket, one `SET max
  (ms)`-style column per op that ran or failed at the
  end of the Markdown table (so existing column
  positions do not move), and `set_max_ms`-style
  columns at the end of the CSV, from the per-op
  latencies parallel to the per-op completion times;
  the largest per-op max reproduces the bucket's
  overall max, a recorded op that completed nothing
  in a second reads null/n/a there (not 0.000 —
  including an op that failed every attempt, and
  error-only seconds past the last successful op), and
  a result built before per-op completion times were
  kept, or whose per-op latencies do not line up with
  its per-op times (missing, short, long, or samples
  for an op with no times), reads null/n/a in the max
  split while its counts still show.
  Done in 0.120.0: the shared bucket helper carries
  each client's per-second max latency as
  `max_ms_by_client` (client indices as strings) on
  each JSON `time_series` bucket, one `Client 0 max
  (ms)`-style column per client that ran or failed at
  the end of the Markdown table (so existing column
  positions do not move), and `client_0_max_ms`-style
  columns at the end of the CSV, from the per-client
  latencies parallel to the per-client completion
  times; the largest per-client max reproduces the
  bucket's overall max, a recorded client that
  completed nothing in a second reads null/n/a there
  (not 0.000 — including a client that failed every
  attempt, and error-only seconds past the last
  successful op), and a result built before per-client
  completion times were kept, or whose per-client
  latencies do not line up with its per-client times
  (missing, short, long, or samples for a client with
  no times), reads null/n/a in the max split while its
  counts still show.
  Done in 0.121.0: overall per-second p99 latency —
  each JSON `time_series` bucket carries `p99_ms` (that
  second's nearest-rank p99 from the same per-second
  samples as its mean/max, 0.0 in a second with no ops,
  like mean/max — including error-only seconds past the
  last successful op), a final `p99 (ms)` column at the
  end of the Markdown table, and a final `p99_ms` column
  at the end of the CSV, so one outlier and a broadly
  slow second no longer read the same.
  Done in 0.122.0: per-op per-second p99 latency —
  the shared bucket helper carries each op's
  nearest-rank p99 as `p99_ms_by_op` on each JSON
  `time_series` bucket, one `SET p99 (ms)`-style column
  per op that ran or failed after the overall p99
  column in the Markdown table (so existing column
  positions do not move), and `set_p99_ms`-style
  columns after `p99_ms` in the CSV, from the per-op
  latencies parallel to the per-op completion times; a
  recorded op that completed nothing in a second reads
  null/n/a there (not 0.000 — including an op that
  failed every attempt, and error-only seconds past
  the last successful op), and a result built before
  per-op completion times were kept, or whose per-op
  latencies do not line up with its per-op times
  (missing, short, long, or samples for an op with no
  times), reads null/n/a in the p99 split while its
  counts still show, so which op was broadly slow in a
  second no longer reads as uniform slowness.
  Done in 0.123.0: per-client per-second p99 latency —
  the shared bucket helper carries each client's
  nearest-rank p99 as `p99_ms_by_client` (client
  indices as strings) on each JSON `time_series`
  bucket, one `Client 0 p99 (ms)`-style column per
  client that ran or failed after the per-op p99
  columns in the Markdown table (so existing column
  positions do not move), and `client_0_p99_ms`-style
  columns after the per-op p99 columns in the CSV,
  from the per-client latencies parallel to the
  per-client completion times; a recorded client that
  completed nothing in a second reads null/n/a there
  (not 0.000 — including a client that failed every
  attempt, and error-only seconds past the last
  successful op), and a result built before per-client
  completion times were kept, or whose per-client
  latencies do not line up with its per-client times
  (missing, short, long, or samples for a client with
  no times), reads null/n/a in the p99 split while its
  counts still show, so which client was broadly slow
  in a second no longer reads as uniform slowness.
  Done in 0.124.0: overall per-second p95 latency —
  each JSON `time_series` bucket carries `p95_ms` (that
  second's nearest-rank p95 from the same per-second
  samples as its mean/max/p99, 0.0 in a second with no
  ops, like mean/max/p99 — including error-only seconds
  past the last successful op), a final `p95 (ms)`
  column at the end of the Markdown table, and a final
  `p95_ms` column at the end of the CSV, so the shape
  between the mean and the p99 reads per second too.
  Done in 0.125.0: per-op per-second p95 latency —
  `p95_ms_by_op` on each JSON `time_series` bucket
  (nearest-rank, from the per-op latencies parallel to
  the per-op completion times), per-op p95 columns after
  the overall p95 in the Markdown table, and
  `set_p95_ms`-style columns after `p95_ms` in the CSV,
  appended so existing positions do not move; null/n/a
  for an op that completed nothing that second and for a
  result whose per-op latencies do not line up with its
  per-op times.
  Done in 0.126.0: per-client per-second p95 latency —
  `p95_ms_by_client` (client indices as strings) on each
  JSON `time_series` bucket (nearest-rank, from the
  per-client latencies parallel to the per-client
  completion times), per-client p95 columns after the
  per-op p95 columns in the Markdown table, and
  `client_0_p95_ms`-style columns after the per-op p95
  columns in the CSV, appended so existing positions do
  not move; null/n/a for a client that completed nothing
  that second and for a result whose per-client
  latencies do not line up with its per-client times.
  Done in 0.127.0: overall per-second p50 latency —
  each JSON `time_series` bucket carries `p50_ms` (that
  second's nearest-rank p50 from the same per-second
  samples as its mean/max/p99/p95, 0.0 in a second with
  no ops, like mean/max/p99/p95 — including error-only
  seconds past the last successful op), a final
  `p50 (ms)` column at the end of the Markdown table,
  and a final `p50_ms` column at the end of the CSV, so
  the typical op reads apart from the tail per second
  too.
  Done in 0.128.0: per-op per-second p50 latency —
  `p50_ms_by_op` on each JSON `time_series` bucket
  (nearest-rank, from the per-op latencies parallel to
  the per-op completion times), per-op p50 columns after
  the overall p50 in the Markdown table, and
  `set_p50_ms`-style columns after `p50_ms` in the CSV,
  appended so existing positions do not move; null/n/a
  for an op that completed nothing that second and for a
  result whose per-op latencies do not line up with its
  per-op times.
  Done in 0.129.0: per-client per-second p50 latency —
  `p50_ms_by_client` (client indices as strings) on each
  JSON `time_series` bucket (nearest-rank, from the
  per-client latencies parallel to the per-client
  completion times), per-client p50 columns after the
  per-op p50 columns in the Markdown table, and
  `client_0_p50_ms`-style columns after the per-op p50
  columns in the CSV, appended so existing positions do
  not move; null/n/a for a client that completed nothing
  that second and for a result whose per-client
  latencies do not line up with its per-client times.
  Done in 0.130.0: overall per-second min latency —
  each JSON `time_series` bucket carries `min_ms` (that
  second's fastest op from the same per-second samples
  as its mean/max/p99/p95/p50, 0.0 in a second with no
  ops, like mean/max/p99/p95/p50 — including error-only
  seconds past the last successful op), a final
  `min (ms)` column at the end of the Markdown table,
  and a final `min_ms` column at the end of the CSV,
  appended so existing positions do not move, so the
  fastest op in a second reads apart from the typical
  op and the tail.
  Done in 0.131.0: per-op per-second min latency —
  `min_ms_by_op` on each JSON `time_series` bucket
  (from the per-op latencies parallel to the per-op
  completion times; the smallest per-op min is the
  bucket's overall `min_ms`), per-op min columns after
  the overall min in the Markdown table, and
  `set_min_ms`-style columns after `min_ms` in the CSV,
  appended so existing positions do not move; null/n/a
  for an op that completed nothing that second and for
  a result whose per-op latencies do not line up with
  its per-op times, so which op's fastest latency
  moved does not read as uniform speed.
  Done in 0.132.0: per-client per-second min latency —
  `min_ms_by_client` (client indices as strings) on each
  JSON `time_series` bucket (from the per-client
  latencies parallel to the per-client completion
  times; the smallest per-client min is the bucket's
  overall `min_ms`), per-client min columns after the
  per-op min columns in the Markdown table, and
  `client_0_min_ms`-style columns after the per-op min
  columns in the CSV, appended so existing positions do
  not move; null/n/a for a client that completed nothing
  that second and for a result whose per-client
  latencies do not line up with its per-client times, so
  which client's fastest latency moved does not read as
  uniform speed.
  Done in 0.133.0: overall per-second latency spread —
  each JSON `time_series` bucket carries `spread_ms`
  (that second's max minus min from the same per-second
  samples as its mean/max/p99/p95/p50/min, 0.0 in a
  second with no ops, like mean/max/p99/p95/p50/min —
  including error-only seconds past the last successful
  op), a final `spread (ms)` column at the end of the
  Markdown table, and a final `spread_ms` column at
  the end of the CSV, appended so existing positions
  do not move, so a second whose floor and ceiling
  pulled apart reads apart from one that merely
  shifted.
  Done in 0.134.0: per-op per-second latency spread —
  `spread_ms_by_op` on each JSON `time_series` bucket
  (from the per-op latencies parallel to the per-op
  completion times; each is that op's max minus min
  that second), per-op spread columns after the overall
  spread in the Markdown table, and
  `set_spread_ms`-style columns after `spread_ms` in
  the CSV, appended so existing positions do not move;
  null/n/a for an op that completed nothing that second
  and for a result whose per-op latencies do not line
  up with its per-op times, so which op's floor and
  ceiling pulled apart does not read as uniform
  widening.
  Done in 0.135.0: per-client per-second latency
  spread — `spread_ms_by_client` (client indices as
  strings) on each JSON `time_series` bucket (from the
  per-client latencies parallel to the per-client
  completion times; each is that client's max minus min
  that second), per-client spread columns after the
  per-op spread columns in the Markdown table, and
  `client_0_spread_ms`-style columns after the per-op
  spread columns in the CSV, appended so existing
  positions do not move; null/n/a for a client that
  completed nothing that second and for a result whose
  per-client latencies do not line up with its
  per-client times, so which client's floor and ceiling
  pulled apart does not read as uniform widening.
  Done in 0.136.0: overall per-second latency standard
  deviation — each JSON `time_series` bucket carries
  `stddev_ms` (population standard deviation around
  that second's mean, from the same per-second samples
  as mean/max/p99/p95/p50/min/spread, 0.0 in a second
  with no ops, like mean/max/p99/p95/p50/min/spread —
  including error-only seconds past the last successful
  op; null/n/a for a bucket built before stddev was
  kept whose max differs from its min, where it cannot
  be derived), a final `stddev (ms)` column at the end
  of the Markdown table, and a final `stddev_ms` column
  at the end of the CSV, appended so existing positions
  do not move, so a second whose samples scatter around
  the mean reads apart from one with a single outlier
  stretching the spread.
  Done in 0.137.0: per-op per-second latency standard
  deviation — `stddev_ms_by_op` on each JSON
  `time_series` bucket (from the per-op latencies
  parallel to the per-op completion times; each is the
  population standard deviation around that op's mean
  that second), per-op stddev columns after the overall
  stddev in the Markdown table, and
  `set_stddev_ms`-style columns after `stddev_ms` in
  the CSV, appended so existing positions do not move;
  null/n/a for an op that completed nothing that second
  and for a result whose per-op latencies do not line
  up with its per-op times, so which op's samples
  scatter does not read as uniform jitter.
  Done in 0.138.0: per-client per-second latency
  standard deviation — `stddev_ms_by_client` (client
  indices as strings) on each JSON `time_series` bucket
  (from the per-client latencies parallel to the
  per-client completion times; each is the population
  standard deviation around that client's mean that
  second), per-client stddev columns after the per-op
  stddev columns in the Markdown table, and
  `client_0_stddev_ms`-style columns after the per-op
  stddev columns in the CSV, appended so existing
  positions do not move; null/n/a for a client that
  completed nothing that second and for a result whose
  per-client latencies do not line up with its
  per-client times, so which client's samples scatter
  does not read as uniform jitter.
  Done in 0.139.0: overall per-second p90 latency —
  each JSON `time_series` bucket carries `p90_ms` (that
  second's nearest-rank p90 from the same per-second
  samples as mean/max/p99/p95/p50/min/spread/stddev,
  0.0 in a second with no ops, like
  mean/max/p99/p95/p50/min/spread/stddev — including
  error-only seconds past the last successful op; null
  for a bucket built before p90 was kept whose max
  differs from its min, where it cannot be derived), a
  final `p90 (ms)` column at the end of the Markdown
  table, and a final `p90_ms` column at the end of the
  CSV, appended so existing positions do not move, so
  the shape between the p50 and the p95 reads per
  second too.
  Done in 0.140.0: per-op per-second p90 latency —
  `p90_ms_by_op` on each JSON `time_series` bucket
  (nearest-rank from the per-op latencies parallel to
  the per-op completion times), per-op p90 columns
  after the overall p90 in the Markdown table, and
  `set_p90_ms`-style columns after `p90_ms` in the CSV,
  appended so existing positions do not move; null/n/a
  for an op that completed nothing that second and for
  a result whose per-op latencies do not line up with
  its per-op times, so which op's shape between the
  p50 and the p95 moved does not read as uniform.
  Done in 0.141.0: per-client per-second p90 latency
  — `p90_ms_by_client` (client indices as strings) on
  each JSON `time_series` bucket (nearest-rank from
  the per-client latencies parallel to the per-client
  completion times), per-client p90 columns after the
  per-op p90 columns in the Markdown table, and
  `client_0_p90_ms`-style columns after the per-op
  p90 columns in the CSV, appended so existing
  positions do not move; null/n/a for a client that
  completed nothing that second and for a result whose
  per-client latencies do not line up with its
  per-client times, so which client's shape between
  the p50 and the p95 moved does not read as uniform.
  Done in 0.142.0: overall per-second p75 latency —
  each JSON `time_series` bucket carries `p75_ms`
  (that second's nearest-rank p75 from the same
  per-second samples as
  mean/max/p99/p95/p50/min/spread/stddev/p90, 0.0 in a
  second with no ops, like
  mean/max/p99/p95/p50/min/spread/stddev/p90 —
  including error-only seconds past the last
  successful op; null for a bucket built before p75
  was kept whose max differs from its min, where it
  cannot be derived), a final `p75 (ms)` column at
  the end of the Markdown table, and a final `p75_ms`
  column at the end of the CSV, appended so existing
  positions do not move, so the shape between the
  p50 and the p90 reads per second too.
  Done in 0.143.0: per-op per-second p75 latency —
  `p75_ms_by_op` on each JSON `time_series` bucket
  (nearest-rank from the per-op latencies parallel to
  the per-op completion times), per-op p75 columns
  after the overall p75 in the Markdown table, and
  `set_p75_ms`-style columns after `p75_ms` in the CSV,
  appended so existing positions do not move; null/n/a
  for an op that completed nothing that second and for
  a result whose per-op latencies do not line up with
  its per-op times, so which op's shape between the
  p50 and the p90 moved does not read as uniform.
  Done in 0.144.0: per-client per-second p75 latency
  — `p75_ms_by_client` (client indices as strings) on
  each JSON `time_series` bucket (nearest-rank from
  the per-client latencies parallel to the per-client
  completion times), per-client p75 columns after the
  per-op p75 columns in the Markdown table, and
  `client_0_p75_ms`-style columns after the per-op
  p75 columns in the CSV, appended so existing
  positions do not move; null/n/a for a client that
  completed nothing that second and for a result whose
  per-client latencies do not line up with its
  per-client times, so which client's shape between
  the p50 and the p90 moved does not read as uniform.
  Done in 0.145.0: overall per-second p25 latency —
  each JSON `time_series` bucket carries `p25_ms`
  (that second's nearest-rank p25 from the same
  per-second samples as
  mean/max/p99/p95/p50/min/spread/stddev/p90/p75, 0.0
  in a second with no ops, like
  mean/max/p99/p95/p50/min/spread/stddev/p90/p75 —
  including error-only seconds past the last
  successful op; null for a bucket built before p25
  was kept whose max differs from its min, where it
  cannot be derived), a final `p25 (ms)` column at
  the end of the Markdown table, and a final `p25_ms`
  column at the end of the CSV, appended so existing
  positions do not move, so the shape between the
  min and the p50 reads per second too.
  Done in 0.146.0: per-op per-second p25 latency —
  `p25_ms_by_op` on each JSON `time_series` bucket
  (nearest-rank from the per-op latencies parallel to
  the per-op completion times), per-op p25 columns
  after the overall p25 in the Markdown table, and
  `set_p25_ms`-style columns after `p25_ms` in the CSV,
  appended so existing positions do not move; null/n/a
  for an op that completed nothing that second and for
  a result whose per-op latencies do not line up with
  its per-op times, so which op's shape between the
  min and the p50 moved does not read as uniform.
  Done in 0.147.0: per-client per-second p25 latency
  — `p25_ms_by_client` (client indices as strings) on
  each JSON `time_series` bucket (nearest-rank from
  the per-client latencies parallel to the per-client
  completion times), per-client p25 columns after the
  per-op p25 columns in the Markdown table, and
  `client_0_p25_ms`-style columns after the per-op
  p25 columns in the CSV, appended so existing
  positions do not move; null/n/a for a client that
  completed nothing that second and for a result whose
  per-client latencies do not line up with its
  per-client times, so which client's shape between
  the min and the p50 moved does not read as uniform.
  Done in 0.148.0: overall per-second p10 latency —
  each JSON `time_series` bucket carries `p10_ms`
  (that second's nearest-rank p10 from the same
  per-second samples as
  mean/max/p99/p95/p50/min/spread/stddev/p90/p75/p25,
  0.0 in a second with no ops, like
  mean/max/p99/p95/p50/min/spread/stddev/p90/p75/p25 —
  including error-only seconds past the last
  successful op; null for a bucket built before p10
  was kept whose max differs from its min, where it
  cannot be derived), a final `p10 (ms)` column at
  the end of the Markdown table, and a final `p10_ms`
  column at the end of the CSV, appended so existing
  positions do not move, so the shape between the
  min and the p25 reads per second too.
  Done in 0.149.0: per-op per-second p10 latency —
  `p10_ms_by_op` on each JSON `time_series` bucket
  (nearest-rank from the per-op latencies parallel to
  the per-op completion times), per-op p10 columns
  after the overall p10 in the Markdown table, and
  `set_p10_ms`-style columns after `p10_ms` in the
  CSV, appended so existing positions do not move;
  null/n/a for an op that completed nothing that
  second and for a result whose per-op latencies do
  not line up with its per-op times, so which op's
  shape between the min and the p25 moved does not
  read as uniform.
  Done in 0.150.0: per-client per-second p10 latency
  — `p10_ms_by_client` (client indices as strings) on
  each JSON `time_series` bucket (nearest-rank from
  the per-client latencies parallel to the per-client
  completion times), per-client p10 columns after the
  per-op p10 columns in the Markdown table, and
  `client_0_p10_ms`-style columns after the per-op
  p10 columns in the CSV, appended so existing
  positions do not move; null/n/a for a client that
  completed nothing that second and for a result whose
  per-client latencies do not line up with its
  per-client times, so which client's shape between
  the min and the p25 moved does not read as uniform.
  Done in 0.151.0: overall per-second p5 latency — each JSON
  `time_series` bucket carries `p5_ms` (that second's
  nearest-rank p5 from the same per-second samples as
  mean/max/p99/p95/p50/min/spread/stddev/p90/p75/p25/p10,
  0.0 in a second with no ops, like
  mean/max/p99/p95/p50/min/spread/stddev/p90/p75/p25/p10
  — including error-only seconds past the last
  successful op; null for a bucket built before p5
  was kept whose max differs from its min, where it
  cannot be derived), a final `p5 (ms)` column at
  the end of the Markdown table, and a final `p5_ms`
  column at the end of the CSV, appended so existing
  positions do not move, so the shape between the
  min and the p10 reads per second too.
  Done in 0.152.0: per-op per-second p5 latency —
  `p5_ms_by_op` on each JSON `time_series` bucket
  (nearest-rank from the per-op latencies parallel to
  the per-op completion times), per-op p5 columns
  after the overall p5 in the Markdown table, and
  `set_p5_ms`-style columns after `p5_ms` in the CSV,
  appended so existing positions do not move;
  null/n/a for an op that completed nothing that
  second and for a result whose per-op latencies do
  not line up with its per-op times, so which op's
  shape between the min and the p10 moved does not
  read as uniform.
  Done in 0.153.0: per-client per-second p5 latency
  — `p5_ms_by_client` (client indices as strings) on
  each JSON `time_series` bucket (nearest-rank from
  the per-client latencies parallel to the per-client
  completion times), per-client p5 columns after the
  per-op p5 columns in the Markdown table, and
  `client_0_p5_ms`-style columns after the per-op
  p5 columns in the CSV, appended so existing
  positions do not move; null/n/a for a client that
  completed nothing that second and for a result whose
  per-client latencies do not line up with its
  per-client times, so which client's shape between
  the min and the p10 moved does not read as uniform.
  Done in 0.154.0: overall per-second p1 latency — each JSON
  `time_series` bucket carries `p1_ms` (that second's
  nearest-rank p1 from the same per-second samples as
  mean/max/p99/p95/p50/min/spread/stddev/p90/p75/p25/p10/p5,
  0.0 in a second with no ops, like
  mean/max/p99/p95/p50/min/spread/stddev/p90/p75/p25/p10/p5
  — including error-only seconds past the last
  successful op; null for a bucket built before p1
  was kept whose max differs from its min, where it
  cannot be derived), a final `p1 (ms)` column at
  the end of the Markdown table, and a final `p1_ms`
  column at the end of the CSV, appended so existing
  positions do not move, so the shape between the
  min and the p5 reads per second too.
  Done in 0.155.0: per-op per-second p1 latency —
  `p1_ms_by_op` on each JSON `time_series` bucket
  (nearest-rank from the per-op latencies parallel to
  the per-op completion times), per-op p1 columns
  after the overall p1 in the Markdown table, and
  `set_p1_ms`-style columns after `p1_ms` in the
  CSV, appended so existing positions do not move;
  null/n/a for an op that completed nothing that
  second and for a result whose per-op latencies do
  not line up with its per-op times, so which op's
  shape between the min and the p5 moved does not
  read as uniform.
  Done in 0.156.0: per-client per-second p1 latency —
  `p1_ms_by_client` (client indices as strings) on
  each JSON `time_series` bucket (nearest-rank from
  the per-client latencies parallel to the
  per-client completion times), per-client p1
  columns after the per-op p1 columns in the
  Markdown table, and `client_0_p1_ms`-style columns
  after the per-op p1 columns in the CSV, appended
  so existing positions do not move; null/n/a for a
  client that completed nothing that second and for
  a result whose per-client latencies do not line up
  with its per-client times, so which client's shape
  between the min and the p5 moved does not read as
  uniform.
  Done in 0.157.0: overall per-second p99.9 latency —
  each JSON `time_series` bucket carries `p99_9_ms`
  (that second's nearest-rank p99.9 from the same
  per-second samples, 0.0 in a second with no ops;
  null for a bucket built before p99.9 was kept whose
  max differs from its min, where it cannot be
  derived), a final `p99.9 (ms)` column at the end
  of the Markdown table, and a final `p99_9_ms`
  column at the end of the CSV, appended so existing
  positions do not move, so the shape between the
  p99 and the max reads per second too.
  Done in 0.158.0: per-op per-second p99.9 latency —
  `p99_9_ms_by_op` on each JSON `time_series` bucket
  (nearest-rank from the per-op latencies parallel to
  the per-op completion times), per-op p99.9 columns
  after the overall p99.9 in the Markdown table, and
  `set_p99_9_ms`-style columns after `p99_9_ms` in
  the CSV, appended so existing positions do not
  move; null/n/a for an op that completed nothing
  that second and for a result whose per-op latencies
  do not line up with its per-op times, so which op's
  shape between its p99 and its max moved does not
  read as uniform.
  Done in 0.159.0: per-client per-second p99.9 latency —
  `p99_9_ms_by_client` (client indices as strings) on
  each JSON `time_series` bucket (nearest-rank from
  the per-client latencies parallel to the per-client
  completion times), per-client p99.9 columns after
  the per-op p99.9 columns in the Markdown table, and
  `client_0_p99_9_ms`-style columns after the per-op
  p99.9 columns in the CSV, appended so existing
  positions do not move; null/n/a for a client that
  completed nothing that second and for a result
  whose per-client latencies do not line up with its
  per-client times, so which client's shape between
  its p99 and its max moved does not read as uniform.
  Done in 0.160.0: overall per-second p99.99 latency —
  each JSON `time_series` bucket carries `p99_99_ms`
  (that second's nearest-rank p99.99 from the same
  per-second samples, 0.0 in a second with no ops;
  null for a bucket built before p99.99 was kept whose
  max differs from its min, where it cannot be
  derived), a final `p99.99 (ms)` column at the end
  of the Markdown table, and a final `p99_99_ms`
  column at the end of the CSV, appended so existing
  positions do not move, so the shape between the
  p99.9 and the max reads per second too.
  Done in 0.161.0: per-op per-second p99.99 latency —
  `p99_99_ms_by_op` on each JSON `time_series` bucket
  (nearest-rank from the per-op latencies parallel to
  the per-op completion times), per-op p99.99 columns
  after the overall p99.99 in the Markdown table, and
  `set_p99_99_ms`-style columns after `p99_99_ms` in
  the CSV, appended so existing positions do not
  move; null/n/a for an op that completed nothing
  that second and for a result whose per-op latencies
  do not line up with its per-op times, so which op's
  shape between its p99.9 and its max moved does not
  read as uniform.
  Done in 0.162.0: per-client per-second p99.99
  latency —
  `p99_99_ms_by_client` (client indices as strings) on
  each JSON `time_series` bucket (nearest-rank from
  the per-client latencies parallel to the per-client
  completion times), per-client p99.99 columns after
  the per-op p99.99 columns in the Markdown table, and
  `client_0_p99_99_ms`-style columns after the per-op
  p99.99 columns in the CSV, appended so existing
  positions do not move; null/n/a for a client that
  completed nothing that second and for a result
  whose per-client latencies do not line up with its
  per-client times, so which client's shape between
  its p99.9 and its max moved does not read as
  uniform.
  Done in 0.163.0: overall per-second p99.999
  latency — each JSON `time_series` bucket carries
  `p99_999_ms` (that second's nearest-rank p99.999
  from the same per-second samples, 0.0 in a second
  with no ops; null for a bucket built before p99.999
  was kept whose max differs from its min, where it
  cannot be derived), a final `p99.999 (ms)` column at
  the end of the Markdown table, and a final
  `p99_999_ms` column at the end of the CSV, appended
  so existing positions do not move, so the shape
  between the p99.99 and the max reads per second too.
  Done in 0.164.0: per-op per-second p99.999 latency —
  `p99_999_ms_by_op` on each JSON `time_series` bucket
  (nearest-rank from the per-op latencies parallel to
  the per-op completion times), per-op p99.999 columns
  after the overall p99.999 in the Markdown table, and
  `set_p99_999_ms`-style columns after `p99_999_ms` in
  the CSV, appended so existing positions do not
  move; null/n/a for an op that completed nothing
  that second and for a result whose per-op latencies
  do not line up with its per-op times, so which op's
  shape between its p99.99 and its max moved does not
  read as uniform.
  Done in 0.165.0: per-client per-second p99.999
  latency —
  `p99_999_ms_by_client` (client indices as strings) on
  each JSON `time_series` bucket (nearest-rank from
  the per-client latencies parallel to the per-client
  completion times), per-client p99.999 columns after
  the per-op p99.999 columns in the Markdown table, and
  `client_0_p99_999_ms`-style columns after the per-op
  p99.999 columns in the CSV, appended so existing
  positions do not move; null/n/a for a client that
  completed nothing that second and for a result
  whose per-client latencies do not line up with its
  per-client times, so which client's shape between
  its p99.99 and its max moved does not read as
  uniform.
  Done in 0.166.0: overall per-second interquartile
  range — `iqr_ms` (p75 minus p25 from the same
  per-second samples) on each JSON `time_series`
  bucket, an `IQR (ms)` column after the per-client
  p99.999 columns in the Markdown table, and an
  `iqr_ms` column after the per-client p99.999
  columns in the CSV, appended so existing positions
  do not move; 0.0 in a second with no ops, derived
  from a legacy bucket's p75/p25 where both were
  kept, null/n/a for a bucket built before p75/p25
  were kept whose max differs from its min, so the
  middle half's width reads per second apart from
  the full spread.
  Done in 0.167.0: per-op per-second interquartile
  range — `iqr_ms_by_op` on each JSON `time_series`
  bucket (that op's p75 minus its p25 from the per-op
  latencies parallel to the per-op completion
  times), per-op IQR columns after the overall IQR
  in the Markdown table, and `set_iqr_ms`-style
  columns after `iqr_ms` in the CSV, appended so
  existing positions do not move; null/n/a for an op
  that completed nothing that second and for a result
  whose per-op latencies do not line up with its
  per-op times, so which op's middle half widened
  does not read as uniform.
  Done in 0.168.0: per-client per-second
  interquartile range —
  `iqr_ms_by_client` (client indices as strings) on
  each JSON `time_series` bucket (that client's p75
  minus its p25 from the per-client latencies
  parallel to the per-client completion times),
  per-client IQR columns after the per-op IQR
  columns in the Markdown table, and
  `client_0_iqr_ms`-style columns after the per-op
  IQR columns in the CSV, appended so existing
  positions do not move; null/n/a for a client that
  completed nothing that second and for a result
  whose per-client latencies do not line up with its
  per-client times, so which client's middle half
  widened does not read as uniform.
  Done in 0.169.0: overall per-second median absolute
  deviation — `mad_ms` (median of |latency - p50| from
  the same per-second samples) on each JSON
  `time_series` bucket, a `MAD (ms)` column after the
  per-client IQR columns in the Markdown table, and a
  `mad_ms` column after the per-client IQR columns in
  the CSV, appended so existing positions do not move;
  0.0 in a second with no ops, null/n/a for a bucket
  built before mad was kept whose max differs from its
  min, so a robust spread reads per second apart from
  stddev.
  Done in 0.170.0: per-op per-second median absolute
  deviation — `mad_ms_by_op` on each JSON
  `time_series` bucket (that op's median of
  |latency - its p50| from the per-op latencies
  parallel to the per-op completion times), per-op MAD
  columns after the overall MAD in the Markdown table,
  and `set_mad_ms`-style columns after `mad_ms` in the
  CSV, appended so existing positions do not move;
  null/n/a for an op that completed nothing that second
  and for a result whose per-op latencies do not line
  up with its per-op times, so which op's robust spread
  widened does not read as uniform.
  Done in 0.171.0: per-client per-second median
  absolute deviation — `mad_ms_by_client` (client
  indices as strings) on each JSON `time_series`
  bucket (that client's median of |latency - its p50|
  from the per-client latencies parallel to the
  per-client completion times), per-client MAD columns
  after the per-op MAD columns in the Markdown table,
  and `client_0_mad_ms`-style columns after the per-op
  MAD columns in the CSV, appended so existing
  positions do not move; null/n/a for a client that
  completed nothing that second and for a result whose
  per-client latencies do not line up with its
  per-client times, so which client's robust spread
  widened does not read as uniform.
  Done in 0.172.0: overall per-second geometric mean
  latency — `geomean_ms` (exp of the mean of log
  latencies from the same per-second samples) on each
  JSON `time_series` bucket, a `geomean (ms)` column
  after the per-client MAD columns in the Markdown
  table, and a `geomean_ms` column after the
  per-client MAD columns in the CSV, appended so
  existing positions do not move; 0.0 in a second
  with no ops, null/n/a for a bucket built before
  geomean was kept whose max differs from its min, so
  a multiplicative centre reads per second apart from
  the arithmetic mean.
  Done in 0.173.0: per-op per-second geometric mean
  latency — `geomean_ms_by_op` on each JSON
  `time_series` bucket (that op's exp of the mean of
  its log latencies from the per-op latencies
  parallel to the per-op completion times), per-op
  geomean columns after the overall geomean in the
  Markdown table, and `set_geomean_ms`-style columns
  after `geomean_ms` in the CSV, appended so existing
  positions do not move; null/n/a for an op that
  completed nothing that second and for a result
  whose per-op latencies do not line up with its
  per-op times, so which op's multiplicative centre
  moved does not read as uniform.
  Done in 0.174.0: per-client per-second geometric
  mean latency — `geomean_ms_by_client` (client
  indices as strings) on each JSON `time_series`
  bucket (that client's exp of the mean of its log
  latencies from the per-client latencies parallel to
  the per-client completion times), per-client geomean
  columns after the per-op geomean columns in the
  Markdown table, and `client_0_geomean_ms`-style
  columns after the per-op geomean columns in the
  CSV, appended so existing positions do not move;
  null/n/a for a client that completed nothing that
  second and for a result whose per-client latencies
  do not line up with its per-client times, so which
  client's multiplicative centre moved does not read
  as uniform.
  Done in 0.175.0: overall per-second harmonic mean
  latency — `harmonic_ms` (the reciprocal of the mean
  of the reciprocal latencies from the same per-second
  samples; 0.0 in a second with no ops or with a zero
  sample) on each JSON `time_series` bucket, a
  `harmonic (ms)` column after the per-client geomean
  columns in the Markdown table, and a `harmonic_ms`
  column after the per-client geomean columns in the
  CSV, appended so existing positions do not move;
  null/n/a for a bucket built before harmonic was kept
  whose max differs from its min, so a centre weighted
  toward the fastest ops reads per second apart from
  the arithmetic and geometric means.
  Done in 0.176.0: per-op per-second harmonic mean
  latency — `harmonic_ms_by_op` on each JSON
  `time_series` bucket (that op's reciprocal of the
  mean of its reciprocal latencies from the per-op
  latencies parallel to the per-op completion times;
  0.0 where a sample is 0), per-op harmonic columns
  after the overall harmonic column in the Markdown
  table, and `set_harmonic_ms`-style columns after
  `harmonic_ms` in the CSV, appended so existing
  positions do not move; null/n/a for an op that
  completed nothing that second and for a result whose
  per-op latencies do not line up with its per-op
  times, so which op's fastest-weighted centre moved
  does not read as uniform.
  Done in 0.177.0: per-client per-second harmonic
  mean latency — `harmonic_ms_by_client` (client
  indices as strings) on each JSON `time_series`
  bucket (that client's reciprocal of the mean of its
  reciprocal latencies from the per-client latencies
  parallel to the per-client completion times; 0.0
  where a sample is 0), per-client harmonic columns
  after the per-op harmonic columns in the Markdown
  table, and `client_0_harmonic_ms`-style columns
  after the per-op harmonic columns in the CSV,
  appended so existing positions do not move;
  null/n/a for a client that completed nothing that
  second and for a result whose per-client latencies
  do not line up with its per-client times, so which
  client's fastest-weighted centre moved does not
  read as uniform.
  Done in 0.178.0: overall per-second RMS (quadratic
  mean) latency — `rms_ms` (the square root of the
  mean of the squared latencies from the same
  per-second samples; 0.0 in a second with no ops) on
  each JSON `time_series` bucket, an `rms (ms)`
  column after the per-client harmonic columns in the
  Markdown table, and an `rms_ms` column after the
  per-client harmonic columns in the CSV, appended so
  existing positions do not move; null/n/a for a
  bucket built before rms was kept whose max differs
  from its min, so a centre weighted toward the
  slowest ops reads per second apart from the
  arithmetic, geometric and harmonic means.
  Done in 0.179.0: per-op per-second RMS (quadratic
  mean) latency — `rms_ms_by_op` on each JSON
  `time_series` bucket (that op's square root of the
  mean of its squared latencies from the per-op
  latencies parallel to the per-op completion times),
  per-op rms columns after the overall rms column in
  the Markdown table, and `set_rms_ms`-style columns
  after `rms_ms` in the CSV, appended so existing
  positions do not move; null/n/a for an op that
  completed nothing that second and for a result
  whose per-op latencies do not line up with its
  per-op times, so which op's slowest-weighted centre
  moved does not read as uniform.
  Done in 0.180.0: per-client per-second RMS
  (quadratic mean) latency — `rms_ms_by_client`
  (client indices as strings) on each JSON
  `time_series` bucket (that client's square root of
  the mean of its squared latencies from the
  per-client latencies parallel to the per-client
  completion times), per-client rms columns after
  the per-op rms columns in the Markdown table, and
  `client_0_rms_ms`-style columns after the per-op
  rms columns in the CSV, appended so existing
  positions do not move; null/n/a for a client that
  completed nothing that second and for a result
  whose per-client latencies do not line up with its
  per-client times, so which client's
  slowest-weighted centre moved does not read as
  uniform.
  Done in 0.181.0: overall per-second trimean
  latency — `trimean_ms` on each JSON `time_series`
  bucket ((p25 + 2*p50 + p75) / 4 of that second's
  latencies, a robust centre between the median and
  the quartiles), a trimean column after the
  per-client rms columns in the Markdown table, and
  a `trimean_ms` column after the per-client rms
  columns in the CSV, appended so existing positions
  do not move; 0.0 in a second with no ops, null/n/a
  for a bucket built before trimean was kept whose
  quartiles cannot be derived.
  Done in 0.182.0: per-op per-second trimean
  latency — `trimean_ms_by_op` on each JSON
  `time_series` bucket (that op's (p25 + 2*p50 + p75)
  / 4 from the per-op latencies parallel to the
  per-op completion times), per-op trimean columns
  after the overall trimean column in the Markdown
  table, and `set_trimean_ms`-style columns after
  `trimean_ms` in the CSV, appended so existing
  positions do not move; null/n/a for an op that
  completed nothing that second and for a result
  whose per-op latencies do not line up with its
  per-op times, so which op's robust centre moved
  does not read as uniform.
  Done in 0.183.0: per-client per-second trimean
  latency — `trimean_ms_by_client` (client indices
  as strings) on each JSON `time_series` bucket
  (that client's (p25 + 2*p50 + p75) / 4 from the
  per-client latencies parallel to the per-client
  completion times), per-client trimean columns
  after the per-op trimean columns in the Markdown
  table, and `client_0_trimean_ms`-style columns
  after the per-op trimean columns in the CSV,
  appended so existing positions do not move;
  null/n/a for a client that completed nothing that
  second and for a result whose per-client
  latencies do not line up with its per-client
  times, so which client's robust centre moved does
  not read as uniform.
  Done in 0.184.0: overall per-second midhinge
  latency — `midhinge_ms` on each JSON
  `time_series` bucket ((p25 + p75) / 2 of that
  second's latencies, a robust centre between the
  quartiles apart from the trimean and the
  arithmetic mean), a midhinge column after the
  per-client trimean columns in the Markdown
  table, and a `midhinge_ms` column after the
  per-client trimean columns in the CSV, appended
  so existing positions do not move; 0.0 in a
  second with no ops, null/n/a for a bucket built
  before midhinge was kept whose quartiles cannot
  be derived.
  Done in 0.185.0: per-op per-second midhinge
  latency — `midhinge_ms_by_op` on each JSON
  `time_series` bucket (that op's (p25 + p75) / 2
  from the per-op latencies parallel to the per-op
  completion times), per-op midhinge columns after
  the overall midhinge column in the Markdown
  table, and `set_midhinge_ms`-style columns after
  `midhinge_ms` in the CSV, appended so existing
  positions do not move; null/n/a for an op that
  completed nothing that second and for a result
  whose per-op latencies do not line up with its
  per-op times, so which op's robust centre moved
  does not read as uniform.
  Done in 0.186.0: per-client per-second midhinge
  latency — `midhinge_ms_by_client` on each JSON
  `time_series` bucket (client indices as strings,
  that client's (p25 + p75) / 2 from the per-client
  latencies parallel to the per-client completion
  times), per-client midhinge columns after the
  per-op midhinge columns in the Markdown table,
  and `client_0_midhinge_ms`-style columns after
  the per-op midhinge columns in the CSV, appended
  so existing positions do not move; null/n/a for
  a client that completed nothing that second and
  for a result whose per-client latencies do not
  line up with its per-client times, so which
  client's robust centre moved does not read as
  uniform.
  Done in 0.187.0: overall per-second midrange
  latency — `midrange_ms` on each JSON
  `time_series` bucket ((min + max) / 2 over that
  second's samples), a midrange column after the
  per-client midhinge columns in the Markdown
  table, and a `midrange_ms` column after the
  per-client midhinge columns in the CSV, appended
  so existing positions do not move; 0.0 in a
  second with no ops, null/n/a for a bucket built
  before midrange was kept whose min/max cannot be
  derived, so the centre of that second's extremes
  reads apart from the midhinge and the mean.
  Done in 0.188.0: per-op per-second midrange
  latency — `midrange_ms_by_op` on each JSON
  `time_series` bucket (that op's (min + max) / 2
  from the per-op latencies parallel to the per-op
  completion times), per-op midrange columns after
  the overall midrange column in the Markdown table,
  and `set_midrange_ms`-style columns after
  `midrange_ms` in the CSV, appended so existing
  positions do not move; null/n/a for an op that
  completed nothing that second and for a result
  whose per-op latencies do not line up with its
  per-op times, so which op's extremes centred
  where does not read as uniform.
  Done in 0.189.0: per-client per-second midrange
  latency — `midrange_ms_by_client` on each JSON
  `time_series` bucket (client indices as strings,
  that client's (min + max) / 2 from the per-client
  latencies parallel to the per-client completion
  times), per-client midrange columns after the
  per-op midrange columns in the Markdown table, and
  `client_0_midrange_ms`-style columns after the
  per-op midrange columns in the CSV, appended so
  existing positions do not move; null/n/a for a
  client that completed nothing that second and for
  a result whose per-client latencies do not line up
  with its per-client times, so which client's
  extremes centred where does not read as uniform.
  Next: overall per-second variance latency —
  `variance_ms2` on each JSON `time_series` bucket
  (the population variance of that second's samples,
  in ms^2), a variance column after the per-client
  midrange columns in the Markdown table, and a
  `variance_ms2` column after the per-client
  midrange columns in the CSV, appended so existing
  positions do not move; 0.0 in a second with no
  ops, null/n/a for a bucket built before variance
  was kept whose samples cannot be derived, so the
  squared spread reads apart from the stddev (its
  square root) and the spread.
- `--compare-file-json PATH`: with `--compare-file`, also
  write the comparison as a standalone JSON file — the exact
  dict `compare_results` returns (the same one the run's JSON
  report carries under `comparison`), written through the same
  shared helper in `compare.py` as `--compare-history-json`,
  so the file cannot disagree with the report: same entries,
  same per-op deltas, same per-op histograms of both runs,
  same workload-match verdict and regression flags. A report
  baseline carries per-op histograms (reports since 0.32.0
  do), so those fields read exactly as they do in the report.
  Like `--compare-history-json`, the flag needs its mode
  (exit 2 without `--compare-file`). Done in 0.57.0.
- `--compare-history-json PATH`: with `--compare-history`, also
  write the comparison as a standalone JSON file — the exact
  dict `compare_results` returns (the same one the run's JSON
  report carries under `comparison`), written through one
  shared helper in `compare.py`, so the file cannot disagree
  with the report: same entries, same per-op deltas, same
  per-op histograms of both runs, same workload-match verdict
  and regression flags. A history baseline recorded before
  0.43.0 carries no per-op histograms, and a baseline
  recorded before 0.22.0 carries no per-op stats, so those
  fields read exactly as they do in the report instead of
  being filled in by the export. Like
  `--trend-json` and `--best-worst-json`, the flag needs its
  mode (exit 2 without `--compare-history`). Done in 0.56.0.
- Per-operation histogram comparisons in the `--trend-json`
  per-op sections: each op's section carries its own
  first-to-last comparison under `histogram_comparison` — that
  op's p50 and p99 in the first and last runs that ran it, the
  p99 change, and the bucket drift (the largest single-bucket
  share move, in percentage points, with the bucket it moved
  in) — built from the same shared rows as the overall
  first-to-last comparison, so the per-op numbers agree with
  the overall table's row for that op and a script reading the
  trend JSON sees how each op's latency shape moved without
  parsing the Markdown chart. A section whose op ran in only
  one run in the window, or whose first or last run that ran
  the op was recorded before 0.43.0, recorded no per-op
  latencies, or carries malformed histograms, carries a note
  naming the reason instead of rows. The Markdown per-op
  trend sections render the same comparison table since
  0.61.0. Done in 0.55.0.
- Per-sweep-step trend sections in the `--trend-json` output:
  each backend's `sweep_trends` list carries one entry per sweep
  step that ran in the trend window — the step's runs table
  (timestamp, ops/sec, the change versus the previous run that
  recorded the same step, and p99), the sparkline, the
  first-to-last change in ops/sec and in p99, and the step's
  per-op latency histograms from the latest run that recorded
  it — built from the same shared helper as the Markdown
  `--trend` view's per-step sections, so the JSON and Markdown
  views cannot disagree and a script reading the trend JSON
  sees what the chart shows for the same step. A step recorded
  before 0.49.0, one recorded with no per-op latencies, or one
  whose recorded histograms are malformed contributes a note
  naming the reason instead of a histogram map; a step with no
  numeric ops/sec in the window gets no section at all. Done in
  0.54.0.
- Per-sweep-step sections in the `--trend-json` output: each
  backend's `sweeps` list carries one entry per sweep step that
  ran in the trend window — the step's best and worst runs by
  the step's own ops/sec, the percentage changes between them,
  and the step's per-op latency histograms from both runs —
  built from the same shared helper as the `--best-worst-json`
  per-step sections, so the JSON and Markdown views cannot
  disagree and a script reading the trend JSON sees what the
  best/worst views show for the same step. Each sweep entry also
  carries the step's per-op histogram comparison under
  `histogram_comparison` (each op's p50/p99 in the worst and
  best runs' steps, the p99 change, and the bucket drift, or
  notes naming why there is none), and the trend JSON carries
  the rest of the chart too — the runs table, the sparkline, the
  first-to-last change in ops/sec and in p99, the per-op
  sections, the latest run's per-op histograms (or a note naming
  why there are none), and the first-to-last histogram
  comparison — so a script can read the trend without parsing
  the Markdown chart. A step recorded before 0.49.0, one
  recorded with no per-op latencies, or one whose recorded
  histograms are malformed contributes a note naming the reason
  instead of a histogram map. Done in 0.53.0.
- Per-sweep-step histogram comparisons in the `--best-worst`
  output: each sweep step's section ends with a per-op table
  comparing the step's best and worst runs — each op's p50 and
  p99 in the two steps, the p99 change, and the bucket drift
  (the largest single-bucket share move, in percentage points,
  with the bucket it moved in) — built from the same shared
  rows as the overall best-vs-worst comparison, so the views
  cannot disagree, and the comparison lands under
  `histogram_comparison` in each `--best-worst-json` sweep
  entry (`rows` with the per-op numbers, or `notes` naming why
  there is none), so a p99 move in a step shows how each op's
  latency shape moved. A step record carries no per-op
  percentile fields, so the step's p50 and p99 are read off its
  histogram buckets (the upper edge of the bucket holding the
  percentile rank), and the JSON flags that with
  `percentiles_from_histograms`. A step recorded in only one
  run has no comparison, and a step recorded before 0.49.0, one
  recorded with no per-op latencies, or one whose recorded
  histograms are malformed renders a note naming the reason
  instead of a table. Done in 0.52.0.
- Per-sweep-step best-vs-worst sections in the `--best-worst-json`
  output: each backend's `sweeps` list carries one entry per sweep
  step that ran — the step's best and worst runs by the step's own
  ops/sec, the percentage changes between them, and the step's
  per-op latency histograms from both runs — built from the same
  shared picks as the Markdown per-step sections, so the JSON and
  Markdown views cannot disagree and a script reading the JSON
  sees what the table shows. A step recorded before 0.49.0, one
  recorded with no per-op latencies, or one whose recorded
  histograms are malformed contributes a note naming the reason
  instead of a histogram map. Done in 0.51.0.
- Per-sweep-step best-vs-worst sections in the `--best-worst`
  output: each sweep step that ran gets its own best-vs-worst
  section below the per-op sections — the best and worst runs
  for that step by the step's own ops/sec, with the step's
  per-op latency histograms from both runs, drawn with the same
  shared histogram-block helper the `--trend` view's per-step
  blocks use, so the two views cannot disagree and a p99 move
  in a step names the op whose latency shape moved. The step's
  best and worst runs are picked independently of the overall
  pick, so a step that slowed down in the run that won overall
  still shows its own shape. A step recorded in only one run
  has that run as both best and worst, with 0.0% deltas; a step
  recorded before 0.49.0, one recorded with no per-op
  latencies, or one whose recorded histograms are malformed
  renders a note naming the reason instead of a block. Done in
  0.50.0.
- Per-operation latency histograms per sweep step in the
  `--trend` output: each sweep-step trend section ends with
  the step's per-op histograms from the latest run that
  recorded it — the same log-spaced buckets per operation as
  the main run's `histograms_by_op`, drawn with the same
  shared histogram-block helper as the latest run's block and
  the single-run report, so the views cannot disagree — so a
  p99 move in a step names the op whose latency shape moved.
  The step's histograms are recorded in the history record
  itself (JSON, under each step's `histograms_by_op`), and a
  step recorded before 0.49.0, one recorded with no per-op
  latencies, or one whose recorded histograms are malformed
  renders a note naming the reason instead of a block. Done in
  0.49.0.
- P99 first-to-last change in the overall and per-operation
  `--trend` sections: the same p99 first-to-last line the
  sweep-step sections gained in 0.47.0, now beside the ops/sec
  one in the overall chart and in each per-op trend section —
  the overall p99 and each op's p99 in the first and last runs
  in the window and the percentage change between them — built
  from the same recorded p99s the tables already show, through
  one shared helper that formats the line for the overall,
  per-op and sweep-step sections alike, so the views cannot
  disagree. A backend with a single run in the window, or runs
  whose recorded p99 is missing, show no p99 line. Done in
  0.48.0.
- P99 first-to-last change per sweep step in the `--trend`
  output: each sweep-step trend section gains a p99
  first-to-last line beside the ops/sec one — the step's p99
  in the first and last runs in the window and the percentage
  change between them — built from the same recorded per-step
  p99 the table already shows, so a step whose tail crept up
  reads at a glance even when its ops/sec moved the other way.
  A step with a single run in the window, or a step whose
  recorded p99 is missing, shows no p99 line. Done in 0.47.0.
- Per-operation histogram comparison in the `--best-worst`
  output: each backend's comparison gains a per-op table
  comparing its best and worst runs — each op's p50 and p99 in
  the worst and best runs, the p99 change, and the bucket drift
  (the largest single-bucket share move, in percentage points,
  with the bucket it moved in) — built from the same shared
  rows as the `--trend` view's first-to-last comparison, so the
  two views cannot disagree, and the comparison lands under
  `histogram_comparison` in the `--best-worst-json` output
  (`rows` with the per-op numbers, or `notes` naming why there
  is none), so a p99 move between the runs shows how each op's
  latency shape moved. An op that never ran in one of the runs
  shows `-` for that side; a backend with a single run has no
  comparison, and a best or worst run recorded before 0.43.0,
  one recorded with no per-op latencies, or one whose recorded
  histograms are malformed renders a note naming the reason
  instead of a table. Done in 0.46.0.
- Per-operation histogram comparison in each per-op `--best-worst`
  section: each op's section carries its own table — that op's
  p50 and p99 in its own worst and best runs, the p99 change,
  and the bucket drift — built from the same shared rows as the
  overall comparison, so the per-op numbers agree with the
  overall table's row for that op, and the comparison lands
  under `histogram_comparison` on each `per_op` entry in the
  `--best-worst-json` output (`rows` with the op's numbers, or
  `notes` naming why there is none), so a script reading the
  JSON sees what the Markdown table shows. A section whose
  op's best and worst runs are the same run, or whose best or
  worst run was recorded before 0.43.0, with no per-op
  latencies, or with malformed histograms, renders a note
  naming the reason instead of a table. Done in 0.65.0.
- Per-operation histogram comparison across the `--trend`
  first and last runs: each backend's trend ends with a per-op
  table comparing its first and last runs in the window — each
  op's p50 and p99 in both runs, the p99 change, and the bucket
  drift (the largest single-bucket share move, in percentage
  points, with the bucket it moved in) — plus the first run's
  per-operation latency histogram block, drawn with the same
  shared histogram-block helper as the latest run's block just
  above, so the two shapes can be read side by side and a p99
  move shows how each op's latency shape moved between the
  first and last runs. An op that never ran in one of the runs
  shows `-` for that side; a backend with a single run in the
  window has no comparison, and a first or last run recorded
  before 0.43.0, one recorded with no per-op latencies, or one
  whose recorded histograms are malformed renders a note naming
  the reason instead of a comparison. Done in 0.45.0.
- Per-operation latency histograms in the `--trend` output:
  each backend's trend ends with its latest run's per-operation
  latency histograms — the same log-spaced buckets per operation
  that ran as the regular run's `histograms_by_op`, drawn with
  the shared histogram-block helper so the trend view cannot
  disagree with `--best-worst`, `--compare` or the single-run
  output — so a p99 move in the trend names the op whose
  latency shape moved, not just that the p99 moved. The
  histograms are recorded in the history record
  (`histograms_by_op`) when a run is recorded with `--history`;
  a latest run recorded before 0.43.0 carries none, one
  recorded with no per-op latencies carries an empty mapping,
  and a hand-made record may carry a malformed one — each
  renders a note naming the reason instead of a histogram
  block. Done in 0.44.0.
- Per-operation latency histograms in the `--best-worst`
  output: each picked run carries the same log-spaced buckets
  per operation that ran as the regular run's
  `histograms_by_op` — the best and worst runs' full maps under
  `best` / `worst` (`histograms_by_op`) in JSON and as
  per-run histogram blocks under the overall table in Markdown,
  plus each per-op pick's own buckets under
  `per_op[OP].best` / `worst` (`histogram`) in JSON and as a
  histogram block under that op's table in Markdown — reusing
  the shared histogram-block helper so the best/worst view
  cannot disagree with `--compare` or the single-run output,
  so a p99 move names the op whose latency shape moved, not
  just that the p99 moved. The histograms are recorded in the
  history record (`histograms_by_op`) when a run is recorded
  with `--history`; runs recorded before 0.43.0 carry none and
  render a note instead of histogram blocks. The per-op
  histogram validator is shared with the compare view, so both
  views agree on what counts as a valid histogram. Done in
  0.43.0.
- Per-operation p99 / ops-sec deltas in the `--compare` output
  (`--compare-file` / `--compare-history`): each compared
  backend carries a per-op breakdown — one row per op that ran,
  with the current and baseline ops/sec and p99 and the
  percentage change of each — under
  `comparison.entries[].per_op` in JSON and as a per-backend
  table under the comparison table in Markdown, reusing the
  per-op stats and the delta machinery the aggregate comparison
  already uses, so a p99 move names the op that moved, not just
  that the p99 moved. A history baseline compares per op the
  same way when its record carries per-op stats (records since
  0.22.0 do); a baseline that carries none — a history record
  before 0.22.0, or a report written before per-op stats
  existed — still shows this run's per-op numbers with n/a
  deltas, and a note saying why the baseline's are missing. Done
  in 0.42.0.
- Per-operation latency histograms in the `--compare` output
  (`--compare-file` / `--compare-history`): each compared
  backend carries the same log-spaced buckets per operation
  that ran as the regular run's `histograms_by_op` — the
  current run's under `comparison.entries[].histograms_by_op`
  in JSON and as a per-backend histogram block under the
  comparison table in Markdown, plus the baseline run's under
  `baseline_histograms_by_op` when the baseline report carries
  them (JSON reports since 0.32.0 do), reusing the shared
  histogram-block helper so the comparison can't disagree
  with the single-run output — so a p99 move names the op
  whose latency shape moved, not just that the p99 moved. A
  history baseline recorded before 0.43.0 carries no per-op
  histograms, and reports written before 0.32.0 carry none
  either, so those comparisons show the current run's
  histograms only, with a note saying why the baseline's are
  missing. Done in 0.41.0.
- `--sweep-mix` mode: a sweep mode that varies the read:write
  mix across steps — `--sweep-mix 100:0,90:10,50:50,10:90`
  re-runs the same workload once per ratio, like the existing
  sweeps vary key count, client count, value size and pipeline
  depth — recording per-step ops/sec and p99 in both reports,
  with a per-step per-operation latency histogram block,
  composing with `--repeat` (median per step, per-step repeat
  block), and flowing through the run history and trend views
  under `sweeps.mix`, so a mix step's ops/sec is only ever
  compared with the same step in other runs. Each ratio is a
  read:write split — reads are GETs, writes are SETs, no INCRs
  or DELs — and the ratios run read-heaviest first. A run with
  no mix sweep keeps the old shapes exactly, and runs recorded
  before 0.40.0 carry no mix steps. Done in 0.40.0.
- Workload config file (`--workload FILE`): declare the workload
  once in a JSON file (op mix, key count, value size, pipeline
  depth, duration, warmup, seed, timeout, repeat and all five
  sweeps — every key optional, absent keys keep the command-line
  defaults) so a benchmark can be checked in and re-run exactly,
  with a config file and command-line workload flags conflicting
  (exit 2) instead of silently merging, and the config path plus
  the resolved values recorded in the JSON report
  (`workload.workload_file`), the Markdown report's Workload
  section, and the history record, so a run is reproducible from
  its record. A run from a file and a run from the command line
  with the same resolved values are the same workload for
  `--compare-same-workload`. A run with no config file keeps the
  old shapes exactly, and runs recorded before 0.39.0 carry no
  `workload_file`. Done in 0.39.0.
- `--sweep-pipeline` mode: a sweep mode that varies the pipeline
  depth across steps — `--sweep-pipeline 1,5,10` re-runs the same
  workload once per depth, like the existing sweeps vary key count,
  client count and value size — recording per-step ops/sec and p99
  in both reports, with a per-step per-operation latency histogram
  block, composing with `--repeat` (median per step, per-step
  repeat block), and flowing through the run history and trend
  views under `sweeps.pipeline`, so a pipeline step's ops/sec is
  only ever compared with the same step in other runs. A run with
  no pipeline sweep keeps the old shapes exactly, and runs
  recorded before 0.38.0 carry no pipeline steps. Done in 0.38.0.
- Sweep steps in the run history and trend views: a sweep run
  recorded with `--history` also records each sweep step — one
  ops/sec and p99 per keyspace size, client count and value size —
  under `sweeps` in the history record (only the numbers the trend
  needs, not the per-op histograms or repeat detail, which stay in
  the JSON report), and `--trend` renders one section per step
  that ran, with the same table, delta, sparkline and first-to-last
  change as the overall and per-op trend tables, reusing the same
  helpers so the views cannot disagree — so a sweep step's ops/sec
  at 100 keys is only ever compared with the same step in other
  runs. A run with no sweep keeps the old record shape exactly,
  and runs recorded before 0.37.0 carry no `sweeps` and render no
  sweep sections. Done in 0.37.0.
- Compose `--repeat` with the sweeps: with `--repeat N` each
  sweep step (keyspace, client count, value size) runs N times
  and reports the median ops/sec and p99 per step, reusing the
  existing repeat machinery (`run_repeated_workload`) so a sweep
  step's medians agree with the main run's — each step carries
  its per-run values and run-to-run spread under `repeat` in
  JSON (`keyspace_sweep[]` / `client_sweep[]` /
  `value_size_sweep[].repeat`) and a per-step repeat block in
  Markdown, and a sweep with `--repeat 1` keeps the old shape
  exactly. Done in 0.36.0.
- Run-to-run spread summary for `--repeat` runs: for each op and
  overall, min / max / spread (max - min) and spread as a
  percentage of the median, under `results[].repeat.spread` in
  JSON and as a table under the Repeat runs table in Markdown —
  so a run that swings wildly reads at a glance instead of just
  moving the median. A single run has no spread to report, so
  the section is absent for `--repeat 1`. Done in 0.35.0.
- Per-operation latency histograms in the `--repeat` runs:
  each run in the repeat table carries the same log-spaced
  buckets per operation that ran as the regular run's
  `histograms_by_op` — under `results[].repeat.runs[].histograms_by_op`
  in JSON, and as a per-run per-op histogram block under the
  Repeat runs table in Markdown, reusing the shared
  histogram-block helper from the sweep work — so a repeat run
  where one op type slows down names the op instead of just
  moving the median. Repeat entries written before 0.34.0
  carry no `histograms_by_op` and render the table only.
  Done in 0.34.0.
- ~~Per-operation latency histograms for sweep runs: each sweep step~~
  (keyspace, client count, value size) carries the same log-spaced
  buckets per operation that ran as the regular run's
  `histograms_by_op` — under `keyspace_sweep[]`,
  `client_sweep[]` and `value_size_sweep[]` in JSON, and as a
  per-step per-op histogram block under each sweep table in
  Markdown — so a sweep step where one op type slows down names
  the op instead of just moving the p99. Sweep entries written
  before 0.33.0 carry no `histograms_by_op` and render the table
  only. Done in 0.33.0.
- Per-operation latency histograms: the same log-spaced buckets
  as the overall histogram, drawn separately for each operation
  that ran (SET, GET, INCR, DEL) in a Per-operation latency
  histograms section in the Markdown report, with the same buckets
  per result under `histograms_by_op` in JSON — so a slow op type's
  latency shape shows separately from the overall distribution
  instead of being swamped by the fast ops. The existing report
  shape is unchanged: the overall `histogram` and per-op stats
  table are exactly as before. Done in 0.32.0.
- ~~DEL op in the mix (`--mix 45:40:10:5` by default): DEL
  deletes a key the workload SET earlier, sharing the SET/GET
  keyspace (`<prefix>:<rank>`, not the INCR counter keyspace),
  with per-op ops/sec and latency in both reports, in the history
  and trend views, in tail attribution, and as a per-op SLO target
  (`--slo-op DEL:5,0.1`); the old three-part `--mix` form
  (`50:40:10`) still works, with DEL weight 0, and the presets
  carry a 5% DEL share.~~ Done in 0.31.0.
- ~~Authentication (`--password` / `--username`): AUTH on connect
  for password-protected servers — `AUTH password`, or `AUTH
  username password` with `--username` (the Redis 6 ACL form) —
  failing fast (exit 1) on a wrong password; the password is never
  recorded (the command line in both reports and the history shows
  `***` in its place), while both reports record that the run
  authenticated (`workload.auth` in JSON, an Authentication line
  in Markdown); a run without `--password` keeps the old report
  shape exactly.~~ Done in 0.30.0.
- ~~Value-size sweep (`--sweep-value-size 32,128,1024`): re-run
  the same workload at several value sizes, with ops/sec and p99
  per size in both reports, so a run shows how value size affects
  throughput.~~ Done in 0.29.0.
- ~~Key prefix (`--key-prefix NAME`): prefix every benchmark key
  (`<prefix>:<rank>` for SET/GET, `<prefix>:counter:<rank>` for
  INCR) so runs against a shared store do not collide, with the
  prefix recorded in both reports (`workload.key_prefix` in JSON,
  a line in the Markdown workload section); the default prefix
  `kvbench` keeps old key names, and an empty prefix is rejected
  (exit 2) before any benchmark runs.~~ Done in 0.28.0.
- ~~Repeat runs (`--repeat N`): run the benchmark N times and
  report the median ops/sec and p99 over the N runs, per
  operation as well as overall, with the per-run values recorded
  in the JSON report (`results[].repeat.runs`) and a per-run
  table in the Markdown report; the mean, p50, p95, histogram,
  tail attribution and per-second series come from the run whose
  ops/sec is the median. A single run keeps the old JSON shape
  exactly (no `repeat` key), and a non-positive N fails (exit 2)
  before any benchmark runs.~~ Done in 0.27.0.
- ~~Configurable socket timeout (`--timeout SECONDS`): the
  connect and read timeout for the RESP connection, 5 s by
  default — raise it for a loaded or remote server, lower it to
  fail fast on a dead one — recorded in both reports
  (`workload.timeout_s`, a line in the Markdown workload
  section), and a non-positive value fails (exit 2) before any
  benchmark runs. The timeout is a transport setting, not part
  of the workload, so `--compare-same-workload` does not treat a
  changed timeout as a different workload.~~ Done in 0.26.0.
- ~~History export/import (`--history-export` / `--history-import`):
  write the run history out as portable JSON (all backends or
  one backend) and merge an export back into a history file,
  merging by (backend, timestamp) — identical records deduped,
  conflicts keep the existing record, and a bad export file
  fails (exit 2) before anything is merged.~~ Done in 0.25.0.
- ~~Per-backend history pruning (`--prune`): keep the N most
  recent runs per backend (`--prune-keep`), or drop runs older
  than a date (`--prune-before`), with a per-backend filter
  (`--prune-backend`), a dry run showing what would be removed
  (`--dry-run`), and an explicit `--prune-all` to clear a
  backend out entirely — a prune never empties a backend
  without it.~~ Done in 0.24.0.
- ~~Best vs worst run comparison (`--best-worst`): pick the best
  and worst runs per backend out of the history file (by ops/sec,
  overall and per operation) and render a Markdown/JSON comparison
  with ops/sec, p99 and the delta between them, with the same
  workload filter behaviour as `--compare-same-workload` (matching
  the latest recorded run's workload), plus `--best-worst-out` and
  `--best-worst-json` file exports.~~ Done in 0.23.0.
- ~~Per-op trend tracking in `--trend`: each history record
  carries per-op ops/sec and latency, and the trend chart renders
  a per-op section per backend (SET, GET, INCR) with its own
  table, sparkline and first-to-last change, so a slow op type
  no longer hides inside the overall ops/sec. Records written
  before 0.22.0 carry no per-op data and render no per-op
  sections.~~ Done in 0.22.0.
- ~~Trend chart as a Markdown file (`--trend-out PATH`): write
  the same ops/sec trend chart `--trend` prints to stdout to a
  Markdown file as well, so it can be committed or attached to a
  report.~~ Done in 0.21.0.
- ~~Compare against a history run with the same workload
  (`--compare-history` with `--compare-same-workload`): only
  recorded runs whose workload matches this run's are considered
  as baselines, so the selector picks the latest run that measured
  the same workload and the regression gate stays apples-to-apples
  when the history file mixes workloads.~~ Done in 0.20.0.
- ~~Compare against a run from the history file (`--compare-file`
  against a history-file run): pick a backend's run out of
  `~/.kvbench/history.jsonl` as the baseline instead of a JSON
  report file, so a regression check needs no report file lying
  around.~~ Done in 0.19.0.
- Ops/sec trend chart in Markdown (`--trend`): render the run
  history as a per-backend ops/sec-over-time chart — a table with
  ops/sec, the delta versus the previous run, and p99 alongside,
  plus a sparkline and the first-to-last change — handling empty
  history, corrupt lines (skipped, same as `--show-history`) and
  single-run history.~~ Done in 0.18.0.
- GitHub Actions workflow (`.github/workflows/bench.yml`): run
  kvbench against cinder on every push, gated by the checked-in
  SLO preset (`slo.json`: global p99 5 ms, error rate 1%, SET
  p99 10 ms, GET p99 5 ms), with the Markdown and JSON reports
  uploaded as an artifact even when the gate fails. The
  workflow itself cannot run on a dev VM, so its exact commands
  are verified locally and `tests/test_workflow.py` checks the
  workflow file parses and passes only real CLI flags. Done in
  0.17.0.
- ~~SLO preset file (`--slo-preset PATH`): load SLO thresholds
  from a JSON preset file (`p99_ms`, `error_rate_pct`, `per_op`),
  validatable (a bad file exits 2 before any benchmark runs),
  composable with CLI flags (CLI overrides preset), and recorded
  in both reports (`workload.slo_preset` / `slo.preset` in JSON,
  named in the Markdown SLO gate section).~~ Done in 0.16.0.
- ~~Per-operation SLOs (`--slo-op OP:P99,ERR`, repeatable): each
  operation type carries its own p99 and error-rate thresholds on
  top of the global SLO gate, with per-op verdicts in both the
  Markdown and JSON reports, and a breach fails the run (exit 4)
  even when the overall p99 is fine.~~ Done in 0.15.0.
- ~~SLO gate (`--slo-p99-ms` / `--slo-error-rate`): fail the run
  (exit 4) when a backend's measured p99 latency or error rate
  breaches the threshold, with the gate verdict in both the
  Markdown and JSON reports.~~ Done in 0.14.0.
- ~~Compare against a previous run (`--compare-file PATH`):
  load an earlier run's JSON report and compare the current run
  against it side by side (ops/sec and p99 deltas, verdict lines),
  with `--regression-threshold PCT` failing the run when a backend
  regresses past the threshold.~~ Done in 0.13.0.
- ~~Throughput-over-time CSV export (`--csv PATH`): one row per
  backend per second with ops, ops/sec, mean and max latency, so
  throughput over time plots directly without parsing the
  report.~~ Done in 0.12.0. Per-op columns in the same export: one
  column per operation type that ran in any result (`set_ops`,
  `get_ops`, `incr_ops`, `del_ops`), carrying that op's ops in the
  same second — built from per-op completion times the runner
  records alongside the per-op latencies, so the per-op counts in
  a row add up to the row's overall ops; a backend that never ran
  an op counts 0 there, and a run whose results carry no per-op
  times keeps the old header exactly. Done in 0.74.0.
  An `errors` column in the same export: that second's
  failed-op count, from error completion times the runner
  records, 0 for a recorded run with no failures and n/a
  for a result built before error times were kept. Done in
  0.111.0. The same per-second counts in the reports'
  latency-over-time views: `errors` on each JSON
  `time_series` bucket and an Errors column in the
  Markdown table, from one shared helper so they agree
  with the CSV; null/n/a for a result built before error
  times were kept. Done in 0.112.0. Per-operation
  per-second error counts: `errors_by_op` on each JSON
  `time_series` bucket, per-op error columns in the
  Markdown latency-over-time table, and `set_errors`-style
  columns in the CSV, from error completion times recorded
  by op; null/n/a for a result built before they were
  kept by op. Done in 0.113.0.
  Per-client per-second error counts: `errors_by_client`
  (client indices as strings) on each JSON `time_series`
  bucket, per-client error columns in the Markdown
  latency-over-time table, and `client_0_errors`-style
  columns in the CSV, from error completion times recorded
  by client; null/n/a for a result built before they were
  kept by client. Done in 0.114.0.
  Per-client per-second op counts: `ops_by_client`
  (client indices as strings) on each JSON `time_series`
  bucket, per-client ops columns in the Markdown
  latency-over-time table, and `client_0_ops`-style
  columns in the CSV, from successful completion times
  recorded by client; null/n/a for a result built before
  they were kept by client. Done in 0.115.0.
  Per-operation per-second op counts: `ops_by_op` on
  each JSON `time_series` bucket and per-op ops columns
  in the Markdown latency-over-time table, from the
  per-op completion times already recorded, with the
  CSV's `set_ops`-style columns reading from the same
  buckets (every op that ran or failed, a real 0 for one
  that completed nothing); null/n/a for a result built
  before completion times were kept by op. Done in
  0.116.0. Per-operation per-second mean latency:
  `mean_ms_by_op` on each JSON `time_series` bucket,
  per-op mean columns in the Markdown
  latency-over-time table, and `set_mean_ms`-style
  columns in the CSV, from the per-op latencies
  parallel to the per-op completion times; null/n/a
  for an op that completed nothing that second and
  for a result built before per-op completion times
  were kept or whose per-op latencies do not line up
  with them. Done in 0.117.0. Per-client per-second
  mean latency: `mean_ms_by_client` (client indices
  as strings) on each JSON `time_series` bucket,
  per-client mean columns in the Markdown
  latency-over-time table, and `client_0_mean_ms`-style
  columns in the CSV, from the per-client latencies
  parallel to the per-client completion times;
  null/n/a for a client that completed nothing that
  second and for a result built before per-client
  completion times were kept or whose per-client
  latencies do not line up with them. Done in 0.118.0.
  Per-operation per-second max latency: `max_ms_by_op`
  on each JSON `time_series` bucket, per-op max
  columns in the Markdown latency-over-time table,
  and `set_max_ms`-style columns in the CSV, from the
  per-op latencies parallel to the per-op completion
  times; null/n/a for an op that completed nothing
  that second and for a result built before per-op
  completion times were kept or whose per-op
  latencies do not line up with them. Done in
  0.119.0. Per-client per-second max latency:
  `max_ms_by_client` (client indices as strings) on
  each JSON `time_series` bucket, per-client max
  columns in the Markdown latency-over-time table,
  and `client_0_max_ms`-style columns in the CSV,
  from the per-client latencies parallel to the
  per-client completion times; null/n/a for a client
  that completed nothing that second and for a result
  built before per-client completion times were kept
  or whose per-client latencies do not line up with
  them. Done in 0.120.0. Overall per-second p99 latency:
  `p99_ms` on each JSON `time_series` bucket
  (nearest-rank, 0.0 in a second with no ops, like
  mean/max), a final p99 column in the Markdown
  latency-over-time table, and a final `p99_ms` column
  in the CSV. Done in 0.121.0. Per-operation
  per-second p99 latency: `p99_ms_by_op` on each JSON
  `time_series` bucket (nearest-rank), per-op p99
  columns after the overall p99 in the Markdown
  latency-over-time table, and `set_p99_ms`-style
  columns after `p99_ms` in the CSV, from the per-op
  latencies parallel to the per-op completion times;
  null/n/a for an op that completed nothing that
  second and for a result built before per-op
  completion times were kept or whose per-op
  latencies do not line up with them. Done in
  0.122.0. Per-client per-second p99 latency:
  `p99_ms_by_client` on each JSON `time_series` bucket
  (client indices as strings, nearest-rank), per-client
  p99 columns after the per-op p99 columns in the
  Markdown latency-over-time table, and
  `client_0_p99_ms`-style columns after the per-op p99
  columns in the CSV, from the per-client latencies
  parallel to the per-client completion times;
  null/n/a for a client that completed nothing that
  second and for a result built before per-client
  completion times were kept or whose per-client
  latencies do not line up with them. Done in
  0.123.0. Overall per-second p95 latency: `p95_ms` on
  each JSON `time_series` bucket (nearest-rank, 0.0 in a
  second with no ops, like mean/max/p99), a final p95
  column in the Markdown latency-over-time table, and a
  final `p95_ms` column in the CSV. Done in 0.124.0.
  Per-operation per-second p95 latency: `p95_ms_by_op`
  on each JSON `time_series` bucket (nearest-rank),
  per-op p95 columns after the overall p95 in the
  Markdown latency-over-time table, and
  `set_p95_ms`-style columns after `p95_ms` in the CSV,
  from the per-op latencies parallel to the per-op
  completion times; null/n/a for an op that completed
  nothing that second and for a result built before
  per-op completion times were kept or whose per-op
  latencies do not line up with them. Done in 0.125.0.
  Per-client per-second p95 latency: `p95_ms_by_client`
  on each JSON `time_series` bucket (client indices as
  strings, nearest-rank), per-client p95 columns after
  the per-op p95 columns in the Markdown
  latency-over-time table, and `client_0_p95_ms`-style
  columns after the per-op p95 columns in the CSV, from
  the per-client latencies parallel to the per-client
  completion times; null/n/a for a client that completed
  nothing that second and for a result built before
  per-client completion times were kept or whose
  per-client latencies do not line up with them. Done in
  0.126.0. Overall per-second p50 latency: `p50_ms` on
  each JSON `time_series` bucket (nearest-rank, 0.0 in a
  second with no ops, like mean/max/p99/p95), a final
  p50 column in the Markdown latency-over-time table,
  and a final `p50_ms` column in the CSV. Done in
  0.127.0. Per-operation per-second p50 latency:
  `p50_ms_by_op` on each JSON `time_series` bucket
  (nearest-rank), per-op p50 columns after the overall
  p50 in the Markdown latency-over-time table, and
  `set_p50_ms`-style columns after `p50_ms` in the CSV,
  from the per-op latencies parallel to the per-op
  completion times; null/n/a for an op that completed
  nothing that second and for a result built before
  per-op completion times were kept or whose per-op
  latencies do not line up with them. Done in 0.128.0.
  Per-client per-second p50 latency: `p50_ms_by_client`
  on each JSON `time_series` bucket (client indices as
  strings, nearest-rank), per-client p50 columns after
  the per-op p50 columns in the Markdown
  latency-over-time table, and `client_0_p50_ms`-style
  columns after the per-op p50 columns in the CSV, from
  the per-client latencies parallel to the per-client
  completion times; null/n/a for a client that completed
  nothing that second and for a result built before
  per-client completion times were kept or whose
  per-client latencies do not line up with them. Done in
  0.129.0. Overall per-second min latency: `min_ms` on
  each JSON `time_series` bucket (that second's fastest
  op, 0.0 in a second with no ops, like
  mean/max/p99/p95/p50), a final min column in the
  Markdown latency-over-time table, and a final
  `min_ms` column in the CSV. Done in 0.130.0.
  Per-operation per-second min latency: `min_ms_by_op`
  on each JSON `time_series` bucket, per-op min columns
  after the overall min in the Markdown
  latency-over-time table, and `set_min_ms`-style
  columns after `min_ms` in the CSV, from the per-op
  latencies parallel to the per-op completion times;
  null/n/a for an op that completed nothing that second
  and for a result built before per-op completion times
  were kept or whose per-op latencies do not line up
  with them. Done in 0.131.0.
  Per-client per-second min latency: `min_ms_by_client`
  on each JSON `time_series` bucket (client indices as
  strings), per-client min columns after the per-op min
  columns in the Markdown latency-over-time table, and
  `client_0_min_ms`-style columns after the per-op min
  columns in the CSV, from the per-client latencies
  parallel to the per-client completion times; null/n/a
  for a client that completed nothing that second and
  for a result built before per-client completion times
  were kept or whose per-client latencies do not line up
  with them. Done in 0.132.0. Overall per-second
  latency spread: `spread_ms` on each JSON
  `time_series` bucket (that second's max minus min,
  0.0 in a second with no ops, like
  mean/max/p99/p95/p50/min), a final spread column in
  the Markdown latency-over-time table, and a final
  `spread_ms` column in the CSV. Done in 0.133.0.
  Per-operation per-second latency spread:
  `spread_ms_by_op` on each JSON `time_series` bucket,
  per-op spread columns after the overall spread in
  the Markdown latency-over-time table, and
  `set_spread_ms`-style columns after `spread_ms` in
  the CSV, from the per-op latencies parallel to the
  per-op completion times; null/n/a for an op that
  completed nothing that second and for a result built
  before per-op completion times were kept or whose
  per-op latencies do not line up with them. Done in
  0.134.0. Per-client per-second latency spread:
  `spread_ms_by_client` on each JSON `time_series`
  bucket (client indices as strings), per-client spread
  columns after the per-op spread columns in the
  Markdown latency-over-time table, and
  `client_0_spread_ms`-style columns after the per-op
  spread columns in the CSV, from the per-client
  latencies parallel to the per-client completion
  times; null/n/a for a client that completed nothing
  that second and for a result built before per-client
  completion times were kept or whose per-client
  latencies do not line up with them. Done in 0.135.0.
  Overall per-second latency standard deviation:
  `stddev_ms` on each JSON `time_series` bucket
  (population standard deviation around that second's
  mean, 0.0 in a second with no ops, like
  mean/max/p99/p95/p50/min/spread), a final stddev
  column in the Markdown latency-over-time table, and a
  final `stddev_ms` column in the CSV. Done in 0.136.0.
  Per-operation per-second latency standard deviation:
  `stddev_ms_by_op` on each JSON `time_series` bucket,
  per-op stddev columns after the overall stddev in the
  Markdown latency-over-time table, and
  `set_stddev_ms`-style columns after `stddev_ms` in
  the CSV, from the per-op latencies parallel to the
  per-op completion times; null/n/a for an op that
  completed nothing that second and for a result built
  before per-op completion times were kept or whose
  per-op latencies do not line up with them. Done in
  0.137.0. Per-client per-second latency standard
  deviation: `stddev_ms_by_client` on each JSON
  `time_series` bucket (client indices as strings),
  per-client stddev columns after the per-op stddev
  columns in the Markdown latency-over-time table, and
  `client_0_stddev_ms`-style columns after the per-op
  stddev columns in the CSV, from the per-client
  latencies parallel to the per-client completion
  times; null/n/a for a client that completed nothing
  that second and for a result built before per-client
  completion times were kept or whose per-client
  latencies do not line up with them. Done in 0.138.0.
  Overall per-second p90 latency: `p90_ms` on each JSON
  `time_series` bucket (nearest-rank, from the same
  per-second samples as
  mean/max/p99/p95/p50/min/spread/stddev, 0.0 in a
  second with no ops; null/n/a for a bucket built
  before p90 was kept whose max differs from its min),
  a final p90 column in the Markdown latency-over-time
  table, and a final `p90_ms` column in the CSV,
  appended so existing positions do not move. Done in
  0.139.0. Per-op per-second p90 latency:
  `p90_ms_by_op` on each JSON `time_series` bucket
  (nearest-rank, from the per-op latencies parallel to
  the per-op completion times), per-op p90 columns
  after the overall p90 column in the Markdown
  latency-over-time table, and `set_p90_ms`-style
  columns after `p90_ms` in the CSV, appended so
  existing positions do not move; null/n/a for an op
  that completed nothing that second and for a result
  built before per-op completion times were kept or
  whose per-op latencies do not line up with them.
  Done in 0.140.0. Per-client per-second p90 latency:
  `p90_ms_by_client` on each JSON `time_series`
  bucket (client indices as strings, nearest-rank,
  from the per-client latencies parallel to the
  per-client completion times), per-client p90
  columns after the per-op p90 columns in the
  Markdown latency-over-time table, and
  `client_0_p90_ms`-style columns after the per-op
  p90 columns in the CSV, appended so existing
  positions do not move; null/n/a for a client that
  completed nothing that second and for a result built
  before per-client completion times were kept or
  whose per-client latencies do not line up with them.
  Done in 0.141.0. Overall per-second p75 latency:
  `p75_ms` on each JSON `time_series` bucket
  (nearest-rank, from the same per-second samples as
  mean/max/p99/p95/p50/min/spread/stddev/p90, 0.0 in a
  second with no ops; null/n/a for a bucket built
  before p75 was kept whose max differs from its
  min), a final p75 column in the Markdown
  latency-over-time table, and a final `p75_ms`
  column in the CSV, appended so existing positions
  do not move. Done in 0.142.0. Per-op per-second p75
  latency: `p75_ms_by_op` on each JSON `time_series`
  bucket (nearest-rank, from the per-op latencies
  parallel to the per-op completion times), per-op p75
  columns after the overall p75 column in the Markdown
  latency-over-time table, and `set_p75_ms`-style
  columns after `p75_ms` in the CSV, appended so
  existing positions do not move; null/n/a for an op
  that completed nothing that second and for a result
  built before per-op completion times were kept or
  whose per-op latencies do not line up with them.
  Done in 0.143.0. Per-client per-second p75
  latency: `p75_ms_by_client` on each JSON
  `time_series` bucket (client indices as strings,
  nearest-rank, from the per-client latencies parallel
  to the per-client completion times), per-client p75
  columns after the per-op p75 columns in the Markdown
  latency-over-time table, and `client_0_p75_ms`-style
  columns after the per-op p75 columns in the CSV,
  appended so existing positions do not move; null/n/a
  for a client that completed nothing that second and
  for a result built before per-client completion
  times were kept or whose per-client latencies do
  not line up with them. Done in 0.144.0. Overall
  per-second p25 latency: `p25_ms` on each JSON
  `time_series` bucket (nearest-rank, from the same
  per-second samples as
  mean/max/p99/p95/p50/min/spread/stddev/p90/p75, 0.0
  in a second with no ops; null/n/a for a bucket built
  before p25 was kept whose max differs from its
  min), a final p25 column in the Markdown
  latency-over-time table, and a final `p25_ms`
  column in the CSV, appended so existing positions
  do not move. Done in 0.145.0. Per-op per-second p25
  latency: `p25_ms_by_op` on each JSON `time_series`
  bucket (nearest-rank, from the per-op latencies
  parallel to the per-op completion times), per-op p25
  columns after the overall p25 column in the Markdown
  latency-over-time table, and `set_p25_ms`-style
  columns after `p25_ms` in the CSV, appended so
  existing positions do not move; null/n/a for an op
  that completed nothing that second and for a result
  built before per-op completion times were kept or
  whose per-op latencies do not line up with them.
  Done in 0.146.0. Per-client per-second p25
  latency: `p25_ms_by_client` on each JSON
  `time_series` bucket (client indices as strings,
  nearest-rank, from the per-client latencies parallel
  to the per-client completion times), per-client p25
  columns after the per-op p25 columns in the Markdown
  latency-over-time table, and `client_0_p25_ms`-style
  columns after the per-op p25 columns in the CSV,
  appended so existing positions do not move; null/n/a
  for a client that completed nothing that second and
  for a result built before per-client completion
  times were kept or whose per-client latencies do
  not line up with them. Done in 0.147.0. Overall
  per-second p10 latency: `p10_ms` on each JSON
  `time_series` bucket (nearest-rank, from the same
  per-second samples as
  mean/max/p99/p95/p50/min/spread/stddev/p90/p75/p25,
  0.0 in a second with no ops; null/n/a for a bucket
  built before p10 was kept whose max differs from
  its min), a final p10 column in the Markdown
  latency-over-time table, and a final `p10_ms`
  column in the CSV, appended so existing positions
  do not move. Done in 0.148.0. Per-op per-second p10
  latency: `p10_ms_by_op` on each JSON `time_series`
  bucket (nearest-rank, from the per-op latencies
  parallel to the per-op completion times), per-op p10
  columns after the overall p10 column in the Markdown
  latency-over-time table, and `set_p10_ms`-style
  columns after `p10_ms` in the CSV, appended so
  existing positions do not move; null/n/a for an op
  that completed nothing that second and for a result
  built before per-op completion times were kept or
  whose per-op latencies do not line up with them.
  Done in 0.149.0. Per-client per-second p10
  latency: `p10_ms_by_client` on each JSON
  `time_series` bucket (client indices as strings,
  nearest-rank, from the per-client latencies parallel
  to the per-client completion times), per-client p10
  columns after the per-op p10 columns in the Markdown
  latency-over-time table, and `client_0_p10_ms`-style
  columns after the per-op p10 columns in the CSV,
  appended so existing positions do not move; null/n/a
  for a client that completed nothing that second and
  for a result built before per-client completion
  times were kept or whose per-client latencies do
  not line up with them. Done in 0.150.0. Overall
  per-second p5 latency: `p5_ms` on each JSON
  `time_series` bucket (nearest-rank, from the same
  per-second samples as
  mean/max/p99/p95/p50/min/spread/stddev/p90/p75/p25/p10,
  0.0 in a second with no ops; null/n/a for a bucket
  built before p5 was kept whose max differs from
  its min), a final p5 column in the Markdown
  latency-over-time table, and a final `p5_ms`
  column in the CSV, appended so existing positions
  do not move. Done in 0.151.0. Per-op per-second p5
  latency: `p5_ms_by_op` on each JSON
  `time_series` bucket (nearest-rank, from the per-op
  latencies parallel to the per-op completion times),
  per-op p5 columns after the overall p5 column in
  the Markdown latency-over-time table, and
  `set_p5_ms`-style columns after `p5_ms` in the CSV,
  appended so existing positions do not move;
  null/n/a for an op that completed nothing that
  second and for a result built before per-op
  completion times were kept or whose per-op
  latencies do not line up with them. Done in
  0.152.0. Per-client per-second p5 latency:
  `p5_ms_by_client` on each JSON `time_series` bucket
  (client indices as strings, nearest-rank, from the
  per-client latencies parallel to the per-client
  completion times), per-client p5 columns after the
  per-op p5 columns in the Markdown latency-over-time
  table, and `client_0_p5_ms`-style columns after the
  per-op p5 columns in the CSV, appended so existing
  positions do not move; null/n/a for a client that
  completed nothing that second and for a result built
  before per-client completion times were kept or
  whose per-client latencies do not line up with
  them. Done in 0.153.0. Overall
  per-second p1 latency: `p1_ms` on each JSON
  `time_series` bucket (nearest-rank, from the same
  per-second samples as
  mean/max/p99/p95/p50/min/spread/stddev/p90/p75/p25/p10/p5,
  0.0 in a second with no ops; null/n/a for a bucket
  built before p1 was kept whose max differs from
  its min), a final p1 column in the Markdown
  latency-over-time table, and a final `p1_ms`
  column in the CSV, appended so existing positions
  do not move. Done in 0.154.0. Per-op per-second p1
  latency: `p1_ms_by_op` on each JSON `time_series`
  bucket (nearest-rank, from the per-op latencies
  parallel to the per-op completion times), per-op
  p1 columns after the overall p1 column in the
  Markdown latency-over-time table, and
  `set_p1_ms`-style columns after `p1_ms` in the CSV,
  appended so existing positions do not move;
  null/n/a for an op that completed nothing that
  second and for a result built before per-op
  completion times were kept or whose per-op
  latencies do not line up with them. Done in
  0.155.0. Per-client per-second p1 latency:
  `p1_ms_by_client` (client indices as strings) on
  each JSON `time_series` bucket (nearest-rank, from
  the per-client latencies parallel to the per-client
  completion times), per-client p1 columns after the
  per-op p1 columns in the Markdown
  latency-over-time table, and `client_0_p1_ms`-style
  columns after the per-op p1 columns in the CSV,
  appended so existing positions do not move;
  null/n/a for a client that completed nothing that
  second and for a result built before per-client
  completion times were kept or whose per-client
  latencies do not line up with them. Done in
  0.156.0. Overall per-second p99.9 latency:
  `p99_9_ms` on each JSON `time_series` bucket
  (nearest-rank, from the same per-second samples as
  mean/max/p99/p95/p50/min/spread/stddev/p90/p75/p25/p10/p5/p1,
  0.0 in a second with no ops; null/n/a for a bucket
  built before p99.9 was kept whose max differs from
  its min), a final p99.9 column in the Markdown
  latency-over-time table, and a final `p99_9_ms`
  column in the CSV, appended so existing positions
  do not move. Done in 0.157.0. Per-op per-second
  p99.9 latency: `p99_9_ms_by_op` on each JSON
  `time_series` bucket (nearest-rank, from the per-op
  latencies parallel to the per-op completion times),
  per-op p99.9 columns after the overall p99.9 column
  in the Markdown latency-over-time table, and
  `set_p99_9_ms`-style columns after `p99_9_ms` in the
  CSV, appended so existing positions do not move;
  null/n/a for an op that completed nothing that
  second and for a result built before per-op
  completion times were kept or whose per-op
  latencies do not line up with them. Done in
  0.158.0. Per-client per-second p99.9 latency:
  `p99_9_ms_by_client` (client indices as strings) on
  each JSON `time_series` bucket (nearest-rank, from
  the per-client latencies parallel to the per-client
  completion times), per-client p99.9 columns after
  the per-op p99.9 columns in the Markdown
  latency-over-time table, and
  `client_0_p99_9_ms`-style columns after the per-op
  p99.9 columns in the CSV, appended so existing
  positions do not move; null/n/a for a client that
  completed nothing that second and for a result
  built before per-client completion times were kept
  or whose per-client latencies do not line up with
  them. Done in 0.159.0. Overall per-second p99.99
  latency: `p99_99_ms` on each JSON `time_series`
  bucket (nearest-rank, from the same per-second
  samples as
  mean/max/p99/p95/p50/min/spread/stddev/p90/p75/p25/p10/p5/p1/p99.9,
  0.0 in a second with no ops; null/n/a for a bucket
  built before p99.99 was kept whose max differs from
  its min), a final p99.99 column in the Markdown
  latency-over-time table, and a final `p99_99_ms`
  column in the CSV, appended so existing positions
  do not move. Done in 0.160.0. Per-op per-second
  p99.99 latency: `p99_99_ms_by_op` on each JSON
  `time_series` bucket (nearest-rank, from the per-op
  latencies parallel to the per-op completion times),
  per-op p99.99 columns after the overall p99.99
  column in the Markdown latency-over-time table, and
  `set_p99_99_ms`-style columns after `p99_99_ms` in
  the CSV, appended so existing positions do not
  move; null/n/a for an op that completed nothing that
  second and for a result built before per-op
  completion times were kept or whose per-op
  latencies do not line up with them. Done in
  0.161.0. Per-client per-second p99.99 latency:
  `p99_99_ms_by_client` (client indices as strings)
  on each JSON `time_series` bucket (nearest-rank,
  from the per-client latencies parallel to the
  per-client completion times), per-client p99.99
  columns after the per-op p99.99 columns in the
  Markdown latency-over-time table, and
  `client_0_p99_99_ms`-style columns after the per-op
  p99.99 columns in the CSV, appended so existing
  positions do not move; null/n/a for a client that
  completed nothing that second and for a result
  built before per-client completion times were kept
  or whose per-client latencies do not line up with
  them. Done in 0.162.0. Overall per-second p99.999
  latency: `p99_999_ms` on each JSON `time_series`
  bucket (nearest-rank, from the same per-second
  samples as
  mean/max/p99/p95/p50/min/spread/stddev/p90/p75/p25/p10/p5/p1/p99.9/p99.99,
  0.0 in a second with no ops; null/n/a for a bucket
  built before p99.999 was kept whose max differs from
  its min), a final p99.999 column in the Markdown
  latency-over-time table, and a final `p99_999_ms`
  column in the CSV, appended so existing positions
  do not move. Done in 0.163.0. Per-op per-second
  p99.999 latency: `p99_999_ms_by_op` on each JSON
  `time_series` bucket (nearest-rank, from the per-op
  latencies parallel to the per-op completion times),
  per-op p99.999 columns after the overall p99.999
  column in the Markdown latency-over-time table, and
  `set_p99_999_ms`-style columns after `p99_999_ms` in
  the CSV, appended so existing positions do not
  move; null/n/a for an op that completed nothing that
  second and for a result built before per-op
  completion times were kept or whose per-op
  latencies do not line up with them. Done in
  0.164.0. Per-client per-second p99.999 latency:
  `p99_999_ms_by_client` (client indices as strings)
  on each JSON `time_series` bucket (nearest-rank,
  from the per-client latencies parallel to the
  per-client completion times), per-client p99.999
  columns after the per-op p99.999 columns in the
  Markdown latency-over-time table, and
  `client_0_p99_999_ms`-style columns after the per-op
  p99.999 columns in the CSV, appended so existing
  positions do not move; null/n/a for a client that
  completed nothing that second and for a result
  built before per-client completion times were kept
  or whose per-client latencies do not line up with
  them. Done in 0.165.0. Overall per-second
  interquartile range: `iqr_ms` (p75 minus p25 from
  the same per-second samples) on each JSON
  `time_series` bucket, an IQR column after the
  per-client p99.999 columns in the Markdown
  latency-over-time table, and an `iqr_ms` column
  after the per-client p99.999 columns in the CSV,
  appended so existing positions do not move; 0.0 in
  a second with no ops, derived from a legacy
  bucket's p75/p25 where both were kept, null/n/a
  for a bucket built before p75/p25 were kept whose
  max differs from its min. Done in 0.166.0. Per-op
  per-second interquartile range: `iqr_ms_by_op` on
  each JSON `time_series` bucket (that op's p75
  minus its p25, from the per-op latencies parallel
  to the per-op completion times), per-op IQR
  columns after the overall IQR column in the
  Markdown latency-over-time table, and
  `set_iqr_ms`-style columns after `iqr_ms` in the
  CSV, appended so existing positions do not move;
  null/n/a for an op that completed nothing that
  second and for a result built before per-op
  completion times were kept or whose per-op
  latencies do not line up with them. Done in
  0.167.0. Per-client per-second interquartile range:
  `iqr_ms_by_client` (client indices as strings) on
  each JSON `time_series` bucket (that client's p75
  minus its p25, from the per-client latencies
  parallel to the per-client completion times),
  per-client IQR columns after the per-op IQR columns
  in the Markdown latency-over-time table, and
  `client_0_iqr_ms`-style columns after the per-op IQR
  columns in the CSV, appended so existing positions
  do not move; null/n/a for a client that completed
  nothing that second and for a result built before
  per-client completion times were kept or whose
  per-client latencies do not line up with them. Done
  in 0.168.0. Overall per-second median absolute
  deviation: `mad_ms` (median of |latency - p50| from
  the same per-second samples) on each JSON
  `time_series` bucket, a MAD column after the
  per-client IQR columns in the Markdown
  latency-over-time table, and a `mad_ms` column after
  the per-client IQR columns in the CSV, appended so
  existing positions do not move; 0.0 in a second with
  no ops, null/n/a for a bucket built before mad was
  kept whose max differs from its min. Done in
  0.169.0. Per-op per-second median absolute
  deviation: `mad_ms_by_op` (that op's median of
  |latency - its p50| from the per-op latencies
  parallel to the per-op completion times) on each
  JSON `time_series` bucket, per-op MAD columns after
  the overall MAD column in the Markdown
  latency-over-time table, and `set_mad_ms`-style
  columns after `mad_ms` in the CSV, appended so
  existing positions do not move; null/n/a for an op
  that completed nothing that second and for a result
  built before per-op completion times were kept or
  whose per-op latencies do not line up with them.
  Done in 0.170.0. Per-client per-second median
  absolute deviation: `mad_ms_by_client` (client
  indices as strings, that client's median of
  |latency - its p50| from the per-client latencies
  parallel to the per-client completion times) on each
  JSON `time_series` bucket, per-client MAD columns
  after the per-op MAD columns in the Markdown
  latency-over-time table, and `client_0_mad_ms`-style
  columns after the per-op MAD columns in the CSV,
  appended so existing positions do not move; null/n/a
  for a client that completed nothing that second and
  for a result built before per-client completion times
  were kept or whose per-client latencies do not line
  up with them. Done in 0.171.0. Overall per-second
  geometric mean latency: `geomean_ms` (exp of the
  mean of log latencies from the same per-second
  samples) on each JSON `time_series` bucket, a
  geomean column after the per-client MAD columns in
  the Markdown latency-over-time table, and a
  `geomean_ms` column after the per-client MAD
  columns in the CSV, appended so existing positions
  do not move; 0.0 in a second with no ops, null/n/a
  for a bucket built before geomean was kept whose
  max differs from its min. Done in 0.172.0. Per-op
  per-second geometric mean latency:
  `geomean_ms_by_op` (that op's exp of the mean of
  its log latencies from the per-op latencies
  parallel to the per-op completion times) on each
  JSON `time_series` bucket, per-op geomean columns
  after the overall geomean column in the Markdown
  latency-over-time table, and `set_geomean_ms`-style
  columns after `geomean_ms` in the CSV, appended so
  existing positions do not move; null/n/a for an op
  that completed nothing that second and for a result
  built before per-op completion times were kept or
  whose per-op latencies do not line up with them.
  Done in 0.173.0. Per-client per-second geometric
  mean latency: `geomean_ms_by_client` (client
  indices as strings, that client's exp of the mean
  of its log latencies from the per-client latencies
  parallel to the per-client completion times) on
  each JSON `time_series` bucket, per-client geomean
  columns after the per-op geomean columns in the
  Markdown latency-over-time table, and
  `client_0_geomean_ms`-style columns after the
  per-op geomean columns in the CSV, appended so
  existing positions do not move; null/n/a for a
  client that completed nothing that second and for a
  result built before per-client completion times
  were kept or whose per-client latencies do not line
  up with them. Done in 0.174.0. Overall per-second
  harmonic mean latency: `harmonic_ms` (the
  reciprocal of the mean of the reciprocal latencies
  from the same per-second samples) on each JSON
  `time_series` bucket, a harmonic column after the
  per-client geomean columns in the Markdown
  latency-over-time table, and a `harmonic_ms` column
  after the per-client geomean columns in the CSV,
  appended so existing positions do not move; 0.0 in
  a second with no ops or with a zero sample, null/n/a
  for a bucket built before harmonic was kept whose
  max differs from its min. Done in 0.175.0. Per-op
  per-second harmonic mean latency:
  `harmonic_ms_by_op` (that op's reciprocal of the
  mean of its reciprocal latencies from the per-op
  latencies parallel to the per-op completion times)
  on each JSON `time_series` bucket, per-op harmonic
  columns after the overall harmonic column in the
  Markdown latency-over-time table, and
  `set_harmonic_ms`-style columns after `harmonic_ms`
  in the CSV, appended so existing positions do not
  move; null/n/a for an op that completed nothing
  that second and for a result built before per-op
  completion times were kept or whose per-op
  latencies do not line up with them. Done in
  0.176.0. Per-client per-second harmonic mean
  latency: `harmonic_ms_by_client` (client indices
  as strings, that client's reciprocal of the mean
  of its reciprocal latencies from the per-client
  latencies parallel to the per-client completion
  times) on each JSON `time_series` bucket,
  per-client harmonic columns after the per-op
  harmonic columns in the Markdown
  latency-over-time table, and
  `client_0_harmonic_ms`-style columns after the
  per-op harmonic columns in the CSV, appended so
  existing positions do not move; null/n/a for a
  client that completed nothing that second and for
  a result built before per-client completion times
  were kept or whose per-client latencies do not
  line up with them. Done in 0.177.0. Overall per-second RMS
  (quadratic mean) latency: `rms_ms` (the square
  root of the mean of the squared latencies from
  the same per-second samples) on each JSON
  `time_series` bucket, an rms column after the
  per-client harmonic columns in the Markdown
  latency-over-time table, and an `rms_ms` column
  after the per-client harmonic columns in the CSV,
  appended so existing positions do not move; 0.0
  in a second with no ops, null/n/a for a bucket
  built before rms was kept whose max differs from
  its min. Done in 0.178.0. Per-op per-second RMS
  (quadratic mean) latency: `rms_ms_by_op` (that
  op's square root of the mean of its squared
  latencies from the per-op latencies parallel to
  the per-op completion times) on each JSON
  `time_series` bucket, per-op rms columns after the
  overall rms column in the Markdown
  latency-over-time table, and `set_rms_ms`-style
  columns after `rms_ms` in the CSV, appended so
  existing positions do not move; null/n/a for an op
  that completed nothing that second and for a
  result built before per-op completion times were
  kept or whose per-op latencies do not line up with
  them. Done in 0.179.0. Per-client per-second RMS
  (quadratic mean) latency: `rms_ms_by_client`
  (client indices as strings, that client's square
  root of the mean of its squared latencies from the
  per-client latencies parallel to the per-client
  completion times) on each JSON `time_series`
  bucket, per-client rms columns after the per-op
  rms columns in the Markdown latency-over-time
  table, and `client_0_rms_ms`-style columns after
  the per-op rms columns in the CSV, appended so
  existing positions do not move; null/n/a for a
  client that completed nothing that second and for
  a result built before per-client completion times
  were kept or whose per-client latencies do not
  line up with them. Done in 0.180.0. Overall
  per-second trimean latency: `trimean_ms`
  ((p25 + 2*p50 + p75) / 4 of that second's
  latencies) on each JSON `time_series` bucket, a
  trimean column after the per-client rms columns in
  the Markdown latency-over-time table, and a
  `trimean_ms` column after the per-client rms
  columns in the CSV, appended so existing positions
  do not move; 0.0 in a second with no ops, null/n/a
  for a bucket built before trimean was kept whose
  quartiles cannot be derived. Done in 0.181.0.
  Per-op per-second trimean latency:
  `trimean_ms_by_op` (that op's (p25 + 2*p50 + p75)
  / 4 from the per-op latencies parallel to the
  per-op completion times) on each JSON
  `time_series` bucket, per-op trimean columns after
  the overall trimean column in the Markdown
  latency-over-time table, and
  `set_trimean_ms`-style columns after `trimean_ms`
  in the CSV, appended so existing positions do not
  move; null/n/a for an op that completed nothing
  that second and for a result built before per-op
  completion times were kept or whose per-op
  latencies do not line up with them. Done in
  0.182.0. Per-client per-second trimean latency:
  `trimean_ms_by_client` (client indices as strings,
  that client's (p25 + 2*p50 + p75) / 4 from the
  per-client latencies parallel to the per-client
  completion times) on each JSON `time_series`
  bucket, per-client trimean columns after the
  per-op trimean columns in the Markdown
  latency-over-time table, and
  `client_0_trimean_ms`-style columns after the
  per-op trimean columns in the CSV, appended so
  existing positions do not move; null/n/a for a
  client that completed nothing that second and for
  a result built before per-client completion times
  were kept or whose per-client latencies do not
  line up with them. Done in 0.183.0. Overall
  per-second midhinge latency: `midhinge_ms`
  ((p25 + p75) / 2 of that second's latencies) on
  each JSON `time_series` bucket, a midhinge column
  after the per-client trimean columns in the
  Markdown latency-over-time table, and a
  `midhinge_ms` column after the per-client trimean
  columns in the CSV, appended so existing
  positions do not move; 0.0 in a second with no
  ops, null/n/a for a bucket built before midhinge
  was kept whose quartiles cannot be derived. Done
  in 0.184.0. Per-op per-second midhinge latency:
  `midhinge_ms_by_op` (that op's (p25 + p75) / 2
  from the per-op latencies parallel to the per-op
  completion times) on each JSON `time_series`
  bucket, per-op midhinge columns after the overall
  midhinge column in the Markdown
  latency-over-time table, and
  `set_midhinge_ms`-style columns after
  `midhinge_ms` in the CSV, appended so existing
  positions do not move; null/n/a for an op that
  completed nothing that second and for a result
  built before per-op completion times were kept or
  whose per-op latencies do not line up with them.
  Done in 0.185.0. Per-client per-second midhinge
  latency: `midhinge_ms_by_client` (client indices
  as strings, that client's (p25 + p75) / 2 from
  the per-client latencies parallel to the
  per-client completion times) on each JSON
  `time_series` bucket, per-client midhinge columns
  after the per-op midhinge columns in the Markdown
  latency-over-time table, and
  `client_0_midhinge_ms`-style columns after the
  per-op midhinge columns in the CSV, appended so
  existing positions do not move; null/n/a for a
  client that completed nothing that second and
  for a result built before per-client completion
  times were kept or whose per-client latencies do
  not line up with them. Done in 0.186.0. Overall
  per-second midrange latency: `midrange_ms`
  ((min + max) / 2 of that second's latencies) on
  each JSON `time_series` bucket, a midrange column
  after the per-client midhinge columns in the
  Markdown latency-over-time table, and a
  `midrange_ms` column after the per-client
  midhinge columns in the CSV, appended so existing
  positions do not move; 0.0 in a second with no
  ops, null/n/a for a bucket built before midrange
  was kept whose min/max cannot be derived. Done
  in 0.187.0. Per-op per-second midrange latency:
  `midrange_ms_by_op` (that op's (min + max) / 2
  from the per-op latencies parallel to the per-op
  completion times) on each JSON `time_series`
  bucket, per-op midrange columns after the overall
  midrange column in the Markdown
  latency-over-time table, and
  `set_midrange_ms`-style columns after
  `midrange_ms` in the CSV, appended so existing
  positions do not move; null/n/a for an op that
  completed nothing that second and for a result
  built before per-op completion times were kept or
  whose per-op latencies do not line up with them.
  Done in 0.188.0. Per-client per-second midrange
  latency: `midrange_ms_by_client` (client indices
  as strings, that client's (min + max) / 2 from
  the per-client latencies parallel to the
  per-client completion times) on each JSON
  `time_series` bucket, per-client midrange columns
  after the per-op midrange columns in the Markdown
  latency-over-time table, and
  `client_0_midrange_ms`-style columns after the
  per-op midrange columns in the CSV, appended so
  existing positions do not move; null/n/a for a
  client that completed nothing that second and
  for a result built before per-client completion
  times were kept or whose per-client latencies do
  not line up with them. Done in 0.189.0.
- ~~Tail-latency attribution: when p99 is high, break the slowest
  ops down by operation type, by client, by hot vs cold keys and
  by second, and name the factor that dominates the tail in both
  reports.~~ Done in 0.11.0.
- ~~Client-count sweep (`--sweep-clients 1,2,4,8`): re-run the
  same workload at several client counts, with ops/sec and p99
  per count in both reports.~~ Done in 0.10.0.
- ~~Run history (`--history` / `--show-history`): record each run
  in a local JSONL history file (`~/.kvbench/history.jsonl`) and
  show the ops/sec trend over time, with the change versus the
  previous run of the same backend.~~ Done in 0.9.0.
- ~~Keyspace-size sweep (`--sweep-keyspace 100,1000,10000,100000`):
  re-run the same workload at several keyspace sizes, with ops/sec
  and p99 per size in both reports.~~ Done in 0.8.0.
- ~~Per-key latency for hot keys (`--hot-keys N`): count, mean,
  p50/p95/p99 per key for the hottest keys by access count, in both
  reports.~~ Done in 0.7.0.
- ~~Warmup phase (`--warmup 2s` / `1m`): run the same workload
  before measurement to warm caches and connections, with warmup
  ops and latencies excluded from both reports.~~ Done in 0.6.0.
- ~~Zipfian key distribution (`--distribution zipfian` /
  `--zipf-skew`): skewed traffic where a hot set of keys takes most
  of the ops, with the expected and measured hot-set hit rate in
  both reports.~~ Done in 0.5.0.
- ~~Duration mode (`--duration 10s` / `2m`): run for a fixed
  wall-clock time instead of a fixed op count, with the duration
  and computed throughput in both reports.~~ Done in 0.4.0.
- ~~Configurable read/write mix (`--mix read-heavy` / `80:20`) with
  per-operation stats in both reports.~~ Done in 0.3.0.
- ~~Compare mode: run the same workload against a second server and
  put both in one report.~~ Done in 0.2.4.
- ~~Latency over time (per-second buckets) to spot stalls.~~ Done in
  0.2.3.
- ~~Pipelined mode (N commands per round trip).~~ Done in 0.2.2.
- ~~Percentile histograms in the report.~~ Done in 0.2.1.
- ~~JSON output alongside Markdown.~~ Done in 0.2.0.
