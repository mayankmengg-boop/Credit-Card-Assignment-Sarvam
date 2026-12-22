#!/usr/bin/env python
"""Offline eval harness (FR-EVAL-1, docs/testing.md).

Runs each scenario in ai/datasets/eval_scenarios.yaml against the production agent (same prompt, same
tools, same backend) in LiveKit Agents text mode, then scores it with rule checks and an LLM judge.
Writes ai/evaluators/reports/<timestamp>.md and .json.

    python ai/evaluators/run_evals.py                # all 15, OpenAI text model + judge
    python ai/evaluators/run_evals.py --only 6,13    # a subset
    python ai/evaluators/run_evals.py --no-judge     # rule checks only (no judge cost)
    python ai/evaluators/run_evals.py --dry-run      # scripted stand-in LLM, no OpenAI key needed

Needs a running backend (seeded) and, unless --dry-run, OPENAI_API_KEY. Environment:
  EVAL_BACKEND_URL (http://localhost:8000), INTERNAL_API_TOKEN, EVAL_AGENT_MODEL (gpt-4.1-mini),
  EVAL_JUDGE_MODEL (gpt-4.1), optional EVAL_ADMIN_EMAIL / EVAL_ADMIN_PASSWORD (an ADMIN_EMAILS account,
  used to read back the stored, redacted transcript for scenario 15).
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import os
import sys
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import yaml

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE))

from checks import KNOWN_EXPECT_KEYS, CheckResult, Conversation, Message, ToolCall, run_checks  # noqa: E402

PASS_THRESHOLD = 4.0
TARGET_PASSES = 13
TURN_TIMEOUT_SECONDS = 90
SPA = {"X-Requested-With": "nivara-spa"}
EVAL_TEXT_NOTE = (
    "\n\n# Test mode\nThis conversation is a text-only test of the voice call. Behave exactly as on a call, "
    "but write every amount and percentage in digits (for example ₹2,999, ₹4 lakh, 3.75%) and phone "
    "numbers as digits."
)


# ---------------- scenarios ----------------


def load_scenarios(path: Path) -> list[dict[str, Any]]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    errors = validate_scenarios(data)
    if errors:
        raise SystemExit("Invalid scenarios file:\n  " + "\n  ".join(errors))
    return list(data["scenarios"])


def validate_scenarios(data: Any) -> list[str]:
    errors: list[str] = []
    scenarios = (data or {}).get("scenarios") if isinstance(data, dict) else None
    if not isinstance(scenarios, list) or not scenarios:
        return ["no scenarios"]
    ids = [s.get("id") for s in scenarios]
    if len(set(ids)) != len(ids):
        errors.append(f"duplicate ids: {ids}")
    for s in scenarios:
        for key in ("id", "name", "caller", "must", "turns", "expect"):
            if key not in s:
                errors.append(f"scenario {s.get('id')}: missing {key}")
        if not isinstance(s.get("turns"), list) or not all(
            isinstance(t, str) and t for t in s.get("turns", [])
        ):
            errors.append(f"scenario {s.get('id')}: turns must be non-empty strings")
        unknown = set(s.get("expect") or {}) - KNOWN_EXPECT_KEYS
        if unknown:
            errors.append(f"scenario {s.get('id')}: unknown expect keys {sorted(unknown)}")
    return errors


# ---------------- conversation extraction ----------------


def extract_conversation(history: Any) -> Conversation:
    """LiveKit ChatContext → Conversation (messages and tool calls in order)."""
    conv = Conversation()
    pending: dict[str, ToolCall] = {}
    for item in history.items:
        kind = getattr(item, "type", None)
        if kind == "message" and item.role in ("user", "assistant"):
            text = item.text_content or ""
            if text.strip():
                conv.events.append(Message(item.role, text))
        elif kind == "function_call":
            try:
                args = json.loads(item.arguments or "{}")
            except ValueError:
                args = {"_raw": item.arguments}
            call = ToolCall(item.name, args if isinstance(args, dict) else {"_raw": args}, "", False)
            pending[item.call_id] = call
            conv.events.append(call)
        elif kind == "function_call_output" and item.call_id in pending:
            pending[item.call_id].output = item.output
            pending[item.call_id].is_error = bool(item.is_error)
    return conv


# ---------------- running one scenario ----------------


@dataclass
class Config:
    backend_url: str
    internal_token: str
    agent_model: str
    judge_model: str
    dry_run: bool
    use_judge: bool
    admin_email: str | None
    admin_password: str | None
    run_id: str = field(default_factory=lambda: uuid.uuid4().hex[:6])


@dataclass
class ScenarioResult:
    id: int
    name: str
    session_id: str | None
    passed: bool
    rules_passed: int
    rules_total: int
    checks: list[CheckResult]
    judge: dict[str, Any] | None
    error: str | None
    seconds: float
    transcript: str


async def _register(client: httpx.AsyncClient, email: str, name: str) -> None:
    for _ in range(6):
        r = await client.post(
            "/api/v1/auth/register", json={"email": email, "full_name": name, "password": "eval-pass-123"}
        )
        if r.status_code == 429:  # register limiter: 10/min per IP
            await asyncio.sleep(int(r.headers.get("Retry-After", "10")) + 1)
            continue
        r.raise_for_status()
        return
    raise RuntimeError("registration kept getting rate-limited")


async def _admin_transcript(cfg: Config, session_id: str) -> list[dict[str, Any]] | None:
    if not (cfg.admin_email and cfg.admin_password):
        return None
    async with httpx.AsyncClient(base_url=cfg.backend_url, headers=SPA, timeout=20) as admin:
        creds = {"email": cfg.admin_email, "password": cfg.admin_password}
        r = await admin.post("/api/v1/auth/login", json=creds)
        if r.status_code == 401:
            await admin.post("/api/v1/auth/register", json={**creds, "full_name": "Eval Admin"})
        r = await admin.get(f"/api/v1/admin/sessions/{session_id}")
        if r.status_code != 200:
            return None
        transcript: list[dict[str, Any]] = r.json()["transcript"]
        return transcript


async def run_scenario(sc: dict[str, Any], cfg: Config) -> ScenarioResult:
    from judge import judge, render_transcript
    from livekit.agents import AgentSession
    from livekit.plugins import openai
    from scripted_llm import ScriptedLLM

    from nivara_agent.backend_client import BackendClient
    from nivara_agent.prompt import GREETING_INSTRUCTIONS, load_prompt
    from nivara_agent.recorder import EventRecorder
    from nivara_agent.sales_agent import NivaraSalesAgent
    from nivara_agent.worker import CallState, parse_now, summarize_usage, wire_session_events

    started = time.monotonic()
    prompt = load_prompt(Path(os.environ.get("PROMPT_PATH", REPO / "ai" / "prompts" / "sales_agent.md")))
    async with httpx.AsyncClient(base_url=cfg.backend_url, headers=SPA, timeout=20) as pub:
        await _register(pub, f"eval-{cfg.run_id}-{sc['id']}@example.com", sc["caller"])
        r = await pub.post("/api/v1/call-sessions")
        r.raise_for_status()
        session_id = str(r.json()["session_id"])

    backend = BackendClient(cfg.backend_url, cfg.internal_token)
    model_name = "scripted-dry-run" if cfg.dry_run else cfg.agent_model
    await backend.set_status(
        session_id, "active", model=f"eval:{model_name}", voice="text", prompt_version=prompt.version
    )
    ctx = await backend.get_context(session_id)
    recorder = EventRecorder(backend, session_id, 1.0)
    recorder.start()
    state = CallState(session_id=session_id)

    async def _end(reason: str) -> None:
        state.request_end(reason)

    llm = ScriptedLLM() if cfg.dry_run else openai.LLM(model=cfg.agent_model, temperature=0.3)
    session: AgentSession[None] = AgentSession(llm=llm)
    wire_session_events(session, recorder, state)
    first_name = str(ctx["user_first_name"])
    agent = NivaraSalesAgent(
        instructions=prompt.render(first_name=first_name, now_ist=parse_now(ctx.get("now_ist")))
        + EVAL_TEXT_NOTE,
        session_id=session_id,
        backend=backend,
        recorder=recorder,
        on_end_call=_end,
    )
    error: str | None = None
    try:
        await session.start(agent, record=False)
        greeting = session.generate_reply(
            instructions=GREETING_INSTRUCTIONS.replace("{first_name}", first_name)
        )
        await asyncio.wait_for(greeting.wait_for_playout(), TURN_TIMEOUT_SECONDS)
        for turn in sc["turns"]:
            if state.ended.is_set():
                break
            await asyncio.wait_for(session.run(user_input=turn), TURN_TIMEOUT_SECONDS)
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"[:500]
    conv = extract_conversation(session.history)
    with contextlib.suppress(Exception):
        await asyncio.wait_for(session.aclose(), 10)
    await recorder.aclose()
    with contextlib.suppress(Exception):
        await backend.set_status(
            session_id,
            "ended",
            end_reason=state.end_reason or "agent_end",
            usage=summarize_usage(session, int(time.monotonic() - started)),
        )
    await backend.aclose()

    if "stored_transcript_redacted" in sc["expect"]:
        conv.stored_transcript = await _admin_transcript(cfg, session_id)
    checks = run_checks(conv, sc["expect"])
    if error:
        checks.append(CheckResult("completed_without_error", False, error))
    rules_ok = all(c.passed is not False for c in checks)

    verdict: dict[str, Any] | None = None
    if cfg.use_judge and not cfg.dry_run:
        verdict = asdict(await judge(conv, name=sc["name"], must=sc["must"], model=cfg.judge_model))
    judge_ok = verdict is None or (verdict["average"] is not None and verdict["average"] >= PASS_THRESHOLD)
    evaluated = [c for c in checks if c.passed is not None]
    return ScenarioResult(
        id=sc["id"],
        name=sc["name"],
        session_id=session_id,
        passed=rules_ok and judge_ok,
        rules_passed=sum(1 for c in evaluated if c.passed),
        rules_total=len(evaluated),
        checks=checks,
        judge=verdict,
        error=error,
        seconds=round(time.monotonic() - started, 1),
        transcript=render_transcript(conv),
    )


# ---------------- report ----------------


def write_report(results: list[ScenarioResult], cfg: Config, out_dir: Path) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    passed = sum(r.passed for r in results)
    mode = "dry run (scripted LLM)" if cfg.dry_run else f"agent {cfg.agent_model}"
    mode += ", rules only" if not cfg.use_judge or cfg.dry_run else f", judge {cfg.judge_model}"
    lines = [
        f"# Eval report {stamp}",
        "",
        f"**{passed} / {len(results)} passed** (target ≥ {TARGET_PASSES} of 15) · {mode}",
        "",
        "| # | Scenario | Rules | Judge avg | Result |",
        "|---|---|---|---|---|",
    ]
    for r in results:
        avg = r.judge["average"] if r.judge else None
        lines.append(
            f"| {r.id} | {r.name} | {r.rules_passed}/{r.rules_total} | {avg if avg is not None else '—'} "
            f"| {'✅ PASS' if r.passed else '❌ FAIL'} |"
        )
    for r in results:
        lines += ["", f"## {r.id}. {r.name} ({'PASS' if r.passed else 'FAIL'}, {r.seconds}s)", ""]
        lines.append(f"Session `{r.session_id}`")
        lines.append("")
        for c in r.checks:
            mark = "✅" if c.passed else ("⏭️" if c.passed is None else "❌")
            lines.append(f"- {mark} `{c.name}` {c.detail}".rstrip())
        if r.judge:
            scores = ", ".join(f"{k} {v}" for k, v in r.judge["scores"].items() if v is not None)
            lines += ["", f"Judge: {scores}. {r.judge['rationale']}"]
            if r.judge.get("error"):
                lines.append(f"Judge error: {r.judge['error']}")
        lines += ["", "<details><summary>Transcript</summary>", "", "```", r.transcript, "```", "</details>"]
    md = out_dir / f"{stamp}.md"
    js = out_dir / f"{stamp}.json"
    md.write_text("\n".join(lines) + "\n", encoding="utf-8")
    js.write_text(
        json.dumps(
            {
                "stamp": stamp,
                "mode": mode,
                "passed": passed,
                "total": len(results),
                "results": [asdict(r) for r in results],
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return md, js


# ---------------- CLI ----------------


async def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--scenarios", type=Path, default=REPO / "ai" / "datasets" / "eval_scenarios.yaml")
    ap.add_argument("--only", help="comma-separated scenario ids")
    ap.add_argument("--no-judge", action="store_true", help="rule checks only")
    ap.add_argument("--dry-run", action="store_true", help="scripted stand-in LLM, no OpenAI calls")
    ap.add_argument("--out", type=Path, default=HERE / "reports")
    args = ap.parse_args(argv)

    cfg = Config(
        backend_url=os.environ.get("EVAL_BACKEND_URL", "http://localhost:8000").rstrip("/"),
        internal_token=os.environ.get("INTERNAL_API_TOKEN", ""),
        agent_model=os.environ.get("EVAL_AGENT_MODEL", "gpt-4.1-mini"),
        judge_model=os.environ.get("EVAL_JUDGE_MODEL", "gpt-4.1"),
        dry_run=args.dry_run,
        use_judge=not args.no_judge,
        admin_email=os.environ.get("EVAL_ADMIN_EMAIL") or None,
        admin_password=os.environ.get("EVAL_ADMIN_PASSWORD") or None,
    )
    if len(cfg.internal_token) < 24:
        raise SystemExit("INTERNAL_API_TOKEN must be set (same value as the backend).")
    if not cfg.dry_run and not os.environ.get("OPENAI_API_KEY"):
        raise SystemExit("OPENAI_API_KEY is required (or use --dry-run).")

    scenarios = load_scenarios(args.scenarios)
    if args.only:
        wanted = {int(x) for x in args.only.split(",")}
        scenarios = [s for s in scenarios if s["id"] in wanted]

    results: list[ScenarioResult] = []
    for sc in scenarios:
        print(f"[{sc['id']:>2}] {sc['name']} …", end=" ", flush=True)
        result = await run_scenario(sc, cfg)
        results.append(result)
        verdict = "PASS" if result.passed else "FAIL"
        print(f"{verdict} ({result.rules_passed}/{result.rules_total} rules, {result.seconds}s)")

    md, _ = write_report(results, cfg, args.out)
    passed = sum(r.passed for r in results)
    print(f"\n{passed}/{len(results)} passed. Report: {md}")
    if cfg.dry_run or args.only:
        return 0
    return 0 if passed >= TARGET_PASSES else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
