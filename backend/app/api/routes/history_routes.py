"""Read-only endpoints backed by the historical incident dataset and RAG index."""

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated, Any

from chromadb import PersistentClient
from fastapi import APIRouter, Depends, HTTPException, Query

from app.rag.embedding import EMBEDDING_MODEL
from app.rag.retriever import retrieve_documents
from app.rag.vector_store import COLLECTION_NAME, DATABASE_DIRECTORY
from app.security.rate_limit import authenticated_rate_limit
from app.schemas.history import (
    HistoricalIncidentSummary,
    HistoricalPostmortem,
    HistoricalSearchRequest,
    HistoricalSearchResponse,
    HistoricalSearchResult,
    IndexedIncidentDocument,
    RAGStatusResponse,
)

router = APIRouter(tags=["history", "rag"])
HISTORICAL_INCIDENTS_PATH = (
    Path(__file__).resolve().parents[3]
    / "data"
    / "historical_incidents"
    / "raw"
    / "incidentdb.jsonl"
)


def _read_historical_postmortems() -> list[HistoricalPostmortem]:
    records: list[HistoricalPostmortem] = []
    with HISTORICAL_INCIDENTS_PATH.open("r", encoding="utf-8") as source:
        for line_number, line in enumerate(source, start=1):
            if not line.strip():
                continue
            raw: Any = json.loads(line)
            if not isinstance(raw, dict):
                raise ValueError(f"Invalid incident record on line {line_number}.")
            metadata = raw.get("metadata")
            if isinstance(metadata, str):
                metadata = json.loads(metadata)
            if not isinstance(metadata, dict):
                metadata = {}
            records.append(
                HistoricalPostmortem(
                    incident_id=raw["incident_id"],
                    title=raw["title"],
                    company=raw["company"],
                    date=datetime.fromtimestamp(
                        float(raw["date"]) / 1000,
                        tz=timezone.utc,
                    ),
                    severity=raw["severity"],
                    status=metadata.get("status"),
                    service_stack=raw.get("service_stack") or [],
                    categories=raw.get("categories") or [],
                    source_url=raw.get("source_url"),
                    symptom_logs=raw.get("symptom_logs"),
                    root_cause_analysis=raw.get("root_cause_analysis"),
                    remediation_patch=raw.get("remediation_patch"),
                    prevention_checklist=raw.get("prevention_checklist") or [],
                )
            )
    return sorted(records, key=lambda record: record.date, reverse=True)


def _search_incidents(
    records: list[HistoricalPostmortem],
    search: str | None,
    severity: str | None,
    status: str | None,
    limit: int,
) -> list[HistoricalPostmortem]:
    normalized_search = search.casefold().strip() if search else ""
    normalized_severity = severity.casefold() if severity else ""
    normalized_status = status.casefold() if status else ""
    filtered = []
    for record in records:
        text = " ".join(
            (
                record.incident_id,
                record.title,
                record.company,
                record.status or "",
                " ".join(record.service_stack),
                " ".join(record.categories),
            )
        ).casefold()
        if normalized_search and normalized_search not in text:
            continue
        if normalized_severity and normalized_severity != record.severity.casefold():
            continue
        if normalized_status and normalized_status != (record.status or "").casefold():
            continue
        filtered.append(record)
        if len(filtered) >= limit:
            break
    return filtered


def _incident_summary(record: HistoricalPostmortem) -> HistoricalIncidentSummary:
    return HistoricalIncidentSummary.model_validate(
        record.model_dump(exclude={
            "symptom_logs",
            "root_cause_analysis",
            "remediation_patch",
            "prevention_checklist",
        })
    )


@router.get("/incidents", response_model=list[HistoricalIncidentSummary])
def list_historical_incidents(
    search: Annotated[str | None, Query(max_length=200)] = None,
    severity: Annotated[str | None, Query(max_length=40)] = None,
    status: Annotated[str | None, Query(max_length=40)] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 500,
) -> list[HistoricalIncidentSummary]:
    records = _search_incidents(
        _read_historical_postmortems(),
        search,
        severity,
        status,
        limit,
    )
    return [_incident_summary(record) for record in records]


