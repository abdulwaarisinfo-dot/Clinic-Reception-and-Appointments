from fastapi import APIRouter, Depends, Request

from app.deps import get_database, origin
from app.models import Leave
from app.security import require_admin
from app.services import catalog, leaves
from app.templating import page

router = APIRouter(prefix="/leaves", dependencies=[Depends(require_admin)])


@router.get("")
async def leaves_page(request: Request, db=Depends(get_database)):
    doctors = [{"id": d.id, "name": d.name} for d in await catalog.list_doctors(db, active_only=True)]
    return await page(request, "leaves.html", db, "leaves", leaves=await leaves.list_leaves(db), doctors=doctors)


@router.post("", status_code=201)
async def create_leave(request: Request, body: Leave, db=Depends(get_database)):
    saved, affected = await leaves.add_leave(db, body, origin=origin(request))
    return {**saved.model_dump(mode="json"), "affected_count": len(affected)}


@router.delete("/{leave_id}")
async def delete_leave(request: Request, leave_id: str, db=Depends(get_database)):
    await leaves.remove_leave(db, leave_id, origin=origin(request))
    return {"ok": True}
