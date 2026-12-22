"""LiveKit Agents worker: one job per call session (docs/architecture.md, "Start a call")."""

import asyncio
import contextlib
import json
import logging
import os
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from livekit import rtc
from livekit.agents import (
    AgentServer,
    AgentSession,
    AgentStateChangedEvent,
    CloseEvent,
    CloseReason,
    ConversationItemAddedEvent,
    ErrorEvent,
    JobContext,
    room_io,
)
from livekit.agents.llm import ChatMessage
from livekit.plugins import openai

from nivara_agent.backend_client import BackendClient, BackendError
from nivara_agent.config import AgentConfig
from nivara_agent.guardrails import forbidden_phrases, injection_suspected, sensitive_identifiers
from nivara_agent.prompt import GREETING_INSTRUCTIONS, TIME_UP, WRAP_UP_WARNING, load_prompt
from nivara_agent.recorder import EventRecorder
from nivara_agent.sales_agent import NivaraSalesAgent

log = logging.getLogger("nivara.worker")

_CLOSE_REASON_MAP = {
    CloseReason.PARTICIPANT_DISCONNECTED: "disconnect",
    CloseReason.USER_INITIATED: "user_hangup",
    CloseReason.TASK_COMPLETED: "agent_end",
    CloseReason.JOB_SHUTDOWN: "agent_end",
    CloseReason.ERROR: "error",
}
DISCONNECT_GRACE_SECONDS = 30.0  # FR-CALL-6: a dropped caller may rejoin within 30 s
_USAGE_FIELDS = ("input_audio_tokens", "output_audio_tokens", "input_text_tokens", "output_text_tokens")


@dataclass
class CallState:
    session_id: str
    started_at: float = field(default_factory=time.monotonic)
    end_reason: str | None = None
    failed: bool = False
    finalized: bool = False
    ended: asyncio.Event = field(default_factory=asyncio.Event)

    def request_end(self, reason: str, *, failed: bool = False) -> None:
        """Every way a call can end funnels through here; the first reason wins."""
        if self.end_reason is None:
            self.end_reason = reason
        self.failed = self.failed or failed
        self.ended.set()


def summarize_usage(session: AgentSession[None], duration_seconds: int) -> dict[str, int]:
    usage = {k: 0 for k in _USAGE_FIELDS}
    for model_usage in getattr(session.usage, "model_usage", []) or []:
        for key in _USAGE_FIELDS:
            usage[key] += int(getattr(model_usage, key, 0) or 0)
    usage["duration_seconds"] = duration_seconds
    return usage


def record_guardrails(recorder: EventRecorder, role: str, text: str) -> None:
    """Flag (never store) volunteered identifiers, injection attempts and approval promises."""
    if role == "user":
        kinds = sensitive_identifiers(text)
        if kinds:
            recorder.event("guardrail", "sensitive_identifier_volunteered", {"kinds": kinds})
        if injection_suspected(text):
            recorder.event("guardrail", "prompt_injection_suspected", {})
    else:
        phrases = forbidden_phrases(text)
        if phrases:
            recorder.event("guardrail", "forbidden_phrase", {"phrases": phrases})


class DisconnectGrace:
    """Ends the call if the caller stays away for the grace period; a rejoin cancels it."""

    def __init__(self, state: "CallState", recorder: EventRecorder, seconds: float) -> None:
        self._state, self._recorder, self._seconds = state, recorder, seconds
        self._handle: asyncio.TimerHandle | None = None

    def caller_left(self, reason: str) -> None:
        self._recorder.event("state_change", "caller_disconnected", {"reason": reason})
        if self._handle is None:
            self._handle = asyncio.get_running_loop().call_later(
                self._seconds, self._state.request_end, "disconnect"
            )

    def caller_back(self) -> None:
        if self._handle is not None:
            self._handle.cancel()
            self._handle = None
            self._recorder.event("state_change", "caller_reconnected", {})

    def cancel(self) -> None:
        if self._handle is not None:
            self._handle.cancel()
            self._handle = None


def wire_session_events(
    session: AgentSession[None],
    recorder: EventRecorder,
    state: CallState,
) -> None:
    """Trace the conversation and turn every terminal session event into state.request_end().

    The `close` event alone is not enough: if the realtime model fails, the SDK's own close can raise
    before `close` fires, so unrecoverable errors end the call directly.
    """

    @session.on("conversation_item_added")
    def _item(ev: ConversationItemAddedEvent) -> None:
        item = ev.item
        if not (isinstance(item, ChatMessage) and item.role in ("user", "assistant")):
            return
        text = item.text_content or ""
        recorder.transcript(
            "user" if item.role == "user" else "agent", text, interrupted=bool(item.interrupted)
        )
        record_guardrails(recorder, item.role, text)
        report = {k: v for k, v in dict(item.metrics or {}).items() if isinstance(v, int | float)}
        if item.role == "assistant" and report:
            latency = report.get("e2e_latency") or report.get("llm_node_ttft")
            recorder.event(
                "metrics",
                "agent_turn",
                {k: round(float(v), 3) for k, v in report.items()},
                latency_ms=int(latency * 1000) if latency and latency > 0 else None,
            )

    @session.on("agent_state_changed")
    def _state(ev: AgentStateChangedEvent) -> None:
        recorder.event("state_change", "agent_state", {"from": ev.old_state, "to": ev.new_state})

    @session.on("error")
    def _error(ev: ErrorEvent) -> None:
        recoverable = bool(getattr(ev.error, "recoverable", True))
        recorder.event(
            "error",
            type(ev.source).__name__,
            {"error": str(getattr(ev.error, "error", ev.error))[:500], "recoverable": recoverable},
        )
        if not recoverable:
            state.request_end("error", failed=True)

    @session.on("close")
    def _close(ev: CloseEvent) -> None:
        recorder.event(
            "state_change", "session_closed", {"reason": str(ev.reason), "error": str(ev.error or "")}
        )
        state.request_end(
            _CLOSE_REASON_MAP.get(ev.reason, "agent_end"), failed=ev.reason == CloseReason.ERROR
        )


