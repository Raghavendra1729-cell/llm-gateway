# API

Base URL locally: `http://localhost:8100`. Every error uses the OpenAI error shape:

```json
{"error": {"message": "request rate limit reached for this key", "type": "rate_limit", "code": "rate_limit_exceeded"}}
```

Every response carries `X-Request-Id`. If the client sent one (letters, digits and `._:-`, at most 64 characters) it is echoed and forwarded to the provider; otherwise the gateway makes one.

## Chat (needs a gateway key)

### POST /v1/chat/completions

Headers:

```text
Authorization: Bearer gw_...
X-Request-Id: req_7f3a            optional
```

Body: the OpenAI chat completions format. `model` is an alias (`small`, `main`, `mock`). Unknown fields go to the provider untouched. The gateway checks these itself:

| Field | Rule |
|---|---|
| `max_tokens`, `max_completion_tokens` | 1 to `MAX_TOKENS_CAP` (8192). The larger one is reserved |
| `n` | 1 to 8; multiplies the reservation |
| `user` | optional; turns on the per-user limit when the key has one. Diablo sends a hashed visitor id |
| `stream_options` | object; the gateway adds `include_usage: true` for streams |
| `tools`, `functions`, `response_format` | passed on, but only to providers that support them |

- When both token fields are missing the gateway reserves `DEFAULT_MAX_TOKENS` (1024) and also sends it upstream as `max_tokens`.
- If no provider in the alias supports `tools`, `functions` or `response_format`, 400 `invalid_request` names the missing capability. `response_format` counts as used unless it is `{"type": "text"}`.

Non-streaming response: the provider's JSON as it came (`model` shows the real model), plus headers:

| Header | Meaning |
|---|---|
| `X-Gateway-Provider` | which provider answered |
| `X-Gateway-Failovers` | how many providers failed before that one |
| `X-Gateway-Request-Id` | the gateway's own id, the key of the usage row |
| `X-RateLimit-Remaining-Requests` | requests left in this key's bucket |
| `X-RateLimit-Remaining-Tokens` | tokens left in the per-minute bucket |

The remaining tokens are counted after settling for non-streaming answers and right after the estimate for streams. The header is left out while Redis is down.

With `"stream": true` the response is `text/event-stream`, relayed chunk by chunk and ending with `data: [DONE]`. The last chunk before `[DONE]` carries `usage`. If the provider fails after the first chunk, the stream ends with

```text
data: {"error": {"message": "the provider stream failed", "type": "upstream_error", "code": "upstream_error"}}
data: [DONE]
```

and is not retried. An error event the provider itself sends in the middle of a stream ends it the same way, without the provider's own text.

When a provider answers with a 4xx other than 401, 402, 403, 404 or 429 (or a 200 whose `error` the request caused), the gateway tries the next provider first. Only if nothing else answers does the caller get an error, and it is the error of the last failure: a 400 then a 5xx gives 502. If the last failure was the 4xx, the caller gets `upstream_rejected` with the provider's status.

`GET /v1/models` lists the aliases in the OpenAI list shape.

## Errors

| Status | `error.code` | When |
|---|---|---|
| 400 | `invalid_request` | the request is wrong or too big (below) |
| provider's 4xx | `upstream_rejected` | the provider refused the request and nothing else answered |
| 401 | `invalid_api_key` | missing, unknown or revoked key |
| 404 | `not_found` | unknown path |
| 405 | `method_not_allowed` | wrong method |
| 413 | `request_too_large` | body over `MAX_BODY_BYTES` |
| 429 | `rate_limit_exceeded` | key requests or tokens per minute, or the provider is rate limiting; has `Retry-After` |
| 429 | `user_rate_limit_exceeded` | this `user`'s requests per minute inside the key; `Retry-After` |
| 429 | `budget_exceeded` | the key's daily budget; `Retry-After` is seconds to UTC midnight |
| 500 | `internal_error` | a bug |
| 502 | `upstream_error` | every provider tried failed |
| 503 | `no_provider_available` | no provider can take the request (below); `Retry-After` |
| 503 | `usage_backlog_full` | unwritten usage rows plus requests in flight reached `USAGE_BUFFER_MAX` |
| 503 | `budget_unavailable` | Redis lost the budget and Postgres cannot rebuild it |
| 503 | `limiter_unavailable` | Redis did not answer in time; `Retry-After` |
| 503 | `cache_unavailable` | a key change is saved in Postgres, but not yet in the Redis cache; retry |
| 503 | `auth_unavailable` | key not cached and Postgres cannot be read; `Retry-After` |
| 504 | `upstream_timeout` | no answer in time and nothing left to try |

