from contextlib import asynccontextmanager
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app.agents import (
    grafana_analysis_agent as grafana_agent,
    historical_rag_agent as rag_agent,
    log_analysis_agent as log_agent,
    metrics_analysis_agent as metrics_agent,
    prometheus_analysis_agent as prometheus_agent,
)
from app.agents.specialist_common import MCPAccessError
from app.agents import specialist_common
from app.agents.specialist_common import parse_json_object
from app.schemas import Evidence


class FakeTool:
    def __init__(self, name, response, calls, failure=None):
        self.name = name
        self.response = response
        self.calls = calls
        self.failure = failure

    async def ainvoke(self, arguments):
        self.calls.append((self.name, arguments))
        if self.failure:
            raise self.failure
        return {
            "status": "success",
            "result": {"structuredContent": self.response},
        }


def install_tools(monkeypatch, module, server, responses, failures=None):
    calls = []
    failures = failures or {}
    tools = {
        name: FakeTool(name, response, calls, failures.get(name))
        for name, response in responses.items()
    }

    @asynccontextmanager
    async def fake_connected_server_tools(requested_server, warnings=None):
        assert requested_server == server
        yield tools

    monkeypatch.setattr(module, "connected_server_tools", fake_connected_server_tools)
    return calls


def _state(**values):
    return {
        "incident_description": "Checkout request latency and database timeouts.",
        "affected_service": "checkout",
        **values,
    }


@pytest.mark.parametrize(
    "content",
    [
        ["```json\n", '{"status":"ok"}', "\n```"],
        [
            {"type": "text", "text": "Result: "},
            '{"status":"ok"}',
        ],
    ],
)
def test_model_response_parser_accepts_text_content_blocks(content):
    assert parse_json_object(SimpleNamespace(content=content)) == {"status": "ok"}


@pytest.mark.asyncio
async def test_historical_rag_creates_classified_evidence_and_keeps_source_reference(
    monkeypatch,
):
    document = {
        "chunk_id": "chunk-42",
        "text": "A prior checkout incident involved database pool saturation.",
        "metadata": {"incident_id": "INC-42", "service": "checkout"},
        "rrf_score": 0.02,
    }
    queries = []
    monkeypatch.setattr(
        rag_agent,
        "answer_question",
        lambda query: (
            queries.append(query)
            or {
                "answer": "Prior incidents suggest pool pressure.",
                "sources": [{"chunk_id": "chunk-42", "incident_id": "INC-42"}],
                "retrieved_documents": [document],
            }
        ),
    )

    update = await rag_agent.investigate_historical_incidents(_state())

    assert "checkout" in queries[0]
    evidence = update["historical_evidence"][0]
    assert evidence.evidence_classification == "historical"
    assert evidence.raw_reference == "chunk-42"
    assert evidence.metadata["incident_id"] == "INC-42"
    assert update["historical_incident_matches"][0].chunk_id == "chunk-42"
    assert update["rag_observations"][0].evidence_classification == "historical"


@pytest.mark.asyncio
async def test_historical_rag_no_results_returns_empty_result_and_observation(monkeypatch):
    monkeypatch.setattr(
        rag_agent,
        "answer_question",
        lambda query: {
            "answer": "Insufficient historical evidence.",
            "sources": [],
            "retrieved_documents": [],
        },
    )

    update = await rag_agent.investigate_historical_incidents(_state())

    assert update["historical_evidence"] == []
    assert "No historical evidence" in update["rag_observations"][0].observation
    assert update["execution_metadata"]


@pytest.mark.asyncio
async def test_historical_rag_exception_is_reported_without_crashing(monkeypatch):
    def fail(_query):
        raise RuntimeError("private provider details")

    monkeypatch.setattr(rag_agent, "answer_question", fail)

    update = await rag_agent.investigate_historical_incidents(_state())

    assert update["historical_evidence"] == []
    assert update["errors"] == ["Historical RAG failed (RuntimeError)."]
    assert "private provider details" not in str(update)
    assert update["rag_observations"]


@pytest.mark.asyncio
async def test_log_agent_collects_records_and_preserves_timestamp_and_reference(
    monkeypatch,
):
    record = {
        "timestamp": "2026-02-01T10:00:00Z",
        "service_name": "checkout",
        "level": "ERROR",
        "event": "Database timeout.",
        "source_dataset": "data/logs/processed/checkout.csv",
    }
    responses = {
        "get_recent_logs": [record],
        "get_error_logs": [record],
        "filter_logs_by_level": [],
        "search_logs": [record],
    }
    calls = install_tools(monkeypatch, log_agent, "log", responses)

    update = await log_agent.investigate_logs(_state())

    assert update["log_evidence"]
    evidence = update["log_evidence"][0]
    assert evidence.source_type == "application_logs"
    assert evidence.observed_at == datetime(2026, 2, 1, 10, tzinfo=timezone.utc)
    assert evidence.raw_reference.startswith("data/logs/processed/checkout.csv#")
    assert len(update["log_evidence"]) == 1
    assert any(name == "search_logs" for name, _ in calls)


