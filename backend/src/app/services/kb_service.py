from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.integrations.embeddings import Embedder
from app.models import KnowledgeArticle
from app.schemas import KbItem, KbSearchRequest, KbSearchResult
from app.services.redaction import redact_text


async def search(db: AsyncSession, embedder: Embedder, req: KbSearchRequest) -> KbSearchResult:
    """Cosine search over embedded articles. Items below KB_MIN_SCORE are dropped (FR-AGENT-7)."""
    # Redact first: the query text goes to the embeddings provider (docs/security.md).
    [vector] = await embedder.embed([redact_text(req.query)])
    distance = KnowledgeArticle.embedding.cosine_distance(vector)
    stmt = (
        select(KnowledgeArticle, (1 - distance).label("score"))
        .where(
            KnowledgeArticle.embedding.is_not(None), KnowledgeArticle.embedding_model == embedder.model_name
        )
        .order_by(distance)
        .limit(req.top_k)
    )
    if req.card_slug:
        stmt = stmt.where(
            or_(KnowledgeArticle.card_slug.is_(None), KnowledgeArticle.card_slug == req.card_slug)
        )
    rows = (await db.execute(stmt)).all()
    threshold = get_settings().kb_min_score
    items = [
        KbItem(
            id=a.id,
            category=a.category,
            card_slug=a.card_slug,
            question=a.question,
            answer=a.answer,
            score=round(float(score), 4),
        )
        for a, score in rows
        if float(score) >= threshold
    ]
    return KbSearchResult(items=items, below_threshold=not items)