- **400** covers a bad body (also a number like `1e999` or half of a surrogate pair, which cannot be sent on as JSON), an unknown alias (the message lists the ones that exist), cost fields out of range, a request bigger than the key's tpm or budget, and a capability that no provider in the alias supports.
- **401.** A token that is not `gw_` plus 32 characters of `A-Z a-z 0-9 _ -` is refused before Redis or Postgres is asked. A well-shaped key Postgres does not know is remembered as unknown for 10 s.
- **503 `no_provider_available`** means that none is usable for the alias (down, disabled, breaker open, unconfigured), which costs no quota, or that all 500 connections to the last provider tried are in use.
- **503 `cache_unavailable`** means that the cached copy in Redis could not be dropped or marked revoked.

## System (no key)

| Method | Path | What |
|---|---|---|
| GET | `/health` | the process is alive |
| GET | `/ready` | 200 when Redis and Postgres answer, else 503 with `failed` |
| GET | `/v1/status` | public version and provider list for Diablo's status page |
| GET | `/metrics` | Prometheus text; needs `Authorization: Bearer <METRICS_TOKEN>` when that is set |

`/docs`, `/redoc` and `/openapi.json` are off unless `API_DOCS=true`.

`/v1/status` returns `{"version": "0d5a0dd", "providers": [{"name": "mock", "healthy": true, "state": "up", "last_seen": "2026-12-14T08:49:10Z"}]}`. `version` is the first 7 characters of the commit the image was built from (`GIT_SHA`), or `dev` for a local build; `deploy.sh` and the deploy workflow compare it with the commit they deployed. `last_seen` is the last successful check or request, `null` if never.

`state` is `up` when the last good answer or ping is at most 10 minutes old, `idle` when nothing recent shows that the provider works, and `down` when the gateway will not use it. A provider without a health URL, like the Hugging Face router, goes to `idle` when nobody sends it a request: the gateway does not spend tokens to check it.

`healthy` only means that the gateway would try the provider, so it stays true while the state is `idle`. It is also not live. A provider is marked down after two failed pings in a row, one every `HEALTH_INTERVAL_S` (5 s by default, `.env.example`) with a 2 s ping timeout. After a provider dies it can still show `healthy: true` for about 10 s when connections are refused, and up to about 14 s when it hangs instead. A failed chat request does not change `healthy` by itself; it only counts toward the breaker, which makes `healthy` false after 5 failures in 30 s.

The `/metrics` series are listed in [OBSERVABILITY.md](OBSERVABILITY.md#gateway-metrics).

## Public (no auth)

Read-only numbers for the public example page, plus the demo buttons.

| Method | Path | What |
|---|---|---|
| GET | `/public/summary` | totals, the last 24 hours and the limits |
| GET | `/public/timeseries` | the last two minutes in slots of 5 seconds |
| GET | `/public/providers` | the two simulated providers and their events |
| GET | `/public/requests?limit=&cursor=` | recent demo requests, newest first |
| POST | `/public/demo` | start a run of 45 requests |
| GET | `/public/demo/{run_id}` | progress of a run |
| POST | `/public/try` | send one request and see the whole answer |

- **Only demo data.** Every number comes from the key in `DEMO_KEY` only, whose requests are served by a simulated provider; real traffic is never included. When `DEMO_KEY` is empty or not a key in the gateway, every number is zero and every list is empty.
- **What never appears.** Prompts, answers, key names, key ids, prefixes, hashes, IP addresses, request ids and provider event details.
- **Caching.** Answers are cached in memory for 20 s (10 s for `/public/requests`), or for 2 s while a demo run is going and for 4 s after it. If Postgres cannot be read they return 503 `stats_unavailable`.
- **Cleanup.** Demo rows older than 30 minutes are deleted, at most once a minute, when the summary loads or a demo run starts.

### GET /public/summary

| Field | What is in it |
|---|---|
| `generated_at` | when the answer was made |
| `all_time` | `requests`, `tokens`, `first_request_at` |
| `window` | the last 24 hours (below) |
| `refused`, `refused_total` | the five reasons, last 24 hours, and their sum |
| `limits` | the demo key's own `rpm`, `tpm`, `daily_tokens` and `user_rpm` |
| `try_limits` | `per_address_rpm` and `all_visitors_rpm` of `/public/try` |

`window` has `requests`, `ok`, `errors`, `success_rate` (0 to 1 or null), `prompt_tokens`, `completion_tokens`, `failovers`, `requests_with_failover`, p50 and p95 of `total_ms`, `ttft_ms` and `gateway_ms`, `by_status`, `by_provider`, and `tokens_by_model`: up to 8 of `{model, prompt_tokens, completion_tokens}`.

`user_rpm` is null when users have no limit, and `limits` is null without a demo key.

### GET /public/timeseries

`bucket_s` (5) and `points`: 24 slots of 5 seconds, oldest first, empty ones included, each with `t`, `requests`, `errors`, `p50_ms`, `p95_ms`. The last slot is now while requests arrive, and stops 30 s after the newest request, so a finished run stays visible.

### GET /public/providers

Only `sim-a` and `sim-b`, in config order: `name`, `state`, `breaker`, `last_latency_ms`, `last_seen`, `since`, `health_check`, `requests_24h`, `errors_24h`, `p50_ms_24h`. `events` has their last 30 events (`provider`, `event`, `created_at`).

### GET /public/requests

- **Each row:** `id`, `created_at`, `key` (always `demo`), `app`, `alias`, `provider`, `model`, `status`, token counts, `tokens_estimated`, `failovers`, `ttft_ms`, `total_ms`, `gateway_ms`.
- **`app`** is `support-bot`, `search`, `summarizer`, `chat-app`, `visitor` for a single request, or null.
- **Paging:** `limit` is 1 to 50 (default 25). `next_cursor` goes back at most 500 rows.

### POST /public/demo

Optional body: `{"previous_run_id": "<16 hex>"}`. It deletes that run's rows (only the demo key's), then starts a run in the background and returns at once with `{run_id, total: 45, expires_in_s: 1800}`.

