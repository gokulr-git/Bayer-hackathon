from pydantic import BaseModel
from typing import Optional


class AlertInput(BaseModel):
    service: str = "checkout-service"
    metric: str = "p99_latency_ms"
    value: float = 2100.0
    threshold: float = 500.0
    timestamp: str = "2026-03-25T09:45:00Z"
    description: Optional[str] = "Checkout service p99 latency exceeded 500ms threshold"


class IncidentStatus(BaseModel):
    incident_id: str
    status: str
    phase: str
    message: str
