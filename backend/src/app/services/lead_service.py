"""Lead capture (agent-facing) and lead administration (admin-facing). FR-LEAD, FR-ADMIN-1..3."""

import uuid
from datetime import UTC, datetime

import structlog
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import AppError
from app.models import OPEN_LEAD_STATUSES, CallSession, CardProduct, Lead, NeedsProfile, User
from app.schemas import LeadCreate, LeadCreated, LeadOut, LeadUpdate, TimeWindow
from app.services import catalog_service, lead_rules
from app.services.call_session_service import get_writable_session
from app.services.redaction import redact_text

log = structlog.get_logger()
_MAX_INSERT_ATTEMPTS = 4


def _next_steps(lead: Lead) -> str:
    if lead.lead_type == "callback" and lead.callback_start and lead.callback_end:
        start = lead.callback_start.astimezone(lead_rules.IST)
        end = lead.callback_end.astimezone(lead_rules.IST)
        return (
            f"A Nivara advisor will call {lead_rules.mask_phone(lead.phone_e164)} on "
            f"{start:%A %d %B} between {start:%H:%M} and {end:%H:%M} IST."
        )
    return (
        f"A Nivara advisor will call {lead_rules.mask_phone(lead.phone_e164)} within 2 working days "
        "to complete the application."
    )


def _window_error(body: LeadCreate, now: datetime) -> AppError | None:
    w = body.callback_window
    if body.lead_type != "callback" or w is None:
        return None
    problems = lead_rules.window_problems(w.start, w.end, now)
    if not problems:
        return None
    suggestions = lead_rules.suggest_windows(w.start, w.end - w.start, now)
    return AppError(
        422,
        "invalid_callback_window",
        "That time doesn't work: " + "; ".join(problems) + ". Offer one of suggested_windows (IST).",
        extra={
            "suggested_windows": [
                {"start": s.start.isoformat(), "end": s.end.isoformat()} for s in suggestions
            ]
        },
    )


async def create_or_update(db: AsyncSession, session_id: uuid.UUID, body: LeadCreate) -> LeadCreated:
    """Invariants 6–9. Returns outcome=updated when an open lead of the same type and card exists."""
    session = await get_writable_session(db, session_id)
    now = datetime.now(UTC)

    if not body.consent_confirmed:
        raise AppError(
            422,
            "consent_required",
            "The caller has not agreed to be contacted. Ask for consent; without a clear yes, no lead.",
        )
    phone = lead_rules.normalize_phone(body.phone)
    if phone is None:
        raise AppError(
            422,
            "invalid_phone",
            "That is not a valid Indian mobile number (10 digits starting 6–9). Ask the caller again.",
            errors=[{"field": "phone", "message": "Must be a valid Indian mobile number"}],
        )
    card_slug = body.card_slug or None
    if card_slug:
        await catalog_service.get_active(db, card_slug, status=422)
    window_error = _window_error(body, now)
    if window_error:
        raise window_error

    user = await db.get(User, session.user_id)
    assert user is not None
    profile = await db.get(NeedsProfile, session_id)
    window = body.callback_window if body.lead_type == "callback" else None
    fields = {
        "session_id": session_id,
        "full_name": redact_text(body.full_name),
        "phone_e164": phone,
        "email": (body.email or user.email).lower(),
        "city": redact_text(body.city),
        "employment_type": profile.employment_type if profile else None,
        "annual_income_inr": profile.annual_income_inr if profile else None,
        "callback_start": window.start if window else None,
        "callback_end": window.end if window else None,
        "consent_contact": True,
        "consent_text_version": get_settings().consent_text_version,
        "consent_captured_at": now,
        "summary": redact_text(body.summary),
    }

    for _ in range(_MAX_INSERT_ATTEMPTS):
        existing = await db.scalar(
            select(Lead).where(
                Lead.user_id == user.id,
                Lead.lead_type == body.lead_type,
                func.coalesce(Lead.card_slug, "") == (card_slug or ""),
                Lead.status.in_(OPEN_LEAD_STATUSES),
            )
        )
        if existing is not None:  # FR-LEAD-6 dedupe
            for key, value in fields.items():
                setattr(existing, key, value)
            existing.updated_at = now
            await db.commit()
            log.info("lead_updated", lead_id=str(existing.id), reference=existing.reference)
            return _created(existing, "updated")

        lead = Lead(
            id=uuid.uuid4(),
            reference=lead_rules.new_reference(),
            user_id=user.id,
            lead_type=body.lead_type,
            card_slug=card_slug,
            status="new",
            created_at=now,
            updated_at=now,
            **fields,
        )
        db.add(lead)
        try:
            await db.commit()
        except IntegrityError:  # reference collision, or a concurrent create won the open-lead index
            await db.rollback()
            continue
        log.info(
            "lead_created",
            lead_id=str(lead.id),
            reference=lead.reference,
            lead_type=lead.lead_type,
            card=card_slug,
            phone=lead_rules.mask_phone(phone),
        )
        return _created(lead, "created")
    raise AppError(503, "service_unavailable", "Could not save the lead. Try again.")


