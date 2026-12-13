from collections.abc import Iterator
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, File, Header, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import services
from .checks import find_pii
from .classify import suggest_publication_type
from .facts import extract_facts, fact_cards
from .ml import MlClient, MlError
from .models import Material
from .schemas import (
    FACT_LIMIT,
    ExtractedFact,
    FactsExtractIn,
    FactsExtractOut,
    ManualVersionIn,
    MaterialInput,
    MaterialOut,
    Preparation,
    PublicationType,
    SubmitIn,
)

router = APIRouter(prefix="/api")


def get_db(request: Request) -> Iterator[Session]:
    db: Session = request.app.state.session_factory()
    try:
        yield db
    finally:
        db.close()


def get_ml(request: Request) -> MlClient:
    return request.app.state.ml


def get_uploads_dir(request: Request) -> Path:
    return request.app.state.uploads_dir


DbSession = Annotated[Session, Depends(get_db)]
Ml = Annotated[MlClient, Depends(get_ml)]
UploadsDir = Annotated[Path, Depends(get_uploads_dir)]
VersionId = Annotated[int, Header(alias="X-Version-Id", gt=0)]


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/ml/health")
def ml_health(ml: Ml) -> dict[str, str]:
    return {"provider": ml.provider, "model": ml.model}


def _suggest_type(ml: MlClient, text: str) -> tuple[PublicationType, str]:
    try:
        return ml.classify(text), "model"
    except MlError:
        return suggest_publication_type(text), "rules"


def _extract_candidates(
    ml: MlClient, text: str, publication_type: PublicationType,
) -> tuple[list[str] | list[ExtractedFact], str]:
    try:
        facts = ml.extract_facts(text, publication_type)
    except MlError:
        facts = []
    if facts:
        return facts, "model"
    return extract_facts(text), "rules"


@router.post("/facts/extract", response_model=FactsExtractOut)
def extract(payload: FactsExtractIn, ml: Ml) -> FactsExtractOut:
    found = find_pii([payload.text])
    if found:
        raise HTTPException(
            422,
            f"В тексте найдены персональные данные: {', '.join(found)}. Уберите их, прежде чем выделять факты.",
        )
    publication_type, type_source = _suggest_type(ml, payload.text)
    facts, source = _extract_candidates(ml, payload.text, publication_type)
    candidates = {}
    for fact in facts:
        entry = ExtractedFact(text=fact) if isinstance(fact, str) else fact
        for candidate in fact_cards(entry, payload.text, keep_all=len(facts) == 1):
            key = " ".join(candidate.text.casefold().rstrip(".").split())
            previous = candidates.get(key)
            if previous is None or len(candidate.fields) > len(previous.fields):
                candidates[key] = candidate
    return FactsExtractOut(
        facts=list(candidates.values())[:FACT_LIMIT],
        source=source,
        publication_type=publication_type,
        type_source=type_source,
    )


@router.post("/uploads/text")
def upload_text(file: UploadFile = File(...)) -> dict[str, str]:
    content = file.file.read(services.UPLOAD_LIMIT + 1)
    return {"text": services.extract_upload_text(file.filename or "", content)}


@router.get("/materials", response_model=list[MaterialOut])
def list_materials(db: DbSession, status: str | None = None, q: str = ""):
    materials = db.scalars(select(Material).order_by(Material.updated_at.desc())).all()
    needle = q.strip().lower()
    return [
        services.to_material_out(material)
        for material in materials
        if (status is None or material.status == status) and (not needle or services.matches(material, needle))
    ]


@router.post("/preparations", response_model=MaterialOut, status_code=201)
def create_preparation(data: Preparation, db: DbSession):
    return services.to_material_out(services.save_preparation(db, data))


@router.put("/materials/{material_id}/preparation", response_model=MaterialOut)
def update_preparation(material_id: int, version: VersionId, data: Preparation, db: DbSession):
    material = services.lock_version(db, material_id, version)
    return services.to_material_out(services.save_preparation(db, data, material))


@router.get("/materials/{material_id}", response_model=MaterialOut)
def get_material(material_id: int, db: DbSession):
    return services.to_material_out(services.find_material(db, material_id))


@router.post("/materials/{material_id}/regenerate", response_model=MaterialOut)
def regenerate(material_id: int, version: VersionId, data: MaterialInput, db: DbSession, ml: Ml):
    return services.to_material_out(services.generate(db, ml, material_id, version, data))


@router.post("/materials/{material_id}/versions", response_model=MaterialOut)
def save_version(material_id: int, version: VersionId, payload: ManualVersionIn, db: DbSession, ml: Ml):
    material = services.lock_version(db, material_id, version)
    services.save_manual_version(db, ml, material, payload)
    return services.to_material_out(material)


@router.post("/materials/{material_id}/submit", response_model=MaterialOut)
def submit(material_id: int, version: VersionId, db: DbSession, payload: SubmitIn | None = None):
    material = services.lock_version(db, material_id, version)
    services.submit(db, material, payload.publish_at if payload else None)
    return services.to_material_out(material)


@router.post("/materials/{material_id}/publish", response_model=MaterialOut)
def publish(material_id: int, version: VersionId, db: DbSession):
    material = services.lock_version(db, material_id, version)
    services.publish(db, material)
    return services.to_material_out(material)


@router.delete("/materials/{material_id}", status_code=204)
def delete_material(material_id: int, db: DbSession, uploads_dir: UploadsDir):
    services.delete(db, services.find_material(db, material_id), uploads_dir)
    return Response(status_code=204)


@router.get("/materials/{material_id}/photo")
def get_photo(material_id: int, db: DbSession, uploads_dir: UploadsDir):
    material = services.find_material(db, material_id)
    if not material.photo_path or not (uploads_dir / material.photo_path).is_file():
        raise HTTPException(404, "Фото не прикреплено")
    return FileResponse(uploads_dir / material.photo_path)


@router.put("/materials/{material_id}/photo", response_model=MaterialOut)
def upload_photo(material_id: int, version: VersionId, db: DbSession, uploads_dir: UploadsDir,
                 file: UploadFile = File(...)):
    material = services.lock_version(db, material_id, version)
    content = file.file.read(services.UPLOAD_LIMIT + 1)
    services.save_photo(db, material, uploads_dir, content, file.filename or "photo")
    return services.to_material_out(material)


@router.delete("/materials/{material_id}/photo", response_model=MaterialOut)
def remove_photo(material_id: int, version: VersionId, db: DbSession, uploads_dir: UploadsDir):
    material = services.lock_version(db, material_id, version)
    services.delete_photo(db, material, uploads_dir)
    return services.to_material_out(material)
