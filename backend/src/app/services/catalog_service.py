from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.models import CardProduct
from app.schemas import CardOut


async def list_active(db: AsyncSession) -> list[CardOut]:
    rows = await db.scalars(
        select(CardProduct)
        .where(CardProduct.is_active)
        .order_by(CardProduct.annual_fee_inr, CardProduct.slug)
    )
    return [CardOut.model_validate(r) for r in rows]


async def get_active(db: AsyncSession, slug: str, *, status: int = 404) -> CardOut:
    """404 for the public API; the internal API passes 422 so the agent can recover (unknown_card)."""
    card = await db.get(CardProduct, slug)
    if card is None or not card.is_active:
        if status == 422:
            raise AppError(422, "unknown_card", f"No active card with slug '{slug}'.")
        raise AppError(404, "not_found", "Card not found.")
    return CardOut.model_validate(card)
