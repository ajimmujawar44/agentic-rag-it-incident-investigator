"""Investigation specialist agents; import implementations from their modules."""

from app.agents.recommendation_agent import generate_recommendations
from app.agents.report_generation_agent import generate_investigation_report

__all__ = ["generate_investigation_report", "generate_recommendations"]