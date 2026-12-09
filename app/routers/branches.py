from fastapi import APIRouter, Depends, Request

from app.deps import get_database, origin
from app.models import Branch
from app.security import require_admin
from app.services import catalog
from app.services.realtime import manager
from app.templating import page

router = APIRouter(prefix="/branches", dependencies=[Depends(require_admin)])


@router.get("")
async def branches_page(request: Request, db=Depends(get_database)):
    branches = [b.model_dump(mode="json") for b in await catalog.list_branches(db)]
    return await page(request, "branches.html", db, "branches", branches=branches)


@router.post("", status_code=201)
async def create_branch(request: Request, body: Branch, db=Depends(get_database)):
    saved = await catalog.save_branch(db, body)
    await manager.broadcast("branch.changed", {"id": saved.id, "origin": origin(request)})
    return saved.model_dump(mode="json")


@router.put("/{branch_id}")
async def update_branch(request: Request, branch_id: str, body: Branch, db=Depends(get_database)):
    saved = await catalog.save_branch(db, body, branch_id)
    await manager.broadcast("branch.changed", {"id": saved.id, "origin": origin(request)})
    return saved.model_dump(mode="json")
