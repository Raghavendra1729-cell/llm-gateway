# Incidents

Real problems I hit while building the gateway. Each one says what I saw, why it happened and what I changed.

## Body size cap skipped by chunked uploads

- **Seen:** The 1 MB limit only looked at the `Content-Length` header. A request sent with `Transfer-Encoding: chunked` has no such header and could post a body of any size.
- **Cause:** The middleware trusted the header and never looked at the bytes.
- **Fix:** It now also counts the bytes while they arrive and answers 413 past the limit. FastAPI turns an error raised while reading the body into its own 400, so the middleware replaces that response with the 413.

## Redis connection pool ran out under the concurrency test

- **Seen:** The test with 200 parallel requests let more than 20 through on a key with a limit of 20.
- **Cause:** The default Redis pool raised "Too many connections" under the burst. The limiter took that for "Redis is down" and switched to the bucket in memory, which has its own separate allowance.
- **Fix:** A pool with 100 connections that waits for a free one instead of failing. Lesson: a fallback can hide a real error.

## The concurrency test opened too many connections at once

- **Seen:** One of four 50-run passes had 99 passed and 1 failed, without a status code to look at.
- **Cause:** Most likely the test itself. It opened up to 200 new connections at once, and macOS keeps at most 128 waiting ones (`kern.ipc.somaxconn`).
- **Fix:** The test client uses at most 100 connections and retries a failed connect, and the test prints the status codes. The full 50-run pass afterwards had 100 passed. Lesson: save the output of every long test run.

## Concurrency test saw 21 instead of 20 once in 50 runs

- **Seen:** One run of 50 passed 21 requests on a limit of 20.
- **Cause:** The limiter was right. At 20 per minute a token comes back every 3 seconds, and that run took longer than 3 seconds.
- **Fix:** The test now allows the limit plus what refilled during the run (`limit + floor(elapsed * rpm / 60)`). In a normal fast run that is still exactly 20.

## Negative max_tokens slipped past the token budget

- **Seen:** A large negative `max_tokens` made the token estimate negative, so the request passed the budget check and even added credit to the bucket.
- **Cause:** I used a number from the caller without checking it.
- **Fix:** `max_tokens` must be at least 1 and at most `MAX_TOKENS_CAP`, `n` is between 1 and 8, and the limiter refuses any estimate that is not positive. Tests check that bad values get a 400 and leave the budget unchanged.

## A revoked key could come back from the cache

- **Seen:** A race. A request reads a key from Postgres, an admin revokes the key and deletes the cached copy, and then the first request writes its old "active" copy into the cache. The revoked key works for another 60 seconds.
- **Cause:** Nothing decides which of the two writes counts.
- **Fix:** Revoke writes a short-lived `revoked` marker instead of deleting, and the cache is filled with `SET NX`, which never overwrites it. A test forces the exact order and the key is refused. ([D6](DECISIONS.md#d6-key-cache-in-redis-with-hmac-names-and-a-revoke-tombstone))

## A hanging provider held every request for a minute

- **Seen:** In a failure run the mock accepted requests and never answered. k6 ran out of workers, and hundreds of requests did not finish inside the 30 seconds.
- **Cause:** A non-streaming call has no earlier sign that a provider hangs, so only `timeout_s` ends it, and that was 60 seconds. The breaker saw no failure in that time, and the health check still said "up".
- **Fix:** `timeout_s: 10` for the mocks. Sasta Ollama and Hugging Face keep 60 seconds, because a real model can take that long. In the rerun the waiting requests moved to `mock-b` after 10 seconds, the breaker opened, and no client got an error.

## Usage rows lost when the gateway was overloaded

- **Seen:** At 500 requests per second (`loadtest/results/20261214-210028.jsonl`) the gateway answered 11,266 requests but wrote only 10,578 usage rows, and logged `usage queue full, row dropped` 688 times. The dashboard and a budget rebuilt from Postgres would have counted too little.
- **Cause:** I checked the queue (`USAGE_BUFFER_MAX`, 1000) only when a request came in. Many requests were already on their way when it filled, and had nowhere to put their row.
- **Fix:** A request reserves its place in the queue before the provider call, and its row fills that place at the end. A test locks the usage table, sends 10 requests at once against a queue of 3 and checks that every 200 has a row. Before the change it failed with 6 rows dropped.
- **After:** The same run (`loadtest/results/20261214-213905.jsonl`) had 7,304 answers and 7,304 rows. The other 7,096 requests got 503. Fewer answers than before are expected, because the queue now also limits the requests in flight.

## A hung provider also took down the healthy one behind it

- **Seen:** A test with a pool of 5 connections, a hung first provider and 15 requests at once gave 504 to every one of them, although the second provider was fine.
- **Cause:** All providers shared one pool of 500 connections. The hung provider kept them all, and the healthy one timed out while waiting for a connection. That even counted against its breaker.
- **Fix:** One pool per provider address, a wait of 1 second instead of 5, and a full pool no longer counts as a failure of the provider. Two tests cover it.

## A stream that broke in the middle was recorded as ok

- **Seen:** While reading the relay code I asked what happens when a provider sends `{"error": ...}` as an event after some text. A test showed that the event went to the caller with the provider's own text.
- **Cause:** Only the first event of a stream was checked for an error, so the rest was passed on and counted as a good stream.
- **Fix:** Every event is checked, also one that carries text or usage next to the error. The caller gets the gateway's own error event and `[DONE]`, and the row says `stream_error`.

## A bad number in one request opened the breaker for everyone

- **Seen:** I sent `"temperature": 1e999`. The caller got a 502, and after five of these the breaker of a healthy provider was open, so every key lost it for 20 seconds. With `"stream": true` the same body gave a 500.
- **Cause:** Python reads `1e999` as infinity, and the HTTP client cannot write infinity as JSON. That error was raised in the block that catches broken answers, so my own failed send counted as the provider's fault. Half of a surrogate pair (`"\ud800"`) in a message did the same.
- **Fix:** The gateway checks that the body can be written as JSON before any limit or provider, and answers 400. A test sends six such requests and checks that no provider was called and the breaker is closed.
