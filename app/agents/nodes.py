"""
Node functions for the LangGraph reasoning loop.

Flow: DETECT → PLAN → INVESTIGATE (logs, metrics, deploy) → CORRELATE → DECIDE → ACT → REPORT

Every step emits structured JSON logs with:
  - incident_id, agent, phase, event
  - input (what the agent received)
  - output (what the agent produced)
  - duration_ms (how long the step took)
  - metadata (extra context)
"""

import json
import time
from datetime import datetime, timezone

from app.llm import invoke_llm
from app.tools.data_loader import load_logs, load_metrics, load_deployments
from app.logger import agent_log, agent_step


def _trace(phase: str, agent: str, reasoning: str, output: str) -> dict:
    return {
        "phase": phase,
        "agent": agent,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "reasoning": reasoning,
        "output": output,
    }


def _parse_json(text: str) -> dict:
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        for fence in ("```json", "```"):
            if fence in text:
                text = text.split(fence, 1)[1].split("```", 1)[0]
                try:
                    return json.loads(text.strip())
                except json.JSONDecodeError:
                    pass
        return {"raw": text}


def _llm_call(incident_id, agent, phase, prompt, system, input_summary):
    """Wrapper around invoke_llm that logs the LLM call details."""
    agent_log(incident_id, agent, phase, "LLM_CALL_START",
              input_data=input_summary,
              metadata={"system_prompt_preview": system[:100]})

    start = time.perf_counter()
    response = invoke_llm(prompt, system=system)
    elapsed = (time.perf_counter() - start) * 1000

    agent_log(incident_id, agent, phase, "LLM_CALL_COMPLETE",
              output_data=response[:300] if len(response) > 300 else response,
              duration_ms=elapsed,
              metadata={"response_length": len(response)})
    return response


# ── DETECT ────────────────────────────────────────────────────────────────────

def detect_phase(state: dict) -> dict:
    iid = state["incident_id"]
    alert = state["alert"]

    with agent_step(iid, "commander", "detect"):
        agent_log(iid, "commander", "detect", "RECEIVED_ALERT",
                  input_data={
                      "service": alert.get("service"),
                      "metric": alert.get("metric"),
                      "value": alert.get("value"),
                      "threshold": alert.get("threshold"),
                      "timestamp": alert.get("timestamp"),
                      "description": alert.get("description"),
                  })

        prompt = (
            "You are the Commander Agent in an autonomous incident response system.\n"
            "An alert has been triggered:\n"
            f"- Service: {alert.get('service')}\n"
            f"- Metric: {alert.get('metric')}\n"
            f"- Value: {alert.get('value')}\n"
            f"- Threshold: {alert.get('threshold')}\n"
            f"- Timestamp: {alert.get('timestamp')}\n"
            f"- Description: {alert.get('description', 'N/A')}\n\n"
            "Assess severity (LOW/MEDIUM/HIGH/CRITICAL), identify the affected service, "
            "provide an initial assessment, and list which specialist agents should investigate "
            "(logs, metrics, deploy).\n"
            "Respond in JSON with keys: severity, affected_service, initial_assessment, recommended_agents"
        )
        response = _llm_call(iid, "commander", "detect", prompt,
                             "You are an expert SRE specializing in incident detection and triage.",
                             f"Alert: {alert.get('service')} / {alert.get('metric')}={alert.get('value')}")
        analysis = _parse_json(response)

        agent_log(iid, "commander", "detect", "ASSESSMENT_COMPLETE",
                  output_data={
                      "severity": analysis.get("severity"),
                      "affected_service": analysis.get("affected_service"),
                      "initial_assessment": analysis.get("initial_assessment", "")[:200],
                      "recommended_agents": analysis.get("recommended_agents"),
                  })

    return {
        "phase": "detect",
        "trace": [_trace(
            "detect", "commander",
            f"Evaluated alert: {alert.get('service')} {alert.get('metric')}={alert.get('value')}",
            f"Severity: {analysis.get('severity')}. {analysis.get('initial_assessment', '')}",
        )],
    }


# ── PLAN ──────────────────────────────────────────────────────────────────────

