"""OpenTelemetry metrics for the public question-answering endpoint."""

from time import perf_counter

from fastapi import FastAPI, Request, Response
from opentelemetry.exporter.prometheus import PrometheusMetricReader
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.view import ExplicitBucketHistogramAggregation, View
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest


# The reader translates OpenTelemetry measurements into Prometheus metrics.
_reader = PrometheusMetricReader()
_provider = MeterProvider(
    metric_readers=[_reader],
    views=[View(
        instrument_name="rag.query.duration",
        aggregation=ExplicitBucketHistogramAggregation(
            boundaries=[0.1, 0.25, 0.5, 1, 2, 3, 5, 10, 20, 30, 60]
        ),
    )],
)
_meter = _provider.get_meter("personal_rag")
_requests = _meter.create_counter(
    "rag.query.requests", unit="{request}", description="Completed query requests"
)
_duration = _meter.create_histogram(
    "rag.query.duration", unit="s", description="End-to-end query duration"
)
_tokens = _meter.create_counter(
    "rag.openai.tokens", unit="{token}", description="Tokens reported by OpenAI"
)


def record_token_usage(operation: str, model: str, usage) -> None:
    """Record reported input and output tokens without estimating missing usage."""
    if usage is None:
        return
    for direction, field in (("input", "prompt_tokens"), ("output", "completion_tokens")):
        count = getattr(usage, field, None)
        if count is not None:
            _tokens.add(count, {"operation": operation, "model": model, "type": direction})


def configure_telemetry(app: FastAPI) -> None:
    """Add a metrics endpoint and measure POST /query responses."""

    @app.middleware("http")
    async def measure_query(request: Request, call_next):
        if request.method != "POST" or request.url.path != "/query":
            return await call_next(request)

        started = perf_counter()
        status_code = 500  # An unhandled exception is a failed request.
        try:
            response = await call_next(request)
            status_code = response.status_code
            return response
        finally:
            attributes = {"status_class": f"{status_code // 100}xx"}
            _requests.add(1, attributes)
            _duration.record(perf_counter() - started, attributes)

    @app.get("/metrics", include_in_schema=False)
    def metrics() -> Response:
        return Response(generate_latest(), headers={"Content-Type": CONTENT_TYPE_LATEST})
