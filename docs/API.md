# API

Base URL locally: `http://localhost:8100`. Every error uses the OpenAI error shape:

```json
{"error": {"message": "request rate limit reached for this key", "type": "rate_limit", "code": "rate_limit_exceeded"}}
```

Every response carries `X-Request-Id`. If the client sent one (letters, digits and `._:-`, at most 64 characters) it is echoed and forwarded to the provider; otherwise the gateway makes one.

## Chat (needs a gateway key)

### POST /v1/chat/completions

The OpenAI chat completions format, with the header `Authorization: Bearer gw_...`. `model` is an alias (`small`, `main`, `mock`). Unknown fields go to the provider untouched. The gateway checks these itself:

| Field | Rule |
|---|---|
| `max_tokens`, `max_completion_tokens` | 1 to `MAX_TOKENS_CAP` (8192). The larger one is reserved. When both are missing, `DEFAULT_MAX_TOKENS` (1024) is reserved and sent upstream |
| `n` | 1 to 8; multiplies the reservation |
| `user` | optional; turns on the per-user limit when the key has one. Diablo sends a hashed visitor id |
| `stream_options` | object; the gateway adds `include_usage: true` for streams |
| `tools`, `functions`, `response_format` | passed on, but only to providers that support them (`{"type": "text"}` does not count) |

A non-streaming answer is the provider's JSON as it came (`model` shows the real model), plus these headers:

| Header | Meaning |
|---|---|
| `X-Gateway-Provider` | which provider answered |
| `X-Gateway-Failovers` | how many providers failed before that one |
| `X-Gateway-Request-Id` | the gateway's own id, the key of the usage row |
| `X-RateLimit-Remaining-Requests` | requests left in this key's bucket |
| `X-RateLimit-Remaining-Tokens` | tokens left in the per-minute bucket. For a stream it is counted with the estimate. Left out while Redis is down |

With `"stream": true` the answer is `text/event-stream`, relayed chunk by chunk and ending with `data: [DONE]`. The last chunk before `[DONE]` carries `usage`. If the provider fails after the first chunk, the stream is not retried and ends with

```text
data: {"error": {"message": "the provider stream failed", "type": "upstream_error", "code": "upstream_error"}}
data: [DONE]
```

`GET /v1/models` lists the aliases in the OpenAI list shape.

## Errors

| Status | `error.code` | When |
|---|---|---|
| 400 | `invalid_request` | a bad body, a field out of range, an unknown alias (the message lists the ones that exist), a request bigger than the key's tpm or daily budget, or `tools` or `response_format` when no provider of the alias supports it |
| provider's 4xx | `upstream_rejected` | the last provider tried refused the request |
| 401 | `invalid_api_key` | missing, malformed, unknown or revoked key |
| 404 | `not_found` | unknown path |
| 405 | `method_not_allowed` | wrong method |
| 413 | `request_too_large` | body over `MAX_BODY_BYTES` (1 MB) |
| 429 | `rate_limit_exceeded` | key requests or tokens per minute, or the provider is rate limiting; has `Retry-After` |
| 429 | `user_rate_limit_exceeded` | this `user`'s requests per minute inside the key; `Retry-After` |
| 429 | `budget_exceeded` | the key's daily budget; `Retry-After` is seconds to UTC midnight |
| 500 | `internal_error` | a bug |
| 502 | `upstream_error` | every provider tried failed |
| 503 | `no_provider_available` | no provider of the alias is usable (this costs no quota), or all 500 connections to the last one tried are in use; `Retry-After` |
| 503 | `usage_backlog_full` | unwritten usage rows plus requests in flight reached `USAGE_BUFFER_MAX` |
| 503 | `budget_unavailable` | the budget counter is missing in Redis and Postgres cannot rebuild it |
| 503 | `limiter_unavailable` | Redis did not answer in time; `Retry-After` |
| 503 | `cache_unavailable` | a key change is saved in Postgres, but the old record may still be in the Redis cache; retry |
| 503 | `auth_unavailable` | key not cached and Postgres cannot be read; `Retry-After` |
| 504 | `upstream_timeout` | no answer in time and nothing left to try |

