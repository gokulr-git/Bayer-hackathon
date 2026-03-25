import uuid
import time
from fastapi import FastAPI, HTTPException, BackgroundTasks
from fastapi.middleware.cors import CORSMiddleware
from app.models import AlertInput, IncidentStatus
from app.agents.graph import build_graph
from app.tools.aws_services import send_sns_alert, store_report_s3, ensure_s3_bucket, ensure_sns_topic
from app.config import S3_BUCKET, SNS_TOPIC_ARN
from app.logger import setup_logging, pipeline_log

setup_logging()

app = FastAPI(
    title="Autonomous Incident Commander",
    description="Multi-agent system for diagnosing complex cloud system failures in real-time",
    version="1.0.0",
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

incidents: dict = {}
graph = build_graph()
_sns_topic_arn = ""


@app.on_event("startup")
async def startup_setup():
    global _sns_topic_arn
    try:
        if S3_BUCKET:
            ensure_s3_bucket()
            pipeline_log("SYSTEM", "S3_READY", metadata={"bucket": S3_BUCKET})
    except Exception as e:
        pipeline_log("SYSTEM", "S3_SETUP_SKIPPED", output_data={"reason": str(e)})
    try:
        _sns_topic_arn = ensure_sns_topic()
        if _sns_topic_arn:
            pipeline_log("SYSTEM", "SNS_READY", metadata={"topic_arn": _sns_topic_arn})
    except Exception as e:
        pipeline_log("SYSTEM", "SNS_SETUP_SKIPPED", output_data={"reason": str(e)})


def run_investigation(incident_id: str, alert: dict):
    """Runs the full LangGraph investigation pipeline."""
    pipeline_start = time.perf_counter()

    try:
        pipeline_log(incident_id, "INVESTIGATION_STARTED",
                     input_data=alert,
                     metadata={"graph_nodes": 9, "pipeline": "DETECT→PLAN→INVESTIGATE→CORRELATE→DECIDE→ACT→REPORT"})

        initial_state = {
            "incident_id": incident_id,
            "alert": alert,
            "phase": "detect",
            "investigation_plan": [],
            "findings": [],
            "correlations": [],
            "root_cause": "",
            "decision": {},
            "actions_taken": [],
            "rca_report": "",
            "trace": [],
        }

        result = graph.invoke(initial_state)
        total_ms = (time.perf_counter() - pipeline_start) * 1000

        incident_data = {
            "incident_id": incident_id,
            "status": "resolved",
            "phase": "complete",
            "alert": alert,
            "findings": result.get("findings", []),
            "correlations": result.get("correlations", []),
            "root_cause": result.get("root_cause", ""),
            "decision": result.get("decision", {}),
            "actions_taken": result.get("actions_taken", []),
            "rca_report": result.get("rca_report", ""),
            "trace": result.get("trace", []),
        }
        incidents[incident_id] = incident_data

        pipeline_log(incident_id, "INVESTIGATION_COMPLETE",
                     duration_ms=total_ms,
                     output_data={
                         "root_cause": result.get("root_cause", "")[:150],
                         "decision": result.get("decision", {}).get("decision"),
                         "findings_count": len(result.get("findings", [])),
                         "trace_steps": len(result.get("trace", [])),
                         "report_length": len(result.get("rca_report", "")),
                     })

        # Store report in S3
        s3_path = store_report_s3(incident_id, incident_data["rca_report"], incident_data)
        if s3_path:
            incidents[incident_id]["s3_report_path"] = s3_path
            pipeline_log(incident_id, "S3_REPORT_STORED",
                         output_data={"s3_path": s3_path})

        # Send SNS email alert
        sns_ok = send_sns_alert(
            incident_id,
            incident_data["rca_report"],
            incident_data["decision"],
            topic_arn=_sns_topic_arn,
        )
        pipeline_log(incident_id, "SNS_ALERT_SENT" if sns_ok else "SNS_ALERT_FAILED",
                     metadata={"topic_arn": _sns_topic_arn})

    except Exception as e:
        total_ms = (time.perf_counter() - pipeline_start) * 1000
        pipeline_log(incident_id, "INVESTIGATION_FAILED",
                     duration_ms=total_ms,
                     output_data={"error": str(e)})
        incidents[incident_id] = {
            "incident_id": incident_id,
            "status": "failed",
            "phase": "error",
            "error": str(e),
        }


# ── Endpoints ─────────────────────────────────────────────────────────────────


@app.post("/incident", response_model=IncidentStatus)
async def create_incident(alert: AlertInput, background_tasks: BackgroundTasks):
    """Trigger a new incident investigation."""
    incident_id = f"INC-{uuid.uuid4().hex[:8].upper()}"
    incidents[incident_id] = {
        "incident_id": incident_id,
        "status": "investigating",
        "phase": "detect",
        "alert": alert.model_dump(),
    }
    background_tasks.add_task(run_investigation, incident_id, alert.model_dump())
    return IncidentStatus(
        incident_id=incident_id,
        status="investigating",
        phase="detect",
        message="Investigation started. Poll GET /incident/{id} for status.",
    )


@app.get("/incident/{incident_id}")
async def get_incident(incident_id: str):
    """Get full incident state including findings, decision, and report."""
    if incident_id not in incidents:
        raise HTTPException(status_code=404, detail="Incident not found")
    return incidents[incident_id]


@app.get("/report/{incident_id}")
async def get_report(incident_id: str):
    """Get the generated RCA markdown report."""
    if incident_id not in incidents:
        raise HTTPException(status_code=404, detail="Incident not found")
    inc = incidents[incident_id]
    if inc["status"] != "resolved":
        return {
            "incident_id": incident_id,
            "status": inc["status"],
            "message": "Investigation still in progress",
        }
    return {
        "incident_id": incident_id,
        "rca_report": inc.get("rca_report", ""),
        "s3_report_path": inc.get("s3_report_path", ""),
    }


@app.get("/trace/{incident_id}")
async def get_trace(incident_id: str):
    """Get the chain-of-thought trace showing every agent reasoning step."""
    if incident_id not in incidents:
        raise HTTPException(status_code=404, detail="Incident not found")
    return {
        "incident_id": incident_id,
        "trace": incidents[incident_id].get("trace", []),
    }


@app.get("/incidents")
async def list_incidents():
    """List all incidents with their current status."""
    return [
        {
            "incident_id": v["incident_id"],
            "status": v["status"],
            "phase": v.get("phase", "unknown"),
        }
        for v in incidents.values()
    ]


@app.get("/health")
async def health():
    return {"status": "healthy", "service": "autonomous-incident-commander"}
