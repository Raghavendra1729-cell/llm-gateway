# Load and failure tests

Every number here is in a result file under `loadtest/results/`, named next to it. The newest runs are the comparison of 2026-12-26 below. The ones before are from the morning of 2026-12-15 (`20261215-054923.jsonl`, `20261215-083308.jsonl`, `failure-20261215-055137.jsonl`, `shutdown-20261215-055528.txt`). The older ones are from 2026-12-14, before the response cache was removed and the refusal counters and default `max_tokens` were added. I have not re-run the comparison with the old build on the current code. The 2026-12-14 rows describe the code of that day, and I keep them separate from the 2026-12-15 runs.

## 2026-12-26: faster server libraries and a pool per provider

**What was slow.** On 2026-12-14 the gateway container went from 61% to 100% of one core during the 400 step, so the limit is the CPU time of one Python process, not Postgres or Redis. The image ran uvicorn on plain asyncio and `h11`, both pure Python. I added `uvloop`, `httptools` and `hiredis`, which uvicorn and redis-py pick up by themselves, so no gateway code changed for it. A `cProfile` of the new build at 200 requests per second shows the HTTP client (`httpx` and `httpcore`) as the largest part of what is left. `httpcore` polls every idle connection on each request, so I kept the limit of 50 idle connections.

**How I compare now.** `loadtest/compare.sh <old image> <new image>` fixes three problems of my first runs: the order is old, new, new, old, so a slow drift of the laptop hits both; every turn has 3 seconds of warm-up that is not counted; and it reads the CPU time of the gateway container from its cgroup, which says more than latency on a busy laptop. It refuses to run on battery, waits for a load average under 4, and throws the result away when the mock alone is slow (p99 above 60 ms).

Two full comparisons, `loadtest/compare.sh gateway:e71d334 gateway:final "400 600" 8s`, files `compare-20261226-233423.jsonl` and `compare-20261226-234844.jsonl`. "Before" is commit e71d334. Each line below is one 8 second step.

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

What I take from it:

- In the calm comparison (234844) a request at 400 per second costs the gateway about 1.55 ms of CPU instead of 1.8, around 15% less. That is the gain I can explain and repeat.
- 600 per second is too much for one process in both builds. The new one answered more: 15,096 requests with 200 over its four 600 steps against 9,916, and refused 1,029 against 5,728. It still queues for seconds, so I do not claim 600.
- In 233423 the later turns are worse for both builds. Other work was running on the laptop, and that is why the order is old, new, new, old.
- A step is only 8 seconds, so these are for comparing two builds, not for a capacity number.

**Provider hangs, 100 requests per second** (`RATE=100 MAX_VUS=3000 loadtest/failure.sh provider_hang`, one run each, files `failure-100rps-20261226-e71d334.jsonl` and `failure-100rps-20261226-final.jsonl`). The first provider stops answering 10 seconds in, and about 1,000 requests are waiting on it before its 10 second timeout opens the breaker. That is more than the 500 connections all providers used to share.

| Build | Answered 200 | Errors | Not started by k6 | p50 | Slowest |
|---|---|---|---|---|---|
| before | 2,157 | 0 | 844 | 2,617 ms | 17,989 ms |
| after | 2,531 | 0 | 470 | 25 ms | 11,119 ms |

At 50 requests per second the two builds are the same (1,273 and 1,274 answered, p90 10.0 s, `failure-20261226-e71d334.jsonl` and `failure-20261226-final.jsonl`): 500 waiting requests just fit in the old pool. So the shared pool was not why k6 could not start 226 requests in the older runs, which is what I had guessed. The 10 seconds that remain are the mock's `timeout_s`: a non-streaming call has no earlier sign that the provider hangs.

**Provider killed, 50 requests per second** (same two files): 1,500 of 1,500 and 1,501 of 1,501 answered 200.

## Setup

