from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram, generate_latest


class Metrics:
    def __init__(self) -> None:
        self.registry = CollectorRegistry()
        self.requests = Counter(
            "gateway_requests_total",
            "Chat requests that ended, by alias, provider and status",
            ["alias", "provider", "status"],
            registry=self.registry,
        )
        self.added_latency = Histogram(
            "gateway_added_latency_seconds",
            "Time the gateway itself added to a request",
            buckets=(0.001, 0.0025, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1),
            registry=self.registry,
        )
        self.ttft = Histogram(
            "gateway_ttft_seconds", "Time to first token", ["provider"], registry=self.registry
        )
        self.tokens = Counter(
            "gateway_tokens_total", "Tokens served", ["direction"], registry=self.registry
        )
        self.rate_limited = Counter(
            "gateway_rate_limited_total",
            "Requests refused by a limit",
            ["kind"],
            registry=self.registry,
        )
        self.refused = Counter(
            "gateway_refused_total",
            "Requests refused before a provider was called, 429 and 503, by reason",
            ["reason"],
            registry=self.registry,
        )
        self.failovers = Counter(
            "gateway_failovers_total",
            "Requests moved from one provider to another",
            ["from_provider", "to_provider"],
            registry=self.registry,
        )
        self.provider_up = Gauge(
            "gateway_provider_up",
            "1 when the provider can take traffic",
            ["provider"],
            registry=self.registry,
        )
        self.breaker_open = Gauge(
            "gateway_breaker_open",
            "1 when the breaker is open",
            ["provider"],
            registry=self.registry,
        )
        self.usage_slots_held = Gauge(
            "gateway_usage_slots_held",
            "Requests holding a place for their usage row",
            registry=self.registry,
        )
        self.usage_rows_unwritten = Gauge(
            "gateway_usage_rows_unwritten", "Usage rows not yet in Postgres", registry=self.registry
        )
        self.usage_rows_dropped = Counter(
            "gateway_usage_rows_dropped_total",
            "Usage rows given up on because they could not be written",
            registry=self.registry,
        )
        self.redis_errors = Counter(
            "gateway_redis_errors_total", "Redis calls that failed", registry=self.registry
        )
        self.build_info = Gauge(
            "gateway_build_info",
            "1 for the version this process is running",
            ["version"],
            registry=self.registry,
        )

    def set_build_info(self, version: str) -> None:
        self.build_info.clear()
        self.build_info.labels(version).set(1)

    def render(self) -> bytes:
        return generate_latest(self.registry)
