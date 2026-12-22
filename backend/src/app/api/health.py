from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy import func, select, text

from app.api.deps import DB
from app.core.errors import problem_response
from app.models import CardProduct, KnowledgeArticle

router = APIRouter(tags=["health"])
VERSION = "0.1.0"


@router.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok", "version": VERSION}


@router.get("/readyz", response_model=None)
async def readyz(request: Request, db: DB) -> dict[str, Any] | JSONResponse:
    try:
        await db.execute(text("SELECT 1"))
        cards = await db.scalar(select(func.count()).select_from(CardProduct).where(CardProduct.is_active))
        total = await db.scalar(select(func.count()).select_from(KnowledgeArticle))
        embedded = await db.scalar(
            select(func.count()).select_from(KnowledgeArticle).where(KnowledgeArticle.embedding.is_not(None))
        )
    except Exception:
        return problem_response(
            request, 503, "service_unavailable", "Database not reachable or not migrated."
        )
    if not cards:
        return problem_response(request, 503, "service_unavailable", "Reference data not seeded.")
    status = "ok" if total and embedded == total else "degraded"
    return {
        "status": status,
        "version": VERSION,
        "cards": cards,
        "kb_articles": total,
        "kb_embedded": embedded,
    }
