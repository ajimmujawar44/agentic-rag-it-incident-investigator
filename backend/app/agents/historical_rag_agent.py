"""Historical incident retrieval specialist."""

from __future__ import annotations

import asyncio
import logging
import time

from app.agents.specialist_common import (
    execution_record,
    json_object,
    parse_datetime,
    stable_id,
    utc_now,
)
from app.graph.state import InvestigationState
from app.rag.rag_chain import INSUFFICIENT_EVIDENCE, answer_question
from app.schemas import (
    AgentObservation,
    Evidence,
    EvidenceGap,
    HistoricalIncidentMatch,
)

logger = logging.getLogger(__name__)
AGENT_NAME = "historical_rag"


async def investigate_historical_incidents(
    state: InvestigationState,
) -> dict[str, object]:
    """Run the existing RAG chain and retain retrieved chunks as historical evidence."""
    started_at = utc_now()
    started_monotonic = time.perf_counter()
    errors: list[str] = []
    warnings: list[str] = []
    evidence: list[Evidence] = []
    matches: list[HistoricalIncidentMatch] = []
    observations: list[AgentObservation] = []
    gaps: list[EvidenceGap] = []

    description = state.get("incident_description", "").strip()
    if not description:
        errors.append("Historical RAG requires a non-empty incident description.")
    else:
        query_parts = [description]
        for field in ("affected_service", "environment", "severity"):
            value = state.get(field)
            if value:
                query_parts.append(str(value))
        try:
            result = await asyncio.to_thread(answer_question, " ".join(query_parts))
            documents = result.get("retrieved_documents", [])
            sources = result.get("sources", [])
            source_by_chunk = {
                item.get("chunk_id"): item
                for item in sources
                if isinstance(item, dict) and isinstance(item.get("chunk_id"), str)
            }
            if not isinstance(documents, list):
                raise TypeError("RAG chain returned invalid retrieved_documents.")

            for document in documents:
                if not isinstance(document, dict):
                    warnings.append("RAG returned a non-object document; it was skipped.")
                    continue
                chunk_id = document.get("chunk_id")
                text = document.get("text")
                if not isinstance(chunk_id, str) or not chunk_id or not isinstance(text, str):
                    warnings.append(
                        "RAG returned a document without a chunk ID or text; it was skipped."
                    )
                    continue

                raw_metadata = document.get("metadata")
                metadata = json_object(raw_metadata)
                source = source_by_chunk.get(chunk_id, {})
                incident_id = source.get("incident_id") or metadata.get("incident_id")
                if incident_id is not None:
                    metadata["incident_id"] = str(incident_id)

                retrieval_metadata = {
                    key: value
                    for key, value in document.items()
                    if key not in {"chunk_id", "text", "metadata"}
                }
                evidence.append(
                    Evidence(
                        evidence_id=f"historical_rag:{chunk_id}",
                        source_type="historical_rag",
                        source_name="hybrid_rag_retriever",
                        description=text,
                        evidence_classification="historical",
                        observed_at=parse_datetime(
                            metadata.get("timestamp")
                            or metadata.get("observed_at")
                            or metadata.get("created_at")
                        ),
                        service=(
                            str(metadata.get("service") or metadata.get("service_name"))
                            if metadata.get("service") or metadata.get("service_name")
                            else None
                        ),
                        raw_reference=chunk_id,
                        metadata={
                            **metadata,
                            "retrieval": json_object(retrieval_metadata),
                        },
                    )
                )
                matches.append(
                    HistoricalIncidentMatch(
                        chunk_id=chunk_id,
                        text=text,
                        incident_id=str(incident_id) if incident_id is not None else None,
                        metadata=metadata,
                        retrieval_metadata=json_object(retrieval_metadata),
                    )
                )

            if evidence:
                answer = result.get("answer")
                answer_text = answer if isinstance(answer, str) else ""
                references = ", ".join(item.raw_reference or "" for item in evidence)
                summary = (
                    f"Historical RAG retrieved {len(evidence)} related chunk(s)"
                    f" ({references})."
                )
                if answer_text and answer_text != INSUFFICIENT_EVIDENCE:
                    summary += f" RAG context: {answer_text}"
                observations.append(
                    AgentObservation(
                        observation_id=stable_id(AGENT_NAME, summary),
                        agent_name=AGENT_NAME,
                        observation=summary,
                        evidence_classification="historical",
                        evidence_ids=[item.evidence_id for item in evidence],
                    )
                )
            else:
                if sources:
                    warnings.append(
                        "RAG returned source references but no usable retrieved documents."
                    )
                observations.append(
                    AgentObservation(
                        observation_id=stable_id(
                            AGENT_NAME, "No historical evidence was retrieved."
                        ),
                        agent_name=AGENT_NAME,
                        observation="No historical evidence was retrieved.",
                        evidence_classification="historical",
                    )
                )
        except Exception as error:
            logger.warning("Historical RAG failed (%s).", type(error).__name__)
            errors.append(f"Historical RAG failed ({type(error).__name__}).")

    if errors and not observations:
        message = "Historical RAG was unavailable; no historical evidence was assessed."
        observations.append(
            AgentObservation(
                observation_id=stable_id(AGENT_NAME, message),
                agent_name=AGENT_NAME,
                observation=message,
                evidence_classification="historical",
            )
        )
    if errors:
        gaps.append(
            EvidenceGap(
                gap_id=stable_id(AGENT_NAME, errors),
                description=(
                    "Historical retrieval could not be completed; no conclusion "
                    "can be drawn from historical records."
                ),
                impact="Historical comparison is unavailable.",
                suggested_sources=["historical incident knowledge base"],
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
    update: dict[str, object] = {
        "historical_evidence": evidence,
        "historical_incident_matches": matches,
        "rag_observations": observations,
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
    return update
