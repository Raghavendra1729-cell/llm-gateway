# Testing

How I check that the gateway does what [REQUIREMENTS.md](REQUIREMENTS.md) says. Load, failure and shutdown numbers are in [load-test.md](load-test.md).

## Running the tests

```bash
docker compose up -d postgres redis
source .venv/bin/activate
pytest -q                                  # unit + integration, skips the 50-run check
pytest -q -m "not integration"             # no Docker needed
LIMIT_TEST_RUNS=50 pytest -q -m concurrency
pytest -q tests/integration/test_provider_killed.py -rP   # prints kill timings
```

The integration tests start the gateway and the mock providers as real HTTP servers inside the test process. They use their own database (`gateway_test`) and Redis database 15, so they do not touch the Compose data. Run one pytest session at a time, because two sessions would share that database. For other stores there are `TEST_PG_SERVER`, `TEST_DB` and `TEST_REDIS_URL` (`tests/conftest.py`).

Dashboard, with one test file per page or helper in `admin-ui/src/test/`:

```bash
cd admin-ui && npm ci
npm run lint && npm run typecheck && npx vitest run && npm run build
```

Hugging Face and Sasta Ollama are local stand-ins, so the tests cost nothing. CI runs all of it on every push, except the 50-run concurrency check, which I run by hand. The last full pass had 100 of 100 green (`loadtest/results/concurrency-20261214-175829.txt`).

## What each part proves

### Limits and Redis

`test_concurrency.py`, `test_limits.py`, `test_redis_guard.py`, `test_tokens_sse.py`

- **Exact under concurrency.** 200 parallel requests against a key limit of 20 and a per-user limit of 5. Exactly the limit passes, plus at most what refilled during the burst.
- **All or nothing.** A request that one limit refuses takes nothing from the others, and every 429 names its limit.
- **Redis refuses:** the buckets in the gateway's memory take over. **Redis never answers:** 503, and the next request is refused at once instead of waiting again.
- **Redis paused for 2.5 s** with `CLIENT PAUSE` during a burst: no more than the limit passes.
- **Refused or timed out** is decided against real sockets: a refused port, an unknown host, a server that never answers, one that closes after the command.
- **Daily budget:** it is rebuilt from Postgres after Redis loses its data, and starts again at UTC midnight.

### Admin login and metrics

`test_admin_auth.py`, `test_admin_attempts.py`, `test_admin_keys.py`, `test_admin_read.py`, `test_keys.py`

- **Wrong admin keys.** Fifteen sent at once from one address give exactly ten 401s and five 429s. A limited address gets 429 even with the right key, and a long run of right keys never trips the limit.
- **`X-Forwarded-For`** is ignored unless trusted, and then only its last entry counts.
- **Gateway keys.** The full key is shown once and never listed again. A revoked key is refused on the next request, also when a lookup was in flight. A record planted in Redis for a key that was never issued gives 401.
- **Redis or Postgres down.** A key change answers 503 when Redis is down, and the revoke is still saved in Postgres. A provider can be disabled while Postgres is down.
- **`/metrics`** needs its token when one is set.

### Usage rows

`test_usage.py`, `test_usage_slots.py`, `test_usage_writer.py`, `test_cancel.py`, `test_stream_abandon.py`, `test_shutdown.py`, `test_refusals.py`

- **No answer without a row.** With Postgres locked, 10 requests in flight and a queue of 3, the extra ones get 503 and every 200 has its row.
- **The numbers are right.** For finished requests, plain and streaming, the tokens in Postgres are exactly what the mock says it sent.
- **Places are given back.** Each way a request ends (answer, provider 400, provider 500, client leaves, 429) frees its place in the queue, and ten hang-ups against a queue of 3 still leave room.
- **A client that leaves.** The mock sees the cancel. A stream is charged for the text that was sent, and a non-streaming call keeps its full reservation, so repeated hang-ups reach a 429.
- **Shutdown.** Stopping the gateway cancels an open stream, writes its `client_cancelled` row and the rest of the queue.
- **Refused requests** are counted per key, minute and reason, and a failed write keeps the counts.

### Failover

`test_failover.py`, `test_routing.py`, `test_router.py`, `test_proxy.py`, `test_breaker.py`, `test_health.py`, `test_provider_killed.py`