@router.get("/reports", response_model=list[HistoricalIncidentSummary])
def list_historical_postmortems(
    search: Annotated[str | None, Query(max_length=200)] = None,
    severity: Annotated[str | None, Query(max_length=40)] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 500,
) -> list[HistoricalIncidentSummary]:
    records = _search_incidents(
        _read_historical_postmortems(),
        search,
        severity,
        None,
        limit,
    )
    return [_incident_summary(record) for record in records]


@router.get("/reports/{incident_id}", response_model=HistoricalPostmortem)
def get_historical_postmortem(incident_id: str) -> HistoricalPostmortem:
    for record in _read_historical_postmortems():
        if record.incident_id == incident_id:
            return record
    raise HTTPException(status_code=404, detail="Historical postmortem not found.")


def _get_rag_collection():
    client = PersistentClient(path=str(DATABASE_DIRECTORY))
    available = {
        collection.name
        for collection in client.list_collections()
    }
    if COLLECTION_NAME not in available:
        raise HTTPException(
            status_code=503,
            detail="The historical incident vector collection is unavailable.",
        )
    return client.get_collection(name=COLLECTION_NAME)


@router.get("/rag/status", response_model=RAGStatusResponse)
def historical_rag_status() -> RAGStatusResponse:
    collection = _get_rag_collection()
    indexed = collection.get(include=["documents", "metadatas"])
    ids = indexed.get("ids") or []
    texts = indexed.get("documents") or []
    metadata_rows = indexed.get("metadatas") or []
    documents_by_id: dict[str, IndexedIncidentDocument] = {}
    for chunk_id, text, metadata in zip(ids, texts, metadata_rows):
        metadata = metadata or {}
        incident_id = (
            metadata.get("parent_document_id")
            or metadata.get("document_id")
            or metadata.get("incident_id")
            or chunk_id
        )
        documents_by_id.setdefault(
            incident_id,
            IndexedIncidentDocument(
                id=incident_id,
                incident_id=metadata.get("incident_id") or incident_id,
                title=metadata.get("title"),
                company=metadata.get("company"),
                severity=metadata.get("severity"),
                date=metadata.get("date"),
                source_url=metadata.get("source_url"),
                preview=(text or "")[:360],
            ),
        )
    documents = sorted(
        documents_by_id.values(),
        key=lambda document: document.date or "",
        reverse=True,
    )
    chunk_count = collection.count()
    return RAGStatusResponse(
        document_count=len(documents_by_id),
        chunk_count=chunk_count,
        embedding_model=EMBEDDING_MODEL,
        vector_database="ChromaDB",
        vector_database_status="connected",
        collection_name=COLLECTION_NAME,
        ingestion_status="indexed" if chunk_count else "empty",
        documents=documents[:20],
    )


@router.post(
    "/rag/search",
    response_model=HistoricalSearchResponse,
    dependencies=[
        Depends(
            authenticated_rate_limit(
                "rag-search",
                limit=10,
                window_seconds=60,
                detail="Historical search limit exceeded.",
            )
        )
    ],
)
def search_historical_knowledge(
    request: HistoricalSearchRequest,
) -> HistoricalSearchResponse:
    documents = retrieve_documents(request.query.strip(), top_k=request.top_k)
    results = []
    for document in documents:
        metadata = document.get("metadata") or {}
        results.append(
            HistoricalSearchResult(
                chunk_id=document["chunk_id"],
                incident_id=metadata.get("incident_id")
                or metadata.get("document_id"),
                title=metadata.get("title"),
                company=metadata.get("company"),
                severity=metadata.get("severity"),
                date=metadata.get("date"),
                source_url=metadata.get("source_url"),
                snippet=document["text"],
                score=document["score"],
                retrieval_method=document["retrieval_method"],
                semantic_rank=document.get("semantic_rank"),
                bm25_rank=document.get("bm25_rank"),
                retrieval_sources=document.get("retrieval_sources") or [],
            )
        )
    return HistoricalSearchResponse(query=request.query.strip(), results=results)
