"""Optional tracing: every chat turn (planner, tool calls, LLM prompts, guard retries) sent as OpenTelemetry spans.

Off unless TRACING_ENDPOINT is set. Any OTLP/HTTP collector works, so switching tools is a .env change:
  Phoenix (local, dev):  TRACING_ENDPOINT=http://localhost:6006/v1/traces       (`make phoenix`)
  Langfuse (deploy):     TRACING_ENDPOINT=https://cloud.langfuse.com/api/public/otel/v1/traces
                         TRACING_HEADERS=Authorization=Basic <base64 of public_key:secret_key>
Traces hold customer messages and order data: only send them to a collector you'd trust with that."""
import logging

from app import config

log = logging.getLogger("chatbot.tracing")
_started = False


def annotate(attributes: dict) -> None:
    """Attributes on the current span (the turn's format_response step), e.g. this turn's flags, so a collector
    can filter on them. A no-op when tracing is off."""
    if not _started:
        return
    try:
        # The LangChain instrumentor doesn't make its spans the active context inside a node, so OpenTelemetry's
        # own get_current_span() finds nothing there; OpenInference tracks the running node's span itself.
        from openinference.instrumentation.langchain import get_current_span
        span = get_current_span()
        if span is None:
            return
        for k, v in attributes.items():
            span.set_attribute(k, v)
    except Exception:  # noqa: BLE001 - tracing must never break a chat
        pass


def setup() -> None:
    """Instrument LangChain/LangGraph once per process. Never breaks a chat: a missing package or a bad
    endpoint only logs a warning (the exporter retries in the background and drops what it can't send)."""
    global _started
    if _started or not config.TRACING_ENDPOINT:
        return
    _started = True
    try:
        from openinference.instrumentation.langchain import LangChainInstrumentor
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor
    except ImportError as e:
        log.warning("TRACING_ENDPOINT is set but tracing packages are missing (%s): pip install -r requirements.txt", e)
        return
    # "openinference.project.name" groups the traces into a project in Phoenix; other collectors ignore it.
    provider = TracerProvider(resource=Resource.create({"service.name": config.TRACING_PROJECT,
                                                        "openinference.project.name": config.TRACING_PROJECT}))
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=config.TRACING_ENDPOINT,
                                                                    headers=config.TRACING_HEADERS)))
    LangChainInstrumentor().instrument(tracer_provider=provider)
    log.info("tracing to %s (project %s)", config.TRACING_ENDPOINT, config.TRACING_PROJECT)
