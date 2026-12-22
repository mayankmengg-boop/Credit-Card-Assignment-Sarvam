"""Idempotent seed of reference data from ai/datasets/*.yaml (docs/database/data-model.md).

Run: `python -m app.services.seed`. Rows are upserted only when their content hash changes; articles are
(re-)embedded when new, changed, or embedded with a different model. Items removed from the YAML are
deactivated (cards) or deleted (articles).
"""

import asyncio
import hashlib
import json
from pathlib import Path
from typing import Any

import structlog
import yaml
from sqlalchemy import delete, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.db import get_sessionmaker
from app.core.errors import AppError
from app.core.logging import configure_logging
from app.integrations.embeddings import Embedder, get_embedder
from app.models import CardProduct, KnowledgeArticle

log = structlog.get_logger()


def _hash(obj: Any) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def load_yaml(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as f:
        data = yaml.safe_load(f)
    if not isinstance(data, dict):
        raise ValueError(f"{path} must contain a mapping")
    return data


async def seed_cards(db: AsyncSession, cards: list[dict[str, Any]]) -> int:
    for c in cards:
        row = {**c, "content_hash": _hash(c), "is_active": True}
        stmt = pg_insert(CardProduct).values(row)
        stmt = stmt.on_conflict_do_update(
            index_elements=["slug"],
            set_={k: stmt.excluded[k] for k in row if k != "slug"},
            where=or_(
                CardProduct.content_hash != stmt.excluded.content_hash, CardProduct.is_active.is_(False)
            ),
        )
        await db.execute(stmt)
    slugs = [c["slug"] for c in cards]
    await db.execute(update(CardProduct).where(CardProduct.slug.not_in(slugs)).values(is_active=False))
    return len(cards)


async def seed_articles(db: AsyncSession, articles: list[dict[str, Any]]) -> int:
    for a in articles:
        h = _hash({"q": a["question"], "a": a["answer"], "c": a.get("card_slug"), "cat": a["category"]})
        row = {
            "id": a["id"],
            "category": a["category"],
            "card_slug": a.get("card_slug"),
            "question": a["question"],
            "answer": a["answer"],
            "content_hash": h,
        }
        stmt = pg_insert(KnowledgeArticle).values(row)
        stmt = stmt.on_conflict_do_update(
            index_elements=["id"],
            # content changed → clear the embedding so it is regenerated below
            set_={
                **{k: stmt.excluded[k] for k in row if k != "id"},
                "embedding": None,
                "embedding_model": None,
            },
            where=KnowledgeArticle.content_hash != stmt.excluded.content_hash,
        )
        await db.execute(stmt)
    ids = [a["id"] for a in articles]
    await db.execute(delete(KnowledgeArticle).where(KnowledgeArticle.id.not_in(ids)))
    return len(articles)


async def embed_missing(db: AsyncSession, embedder: Embedder, batch_size: int = 64) -> int:
    pending = list(
        await db.scalars(
            select(KnowledgeArticle).where(
                or_(
                    KnowledgeArticle.embedding.is_(None),
                    KnowledgeArticle.embedding_model != embedder.model_name,
                )
            )
        )
    )
    for i in range(0, len(pending), batch_size):
        chunk = pending[i : i + batch_size]
        vectors = await embedder.embed([f"{a.question}\n{a.answer}" for a in chunk])
        for article, vec in zip(chunk, vectors, strict=True):
            article.embedding = vec
            article.embedding_model = embedder.model_name
    return len(pending)


async def run_seed(db: AsyncSession, datasets_dir: Path, embedder: Embedder | None) -> dict[str, int]:
    cards = load_yaml(datasets_dir / "cards.yaml")["cards"]
    articles = load_yaml(datasets_dir / "knowledge_base.yaml")["articles"]
    result = {
        "cards": await seed_cards(db, cards),
        "articles": await seed_articles(db, articles),
        "embedded": 0,
    }
    await db.commit()
    if embedder is not None:
        result["embedded"] = await embed_missing(db, embedder)
        await db.commit()
    return result


async def main() -> None:
    s = get_settings()
    configure_logging(s.log_level)
    try:
        embedder: Embedder | None = get_embedder()
    except AppError:
        embedder = None
        log.warning("seed_without_embeddings", reason="OPENAI_API_KEY missing; KB search will return nothing")
    async with get_sessionmaker()() as db:
        try:
            result = await run_seed(db, s.datasets_dir, embedder)
        except AppError:
            log.warning("seed_embedding_failed", reason="embedding API error; retry on next start")
            await db.rollback()
            result = await run_seed(db, s.datasets_dir, None)
    log.info("seed_complete", **result)


if __name__ == "__main__":
    asyncio.run(main())
