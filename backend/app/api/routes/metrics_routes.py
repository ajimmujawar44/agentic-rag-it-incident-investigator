"""Read-only operational metrics endpoint."""

from typing import Annotated

from fastapi import APIRouter, Query

from app.mcp_servers.metrics_mcp_server import (
    get_metrics_by_service,
    get_metrics_dataset_metadata,
)
from app.schemas.metrics import MetricsDatasetMetadata, OperationalMetric

router = APIRouter(tags=["metrics"])


@router.get("/metrics/metadata", response_model=MetricsDatasetMetadata)
def metrics_dataset_metadata() -> MetricsDatasetMetadata:
    """Describe the provenance and date coverage of the metrics source."""
    return MetricsDatasetMetadata.model_validate(get_metrics_dataset_metadata())


@router.get("/metrics", response_model=list[OperationalMetric])
def metrics_by_service(
    service_name: Annotated[
        str,
        Query(min_length=1, max_length=100, pattern=r".*\S.*"),
    ],
    limit: Annotated[int, Query(ge=1, le=500)] = 500,
) -> list[OperationalMetric]:
    """Return one service's operational samples oldest first for time-series charts."""
    records = get_metrics_by_service(service_name.strip(), limit=limit)
    operational_fields = OperationalMetric.model_fields
    return [
        OperationalMetric.model_validate(
            {
                field: record[field]
                for field in operational_fields
                if field in record
            }
        )
        for record in reversed(records)
    ]
