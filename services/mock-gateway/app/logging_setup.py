import logging
import os
import re
import sys
from contextvars import ContextVar

from pythonjsonlogger import jsonlogger
from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk._logs import LoggerProvider, LoggingHandler
from opentelemetry.sdk._logs.export import BatchLogRecordProcessor
from opentelemetry.exporter.otlp.proto.http._log_exporter import OTLPLogExporter

correlation_id_var = ContextVar("correlation_id", default="-")
_email = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_sensitive = {"email", "customeremail", "customer_email", "phone",
              "phonenumber", "customerphone"}

def mask(value):
    if isinstance(value, dict):
        return {k: ("[REDACTED]" if str(k).lower() in _sensitive
                    else mask(v)) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [mask(v) for v in value]
    if isinstance(value, str):
        return _email.sub("[REDACTED_EMAIL]", value)
    return value

class ContextFilter(logging.Filter):
    def __init__(self, service):
        super().__init__()
        self.service = service

    def filter(self, record):
        record.correlationId = correlation_id_var.get()
        record.service = self.service
        ctx = trace.get_current_span().get_span_context()
        record.trace_id = format(ctx.trace_id, "032x") if ctx.is_valid else "-"
        record.span_id = format(ctx.span_id, "016x") if ctx.is_valid else "-"
        record.msg = mask(record.getMessage())
        record.args = ()
        return True

def setup_logging(service_name):
    logger = logging.getLogger(service_name)
    if getattr(logger, "_logging_initialized", False):
        return logger

    logger.setLevel(logging.INFO)
    logger.propagate = False
    filt = ContextFilter(service_name)

    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(jsonlogger.JsonFormatter(
        "%(asctime)s %(levelname)s %(name)s %(service)s "
        "%(correlationId)s %(trace_id)s %(span_id)s %(message)s"))
    console.addFilter(filt)
    logger.addHandler(console)

    provider = LoggerProvider(resource=Resource.create(
        {"service.name": service_name}))
    exporter = OTLPLogExporter(endpoint=os.getenv(
        "OTEL_EXPORTER_OTLP_LOGS_ENDPOINT",
        "http://otel-collector:4318/v1/logs"))
    provider.add_log_record_processor(BatchLogRecordProcessor(exporter))
    otlp = LoggingHandler(level=logging.INFO, logger_provider=provider)
    otlp.addFilter(filt)
    logger.addHandler(otlp)

    logger._logging_initialized = True
    return logger
