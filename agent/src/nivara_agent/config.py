import os
from dataclasses import dataclass
from pathlib import Path

_REPO_PROMPT = Path(__file__).resolve().parents[3] / "ai" / "prompts" / "sales_agent.md"


@dataclass(frozen=True)
class AgentConfig:
    backend_url: str
    internal_token: str
    agent_name: str
    realtime_model: str | None  # None → plugin default
    realtime_voice: str | None
    prompt_path: Path
    flush_interval_seconds: float

    @classmethod
    def from_env(cls) -> "AgentConfig":
        token = os.environ.get("INTERNAL_API_TOKEN", "")
        if len(token) < 24:
            raise RuntimeError("INTERNAL_API_TOKEN must be set (>= 24 chars)")
        return cls(
            backend_url=os.environ.get("BACKEND_INTERNAL_URL", "http://backend:8000").rstrip("/"),
            internal_token=token,
            agent_name=os.environ.get("AGENT_NAME", "nivara-sales"),
            realtime_model=os.environ.get("OPENAI_REALTIME_MODEL") or None,
            realtime_voice=os.environ.get("OPENAI_REALTIME_VOICE") or None,
            prompt_path=Path(os.environ.get("PROMPT_PATH", str(_REPO_PROMPT))),
            flush_interval_seconds=float(os.environ.get("EVENT_FLUSH_SECONDS", "2")),
        )