- **The run** spreads 45 requests over about 25 s, at most 3 at a time. Each has an app label (`support-bot`, `search`, `summarizer`, `chat-app`) sent as `X-Request-Id: demo-<run_id>-<n>-<app>`, an alias (`demo-fast`, `demo-chat` or `demo-long`), a varying prompt and `max_tokens`, and a `user`.
- **A burst:** `chat-app` sends 10 requests as the one user `chat-app`, so a per-user limit on the demo key shows up as refusals.
- **429 `demo_limited`** (with `Retry-After`) after one run in the last minute from the same address or 50 runs in a UTC day.
- **503** `demo_disabled` when `DEMO_KEY` is empty or not a key in the gateway, `demo_unavailable` when Redis cannot be read.

### GET /public/demo/{run_id}

`{run_id, total, sent, ok, failed, refused, failovers, finished}`. `refused` counts 429s, `failed` counts other errors, `failovers` adds up the `X-Gateway-Failovers` headers.

It is kept in this process only and dropped 10 minutes after the run ends (at most 100 are kept), with no database query. Unknown or malformed ids give 404.

### POST /public/try

Body: `{"case": "answer"}`, or `failover`, `unknown_model` or `wrong_key`. It sends that one request through the gateway with the demo key (or a wrong one) and returns `{request, status, took_ms, headers, body, gateway_ms, provider_ms}`.

- **`status`, `headers` and `body`** are what a caller would get, except that the list of models in an error has only the `demo-` ones.
- **`gateway_ms` and `provider_ms`** come from the usage row of that request: the time the gateway added, and the time spent waiting for providers, failed ones included. Both are null when no provider was asked or the row could not be read within about 0.2 s.
- **`took_ms`** is a little more than their sum, because it also covers the key check and the local connection.
- **Limits:** 10 a minute per address and 60 a minute for all visitors together (429 `demo_limited`); 503 `demo_unavailable` when Redis cannot count them.

### The simulated providers

`demo-fast` and `demo-chat` go to the providers `sim-a` and `sim-b` (models `sim-small` and `sim-large`), which are the mock provider mounted inside the gateway at `/sim` when `DEMO_KEY` is set. It answers about 150 to 900 ms late and fails about 8 % of calls so failover shows.

`demo-failover` asks `sim-a` for a model that always fails, so `sim-b` answers. After 5 failures in 30 s the breaker opens and `sim-a` is skipped, as with a real provider.

`/sim` only answers callers on the same machine (the socket peer is checked, `X-Forwarded-For` is not read); anyone else gets 404.

A request counts as ok when its `status` is `ok`; every other status counts as an error. Percentiles are `percentile_disc` in Postgres, so they are real values from the rows.

`GET /` answers 307 to `/dashboard/`.

