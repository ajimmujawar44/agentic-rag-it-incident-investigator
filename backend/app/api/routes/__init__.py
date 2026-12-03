"""HTTP route modules."""

from app.api.routes.database_routes import router as database_router
from app.api.routes.auth_routes import router as auth_router
from app.api.routes.health_routes import router as health_router
from app.api.routes.history_routes import router as history_router
from app.api.routes.investigation_routes import router as investigation_router
from app.api.routes.investigation_history_routes import (
    router as investigation_history_router,
)
from app.api.routes.log_routes import router as log_router
from app.api.routes.metrics_routes import router as metrics_router
from app.api.routes.mcp_routes import router as mcp_router

__all__ = [
    "auth_router",
    "database_router",
    "health_router",
    "history_router",
    "investigation_router",
    "investigation_history_router",
    "log_router",
    "metrics_router",
    "mcp_router",
]