import uuid
from typing import Annotated

from fastapi import APIRouter, Query

from app.api.deps import DB, CurrentUser
from app.schemas import CallSessionCreated, CallSessionSummary, Page
from app.services import call_session_service as svc

router = APIRouter(prefix="/call-sessions", tags=["call-sessions"])


@router.post("", status_code=201, response_model=CallSessionCreated)
async def create_call_session(user: CurrentUser, db: DB) -> CallSessionCreated:
    return await svc.create_session(db, user)


@router.get("", response_model=Page[CallSessionSummary])
async def list_my_sessions(
    user: CurrentUser,
    db: DB,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> Page[CallSessionSummary]:
    total, rows = await svc.list_user_sessions(db, user.id, page, page_size)
    return Page(
        page=page,
        page_size=page_size,
        total=total,
        items=[CallSessionSummary.model_validate(r) for r in rows],
    )


@router.post("/{session_id}/end", response_model=CallSessionSummary)
async def end_call_session(session_id: uuid.UUID, user: CurrentUser, db: DB) -> CallSessionSummary:
    session = await svc.end_session_by_user(db, session_id, user.id)
    return CallSessionSummary.model_validate(session)