def parse_now(value: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value)) if value else None
    except ValueError:
        return None


server = AgentServer()


@server.rtc_session(agent_name=os.environ.get("AGENT_NAME", "nivara-sales"))
async def entrypoint(ctx: JobContext) -> None:
    cfg = AgentConfig.from_env()
    session_id = str(json.loads(ctx.job.metadata or "{}").get("session_id", ""))
    if not session_id:
        log.error("job_without_session_id", extra={"room": ctx.room.name})
        return
    backend = BackendClient(cfg.backend_url, cfg.internal_token)

    try:
        call_ctx = await backend.get_context(session_id)
    except BackendError as exc:
        log.error("session_context_failed", extra={"session_id": session_id, "code": exc.code})
        await backend.aclose()
        return
    if call_ctx["status"] != "created":  # expired, or a duplicate dispatch
        log.warning("session_not_joinable", extra={"session_id": session_id, "status": call_ctx["status"]})
        await backend.aclose()
        return

    prompt = load_prompt(cfg.prompt_path)
    first_name = str(call_ctx["user_first_name"])
    llm_kwargs: dict[str, Any] = {}
    if cfg.realtime_model:
        llm_kwargs["model"] = cfg.realtime_model
    if cfg.realtime_voice:
        llm_kwargs["voice"] = cfg.realtime_voice
    llm = openai.realtime.RealtimeModel(**llm_kwargs)

    state = CallState(session_id=session_id)
    recorder = EventRecorder(backend, session_id, cfg.flush_interval_seconds)
    session: AgentSession[None] = AgentSession(llm=llm)
    timers: list[asyncio.Task[None]] = []
    grace = DisconnectGrace(state, recorder, DISCONNECT_GRACE_SECONDS)

    async def end_call(reason: str) -> None:
        state.request_end(reason)

    async def finalize() -> None:
        if state.finalized:
            return
        state.finalized = True
        for t in timers:
            t.cancel()
        grace.cancel()
        with contextlib.suppress(Exception):
            await asyncio.wait_for(session.aclose(), timeout=5)
        await recorder.aclose()
        duration = int(time.monotonic() - state.started_at)
        try:
            await backend.set_status(
                session_id,
                "failed" if state.failed else "ended",
                end_reason=state.end_reason or "agent_end",
                usage=summarize_usage(session, duration),
            )
        except BackendError as exc:
            log.warning("final_status_failed", extra={"session_id": session_id, "code": exc.code})
        await backend.aclose()

    async def call_timers() -> None:
        await asyncio.sleep(call_ctx["warning_at_seconds"])
        session.generate_reply(instructions=WRAP_UP_WARNING)
        await asyncio.sleep(call_ctx["max_duration_seconds"] - call_ctx["warning_at_seconds"])
        handle = session.generate_reply(instructions=TIME_UP, allow_interruptions=False)
        with contextlib.suppress(Exception):
            await asyncio.wait_for(handle.wait_for_playout(), timeout=15)
        await end_call("max_duration")

    ctx.add_shutdown_callback(finalize)
    try:
        await ctx.connect()
        await backend.set_status(
            session_id,
            "active",
            model=getattr(llm, "model", cfg.realtime_model),
            voice=cfg.realtime_voice or "marin",
            prompt_version=prompt.version,
        )
        recorder.start()
        wire_session_events(session, recorder, state)

        # A deliberate leave (tab closed, End pressed) closes the AgentSession itself → `close` event.
        # Anything else (network drop) gets the grace period to rejoin.
        @ctx.room.on("participant_disconnected")
        def _caller_left(participant: rtc.RemoteParticipant) -> None:
            if participant.kind != rtc.ParticipantKind.PARTICIPANT_KIND_AGENT:
                reason = participant.disconnect_reason
                grace.caller_left(rtc.DisconnectReason.Name(reason) if reason else "UNKNOWN_REASON")

        @ctx.room.on("participant_connected")
        def _caller_joined(participant: rtc.RemoteParticipant) -> None:
            if participant.kind != rtc.ParticipantKind.PARTICIPANT_KIND_AGENT:
                grace.caller_back()

        @ctx.room.on("disconnected")
        def _room_gone(*_: Any) -> None:
            state.request_end("disconnect")

        agent = NivaraSalesAgent(
            instructions=prompt.render(first_name=first_name, now_ist=parse_now(call_ctx.get("now_ist"))),
            session_id=session_id,
            backend=backend,
            recorder=recorder,
            on_end_call=end_call,
        )
        await session.start(
            agent=agent,
            room=ctx.room,
            room_options=room_io.RoomOptions(text_input=False, delete_room_on_close=True),
            record=False,  # D6: never record audio
        )
        session.generate_reply(instructions=GREETING_INSTRUCTIONS.replace("{first_name}", first_name))
        timers.append(asyncio.create_task(call_timers()))
    except Exception:
        log.exception("session_start_failed", extra={"session_id": session_id})
        state.request_end("error", failed=True)

    # Stay in the entrypoint until the call ends, then record the outcome *before* shutting down.
    # (LiveKit Agents 1.9 can skip shutdown callbacks when the session's own close raises, so the
    # shutdown callback registered above is only a fallback for external shutdowns.)
    try:
        await state.ended.wait()
    finally:
        await asyncio.shield(finalize())
    log.info("call_finished", extra={"session_id": session_id, "end_reason": state.end_reason})
    ctx.shutdown(reason=state.end_reason or "agent_end")
