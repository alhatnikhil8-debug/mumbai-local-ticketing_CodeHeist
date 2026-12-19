import os

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor



class PrivacyExporter(OTLPSpanExporter):
    def export(self, spans):
        for span in spans:
            attrs = span._attributes
            if attrs is not None:
                for key in list(attrs):
                    if any(word in key.lower() for word in (
                        "email", "recipient", "password",
                        "authorization", "cookie", "token",
                        "idempotency", "statement", "query",
                        "url", "http.target", "connection_string"
                    )):
                        del attrs[key]

            for event in span.events:
                if event.attributes is not None:
                    for key in list(event.attributes):
                        if key.startswith("exception."):
                            del event.attributes[key]

        return super().export(spans)


def setup_tracing(app, service_name):
    resource = Resource.create({
        "service.name": service_name,
        "service.version": "1.0.0"
    })

    provider = TracerProvider(resource=resource)
    trace.set_tracer_provider(provider)

    exporter = PrivacyExporter(
        endpoint=os.getenv(
            "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT",
            "http://otel-collector:4318/v1/traces"
        )
    )

    provider.add_span_processor(
        BatchSpanProcessor(exporter)
    )

    FastAPIInstrumentor.instrument_app(
        app,
        tracer_provider=provider,
        excluded_urls="health,docs,openapi.json"
    )

    HTTPXClientInstrumentor().instrument(
        tracer_provider=provider
    )

    if service_name != "mock-gateway":
        from . import db
        SQLAlchemyInstrumentor().instrument(
            engine=db.engine,
            tracer_provider=provider,
            enable_commenter=False
        )
