"""Run the existing investigation workflow and validate its final report."""

import asyncio
import logging
from collections.abc import Mapping
from datetime import datetime, timezone
from time import perf_counter
from typing import Any, Awaitable, Callable
from uuid import UUID, uuid4

from pydantic import BaseModel, ValidationError
from sqlalchemy.exc import SQLAlchemyError

from app.database.repository import InvestigationRepository
from app.schemas.evidence import Evidence
from app.schemas.findings import RootCauseFinding
from app.schemas.incident import IncidentRequest
from app.schemas.investigation_report import InvestigationReport
from app.schemas.rca import RCAResult
from app.schemas.recommendations import RecommendationResult
from app.utils.logger import request_id_context

logger = logging.getLogger(__name__)

WorkflowRunner = Callable[[IncidentRequest], Awaitable[Mapping[str, Any]]]


class InvestigationServiceError(Exception):
    status_code = 500
    public_detail = "The investigation could not be completed."


class InvestigationExecutionError(InvestigationServiceError):
    public_detail = "The investigation workflow failed."


class InvestigationTimeoutError(InvestigationServiceError):
    status_code = 504
    public_detail = "The investigation workflow timed out."


class MissingInvestigationReportError(InvestigationServiceError):
    public_detail = "The investigation completed without a report."


class InvalidInvestigationReportError(InvestigationServiceError):
    public_detail = "The investigation produced an invalid report."


class InvestigationPersistenceError(InvestigationServiceError):
    status_code = 503
    public_detail = "The investigation history could not be saved."


def _get_workflow_runner() -> WorkflowRunner:
    from app.graph.workflow import run_investigation

    return run_investigation


def _payload(value: object) -> object:
    if isinstance(value, BaseModel):
        return value.model_dump(mode="python")
    return value


def _validated_evidence(state: Mapping[str, Any]) -> dict[str, Evidence]:
    evidence_by_id: dict[str, Evidence] = {}
    for raw_item in state.get("aggregated_evidence") or []:
        try:
            item = Evidence.model_validate(_payload(raw_item))
        except (ValidationError, TypeError):
            continue
        existing = evidence_by_id.get(item.evidence_id)
        if existing is not None and existing != item:
            raise InvalidInvestigationReportError()
        evidence_by_id[item.evidence_id] = item
    return evidence_by_id


def _validated_rca(
    state: Mapping[str, Any],
    evidence_by_id: dict[str, Evidence],
) -> RCAResult | None:
    raw_rca = state.get("rca_result")
    if raw_rca is None:
        return None
    try:
        return RCAResult.model_validate(
            _payload(raw_rca),
            context={"evidence_by_id": evidence_by_id},
        )
    except (ValidationError, TypeError):
        return None


def _validated_recommendations(
    state: Mapping[str, Any],
    evidence_by_id: dict[str, Evidence],
    rca: RCAResult | None,
) -> RecommendationResult | None:
    raw_result = state.get("recommendation_result")
    if raw_result is None:
        return None
    finding_ids = (
        {rca.primary_finding.finding_id}
        if rca is not None and rca.primary_finding is not None
        else set()
    )
    try:
        result = RecommendationResult.model_validate(
            _payload(raw_result),
            context={
                "available_evidence_ids": set(evidence_by_id),
                "available_finding_ids": finding_ids,
            },
        )
    except (ValidationError, TypeError):
        return None

    if result.status in {"completed", "partial"}:
        if rca is None:
            return None
        if result.status == "completed" and set(
            result.source_rca_finding_ids
        ) != finding_ids:
            return None
        if any(
            evidence_by_id[evidence_id].evidence_classification != "current"
            for item in result.recommendations
            for evidence_id in item.supporting_evidence_ids
        ):
            return None
    return result


def _legacy_finding(rca: RCAResult | None) -> RootCauseFinding | None:
    if rca is None or rca.primary_finding is None:
        return None
    finding = rca.primary_finding
    return RootCauseFinding(
        finding_id=finding.finding_id,
        probable_cause=finding.root_cause,
        confidence=finding.confidence,
        supporting_evidence_ids=list(finding.supporting_evidence_ids),
        contradicting_evidence_ids=list(finding.contradicting_evidence_ids),
        explanation=finding.causal_reasoning,
        alternative_causes=[
            item.description for item in rca.alternative_hypotheses
        ],
    )


def _validate_report(
    state: Mapping[str, Any],
    raw_report: object,
) -> InvestigationReport:
    evidence_by_id = _validated_evidence(state)
    rca = _validated_rca(state, evidence_by_id)
    recommendation_result = _validated_recommendations(
        state, evidence_by_id, rca
    )
    finding_ids = (
        {rca.primary_finding.finding_id}
        if rca is not None and rca.primary_finding is not None
        else set()
    )
    recommendation_ids = (
        {
            item.recommendation_id
            for item in recommendation_result.recommendations
        }
        if recommendation_result is not None
        else set()
    )
    try:
        report = InvestigationReport.model_validate(
            _payload(raw_report),
            context={
                "available_evidence": evidence_by_id,
                "available_finding_ids": finding_ids,
                "available_recommendation_ids": recommendation_ids,
            },
        )
    except (ValidationError, TypeError) as error:
        logger.error(
            "investigation_report_validation_failed",
            extra={
                "event": "investigation_report_validation_failed",
                "exception_type": type(error).__name__,
            },
        )
        raise InvalidInvestigationReportError() from error

    expected_recommendations = (
        recommendation_result.recommendations
        if recommendation_result is not None
        and recommendation_result.status in {"completed", "partial"}
        else []
    )
    if (
        report.incident_id != state.get("incident_id")
        or report.root_cause_analysis != rca
        or report.root_cause != _legacy_finding(rca)
        or report.recommendations != expected_recommendations
    ):
        raise InvalidInvestigationReportError()

    if not report.report_id:
        report = report.model_copy(update={"report_id": f"report-{uuid4().hex}"})
    return report


