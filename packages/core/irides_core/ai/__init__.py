"""AI documentation and reusable LLM client modules for `irides_core`."""

from .agent import AgentBudget, AgentResult, ToolSpec, resolve_agent_model, run_agent
from .agent_settings import AgentSettings, resolve_agent_settings
from .ai_service import AIDocumentationService, AIGenerationOutcome, LLMJsonClient

__all__ = [
    "AIDocumentationService",
    "AIGenerationOutcome",
    "AgentBudget",
    "AgentResult",
    "AgentSettings",
    "LLMJsonClient",
    "ToolSpec",
    "resolve_agent_model",
    "resolve_agent_settings",
    "run_agent",
]
