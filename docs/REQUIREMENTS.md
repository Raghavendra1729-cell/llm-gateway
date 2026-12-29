# Requirements

What the gateway has to do, and the targets I test against.

## 1. Problem

My apps need LLM answers, and I cannot pay to host a model. I have a Hugging Face token with a small monthly credit, and a free local model (Sasta Ollama) that is only there when my Mac is on. Without a layer in between, every app has to know about both, nothing protects the credit, and nothing records usage.

## 2. Users

- **Diablo, an app:** send an OpenAI-style request and get an answer or a clear error.
- **Me as operator:** see usage and provider health, set limits, find one request by its id.
- **Any OpenAI client:** work by changing only the base URL and the key.

## 3. Functional requirements

- **Chat.** Accept `POST /v1/chat/completions` in OpenAI format, streaming and non-streaming, with a gateway key.
- **Limits.** For each key requests per minute, tokens per minute and tokens per day. If the key asks for it, also requests per minute for each user inside it.
- **Providers.** Map a model alias to an ordered list of providers. Check their health in the background, skip one that is down, and rest one that keeps failing (circuit breaker).
- **Failover.** Move to the next provider when one fails before the first chunk reached the client.
- **Usage.** Record one row per request. Cancel the provider call when the client disconnects.
- **Seeing what happens.** An admin API with a small dashboard, a public status endpoint, metrics for Prometheus, and one `X-Request-Id` from the client to the provider and into the logs.

## 4. Non-functional requirements (targets)

| ID | Requirement | Target |
|---|---|---|
| N1 | Time the gateway adds, with the mock provider | p50 under 5 ms, p99 under 25 ms |
| N2 | Throughput with the mock | at least 200 requests per second within N1 |
| N3 | Rate limit under parallel requests | never more than the limit plus what refills meanwhile |
| N4 | Usage accuracy | usage rows equal the tokens the provider reports |
| N5 | Time to stop using a dead provider | under 10 seconds |
| N6 | Client errors when one provider is down and another works | 0 |
| N7 | Availability | restarts by itself after a crash or a reboot |
| N8 | Security | keys hashed, no prompt text in logs, no high or critical finding that has a fix in the CI scan |
| N9 | Cost | tests, CI jobs and load tests cost nothing |

How it does against these targets:

- **N1, N2.** On my laptop, at 300 requests per second every request succeeded and the gateway's own time was at most 1 ms at p99. At 400 it was 3 ms. The step at 200 missed the target with 29 ms at p99. It ran first, and the run straight at the mock before it had a long tail too ([load-test.md](load-test.md#load-15-december-2026)).
- **N3, N4.** 50 runs of each concurrency test in a row passed, and the usage totals match the mock's own count ([TESTING.md](TESTING.md)).
- **N5.** One failed call moves to the next provider at once. Until all requests skip a dead provider it takes 5 failures in 30 s (the breaker), or two failed health pings: about 10 s when it refuses connections, up to 14 s when it hangs.
- **N6.** In the failure runs every request got an answer when one provider was killed.
- **N7.** After a reboot of the server in December 2026 all containers came back by themselves ([DEPLOYMENT.md](DEPLOYMENT.md#what-i-ran)).

## 5. Scope

Chat completions only, and one operator, me, with a handful of keys. Billing, user accounts, other model endpoints, routing by cost and several regions are outside it. There is no response cache, for the reasons in [D19](DECISIONS.md#d19-i-removed-the-response-cache).

## 6. Constraints

- I do not host a model. The providers are the Hugging Face router, Sasta Ollama on my Mac, and mocks for tests and demos.
- Python 3.13 and FastAPI, so all three projects share one stack.
- Only free resources: it runs on one free Oracle VM next to Diablo.
- Real traffic is tens of requests per minute at most.
