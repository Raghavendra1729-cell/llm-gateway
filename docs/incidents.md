# Incidents

Real problems I hit while building the gateway. Each one says what I saw, why it happened and what I changed.

## Body size cap skipped by chunked uploads

- **Seen:** The 1 MB body cap only looked at the `Content-Length` header. A request sent with `Transfer-Encoding: chunked`, or with no `Content-Length` at all, could post a body of any size.
- **Cause:** The middleware trusted the header and never looked at the bytes.
- **Fix:** The middleware now also wraps `receive` and counts the bytes of every `http.request` message. Past the cap it answers 413. FastAPI turns any error raised while reading the body into its own 400, so the middleware also replaces the app's response once it knows the body was too big. A non-numeric `Content-Length` gets a 400; uvicorn already refuses that header itself, so the middleware check is a second line and is tested at the ASGI level.

## Redis connection pool ran out under the concurrency test

- **Seen:** The 200-parallel-requests test let more than 20 requests through on a key with a limit of 20.
- **Cause:** The default redis-py pool raised "Too many connections" under the burst. The limiter treated that as "Redis is down" and switched to the in-process fallback bucket, which has its own separate allowance.
- **Fix:** A `BlockingConnectionPool` with 100 connections that waits for a free connection instead of failing. Lesson: a fallback path can hide a real error and turn it into a correctness bug.

## The concurrency test opened too many connections at once

- **Seen:** One of four 50-run passes had 99 passed and 1 failed, without a status code to look at.
- **Cause:** Most likely the test, not the limiter. It opened up to 200 new connections at once to a gateway in the same process, and macOS keeps at most 128 waiting connections (`kern.ipc.somaxconn`). A refused connect is an exception, so the count check failed.
- **Fix:** The test client uses at most 100 keep-alive connections and retries a failed connect, and the asserts print the status codes. The full 50-run pass afterwards: 100 passed, output saved in `loadtest/results/`. Lesson: save the output of every long test run.

## Concurrency test saw 21 instead of 20 once in 50 runs

- **Seen:** One run of 50 passed 21 requests on a limit of 20.
- **Cause:** Not a limiter bug. The bucket refills `rpm / 60` tokens per second, so at 20 per minute one token comes back every 3 seconds, and that run took longer than 3 seconds.
- **Fix:** The test now asserts `limit <= passed <= limit + floor(elapsed * rpm / 60)`, which is exactly what a token bucket allows. In a normal fast run that is still exactly 20.

## Negative max_tokens slipped past the token budget

- **Seen:** `max_tokens` was not validated. A large negative value made the token estimate negative, so the request passed the budget check and even added credit back to the bucket.
- **Cause:** The estimate was `prompt + (max_tokens or default)` with no bounds on input that the caller controls.
- **Fix:** `max_tokens` and `max_completion_tokens` must be at least 1 and at most `MAX_TOKENS_CAP`, `n` is between 1 and 8 and multiplies the reservation, and the limiter itself refuses any estimate that is not positive. Tests check that bad values get a 400 and leave the budget unchanged.

## A revoked key could come back from the cache

