from fastapi.testclient import TestClient

from app.api.routes import history_routes
from app.main import create_app


def test_incident_and_postmortem_endpoints_return_actual_source_records(
    auth_settings,
    auth_headers,
):
    with TestClient(
        create_app(settings=auth_settings, database=None),
        headers=auth_headers,
    ) as client:
        incidents = client.get("/api/v1/incidents", params={"limit": 2})
        reports = client.get("/api/v1/reports", params={"limit": 2})

    assert incidents.status_code == 200
    assert reports.status_code == 200
    incident_records = incidents.json()
    report_records = reports.json()
    assert len(incident_records) == 2
    assert len(report_records) == 2
    assert incident_records[0]["incident_id"].startswith("INC-")
    assert incident_records[0]["record_type"] == "historical_incident"
    assert incident_records[0]["date"] >= incident_records[1]["date"]
    assert report_records[0]["incident_id"] == incident_records[0]["incident_id"]
    assert "report_id" not in report_records[0]
    assert "root_cause_analysis" not in report_records[0]


def test_historical_postmortem_detail_is_found_by_source_incident_id(
    auth_settings,
    auth_headers,
):
    with TestClient(
        create_app(settings=auth_settings, database=None),
        headers=auth_headers,
    ) as client:
        list_response = client.get("/api/v1/reports", params={"limit": 1})
        incident_id = list_response.json()[0]["incident_id"]
        response = client.get(f"/api/v1/reports/{incident_id}")
        missing = client.get("/api/v1/reports/NOT-A-SOURCE-INCIDENT")

    assert response.status_code == 200
    assert response.json()["incident_id"] == incident_id
    assert response.json()["source_url"].startswith("https://")
    assert response.json()["root_cause_analysis"]
    assert response.json()["remediation_patch"]
    assert missing.status_code == 404


def test_rag_status_reports_real_collection_count_and_source_documents(
    auth_settings,
    auth_headers,
):
    with TestClient(
        create_app(settings=auth_settings, database=None),
        headers=auth_headers,
    ) as client:
        response = client.get("/api/v1/rag/status")

    assert response.status_code == 200
    status = response.json()
    assert status["document_count"] > 0
    assert status["chunk_count"] >= status["document_count"]
    assert status["embedding_model"] == "sentence-transformers/all-MiniLM-L6-v2"
    assert status["collection_name"] == "historical_incidents"
    assert status["documents"]
    assert status["documents"][0]["incident_id"].startswith("INC-")


def test_historical_search_returns_actual_hybrid_retrieval_shape(
    monkeypatch,
    auth_settings,
    auth_headers,
):
    observed = {}

    def retrieve_documents(query, top_k):
        observed.update(query=query, top_k=top_k)
        return [
            {
                "chunk_id": "source-chunk-1",
                "text": "Actual source incident text.",
                "metadata": {
                    "incident_id": "INC-SOURCE-1",
                    "title": "Source incident",
                    "company": "GitHub",
                    "severity": "HIGH",
                    "date": "2026-10-01",
                    "source_url": "https://example.test/source",
                },
                "score": 0.032,
                "retrieval_method": "hybrid_rrf",
                "semantic_rank": 1,
                "bm25_rank": 2,
                "retrieval_sources": ["semantic", "bm25"],
            }
        ]

    monkeypatch.setattr(history_routes, "retrieve_documents", retrieve_documents)
    with TestClient(
        create_app(settings=auth_settings, database=None),
        headers=auth_headers,
    ) as client:
        response = client.post(
            "/api/v1/rag/search",
            json={"query": "database connection issue", "top_k": 3},
            headers={"X-Request-ID": "historical-search-1"},
        )
        invalid = client.post("/api/v1/rag/search", json={"query": "   "})

    assert response.status_code == 200
    assert response.headers["X-Request-ID"] == "historical-search-1"
    assert observed == {"query": "database connection issue", "top_k": 3}
    assert response.json()["results"][0]["incident_id"] == "INC-SOURCE-1"
    assert response.json()["results"][0]["score"] == 0.032
    assert invalid.status_code == 422
