# kvbench report

Generated: 2026-12-04T21:10:56.726877+00:00
Python: 3.12.3 on Linux x86_64 (CPython)
Command: `/home/hatch/workspace/projects/kvbench/kvbench/cli.py --host 127.0.0.1 --port 45932 --ops 20000 --clients 4 --sweep-keyspace 100,1000 --history --history-file /home/hatch/tmp/kvbench-smoke-087-history.jsonl --output report.md`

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
| cinder (127.0.0.1:45932) | 20000 | 6,935 | 0.543 | 0.117 | 0.883 | 2.466 | 0 |

## Keyspace sweep

### Keyspace sweep — cinder (127.0.0.1:45932)

| Keys | Ops | Ops/sec | Mean (ms) | p99 (ms) |
| ---: | ---: | ---: | ---: | ---: |
| 100 | 20000 | 6,059 | 0.654 | 5.646 |
| 1,000 | 20000 | 7,669 | 0.510 | 2.928 |

#### 100 keys — per-op latency histogram

SET (8967 ops)

- <= 0.1 ms: 2318 (25.9%) ###################
- <= 0.25 ms: 5007 (55.8%) ########################################
- <= 0.5 ms: 477 (5.3%) ####
- <= 1 ms: 442 (4.9%) ####
- <= 2 ms: 392 (4.4%) ###
- <= 5 ms: 222 (2.5%) ##
- <= 10 ms: 32 (0.4%) 
- <= 25 ms: 12 (0.1%) 
- <= 50 ms: 6 (0.1%) 
- <= 100 ms: 59 (0.7%) 

GET (8115 ops)

- <= 0.1 ms: 3613 (44.5%) ########################################
- <= 0.25 ms: 3557 (43.8%) #######################################
- <= 0.5 ms: 259 (3.2%) ###
- <= 1 ms: 285 (3.5%) ###
- <= 2 ms: 230 (2.8%) ###
- <= 5 ms: 106 (1.3%) #
- <= 10 ms: 17 (0.2%) 
- <= 25 ms: 5 (0.1%) 
- <= 50 ms: 12 (0.1%) 
- <= 100 ms: 31 (0.4%) 

INCR (1912 ops)

- <= 0.1 ms: 445 (23.3%) ################
- <= 0.25 ms: 1123 (58.7%) ########################################
- <= 0.5 ms: 100 (5.2%) ####
- <= 1 ms: 78 (4.1%) ###
- <= 2 ms: 87 (4.6%) ###
- <= 5 ms: 54 (2.8%) ##
- <= 10 ms: 9 (0.5%) 
- <= 25 ms: 4 (0.2%) 
- <= 50 ms: 1 (0.1%) 
- <= 100 ms: 11 (0.6%) 

DEL (1006 ops)

- <= 0.1 ms: 209 (20.8%) #############
- <= 0.25 ms: 627 (62.3%) ########################################
- <= 0.5 ms: 52 (5.2%) ###
- <= 1 ms: 39 (3.9%) ##
- <= 2 ms: 29 (2.9%) ##
- <= 5 ms: 34 (3.4%) ##
- <= 10 ms: 8 (0.8%) #
- <= 25 ms: 0 (0.0%) 
- <= 50 ms: 1 (0.1%) 
- <= 100 ms: 7 (0.7%) 

#### 1,000 keys — per-op latency histogram

SET (9027 ops)

- <= 0.1 ms: 1204 (13.3%) #######
- <= 0.25 ms: 6611 (73.2%) ########################################
- <= 0.5 ms: 451 (5.0%) ###
- <= 1 ms: 348 (3.9%) ##
- <= 2 ms: 240 (2.7%) #
- <= 5 ms: 113 (1.3%) #
- <= 10 ms: 8 (0.1%) 
- <= 25 ms: 0 (0.0%) 
- <= 50 ms: 1 (0.0%) 
- <= 100 ms: 51 (0.6%) 

GET (7962 ops)

