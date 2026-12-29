# Load and failure tests

Every number here is in a result file under `loadtest/results/`, named next to it. They are laptop numbers: k6, Postgres, Redis, the mock providers and one gateway process all ran on the same Mac. "Not started" means that k6 had no free virtual user left, because earlier requests were still waiting. Those requests never reached the gateway.

In short, for the current design:

- One process handles 400 requests per second on this laptop. 500 was clean in two of six runs. In the others the gateway fell behind and refused a part with a 503 (`usage_backlog_full`).
- A provider that is killed costs no request. A provider that hangs costs the waiting requests its timeout, and no others.
- With Redis or Postgres stopped, the gateway keeps answering within its fallback rules.

## Setup

- Apple M2 (4 performance and 4 efficiency cores), 16 GB, macOS 27.2, plugged in. Docker Desktop with 8 CPUs and 7.7 GB.
- Non-streaming requests to the alias `mock`, a short prompt, `max_tokens` 16. The mock answers after a fixed 20 ms.
- Each step is 30 seconds at a constant arrival rate, first straight at the mock, then through the gateway. The difference is what the gateway adds.
- `gateway_ms` is the gateway's own measurement, without the wait for the provider. It starts after the key check and counts whole milliseconds. k6 sees the whole way, so it measures more: at 400 per second 2.0 ms at the median, where `gateway_ms` says 0.
- Commands: `loadtest/run.sh "<rates>" 30s`, `loadtest/failure.sh <case>`, `loadtest/compare.sh <old image> <new image>`. After a new run, `python -m scripts.measured` copies the numbers for the public page out of the result files.

## The newest run, 29 December 2026

The code of this day, with nothing else running on the laptop, one run each. Files `20261229-072159.jsonl` (load), `failure-20261229-072644.jsonl` (killed) and `failure-20261229-072816.jsonl` (hangs).

| Requests/s | Direct p50 / p99 (ms) | Through gateway p50 / p99 (ms) | `gateway_ms` p50 / p99 | Answered 200 |
|---|---|---|---|---|
| 200 | 20.8 / 22.3 | 22.0 / 24.2 | 0 / 1 | 6,001 of 6,001 |
| 300 | 20.8 / 22.6 | 21.9 / 24.2 | 0 / 1 | 9,001 of 9,001 |
| 400 | 20.7 / 22.4 | 22.5 / 25.9 | 0 / 1 | 12,000 of 12,000 |
| 500 | 20.6 / 22.2 | 22.1 / 31.5 | 0 / 2 | 15,001 of 15,001 |

- Every request was started and answered, and each has its usage row.
- **A provider is killed** at 50 requests per second: 1,501 of 1,501 answered.
- **A provider hangs** at 100 requests per second: all 2,546 requests that were started got an answer, the slowest after 10.1 s. 455 were not started.
- The public page and the README keep the numbers of 15 and 26 December.

## Load, 15 December 2026

Nothing else was running on the laptop. Files `20261215-054923.jsonl` (200 and 300) and `20261215-083308.jsonl` (400 and 500).

| Requests/s | Direct p50 / p99 (ms) | Through gateway p50 / p99 (ms) | `gateway_ms` p50 / p99 | Answered 200 | 503 | Not started |
|---|---|---|---|---|---|---|
| 200 | 21.6 / 82.2 | 23.1 / 527.9 | 0 / 29 | 6,000 of 6,000 | 0 | 0 |
| 300 | 21.6 / 22.5 | 22.9 / 25.2 | 0 / 1 | 9,001 of 9,001 | 0 | 0 |
| 400 | 21.5 / 22.5 | 23.5 / 43.2 | 0 / 3 | 12,001 of 12,001 | 0 | 0 |
| 500 | 21.7 / 22.4 | 322.5 / 13,850 | 42 / 88 | 8,292 of 14,421 | 6,129 | 580 |

- At 400 the median through the gateway is 2.0 ms above the direct one.
- The 200 step came first, and the direct run just before it had a long tail as well (p99 82 ms).
- At 500 the mock alone stayed at 22.4 ms at p99, so the slowdown is in the gateway. There are 8,292 answers and 8,292 usage rows, so no row was lost.
- **What the 503s are.** I ran 500 a second time (`20261215-130812.jsonl`: 8,862 answered, 5,454 got 503, 684 not started). In `/admin/refusals` all 5,454 are `usage_backlog_full` (`refusals-20261215-130812.json`): the process was behind, and the queue refused new work.

## Faster server libraries and a pool per provider, 26 December 2026

**What was slow.** The gateway container used up to 100% of one core during the 400 step on 14 December, so the limit is the CPU time of one Python process. The image ran uvicorn on plain asyncio and `h11`, both pure Python. I added `uvloop`, `httptools` and `hiredis`, which uvicorn and redis-py pick up by themselves. In a `cProfile` of the new build at 200 requests per second the HTTP client (`httpx` and `httpcore`) is the largest part of what is left. `httpcore` looks at every idle connection on each request, so I kept the limit of 50 idle ones.

