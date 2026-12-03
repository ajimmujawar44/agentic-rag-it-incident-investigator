"""Prometheus target, alert, and standard scrape-health investigation."""

from __future__ import annotations

import logging
import re
import time
from datetime import datetime, timezone

from app.agents.specialist_common import (
    MCPAccessError,
    call_tool,
    connected_server_tools,
    execution_record,
    json_value,
    parse_datetime,
    stable_id,
    utc_now,
)
from app.graph.state import InvestigationState
from app.schemas import AgentObservation, Evidence, EvidenceGap

logger = logging.getLogger(__name__)
AGENT_NAME = "prometheus_analysis"
SCRAPE_HEALTH_QUERY = "up"


async def investigate_prometheus(
    state: InvestigationState,
) -> dict[str, object]:
    """Query the canonical Prometheus scrape-health metric and retrieve alerts/targets."""
    started_at = utc_now()
    started_monotonic = time.perf_counter()
    errors: list[str] = []
    warnings: list[str] = []
    gaps: list[EvidenceGap] = []
    evidence: list[Evidence] = []
    observations: list[AgentObservation] = []
    target_result: dict[str, object] | None = None
    raw_service = state.get("affected_service")
    service = raw_service.strip() if isinstance(raw_service, str) else None
    service = service or None
    query = SCRAPE_HEALTH_QUERY
    query_tool = "query_prometheus"
    responses: dict[str, object] = {}

    try:
        async with connected_server_tools("prometheus", warnings) as tools:
            targets_payload, targets_error = await call_tool(
                tools, "get_prometheus_targets", {}
            )
            if targets_error:
                errors.append(targets_error)
            elif isinstance(targets_payload, dict):
                target_result = targets_payload
                responses["get_prometheus_targets"] = targets_payload
            else:
                errors.append(
                    "Prometheus target tool returned an unexpected response."
                )

            if service:
                matching_label = _service_label(target_result, service)
                if matching_label:
                    query = (
                        f'up{{{matching_label}="{_promql_string(str(service))}"}}'
                    )
                else:
                    warnings.append(
                        "Prometheus target metadata did not expose a label matching "
                        f"service {service!r}; the global scrape-health query was used."
                    )

            query_args: dict[str, object]
            start_time = state.get("start_time")
            end_time = state.get("end_time")
            if start_time is not None and end_time is not None:
                query_args = {
                    "query": query,
                    "start": start_time.isoformat(),
                    "end": end_time.isoformat(),
                    "step": "60s",
                }
                query_tool = "query_prometheus_range"
            else:
                query_tool = "query_prometheus"
                query_args = {"query": query}
                if end_time is not None:
                    query_args["time"] = end_time.isoformat()

            for name, arguments in (
                ("get_prometheus_alerts", {}),
                (query_tool, query_args),
            ):
                payload, error = await call_tool(tools, name, arguments)
                if error:
                    errors.append(error)
                    continue
                if isinstance(payload, dict):
                    responses[name] = payload
                else:
                    errors.append(
                        f"Prometheus tool {name!r} returned an unexpected response."
                    )
    except MCPAccessError as error:
        logger.warning("Prometheus MCP access failed: %s", error)
        errors.append(str(error))
    except Exception as error:
        logger.warning(
            "Prometheus investigation failed (%s).", type(error).__name__
        )
        errors.append(
            f"Prometheus investigation failed ({type(error).__name__})."
        )

    query_result = responses.get(query_tool)
    if isinstance(query_result, dict):
        data = query_result.get("data")
        series = data.get("result") if isinstance(data, dict) else None
        if isinstance(series, list):
            if not series:
                gaps.append(
                    EvidenceGap(
                        gap_id=stable_id(AGENT_NAME, "empty-up-series"),
                        description=(
                            "Prometheus successfully returned no series for the "
                            "'up' scrape-health query; this does not establish "
                            "that errors or incidents are absent."
                        ),
                        impact="No scrape-health series were available to assess.",
                        suggested_sources=["Prometheus target labels and scrape configuration"],
                    )
                )
            for item in series:
                if not isinstance(item, dict):
                    warnings.append(
                        "Prometheus returned a non-object series; it was skipped."
                    )
                    continue
                labels = item.get("metric")
                value = item.get("value") or item.get("values")
                payload = {"query": query, **item}
                label_map = labels if isinstance(labels, dict) else {}
                timestamp = (
                    value[0]
                    if isinstance(value, list) and value
                    else None
                )
                observed_at = _prometheus_timestamp(timestamp)
                evidence.append(
                    Evidence(
                        evidence_id=stable_id("prometheus", payload),
                        source_type="prometheus",
                        source_name="prometheus",
                        description=(
                            "Prometheus 'up' scrape-health series: "
                            f"{json_value(item)}"
                        ),
                        evidence_classification="current",
                        observed_at=observed_at,
                        service=_target_service({"labels": label_map}),
                        raw_reference=query,
                        metadata={
                            "query": query,
                            "result": json_value(item),
                        },
                    )
                )
        else:
            errors.append(
                "Prometheus query response did not contain a result series list."
            )

    alerts_result = responses.get("get_prometheus_alerts")
    if isinstance(alerts_result, dict):
        data = alerts_result.get("data")
        alerts = data.get("alerts") if isinstance(data, dict) else None
        if isinstance(alerts, list):
            for alert in alerts:
                if not isinstance(alert, dict):
                    continue
                evidence.append(
                    Evidence(
                        evidence_id=stable_id("prometheus-alert", alert),
                        source_type="prometheus",
                        source_name="prometheus",
                        description=f"Prometheus alert: {json_value(alert)}",
                        evidence_classification="current",
                        service=_alert_service(alert),
                        severity=_alert_severity(alert),
                        raw_reference="prometheus://api/v1/alerts",
                        metadata={"alert": json_value(alert)},
                    )
                )
            if not alerts:
                warnings.append(
                    "Prometheus returned no active alerts; this alone does not "
                    "establish that the service is healthy."
                )
        else:
            errors.append("Prometheus alert response did not contain an alerts list.")

    targets_result = responses.get("get_prometheus_targets")
    if isinstance(targets_result, dict):
        data = targets_result.get("data")
        if isinstance(data, dict):
            targets = data.get("activeTargets")
            dropped = data.get("droppedTargets")
            for collection_name, collection in (
                ("activeTargets", targets),
                ("droppedTargets", dropped),
            ):
                if isinstance(collection, list):
                    for target in collection:
                        if not isinstance(target, dict):
                            continue
                        evidence.append(
                            Evidence(
                                evidence_id=stable_id(
                                    f"prometheus-{collection_name}", target
                                ),
                                source_type="prometheus",
                                source_name="prometheus",
                                description=(
                                    f"Prometheus {collection_name} target: "
                                    f"{json_value(target)}"
                                ),
                                evidence_classification="current",
                                observed_at=parse_datetime(
                                    target.get("lastScrape")
                                ),
                                service=_target_service(target),
                                severity=(
                                    "error"
                                    if collection_name == "activeTargets"
                                    and target.get("health") == "down"
                                    else None
                                ),
                                raw_reference=(
                                    f"prometheus://api/v1/targets#{collection_name}"
                                ),
                                metadata={
                                    "collection": collection_name,
                                    "target": json_value(target),
                                },
                            )
                        )
        else:
            errors.append(
                "Prometheus target response did not contain target data."
            )

    if evidence:
        summary = (
            f"Prometheus returned {len(evidence)} current scrape-health, "
            "target, or alert evidence record(s)."
        )
    else:
        summary = (
            "Prometheus returned no usable current evidence; empty results are "
            "not interpreted as zero errors or proof of service health."
        )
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
        "prometheus_evidence": evidence,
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