- <= 0.1 ms: 2386 (30.0%) ###################
- <= 0.25 ms: 5012 (62.9%) ########################################
- <= 0.5 ms: 222 (2.8%) ##
- <= 1 ms: 153 (1.9%) #
- <= 2 ms: 105 (1.3%) #
- <= 5 ms: 46 (0.6%) 
- <= 10 ms: 3 (0.0%) 
- <= 25 ms: 0 (0.0%) 
- <= 50 ms: 2 (0.0%) 
- <= 100 ms: 33 (0.4%) 

INCR (1971 ops)

- <= 0.1 ms: 295 (15.0%) ########
- <= 0.25 ms: 1435 (72.8%) ########################################
- <= 0.5 ms: 91 (4.6%) ###
- <= 1 ms: 60 (3.0%) ##
- <= 2 ms: 51 (2.6%) #
- <= 5 ms: 22 (1.1%) #
- <= 10 ms: 3 (0.2%) 
- <= 25 ms: 1 (0.1%) 
- <= 50 ms: 0 (0.0%) 
- <= 100 ms: 13 (0.7%) 

DEL (1040 ops)

- <= 0.1 ms: 145 (13.9%) ########
- <= 0.25 ms: 752 (72.3%) ########################################
- <= 0.5 ms: 54 (5.2%) ###
- <= 1 ms: 28 (2.7%) #
- <= 2 ms: 39 (3.8%) ##
- <= 5 ms: 18 (1.7%) #
- <= 10 ms: 1 (0.1%) 
- <= 25 ms: 0 (0.0%) 
- <= 50 ms: 0 (0.0%) 
- <= 100 ms: 3 (0.3%) 


## Per-operation stats

### Per-operation stats — cinder (127.0.0.1:45932)

| Op | Ops | Ops/sec | Mean (ms) | p50 (ms) | p95 (ms) | p99 (ms) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| SET | 9027 | 3,130 | 0.683 | 0.130 | 0.993 | 4.072 |
| GET | 7962 | 2,761 | 0.295 | 0.106 | 0.250 | 1.057 |
| INCR | 1971 | 683 | 0.838 | 0.132 | 1.005 | 3.828 |
| DEL | 1040 | 361 | 0.664 | 0.127 | 0.983 | 2.947 |


## Tail-latency attribution

### Tail-latency attribution — cinder (127.0.0.1:45932)

Finding: SET dominates the tail — p99 4.072 ms vs 2.466 ms overall, and 59% of slow ops are SET (vs 45% of all ops)

Slow ops are the 201 ops at or above the p99 latency of 2.466 ms.

| Op | Ops | p99 (ms) | Slow ops | Slow share |
| --- | ---: | ---: | ---: | ---: |
| SET | 9027 | 4.072 | 119 | 59.2% |
| GET | 7962 | 1.057 | 43 | 21.4% |
| INCR | 1971 | 3.828 | 27 | 13.4% |
| DEL | 1040 | 2.947 | 12 | 6.0% |

| Client | Ops | p99 (ms) | Slow ops | Slow share |
| ---: | ---: | ---: | ---: | ---: |
| 0 | 5000 | 2.458 | 50 | 24.9% |
| 1 | 5000 | 1.950 | 43 | 21.4% |
| 2 | 5000 | 2.612 | 52 | 25.9% |
| 3 | 5000 | 2.750 | 56 | 27.9% |

| Keys | Ops | p99 (ms) | Slow ops | Slow share |
| --- | ---: | ---: | ---: | ---: |
| hot | 199 | 61.434 | 3 | 1.5% |
| cold | 19801 | 2.458 | 198 | 98.5% |

Slow ops are spread out in time: they land in 3 of 3 seconds, and the busiest second holds 35% of them.


## Per-key latency (hottest keys)

### Per-key latency — cinder (127.0.0.1:45932)

