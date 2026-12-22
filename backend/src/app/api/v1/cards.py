from fastapi import APIRouter, Path

from app.api.deps import DB, CurrentUser
from app.schemas import CardList, CardOut
from app.services import catalog_service

router = APIRouter(prefix="/cards", tags=["cards"])


@router.get("", response_model=CardList)
async def list_cards(_: CurrentUser, db: DB) -> CardList:
    return CardList(items=await catalog_service.list_active(db))


@router.get("/{slug}", response_model=CardOut)
async def get_card(_: CurrentUser, db: DB, slug: str = Path(pattern=r"^[a-z0-9-]{2,40}$")) -> CardOut:
    return await catalog_service.get_active(db, slug)
