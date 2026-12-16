# Requirements

Targets below are goals to test against. They are not results.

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
| F11 | Record one usage row per request |
| F12 | Cancel the upstream call when the client disconnects |
| F13 | Admin API and a small React dashboard: keys, usage, provider health, request log, counts of refused requests |
| F14 | Public status endpoint with provider health |
| F15 | Metrics endpoint for Prometheus |
| F16 | Carry `X-Request-Id` from client to provider and into logs |

The dashboard is small on purpose: keys, usage (with refused counts), provider health and the request log. A playground page for sending test prompts was cut.

## 4. Non-functional requirements (targets)

| ID | Requirement | Target |
|---|---|---|
| N1 | Added latency before the first upstream byte, mock provider | p50 under 5 ms, p99 under 25 ms |
| N2 | Throughput with the mock | at least 200 requests/sec within N1 |
| N3 | Rate limit correctness under concurrency | Never more than the bucket allows: the limit, plus what refills while the burst runs (one request per 3 s at 20 per minute). While Redis is down, the same per process |
| N4 | Usage accuracy | Usage rows equal provider-reported tokens exactly |
| N5 | Time to stop using a dead provider | under 10 seconds (see the note under the table) |
| N6 | Client errors caused only by one provider being down while another is usable | 0 |
| N7 | Availability | Restarts on crash (Compose restart policy); now on one Oracle VM (see [DEPLOYMENT.md](DEPLOYMENT.md); this changed later, see the note under section 6) |
| N8 | Security | Keys hashed, no prompt text in logs, Trivy image scan in CI clean of high and critical |
| N9 | Cost | No test, CI job or load test calls Hugging Face |

N5 status, derived from the settings in `.env.example` and the code, not measured: requests stop going to a dead provider in three ways. A failed call fails over to the next provider within that request. After `BREAKER_FAILURES` (5) failures in `BREAKER_WINDOW_S` (30 s) the breaker opens and the provider is skipped for `BREAKER_COOLDOWN_S` (20 s). The health ping marks it down after two failed pings, 5 s apart with a 2 s timeout. So for traffic, 10 seconds holds when connections are refused (each request fails over at once, and the breaker opens after 5 failures, which takes under a second at 50 requests per second or more), but at very low traffic the breaker can take longer to fill, and a hanging provider costs each request its `timeout_s` first. The `healthy` flag in `/v1/status` can stay true for about 10 s when refused and about 14 s when the provider hangs, so for the flag N5 is not met in the hang case. I have not timed any of this.

N1 and N2 are my first guess. When I wrote this nothing was hosted (that changed later, it now runs on one Oracle VM, see [DEPLOYMENT.md](DEPLOYMENT.md)), so the load test runs locally against the mock provider using k6, on my own machine. The numbers will depend on that machine. After the first load test I keep the targets or change them and write why.

Measured on my laptop (Apple M2, k6 and the services on the same machine, details and files in `load-test.md`): on 2026-12-15 every request succeeded at 200 and 300 requests per second (`loadtest/results/20261215-054923.jsonl`), with `gateway_ms` at most 1 ms at p99 at 300 and 29 ms at p99 at 200, which I could not explain. On 2026-12-14 the same held up to 300 (`20261214-205505.jsonl`, `20261214-210028.jsonl`). The 300 steps meet N1 and N2. The 200 step on 2026-12-15 does not meet N1 (29 ms is above 25 ms). At 400 requests per second the single process fell behind in two of three runs on 2026-12-14 (`20261214-205505.jsonl`, `20261214-210028.jsonl`; the third, `20261214-144436.jsonl`, was clean), so earlier runs at 400 were mixed. On 2026-12-15, on the current code, 400 was clean once (12,001 of 12,001 got 200, `gateway_ms` p50 / p99 0 / 3 ms, which meets N1, `20261215-083308.jsonl`). 500 failed in the same file: 6,129 of 14,421 got 503, 580 were not started and `gateway_ms` p99 was 88 ms, so N1 and N2 are not met at 500. I keep the runs of the two days apart.

## 5. Out of scope

- Billing, payments, user accounts and teams.
- Embeddings, images, audio endpoints.
- Any response cache (see DECISIONS.md).
- A cap on open streams per key (listed under limits in DECISIONS.md).
- Prompt templates, guardrails, content filters.
- Multi-region, autoscaling, Kubernetes.
- Smart routing by cost or quality.
- A playground page in the dashboard.
- Per-user token limits (only requests per minute per user).

## 6. Constraints

- No hosted model. Providers are the HF router (unused until a token is set), Sasta Ollama and a mock.
- Everything ran locally with Docker Compose, with no hosted service and no VM. That changed later: it now also runs on one Oracle VM (see [DEPLOYMENT.md](DEPLOYMENT.md)). The HF provider stays in the config but is skipped as "unconfigured" while `HF_TOKEN` is empty. `main` goes to HF, then Sasta. `small` goes to Sasta, then HF. When neither is usable the caller gets 503 `no_provider_available`. The `mock` alias (mock, then mock-b) is for tests and demos.
- Python 3.13 and FastAPI, so all three projects share one stack.
- Built in about 30 hours.

**This changed later.** The constraints above are the scope I wrote at the start, and I left them as they were. The gateway now also runs on one Oracle Cloud VM at https://gateway-raghav.duckdns.org, behind Caddy, next to Diablo. On the VM only the Hugging Face router is a provider (`providers.prod.yaml`) and `hf` answered a real request there on 2026-12-16 (alias `main`, no failovers); Sasta Ollama runs only on my Mac. How it gets there and how it is run: [DEPLOYMENT.md](DEPLOYMENT.md) and [OPERATIONS.md](OPERATIONS.md).

## 7. Assumptions

- A handful of keys, all mine.
- Real traffic is tens of requests per minute at most. The load test goes far beyond that on the mock.
- Providers speak the OpenAI chat format.

## 8. Rough sizes

- Redis holds a few keys per gateway key.

## 9. Accepted when

1. The `openai` client works through the gateway for the mock provider, and for Sasta when I run it locally.
2. With a token set, stopping Sasta moves `small` to HF with no client error. Without a token, `small` and `main` answer from Sasta, and with Sasta stopped both give 503 `no_provider_available`. The `mock` alias fails over from mock to mock-b.
3. The concurrency test passes 50 runs in a row.
4. Usage totals match the mock's count after the failure runs.
5. The load test and failure test reports are written with real numbers from my runs.
6. Diablo's traffic is visible in the request log.
7. A per-user limit holds under concurrency: one user sending 200 parallel requests with a limit of 5 gets exactly 5, and a second user on the same key is unaffected.