@pytest.mark.asyncio
async def test_log_agent_empty_result_produces_gap(monkeypatch):
    responses = {
        "get_recent_logs": [],
        "get_error_logs": [],
        "filter_logs_by_level": [],
        "search_logs": [],
    }
    install_tools(monkeypatch, log_agent, "log", responses)

    update = await log_agent.investigate_logs(_state())

    assert update["log_evidence"] == []
    assert update["evidence_gaps"]
    assert update["execution_metadata"]


@pytest.mark.asyncio
async def test_log_agent_handles_server_unavailable(monkeypatch):
    @asynccontextmanager
    async def unavailable(_server, warnings=None):
        raise MCPAccessError(
            "Could not connect to log MCP server (TimeoutError)."
        )
        yield {}

    monkeypatch.setattr(log_agent, "connected_server_tools", unavailable)

    update = await log_agent.investigate_logs(_state())

    assert update["log_evidence"] == []
    assert (
        "Could not connect to log MCP server (TimeoutError)."
        in update["errors"]
    )


@pytest.mark.asyncio
async def test_log_agent_reports_individual_tool_failures(monkeypatch):
    responses = {
        "get_recent_logs": [],
        "get_error_logs": [],
        "filter_logs_by_level": [],
        "search_logs": [],
    }
    calls = install_tools(
        monkeypatch,
        log_agent,
        "log",
        responses,
        {"get_error_logs": RuntimeError("do not expose this")},
    )

    update = await log_agent.investigate_logs(_state())

    assert any("get_error_logs" in error for error in update["errors"])
    assert "do not expose this" not in str(update)
    assert calls


@pytest.mark.asyncio
async def test_log_agent_treats_unsupported_warning_filter_as_warning(monkeypatch):
    responses = {
        "get_recent_logs": [],
        "get_error_logs": [],
        "filter_logs_by_level": {
            "status": "error",
            "error": "Unsupported level 'WARNING'.",
        },
        "search_logs": [],
    }
    install_tools(monkeypatch, log_agent, "log", responses)

    update = await log_agent.investigate_logs(_state())

    assert not update["errors"]
    assert any("does not support the WARNING level" in item for item in update["warnings"])


@pytest.mark.asyncio
async def test_metrics_agent_preserves_zero_and_reports_missing_separately(
    monkeypatch,
):
    rows = {
        "timestamp": "2026-02-01T10:00:00Z",
        "service_name": "checkout",
        "cpu_usage_percent": "0",
        "request_count": "10",
        "error_count": "0",
        "db_connections": "0",
        "scenario_label": "failure",
        "is_anomaly": "True",
    }
    responses = {
        "get_latest_metrics": [rows],
        "get_cpu_usage": [
            {"timestamp": rows["timestamp"], "service_name": "checkout", "cpu_usage_percent": "0"}
        ],
        "get_memory_usage": [],
        "get_latency_metrics": [],
        "get_error_metrics": [
            {"timestamp": rows["timestamp"], "service_name": "checkout", "request_count": "10", "error_count": "0"}
        ],
        "get_database_connections": [
            {"timestamp": rows["timestamp"], "service_name": "checkout", "db_connections": "0"}
        ],
        "get_metrics_by_service": [rows],
        "get_service_summary": {"service_name": "checkout", "record_count": 1},
    }
    install_tools(monkeypatch, metrics_agent, "metrics", responses)

    update = await metrics_agent.investigate_metrics(_state())

    assert update["metrics_evidence"]
    assert all(item.source_type == "service_metrics" for item in update["metrics_evidence"])
    assert all("scenario_label" not in item.metadata for item in update["metrics_evidence"])
    assert all("is_anomaly" not in item.metadata for item in update["metrics_evidence"])
    assert any(
        item.metadata.get("cpu_usage_percent") == "0"
        for item in update["metrics_evidence"]
    )
    assert any("memory_usage_percent" in gap.description for gap in update["evidence_gaps"])
    assert not any(
        "cpu_usage_percent" in gap.description
        and "get_cpu_usage" in gap.description
        for gap in update["evidence_gaps"]
    )


@pytest.mark.asyncio
async def test_metrics_empty_is_no_evidence_not_zero(monkeypatch):
    responses = {
        "get_latest_metrics": [],
        "get_cpu_usage": [],
        "get_memory_usage": [],
        "get_latency_metrics": [],
        "get_error_metrics": [],
        "get_database_connections": [],
        "get_metrics_by_service": [],
        "get_service_summary": {"service_name": "checkout", "record_count": 0},
    }
    install_tools(monkeypatch, metrics_agent, "metrics", responses)

    update = await metrics_agent.investigate_metrics(_state())

    assert update["metrics_evidence"] == []
    assert update["execution_metadata"]
    assert update["evidence_gaps"]


