# kvbench report

Generated: 2026-12-04T20:14:24.612691+00:00
Python: 3.12.3 on Linux x86_64 (CPython)
Command: `/home/hatch/workspace/projects/kvbench/kvbench/cli.py --host 127.0.0.1 --port 45931 --ops 20000 --clients 4 --sweep-keyspace 100,1000 --history --history-file /home/hatch/tmp/kvbench-smoke-history.jsonl`

## Workload

- Total ops: 20000
- Clients (threads): 4
- Keyspace: 1000 keys
- Key prefix: kvbench
- Key distribution: uniform
- Value size: 32 bytes
- Mix: SET 45 / GET 40 / INCR 10 / DEL 5
- Pipeline depth: 1 command(s) per round trip
- Socket timeout: 5 s
- Keyspace sweep: 100, 1,000 keys (the same workload re-run once per size; per-size ops/sec and p99 are in the Keyspace sweep section below)

## Results

| Backend | Ops | Ops/sec | Mean (ms) | p50 (ms) | p95 (ms) | p99 (ms) | Errors |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| cinder (127.0.0.1:45931) | 20000 | 12,688 | 0.292 | 0.089 | 0.252 | 1.091 | 0 |

## Keyspace sweep

### Keyspace sweep — cinder (127.0.0.1:45931)

| Keys | Ops | Ops/sec | Mean (ms) | p99 (ms) |
| ---: | ---: | ---: | ---: | ---: |
| 100 | 20000 | 14,421 | 0.268 | 0.685 |
| 1,000 | 20000 | 10,539 | 0.368 | 1.965 |

#### 100 keys — per-op latency histogram

SET (8967 ops)

- <= 0.1 ms: 4450 (49.6%) ########################################
- <= 0.25 ms: 4097 (45.7%) #####################################
- <= 0.5 ms: 268 (3.0%) ##
- <= 1 ms: 90 (1.0%) #
- <= 2 ms: 30 (0.3%) 
- <= 5 ms: 3 (0.0%) 
- <= 10 ms: 0 (0.0%) 
- <= 25 ms: 0 (0.0%) 
- <= 50 ms: 5 (0.1%) 
- <= 100 ms: 24 (0.3%) 

GET (8115 ops)

- <= 0.1 ms: 5743 (70.8%) ########################################
- <= 0.25 ms: 2140 (26.4%) ###############
- <= 0.5 ms: 156 (1.9%) #
- <= 1 ms: 36 (0.4%) 
- <= 2 ms: 17 (0.2%) 
- <= 5 ms: 5 (0.1%) 
- <= 10 ms: 0 (0.0%) 
- <= 25 ms: 0 (0.0%) 
- <= 50 ms: 2 (0.0%) 
- <= 100 ms: 16 (0.2%) 

INCR (1912 ops)

- <= 0.1 ms: 950 (49.7%) ########################################
- <= 0.25 ms: 868 (45.4%) #####################################
- <= 0.5 ms: 55 (2.9%) ##
- <= 1 ms: 25 (1.3%) #
- <= 2 ms: 7 (0.4%) 
- <= 5 ms: 0 (0.0%) 
- <= 10 ms: 0 (0.0%) 
- <= 25 ms: 0 (0.0%) 
- <= 50 ms: 1 (0.1%) 
- <= 100 ms: 6 (0.3%) 

DEL (1006 ops)

- <= 0.1 ms: 501 (49.8%) ########################################
- <= 0.25 ms: 454 (45.1%) ####################################
- <= 0.5 ms: 38 (3.8%) ###
- <= 1 ms: 11 (1.1%) #
- <= 2 ms: 1 (0.1%) 
- <= 5 ms: 0 (0.0%) 
- <= 10 ms: 0 (0.0%) 
- <= 25 ms: 0 (0.0%) 
- <= 50 ms: 0 (0.0%) 
- <= 100 ms: 1 (0.1%) 

#### 1,000 keys — per-op latency histogram

SET (9027 ops)

- <= 0.1 ms: 3985 (44.1%) ########################################
- <= 0.25 ms: 4033 (44.7%) ########################################
- <= 0.5 ms: 537 (5.9%) #####
- <= 1 ms: 211 (2.3%) ##
- <= 2 ms: 150 (1.7%) #
- <= 5 ms: 54 (0.6%) #
- <= 10 ms: 11 (0.1%) 
- <= 25 ms: 2 (0.0%) 
- <= 50 ms: 4 (0.0%) 
- <= 100 ms: 40 (0.4%) 

GET (7962 ops)