## Admin (header `X-Admin-Key`)

- **Off without a key.** If `ADMIN_KEY` is empty or shorter than 32 characters every admin request gets 503 `admin_disabled`. A missing or wrong key is 401 `invalid_api_key`.
- **Limited per address.** After 10 failed attempts from one client address (one more is allowed each minute) every admin request from it gets 429 `admin_login_limited` with `Retry-After`, even with the right key; requests with the right key do not count. The client address is the socket peer, or the last `X-Forwarded-For` entry when `TRUST_X_FORWARDED_FOR=true`.
- **Headers.** Admin answers carry `Cache-Control: no-store`; there are no CORS headers.

| Method | Path | What |
|---|---|---|
| POST | `/admin/keys` | create a key; the full key is in the response once |
| GET | `/admin/session` | `{"ok": true}` when the key is right; does not touch Postgres |
| GET | `/admin/keys` | list keys with limits and `tokens_used_today` |
| PATCH | `/admin/keys/{id}` | change limits or `active`; `active: false` revokes at once |
| GET | `/admin/usage/summary?day=YYYY-MM-DD` | totals for a UTC day (default today) |
| GET | `/admin/refusals?key_id=&status=&limit=` | refused-request counters, newest first |
| GET | `/admin/requests` | usage rows newest first, with filters and paging |
| GET | `/admin/requests/{gateway_request_id}` | one row |
| GET | `/admin/providers` | state, breaker and last 20 events of each provider |
| POST | `/admin/providers/{name}/disable` | take a provider out by hand |
| POST | `/admin/providers/{name}/enable` | put it back and reset its health to unknown |

- **Session:** because it does not touch Postgres, the dashboard can log in while Postgres is down.
- **Keys:** `tokens_used_today` is the Redis counter, or today's Postgres total when Redis has none. The limits are `rpm_limit`, `tpm_limit`, `daily_tokens` and `user_rpm_limit`.
- **Usage summary:** also `per_minute` by provider for the last 60 minutes, `refused` (counts of all five reasons for the day) and `refused_per_minute` (`[{minute, status, count}]`, last 60 minutes).
- **Requests:** filters are `key_id`, `provider`, `status`, `failovers_gt0` and `client_request_id`. Paging is `limit` (1 to 200) and `cursor` (`next_cursor` of the last page).
- **Providers:** also failures in a row, since, last ping latency, last seen (last successful ping or request) and enabled. `health_check` is false when the provider has no health URL: its state is then `unknown` until its first real answer and `up` after it. When Postgres cannot be read, the events are empty with `events_unavailable: true`; disable and enable still work then.
- **Enable:** resetting the health means that a provider marked down after a 401 is tried again.

Create a key: `POST /admin/keys` with `{"name": "diablo-local", "rpm_limit": 60, "tpm_limit": 20000, "daily_tokens": 300000, "user_rpm_limit": 10}` returns 201 with the record and `"key": "gw_…"`, shown once.

Refused requests:

```text
GET /admin/refusals?status=rate_limited&limit=2

{"data": [{"minute": "2026-12-15T09:41:00Z", "key_id": "…", "status": "rate_limited", "count": 14},
          {"minute": "2026-12-15T09:40:00Z", "key_id": "…", "status": "rate_limited", "count": 3}]}
```