@pytest.mark.asyncio
async def test_prometheus_agent_preserves_query_labels_and_timestamp(monkeypatch):
    query = "up"
    responses = {
        "query_prometheus": {
            "status": "success",
            "data": {
                "result": [
                    {
                        "metric": {"job": "checkout", "service": "checkout"},
                        "value": [1770000000, "1"],
                    }
                ]
            },
        },
        "get_prometheus_alerts": {
            "status": "success",
            "data": {"alerts": []},
        },
        "get_prometheus_targets": {
            "status": "success",
            "data": {"activeTargets": [], "droppedTargets": []},
        },
    }
    calls = install_tools(monkeypatch, prometheus_agent, "prometheus", responses)

    update = await prometheus_agent.investigate_prometheus(_state())

    series = next(
        item for item in update["prometheus_evidence"] if item.raw_reference == query
    )
    assert series.metadata["query"] == query
    assert series.metadata["result"]["metric"]["job"] == "checkout"
    assert any(name == "query_prometheus" for name, _ in calls)
    assert series.evidence_classification == "current"


@pytest.mark.asyncio
async def test_prometheus_uses_discovered_service_label_and_incident_time_range(
    monkeypatch,
):
    targets = {
        "status": "success",
        "data": {
            "activeTargets": [
                {"labels": {"job": "checkout", "service": "checkout"}}
            ],
            "droppedTargets": [],
        },
    }
    responses = {
        "get_prometheus_targets": targets,
        "query_prometheus_range": {"status": "success", "data": {"result": []}},
        "get_prometheus_alerts": {"status": "success", "data": {"alerts": []}},
    }
    calls = install_tools(monkeypatch, prometheus_agent, "prometheus", responses)
    state = _state(
        start_time=datetime(2026, 2, 1, tzinfo=timezone.utc),
        end_time=datetime(2026, 2, 1, 1, tzinfo=timezone.utc),
    )

    await prometheus_agent.investigate_prometheus(state)

    query_call = next(
        arguments for name, arguments in calls if name == "query_prometheus_range"
    )
    assert query_call["query"] == 'up{service="checkout"}'
    assert query_call["start"] == "2026-02-01T00:00:00+00:00"
    assert query_call["step"] == "60s"


@pytest.mark.asyncio
async def test_prometheus_empty_series_is_not_interpreted_as_zero(monkeypatch):
    responses = {
        "query_prometheus": {"status": "success", "data": {"result": []}},
        "get_prometheus_alerts": {"status": "success", "data": {"alerts": []}},
        "get_prometheus_targets": {
            "status": "success",
            "data": {"activeTargets": [], "droppedTargets": []},
        },
    }
    install_tools(monkeypatch, prometheus_agent, "prometheus", responses)

    update = await prometheus_agent.investigate_prometheus(_state())

    assert update["prometheus_evidence"] == []
    assert "does not establish" in update["evidence_gaps"][0].description
    assert not update["errors"]


@pytest.mark.asyncio
async def test_prometheus_api_failure_is_reported(monkeypatch):
    responses = {
        "query_prometheus": {
            "status": "error",
            "error": "Prometheus returned HTTP 503.",
        },
        "get_prometheus_alerts": {"status": "success", "data": {"alerts": []}},
        "get_prometheus_targets": {
            "status": "success",
            "data": {"activeTargets": [], "droppedTargets": []},
        },
    }
    install_tools(monkeypatch, prometheus_agent, "prometheus", responses)

    update = await prometheus_agent.investigate_prometheus(_state())

    assert update["errors"]
    assert any("HTTP 503" in error for error in update["errors"])


@pytest.mark.asyncio
async def test_grafana_agent_preserves_dashboard_panels_and_alert_records(monkeypatch):
    dashboard_search = [{"uid": "dash-1", "title": "Checkout"}]
    dashboard_detail = {
        "dashboard": {
            "uid": "dash-1",
            "panels": [{"id": 7, "title": "Request latency"}],
        },
        "meta": {"url": "/d/dash-1"},
    }
    responses = {
        "search_dashboards": dashboard_search,
        "get_dashboard": dashboard_detail,
        "list_alert_rules": [{"uid": "rule-1", "title": "Checkout errors"}],
        "get_alert_instances": [
            {
                "fingerprint": "alert-1",
                "labels": {"service": "checkout", "severity": "critical"},
                "status": {"state": "firing"},
            }
        ],
    }
    calls = install_tools(monkeypatch, grafana_agent, "grafana", responses)

    update = await grafana_agent.investigate_grafana(_state())

    dashboard = next(item for item in update["grafana_evidence"] if "dashboard_uid" in item.metadata)
    assert dashboard.raw_reference == "grafana://dashboard/dash-1"
    assert dashboard.metadata["live_panel_data_verified"] is False
    assert dashboard.metadata["dashboard"]["dashboard_detail"]["dashboard"]["panels"][0]["id"] == 7
    assert any(item.raw_reference == "grafana://alert-instance/alert-1" for item in update["grafana_evidence"])
    assert any(name == "get_alert_instances" for name, _ in calls)


