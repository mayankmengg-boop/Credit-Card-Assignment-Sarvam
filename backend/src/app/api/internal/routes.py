"""Agent-worker API (/internal/v1). Authenticated by X-Internal-Token; never called by the browser."""

import uuid

from fastapi import APIRouter, Depends, Response

from app.api.deps import DB, require_internal
from app.integrations.embeddings import get_embedder
from app.schemas import (
    AgentSessionContext,
    CallSessionSummary,
    CardList,
    EligibilityCheckRequest,
    EligibilityResult,
    EventBatch,
    EventBatchResult,
    KbSearchRequest,
    KbSearchResult,
    LeadCreate,
    LeadCreated,
    NeedsProfileIn,
    NeedsProfileOut,
    RecommendationRequest,
    RecommendationResult,
    SessionStatusUpdate,
)
from app.services import call_session_service as sessions
from app.services import catalog_service, kb_service, lead_service, profile_service

router = APIRouter(tags=["internal"], dependencies=[Depends(require_internal)])


@router.get("/sessions/{session_id}/context", response_model=AgentSessionContext)
async def session_context(session_id: uuid.UUID, db: DB) -> AgentSessionContext:
    return await sessions.get_agent_context(db, session_id)


@router.post("/sessions/{session_id}/status", response_model=CallSessionSummary)
async def session_status(session_id: uuid.UUID, body: SessionStatusUpdate, db: DB) -> CallSessionSummary:
    return CallSessionSummary.model_validate(await sessions.apply_status_update(db, session_id, body))


@router.post("/sessions/{session_id}/events", status_code=202, response_model=EventBatchResult)
async def session_events(session_id: uuid.UUID, body: EventBatch, db: DB) -> EventBatchResult:
    return await sessions.append_events(db, session_id, body)


@router.post("/kb/search", response_model=KbSearchResult)
async def kb_search(body: KbSearchRequest, db: DB) -> KbSearchResult:
    return await kb_service.search(db, get_embedder(), body)


# ---------------- S2: catalog, profile, recommendation, eligibility ----------------


@router.get("/cards", response_model=CardList)
async def internal_cards(db: DB) -> CardList:
    return CardList(items=await catalog_service.list_active(db))


@router.patch("/sessions/{session_id}/profile", response_model=NeedsProfileOut)
async def session_profile(session_id: uuid.UUID, body: NeedsProfileIn, db: DB) -> NeedsProfileOut:
    return await profile_service.merge_profile(db, session_id, body)


@router.post("/sessions/{session_id}/recommendations", response_model=RecommendationResult)
async def session_recommendations(
    session_id: uuid.UUID, db: DB, body: RecommendationRequest | None = None
) -> RecommendationResult:
    return await profile_service.recommend(db, session_id, body.priority if body else None)


@router.post("/sessions/{session_id}/eligibility", response_model=EligibilityResult)
async def session_eligibility(
    session_id: uuid.UUID, body: EligibilityCheckRequest, db: DB
) -> EligibilityResult:
    return await profile_service.check_eligibility(db, session_id, body.card_slug)


# ---------------- S3: leads ----------------


@router.post("/sessions/{session_id}/leads", status_code=201, response_model=LeadCreated)
async def session_lead(session_id: uuid.UUID, body: LeadCreate, response: Response, db: DB) -> LeadCreated:
    result = await lead_service.create_or_update(db, session_id, body)
    if result.outcome == "updated":
        response.status_code = 200
    return result
