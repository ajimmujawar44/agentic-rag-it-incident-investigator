"""Independent specialist and evidence aggregation nodes for LangGraph."""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Awaitable, Callable

from app.agents.grafana_analysis_agent import investigate_grafana
from app.agents.historical_rag_agent import investigate_historical_incidents
from app.agents.log_analysis_agent import investigate_logs
from app.agents.metrics_analysis_agent import investigate_metrics
from app.agents.prometheus_analysis_agent import investigate_prometheus
from app.agents.recommendation_agent import generate_recommendations
from app.agents.report_generation_agent import generate_investigation_report
from app.agents.root_cause_agent import analyze_root_cause
from app.agents.specialist_common import (
    execution_record,
    json_object,
    stable_id,
    utc_now,
)
from app.agents.supervisor_agent import (
    assess_investigation,
    deterministic_fallback,
)
from app.schemas.common import JsonValue
from app.graph.state import InvestigationState
from app.schemas import Evidence, EvidenceGap
from app.schemas.rca import RCAResult
from app.schemas.recommendations import RecommendationResult

logger = logging.getLogger(__name__)

async def _run_specialist_node(
    state: InvestigationState,
    agent_name: str,
    runner: Callable[
        [InvestigationState], Awaitable[dict[str, object]]
    ],
    empty_channels: tuple[str, ...],
) -> dict[str, object]:
    started_at = utc_now()
    started_monotonic = time.perf_counter()
    try:
        return await runner(state)
    except Exception as error:
        logger.error(
            "%s node failed unexpectedly (%s).",
            agent_name,
            type(error).__name__,
        )
        message = f"{agent_name} specialist failed ({type(error).__name__})."
        return {
            **{channel: [] for channel in empty_channels},
            "errors": [message],
            "warnings": [],
            "execution_metadata": execution_record(
                agent_name,
                started_at,
                started_monotonic,
                "failed",
                0,
                [message],
                [],
            ),
        }


_EVIDENCE_CHANNELS = (
    ("historical_evidence", "historical_rag", "historical"),
    ("log_evidence", "application_logs", "current"),
    ("metrics_evidence", "service_metrics", "current"),
    ("prometheus_evidence", "prometheus", "current"),
    ("grafana_evidence", "grafana", "current"),
)


async def historical_rag_node(state: InvestigationState) -> dict[str, object]:
    """Run the historical retrieval branch without modifying its input."""
    return await _run_specialist_node(
        state,
        "historical_rag",
        investigate_historical_incidents,
        (
            "historical_evidence",
            "historical_incident_matches",
            "rag_observations",
        ),
    )


async def log_analysis_node(state: InvestigationState) -> dict[str, object]:
    """Run the application-log branch without modifying its input."""
    return await _run_specialist_node(
        state, "log_analysis", investigate_logs, ("log_evidence",)
    )


async def metrics_analysis_node(state: InvestigationState) -> dict[str, object]:
    """Run the service-metrics branch without modifying its input."""
    return await _run_specialist_node(
        state, "metrics_analysis", investigate_metrics, ("metrics_evidence",)
    )


async def prometheus_analysis_node(state: InvestigationState) -> dict[str, object]:
    """Run the Prometheus branch without modifying its input."""
    return await _run_specialist_node(
        state,
        "prometheus_analysis",
        investigate_prometheus,
        ("prometheus_evidence",),
    )


async def grafana_analysis_node(state: InvestigationState) -> dict[str, object]:
    """Run the Grafana branch without modifying its input."""
    return await _run_specialist_node(
        state, "grafana_analysis", investigate_grafana, ("grafana_evidence",)
    )