def _created(lead: Lead, outcome: str) -> LeadCreated:
    return LeadCreated(
        id=lead.id,
        reference=lead.reference,
        outcome=outcome,
        status=lead.status,
        lead_type=lead.lead_type,
        next_steps=_next_steps(lead),
    )


# ---------------- admin ----------------


async def _to_out(db: AsyncSession, lead: Lead) -> LeadOut:
    user_email = await db.scalar(select(User.email).where(User.id == lead.user_id))
    card_name = (
        await db.scalar(select(CardProduct.name).where(CardProduct.slug == lead.card_slug))
        if lead.card_slug
        else None
    )
    transcript_available = False
    if lead.session_id:
        purged = await db.scalar(
            select(CallSession.transcript_purged_at).where(CallSession.id == lead.session_id)
        )
        transcript_available = purged is None
    window = (
        TimeWindow(start=lead.callback_start, end=lead.callback_end)
        if lead.callback_start and lead.callback_end
        else None
    )
    return LeadOut(
        id=lead.id,
        reference=lead.reference,
        user_id=lead.user_id,
        user_email=user_email,
        session_id=lead.session_id,
        session_transcript_available=transcript_available,
        lead_type=lead.lead_type,
        card_slug=lead.card_slug,
        card_name=card_name,
        full_name=lead.full_name,
        phone_e164=lead.phone_e164,
        email=lead.email,
        city=lead.city,
        employment_type=lead.employment_type,
        annual_income_inr=lead.annual_income_inr,
        callback_window=window,
        consent_contact=lead.consent_contact,
        consent_text_version=lead.consent_text_version,
        consent_captured_at=lead.consent_captured_at,
        summary=lead.summary,
        status=lead.status,
        admin_notes=lead.admin_notes,
        created_at=lead.created_at,
        updated_at=lead.updated_at,
        status_changed_at=lead.status_changed_at,
    )


async def list_leads(
    db: AsyncSession,
    *,
    page: int,
    page_size: int,
    status: str | None = None,
    lead_type: str | None = None,
    card_slug: str | None = None,
    created_from: datetime | None = None,
    created_to: datetime | None = None,
    q: str | None = None,
) -> tuple[int, list[LeadOut]]:
    conds = []
    if status:
        conds.append(Lead.status == status)
    if lead_type:
        conds.append(Lead.lead_type == lead_type)
    if card_slug:
        conds.append(Lead.card_slug == card_slug)
    if created_from:
        conds.append(Lead.created_at >= created_from)
    if created_to:
        conds.append(Lead.created_at < created_to)
    if q:
        term = q.strip()
        digits = "".join(ch for ch in term if ch.isdigit())
        like = f"%{term.replace('%', '').replace('_', '')}%"
        match = Lead.full_name.ilike(like) | Lead.reference.ilike(like)
        if len(digits) >= 2:
            match = match | Lead.phone_e164.contains(digits)
        conds.append(match)
    total = await db.scalar(select(func.count()).select_from(Lead).where(*conds))
    rows = await db.scalars(
        select(Lead)
        .where(*conds)
        .order_by(Lead.created_at.desc(), Lead.id)
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    return int(total or 0), [await _to_out(db, r) for r in rows]


async def _get(db: AsyncSession, lead_id: uuid.UUID) -> Lead:
    lead = await db.get(Lead, lead_id)
    if lead is None:
        raise AppError(404, "not_found", "Lead not found.")
    return lead


async def get_lead(db: AsyncSession, lead_id: uuid.UUID) -> LeadOut:
    return await _to_out(db, await _get(db, lead_id))


async def update_lead(db: AsyncSession, lead_id: uuid.UUID, upd: LeadUpdate, admin: User) -> LeadOut:
    lead = await _get(db, lead_id)
    now = datetime.now(UTC)
    if upd.status is not None and upd.status != lead.status:
        if not lead_rules.can_transition(lead.status, upd.status):
            raise AppError(
                409,
                "invalid_status_transition",
                f"Cannot move a lead from {lead.status} to {upd.status}.",
                extra={"allowed": sorted(lead_rules.LEAD_TRANSITIONS.get(lead.status, ()))},
            )
        log.info("lead_status", lead_id=str(lead.id), old=lead.status, new=upd.status, by=str(admin.id))
        lead.status = upd.status
        lead.status_changed_at = now
    if "admin_notes" in upd.model_fields_set:
        lead.admin_notes = redact_text(upd.admin_notes) if upd.admin_notes else None
    lead.updated_at = now
    await db.commit()
    return await _to_out(db, lead)
