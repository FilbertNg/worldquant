"""
Pydantic schemas for request/response validation and the Simulation Settings
panel (including the "AI Auto" option for each field).
"""

from pydantic import BaseModel, Field
from typing import Optional, Literal
from enum import Enum


# ── AI Auto sentinel ──
# When a setting value is "AI_AUTO", the agent decides the optimal value.
AI_AUTO = "AI_AUTO"


class SimulationSettingsSchema(BaseModel):
    """
    Mirrors the WorldQuant BRAIN Settings panel.
    Every field accepts its normal values OR the string "AI_AUTO" to let the
    AI agent choose.
    """
    language: str = Field(default="FASTEXPR", description="FASTEXPR | AI_AUTO")
    instrument_type: str = Field(default="EQUITY", description="EQUITY | AI_AUTO")
    region: str = Field(default="USA")
    universe: str = Field(default="TOP3000", description="e.g. TOP3000 | AI_AUTO")
    delay: str = Field(default="1", description="1 | 0 | AI_AUTO")
    neutralization: str = Field(default="INDUSTRY", description="INDUSTRY | SUBINDUSTRY | ... | AI_AUTO")
    decay: str = Field(default="0", description="Integer or AI_AUTO")
    truncation: str = Field(default="0.08", description="Float or AI_AUTO")
    pasteurization: str = Field(default="ON", description="ON | OFF | AI_AUTO")
    unit_handling: str = Field(default="VERIFY", description="VERIFY | ... | AI_AUTO")
    nan_handling: str = Field(default="OFF", description="OFF | ON | AI_AUTO")
    test_period_years: str = Field(default="1", description="Integer or AI_AUTO")
    test_period_months: str = Field(default="0", description="Integer or AI_AUTO")

    def resolve_test_period(self) -> str:
        """Convert years+months into the WQ ISO-period string."""
        y = int(self.test_period_years) if self.test_period_years != AI_AUTO else 1
        m = int(self.test_period_months) if self.test_period_months != AI_AUTO else 0
        return f"P{y}Y{m}M0D"

    def has_ai_auto_fields(self) -> bool:
        """True if any field is delegated to AI."""
        for v in self.model_dump().values():
            if str(v) == AI_AUTO:
                return True
        return False

    def get_ai_auto_fields(self) -> list[str]:
        """Return the names of fields set to AI_AUTO."""
        return [k for k, v in self.model_dump().items() if str(v) == AI_AUTO]


class WorkflowMode(str, Enum):
    USER_DIRECTED = "UserDirected"
    BLACKBOX = "Blackbox"


class RunAlphaRequest(BaseModel):
    """Payload sent from the frontend to kick off alpha generation."""
    prompt: str = Field(..., min_length=1, description="Natural-language directive")
    settings: SimulationSettingsSchema = Field(default_factory=SimulationSettingsSchema)
    workflow: WorkflowMode = Field(default=WorkflowMode.USER_DIRECTED)
    num_ideas: int = Field(default=3, ge=1, le=10)


class AlphaResultResponse(BaseModel):
    """Single alpha result returned to the frontend."""
    id: int
    expression: str
    region: str
    sharpe: float
    fitness: float
    turnover: float
    returns: float
    drawdown: float
    margin: float
    success: bool
    error_message: str = ""
    alpha_id: str = ""
    workflow_tag: str = "UserDirected"
    submitted: bool = False
    # ── Comprehensive details (extracted from raw_api_response) ──
    settings_detail: Optional[dict] = None
    is_summary: Optional[dict] = None
    os_summary: Optional[dict] = None
    alpha_tag: Optional[str] = None


class SyncAlphasRequest(BaseModel):
    """Payload for syncing alphas from a WorldQuant account."""
    username: str
    password: str


class BlackboxStatusResponse(BaseModel):
    """Status of the background Blackbox loop."""
    running: bool
    total_simulated: int = 0
    total_passed: int = 0
    current_batch_size: int = 0
    interval_seconds: int = 120