**How I compare.** `loadtest/compare.sh` runs old, new, new, old, so a slow drift of the laptop hits both. Every turn starts with 3 seconds that are not counted. The script reads the CPU time of the gateway container, which says more than latency on a busy laptop. It does not run on battery, waits up to 3 minutes until the laptop is calm (load average under 4), and throws the result away when the mock alone is slow.

Two full comparisons, `loadtest/compare.sh gateway:e71d334 gateway:final "400 600" 8s`, files `compare-20261226-234844.jsonl` and `compare-20261226-233423.jsonl`. "Before" is commit e71d334. Each line is one 8 second step.

| File | Requests/s | Build | Answered 200 | 503 | Not started by k6 | p50 / p99 (ms) | Gateway CPU per request (ms) |
|---|---|---|---|---|---|---|---|
| 234844 | 400 | before | 3,201 | 0 | 0 | 23.6 / 38.9 | 1.82 |
| 234844 | 400 | after | 3,201 | 0 | 0 | 23.0 / 34.6 | 1.57 |
| 234844 | 400 | after | 3,201 | 0 | 0 | 22.9 / 29.3 | 1.53 |
| 234844 | 400 | before | 3,200 | 0 | 0 | 23.6 / 45.5 | 1.81 |
| 234844 | 600 | before | 4,036 | 606 | 159 | 822 / 1,907 | 1.87 |
| 234844 | 600 | after | 4,704 | 0 | 101 | 659 / 3,302 | 2.28 |
| 234844 | 600 | after | 3,101 | 1,029 | 671 | 1,220 / 7,762 | 2.55 |
| 234844 | 600 | before | 2,610 | 1,710 | 480 | 650 / 8,827 | 2.53 |
| 233423 | 400 | before | 3,201 | 0 | 0 | 25.1 / 1,707 | 2.39 |
| 233423 | 400 | after | 3,201 | 0 | 0 | 23.0 / 31.7 | 1.56 |
| 233423 | 400 | after | 3,115 | 0 | 86 | 316 / 3,531 | 2.72 |
| 233423 | 400 | before | 2,725 | 0 | 475 | 872 / 6,929 | 4.05 |
| 233423 | 600 | before | 2,569 | 1,689 | 542 | 652 / 9,056 | 2.60 |
| 233423 | 600 | after | 4,433 | 0 | 368 | 40 / 3,397 | 2.17 |
| 233423 | 600 | after | 2,858 | 0 | 1,414 | 3,610 / 10,093 | 4.81 |
| 233423 | 600 | before | 701 | 1,723 | 1,650 | 2,805 / 12,040 | 5.98 |

The last two rows add up to less than the 4,800 requests of a step. I think the others were still open 5 s after the end, when k6 cuts them off without counting them.

- In the calm comparison (234844) a request at 400 per second costs the gateway about 1.55 ms of CPU instead of 1.8, around 15% less. The new build also has a connection pool for each provider, so the 15% is for both changes together.
- 600 per second is too much for one process in both builds. Over its four steps at 600 the new one answered 15,096 requests against 9,916, and refused 1,029 against 5,728.
- In 233423 other work was running on the laptop, and the later turns are worse for both builds.

**A provider hangs, 100 requests per second** (`RATE=100 MAX_VUS=3000 loadtest/failure.sh provider_hang`, one run each, files `failure-100rps-20261226-e71d334.jsonl` and `failure-100rps-20261226-final.jsonl`). The first provider stops answering 10 seconds in, and about 1,000 requests are waiting on it before its 10 second timeout opens the breaker. That is more than the 500 connections all providers used to share.

| Build | Answered 200 | Errors | Not started by k6 | p50 | Slowest |
|---|---|---|---|---|---|
| before | 2,157 | 0 | 844 | 2,617 ms | 17,989 ms |
| after | 2,531 | 0 | 470 | 25 ms | 11,119 ms |

The requests that already wait still have to wait out the 10 s, because a non-streaming call has no earlier sign that a provider hangs. At 50 requests per second the two builds are the same (1,273 and 1,274 answered, `failure-20261226-e71d334.jsonl` and `failure-20261226-final.jsonl`), because 500 waiting requests just fit in the old pool. In the same two files a killed provider cost nothing: 1,500 of 1,500 and 1,501 of 1,501 answered.

## Failure runs, 15 December 2026

`loadtest/failure.sh` sends 50 requests per second to `mock` (then `mock-b`) for 30 seconds and breaks one thing 10 seconds in. Before each run it restarts the gateway and resets the mocks. The mocks add no latency here. File `failure-20261215-055137.jsonl`.

| What broke | Requests sent | 200 | 429 | 503 | Not started | Usage rows |
|---|---|---|---|---|---|---|
| `mock` container killed | 1,501 | 1,501 | 0 | 0 | 0 | 1,501, all `ok`: 504 mock, 997 mock-b |
| `mock` hangs (accepts, never answers) | 1,274 | 1,274 | 0 | 0 | 226 | 1,274, all `ok`: 500 mock, 774 mock-b |
| Redis stopped | 1,501 | 521 | 724 | 256 | 0 | 521, all `ok` (mock) |
| Postgres stopped | 1,500 | 1,500 | 0 | 0 | 0 | 1,500, all `ok` (mock) |