class InvestigationService:
    """Stateless adapter from a validated API request to the graph workflow."""

    def __init__(
        self,
        timeout_seconds: float = 300.0,
        workflow_runner: WorkflowRunner | None = None,
        repository: InvestigationRepository | None = None,
        require_persistence: bool = False,
    ) -> None:
        self._timeout_seconds = timeout_seconds
        self._workflow_runner = workflow_runner
        self._repository = repository
        self._require_persistence = require_persistence
        self.investigation_id: UUID | None = None

    async def _persist_failure(
        self,
        investigation_id: UUID,
        started_monotonic: float,
        error_type: str,
        workflow_state: Mapping[str, Any] | None = None,
    ) -> None:
        if self._repository is None:
            return
        decision = (
            workflow_state.get("supervisor_decision")
            if workflow_state is not None
            else None
        )
        try:
            await asyncio.to_thread(
                self._repository.fail,
                investigation_id,
                max(0.0, perf_counter() - started_monotonic),
                error_type,
                supervisor_decision=decision,
            )
        except Exception as error:
            logger.error(
                "investigation_failure_persistence_failed",
                extra={
                    "event": "investigation_failure_persistence_failed",
                    "investigation_id": str(investigation_id),
                    "exception_type": type(error).__name__,
                    "database_error": str(getattr(error, "orig", error)),
                    "sql_statement": getattr(error, "statement", None),
                    "request_id": request_id_context.get(),
                },
            )

    async def investigate(
        self, request: IncidentRequest
    ) -> InvestigationReport:
        incident = IncidentRequest.model_validate(_payload(request))
        if incident.incident_id is None:
            incident = incident.model_copy(
                update={"incident_id": f"INV-{uuid4().hex}"}
            )

        if self._require_persistence and self._repository is None:
            raise InvestigationPersistenceError()

        started_at = datetime.now(timezone.utc)
        started_monotonic = perf_counter()
        investigation_id = uuid4()
        self.investigation_id = None
        if self._repository is not None:
            try:
                await asyncio.to_thread(
                    self._repository.create_running,
                    investigation_id,
                    incident,
                    started_at,
                )
            except Exception as error:
                logger.error(
                    "investigation_result_persistence_failed",
                    extra={
                        "event": "investigation_result_persistence_failed",
                        "investigation_id": str(investigation_id),
                        "exception_type": type(error).__name__,
                        "database_error": str(getattr(error, "orig", error)),
                        "sql_statement": getattr(error, "statement", None),
                        "request_id": request_id_context.get(),
                    },
                )
                raise InvestigationPersistenceError() from error
            self.investigation_id = investigation_id

        state: Mapping[str, Any] | None = None
        try:
            runner = self._workflow_runner or _get_workflow_runner()
            state = await asyncio.wait_for(
                runner(incident),
                timeout=self._timeout_seconds,
            )
        except asyncio.TimeoutError as error:
            await self._persist_failure(
                investigation_id, started_monotonic, type(error).__name__
            )
            logger.error(
                "investigation_workflow_timed_out",
                extra={
                    "event": "investigation_workflow_timed_out",
                    "exception_type": type(error).__name__,
                    "request_id": request_id_context.get(),
                },
            )
            raise InvestigationTimeoutError() from error
        except Exception as error:
            await self._persist_failure(
                investigation_id,
                started_monotonic,
                type(error).__name__,
                state,
            )
            logger.exception(
                "investigation_workflow_failed",
                extra={
                    "event": "investigation_workflow_failed",
                    "investigation_id": str(investigation_id),
                    "exception_type": type(error).__name__,
                    "request_id": request_id_context.get(),
                },
            )
            raise InvestigationExecutionError() from error

        if not isinstance(state, Mapping):
            await self._persist_failure(
                investigation_id,
                started_monotonic,
                "InvalidWorkflowState",
            )
            raise InvestigationExecutionError()
        raw_report = state.get("investigation_report")
        if raw_report is None:
            raw_report = state.get("final_report")
        if raw_report is None:
            await self._persist_failure(
                investigation_id,
                started_monotonic,
                "MissingInvestigationReport",
                state,
            )
            raise MissingInvestigationReportError()
        try:
            report = _validate_report(state, raw_report)
        except InvestigationServiceError as error:
            await self._persist_failure(
                investigation_id,
                started_monotonic,
                type(error).__name__,
                state,
            )
            raise

        if self._repository is not None:
            try:
                await asyncio.to_thread(
                    self._repository.complete,
                    investigation_id,
                    incident,
                    report,
                    state,
                    max(0.0, perf_counter() - started_monotonic),
                )
            except Exception as error:
                await self._persist_failure(
                    investigation_id,
                    started_monotonic,
                    type(error).__name__,
                    state,
                )
                logger.error(
                    "investigation_result_persistence_failed",
                    extra={
                        "event": "investigation_result_persistence_failed",
                        "investigation_id": str(investigation_id),
                        "exception_type": type(error).__name__,
                        "request_id": request_id_context.get(),
                    },
                )
                raise InvestigationPersistenceError() from error
        return report
