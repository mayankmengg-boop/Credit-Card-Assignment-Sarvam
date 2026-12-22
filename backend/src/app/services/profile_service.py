"""Needs profile, recommendation and eligibility for a call session (agent-facing)."""

import uuid
from datetime import UTC, datetime

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import NeedsProfile
from app.schemas import EligibilityResult, NeedsProfileIn, NeedsProfileOut, RecommendationResult
from app.services import catalog_service, eligibility, recommendation
from app.services.call_session_service import get_writable_session
from app.services.redaction import redact_text

log = structlog.get_logger()


async def get_profile(db: AsyncSession, session_id: uuid.UUID) -> NeedsProfileOut:
    row = await db.get(NeedsProfile, session_id)
    return NeedsProfileOut.model_validate(row) if row else NeedsProfileOut()


async def merge_profile(db: AsyncSession, session_id: uuid.UUID, patch: NeedsProfileIn) -> NeedsProfileOut:
    await get_writable_session(db, session_id)
    changes = patch.model_dump(exclude_unset=True)
    if "city" in changes and changes["city"]:
        changes["city"] = redact_text(changes["city"])
    if "primary_goal" in changes and changes["primary_goal"]:
        changes["primary_goal"] = redact_text(changes["primary_goal"])
    row = await db.get(NeedsProfile, session_id)
    if row is None:
        row = NeedsProfile(session_id=session_id)
        db.add(row)
    for key, value in changes.items():
        setattr(row, key, value)
    row.updated_at = datetime.now(UTC)
    await db.commit()
    await db.refresh(row)
    log.info("profile_updated", session_id=str(session_id), fields=sorted(changes))
    return NeedsProfileOut.model_validate(row)


async def recommend(db: AsyncSession, session_id: uuid.UUID, priority: str | None) -> RecommendationResult:
    session = await get_writable_session(db, session_id)
    result = recommendation.recommend(
        await catalog_service.list_active(db), await get_profile(db, session_id), priority
    )
    if result.items:
        session.recommended_card_slug = result.items[0].slug
        await db.commit()
    return result


async def check_eligibility(db: AsyncSession, session_id: uuid.UUID, card_slug: str) -> EligibilityResult:
    await get_writable_session(db, session_id)
    card = await catalog_service.get_active(db, card_slug, status=422)
    catalog = await catalog_service.list_active(db)
    return eligibility.evaluate_with_alternatives(card, catalog, await get_profile(db, session_id))
