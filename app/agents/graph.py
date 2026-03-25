"""
LangGraph state graph for the Autonomous Incident Commander.

Reasoning loop: DETECT → PLAN → INVESTIGATE → CORRELATE → DECIDE → ACT → REPORT
"""

from langgraph.graph import StateGraph, START, END
from app.agents.state import IncidentState
from app.agents.nodes import (
    detect_phase,
    plan_phase,
    investigate_logs,
    investigate_metrics,
    investigate_deploy,
    correlate_phase,
    decide_phase,
    act_phase,
    report_phase,
)


def build_graph():
    builder = StateGraph(IncidentState)

    builder.add_node("detect", detect_phase)
    builder.add_node("plan", plan_phase)
    builder.add_node("investigate_logs", investigate_logs)
    builder.add_node("investigate_metrics", investigate_metrics)
    builder.add_node("investigate_deploy", investigate_deploy)
    builder.add_node("correlate", correlate_phase)
    builder.add_node("decide", decide_phase)
    builder.add_node("act", act_phase)
    builder.add_node("report", report_phase)

    builder.add_edge(START, "detect")
    builder.add_edge("detect", "plan")
    builder.add_edge("plan", "investigate_logs")
    builder.add_edge("investigate_logs", "investigate_metrics")
    builder.add_edge("investigate_metrics", "investigate_deploy")
    builder.add_edge("investigate_deploy", "correlate")

    builder.add_edge("correlate", "decide")
    builder.add_edge("decide", "act")
    builder.add_edge("act", "report")
    builder.add_edge("report", END)

    return builder.compile()