async def evidence_aggregation_node(
    state: InvestigationState,
) -> dict[str, object]:
    """Validate, classify, and deterministically deduplicate branch evidence."""
    started_at = utc_now()
    started_monotonic = time.perf_counter()
    evidence_by_id: dict[str, Evidence] = {}
    aggregated: list[Evidence] = []
    warnings: list[str] = []
    gaps: list[EvidenceGap] = []

    for channel, expected_source, expected_classification in _EVIDENCE_CHANNELS:
        for raw_item in state.get(channel, []):
            try:
                item = (
                    raw_item
                    if isinstance(raw_item, Evidence)
                    else Evidence.model_validate(raw_item)
                )
                if (
                    item.source_type != expected_source
                    or item.evidence_classification != expected_classification
                ):
                    raise ValueError("evidence source or classification mismatch")
            except Exception as error:
                logger.warning(
                    "Skipping invalid evidence in %s (%s).",
                    channel,
                    type(error).__name__,
                )
                warnings.append(
                    f"Evidence in {channel} was skipped because its source "
                    "or classification was invalid."
                )
                continue

            existing = evidence_by_id.get(item.evidence_id)
            if existing is None:
                evidence_by_id[item.evidence_id] = item
                aggregated.append(item)
            elif existing == item:
                continue
            else:
                original_id = item.evidence_id
                conflict_id = stable_id(
                    "evidence-conflict",
                    {
                        "original_evidence_id": original_id,
                        "source_type": item.source_type,
                        "source_name": item.source_name,
                        "description": item.description,
                        "raw_reference": item.raw_reference,
                        "metadata": item.metadata,
                    },
                )
                preserved = item.model_copy(
                    update={
                        "evidence_id": conflict_id,
                        "metadata": {
                            **json_object(item.metadata),
                            "original_evidence_id": original_id,
                        },
                    }
                )
                if conflict_id not in evidence_by_id:
                    evidence_by_id[conflict_id] = preserved
                    aggregated.append(preserved)
                warnings.append(
                    f"Conflicting evidence reused ID {original_id!r}; "
                    "both records were preserved with distinct aggregate IDs."
                )

    branch_metadata = [
        value
        for value in state.get("execution_metadata", {}).values()
        if isinstance(value, dict)
        and isinstance(value.get("agent_name"), str)
        and value.get("agent_name")
        in {
            "historical_rag",
            "log_analysis",
            "metrics_analysis",
            "prometheus_analysis",
            "grafana_analysis",
        }
    ]
    branch_statuses = {
        str(value["agent_name"]): value.get("status")
        for value in branch_metadata
    }
    branch_failures = [
        value
        for value in branch_metadata
        if value.get("status") == "failed"
    ]
    for failure in branch_failures:
        agent_name = str(failure["agent_name"])
        gaps.append(
            EvidenceGap(
                gap_id=stable_id(
                    "workflow-branch-failure",
                    {
                        "agent_name": agent_name,
                        "errors": failure.get("errors", []),
                    },
                ),
                description=(
                    f"The {agent_name} investigation branch failed; its source "
                    "could not be assessed."
                ),
                impact="Evidence from this branch is unavailable.",
                suggested_sources=[agent_name],
            )
        )

    has_failed_branch = bool(branch_failures) or bool(state.get("errors"))
    has_partial_branch = any(
        status == "partial_success" for status in branch_statuses.values()
    )
    if aggregated:
        investigation_status = (
            "partial_success"
            if has_failed_branch or has_partial_branch or warnings
            else "success"
        )
    elif has_failed_branch:
        investigation_status = "failed"
    else:
        investigation_status = "no_evidence"
        warnings.append("Evidence aggregation received no usable branch evidence.")

    aggregation_status = (
        "partial_success" if warnings and aggregated else "success"
    )
    if not aggregated:
        aggregation_status = "no_evidence"
    execution: dict[str, JsonValue] = {
        f"evidence_aggregation.{uuid.uuid4().hex}": {
            "agent_name": "evidence_aggregation",
            "started_at": started_at.isoformat(),
            "completed_at": utc_now().isoformat(),
            "duration_seconds": max(
                0.0, time.perf_counter() - started_monotonic
            ),
            "status": aggregation_status,
            "evidence_count": len(aggregated),
            "errors": [],
            "warnings": warnings,
        }
    }

    update: dict[str, object] = {
        "aggregated_evidence": aggregated,
        "investigation_status": investigation_status,
        "current_stage": "completed",
        "warnings": warnings,
        "execution_metadata": execution,
    }
    if gaps:
        update["evidence_gaps"] = gaps
    return update


async def supervisor_node(state: InvestigationState) -> dict[str, object]:
    """Assess aggregated evidence and persist a validated supervisor decision."""
    started_at = utc_now()
    started_monotonic = time.perf_counter()
    errors: list[str] = []
    warnings: list[str] = []
    model_used: str | None = None
    fallback_used = False
    try:
        result = await assess_investigation(state)
        decision = result.decision
        errors.extend(result.errors)
        warnings.extend(result.warnings)
        model_used = result.model_used
        fallback_used = result.fallback_used
        input_evidence_count = result.input_evidence_count
        status = "partial_success" if fallback_used else "success"
    except Exception as error:
        logger.error(
            "Supervisor node failed unexpectedly (%s).",
            type(error).__name__,
        )
        message = f"Supervisor assessment failed ({type(error).__name__})."
        errors.append(message)
        warnings.append(
            "A deterministic fallback decision was used after supervisor failure."
        )
        decision = deterministic_fallback(
            state,
            warning=(
                "An internal supervisor error occurred; this decision is conservative."
            ),
        )
        input_evidence_count = len(state.get("aggregated_evidence", []))
        fallback_used = True
        status = "partial_success"

    execution: dict[str, JsonValue] = execution_record(
        "supervisor",
        started_at,
        started_monotonic,
        status,
        input_evidence_count,
        errors,
        warnings,
    )
    record = next(iter(execution.values()))
    record["input_evidence_count"] = input_evidence_count
    record["decision_status"] = decision.decision_status
    record["model_used"] = model_used
    record["fallback_used"] = fallback_used
    return {
        "supervisor_decision": decision,
        "current_stage": "supervisor_decision",
        "execution_metadata": execution,
        "errors": errors,
        "warnings": warnings,
    }