def plan_phase(state: dict) -> dict:
    iid = state["incident_id"]
    alert = state["alert"]

    with agent_step(iid, "commander", "plan"):
        agent_log(iid, "commander", "plan", "CREATING_INVESTIGATION_PLAN",
                  input_data={
                      "service": alert.get("service"),
                      "metric": f"{alert.get('metric')}={alert.get('value')} (threshold {alert.get('threshold')})",
                  })

        prompt = (
            "You are the Commander Agent. Create an investigation plan for this incident:\n"
            f"- Service: {alert.get('service')}\n"
            f"- Metric: {alert.get('metric')} = {alert.get('value')} (threshold {alert.get('threshold')})\n"
            f"- Timestamp: {alert.get('timestamp')}\n\n"
            "Specify what each agent should investigate:\n"
            "1. Logs Agent — what errors/patterns to search for\n"
            "2. Metrics Agent — what counters/trends to analyze\n"
            "3. Deploy Agent — what deployment history to review\n\n"
            "Also specify the investigation time_window.\n"
            "Respond in JSON with keys: plan (list), priority, time_window"
        )
        response = _llm_call(iid, "commander", "plan", prompt,
                             "You are an expert incident commander creating investigation plans.",
                             f"Planning investigation for {alert.get('service')}")
        plan = _parse_json(response)

        steps = plan.get("plan", [])
        agent_log(iid, "commander", "plan", "PLAN_CREATED",
                  output_data={
                      "step_count": len(steps),
                      "priority": plan.get("priority"),
                      "time_window": plan.get("time_window"),
                      "steps": steps,
                  },
                  metadata={"dispatching_agents": ["logs_agent", "metrics_agent", "deploy_agent"]})

    return {
        "phase": "plan",
        "investigation_plan": steps,
        "trace": [_trace("plan", "commander",
                         "Created investigation plan dispatching Logs, Metrics, and Deploy agents",
                         json.dumps(steps))],
    }


# ── INVESTIGATE: LOGS ─────────────────────────────────────────────────────────

def investigate_logs(state: dict) -> dict:
    iid = state["incident_id"]
    alert = state["alert"]

    with agent_step(iid, "logs_agent", "investigate"):
        agent_log(iid, "logs_agent", "investigate", "LOADING_DATA",
                  metadata={"data_source": "logs.json"})
        logs_data = load_logs()
        log_count = len(logs_data.get("logs", []))

        agent_log(iid, "logs_agent", "investigate", "DATA_LOADED",
                  input_data={
                      "log_entries": log_count,
                      "service": logs_data.get("service"),
                      "time_window": logs_data.get("time_window"),
                  })

        prompt = (
            "You are the Logs Agent — a forensic expert analyzing application logs.\n\n"
            f"INCIDENT: {alert.get('service')} latency spike at {alert.get('timestamp')}\n\n"
            "APPLICATION LOGS:\n"
            f"{json.dumps(logs_data, indent=2)}\n\n"
            "Analyze these logs and report:\n"
            "1. Error patterns and their frequency\n"
            "2. When errors first appeared\n"
            "3. Key error messages and codes\n"
            "4. Any correlation with the latency spike\n\n"
            "Respond in JSON with keys: summary, error_pattern, key_findings (list), "
            "error_count, first_error_timestamp, severity"
        )
        response = _llm_call(iid, "logs_agent", "investigate", prompt,
                             "You are an expert log analyst specializing in distributed systems.",
                             f"Analyzing {log_count} log entries for {alert.get('service')}")
        analysis = _parse_json(response)

        agent_log(iid, "logs_agent", "investigate", "ANALYSIS_COMPLETE",
                  output_data={
                      "summary": analysis.get("summary"),
                      "error_pattern": analysis.get("error_pattern"),
                      "error_count": analysis.get("error_count"),
                      "first_error": analysis.get("first_error_timestamp"),
                      "severity": analysis.get("severity"),
                      "key_findings": analysis.get("key_findings", []),
                  })

    return {
        "phase": "investigate",
        "findings": [{
            "agent": "logs",
            "summary": analysis.get("summary", ""),
            "details": analysis,
            "severity": analysis.get("severity", "UNKNOWN"),
        }],
        "trace": [_trace("investigate", "logs_agent",
                         f"Analyzed {log_count} log entries for error patterns",
                         analysis.get("summary", ""))],
    }


