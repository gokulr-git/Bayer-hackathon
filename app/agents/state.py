from typing import TypedDict, Annotated
from operator import add


def last_value(existing, new):
    """Reducer that keeps the last written value."""
    return new


class IncidentState(TypedDict):
    incident_id: str
    alert: dict
    phase: Annotated[str, last_value]
    investigation_plan: Annotated[list, last_value]
    findings: Annotated[list, add]
    correlations: Annotated[list, last_value]
    root_cause: Annotated[str, last_value]
    decision: Annotated[dict, last_value]
    actions_taken: Annotated[list, last_value]
    rca_report: Annotated[str, last_value]
    trace: Annotated[list, add]