@pytest.mark.asyncio
async def test_grafana_empty_dashboard_and_alert_results_are_reported(monkeypatch):
    responses = {
        "search_dashboards": [],
        "list_alert_rules": [],
        "get_alert_instances": [],
    }
    install_tools(monkeypatch, grafana_agent, "grafana", responses)

    update = await grafana_agent.investigate_grafana(_state())

    assert update["grafana_evidence"] == []
    assert update["evidence_gaps"]
    assert any("no matching dashboards" in warning for warning in update["warnings"])


@pytest.mark.asyncio
async def test_grafana_api_failure_is_not_treated_as_empty_result(monkeypatch):
    @asynccontextmanager
    async def tools(_server, warnings=None):
        yield {
            "search_dashboards": FakeTool(
                "search_dashboards",
                {"status": "error", "error": "Grafana returned HTTP 403."},
                [],
            ),
            "list_alert_rules": FakeTool("list_alert_rules", [], []),
            "get_alert_instances": FakeTool("get_alert_instances", [], []),
        }

    monkeypatch.setattr(grafana_agent, "connected_server_tools", tools)

    update = await grafana_agent.investigate_grafana(_state())

    assert any("HTTP 403" in error for error in update["errors"])


@pytest.mark.asyncio
async def test_shared_mcp_context_reuses_one_connection_and_closes_it(monkeypatch):
    events = []

    class FakeClient:
        def __init__(self):
            self.connection_status = {"log": {"status": "connected"}}

        async def connect_server(self, name):
            events.append(("connect", name))
            return {"status": "connected"}

        async def close(self):
            events.append(("close",))
            self.connection_status["log"] = {"status": "closed"}

    class FakeAdapter:
        def __init__(self, _client):
            pass

        async def get_langchain_tools(self):
            events.append(("discover",))
            return [FakeTool("log__get_recent_logs", [], [])]

    monkeypatch.setattr(specialist_common, "MultiServerMCPClient", FakeClient)
    monkeypatch.setattr(specialist_common, "MCPToLangChainAdapter", FakeAdapter)

    async with specialist_common.connected_server_tools("log") as tools:
        assert set(tools) == {"get_recent_logs"}
        await tools["get_recent_logs"].ainvoke({})

    assert events == [("connect", "log"), ("discover",), ("close",)]


@pytest.mark.asyncio
async def test_shared_mcp_context_preserves_safe_connection_failure(monkeypatch):
    class FakeClient:
        connection_status = {
            "log": {
                "status": "failed",
                "error": "Could not connect to log MCP server (TimeoutError).",
            }
        }

        async def connect_server(self, _name):
            return {"status": "error", **self.connection_status["log"]}

        async def close(self):
            pass

    class UnexpectedAdapter:
        def __init__(self, _client):
            raise AssertionError("Discovery must not run after connection failure.")

    monkeypatch.setattr(specialist_common, "MultiServerMCPClient", FakeClient)
    monkeypatch.setattr(specialist_common, "MCPToLangChainAdapter", UnexpectedAdapter)

    with pytest.raises(MCPAccessError, match="TimeoutError"):
        async with specialist_common.connected_server_tools("log"):
            pytest.fail("A failed connection must not yield tools.")


@pytest.mark.asyncio
async def test_shared_mcp_context_preserves_safe_discovery_failure(monkeypatch):
    class FakeClient:
        connection_status = {"log": {"status": "connected"}}

        async def connect_server(self, _name):
            return {"status": "connected"}

        async def close(self):
            pass

    class FailedDiscoveryAdapter:
        def __init__(self, client):
            self.client = client

        async def get_langchain_tools(self):
            self.client.connection_status["log"] = {
                "status": "discovery_failed",
                "error": "Could not discover tools for log MCP server (RuntimeError).",
            }
            return []

    monkeypatch.setattr(specialist_common, "MultiServerMCPClient", FakeClient)
    monkeypatch.setattr(
        specialist_common, "MCPToLangChainAdapter", FailedDiscoveryAdapter
    )

    with pytest.raises(MCPAccessError, match="discover tools for log"):
        async with specialist_common.connected_server_tools("log"):
            pytest.fail("A discovery failure must not yield tools.")