- **A killed provider.** A real mock process gets a SIGKILL while 8 workers send requests. Every non-streaming request still succeeds.
- **Moves on and counts for the breaker:** a 500, a refused connection, a stream that ends before any content, a 200 that carries a `server_error`.
- **Moves on without counting:** a 401, a 429, a provider 400, and a 200 whose error the request caused. Six of these from one key leave the breaker closed for the others.
- **A slow provider** gives 504 when nothing else is left, also one that keeps sending single bytes.
- **A failure in the middle of a stream** ends with an error event.
- **The breaker** opens, half-opens and closes on a fake clock, and an outcome from before a change is ignored.
- **Bad credentials.** After a 401, 402 or 403 a good ping does not bring the provider back. Enabling it does.
- **`tools` and `response_format`** skip a provider that does not support them, and give a 400 when none does.

### Bad input

`test_body_limit.py`, `test_bad_json_values.py`, `test_chat.py`, `test_system.py`, `test_config.py`

- The body size limit holds by `Content-Length` and for chunked uploads.
- Bad `max_tokens` and `n`, an unknown alias and a body that JSON cannot carry are refused before a provider is called.
- Bad request ids are replaced, and broken config files are refused at startup.

### Providers

`test_chat.py`, `test_upstream.py`, `test_hf_path.py`, `test_connected_mode.py`

- **The official `openai` Python client** works against the gateway, plain and streaming, and `X-Request-Id` reaches the provider.
- **Hugging Face:** the real `providers.yaml` with `HF_URL` pointed at a stand-in: the token, the model ids, `response_format`, streaming with usage in the last chunk, and what 401, 402, 404, 429 and 503 do.
- **Sasta Ollama:** requests go to a stand-in with the shared secret when it is healthy, and get 503 `no_provider_available` when it is not.

### The public example

`test_public.py`, `test_public_errors.py`, `test_sim.py`, `test_ttl_cache.py`, `test_measured.py`

- **Only the example key.** Keys, ids and real traffic never appear, also when another key uses the same request ids.
- **The last run stays.** A run from last week is still there, and only a newer finished run replaces it. One that is cut off or cannot be saved does not.
- **One run at a time.** Two visitors who start at the same moment get the same run.
- **Single requests.** What the page shows is what a caller would get, and the limits per address and for all visitors hold.
- **The measured numbers** on the page and in the README are computed again from the result files, and every result file is named in [load-test.md](load-test.md).

## Deployment tests

`tests/deploy/run.sh` runs the real `deploy.sh` and `vm-deploy` without a server, and CI runs it on every push. Git, the lock and the state file are real, in a throwaway repo. `docker` is a small fake script that remembers which image runs and can be told that an image never becomes healthy.

| Case | What must happen |
|---|---|
| Requests the deploy key must not be able to make (a `;`, an unknown command, an image from another registry, a commit that is not on `origin/main`) | `vm-deploy` exits 2 or 3 and docker is never called |
| First deploy, then the next commit | exit 0, the state file has `current` and `previous` |
| A commit older than the running one | exit 3, nothing started, state unchanged |
| An image that was built from another commit or cannot be pulled, or an `.env` that others can read | exit 3, nothing started |
| A new image that never becomes healthy | exit 1, the previous image runs again |
| The same, and the previous image is unhealthy too | exit 2 |
| A commit that changes the `Caddyfile`, and one that does not | Caddy is recreated only in the first case, before the gateway, and again on the way back |
| `rollback` | the `previous` image runs, and `current` and `previous` swap |
| Another deploy holds the lock | it waits and then deploys; with a 1 s limit it exits 3 |

To see that the cases can fail, I broke `deploy.sh` in five ways in a copy (never recreate Caddy, accept older commits, skip the `GIT_SHA` check, skip the rollback, ignore the lock), and each time the matching cases failed.

`tests/deploy/caddy.sh` starts the gateway behind the real `Caddyfile` on my laptop. It stops the gateway for 3 seconds and checks that a request sent in that time waits and gets its answer, and that a question ran exactly once. It also checks that the page files are compressed and may be kept, and that an event stream is not compressed. CI does not run it, so I run it after a change to the `Caddyfile`.

`tests/deploy/pull-backups.sh` tests the backup copy script. What I ran on the real server, including a release that cannot start, is in [DEPLOYMENT.md](DEPLOYMENT.md#what-i-ran).

## Monitoring tests

CI feeds made-up numbers into the alert rules, and `tests/monitoring/run.sh` starts the real monitoring stack on my laptop ([OBSERVABILITY.md](OBSERVABILITY.md#how-it-is-checked)).
