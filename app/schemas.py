from typing import Literal, Optional
from pydantic import BaseModel, Field

RecommendedAction = Literal[
    "amend",
    "split_child_po",
    "firm_planned_order",
    "raise_backorder",
    "escalate",
]

Confidence = Literal["high", "medium", "low"]


class TriageRequest(BaseModel):
    query: str = Field(..., description="The planner's natural-language question.")
    po_id: Optional[str] = Field(
        None, description="Optional PO id hint; the agent will also infer from the query."
    )


class TriageResponse(BaseModel):
    po_id: str
    recommended_action: RecommendedAction
    rationale: str
    citations: list[str]
    confidence: Confidence
    escalation_target_role: Optional[str] = Field(
        None,
        description="Role label only (e.g., 'Head of Buying'). Never a name or email.",
    )
