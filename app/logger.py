"""
Structured JSON logger for CloudWatch Logs.

CloudWatch automatically parses JSON log lines into searchable fields.
Each log entry includes: incident_id, agent, phase, event, input, output, duration_ms, etc.
"""

import json
import logging
import sys
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from functools import wraps


class CloudWatchJsonFormatter(logging.Formatter):
    """Formats log records as single-line JSON for CloudWatch ingestion."""

    def format(self, record):
        log_entry = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }

        # Merge any structured data attached to the record
        if hasattr(record, "structured"):
            log_entry.update(record.structured)

        return json.dumps(log_entry, default=str)


def setup_logging():
    """Configure root logger with JSON formatter for CloudWatch."""
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(CloudWatchJsonFormatter())

    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(logging.INFO)

    # Suppress noisy libraries
    logging.getLogger("botocore").setLevel(logging.WARNING)
    logging.getLogger("urllib3").setLevel(logging.WARNING)


def _get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)


def agent_log(
    incident_id: str,
    agent: str,
    phase: str,
    event: str,
    *,
    input_data: dict | str | None = None,
    output_data: dict | str | None = None,
    duration_ms: float | None = None,
    metadata: dict | None = None,
    level: int = logging.INFO,
):
    """Emit a structured agent log entry.

    In CloudWatch Logs Insights you can query like:
        fields @timestamp, agent, phase, event, incident_id
        | filter agent = "logs_agent"
        | sort @timestamp asc
    """
    logger = _get_logger(f"agent.{agent}")

    structured = {
        "incident_id": incident_id,
        "agent": agent,
        "phase": phase,
        "event": event,
    }

    if input_data is not None:
        if isinstance(input_data, str) and len(input_data) > 500:
            input_data = input_data[:500] + "...(truncated)"
        structured["input"] = input_data

    if output_data is not None:
        if isinstance(output_data, str) and len(output_data) > 500:
            output_data = output_data[:500] + "...(truncated)"
        structured["output"] = output_data

    if duration_ms is not None:
        structured["duration_ms"] = round(duration_ms, 1)

    if metadata:
        structured["metadata"] = metadata

    record = logger.makeRecord(
        name=logger.name,
        level=level,
        fn="",
        lno=0,
        msg=f"[{incident_id}] [{phase.upper():12s}] {agent:15s} | {event}",
        args=(),
        exc_info=None,
    )
    record.structured = structured
    logger.handle(record)


@contextmanager
def agent_step(incident_id: str, agent: str, phase: str):
    """Context manager that times an agent step and logs start/end."""
    agent_log(incident_id, agent, phase, "STEP_START")
    start = time.perf_counter()
    try:
        yield
        elapsed = (time.perf_counter() - start) * 1000
        agent_log(incident_id, agent, phase, "STEP_COMPLETE", duration_ms=elapsed)
    except Exception as e:
        elapsed = (time.perf_counter() - start) * 1000
        agent_log(
            incident_id, agent, phase, "STEP_FAILED",
            output_data={"error": str(e)},
            duration_ms=elapsed,
            level=logging.ERROR,
        )
        raise


def pipeline_log(incident_id: str, event: str, **kwargs):
    """Log a pipeline-level event (investigation start/end, S3 storage, SNS alert)."""
    agent_log(incident_id, "pipeline", "orchestration", event, **kwargs)
