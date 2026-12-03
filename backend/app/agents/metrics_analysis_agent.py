"""Service metrics investigation specialist using the existing Metrics MCP server."""

from __future__ import annotations

import logging
import time

from app.agents.specialist_common import (
    MCPAccessError,
    call_tool,
    connected_server_tools,
    execution_record,
    json_object,
    json_value,
    parse_datetime,
    stable_id,
    utc_now,
)
from app.graph.state import InvestigationState
from app.schemas import AgentObservation, Evidence, EvidenceGap

logger = logging.getLogger(__name__)
AGENT_NAME = "metrics_analysis"
METRIC_LIMIT = 10
METRIC_FIELDS = (
    "cpu_usage_percent",
    "memory_usage_percent",
    "avg_latency_ms",
    "request_count",
    "error_count",
    "db_connections",
)
_EVALUATION_FIELDS = {"scenario_label", "is_anomaly"}


async def investigate_metrics(state: InvestigationState) -> dict[str, object]:
    """Collect actual service metric records and distinguish missing from zero."""
    started_at = utc_now()
    started_monotonic = time.perf_counter()
    errors: list[str] = []
    warnings: list[str] = []
    evidence: list[Evidence] = []
    gaps: list[EvidenceGap] = []
    observations: list[AgentObservation] = []
    raw_service = state.get("affected_service")
    service = raw_service.strip() if isinstance(raw_service, str) else None
    service = service or None

    calls: list[tuple[str, dict[str, object]]] = [
        ("get_latest_metrics", {"limit": METRIC_LIMIT}),
        ("get_cpu_usage", {"limit": METRIC_LIMIT}),
        ("get_memory_usage", {"limit": METRIC_LIMIT}),
        ("get_latency_metrics", {"limit": METRIC_LIMIT}),
        ("get_error_metrics", {"limit": METRIC_LIMIT}),
        ("get_database_connections", {"limit": METRIC_LIMIT}),
    ]
    if service:
        for name, arguments in calls[1:]:
            arguments["service_name"] = service
        calls.extend(
            [
                (
                    "get_metrics_by_service",
                    {"service_name": service, "limit": METRIC_LIMIT},
                ),
                ("get_service_summary", {"service_name": service}),
            ]
        )

    records_by_tool: dict[str, list[dict[str, object]]] = {}
    try:
        async with connected_server_tools("metrics", warnings) as tools:
            for name, arguments in calls:
                payload, error = await call_tool(tools, name, arguments)
                if error:
                    errors.append(error)
                    continue
                if isinstance(payload, list):
                    records = [
                        item for item in payload if isinstance(item, dict)
                    ]
                    if name == "get_latest_metrics" and service:
                        unmatched = [
                            item
                            for item in records
                            if item.get("service_name") != service
                        ]
                        if unmatched:
                            warnings.append(
                                "Global latest metrics for other or unidentified "
                                "services were excluded from this investigation."
                            )
                        records = [
                            item
                            for item in records
                            if item.get("service_name") == service
                        ]
                    records_by_tool[name] = records
                elif isinstance(payload, dict):
                    records_by_tool[name] = [payload]
                else:
                    records_by_tool[name] = []
    except MCPAccessError as error:
        logger.warning("Metrics MCP access failed: %s", error)
        errors.append(str(error))
    except Exception as error:
        logger.warning("Metrics MCP investigation failed (%s).", type(error).__name__)
        errors.append(f"Metrics MCP investigation failed ({type(error).__name__}).")

    for tool_name, records in records_by_tool.items():
        if not records:
            field = {
                "get_cpu_usage": "cpu_usage_percent",
                "get_memory_usage": "memory_usage_percent",
                "get_latency_metrics": "avg_latency_ms",
                "get_error_metrics": "request_count and error_count",
                "get_database_connections": "db_connections",
            }.get(tool_name)
            if field:
                gaps.append(
                    EvidenceGap(
                        gap_id=stable_id(AGENT_NAME, f"{tool_name}:empty"),
                        description=(
                            f"Metrics MCP returned no records for {field}; "
                            "this is missing data, not a zero-valued metric."
                        ),
                        impact="The metric cannot be assessed from this source.",
                        suggested_sources=[tool_name],
                    )
                )
            continue

        for record in records:
            if (
                tool_name == "get_service_summary"
                and record.get("record_count") == 0
            ):
                continue
            clean_record = {
                key: value
                for key, value in record.items()
                if key not in _EVALUATION_FIELDS
            }
            expected_fields = {
                "get_latest_metrics": METRIC_FIELDS,
                "get_metrics_by_service": METRIC_FIELDS,
                "get_cpu_usage": ("cpu_usage_percent",),
                "get_memory_usage": ("memory_usage_percent",),
                "get_latency_metrics": ("avg_latency_ms",),
                "get_error_metrics": ("request_count", "error_count"),
                "get_database_connections": ("db_connections",),
            }.get(tool_name, ())
            if expected_fields:
                missing_fields = [
                    field
                    for field in expected_fields
                    if field not in clean_record
                    or clean_record[field] is None
                    or clean_record[field] == ""
                ]
                if missing_fields:
                    warnings.append(
                        f"{tool_name} omitted metric fields: "
                        f"{', '.join(missing_fields)}."
                    )
                    for field in missing_fields:
                        gaps.append(
                            EvidenceGap(
                                gap_id=stable_id(
                                    AGENT_NAME, f"{tool_name}:missing:{field}"
                                ),
                                description=(
                                    f"Metric field {field!r} was not present in "
                                    f"the {tool_name} response; it is missing, "
                                    "not zero."
                                ),
                                suggested_sources=[tool_name],
                            )
                        )

            safe_record = json_object(clean_record)
            timestamp = record.get("timestamp")
            service_name = record.get("service_name") or service
            evidence.append(
                Evidence(
                    evidence_id=stable_id(
                        "service_metrics",
                        {"tool": tool_name, "record": clean_record},
                    ),
                    source_type="service_metrics",
                    source_name="metrics-mcp",
                    description=str(json_value(clean_record)),
                    evidence_classification="current",
                    observed_at=parse_datetime(timestamp),
                    service=str(service_name) if service_name else None,
                    raw_reference=(
                        f"metrics://{tool_name}"
                        + (f"/{timestamp}" if timestamp is not None else "")
                    ),
                    metadata={**safe_record, "source_tool": tool_name},
                )
            )

    unique_evidence: dict[str, Evidence] = {}
    for item in evidence:
        existing = unique_evidence.get(item.evidence_id)
        if existing is None:
            unique_evidence[item.evidence_id] = item
        elif existing != item:
            errors.append(
                f"Metrics responses reused evidence ID {item.evidence_id!r} "
                "with conflicting data."
            )
    evidence_models = list(unique_evidence.values())

    if evidence_models:
        observed_fields = sorted(
            {
                field
                for item in evidence_models
                for field in item.metadata
                if field in METRIC_FIELDS
            }
        )
        observation = (
            f"Metrics MCP returned {len(evidence_models)} metric record(s); "
            f"fields present: {', '.join(observed_fields) or 'not supplied'}. "
            "A numeric zero is retained as a returned value; absent fields "
            "are reported separately as evidence gaps."
        )
    else:
        observation = (
            "Metrics MCP returned no usable metric records; missing data is "
            "not interpreted as zero."
        )
    observations.append(
        AgentObservation(
            observation_id=stable_id(AGENT_NAME, observation),
            agent_name=AGENT_NAME,
            observation=observation,
            evidence_classification="current",
            evidence_ids=[item.evidence_id for item in evidence_models],
        )
    )

    status = (
        "failed"
        if errors and not evidence_models
        else "partial_success"
        if evidence_models and (errors or warnings or gaps)
        else "success"
        if evidence_models
        else "no_evidence"
    )
    return {
        "metrics_evidence": evidence_models,
        "observations": observations,
        "evidence_gaps": gaps,
        "errors": errors,
        "warnings": warnings,
        "execution_metadata": execution_record(
            AGENT_NAME,
            started_at,
            started_monotonic,
            status,
            len(evidence_models),
            errors,
            warnings,
        ),
    }