# ── INVESTIGATE: METRICS ──────────────────────────────────────────────────────

def investigate_metrics(state: dict) -> dict:
    iid = state["incident_id"]
    alert = state["alert"]

    with agent_step(iid, "metrics_agent", "investigate"):
        agent_log(iid, "metrics_agent", "investigate", "LOADING_DATA",
                  metadata={"data_source": "metrics.json"})
        metrics_data = load_metrics()
        metric_count = len(metrics_data.get("metrics", []))

        agent_log(iid, "metrics_agent", "investigate", "DATA_LOADED",
                  input_data={
                      "data_points": metric_count,
                      "service": metrics_data.get("service"),
                      "interval": metrics_data.get("interval"),
                  })

        prompt = (
            "You are the Metrics Agent — a telemetry analyst monitoring performance counters.\n\n"
            f"INCIDENT: {alert.get('service')} latency spike at {alert.get('timestamp')}\n\n"
            "PERFORMANCE METRICS:\n"
            f"{json.dumps(metrics_data, indent=2)}\n\n"
            "Analyze these metrics and report:\n"
            "1. When the anomaly started\n"
            "2. Which metrics are abnormal (latency, error rate, connections, CPU, memory)\n"
            "3. The trajectory and severity of each anomaly\n"
            "4. Whether this is a resource issue or an application-level issue\n\n"
            "Respond in JSON with keys: summary, key_findings (list), anomaly_start, severity"
        )
        response = _llm_call(iid, "metrics_agent", "investigate", prompt,
                             "You are an expert in performance monitoring and anomaly detection.",
                             f"Analyzing {metric_count} metric data points for {alert.get('service')}")
        analysis = _parse_json(response)

        agent_log(iid, "metrics_agent", "investigate", "ANALYSIS_COMPLETE",
                  output_data={
                      "summary": analysis.get("summary"),
                      "anomaly_start": analysis.get("anomaly_start"),
                      "severity": analysis.get("severity"),
                      "key_findings": analysis.get("key_findings", []),
                  })

    return {
        "phase": "investigate",
        "findings": [{
            "agent": "metrics",
            "summary": analysis.get("summary", ""),
            "details": analysis,
            "severity": analysis.get("severity", "UNKNOWN"),
        }],
        "trace": [_trace("investigate", "metrics_agent",
                         f"Analyzed {metric_count} metric data points for anomalies",
                         analysis.get("summary", ""))],
    }


# ── INVESTIGATE: DEPLOY ───────────────────────────────────────────────────────

def investigate_deploy(state: dict) -> dict:
    iid = state["incident_id"]
    alert = state["alert"]

    with agent_step(iid, "deploy_agent", "investigate"):
        agent_log(iid, "deploy_agent", "investigate", "LOADING_DATA",
                  metadata={"data_source": "deploy.json"})
        deploy_data = load_deployments()
        deploy_count = len(deploy_data.get("deployments", []))

        agent_log(iid, "deploy_agent", "investigate", "DATA_LOADED",
                  input_data={
                      "deployments_reviewed": deploy_count,
                      "service": deploy_data.get("service"),
                  })

        prompt = (
            "You are the Deploy Intelligence Agent — a historian mapping incidents to deployments.\n\n"
            f"INCIDENT: {alert.get('service')} latency spike at {alert.get('timestamp')}\n\n"
            "DEPLOYMENT HISTORY:\n"
            f"{json.dumps(deploy_data, indent=2)}\n\n"
            "Analyze the deployment history and report:\n"
            "1. Any recent deployments close to the incident timestamp\n"
            "2. What was changed in each deployment\n"
            "3. Whether any config/code change could have caused the incident\n"
            "4. Confidence level that a specific deployment is the root cause\n\n"
            "Respond in JSON with keys: summary, key_findings (list), "
            "suspect_deployment, confidence, severity"
        )
        response = _llm_call(iid, "deploy_agent", "investigate", prompt,
                             "You are an expert in CI/CD pipelines and deployment risk analysis.",
                             f"Reviewing {deploy_count} deployments for {alert.get('service')}")
        analysis = _parse_json(response)

        agent_log(iid, "deploy_agent", "investigate", "ANALYSIS_COMPLETE",
                  output_data={
                      "summary": analysis.get("summary"),
                      "suspect_deployment": analysis.get("suspect_deployment"),
                      "confidence": analysis.get("confidence"),
                      "severity": analysis.get("severity"),
                      "key_findings": analysis.get("key_findings", []),
                  })

    return {
        "phase": "investigate",
        "findings": [{
            "agent": "deploy",
            "summary": analysis.get("summary", ""),
            "details": analysis,
            "severity": analysis.get("severity", "UNKNOWN"),
        }],
        "trace": [_trace("investigate", "deploy_agent",
                         f"Reviewed {deploy_count} deployments for correlation",
                         analysis.get("summary", ""))],
    }