- **Killed provider.** The next provider answered every request. The slowest took 3.0 s, the connect timeout.
- **Hung provider.** Every request that reached `mock` after it hung waited 10 s and then got its answer from `mock-b`. When the breaker opened, later requests skipped `mock`.
- **Redis stopped.** After an error that does not prove that Redis is gone, the gateway answers 503 for 5 s, and the 256 fit those 5 seconds. After that the buckets in memory allow the key 10 requests a minute, and the rest get 429. Requests stayed fast (p99 7.3 ms). In a run of 14 December (`failure-20261214-175648.jsonl`) no request got a 503: 517 were answered and 984 got 429.
- **Postgres stopped.** The key was still in the Redis cache, so all requests were answered, and the 1,500 usage rows were written after Postgres came back. When the cached key runs out during the outage, requests get 503 `auth_unavailable`: 750 of 1,500 in the run of 14 December (`failure-20261214-210757.jsonl`).

## Shutdown with a stream open

I opened a streamed request and ran `docker compose stop` 3 s into it (`shutdown-20261215-055528.txt`). The client got all 404 data lines and `data: [DONE]`, and the usage row was there after the restart: status `ok`, 39 prompt and 400 completion tokens. A stream longer than the 10 s grace time is cancelled and written as `client_cancelled` (`tests/integration/test_shutdown.py`).

## Earlier runs, 14 December 2026

On the code of that day, with an editor, a browser and other dev servers open. I keep these apart from the later runs.

| Requests/s | Direct p50 / p99 (ms) | Through gateway p50 / p99 (ms) | gateway_ms p50 / p99 | Failed | Not started by k6 | File |
|---|---|---|---|---|---|---|
| 50 | 23.5 / 29.2 | 25.7 / 38.0 | 0 / 1 | 0 | 0 | `20261214-205505.jsonl` |
| 100 | 22.0 / 24.3 | 23.8 / 41.4 | 0 / 1 | 0 | 0 | `20261214-205505.jsonl` |
| 200 | 21.8 / 30.6 | 23.0 / 31.1 | 0 / 1 | 0 | 0 | `20261214-205505.jsonl` |
| 300 | 21.7 / 24.1 | 22.9 / 26.0 | 0 / 1 | 0 | 0 | `20261214-210028.jsonl` |
| 400 | 21.7 / 32.2 | 24.4 / 6,957 | 0 / 698 | 0 | 837 | `20261214-205505.jsonl` |
| 400 | 21.6 / 22.3 | 24.6 / 6,997 | 1 / 1,043 | 0 | 730 | `20261214-210028.jsonl` |
| 500 | 21.6 / 22.3 | 1,983 / 13,333 | 28 / 2,378 | 706 (503) | 3,029 | `20261214-210028.jsonl` |
| 500 | 21.9 / 23.6 | 26.6 / 712 | 1 / 61 | 0 | 0 | `20261214-145030.jsonl` |
| 600 | 21.7 / 23.0 | 759 / 5,772 | 55 / 147 | 2,969 | 379 | `20261214-145030.jsonl` |
| 700 | 21.6 / 22.7 | 991 / 9,691 | 57 / 213 | 5,768 | 1,167 | `20261214-145030.jsonl` |
| 800 | 21.6 / 22.5 | 31,342 / 50,628 | 24 / 219 | 674 | 18,598 | `20261214-144436.jsonl` |

- One run at 500, in the afternoon, answered all 15,001 requests. The four later runs at 500 did not, on that day and the next, so I give 400 as the limit of one process.
- 400 was at the edge: clean in the first run of the day (`20261214-144436.jsonl`, p99 26.3 ms) and behind in the two evening runs above. In the second of them the container's CPU climbed from 61% to 100% of one core (`docker-stats-20261214-210028.txt`).
- To see whether my limiter changes had caused that, I ran the older build (262d609) and the current one in turns (`ab-20261214-210425.jsonl`). The older build did no better, so it was the laptop:

| Build | Round | p50 / p99 (ms) | Not started by k6 | 503 |
|---|---|---|---|---|
| old (262d609) | 1 | 740 / 12,582 | 1,761 | 68 |
| current | 1 | 23.7 / 2,391 | 75 | 0 |
| old (262d609) | 2 | 24.4 / 7,972 | 863 | 0 |
| current | 2 | 23.0 / 28.8 | 0 | 0 |

- At 500 the gateway answered 11,266 requests but wrote only 10,578 usage rows ([incidents.md](incidents.md#usage-rows-lost-when-the-gateway-was-overloaded)). The same step after the fix (`20261214-213905.jsonl`): 7,304 answers and 7,304 rows, 7,096 refused with 503. The gateway's own p99 went from 2,378 to 44 ms, because requests past the queue size are refused at once instead of waiting.

## Concurrency test of the limiter

`LIMIT_TEST_RUNS=50 pytest -q -m concurrency` runs two tests 50 times each: 200 parallel requests against a key limit of 20, and 200 against a per-user limit of 5. All 100 passed (`concurrency-20261214-175829.txt`).