- <= 0.1 ms: 5537 (69.5%) ########################################
- <= 0.25 ms: 2093 (26.3%) ###############
- <= 0.5 ms: 186 (2.3%) #
- <= 1 ms: 63 (0.8%) 
- <= 2 ms: 44 (0.6%) 
- <= 5 ms: 16 (0.2%) 
- <= 10 ms: 2 (0.0%) 
- <= 25 ms: 0 (0.0%) 
- <= 50 ms: 2 (0.0%) 
- <= 100 ms: 19 (0.2%) 

INCR (1971 ops)

- <= 0.1 ms: 842 (42.7%) ######################################
- <= 0.25 ms: 889 (45.1%) ########################################
- <= 0.5 ms: 125 (6.3%) ######
- <= 1 ms: 53 (2.7%) ##
- <= 2 ms: 35 (1.8%) ##
- <= 5 ms: 12 (0.6%) #
- <= 10 ms: 8 (0.4%) 
- <= 25 ms: 0 (0.0%) 
- <= 50 ms: 0 (0.0%) 
- <= 100 ms: 7 (0.4%) 

DEL (1040 ops)

- <= 0.1 ms: 448 (43.1%) #####################################
- <= 0.25 ms: 479 (46.1%) ########################################
- <= 0.5 ms: 67 (6.4%) ######
- <= 1 ms: 21 (2.0%) ##
- <= 2 ms: 11 (1.1%) #
- <= 5 ms: 8 (0.8%) #
- <= 10 ms: 3 (0.3%) 
- <= 25 ms: 0 (0.0%) 
- <= 50 ms: 0 (0.0%) 
- <= 100 ms: 3 (0.3%) 


## Per-operation stats

### Per-operation stats — cinder (127.0.0.1:45931)

| Op | Ops | Ops/sec | Mean (ms) | p50 (ms) | p95 (ms) | p99 (ms) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| SET | 9027 | 5,727 | 0.401 | 0.099 | 0.296 | 1.736 |
| GET | 7962 | 5,051 | 0.210 | 0.075 | 0.201 | 0.791 |
| INCR | 1971 | 1,250 | 0.205 | 0.099 | 0.332 | 1.778 |
| DEL | 1040 | 660 | 0.131 | 0.101 | 0.237 | 0.591 |


## Tail-latency attribution

### Tail-latency attribution — cinder (127.0.0.1:45931)

Finding: no single factor dominates the tail

Slow ops are the 201 ops at or above the p99 latency of 1.091 ms.

| Op | Ops | p99 (ms) | Slow ops | Slow share |
| --- | ---: | ---: | ---: | ---: |
| SET | 9027 | 1.736 | 114 | 56.7% |
| GET | 7962 | 0.791 | 53 | 26.4% |
| INCR | 1971 | 1.778 | 28 | 13.9% |
| DEL | 1040 | 0.591 | 6 | 3.0% |

| Client | Ops | p99 (ms) | Slow ops | Slow share |
| ---: | ---: | ---: | ---: | ---: |
| 0 | 5000 | 1.092 | 51 | 25.4% |
| 1 | 5000 | 0.982 | 46 | 22.9% |
| 2 | 5000 | 1.066 | 49 | 24.4% |
| 3 | 5000 | 1.240 | 55 | 27.4% |

| Keys | Ops | p99 (ms) | Slow ops | Slow share |
| --- | ---: | ---: | ---: | ---: |
| hot | 199 | 2.474 | 4 | 2.0% |
| cold | 19801 | 1.075 | 197 | 98.0% |

Slow ops are spread out in time: they land in 2 of 2 seconds, and the busiest second holds 60% of them.


## Per-key latency (hottest keys)

### Per-key latency — cinder (127.0.0.1:45931)

| Key | Ops | Mean (ms) | p50 (ms) | p95 (ms) | p99 (ms) |
| --- | ---: | ---: | ---: | ---: | ---: |
| `kvbench:542` | 33 | 0.224 | 0.100 | 1.376 | 1.945 |
| `kvbench:278` | 32 | 0.121 | 0.084 | 0.222 | 1.001 |
| `kvbench:508` | 32 | 0.098 | 0.080 | 0.227 | 0.345 |
| `kvbench:142` | 31 | 0.098 | 0.097 | 0.195 | 0.217 |
| `kvbench:358` | 31 | 0.098 | 0.083 | 0.269 | 0.319 |


## Latency histograms

### Latency histogram — cinder (127.0.0.1:45931)

