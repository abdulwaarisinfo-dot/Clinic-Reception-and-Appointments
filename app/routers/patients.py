from fastapi import APIRouter, Depends, Request

from app.deps import get_database
from app.security import require_admin
from app.services import patients
from app.templating import page

router = APIRouter(prefix="/patients", dependencies=[Depends(require_admin)])


@router.get("")
async def patients_page(request: Request, db=Depends(get_database)):
    return await page(request, "patients.html", db, "patients", patients=await patients.list_patients(db))


@router.get("/lookup")
async def lookup(phone: str, db=Depends(get_database)):
    p = await patients.lookup_by_phone(db, phone)
    return {"found": p is not None, "patient": p.model_dump(mode="json") if p else None}


@router.get("/{patient_id}")
async def detail(patient_id: str, db=Depends(get_database)):
    return await patients.history(db, patient_id)
