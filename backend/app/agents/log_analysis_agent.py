"""Application log investigation specialist using the existing Log MCP server."""

from __future__ import annotations

import logging
import time
from datetime import datetime, timezone

from app.agents.specialist_common import (
    MCPAccessError,
    call_tool,
    connected_server_tools,
    execution_record,
    json_object,
    json_value,
    parse_datetime,
    stable_id,
    text_tokens,
    unique_records,
    utc_now,
)
from app.graph.state import InvestigationState
from app.schemas import AgentObservation, Evidence, EvidenceGap

logger = logging.getLogger(__name__)
AGENT_NAME = "log_analysis"
LOG_LIMIT = 20


async def investigate_logs(state: InvestigationState) -> dict[str, object]:
    """Fetch recent, error, warning, and incident-keyword log records."""
    started_at = utc_now()
    started_monotonic = time.perf_counter()
    errors: list[str] = []
    warnings: list[str] = []
    evidence: list[Evidence] = []
    gaps: list[EvidenceGap] = []
    observations: list[AgentObservation] = []

    calls: list[tuple[str, dict[str, object]]] = [
        ("get_recent_logs", {"limit": LOG_LIMIT}),
        ("get_error_logs", {"limit": LOG_LIMIT}),
        ("filter_logs_by_level", {"level": "WARNING", "limit": LOG_LIMIT}),
    ]
    search_terms = []
    service = state.get("affected_service")
    if service and service.strip():
        search_terms.append(service.strip())
    search_terms.extend(text_tokens(state.get("incident_description", ""), limit=3))
    for term in dict.fromkeys(search_terms):
        calls.append(("search_logs", {"keyword": term, "limit": LOG_LIMIT}))

    responses: list[dict[str, object]] = []
    try:
        async with connected_server_tools("log", warnings) as tools:
            for name, arguments in calls:
                payload, error = await call_tool(tools, name, arguments)
                if error:
                    if name == "filter_logs_by_level" and "Unsupported level" in error:
                        warnings.append(
                            "Log MCP does not support the WARNING level for this dataset."
                        )
                    else:
                        errors.append(error)
                    continue
                if isinstance(payload, list):
                    responses.extend(
                        item for item in payload if isinstance(item, dict)
                    )
                elif isinstance(payload, dict):
                    errors.append(
                        f"Log MCP tool {name!r} returned an unexpected object."
                    )
                else:
                    warnings.append(
                        f"Log MCP tool {name!r} returned no log records."
                    )
    except MCPAccessError as error:
        logger.warning("Log MCP access failed: %s", error)
        errors.append(str(error))
    except Exception as error:
        logger.warning("Log MCP investigation failed (%s).", type(error).__name__)
        errors.append(f"Log MCP investigation failed ({type(error).__name__}).")

    for record in unique_records(responses):
        safe_record = json_object(record)
        timestamp_value = record.get("timestamp") or record.get("Time")
        observed_at = parse_datetime(timestamp_value)
        if observed_at is None and isinstance(timestamp_value, str):
            try:
                observed_at = datetime.strptime(
                    timestamp_value, "%a %b %d %H:%M:%S %Y"
                ).replace(tzinfo=timezone.utc)
            except ValueError:
                pass

        dataset = record.get("source_dataset")
        level = record.get("level") or record.get("Level")
        log_reference = str(dataset or "log-mcp") + (
            f"#{timestamp_value}" if timestamp_value is not None else ""
        )
        evidence.append(
            Evidence(
                evidence_id=stable_id("application_logs", record),
                source_type="application_logs",
                source_name="log-mcp",
                description=str(json_value(record)),
                evidence_classification="current",
                observed_at=observed_at,
                service=(
                    str(record.get("service") or record.get("service_name"))
                    if record.get("service") or record.get("service_name")
                    else None
                ),
                severity=str(level) if level is not None else None,
                raw_reference=log_reference,
                metadata=safe_record,
            )
        )

    if evidence:
        level_counts: dict[str, int] = {}
        for item in evidence:
            if item.severity:
                key = item.severity.upper()
                level_counts[key] = level_counts.get(key, 0) + 1
        pattern = (
            f"Log MCP returned {len(evidence)} distinct record(s); "
            f"severity counts: {level_counts or 'not supplied'}."
        )
        observations.append(
            AgentObservation(
                observation_id=stable_id(AGENT_NAME, pattern),
                agent_name=AGENT_NAME,
                observation=pattern,
                evidence_classification="current",
                evidence_ids=[item.evidence_id for item in evidence],
            )
        )
    else:
        gaps.append(
            EvidenceGap(
                gap_id=stable_id(AGENT_NAME, "no-log-records"),
                description="No matching application log records were returned.",
                impact="Log-based corroboration is unavailable.",
                suggested_sources=["application log retention and service filters"],
            )
        )
        observations.append(
            AgentObservation(
                observation_id=stable_id(AGENT_NAME, "no-log-records"),
                agent_name=AGENT_NAME,
                observation="No matching application log records were returned.",
                evidence_classification="current",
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
        "log_evidence": evidence,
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