def _service_label(
    targets_response: dict[str, object] | None, service: str
) -> str | None:
    data = targets_response.get("data") if targets_response else None
    targets = data.get("activeTargets") if isinstance(data, dict) else None
    if not isinstance(targets, list):
        return None
    for target in targets:
        labels = target.get("labels") if isinstance(target, dict) else None
        if not isinstance(labels, dict):
            continue
        for preferred in ("service", "service_name"):
            if labels.get(preferred) is not None and str(labels[preferred]) == service:
                return preferred
        for label, value in labels.items():
            if (
                isinstance(label, str)
                and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", label)
                and str(value) == service
            ):
                return label
    return None


def _promql_string(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def _prometheus_timestamp(value: object) -> datetime | None:
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(float(value), tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    if isinstance(value, str):
        try:
            return datetime.fromtimestamp(float(value), tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return parse_datetime(value)
    return None


def _alert_service(alert: dict[str, object]) -> str | None:
    labels = alert.get("labels")
    if isinstance(labels, dict):
        value = labels.get("service") or labels.get("service_name")
        if value is not None:
            return str(value)
    return None


def _alert_severity(alert: dict[str, object]) -> str | None:
    labels = alert.get("labels")
    if isinstance(labels, dict) and labels.get("severity") is not None:
        return str(labels["severity"])
    return None


def _target_service(target: dict[str, object]) -> str | None:
    labels = target.get("labels")
    if isinstance(labels, dict):
        value = labels.get("service") or labels.get("service_name")
        if value is not None:
            return str(value)
    return None
