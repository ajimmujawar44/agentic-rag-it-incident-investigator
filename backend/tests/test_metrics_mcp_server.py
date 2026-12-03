import csv
import json

import pytest
from mcp.server.fastmcp import FastMCP

from app.mcp_servers import metrics_mcp_server as server


def _csv_records():
    with server.METRICS_DATASET.open(
        "r", encoding="utf-8-sig", newline=""
    ) as source:
        return list(csv.DictReader(source))


def test_mcp_server_imports():
    assert isinstance(server.mcp, FastMCP)


def test_expected_tools_are_registered():
    registered_tools = {
        tool.name for tool in server.mcp._tool_manager.list_tools()
    }

    assert registered_tools == {
        "get_latest_metrics",
        "get_metrics_by_service",
        "get_cpu_usage",
        "get_memory_usage",
        "get_latency_metrics",
        "get_error_metrics",
        "get_database_connections",
        "get_service_summary",
    }


def test_latest_metrics_return_newest_operational_records():
    records = server.get_latest_metrics(limit=3)

    assert len(records) == 3
    assert records[0]["timestamp"] >= records[1]["timestamp"]
    assert all("timestamp" in record for record in records)


def test_metrics_by_service_filters_records():
    records = server.get_metrics_by_service("payment-api", limit=3)

    assert len(records) == 3
    assert all(record["service_name"] == "payment-api" for record in records)


def test_cpu_usage_returns_requested_fields():
    records = server.get_cpu_usage("auth-service", limit=2)

    assert len(records) == 2
    assert all(
        set(record) == {"timestamp", "service_name", "cpu_usage_percent"}
        and record["service_name"] == "auth-service"
        for record in records
    )


def test_memory_usage_returns_requested_fields():
    records = server.get_memory_usage("auth-service", limit=2)

    assert len(records) == 2
    assert all("memory_usage_percent" in record for record in records)


def test_latency_retrieval_returns_requested_fields():
    records = server.get_latency_metrics("auth-service", limit=2)

    assert len(records) == 2
    assert all("avg_latency_ms" in record for record in records)


def test_error_metrics_return_request_and_error_counts():
    records = server.get_error_metrics("auth-service", limit=2)

    assert len(records) == 2
    assert all(
        {"timestamp", "service_name", "request_count", "error_count"}
        == set(record)
        for record in records
    )


def test_database_connections_return_requested_fields():
    records = server.get_database_connections("database-service", limit=2)

    assert len(records) == 2
    assert all("db_connections" in record for record in records)


def test_service_summary_calculations_match_local_csv():
    service_name = "payment-api"
    records = [row for row in _csv_records() if row["service_name"] == service_name]
    summary = server.get_service_summary(service_name)

    cpus = [float(record["cpu_usage_percent"]) for record in records]
    memories = [float(record["memory_usage_percent"]) for record in records]
    latencies = [float(record["avg_latency_ms"]) for record in records]

    assert summary["record_count"] == len(records)
    assert summary["average_cpu_usage_percent"] == pytest.approx(
        sum(cpus) / len(cpus)
    )
    assert summary["maximum_cpu_usage_percent"] == max(cpus)
    assert summary["average_memory_usage_percent"] == pytest.approx(
        sum(memories) / len(memories)
    )
    assert summary["maximum_memory_usage_percent"] == max(memories)
    assert summary["average_latency_ms"] == pytest.approx(
        sum(latencies) / len(latencies)
    )
    assert summary["maximum_latency_ms"] == max(latencies)
    assert summary["total_requests"] == sum(
        int(row["request_count"]) for row in records
    )
    assert summary["total_errors"] == sum(
        int(row["error_count"]) for row in records
    )
    assert summary["maximum_db_connections"] == max(
        int(row["db_connections"]) for row in records
    )


def test_available_resource_describes_operational_dataset():
    resource = json.loads(server.available_metrics())
    fields = list(_csv_records()[0])

    assert resource["dataset"] == "data/metrics/processed/service_metrics.csv"
    assert resource["record_count"] == 500
    assert resource["actual_metric_fields"] == [
        field for field in fields if field not in server.EVALUATION_FIELDS
    ]
    assert resource["available_services"] == [
        "auth-service",
        "database-service",
        "order-service",
        "payment-api",
    ]
    assert resource["timestamp_range"] == {
        "start": "2026-11-02 10:00:00",
        "end": "2026-11-02 12:04:00",
    }
    assert "scenario_label" not in resource["actual_metric_fields"]
    assert "is_anomaly" not in resource["actual_metric_fields"]
    assert "scenario_label" not in resource["supported_metrics"]
    assert "is_anomaly" not in resource["supported_metrics"]


def test_ground_truth_fields_are_never_exposed():
    outputs = [
        server.get_latest_metrics(limit=1),
        server.get_metrics_by_service("payment-api", limit=1),
        server.get_cpu_usage(limit=1),
        server.get_memory_usage(limit=1),
        server.get_latency_metrics(limit=1),
        server.get_error_metrics(limit=1),
        server.get_database_connections(limit=1),
        server.get_service_summary("payment-api"),
        json.loads(server.available_metrics()),
    ]

    def keys_in(value):
        if isinstance(value, dict):
            return set(value).union(*(keys_in(item) for item in value.values()))
        if isinstance(value, list):
            return set().union(*(keys_in(item) for item in value))
        return set()

    for output in outputs:
        assert not ({"scenario_label", "is_anomaly"} & keys_in(output))
        assert "scenario_label" not in json.dumps(output)
        assert "is_anomaly" not in json.dumps(output)


def test_empty_results_are_handled():
    assert server.get_metrics_by_service("missing-service") == []
    assert server.get_cpu_usage("missing-service") == []
    assert server.get_service_summary("missing-service") == {
        "service_name": "missing-service",
        "record_count": 0,
    }
