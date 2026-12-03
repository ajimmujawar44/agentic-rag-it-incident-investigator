"""Grafana dashboard and alert investigation specialist."""

from __future__ import annotations

import logging
import time

from app.agents.specialist_common import (
    MCPAccessError,
    call_tool,
    connected_server_tools,
    execution_record,
    json_value,
    stable_id,
    utc_now,
)
from app.graph.state import InvestigationState
from app.schemas import AgentObservation, Evidence, EvidenceGap

logger = logging.getLogger(__name__)
AGENT_NAME = "grafana_analysis"
MAX_DASHBOARDS = 3


async def investigate_grafana(state: InvestigationState) -> dict[str, object]:
    """Search relevant dashboards and retrieve dashboard config and alerts."""
    started_at = utc_now()
    started_monotonic = time.perf_counter()
    errors: list[str] = []
    warnings: list[str] = []
    gaps: list[EvidenceGap] = []
    evidence: list[Evidence] = []
    observations: list[AgentObservation] = []
    service = state.get("affected_service")
    if not isinstance(service, str) or not service.strip():
        service = None
    else:
        service = service.strip()
    query = service or state.get("incident_description", "")
    query = query.strip()[:200]

    responses: dict[str, object] = {}
    try:
        async with connected_server_tools("grafana", warnings) as tools:
            for name, arguments in (
                ("search_dashboards", {"query": query}),
                ("list_alert_rules", {}),
                ("get_alert_instances", {}),
            ):
                payload, error = await call_tool(tools, name, arguments)
                if error:
                    errors.append(error)
                    continue
                responses[name] = payload

            dashboards = responses.get("search_dashboards")
            if isinstance(dashboards, list):
                for dashboard in dashboards[:MAX_DASHBOARDS]:
                    if not isinstance(dashboard, dict):
                        continue
                    uid = dashboard.get("uid")
                    title = dashboard.get("title")
                    if not isinstance(uid, str) or not uid:
                        warnings.append(
                            "Grafana dashboard search returned an item without a UID."
                        )
                        continue

                    dashboard_detail: object = dashboard
                    payload, error = await call_tool(
                        tools, "get_dashboard", {"uid": uid}
                    )
                    if error:
                        errors.append(error)
                    else:
                        dashboard_detail = payload
                    normalized = {
                        "search_result": dashboard,
                        "dashboard_detail": dashboard_detail,
                    }
                    evidence.append(
                        Evidence(
                            evidence_id=stable_id("grafana-dashboard", normalized),
                            source_type="grafana",
                            source_name="grafana",
                            description=(
                                (
                                    f"Grafana dashboard configuration was retrieved "
                                    f"for {title or uid!r}."
                                    if not error
                                    else f"Grafana dashboard metadata was found for "
                                    f"{title or uid!r}, but its configuration could "
                                    "not be retrieved."
                                )
                                + " Dashboard existence and panel queries do not "
                                "establish that the panels contain current live data."
                            ),
                            evidence_classification="current",
                            service=(
                                service
                                if service
                                else None
                            ),
                            raw_reference=f"grafana://dashboard/{uid}",
                            metadata={
                                "dashboard": json_value(normalized),
                                "dashboard_uid": uid,
                                "dashboard_title": (
                                    str(title) if title is not None else ""
                                ),
                                "live_panel_data_verified": False,
                            },
                        )
                    )
            elif dashboards is not None:
                errors.append(
                    "Grafana dashboard search returned an unexpected response."
                )

    except MCPAccessError as error:
        logger.warning("Grafana MCP access failed: %s", error)
        errors.append(str(error))
    except Exception as error:
        logger.warning("Grafana investigation failed (%s).", type(error).__name__)
        errors.append(f"Grafana investigation failed ({type(error).__name__}).")

    for tool_name, raw_records in (
        ("list_alert_rules", responses.get("list_alert_rules")),
        ("get_alert_instances", responses.get("get_alert_instances")),
    ):
        if raw_records is None:
            continue
        if not isinstance(raw_records, list):
            errors.append(f"Grafana tool {tool_name!r} returned an unexpected response.")
            continue
        for item in raw_records:
            if not isinstance(item, dict):
                continue
            is_instance = tool_name == "get_alert_instances"
            identifier = (
                item.get("uid")
                or item.get("id")
                or item.get("fingerprint")
                or stable_id(tool_name, item)
            )
            alert_labels = item.get("labels")
            service = None
            severity = None
            if isinstance(alert_labels, dict):
                service_value = (
                    alert_labels.get("service")
                    or alert_labels.get("service_name")
                )
                if service_value is not None:
                    service = str(service_value)
                if alert_labels.get("severity") is not None:
                    severity = str(alert_labels["severity"])
            evidence.append(
                Evidence(
                    evidence_id=stable_id(
                        "grafana-alert-instance" if is_instance else "grafana-alert-rule",
                        item,
                    ),
                    source_type="grafana",
                    source_name="grafana",
                    description=(
                        "Grafana alert instance state: "
                        if is_instance
                        else "Grafana alert rule configuration (not proof of a firing alert): "
                    )
                    + str(json_value(item)),
                    evidence_classification="current",
                    service=service,
                    severity=severity,
                    raw_reference=(
                        f"grafana://alert-instance/{identifier}"
                        if is_instance
                        else f"grafana://alert-rule/{identifier}"
                    ),
                    metadata={
                        "alert_type": "instance" if is_instance else "rule",
                        "alert": json_value(item),
                    },
                )
            )
        if tool_name == "get_alert_instances" and not raw_records:
            warnings.append(
                "Grafana returned no alert instances; this alone does not establish "
                "that the service is healthy."
            )

    if not evidence:
        gaps.append(
            EvidenceGap(
                gap_id=stable_id(AGENT_NAME, "no-grafana-evidence"),
                description=(
                    "No relevant Grafana dashboard configuration or alert "
                    "records were available."
                ),
                impact="Grafana cannot corroborate current behavior from this result.",
                suggested_sources=["Grafana dashboard and alert configuration"],
            )
        )
    if not responses.get("search_dashboards") and not errors:
        warnings.append("Grafana dashboard search returned no matching dashboards.")

    if evidence:
        summary = (
            f"Grafana returned {len(evidence)} dashboard or alert evidence record(s). "
            "Dashboard configuration is not treated as live panel telemetry."
        )
    else:
        summary = "Grafana returned no usable dashboard or alert evidence."
    observations.append(
        AgentObservation(
            observation_id=stable_id(AGENT_NAME, summary),
            agent_name=AGENT_NAME,
            observation=summary,
            evidence_classification="current",
            evidence_ids=[item.evidence_id for item in evidence],
        )
    )

    status = (
        "failed"
        if errors and not evidence
        else "partial_success"
        if evidence and (errors or warnings)
        else "success"
        if evidence
        else "no_evidence"
    )
    return {
        "grafana_evidence": evidence,
        "observations": observations,
        "evidence_gaps": gaps,
        "errors": errors,
        "warnings": warnings,
        "execution_metadata": execution_record(
            AGENT_NAME,
            started_at,
            started_monotonic,
            status,
            len(evidence),
            errors,
            warnings,
        ),
    }