- **Seen:** A race: a request misses the key cache and reads the key from Postgres, an admin revokes the key and deletes the cached record, and then the first request writes its stale "active" copy into the cache. The revoked key works for another 60 seconds.
- **Cause:** Delete-then-fill has no ordering between the two writers.
- **Fix:** Revoke now writes a short-lived `revoked` marker instead of deleting, the cache fill uses `SET NX`, and a lookup that finds the marker refuses the key. A test forces the exact order (read, revoke, then fill) and the key is refused. ([D6](DECISIONS.md#d6-key-cache-in-redis-with-hmac-names-and-a-revoke-tombstone))

## A hanging provider held every request for a minute

- **Seen:** In the failure run where the mock accepts requests and never answers, the k6 clients ran out of workers and hundreds of requests never finished inside the 30 second run.
- **Cause:** A non-streaming call has no first-token deadline, because the provider sends nothing until the whole answer is ready. The only limit was the provider's `timeout_s`, which defaulted to 60 seconds. Every request waited the full minute, so the breaker never saw a failure, and the health check kept saying "up" because the mock's `/health` still answered.
- **Fix:** `timeout_s: 10` for the two mocks in `providers.yaml`. Sasta and HF still use the 60 second default, because a real model can take that long for a long answer. In the rerun the requests in flight waited 10 seconds, failed over to mock-b, the breaker opened, and every later request went straight to mock-b with no client errors.

## Usage rows lost when the gateway was overloaded

- **Seen:** In the load test at 500 requests per second (`loadtest/results/20261214-210028.jsonl`) the gateway answered 11,266 requests with 200 but wrote only 10,578 usage rows, and logged `usage queue full, row dropped` 688 times.
- **Cause:** The usage queue (`USAGE_BUFFER_MAX`, 1000) is checked when a request is admitted. With the process behind, many requests were already admitted and in flight when the queue filled, and each of those that finished afterwards had nowhere to put its row. So the "refuse before admitting" rule does not fully stop rows being dropped.
- **Why it mattered:** Those requests used tokens that were never counted in Postgres, so the dashboard and a budget rebuilt from Postgres undercount, which breaks the rule that usage totals match what was sent.
- **Fix:** A request reserves a queue slot when it is admitted, and its row fills that slot when it ends. The test `test_requests_in_flight_when_the_backlog_fills_still_get_rows` locks the usage table, sends 10 requests at once against a queue of 3, and checks that every 200 has a row; it failed before the change with 6 rows dropped.
- **After:** Same command, `loadtest/run.sh "500" 30s`, after rebuilding the container (`loadtest/results/20261214-213905.jsonl`): 7,304 answers with 200 and 7,304 usage rows, all `ok`. The other 7,096 requests got 503. `gateway_usage_slots_held` read 0 after the run. Fewer 200s than before is expected: the queue size now also caps the requests in flight, so the overloaded gateway refuses early instead of answering late.

## A hung provider also took down the healthy one behind it

- **Seen:** A test with a pool of 5 connections, a hung first provider and 15 requests at once gave 504 to every one of them, although the second provider was fine.
- **Cause:** All providers shared one pool of 500 connections. The hung provider kept them all, so the failover request to the healthy provider timed out while waiting for a connection. That timeout even counted against the healthy provider's breaker.
- **Fix:** One pool per provider address, a wait of 1 second instead of 5, and a full pool is no longer treated as a provider failure. Tests: `test_a_hung_provider_does_not_use_up_the_connections_of_the_next_one` and `test_a_burst_that_fills_our_own_pool_is_a_retryable_503_and_not_a_provider_failure`.

## A stream that broke in the middle was recorded as ok

- **Seen:** While reading the relay code I asked what happens when a provider sends `{"error": ...}` as an event after some text. A test showed that the event went to the caller with the provider's own text.
- **Cause:** Only the first event of a stream was checked for an error, so the rest of the stream was relayed and counted as a good one.
- **Fix:** Every event is checked, also one that carries text or usage next to the error. The caller gets the gateway's own error event and `[DONE]`, and the row says `stream_error`.

## A bad number in one request opened the breaker for everyone

- **Seen:** While reviewing the code I sent `"temperature": 1e999`. The caller got a 502, and after five of these the breaker of a healthy provider was open, so every key lost it for 20 seconds. With `"stream": true` the same body gave a 500.
- **Cause:** Python reads `1e999` as infinity, and the HTTP client refuses to write infinity as JSON. That `ValueError` was raised in the same block that catches a broken answer from the provider, so my own failed send was counted as the provider's fault. Half of a surrogate pair (`"\ud800"`) in a message did the same.
- **Fix:** The gateway checks that the body can be written as JSON when it counts the characters for the estimate, before any limit or provider, and answers 400. A test sends six such requests and checks that no provider was called and the breaker is closed.
