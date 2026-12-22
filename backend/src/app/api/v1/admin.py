"""Admin area (/api/v1/admin). Every route needs role=admin (FR-AUTH-5): 401 signed out, 403 otherwise."""

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.api.deps import DB, AdminUser, require_admin
from app.schemas import (
    AdminSessionDetail,
    AdminSessionRow,
    AdminStats,
    AdminUserRow,
    LeadOut,
    LeadStatus,
    LeadType,
    LeadUpdate,
    Page,
    SessionStatus,
)
from app.services import admin_service, lead_service

router = APIRouter(prefix="/admin", tags=["admin"], dependencies=[Depends(require_admin)])

PageNo = Annotated[int, Query(ge=1)]
PageSize = Annotated[int, Query(ge=1, le=100)]
Search = Annotated[str | None, Query(min_length=2, max_length=100)]


@router.get("/stats", response_model=AdminStats)
async def admin_stats(db: DB) -> AdminStats:
    return await admin_service.stats(db)


@router.get("/leads", response_model=Page[LeadOut])
async def admin_leads(
    db: DB,
    page: PageNo = 1,
    page_size: PageSize = 20,
    status: LeadStatus | None = None,
    lead_type: LeadType | None = None,
    card_slug: Annotated[str | None, Query(pattern=r"^[a-z0-9-]{2,40}$")] = None,
    created_from: datetime | None = None,
    created_to: datetime | None = None,
    q: Search = None,
) -> Page[LeadOut]:
    total, items = await lead_service.list_leads(
        db,
        page=page,
        page_size=page_size,
        status=status,
        lead_type=lead_type,
        card_slug=card_slug,
        created_from=created_from,
        created_to=created_to,
        q=q,
    )
    return Page(page=page, page_size=page_size, total=total, items=items)


@router.get("/leads/{lead_id}", response_model=LeadOut)
async def admin_lead(lead_id: uuid.UUID, db: DB) -> LeadOut:
    return await lead_service.get_lead(db, lead_id)


@router.patch("/leads/{lead_id}", response_model=LeadOut)
async def admin_update_lead(lead_id: uuid.UUID, body: LeadUpdate, admin: AdminUser, db: DB) -> LeadOut:
    return await lead_service.update_lead(db, lead_id, body, admin)


@router.get("/sessions", response_model=Page[AdminSessionRow])
async def admin_sessions(
    db: DB,
    page: PageNo = 1,
    page_size: PageSize = 20,
    status: SessionStatus | None = None,
    user_id: uuid.UUID | None = None,
    created_from: datetime | None = None,
    created_to: datetime | None = None,
) -> Page[AdminSessionRow]:
    total, items = await admin_service.list_sessions(
        db,
        page=page,
        page_size=page_size,
        status=status,
        user_id=user_id,
        created_from=created_from,
        created_to=created_to,
    )
    return Page(page=page, page_size=page_size, total=total, items=items)


@router.get("/sessions/{session_id}", response_model=AdminSessionDetail)
async def admin_session(session_id: uuid.UUID, db: DB) -> AdminSessionDetail:
    return await admin_service.session_detail(db, session_id)


@router.get("/users", response_model=Page[AdminUserRow])
async def admin_users(
    db: DB, page: PageNo = 1, page_size: PageSize = 20, q: Search = None
) -> Page[AdminUserRow]:
    total, items = await admin_service.list_users(db, page=page, page_size=page_size, q=q)
    return Page(page=page, page_size=page_size, total=total, items=items)
