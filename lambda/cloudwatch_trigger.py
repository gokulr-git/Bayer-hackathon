"""
AWS Lambda: CloudWatch Logs → Bedrock (parse) → POST /incident

The Lambda receives raw log events, asks Bedrock to extract a structured
alert payload from the logs, and calls the Incident Commander API.
No hardcoded parsing — the LLM understands any log format.

Environment variables:
  INCIDENT_API_URL  - e.g. http://<ECS_PUBLIC_IP>:8000
  BEDROCK_REGION    - Bedrock region (default: us-east-1)
  BEDROCK_MODEL_ID  - model (default: amazon.nova-lite-v1:0)
"""

import base64
import gzip
import json
import os
import urllib.request
import urllib.error
import boto3

INCIDENT_API_URL = os.environ.get("INCIDENT_API_URL", "http://localhost:8000")
BEDROCK_REGION = os.environ.get("BEDROCK_REGION", "us-east-1")
BEDROCK_MODEL_ID = os.environ.get("BEDROCK_MODEL_ID", "amazon.nova-lite-v1:0")

bedrock = boto3.client("bedrock-runtime", region_name=BEDROCK_REGION)


def lambda_handler(event, context):
    encoded = event["awslogs"]["data"]
    decoded = gzip.decompress(base64.b64decode(encoded))
    log_data = json.loads(decoded)

    log_group = log_data.get("logGroup", "unknown")
    log_stream = log_data.get("logStream", "unknown")
    log_events = log_data.get("logEvents", [])

    print(f"Received {len(log_events)} log events from {log_group}/{log_stream}")

    raw_logs = "\n".join(le.get("message", "") for le in log_events)
    if not raw_logs.strip():
        print("No log content to process")
        return {"statusCode": 200, "body": "No log content"}

    # Ask Bedrock to extract a structured alert from the raw logs
    alert_payload = _extract_alert_with_llm(raw_logs, log_group)

    if not alert_payload:
        print("Bedrock did not identify an actionable alert")
        return {"statusCode": 200, "body": "No actionable alert"}

    print(f"Extracted alert: {json.dumps(alert_payload)}")

    # Call the Incident Commander API
    try:
        url = f"{INCIDENT_API_URL}/incident"
        req = urllib.request.Request(
            url,
            data=json.dumps(alert_payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            result = json.loads(resp.read())
            print(f"Investigation triggered: {result}")
            return {"statusCode": 200, "body": json.dumps(result)}
    except urllib.error.URLError as e:
        print(f"Failed to call Incident Commander API: {e}")
        return {"statusCode": 500, "body": json.dumps({"error": str(e)})}


def _extract_alert_with_llm(raw_logs: str, log_group: str) -> dict | None:
    """Use Bedrock to parse raw logs into a structured alert payload."""

    prompt = f"""You are an intelligent alert parser. Analyze these raw CloudWatch log events
and extract a structured incident alert.

LOG GROUP: {log_group}

RAW LOG EVENTS:
{raw_logs[:3000]}

Extract the following fields from the logs:
- service: the service name (derive from log group or log content)
- metric: the primary metric that is problematic (e.g. "p99_latency_ms", "error_rate", "cpu_percent", "memory_percent", "connection_pool")
- value: the current value of that metric (as a number)
- threshold: the normal/expected threshold (as a number)
- timestamp: when the issue occurred (ISO 8601 format)
- description: a one-sentence summary of what the logs show

If these logs do NOT indicate a real incident (e.g. just info logs), respond with exactly: {{"skip": true}}

Otherwise respond with ONLY a JSON object containing the 6 fields above. No markdown, no explanation."""

    try:
        response = bedrock.converse(
            modelId=BEDROCK_MODEL_ID,
            messages=[{"role": "user", "content": [{"text": prompt}]}],
            inferenceConfig={"maxTokens": 512, "temperature": 0.1},
        )
        text = response["output"]["message"]["content"][0]["text"].strip()

        # Parse JSON from response
        if "```json" in text:
            text = text.split("```json")[1].split("```")[0].strip()
        elif "```" in text:
            text = text.split("```")[1].split("```")[0].strip()

        result = json.loads(text)

        if result.get("skip"):
            return None

        # Ensure all required fields exist and have correct types
        return {
            "service": str(result.get("service", "unknown-service")),
            "metric": str(result.get("metric", "error_count")),
            "value": float(result.get("value", 0)),
            "threshold": float(result.get("threshold", 0)),
            "timestamp": str(result.get("timestamp", "unknown")),
            "description": str(result.get("description", "Alert detected from CloudWatch logs")),
        }
    except Exception as e:
        print(f"Bedrock extraction failed: {e}")
        # Fallback: construct a basic alert from what we have
        return _fallback_extract(raw_logs, log_group)


def _fallback_extract(raw_logs: str, log_group: str) -> dict | None:
    """Simple keyword-based fallback if Bedrock fails."""
    lower = raw_logs.lower()
    has_error = any(kw in lower for kw in ["error", "critical", "fatal", "timeout", "exception"])

    if not has_error:
        return None

    parts = log_group.strip("/").split("/")
    service = parts[-1] if parts else "unknown-service"

    return {
        "service": service,
        "metric": "error_count",
        "value": lower.count("error") + lower.count("critical") + lower.count("fatal"),
        "threshold": 1,
        "timestamp": "auto-detected",
        "description": f"Errors detected in {log_group} logs",
    }
