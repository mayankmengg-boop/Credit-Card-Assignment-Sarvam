"""Buffers transcript turns and trace events and flushes them to the backend (FR-DATA-1).

Seq numbers are assigned here, so retries are idempotent (the backend ignores duplicate (session, seq)).
Redaction happens in the backend at the write boundary, not here.
"""

import asyncio
import contextlib
import logging
from datetime import UTC, datetime
from typing import Any

from nivara_agent.backend_client import BackendClient, BackendError

log = logging.getLogger("nivara.recorder")
_MAX_BUFFER = 2000
_MAX_BATCH = 200


def _now() -> str:
    return datetime.now(UTC).isoformat()


class EventRecorder:
    def __init__(self, client: BackendClient, session_id: str, flush_interval: float = 2.0) -> None:
        self._client = client
        self._session_id = session_id
        self._interval = flush_interval
        self._transcript: list[dict[str, Any]] = []
        self._trace: list[dict[str, Any]] = []
        self._t_seq = 0
        self._e_seq = 0
        self._lock = asyncio.Lock()
        self._task: asyncio.Task[None] | None = None
        self._closed = False

    # ---- recording ----

    def transcript(self, speaker: str, text: str, *, interrupted: bool = False) -> None:
        text = text.strip()
        if not text or self._closed:
            return
        self._transcript.append(
            {
                "seq": self._t_seq,
                "speaker": speaker,
                "text": text[:8000],
                "interrupted": interrupted,
                "occurred_at": _now(),
            }
        )
        self._t_seq += 1
        self._trim()

    def event(
        self,
        type_: str,
        name: str | None = None,
        payload: dict[str, Any] | None = None,
        latency_ms: int | None = None,
    ) -> None:
        if self._closed:
            return
        self._trace.append(
            {
                "seq": self._e_seq,
                "type": type_,
                "name": name,
                "payload": payload or {},
                "latency_ms": latency_ms,
                "occurred_at": _now(),
            }
        )
        self._e_seq += 1
        self._trim()

    def _trim(self) -> None:
        # Backend unreachable for a long time: drop oldest rather than grow without bound.
        if len(self._transcript) > _MAX_BUFFER:
            del self._transcript[: len(self._transcript) - _MAX_BUFFER]
        if len(self._trace) > _MAX_BUFFER:
            del self._trace[: len(self._trace) - _MAX_BUFFER]

    # ---- flushing ----

    def start(self) -> None:
        self._task = asyncio.create_task(self._loop())

    async def _loop(self) -> None:
        while True:
            await asyncio.sleep(self._interval)
            await self.flush()

    async def flush(self) -> None:
        async with self._lock:
            while self._transcript or self._trace:
                transcript, trace = self._transcript[:_MAX_BATCH], self._trace[:_MAX_BATCH]
                try:
                    await self._client.post_events(self._session_id, transcript, trace)
                except BackendError as exc:
                    if exc.status == 409:  # session no longer accepts events: nothing more will succeed
                        log.warning(
                            "events_rejected", extra={"session_id": self._session_id, "code": exc.code}
                        )
                        self._transcript.clear()
                        self._trace.clear()
                    else:
                        log.warning(
                            "events_flush_failed", extra={"session_id": self._session_id, "error": str(exc)}
                        )
                    return
                del self._transcript[: len(transcript)]
                del self._trace[: len(trace)]

    async def aclose(self) -> None:
        if self._task:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
        await self.flush()
        self._closed = True
