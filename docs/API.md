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
| 503 | `cache_unavailable` | a key change is saved in Postgres, but the old record may still be in the Redis cache. Send it again; `Retry-After` |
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
- **`state`** is `up` when the last good answer or ping is at most 10 minutes old, `idle` when it is older, and `down` when the gateway will not use the provider. Hugging Face has no health URL, so it is `idle` when nobody sent it a request for a while.
- **`healthy`** only means that the gateway would try the provider. After one dies it can still be true for about 10 s, or 14 s when the provider hangs, because two pings in a row have to fail.

## Public (no auth)

What the public page reads, and its two buttons. All of it comes from one gateway key (`DEMO_KEY`) and two simulated providers. Real traffic, keys and IP addresses are never sent to the page.

| Method | Path | What |
|---|---|---|
| GET | `/public/page` | everything on the page in one answer: the run that is going or the last finished one with its requests, the simulated providers and their breakers, the limits. Kept for 20 s, or 2 s during a run |
| POST | `/public/demo` | no body; starts a run, or joins the one that is going |
| POST | `/public/try` | `{"case": "answer"}`, or `failover`, `unknown_model` or `wrong_key`; sends one request through the gateway and returns the status, headers and body a caller would get, with the time spent in the gateway and at the providers |

- **A run** is 45 requests over about 25 s from four made-up apps. One of them sends 10 close together as one user, so a limit per user shows up as refusals.
- **Limits.** One run a minute per address and 50 a day; joining a run does not count. Single requests: 10 a minute per address, and 60 for all visitors together. Over a limit the answer is 429 `demo_limited`.
- **Errors.** 503 `demo_disabled` without a working `DEMO_KEY`, 503 `demo_unavailable` when Redis cannot count, 503 `stats_unavailable` when Postgres cannot be read.
- **Cleanup.** Rows of the example key go after 30 minutes, except those of the last finished run.

`sim-a` and `sim-b` are the mock provider, mounted inside the gateway at `/sim`. They answer after 150 to 900 ms and fail about 8% of the calls. The model `sim-steady` never fails, so a single request ends with an answer. The alias `demo-failover` asks `sim-a` for a model that always fails, so `sim-b` answers, and after 5 failures in 30 s `sim-a` is skipped, as with a real provider. Callers from another machine get a 404 from `/sim`.

## Admin (header `X-Admin-Key`)

- **Off without a key.** If `ADMIN_KEY` is empty or shorter than 32 characters, every admin request gets 503 `admin_disabled`. A missing or wrong key is 401 `invalid_api_key`.
- **Limited per address.** After 10 failed attempts from one address (one more is allowed each minute) every admin request from it gets 429 `admin_login_limited`, even with the right key.
- **In a browser.** Admin answers carry `Cache-Control: no-store` and no CORS headers, so another site cannot read them.

| Method | Path | What |
|---|---|---|
| POST | `/admin/keys` | create a key; the full key is in the response once |
| GET | `/admin/session` | `{"ok": true}` when the key is right; works while Postgres is down |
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

The output is from my laptop, and ids and times differ on every run. The alias `mock` goes to the two mock providers, so nothing here calls a model.

Make a key and send one request. The headers say which provider answered, how many failed before it, and what is left of the limits:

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

Stop the first provider. The next request fails over to `mock-b`. Once the health check has marked `mock` down, requests skip it and there is no failover left to count:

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

Then open http://localhost:8100/dashboard/admin and log in with `ADMIN_KEY`. The requests above are in the request log, and the two refusals in the Refused figure.