# ── CORRELATE ─────────────────────────────────────────────────────────────────

def correlate_phase(state: dict) -> dict:
    iid = state["incident_id"]
    findings = state["findings"]

    with agent_step(iid, "commander", "correlate"):
        agent_log(iid, "commander", "correlate", "CORRELATING_FINDINGS",
                  input_data={
                      "agent_count": len(findings),
                      "agents": [f["agent"] for f in findings],
                      "severities": [f["severity"] for f in findings],
                      "summaries": {f["agent"]: f["summary"][:100] for f in findings},
                  })

        findings_summary = json.dumps(findings, indent=2)
        prompt = (
            "You are the Commander Agent correlating findings from three specialist agents.\n\n"
            "FINDINGS FROM ALL AGENTS:\n"
            f"{findings_summary}\n\n"
            "Cross-reference these findings to:\n"
            "1. Identify the root cause\n"
            "2. Build a correlation chain showing how the root cause led to the symptoms\n"
            "3. Identify any contributing factors\n"
            "4. Assign a confidence level (0.0 - 1.0)\n\n"
            "Respond in JSON with keys: root_cause, correlation_chain (list), confidence, "
            "contributing_factors (list)"
        )
        response = _llm_call(iid, "commander", "correlate", prompt,
                             "You are an expert at root cause analysis for distributed systems.",
                             f"Correlating {len(findings)} agent findings")
        correlation = _parse_json(response)

        root_cause = correlation.get("root_cause", "Unable to determine root cause")
        agent_log(iid, "commander", "correlate", "ROOT_CAUSE_IDENTIFIED",
                  output_data={
                      "root_cause": root_cause,
                      "confidence": correlation.get("confidence"),
                      "correlation_chain": correlation.get("correlation_chain", []),
                      "contributing_factors": correlation.get("contributing_factors", []),
                  })

    return {
        "phase": "correlate",
        "correlations": correlation.get("correlation_chain", []),
        "root_cause": root_cause,
        "trace": [_trace("correlate", "commander",
                         "Cross-referenced logs, metrics, and deployment findings",
                         root_cause)],
    }


# ── DECIDE ────────────────────────────────────────────────────────────────────

