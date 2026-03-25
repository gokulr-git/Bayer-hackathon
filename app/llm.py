import json
import logging
import boto3
from app.config import BEDROCK_REGION, BEDROCK_MODEL_ID, USE_MOCK_LLM

logger = logging.getLogger(__name__)

_client = None


def _get_bedrock_client():
    global _client
    if _client is None:
        _client = boto3.client("bedrock-runtime", region_name=BEDROCK_REGION)
    return _client


def invoke_llm(prompt: str, system: str = "") -> str:
    if USE_MOCK_LLM:
        return _mock_response(prompt)

    try:
        client = _get_bedrock_client()
        model = BEDROCK_MODEL_ID

        messages = [{"role": "user", "content": [{"text": prompt}]}]
        system_list = [{"text": system}] if system else []

        kwargs = {
            "modelId": model,
            "messages": messages,
            "inferenceConfig": {"maxTokens": 2048, "temperature": 0.2},
        }
        if system_list:
            kwargs["system"] = system_list

        response = client.converse(**kwargs)
        return response["output"]["message"]["content"][0]["text"]
    except Exception as e:
        logger.error(f"Bedrock call failed, falling back to mock: {e}")
        return _mock_response(prompt)


def _mock_response(prompt: str) -> str:
    """Deterministic mock responses matching the demo scenario.
    Order matters: later-phase checks (correlate, decide, report) come before
    agent checks, because agent findings embedded in later prompts can false-match."""
    p = prompt.lower()

    # ── Phase: CORRELATE (must be before agent checks) ────────────────────────
    if "correlating findings" in p or "cross-reference" in p:
        return json.dumps({
            "root_cause": (
                "Configuration deployment deploy-2026-03-25-001 reduced "
                "DB_MAX_POOL_SIZE from 20 to 5, causing connection pool exhaustion "
                "under normal checkout load."
            ),
            "correlation_chain": [
                "1. Config deploy at 09:30 UTC changed DB_MAX_POOL_SIZE: 20 → 5",
                "2. Within 2 min, connection pool reached capacity (5/5)",
                "3. Logs show DB_CONN_TIMEOUT starting at 09:32 UTC",
                "4. Metrics confirm p99 latency spike 120ms → 2100ms",
                "5. Error rate climbed 0.1% → 35% as pool stayed saturated",
            ],
            "confidence": 0.97,
            "contributing_factors": [
                "DB_CONNECTION_TIMEOUT also reduced 30s → 5s, accelerating failures",
            ],
        })

    # ── Phase: DECIDE (must be before agent checks) ───────────────────────────
    if "incident remediation" in p:
        return json.dumps({
            "decision": "IMMEDIATE ROLLBACK",
            "actions": [
                "Rollback deploy-2026-03-25-001 to restore DB_MAX_POOL_SIZE=20 and DB_CONNECTION_TIMEOUT=30000",
                "Monitor p99 latency for recovery below 500ms within 5 min",
                "Notify ops-team about misconfiguration in CHG-4521",
                "Add pre-deployment validation for connection pool size changes",
            ],
            "urgency": "IMMEDIATE",
            "estimated_recovery": "5 minutes after rollback",
            "risk_of_inaction": "Continued service degradation affecting all checkout operations",
        })

    # ── Phase: REPORT (must be before agent checks) ───────────────────────────
    if "rca" in p and "report" in p and "markdown" in p:
        return (
            "# Root Cause Analysis — Checkout Service Latency Incident\n\n"
            "## Executive Summary\n"
            "A configuration deployment (deploy-2026-03-25-001) at 09:30 UTC reduced the "
            "database connection pool size from 20 to 5 connections, causing pool exhaustion "
            "and p99 latency spikes to 2100ms on the checkout service.\n\n"
            "## Root Cause\n"
            "Change ticket CHG-4521 modified `DB_MAX_POOL_SIZE` from 20 → 5 and "
            "`DB_CONNECTION_TIMEOUT` from 30000ms → 5000ms. Under normal checkout traffic, "
            "5 connections are insufficient, leading to pool saturation within 2 minutes.\n\n"
            "## Evidence\n"
            "- **Logs:** 47 DB_CONN_TIMEOUT / DB_POOL_EXHAUSTED errors from 09:32–09:50 UTC\n"
            "- **Metrics:** p99 latency 120ms → 2100ms; error rate 0.1% → 35%\n"
            "- **Deploy:** Config change at 09:30 UTC directly precedes all anomalies\n\n"
            "## Timeline\n"
            "| Time (UTC) | Event |\n"
            "|---|---|\n"
            "| 09:30 | Config deploy-2026-03-25-001 applied (pool 20→5) |\n"
            "| 09:32 | First DB connection pool warning |\n"
            "| 09:35 | Connection timeout errors begin |\n"
            "| 09:40 | p99 latency exceeds 1800ms |\n"
            "| 09:45 | Alert triggered: p99 = 2100ms |\n\n"
            "## Recommendation\n"
            "1. **Immediate:** Rollback deploy-2026-03-25-001\n"
            "2. **Short-term:** Add validation rules preventing pool size < 15 in production\n"
            "3. **Long-term:** Require load-test sign-off for connection pool config changes\n\n"
            "## Status: ROLLBACK RECOMMENDED\n"
        )

    # ── Phase: DETECT ─────────────────────────────────────────────────────────
    if "alert has been triggered" in p:
        return json.dumps({
            "severity": "CRITICAL",
            "affected_service": "checkout-service",
            "initial_assessment": (
                "P99 latency spike to 2100ms on checkout-service, 4.2x above the "
                "500ms threshold. Immediate investigation required across logs, "
                "metrics, and deployment history."
            ),
            "recommended_agents": ["logs", "metrics", "deploy"],
        })

    # ── Phase: PLAN ───────────────────────────────────────────────────────────
    if "investigation plan" in p or "create a detailed investigation" in p:
        return json.dumps({
            "plan": [
                "Logs Agent: Search checkout-service logs for errors between 09:25-09:50 UTC",
                "Metrics Agent: Analyze latency, error rate, and DB connection pool metrics",
                "Deploy Agent: Review all deployments to checkout-service in the last 24 hours",
                "Correlate timestamps of anomalies against deployment timeline",
            ],
            "priority": "P1",
            "time_window": "2026-03-25T09:00:00Z to 2026-03-25T10:00:00Z",
        })

    # ── Agent: LOGS ───────────────────────────────────────────────────────────
    if "logs agent" in p or "forensic expert" in p:
        return json.dumps({
            "summary": "Database connection failures causing checkout request failures",
            "error_pattern": "DB_CONN_TIMEOUT and DB_POOL_EXHAUSTED errors starting at 09:32 UTC",
            "key_findings": [
                "First warning at 09:32 UTC: connection pool near capacity (5/5)",
                "Connection timeout errors began at 09:35 UTC with 5000ms timeout",
                "By 09:45 UTC: pool completely exhausted, checkout requests failing at 35% rate",
                "All errors reference the database connection pool subsystem",
            ],
            "error_count": 47,
            "first_error_timestamp": "2026-03-25T09:32:00Z",
            "severity": "CRITICAL",
        })

    # ── Agent: METRICS ────────────────────────────────────────────────────────
    if "metrics agent" in p or "telemetry analyst" in p:
        return json.dumps({
            "summary": "Sharp latency spike correlated with DB connection pool saturation",
            "key_findings": [
                "p99 latency stable at ~120ms until 09:30 UTC",
                "Latency climbed from 120ms to 2100ms between 09:30-09:45 UTC",
                "DB connection pool hit 100% utilization at 09:35 UTC",
                "Error rate rose from 0.1% to 35%",
                "CPU and memory remained normal — not a resource exhaustion issue",
            ],
            "anomaly_start": "2026-03-25T09:30:00Z",
            "severity": "CRITICAL",
        })

    # ── Agent: DEPLOY ─────────────────────────────────────────────────────────
    if "deploy intelligence" in p or "historian" in p:
        return json.dumps({
            "summary": "Config deployment at 09:30 UTC reduced DB connection pool size by 75%",
            "key_findings": [
                "deploy-2026-03-25-001 at 09:30 UTC by ops-team (CHG-4521)",
                "Changed DB_MAX_POOL_SIZE from 20 to 5 (75% reduction)",
                "Changed DB_CONNECTION_TIMEOUT from 30000ms to 5000ms",
                "This deployment immediately precedes the incident onset",
                "Previous deploy (3 days prior) was a code bug-fix with no issues",
            ],
            "suspect_deployment": "deploy-2026-03-25-001",
            "confidence": 0.95,
            "severity": "CRITICAL",
        })

    return json.dumps({"response": "Analysis complete."})
