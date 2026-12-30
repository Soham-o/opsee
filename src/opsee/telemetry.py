"""Metrics, structured logs and traces. All three carry the correlation ID of the release."""

from __future__ import annotations

import contextlib
import contextvars
import datetime as dt
import json
import logging
import re
import sys
import uuid
from collections.abc import Iterator

from opentelemetry import trace
from opentelemetry.context import Context
from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram

REGISTRY = CollectorRegistry()
RELEASES = Counter("opsee_releases", "Release state changes", ["status"], registry=REGISTRY)
DEPLOYMENTS = Counter("opsee_deployments", "Finished deployments", ["environment", "kind", "status"], registry=REGISTRY)
DEPLOYMENT_SECONDS = Histogram("opsee_deployment_duration_seconds", "From request to a final state", ["environment", "kind"],
                               buckets=(5, 15, 30, 60, 120, 300, 600, 1200, 3600), registry=REGISTRY)  # fmt: skip
POLICY = Counter("opsee_policy_outcomes", "Policy verdicts", ["gate", "outcome"], registry=REGISTRY)
JOB_FAILURES = Counter("opsee_job_failures", "Jobs that raised an error", ["job"], registry=REGISTRY)
JOBS = Counter("opsee_jobs", "Jobs that ran", ["job"], registry=REGISTRY)
WEBHOOKS = Counter("opsee_webhook_deliveries", "Webhook deliveries", ["outcome"], registry=REGISTRY)
RECONCILER_LAG = Gauge("opsee_reconciler_lag_seconds", "Age of the last complete reconciliation", registry=REGISTRY)
OPEN_INCIDENTS = Gauge("opsee_open_incidents", "Incidents without a resolution", ["severity"], registry=REGISTRY)
PENDING_APPROVALS = Gauge("opsee_pending_approvals", "Approvals waiting for a person", registry=REGISTRY)
HTTP_SECONDS = Histogram("opsee_http_request_seconds", "API response time", ["method", "route", "status"], registry=REGISTRY)

correlation: contextvars.ContextVar[str] = contextvars.ContextVar("correlation", default="")
tracer = trace.get_tracer("opsee")

_SENSITIVE = re.compile(
    r"(?i)(authorization|cookie|set-cookie|x-csrf-token|x-hub-signature-256|x-opsee-signature|client_secret|code_verifier|password|token)"
    r"(['\"]?\s*[:=]\s*['\"]?)([^\s'\",;}]+(?:\s+[^\s'\",;}]+)?)"
)
_TOKENS = re.compile(
    r"\b(gh[pousr]_\w{20,}|github_pat_\w{20,}|eyJ[\w-]{10,}\.[\w-]+\.[\w-]+|opsee_\w{20,})\b|-----BEGIN[^-]+-----[\s\S]*?-----END[^-]+-----"
)


def redact(text: str) -> str:
    return _TOKENS.sub("[redacted]", _SENSITIVE.sub(r"\1\2[redacted]", text))


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, object] = {
            "time": dt.datetime.fromtimestamp(record.created, dt.UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname.lower(),
            "logger": record.name,
            "message": redact(record.getMessage()),
        }
        if correlation.get():
            entry["correlation_id"] = correlation.get()
        span = trace.get_current_span().get_span_context()
        if span.is_valid:
            entry["trace_id"] = f"{span.trace_id:032x}"
        if record.exc_info:
            entry["error"] = redact(self.formatException(record.exc_info))
        return json.dumps(entry, ensure_ascii=False)


def configure_logging(level: str = "INFO") -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    logging.basicConfig(level=level, handlers=[handler], force=True)
    logging.getLogger("uvicorn.access").disabled = True


def configure_tracing(endpoint: str, service: str) -> None:
    """Traces leave the process only when a Collector address is configured."""
    if not endpoint:
        return
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    provider = TracerProvider(resource=Resource.create({"service.name": service}))
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=f"{endpoint.rstrip('/')}/v1/traces")))
    trace.set_tracer_provider(provider)


def _trace_of(correlation_id: str) -> Context | None:
    """The correlation ID of a release is also its trace ID, so all its jobs form one trace."""
    try:
        number = uuid.UUID(correlation_id).int
    except ValueError:
        return None
    parent = trace.SpanContext(number, number >> 64, is_remote=True, trace_flags=trace.TraceFlags(trace.TraceFlags.SAMPLED))
    return trace.set_span_in_context(trace.NonRecordingSpan(parent))


@contextlib.contextmanager
def follow(name: str, correlation_id: str = "") -> Iterator[None]:
    token = correlation.set(correlation_id or correlation.get())
    try:
        attributes = {"opsee.correlation_id": correlation.get()}
        with tracer.start_as_current_span(name, context=_trace_of(correlation_id), attributes=attributes):
            yield
    finally:
        correlation.reset(token)
