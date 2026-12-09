from fastapi import APIRouter, Depends, Request

from app.deps import get_database
from app.security import require_admin
from app.services import stats
from app.templating import page

router = APIRouter(dependencies=[Depends(require_admin)])


@router.get("/")
async def overview_page(request: Request, db=Depends(get_database)):
    return await page(request, "overview.html", db, "overview")


@router.get("/overview/data")
async def overview_data(branch_id: str | None = None, db=Depends(get_database)):
    return await stats.overview(db, branch_id or None)
