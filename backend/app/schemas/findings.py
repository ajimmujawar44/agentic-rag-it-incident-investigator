"""Typed observations, root-cause findings, recommendations, and evidence gaps."""

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.evidence import EvidenceClassification
from app.schemas.recommendations import Recommendation


class AgentObservation(BaseModel):
    """A specialist's traceable observation, classified by evidence time context."""

    model_config = ConfigDict(extra="forbid")

    observation_id: str = Field(min_length=1)
    agent_name: str = Field(min_length=1)
    observation: str = Field(min_length=1)
    evidence_classification: EvidenceClassification
    evidence_ids: list[str] = Field(default_factory=list)


class RootCauseFinding(BaseModel):
    """A candidate explanation supported and challenged by evidence."""

    model_config = ConfigDict(extra="forbid")

    finding_id: str = Field(min_length=1)
    probable_cause: str = Field(min_length=1)
    confidence: float = Field(ge=0, le=1, allow_inf_nan=False)
    supporting_evidence_ids: list[str] = Field(default_factory=list)
    contradicting_evidence_ids: list[str] = Field(default_factory=list)
    explanation: str = Field(min_length=1)
    alternative_causes: list[str] = Field(default_factory=list)


class EvidenceGap(BaseModel):
    """A material unknown or missing source that limits investigation confidence."""

    model_config = ConfigDict(extra="forbid")

    gap_id: str = Field(min_length=1)
    description: str = Field(min_length=1)
    impact: str | None = None
    suggested_sources: list[str] = Field(default_factory=list)