- Machine: Apple M2 (4 performance and 4 efficiency cores), 16 GB, macOS 27.2, plugged in. Docker Desktop VM with 8 CPUs and 7.7 GB.
- Everything ran on this one laptop at the same time: k6 on the Mac, and Postgres, Redis, the two mock providers and the gateway (one uvicorn process) in Compose. On 2026-12-14 other apps (editor, browser) were open and three idle dev servers from my other projects were running; the 2026-12-15 runs were on AC power with nothing else running. So the numbers say how one gateway process behaves next to its load generator on a laptop, not what it would do on a server.
- Request: non-streaming, alias `mock`, a short prompt, `max_tokens` 16. The mock answers after a fixed 20 ms (`MOCK_LATENCY_MS=20`, the script's default).
- Each step is 30 seconds at a constant arrival rate. Every rate is run twice: straight at the mock, then through the gateway. The difference is what the gateway adds.
- The gateway also writes `gateway_ms` on every usage row: the time spent inside the gateway, not waiting on the provider. It is stored in whole milliseconds, so 0 means under 1 ms.
- Commands: `loadtest/run.sh` (the default rates 50, 100, 200, 400) and `loadtest/run.sh "300 400 500" 30s` on 2026-12-14; `loadtest/run.sh "200 300" 30s` and `loadtest/run.sh "400 500" 30s` on 2026-12-15.

## Results

### 2026-12-15, current code

`loadtest/run.sh "200 300" 30s`, file `20261215-054923.jsonl`:

| Requests/s | Direct p50 / p99 (ms) | Through gateway p50 / p99 (ms) | gateway_ms p50 / p99 | Answered 200 | Not started by k6 |
|---|---|---|---|---|---|
| 200 | 21.6 / 82.2 | 23.1 / 527.9 | 0 / 29 | 6,000 of 6,000 | 0 |
| 300 | 21.6 / 22.5 | 22.9 / 25.2 | 0 / 1 | 9,001 of 9,001 | 0 |

No request failed in either step. The 300 step looks like the 2026-12-14 ones. The 200 step has a tail I cannot explain: p99 528 ms and slowest 1,235 ms through the gateway, and `gateway_ms` p99 of 29 ms, against at most 1 ms in every other step in these files at 300 or below. The direct run just before it also had a tail (p99 82 ms, slowest 361 ms), so some of it came from the machine. It was the first step after the run started and I did not repeat it. I ran 400 and 500 afterwards, below.

I ran 400 and 500 later that morning with `loadtest/run.sh "400 500" 30s`, file `20261215-083308.jsonl` (current code; I ran it on AC power with nothing else running, which the file does not record):

| Requests/s | Requests through gateway | 200 / 429 / 503 | Not started by k6 | Direct p50 / p99 (ms) | Through gateway p50 / p99 (ms) | gateway_ms p50 / p99 | Usage rows / 200s |
|---|---|---|---|---|---|---|---|
| 400 | 12,001 | 12,001 / 0 / 0 | 0 | 21.5 / 22.5 | 23.5 / 43.2 | 0 / 3 | 12,001 / 12,001 |
| 500 | 14,421 | 8,292 / 0 / 6,129 | 580 | 21.7 / 22.4 | 322.5 / 13,850 | 42 / 88 | 8,292 / 8,292 |

Direct to the mock both steps were clean: 12,001 and 15,000 requests, all 200, nothing dropped (same file). Through the gateway, 400 requests per second was clean: every request got 200, nothing was dropped, p50 was 2.0 ms above the direct p50, and `gateway_ms` was 0 ms at p50 and 3 ms at p99. The p99 of 43.2 ms is about 21 ms above the direct p99 and the slowest request took 139.8 ms. 500 requests per second broke: 6,129 of 14,421 requests got 503 (42.5%), 580 more were not started by k6, p50 was 322 ms, p90 5,954 ms, p99 13,850 ms and the slowest 29,730 ms. The gateway's own time rose to 42 ms at p50 and 88 ms at p99, and the 8,292 usage rows match the 8,292 answers with 200, so no rows were lost. The mock hit directly at 500 stayed at p99 22.4 ms, so the slowdown is in the gateway or what it depends on, not the mock.

`20261215-083308.jsonl` does not say which 503 it was. k6 only counts status codes, and I did not read the gateway logs or `/admin/refusals` after the run. Reading the code, the 503s a request can get are `usage_backlog_full` (`app/services/usage.py`), `limiter_unavailable` and `budget_unavailable` (`app/services/limiter.py`), `auth_unavailable` (`app/services/auth.py`) and `no_provider_available` (`app/services/router.py`, for example if failures opened a breaker). A wait for a free connection to the provider (5 s pool wait in `app/clients/provider.py`) is a timeout towards the provider, which I expect to be a failover or a 504 rather than a 503, but I have not checked that. I have not shown which of these happened, so I give no cause.

Compared with 2026-12-14, not merged: at 400 the 2026-12-15 run was clean (`20261215-083308.jsonl`), as `20261214-144436.jsonl` had been, while `20261214-205505.jsonl` and `20261214-210028.jsonl` had p99 near 7 s and 730 to 837 requests not started. One clean run on the current code against two bad ones on the older code does not show 400 is stable, so I still read it as the edge. At 500 the gateway was overloaded on both days: `20261214-210028.jsonl` had 706 503s and p99 13,333 ms, the rerun after the usage slot change (`20261214-213905.jsonl`) had 7,096 503s, and `20261215-083308.jsonl` had 6,129 503s and p99 13,850 ms. The code differs between those runs, so I do not rank them.

### 2026-12-14

| Requests/s | Direct p50 / p99 (ms) | Through gateway p50 / p99 (ms) | gateway_ms p50 / p99 | Failed | Not started by k6 | File |
|---|---|---|---|---|---|---|
| 50 | 23.5 / 29.2 | 25.7 / 38.0 | 0 / 1 | 0 | 0 | `20261214-205505.jsonl` |
| 100 | 22.0 / 24.3 | 23.8 / 41.4 | 0 / 1 | 0 | 0 | `20261214-205505.jsonl` |
| 200 | 21.8 / 30.6 | 23.0 / 31.1 | 0 / 1 | 0 | 0 | `20261214-205505.jsonl` |
| 300 | 21.7 / 24.1 | 22.9 / 26.0 | 0 / 1 | 0 | 0 | `20261214-210028.jsonl` |
| 400 | 21.7 / 32.2 | 24.4 / 6,957 | 0 / 698 | 0 | 837 | `20261214-205505.jsonl` |
| 400 | 21.6 / 22.3 | 24.6 / 6,997 | 1 / 1,043 | 0 | 730 | `20261214-210028.jsonl` |
| 500 | 21.6 / 22.3 | 1,983 / 13,333 | 28 / 2,378 | 706 (503) | 3,029 | `20261214-210028.jsonl` |

Files are in `loadtest/results/`. "Not started" means k6 had no free virtual user left, because the earlier requests were still waiting. Those requests never reached the gateway.

What the table shows:

- Up to 300 requests per second every request succeeded in every 2026-12-14 run, `gateway_ms` was at most 1 ms at p99, and the p50 through the gateway was 1.2 to 2.2 ms above the direct p50. That meets the latency and throughput targets in REQUIREMENTS.md for those runs.
- The p99 through the gateway at 50 and 100 requests per second (38.0 and 41.4 ms) is 9 and 17 ms above the direct p99, while `gateway_ms` stayed at 1 ms. So the extra time is outside the part the gateway times itself (uvicorn, sending the response, the hop to the mock inside Docker, or the laptop). I have not found which. It is unexplained.
- At 400 requests per second the single process fell behind in both 2026-12-14 evening runs: p50 is still normal but p99 is about 7 seconds and k6 could not start 730 to 837 requests. The gateway container's CPU, sampled with `docker stats` every few seconds during the second run (`docker-stats-20261214-210028.txt`), was between 45% and 50% of one core during the 300 step and climbed from 61% to 100% during the 400 step. It kept up once at 400 in the side-by-side check below, so 400 is mixed on this laptop: the 2026-12-14 runs were clean once and bad twice (plus one clean and one bad in the side-by-side check). The first run of that day, on the earlier build, had 400 clean (`20261214-144436.jsonl`), so the 400 result is not stable.
- At 500 it is overloaded. 706 requests got 503 and 688 usage rows were lost; both are explained under "What overload looked like" below.
- More throughput would need more uvicorn workers or more gateway containers. Limits and usage already live in Redis and Postgres, so copies share them; health and breaker state would not be shared.

### Compared with the first run of the day

The first load test, around 14:44 on 2026-12-14 on the build from before the limiter changes, had every request succeed at 400 requests per second (p99 26.3 ms) and a p99 of 712 ms at 500 (`20261214-144436.jsonl`, `20261214-145030.jsonl`). So the evening numbers are worse.

To check whether the limiter changes caused that, I built the old commit (262d609) as a second container next to the current one, on the same Postgres, Redis and mock, and ran 400 requests per second against each in turn, twice (`ab-20261214-210425.jsonl`):

| Build | Round | p50 / p99 (ms) | Not started by k6 | 503 |
|---|---|---|---|---|
| old (262d609) | 1 | 740 / 12,582 | 1,761 | 68 |
| current | 1 | 23.7 / 2,391 | 75 | 0 |
| old (262d609) | 2 | 24.4 / 7,972 | 863 | 0 |
| current | 2 | 23.0 / 28.8 | 0 | 0 |

The old build did no better than the current one, so the drop is not from the code changes. Something about the laptop was different in the evening. The current build also passed 400 cleanly once here, so 400 gave mixed results that day. On 2026-12-15 one 400 run on the current code was clean and 500 broke. I do not know what changed on the machine: `pmset -g therm` had recorded no thermal or CPU speed warning. One guess I could not check is that macOS put the Docker VM's busy thread on an efficiency core.

### What overload looked like

At 500 requests per second the gateway logged two things besides slow answers:

- 688 times `usage queue full, row dropped`. The gateway made 11,266 successful answers but wrote 10,578 usage rows. The queue is checked before a request is admitted (503 `usage_backlog_full` when it is full), but requests that were already admitted and finish while the queue is full lose their row. This is in `incidents.md`.
- A few Redis errors classed as "unsure" (a `ConnectionError`, most likely no free connection in the 100-connection pool while the event loop was too busy). Each one makes the limiter answer 503 `limiter_unavailable` for 5 seconds (see the Redis down decision).

k6 counts 503s but not their error codes, so I cannot say how the 706 split between `usage_backlog_full` and `limiter_unavailable`.

The Redis errors follow the Redis down decision as written: an error that does not show a refused connection is "unsure", so I left that alone.

After the usage slot change I ran the 500 step again (`20261214-213905.jsonl`): 7,304 answers with 200, 7,304 usage rows, 7,096 requests got 503 and 601 were not started by k6. The gateway's own time on the rows was p50 19 ms and p99 44 ms, against 28 ms and 2,378 ms before, because requests past the queue size are refused at once instead of waiting.

## Failure runs

`loadtest/failure.sh` sends 50 requests per second to the `mock` alias (mock first, then mock-b) for 30 seconds and breaks one thing 10 seconds in. Before each run it restarts the gateway and resets the mocks, so breaker state does not carry over. The mocks add no latency. "Not started" is k6's `dropped_iterations`: a request k6 was due to send but had no free virtual user for, so it was never sent.

### 2026-12-15, current code (`failure-20261215-055137.jsonl`)

| What broke | Requests sent | 200 | 429 | 503 | Not started | Usage rows |
|---|---|---|---|---|---|---|
| `mock` container killed | 1,501 | 1,501 | 0 | 0 | 0 | 1,501, all `ok`: 504 mock, 997 mock-b |
| `mock` hangs (accepts, never answers) | 1,274 | 1,274 | 0 | 0 | 226 | 1,274, all `ok`: 500 mock, 774 mock-b |
| Redis stopped | 1,501 | 521 | 724 | 256 | 0 | 521, all `ok` (mock) |
| Postgres stopped | 1,500 | 1,500 | 0 | 0 | 0 | 1,500, all `ok` (mock) |

What each row means, from the code:

- Killed provider: a refused connection happens before any byte reaches the client, so the router tries the next provider. No request was lost. The slowest request took 3.0 s (`max_ms` 3010). That is the 3 s connect timeout (`connect=3` in `app/clients/provider.py`), not a refusal: it waited out the connect against the killed container and then failed over. p99 was 7.6 ms.
- Hung provider: no request got an error, but 226 of the 1,500 that were due were never sent. The mock has `timeout_s: 10` in `providers.yaml`, and a non-streaming call has no first-token deadline, so every request that reached `mock` after it hung waited 10 s (p90 10,009 ms) before failing over to mock-b. The 226 were requests k6 could not start while those were waiting. I allowed 1,000 virtual users and did not find out why that was not enough. The gateway's connection pool was my guess, and the runs of 2026-12-26 show it was not the cause at this rate. The 1,274 that were sent all got 200 and a usage row.
- Redis stopped: 1,501 requests, 521 answered. The limiter (`app/services/limiter.py`, `app/clients/redis.py`) falls back to in-memory buckets only when the failure proves no command reached Redis (connection refused). Any other Redis error is "unsure", and for `REDIS_RETRY_S` (5 s) the gateway answers 503 `limiter_unavailable` rather than risk letting through more than the limit. The 256 503s are about 5 s of traffic at 50 requests per second, which fits one unsure window right after Redis stopped (connections that were open when it stopped fail differently from a refused one). I did not log the error class in this run, so that is my reading of the code. After the window the fallback allowed `FALLBACK_RPM` (10) requests per minute for the one key, and everything else got 429 with `Retry-After`: 724 of them. The 521 that passed are about the 500 sent before Redis stopped plus what the fallback let through. A 10 per minute fallback should add only about a dozen, so a gap of 8 or 9 is unexplained. Requests stayed fast (p99 7.3 ms) because Redis is skipped for 5 s between tries.
- Postgres stopped: all 1,500 answered, because the key was still in the Redis key cache (`KEY_CACHE_TTL_S`, 60 s) for the 20 s the database was down. Usage rows were queued in memory and written after Postgres came back (1,500 rows). This run does not show the failure case: a key that is not cached gets 503 `auth_unavailable`. The earlier run below does.

### 2026-12-14

Commands: `loadtest/failure.sh provider_killed provider_hang postgres_down` after the limiter and breaker changes (`failure-20261214-210757.jsonl`), and the Redis run earlier that afternoon (`failure-20261214-175648.jsonl`).

| What broke | Requests sent | 200 | 429 | 503 | Not started | File |
|---|---|---|---|---|---|---|
| `mock` killed | 1,500 | 1,500 | 0 | 0 | 0 | `failure-20261214-210757.jsonl` |
| `mock` hangs | 1,274 | 1,274 | 0 | 0 | 227 | `failure-20261214-210757.jsonl` |
| Redis stopped | 1,501 | 517 | 984 | 0 | 0 | `failure-20261214-175648.jsonl` |
| Postgres stopped | 1,500 | 750 | 0 | 750 (`auth_unavailable`) | 0 | `failure-20261214-210757.jsonl` |

- The Redis runs differ: on 12-14 there were no 503s, on 12-15 there were 256. In both, Redis was stopped 10 s in. On 12-14 the failure was classed as a refused connection straight away. On 12-15 I think an in-flight connection failed first and opened the 5 s unsure window. That is from reading the code, not from a log.
- The Postgres runs differ: on 12-14 the cached key ran out part-way through the outage and half the requests got 503 `auth_unavailable`; on 12-15 it did not run out. How long the key had been cached when Postgres stopped decides it. Without the cache entry, a Postgres outage refuses every request.
- The hang found a real problem on 12-14, fixed with `timeout_s: 10` for the mocks (`incidents.md`).
- `tests/integration/test_provider_killed.py` does the same kill with a real subprocess and a 0.5 s health interval and checks that every non-streaming request succeeds.

## Shutdown with a stream open (`shutdown-20261215-055528.txt`)

I opened a streamed request to the alias `small` (served by `sasta`, `max_tokens` 400) and ran `docker compose stop` 3 s into the stream. The stop took 7 s. The client got all 404 data lines and `data: [DONE]`, curl exited 0, and after `docker compose up -d` the usage row was there: provider `sasta`, status `ok`, 39 prompt and 400 completion tokens. The stream was short enough to finish inside the 10 s graceful window. A stream longer than that is cancelled and written as `client_cancelled`; `tests/integration/test_shutdown.py` covers that, and I did not repeat it by hand.

## Concurrency test of the limiter

`LIMIT_TEST_RUNS=50 pytest -q -m concurrency` runs two tests 50 times each, so 100 results: 200 parallel requests against a key limit of 20, and 200 against a per-user limit of 5. On 2026-12-14 one earlier full pass had one failure and I did not save its output, so I do not know which test failed or why. My guess is that the test opened up to 200 connections at once and macOS refused some (`kern.ipc.somaxconn` caps the accept queue at 128), which would fail a connect without saying anything about the limiter. I could not prove it. I changed the test to use at most 100 keep-alive connections and three connect retries, and the assertion messages now print the status codes. After that, one full pass: 100 passed (`loadtest/results/concurrency-20261214-175829.txt`).

## All the runs in one place

On my laptop (Apple M2, k6 and the whole Compose stack on the same machine, one gateway process, a mock provider that answers in 20 ms). Each number is in the file named next to it; The tables above have the detail.

- 2026-12-15, current code, `loadtest/results/20261215-054923.jsonl`: at 200 and at 300 requests per second every request got 200 (6,000 of 6,000 and 9,001 of 9,001). At 300 the gateway's own time was at most 1 ms at p99. At 200 the p99 through the gateway was 528 ms and its own time 29 ms at p99, which I cannot explain.
- 2026-12-15, current code, `loadtest/results/20261215-083308.jsonl` (`loadtest/run.sh "400 500" 30s`): at 400 requests per second all 12,001 requests got 200, none dropped, p50 / p99 23.5 / 43.2 ms through the gateway against 21.5 / 22.5 ms direct, `gateway_ms` p50 / p99 0 / 3 ms, 12,001 usage rows. At 500 the gateway fell behind: of 14,421 requests, 8,292 got 200, 0 got 429 and 6,129 got 503; 580 were not started; p50 / p99 322 / 13,850 ms against 21.7 / 22.4 ms direct; `gateway_ms` p50 / p99 42 / 88 ms; 8,292 usage rows for 8,292 answers. That file does not record which 503 code it was, so for that run I give no cause.
- 2026-12-15, a second 500 requests per second run, `loadtest/results/20261215-130812.jsonl`: 8,862 requests got 200, 5,454 got 503 and 684 were not started. I read `GET /admin/refusals` after it (`loadtest/results/refusals-20261215-130812.json`): all 5,454 refusals are `usage_backlog_full`, which means the usage writer fell behind. That run has the cause; the earlier 500 run above does not.
- 2026-12-14, older code: 400 requests per second was clean in one run (`loadtest/results/20261214-144436.jsonl`) and fell behind in two (`20261214-205505.jsonl`, `20261214-210028.jsonl`, p99 about 7 s). 500 was overloaded (`20261214-210028.jsonl`).
- Failure runs, 50 requests per second for 30 s, current code, `loadtest/results/failure-20261215-055137.jsonl`:
  - provider killed: 1,501 of 1,501 answered 200.
  - provider hung: 1,274 answered 200 and none failed, but 226 requests were never sent by k6 while the others waited 10 s for the hung provider.
  - Redis stopped: 521 answered 200, 724 got 429 and 256 got 503. The 503s are the gateway refusing while it is unsure whether Redis is down; the 429s are the in-memory fallback limit of 10 requests a minute.
  - Postgres stopped: 1,500 of 1,500 answered 200 because the key was still cached; an earlier run, `failure-20261214-210757.jsonl`, had 750 of 1,500 get 503 once the cached key ran out.
- Shutdown (`loadtest/results/shutdown-20261215-055528.txt`): `docker compose stop` with a stream open. The stream finished with `[DONE]` and its usage row was kept.

These are laptop numbers, not server numbers.