def decide_phase(state: dict) -> dict:
    iid = state["incident_id"]

    with agent_step(iid, "commander", "decide"):
        agent_log(iid, "commander", "decide", "EVALUATING_OPTIONS",
                  input_data={
                      "root_cause": state["root_cause"][:200],
                      "correlation_count": len(state["correlations"]),
                  })

        prompt = (
            "You are the Commander Agent making a decision on incident remediation.\n\n"
            f"ROOT CAUSE: {state['root_cause']}\n\n"
            f"CORRELATIONS:\n{json.dumps(state['correlations'], indent=2)}\n\n"
            "Based on this analysis, decide:\n"
            "1. What immediate action to take (ROLLBACK, SCALE, RESTART, ESCALATE, MONITOR)\n"
            "2. Specific steps for the action\n"
            "3. Urgency level\n"
            "4. Estimated recovery time\n\n"
            "Respond in JSON with keys: decision, actions (list), urgency, "
            "estimated_recovery, risk_of_inaction"
        )
        response = _llm_call(iid, "commander", "decide", prompt,
                             "You are an expert incident commander making critical decisions.",
                             f"Deciding remediation for: {state['root_cause'][:80]}")
        decision = _parse_json(response)

        agent_log(iid, "commander", "decide", "DECISION_MADE",
                  output_data={
                      "decision": decision.get("decision"),
                      "urgency": decision.get("urgency"),
                      "action_count": len(decision.get("actions", [])),
                      "actions": decision.get("actions", []),
                      "estimated_recovery": decision.get("estimated_recovery"),
                      "risk_of_inaction": decision.get("risk_of_inaction"),
                  })

    return {
        "phase": "decide",
        "decision": decision,
        "trace": [_trace("decide", "commander",
                         f"Evaluated remediation options for: {state['root_cause'][:80]}",
                         f"Decision: {decision.get('decision')} — {decision.get('urgency', '')}")],
    }


# ── ACT ───────────────────────────────────────────────────────────────────────

def act_phase(state: dict) -> dict:
    iid = state["incident_id"]
    decision = state["decision"]
    actions = decision.get("actions", [])

    with agent_step(iid, "commander", "act"):
        agent_log(iid, "commander", "act", "RECORDING_ACTIONS",
                  input_data={
                      "decision": decision.get("decision"),
                      "action_count": len(actions),
                  })

        action_records = [
            {"action": a, "status": "recommended", "timestamp": datetime.now(timezone.utc).isoformat()}
            for a in actions
        ]

        for i, rec in enumerate(action_records, 1):
            agent_log(iid, "commander", "act", f"ACTION_{i}_RECORDED",
                      output_data={"action": rec["action"], "status": rec["status"]})

    return {
        "phase": "act",
        "actions_taken": action_records,
        "trace": [_trace("act", "commander",
                         f"Recording {len(action_records)} recommended actions",
                         f"Primary action: {actions[0] if actions else 'none'}")],
    }


# ── REPORT ────────────────────────────────────────────────────────────────────

def report_phase(state: dict) -> dict:
    iid = state["incident_id"]

    with agent_step(iid, "commander", "report"):
        findings_text = "\n".join(
            f"- **{f['agent'].upper()}**: {f['summary']}" for f in state["findings"]
        )
        actions_text = "\n".join(
            f"- {a['action']}" for a in state["actions_taken"]
        )
        correlations_text = "\n".join(
            f"- {c}" if isinstance(c, str) else f"- {json.dumps(c)}"
            for c in state["correlations"]
        )

        agent_log(iid, "commander", "report", "GENERATING_RCA_REPORT",
                  input_data={
                      "findings_count": len(state["findings"]),
                      "actions_count": len(state["actions_taken"]),
                      "root_cause_preview": state["root_cause"][:150],
                  })

        prompt = (
            "You are generating a professional Root Cause Analysis (RCA) report.\n\n"
            f"INCIDENT ID: {iid}\n"
            f"ALERT: {json.dumps(state['alert'])}\n"
            f"ROOT CAUSE: {state['root_cause']}\n"
            f"FINDINGS:\n{findings_text}\n"
            f"CORRELATION CHAIN:\n{correlations_text}\n"
            f"DECISION: {json.dumps(state['decision'])}\n"
            f"ACTIONS:\n{actions_text}\n\n"
            "Generate a complete RCA report in Markdown format with sections:\n"
            "Executive Summary, Root Cause, Evidence, Timeline, Recommendation, Status.\n"
            "Be concise but thorough."
        )
        rca = _llm_call(iid, "commander", "report", prompt,
                        "You are an expert technical writer producing incident RCA reports.",
                        f"Generating RCA for {iid}")

        agent_log(iid, "commander", "report", "RCA_REPORT_GENERATED",
                  output_data={"report_length_chars": len(rca), "report_preview": rca[:200]})

    return {
        "phase": "report",
        "rca_report": rca,
        "trace": [_trace("report", "commander",
                         "Generated final RCA markdown report from all findings and decisions",
                         f"Report length: {len(rca)} characters")],
    }
