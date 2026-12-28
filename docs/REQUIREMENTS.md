# Requirements

What the gateway has to do, and the targets I test against.

## 1. Problem

My apps need LLM answers. I cannot pay to host a model. I have a Hugging Face token with a small monthly credit and a free local model (Sasta Ollama) that is only available when my Mac is on. Without a layer in between, every app has to know about both, nothing protects the credit, and nothing records usage.

## 2. Users

| User | What they want |
|---|---|
| Diablo (an app) | Send an OpenAI-style request and get an answer or a clear error |
| Me as operator | See usage, set limits, see provider health, find one request by id |
| Any OpenAI client | Work by changing only the base URL and key |

## 3. Functional requirements

| ID | Requirement |
|---|---|
| F1 | Accept `POST /v1/chat/completions` in OpenAI format, streaming and non-streaming |
| F2 | Authenticate each request with a gateway key |
| F3 | Enforce per-key requests per minute |
| F4 | Enforce per-key tokens per minute |
| F5 | Enforce per-key tokens per day |
| F5a | Enforce an optional per-user requests per minute inside a key, keyed on the OpenAI `user` field |
| F6 | Map a model alias to an ordered list of providers |
| F7 | Check provider health in the background and skip unhealthy ones |
| F8 | Fail over to the next provider when one fails before the first chunk is sent to the client |
| F9 | Rest a provider that keeps failing (circuit breaker) |
| F10 | Record one usage row per request |
| F11 | Cancel the upstream call when the client disconnects |
| F12 | Admin API and a small React dashboard: keys, usage, provider health, request log, counts of refused requests |
| F13 | Public status endpoint with provider health |
| F14 | Metrics endpoint for Prometheus |
| F15 | Carry `X-Request-Id` from client to provider and into logs |

The dashboard is small on purpose: keys, usage (with refused counts), provider health and the request log.

## 4. Non-functional requirements (targets)

| ID | Requirement | Target |
|---|---|---|
| N1 | Added latency before the first upstream byte, mock provider | p50 under 5 ms, p99 under 25 ms |
| N2 | Throughput with the mock | at least 200 requests/sec within N1 |
| N3 | Rate limit correctness under concurrency | Never more than the bucket allows: the limit, plus what refills while the burst runs (one request per 3 s at 20 per minute). While Redis is down, the same per process |
| N4 | Usage accuracy | Usage rows equal provider-reported tokens exactly |
| N5 | Time to stop using a dead provider | under 10 seconds |
| N6 | Client errors caused only by one provider being down while another is usable | 0 |
| N7 | Availability | Restarts by itself after a crash or a reboot |
| N8 | Security | Keys hashed, no prompt text in logs, Trivy image scan in CI clean of high and critical |
| N9 | Cost | Tests, CI jobs and load tests cost nothing: they use stand-ins |

How it does against these targets:

- **N1, N2.** On my laptop, at 300 requests per second every request succeeded and the gateway's own time was at most 1 ms at p99; at 400, every request succeeded with 0 ms at p50 and 3 ms at p99. The step at 200 missed the target with 29 ms at p99. It ran first, and the run straight at the mock before it had a long tail too. [load-test.md](load-test.md) has every run.
- **N3.** 50 runs of each concurrency test in a row passed ([TESTING.md](TESTING.md)).
- **N5.** A failed call moves to the next provider within that request. After 5 failures in 30 s the breaker opens, and two failed health pings, 5 s apart, mark a provider down. That takes about 10 s when it refuses connections and up to 14 s when it hangs, unless the breaker opens first. A provider that hangs costs each waiting request its own timeout (`timeout_s`).
- **N6.** In the failure runs every request got an answer when one provider was killed.

## 5. Scope

Chat completions only. One operator, me, with a handful of keys. Billing, user accounts, other model endpoints, prompt templates, routing by cost and several regions are outside it. There is no response cache, for the reasons in [D19](DECISIONS.md#d19-i-removed-the-response-cache).

## 6. Constraints

- I do not host a model. The providers are the Hugging Face router, Sasta Ollama on my Mac, and a mock for tests and demos.
- Python 3.13 and FastAPI, so all three projects share one stack.
- Only free resources: it runs on one free Oracle VM next to Diablo ([DEPLOYMENT.md](DEPLOYMENT.md)).
- Real traffic is tens of requests per minute at most. The load test goes far beyond that on the mock.

## 7. Accepted when

1. The `openai` client works through the gateway for the mock provider, and for Sasta when I run it locally.
2. With a token set, stopping Sasta moves `small` to Hugging Face with no client error. The `mock` alias fails over from mock to mock-b.
3. The concurrency test passes 50 runs in a row.
4. Usage totals match the mock's count after the failure runs.
5. The load and failure tests are written up with the numbers from my runs.
6. Diablo's traffic is visible in the request log.
7. A per-user limit holds under concurrency: one user sending 200 parallel requests with a limit of 5 gets exactly 5, and a second user on the same key is unaffected.