- <= 0.1 ms: 11575 (57.9%) ########################################
- <= 0.25 ms: 7417 (37.1%) ##########################
- <= 0.5 ms: 571 (2.9%) ##
- <= 1 ms: 214 (1.1%) #
- <= 2 ms: 97 (0.5%) 
- <= 5 ms: 57 (0.3%) 
- <= 10 ms: 9 (0.0%) 
- <= 25 ms: 0 (0.0%) 
- <= 50 ms: 6 (0.0%) 
- <= 100 ms: 54 (0.3%) 


## Per-operation latency histograms

### Per-operation latency histogram — cinder (127.0.0.1:45931)

SET (9027 ops)

- <= 0.1 ms: 4669 (51.7%) ########################################
- <= 0.25 ms: 3811 (42.2%) #################################
- <= 0.5 ms: 311 (3.4%) ###
- <= 1 ms: 109 (1.2%) #
- <= 2 ms: 50 (0.6%) 
- <= 5 ms: 30 (0.3%) 
- <= 10 ms: 4 (0.0%) 
- <= 25 ms: 0 (0.0%) 
- <= 50 ms: 5 (0.1%) 
- <= 100 ms: 38 (0.4%) 

GET (7962 ops)

- <= 0.1 ms: 5383 (67.6%) ########################################
- <= 0.25 ms: 2303 (28.9%) #################
- <= 0.5 ms: 151 (1.9%) #
- <= 1 ms: 65 (0.8%) 
- <= 2 ms: 30 (0.4%) 
- <= 5 ms: 13 (0.2%) 
- <= 10 ms: 2 (0.0%) 
- <= 25 ms: 0 (0.0%) 
- <= 50 ms: 1 (0.0%) 
- <= 100 ms: 14 (0.2%) 

INCR (1971 ops)

- <= 0.1 ms: 1006 (51.0%) ########################################
- <= 0.25 ms: 827 (42.0%) #################################
- <= 0.5 ms: 79 (4.0%) ###
- <= 1 ms: 30 (1.5%) #
- <= 2 ms: 14 (0.7%) #
- <= 5 ms: 11 (0.6%) 
- <= 10 ms: 2 (0.1%) 
- <= 25 ms: 0 (0.0%) 
- <= 50 ms: 0 (0.0%) 
- <= 100 ms: 2 (0.1%) 

DEL (1040 ops)

- <= 0.1 ms: 517 (49.7%) ########################################
- <= 0.25 ms: 476 (45.8%) #####################################
- <= 0.5 ms: 30 (2.9%) ##
- <= 1 ms: 10 (1.0%) #
- <= 2 ms: 3 (0.3%) 
- <= 5 ms: 3 (0.3%) 
- <= 10 ms: 1 (0.1%) 


## Latency over time

### Latency over time — cinder (127.0.0.1:45931)

| Second | Ops | Mean (ms) | Max (ms) |
| ---: | ---: | ---: | ---: |
| 0 | 14017 | 0.279 | 63.893 |
| 1 | 5983 | 0.321 | 62.972 |

## Notes

- Numbers are machine-dependent. Reproduce them with the command above on the same machine and server.
- The `baseline (dict)` backend is an in-process Python dict: no network, no persistence, no expiry. It is an upper bound on what this workload can do on this machine, not a fair head-to-head with a real server.
- Latencies are measured per operation around the client call, so they include network round-trip time for server backends.
- The Latency over time section buckets ops by the second they completed; a second with 0 ops marks a stall.
- The Per-operation stats section splits ops/sec and latency percentiles by operation (SET, GET, INCR, DEL), so a read-heavy mix shows whether reads or writes dominate the tail.
- The Per-operation latency histograms section draws the same log-spaced buckets per operation, so a slow op type's latency shape shows separately from the overall distribution instead of being swamped by the fast ops. The JSON report carries the same buckets per result under `histograms_by_op`.
- The Tail-latency attribution section names the factor the slowest ops come from: one operation type, one client, hot or cold keys, or a single slow second. Slow ops are the ops at or above the overall p99 latency; a factor only counts as dominant when slow ops land on it far more often than its share of all ops would predict. The JSON report carries the same breakdown per result under `tail`.
- The Per-key latency section shows count, mean, p50, p95 and p99 for the hottest keys by access count (top 5 by default, --hot-keys to change it): under a zipfian distribution these are the keys the skew concentrates on, so a hot key slower than the overall p99 points at contention on that key rather than the server as a whole. Counters report under their own key (`kvbench:counter:<rank>`).
- The Keyspace sweep section re-runs the same workload once per keyspace size, so ops/sec and p99 per size show how keyspace size affects throughput; the main results table above uses the base keyspace size. Each swept size also gets its own per-operation latency histograms, so a size where one op type slows down names the op. The JSON report carries the same buckets per sweep step under `keyspace_sweep[].histograms_by_op`.