async def root_cause_analysis_node(
    state: InvestigationState,
) -> dict[str, object]:
    """Run guarded RCA and persist a single typed result."""
    started_at = utc_now()
    started_monotonic = time.perf_counter()
    errors: list[str] = []
    warnings: list[str] = []
    model_used: str | None = None
    input_evidence_count = len(state.get("aggregated_evidence", []))
    try:
        result = await analyze_root_cause(state)
        rca_result = result.result
        errors.extend(result.errors)
        warnings.extend(result.warnings)
        model_used = result.model_used
        input_evidence_count = result.input_evidence_count
        status = result.status
    except Exception as error:
        logger.error(
            "Root-cause analysis node failed unexpectedly (%s).",
            type(error).__name__,
        )
        message = f"RCA node failed ({type(error).__name__}); no cause was asserted."
        errors.append(message)
        warnings.append("The original investigation evidence was preserved.")
        rca_result = RCAResult(
            status="failed",
            incident_id=state.get("incident_id"),
            incident_summary=(
                state.get("incident_description")
                if isinstance(state.get("incident_description"), str)
                and state.get("incident_description", "").strip()
                else "Incident description is unavailable."
            ),
            overall_confidence=None,
            confidence_explanation="RCA execution failed before analysis completed.",
            analysis_summary="No root cause was asserted.",
        )
        status = "failed"

    execution: dict[str, JsonValue] = execution_record(
        "root_cause_analysis",
        started_at,
        started_monotonic,
        status,
        input_evidence_count,
        errors,
        warnings,
    )
    record = next(iter(execution.values()))
    record["rca_status"] = rca_result.status
    record["model_used"] = model_used
    record["input_evidence_count"] = input_evidence_count
    return {
        "rca_result": rca_result,
        "recommendation_result": None,
        "current_stage": "root_cause_analysis",
        "execution_metadata": execution,
        "errors": errors,
        "warnings": warnings,
    }


async def recommendation_node(
    state: InvestigationState,
) -> dict[str, object]:
    """Generate advisory recommendations after RCA and preserve failures explicitly."""
    started_at = utc_now()
    started_monotonic = time.perf_counter()
    try:
        result = await generate_recommendations(state)
    except Exception as error:
        logger.error(
            "Recommendation node failed unexpectedly (%s).",
            type(error).__name__,
        )
        message = (
            "Recommendation generation failed unexpectedly "
            f"({type(error).__name__}); no actions were asserted."
        )
        result = RecommendationResult(
            status="failed",
            incident_id=state.get("incident_id"),
            recommendations=[],
            corrective_action_count=0,
            preventive_action_count=0,
            diagnostic_action_count=0,
            overall_summary="Recommendation generation failed; no actions were asserted.",
            errors=[message],
        )

    errors = list(result.errors)
    warnings = list(result.warnings)
    execution = execution_record(
        "recommendation",
        started_at,
        started_monotonic,
        result.status,
        len(result.recommendations),
        errors,
        warnings,
    )
    return {
        "recommendation_result": result,
        "recommendations": (
            result.recommendations
            if result.status in {"completed", "partial"}
            else []
        ),
        "current_stage": "recommendations",
        "execution_metadata": execution,
        "errors": errors,
        "warnings": warnings,
    }


async def report_generation_node(
    state: InvestigationState,
) -> dict[str, object]:
    """Generate a validated incident report for complete or partial outcomes."""
    started_at = utc_now()
    started_monotonic = time.perf_counter()
    try:
        report = await generate_investigation_report(state)
    except Exception as error:
        logger.error(
            "Report generation node failed unexpectedly (%s).",
            type(error).__name__,
        )
        message = f"Report generation failed ({type(error).__name__})."
        return {
            "investigation_report": None,
            "final_report": None,
            "current_stage": "report_generation",
            "errors": [message],
            "execution_metadata": execution_record(
                "report_generation",
                started_at,
                started_monotonic,
                "failed",
                0,
                [message],
                [],
            ),
        }

    errors = list(report.investigation_metadata.errors) if report.investigation_metadata else []
    warnings = list(report.warnings)
    return {
        "investigation_report": report,
        "final_report": report,
        "current_stage": "report_generation",
        "execution_metadata": execution_record(
            "report_generation",
            started_at,
            started_monotonic,
            report.report_status,
            len(report.evidence_references),
            errors,
            warnings,
        ),
        "errors": errors,
        "warnings": warnings,
    }