`status` is one of `rate_limited`, `user_rate_limited`, `budget_exceeded`, `limiter_unavailable`, `usage_backlog_full`. These are counters per minute, key and reason, not rows ([D15](DECISIONS.md#d15-refused-requests-are-counters-not-rows)).

Usage row `status` values: `ok`, `upstream_error`, `upstream_timeout`, `upstream_rejected`, `no_provider_available` (after admission, every target was skipped), `stream_error`, `client_cancelled`. Requests refused at admission (401, 400, 429, the 503s above) write no usage row; the five refusal reasons are counted instead.

## A walk through it on a laptop

Make a key (`-T` keeps a terminal from adding a carriage return to the key) and send one request. This went to Sasta Ollama through the alias `main`, because `hf` had no token at the time:

```console
$ KEY=$(docker compose exec -T gateway python -m scripts.seed_key --name demo --rpm 60 --tpm 20000 --daily 300000 --user-rpm 3)
$ curl -s -i localhost:8100/v1/chat/completions -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \
    -d '{"model": "main", "max_tokens": 20, "messages": [{"role": "user", "content": "Say hi in three words."}]}'
HTTP/1.1 200 OK
date: Tue, 15 Dec 2026 00:33:08 GMT
server: uvicorn
x-gateway-provider: sasta
x-gateway-failovers: 0
x-gateway-request-id: gw_04ab1c2c998d40208ac084380b410631
x-ratelimit-remaining-requests: 59
x-ratelimit-remaining-tokens: 20000
content-length: 310
content-type: application/json
x-request-id: req_15460329717a

{"id":"chatcmpl-d6dc5f7dc4f84c079e8e13b6","object":"chat.completion","created":1797294789,"model":"mlx-community/Qwen2.5-3B-Instruct-4bit","choices":[{"index":0,"message":{"role":"assistant","content":"Hello there"},"finish_reason":"stop"}],"usage":{"prompt_tokens":35,"completion_tokens":2,"total_tokens":37}}
```

The key is only shown once, so `$KEY` is a shell variable and is not written to any file. If Sasta Ollama is not running, the same request gets 503 `no_provider_available`. The alias `mock` goes to the two mock providers and is what I use below so nothing calls a model.

More things to try (output from my laptop; ids and times differ on every run). Load `ADMIN_KEY` into the shell first with `set -a; . ./.env; set +a`.

Send a request to the mock and read the gateway headers (which provider answered, how many failovers, what is left of the limits):

```console
$ curl -s -i localhost:8100/v1/chat/completions -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \
    -d '{"model": "mock", "max_tokens": 5, "messages": [{"role": "user", "content": "hi"}]}'
HTTP/1.1 200 OK
x-gateway-provider: mock
x-gateway-failovers: 0
x-gateway-request-id: gw_c84c746dc1a040818a1c239d8068499e
x-ratelimit-remaining-requests: 59
x-ratelimit-remaining-tokens: 19995
x-request-id: req_1b5f6f5d1bd6
...
{"id":"mock-0b54c7c449134c51a86a8f7e6b751edf","object":"chat.completion",...,"usage":{"prompt_tokens":1,"completion_tokens":5,"total_tokens":6}}
```

Trip the per-user limit. The fourth request from `visitor-1` in a minute gets a 429 that says which limit it hit and when to come back:

```console
$ for i in 1 2 3 4; do curl -s -o /dev/null -D - localhost:8100/v1/chat/completions -H "Authorization: Bearer $KEY" \
    -H "Content-Type: application/json" \
    -d '{"model": "mock", "max_tokens": 5, "user": "visitor-1", "messages": [{"role": "user", "content": "hi"}]}' \
    | grep -iE "^HTTP|retry-after"; done
HTTP/1.1 200 OK
HTTP/1.1 200 OK
HTTP/1.1 200 OK
HTTP/1.1 429 Too Many Requests
retry-after: 20
$ curl -s localhost:8100/v1/chat/completions ... (same request again)
{"error":{"message":"request rate limit reached for this user","type":"rate_limit","code":"user_rate_limit_exceeded"}}
```

The two refused requests write no usage row, but they are counted per minute. After the next flush (5 s):

```console
$ curl -s "localhost:8100/admin/refusals?status=user_rate_limited" -H "X-Admin-Key: $ADMIN_KEY"
{"data":[{"minute":"2026-12-15T00:28:00Z","key_id":"5ae2243b-...","status":"user_rate_limited","count":2}]}
```

Stop the first provider. The next request fails over to `mock-b` before any byte reaches the client. Once the health check has marked `mock` down, requests skip it and there is no failover left to count:

```console
$ docker compose stop mock
$ curl ... -d '{"model": "mock", ...}' | grep -iE "^HTTP|x-gateway-(provider|failovers)"
HTTP/1.1 200 OK
x-gateway-provider: mock-b
x-gateway-failovers: 1
$ curl -s localhost:8100/v1/status          # about 10 seconds later
{"providers":[{"name":"sasta","healthy":true,...},{"name":"hf","healthy":false,"last_seen":null},
              {"name":"mock","healthy":false,"last_seen":"2026-12-15T00:28:45.381338Z"},{"name":"mock-b","healthy":true,...}]}
$ curl ... | grep -iE "^HTTP|x-gateway-(provider|failovers)"
HTTP/1.1 200 OK
x-gateway-provider: mock-b
x-gateway-failovers: 0
$ docker compose start mock                 # healthy again on the next check
```

Then open http://localhost:8100/dashboard/admin, log in with `ADMIN_KEY`, and the requests above are on the overview, the keys page and the request log, the two refusals are in the Refused figure and the refused requests table, and `mock` is back to up on the providers page.