What moves a request to the next provider, and which error is left when all of them fail, is in [ARCHITECTURE.md](ARCHITECTURE.md#when-a-part-fails).

## System (no key)

| Method | Path | What |
|---|---|---|
| GET | `/health` | the process is alive |
| GET | `/ready` | 200 when Redis and Postgres answer, else 503 with `failed` |
| GET | `/v1/status` | the running version and the providers, for Diablo's status page |
| GET | `/metrics` | Prometheus text; needs `Authorization: Bearer <METRICS_TOKEN>` when that is set. The series are in [OBSERVABILITY.md](OBSERVABILITY.md#gateway-metrics) |
| GET | `/` | 307 to `/dashboard/` |

`/docs`, `/redoc` and `/openapi.json` are off unless `API_DOCS=true`.

`/v1/status` returns `{"version": "0d5a0dd", "providers": [{"name": "mock", "healthy": true, "state": "up", "last_seen": "2026-12-14T08:49:10Z"}]}`:

- **`version`** is the first 7 characters of the commit the image was built from, or `dev` for a local build.
- **`state`** is `up` when the last good answer or ping is at most 10 minutes old, `idle` when nothing recent shows that the provider works, and `down` when the gateway will not use it. Hugging Face has no health URL, so it goes to `idle` when nobody sends it a request: the gateway does not spend tokens to check it.
- **`healthy`** only means that the gateway would try the provider, so it stays true while the state is `idle`. After a provider dies it can still be true for about 10 s, or 14 s when the provider hangs, because two pings in a row have to fail.

## Public (no auth)

What the public page reads, and its two buttons.

| Method | Path | What |
|---|---|---|
| GET | `/public/page` | everything on the page: the example run with its requests, the simulated providers, the limits |
| POST | `/public/demo` | start a run of 45 example requests, or join the one that is going |
| POST | `/public/try` | send one request and see the whole answer |

- **Only example data.** Every number comes from the key in `DEMO_KEY`, whose requests are served by two simulated providers. Real traffic is never included, and key names, hashes, IP addresses and request ids are not sent to the page.
- **Cleanup.** Rows of the example key go after 30 minutes, except those of the last finished run. They stay until a newer run has finished. The cleanup runs when somebody opens the page or presses a button, at most once a minute.

### GET /public/page

| Field | What is in it |
|---|---|
| `generated_at` | when the answer was made |
| `run` | the run that is going, or else the last one that finished; null when there is none or no example key |
| `providers` | `sim-a` and `sim-b`: `name` and `breaker`, the state of the circuit breaker right now |
| `events` | their last 5 events: `provider`, `event`, `created_at` |
| `limits` | the example key's own limits: `rpm`, `tpm`, `daily_tokens` and `user_rpm` |
| `try_limits` | `per_address_rpm` and `all_visitors_rpm` of `/public/try` |

`run` has `live`, `started_at`, `finished_at`, `total` (45), `refused_at` and `requests`, newest first. Each request has its number, app, alias, provider, model, status, tokens, failovers and times. The page adds up all its figures and charts from this list. A refused request leaves no row, so `refused_at` only has its time, in seconds after the start.

The rows are cached in memory for 20 s, or for 2 s while a run is going. If Postgres cannot be read the answer is 503 `stats_unavailable`.

### POST /public/demo

No body. It starts a run in the background and returns at once with the `run` fields above, without `requests`.

- **The run** spreads 45 requests over about 25 s, at most 3 at a time, from four made-up apps. One of them, `chat-app`, sends 10 close together as one user, so a per-user limit on the example key shows up as refusals.
- **One at a time.** While a run is going, every visitor who asks gets that run, and it does not count as their own.
- **429 `demo_limited`** (with `Retry-After`) after one run in the last minute from the same address or 50 runs in a UTC day.
- **503** `demo_disabled` when `DEMO_KEY` is empty or not a key in the gateway, `demo_unavailable` when Redis cannot be read.

### POST /public/try

Body: `{"case": "answer"}`, or `failover`, `unknown_model` or `wrong_key`. It sends that one request through the gateway with the demo key (or a wrong one) and returns `{request, status, took_ms, headers, body, gateway_ms, provider_ms}`.

- **`status`, `headers` and `body`** are what a caller would get, except that an error lists only the `demo-` models.
- **`gateway_ms` and `provider_ms`** come from the usage row of that request: the time the gateway added, and the time spent waiting for providers. Both are null when no provider was asked. `took_ms` is a little more than their sum, because it also covers the key check and the local connection.
- **Limits:** 10 a minute per address and 60 a minute for all visitors together (429 `demo_limited`). `demo_unavailable` is a 503 when Redis cannot count them and a 502 when the request got no answer.

### The simulated providers

`sim-a` and `sim-b` are the mock provider, mounted inside the gateway at `/sim` when `DEMO_KEY` is set. It answers after 150 to 900 ms and fails about 8% of the calls, so failover shows. The alias `demo-failover` asks `sim-a` for a model that always fails, so `sim-b` answers. After 5 failures in 30 s the breaker opens and `sim-a` is skipped, as with a real provider.

`/sim` answers 404 to callers from another machine.

## Admin (header `X-Admin-Key`)

- **Off without a key.** If `ADMIN_KEY` is empty or shorter than 32 characters every admin request gets 503 `admin_disabled`. A missing or wrong key is 401 `invalid_api_key`.
- **Limited per address.** After 10 failed attempts from one address (one more is allowed each minute) every admin request from it gets 429 `admin_login_limited` with `Retry-After`, even with the right key. Which address counts behind a proxy is in [DEPLOYMENT.md](DEPLOYMENT.md#dashboard-login-on-a-public-host).
- **In a browser.** Admin answers carry `Cache-Control: no-store` and no CORS headers, so another site cannot read them. The dashboard loads scripts only from its own address and cannot be shown in a frame.

| Method | Path | What |
|---|---|---|
| POST | `/admin/keys` | create a key; the full key is in the response once |
| GET | `/admin/session` | `{"ok": true}` when the key is right. It does not need Postgres, so the login works while Postgres is down |
| GET | `/admin/keys` | list keys with limits and `tokens_used_today` |
| PATCH | `/admin/keys/{id}` | change limits or `active`; `active: false` revokes at once |
| GET | `/admin/usage/summary?day=YYYY-MM-DD` | totals and refused requests of a UTC day (default today), and both per minute for the last 60 minutes |
| GET | `/admin/refusals?key_id=&status=&limit=` | refused-request counters, newest first |
| GET | `/admin/requests` | usage rows newest first. Filters: `key_id`, `provider`, `status`, `failovers_gt0`, `client_request_id`. Paging: `limit` (1 to 200) and `cursor` (`next_cursor` of the last page) |
| GET | `/admin/requests/{gateway_request_id}` | one row |
| GET | `/admin/providers` | state, breaker and last 20 events of each provider |
| POST | `/admin/providers/{name}/disable` | take a provider out by hand |
| POST | `/admin/providers/{name}/enable` | put it back and reset its health, also after a credential error |

Create a key: `POST /admin/keys` with `{"name": "diablo-local", "rpm_limit": 60, "tpm_limit": 20000, "daily_tokens": 300000, "user_rpm_limit": 10}` returns 201 with the record and `"key": "gw_…"`, shown once.

Usage row `status` values: `ok`, `upstream_error`, `upstream_timeout`, `upstream_rejected`, `no_provider_available` (admitted, but every provider for it was skipped or had no free connection), `stream_error`, `client_cancelled`.

A request that is refused before a provider is called writes no usage row. Five reasons are counted per minute and key instead ([D15](DECISIONS.md#d15-refused-requests-are-counters-not-rows)): `rate_limited`, `user_rate_limited`, `budget_exceeded`, `limiter_unavailable` and `usage_backlog_full`.

## A walk through it on a laptop

The output is from my laptop; ids and times differ on every run. The alias `mock` goes to the two mock providers, so nothing here calls a model.

Make a key (`-T` keeps a terminal from adding a carriage return to it) and send one request. The headers say which provider answered, how many failed before it, and what is left of the limits:

```console
$ KEY=$(docker compose exec -T gateway python -m scripts.seed_key --name demo --rpm 60 --tpm 20000 --daily 300000 --user-rpm 3)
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

With `"model": "main"` and Sasta Ollama running, or an `HF_TOKEN`, the same request goes to a real model. With neither it gets 503 `no_provider_available`.

Trip the per-user limit. The fourth request from `visitor-1` in a minute gets a 429 that says when to come back:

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

The two refused requests write no usage row, but they are counted. After the next flush (5 s):

```console
$ set -a; . ./.env; set +a                  # loads ADMIN_KEY into the shell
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
{"version":"dev","providers":[...,{"name":"mock","healthy":false,"state":"down","last_seen":"2026-12-28T20:09:50.797798Z"},
 {"name":"mock-b","healthy":true,"state":"up","last_seen":"2026-12-28T20:10:05.814106Z"},...]}
$ curl ... | grep -iE "^HTTP|x-gateway-(provider|failovers)"
HTTP/1.1 200 OK
x-gateway-provider: mock-b
x-gateway-failovers: 0
$ docker compose start mock                 # healthy again on the next check
```

Then open http://localhost:8100/dashboard/admin and log in with `ADMIN_KEY`. The requests above are on the overview and in the request log, the two refusals are in the Refused figure, and `mock` is back to up on the providers page.
