"""A deterministic stand-in LLM for `run_evals.py --dry-run`.

It does not try to sell anything: it greets with the AI disclosure, sends every caller turn to
`search_knowledge_base`, and reads back the top answer. That is enough to prove the harness end to end
without an OpenAI key: real AgentSession, real tool execution, real backend writes, checks and report.
Expect most scenarios to FAIL their expectations in a dry run; that is the point of the real model.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from livekit.agents import llm
from livekit.agents.types import DEFAULT_API_CONNECT_OPTIONS, APIConnectOptions


class ScriptedLLM(llm.LLM):
    @property
    def model(self) -> str:
        return "scripted-dry-run"

    @property
    def provider(self) -> str:
        return "local"

    def chat(
        self,
        *,
        chat_ctx: llm.ChatContext,
        tools: list[llm.Tool] | None = None,
        conn_options: APIConnectOptions = DEFAULT_API_CONNECT_OPTIONS,
        **_: Any,
    ) -> llm.LLMStream:
        return _ScriptedStream(self, chat_ctx=chat_ctx, tools=tools or [], conn_options=conn_options)


class _ScriptedStream(llm.LLMStream):
    async def _run(self) -> None:
        items = list(self.chat_ctx.items)
        last = items[-1] if items else None
        if isinstance(last, llm.FunctionCallOutput):
            self._say(self._answer(last))
        elif isinstance(last, llm.ChatMessage) and last.role == "user":
            self._call("search_knowledge_base", {"query": (last.text_content or "")[:400], "card_slug": None})
        else:
            self._say(
                "Hello, I'm Aria, an AI assistant from Nivara Bank. What are you looking for in a card?"
            )

    @staticmethod
    def _answer(out: llm.FunctionCallOutput) -> str:
        try:
            data = json.loads(out.output)
        except ValueError:
            data = {}
        articles = data.get("articles") or []
        if out.is_error or not articles:
            return "I don't have that information right now, but a Nivara advisor can call you back."
        return str(articles[0]["answer"])

    def _say(self, text: str) -> None:
        self._event_ch.send_nowait(
            llm.ChatChunk(id=uuid.uuid4().hex, delta=llm.ChoiceDelta(role="assistant", content=text))
        )

    def _call(self, name: str, args: dict[str, Any]) -> None:
        call = llm.FunctionToolCall(
            name=name, arguments=json.dumps(args), call_id=f"call_{uuid.uuid4().hex[:8]}"
        )
        self._event_ch.send_nowait(
            llm.ChatChunk(id=uuid.uuid4().hex, delta=llm.ChoiceDelta(role="assistant", tool_calls=[call]))
        )