| Key | Ops | Mean (ms) | p50 (ms) | p95 (ms) | p99 (ms) |
| --- | ---: | ---: | ---: | ---: | ---: |
| `kvbench:542` | 33 | 2.264 | 0.108 | 2.166 | 67.208 |
| `kvbench:278` | 32 | 0.240 | 0.144 | 0.903 | 1.381 |
| `kvbench:508` | 32 | 0.152 | 0.115 | 0.227 | 1.022 |
| `kvbench:142` | 31 | 0.164 | 0.125 | 0.414 | 0.465 |
| `kvbench:358` | 31 | 0.276 | 0.149 | 1.317 | 2.378 |


## Latency histograms

### Latency histogram — cinder (127.0.0.1:45932)

- <= 0.1 ms: 4015 (20.1%) ############
- <= 0.25 ms: 13592 (68.0%) ########################################
- <= 0.5 ms: 866 (4.3%) ###
- <= 1 ms: 860 (4.3%) ###
- <= 2 ms: 434 (2.2%) #
- <= 5 ms: 106 (0.5%) 
- <= 10 ms: 18 (0.1%) 
- <= 25 ms: 0 (0.0%) 
- <= 50 ms: 0 (0.0%) 
- <= 100 ms: 109 (0.5%) 


## Per-operation latency histograms

### Per-operation latency histogram — cinder (127.0.0.1:45932)

SET (9027 ops)

- <= 0.1 ms: 1127 (12.5%) #######
- <= 0.25 ms: 6406 (71.0%) ########################################
- <= 0.5 ms: 511 (5.7%) ###
- <= 1 ms: 550 (6.1%) ###
- <= 2 ms: 294 (3.3%) ##
- <= 5 ms: 61 (0.7%) 
- <= 10 ms: 15 (0.2%) 
- <= 25 ms: 0 (0.0%) 
- <= 50 ms: 0 (0.0%) 
- <= 100 ms: 63 (0.7%) 

GET (7962 ops)

- <= 0.1 ms: 2512 (31.5%) ####################
- <= 0.25 ms: 5051 (63.4%) ########################################
- <= 0.5 ms: 195 (2.4%) ##
- <= 1 ms: 119 (1.5%) #
- <= 2 ms: 36 (0.5%) 
- <= 5 ms: 26 (0.3%) 
- <= 10 ms: 3 (0.0%) 
- <= 25 ms: 0 (0.0%) 
- <= 50 ms: 0 (0.0%) 
- <= 100 ms: 20 (0.3%) 

INCR (1971 ops)

- <= 0.1 ms: 261 (13.2%) ########
- <= 0.25 ms: 1381 (70.1%) ########################################
- <= 0.5 ms: 100 (5.1%) ###
- <= 1 ms: 127 (6.4%) ####
- <= 2 ms: 70 (3.6%) ##
- <= 5 ms: 13 (0.7%) 
- <= 10 ms: 0 (0.0%) 
- <= 25 ms: 0 (0.0%) 
- <= 50 ms: 0 (0.0%) 
- <= 100 ms: 19 (1.0%) #

DEL (1040 ops)

- <= 0.1 ms: 115 (11.1%) ######
- <= 0.25 ms: 754 (72.5%) ########################################
- <= 0.5 ms: 60 (5.8%) ###
- <= 1 ms: 64 (6.2%) ###
- <= 2 ms: 34 (3.3%) ##
- <= 5 ms: 6 (0.6%) 
- <= 10 ms: 0 (0.0%) 
- <= 25 ms: 0 (0.0%) 
- <= 50 ms: 0 (0.0%) 
- <= 100 ms: 7 (0.7%) 


## Latency over time

### Latency over time — cinder (127.0.0.1:45932)

| Second | Ops | Mean (ms) | Max (ms) |
| ---: | ---: | ---: | ---: |
| 0 | 8128 | 0.454 | 65.560 |
| 1 | 7020 | 0.565 | 68.597 |
| 2 | 4852 | 0.661 | 64.780 |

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
