import json

import pytest
from mcp.server.fastmcp import FastMCP

from app.mcp_servers import log_mcp_server as server


def test_mcp_server_imports():
    assert isinstance(server.mcp, FastMCP)


def test_recent_logs_return_newest_records():
    records = server.get_recent_logs(limit=3)

    assert len(records) == 3
    assert all(record["timestamp"] for record in records)
    assert records[0]["timestamp"] >= records[1]["timestamp"]
    assert all("source_dataset" in record for record in records)


def test_keyword_search_finds_processed_log():
    records = server.search_logs("workerEnv.init()", limit=2)

    assert records
    assert all(
        "workerEnv.init()" in record["Content"]
        for record in records
    )


def test_severity_filtering_uses_actual_dataset_levels():
    records = server.filter_logs_by_level("error", limit=3)

    assert len(records) == 3
    assert all(
        (record.get("level") or record.get("Level")).upper() == "ERROR"
        for record in records
    )


def test_severity_filter_supports_apache_notice_level():
    records = server.filter_logs_by_level("NOTICE", limit=2)

    assert len(records) == 2
    assert all(record["Level"].upper() == "NOTICE" for record in records)


def test_error_log_retrieval_returns_error_records():
    records = server.get_error_logs(limit=5)

    assert records
    assert all(
        record.get("error_code")
        or record.get("error_message")
        or str(record.get("Level", record.get("level", ""))).upper()
        in {"ERROR", "CRITICAL", "FATAL"}
        or any(
            token in str(record.get("Content") or record.get("event") or "").casefold()
            for token in ("error", "exception", "failed", "failure")
        )
        for record in records
    )


def test_available_logs_resource_describes_real_datasets():
    resource = json.loads(server.available_logs())
    datasets = {dataset["dataset"]: dataset for dataset in resource["datasets"]}

    apache = datasets["data/logs/processed/Apache_log.csv"]
    payment = datasets["data/logs/processed/payment_api_logs.csv"]
    assert apache["record_count"] == 2000
    assert apache["fields"] == [
        "LineId",
        "Time",
        "Level",
        "Content",
        "EventId",
        "EventTemplate",
    ]
    assert payment["record_count"] == 5000
    assert "timestamp" in payment["fields"]
    assert "level" in payment["fields"]
    assert "service" not in payment["fields"]
    assert all(dataset["record_count"] > 0 for dataset in datasets.values())


def test_resource_marks_only_processed_datasets_as_tool_inputs():
    datasets = json.loads(server.available_logs())["datasets"]

    assert sum(dataset["used_by_tools"] for dataset in datasets) == 2
    assert all(dataset["used_by_tools"] for dataset in datasets if "processed" in dataset["dataset"])


def test_empty_search_returns_empty_list():
    assert server.search_logs("this-keyword-does-not-exist-92831") == []


def test_empty_keyword_is_rejected():
    with pytest.raises(ValueError, match="keyword must be a non-empty"):
        server.search_logs("  ")


@pytest.mark.parametrize("level", ["DEBUG", "UNKNOWN", "TRACE"])
def test_unsupported_severity_reports_available_levels(level):
    with pytest.raises(ValueError, match="Available levels:"):
        server.filter_logs_by_level(level)


def test_invalid_limit_is_rejected():
    with pytest.raises(ValueError, match="limit must be a positive integer"):
        server.get_recent_logs(limit=0)


def test_logs_do_not_have_service_filter_tool():
    registered_tools = server.mcp._tool_manager.list_tools()

    assert "get_logs_by_service" not in {
        tool.name for tool in registered_tools
    }
