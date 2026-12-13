import io
import uuid
from datetime import datetime
from pathlib import Path

from docx import Document
from fastapi import HTTPException
from sqlalchemy import update
from sqlalchemy.orm import Session

from .checks import FactCheck, check_output, find_pii, rules_fact_check
from .facts import expand_saved_facts
from .ml import MlClient, MlError, MlResult
from .models import Material, MaterialVersion, now
from .schemas import SOURCE_LIMIT, ManualVersionIn, MaterialInput, MaterialOut, Preparation, VersionOut

MAX_ATTEMPTS = 3
UPLOAD_LIMIT = 5 * 1024 * 1024
PHOTO_SIGNATURES = {".jpg": b"\xff\xd8\xff", ".png": b"\x89PNG\r\n\x1a\n"}


def latest_version(material: Material) -> MaterialVersion | None:
    return material.versions[-1] if material.versions else None


def find_material(db: Session, material_id: int) -> Material:
    material = db.get(Material, material_id)
    if material is None:
        raise HTTPException(404, "Материал не найден")
    return material


def lock_version(db: Session, material_id: int, expected: int) -> Material:
    # SQLite has no SELECT FOR UPDATE. Acquire the write lock before reading
    # the current version/status, and hold it until the operation commits.
    result = db.execute(update(Material).where(Material.id == material_id).values(status=Material.status))
    if not result.rowcount:
        raise HTTPException(404, "Материал не найден")
    db.expire_all()
    material = db.get(Material, material_id)
    if latest_version(material).id != expected:
        raise HTTPException(409, "У материала появилась новая версия. Откройте её для проверки.")
    return material


def ensure_editable(material: Material) -> None:
    if material.status == "published":
        raise HTTPException(409, "Опубликованную новость нельзя изменять")


def ensure_no_pii(texts: list[str]) -> None:
    found = find_pii(texts)
    if found:
        raise HTTPException(422, f"Уберите персональные данные: {', '.join(found)}")


def is_ready(version: MaterialVersion | None) -> bool:
    if version is None or version.source == "preparation" or not version.fact_check:
        return False
    return version.fact_check["passed"] and not any(warning["code"] == "pii" for warning in version.warnings)


def _title_from(source_text: str) -> str:
    return source_text.splitlines()[0][:120]


def _judge(ml: MlClient, data: MaterialInput, titles: list[str], text: str) -> FactCheck:
    texts = [*titles, text]
    try:
        return ml.judge(data, texts)
    except MlError:
        return rules_fact_check(data.facts, data.source_text, texts)


def _fact_check_json(check: FactCheck, attempts: int) -> dict:
    return {"passed": check.passed, "issues": check.issues, "checker": check.checker, "attempts": attempts}


def _generate_checked(ml: MlClient, data: MaterialInput) -> tuple[MlResult, FactCheck, int]:
    """Агентская петля: генерация и фактчек, при провале — повтор с замечаниями фактчека."""
    feedback: list[str] = []
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            result = ml.generate(data, feedback)
        except MlError as error:
            raise HTTPException(502, str(error)) from error
        check = _judge(ml, data, result.title_variants, result.text)
        if check.passed:
            return result, check, attempt
        feedback = check.issues
    return result, check, MAX_ATTEMPTS


def _set_status(material: Material, version: MaterialVersion) -> None:
    material.status = "draft" if is_ready(version) else "needs_revision"
    material.publish_at = None
    material.updated_at = now()


def save_preparation(db: Session, data: Preparation, material: Material | None = None) -> Material:
    if not data.source_text:
        raise HTTPException(422, "Введите исходный текст")
    ensure_no_pii([data.source_text, data.prompt_comment, *data.facts,
                   *(value for fields in data.fact_fields for value in fields.values())])
    snapshot = data.model_dump()
    if material is None:
        material = Material(publication_type=data.publication_type, title=_title_from(data.source_text), status="draft")
        material.versions.append(MaterialVersion(
            number=1, source="preparation", input_snapshot=snapshot, title_variants=[], selected_title=None,
            text="", warnings=[], fact_check=None, model="",
        ))
    else:
        current = latest_version(material)
        if current.source != "preparation":
            raise HTTPException(409, "Проект публикации уже создан")
        current.input_snapshot = snapshot
    material.publication_type = data.publication_type
    material.title = _title_from(data.source_text)
    material.updated_at = now()
    db.add(material)
    db.commit()
    return material


def generate(db: Session, ml: MlClient, material_id: int, expected: int, data: MaterialInput) -> Material:
    material = find_material(db, material_id)
    current = latest_version(material)
    if current.id != expected:
        raise HTTPException(409, "У материала появилась новая версия. Откройте её для проверки.")
    ensure_editable(material)
    if not data.source_text:
        raise HTTPException(422, "Введите исходный текст")
    ensure_no_pii([data.source_text, data.prompt_comment, *data.facts, *data.corrections,
                   *(value for fields in data.fact_fields for value in fields.values())])
    db.rollback()  # Do not hold a read transaction during the model request.
    result, check, attempts = _generate_checked(ml, data)
    material = lock_version(db, material_id, expected)
    current = latest_version(material)
    selected = result.title_variants[0] if result.title_variants else data.facts[0][:120]
    version = MaterialVersion(
        number=current.number + 1,
        source="generated",
        input_snapshot=data.model_dump(),
        title_variants=result.title_variants,
        selected_title=selected,
        text=result.text,
        warnings=check_output(result.title_variants, result.text),
        fact_check=_fact_check_json(check, attempts),
        model=result.model,
    )
    material.versions.append(version)
    material.title = selected
    material.publication_type = data.publication_type
    _set_status(material, version)
    db.commit()
    return material


def save_manual_version(db: Session, ml: MlClient, material: Material, payload: ManualVersionIn) -> None:
    ensure_editable(material)
    current = latest_version(material)
    if current.source == "preparation":
        raise HTTPException(409, "Сначала подготовьте проект публикации")
    source = MaterialInput(**expand_saved_facts(current.input_snapshot))
    check = _judge(ml, source, [payload.selected_title], payload.text)
    version = MaterialVersion(
        number=current.number + 1,
        source="manual",
        input_snapshot=current.input_snapshot,
        title_variants=current.title_variants,
        selected_title=payload.selected_title,
        text=payload.text,
        warnings=check_output(current.title_variants, payload.text, payload.selected_title),
        fact_check=_fact_check_json(check, 1),
        model=current.model,
    )
    material.versions.append(version)
    material.title = payload.selected_title
    _set_status(material, version)
    db.commit()


def submit(db: Session, material: Material, publish_at: datetime | None) -> None:
    ensure_editable(material)
    current = latest_version(material)
    if current.source == "preparation":
        raise HTTPException(409, "Сначала подготовьте проект публикации")
    if not is_ready(current):
        raise HTTPException(409, "Публикацию можно добавить только после успешного фактчека без персональных данных")
    if publish_at is not None and publish_at.tzinfo is not None:
        publish_at = publish_at.astimezone().replace(tzinfo=None)
    if publish_at is not None and publish_at <= now():
        raise HTTPException(422, "Дата публикации должна быть в будущем")
    material.publish_at = publish_at
    material.status = "scheduled" if publish_at else "ready"
    material.updated_at = now()
    db.commit()


def publish(db: Session, material: Material) -> None:
    if material.status not in ("ready", "scheduled"):
        raise HTTPException(409, "Опубликовать можно только подготовленную публикацию")
    material.status = "published"
    material.published_at = now()
    material.updated_at = now()
    db.commit()


def delete(db: Session, material: Material, uploads_dir: Path) -> None:
    photo = material.photo_path
    db.delete(material)
    db.commit()
    if photo:
        (uploads_dir / photo).unlink(missing_ok=True)


def _photo_extension(content: bytes) -> str:
    for extension, signature in PHOTO_SIGNATURES.items():
        if content.startswith(signature):
            return extension
    raise HTTPException(422, "Поддерживаются только изображения JPG и PNG")


def save_photo(db: Session, material: Material, uploads_dir: Path, content: bytes, filename: str) -> None:
    ensure_editable(material)
    if len(content) > UPLOAD_LIMIT:
        raise HTTPException(422, "Фото больше 5 МБ")
    extension = _photo_extension(content)
    _remove_photo(material, uploads_dir)
    uploads_dir.mkdir(parents=True, exist_ok=True)
    stored = f"{uuid.uuid4().hex}{extension}"
    (uploads_dir / stored).write_bytes(content)
    material.photo_path = stored
    material.photo_name = Path(filename).name[:255]
    material.updated_at = now()
    db.commit()


def delete_photo(db: Session, material: Material, uploads_dir: Path) -> None:
    ensure_editable(material)
    _remove_photo(material, uploads_dir)
    material.photo_path = None
    material.photo_name = None
    material.updated_at = now()
    db.commit()


def _remove_photo(material: Material, uploads_dir: Path) -> None:
    if material.photo_path:
        (uploads_dir / material.photo_path).unlink(missing_ok=True)


def extract_upload_text(filename: str, content: bytes) -> str:
    if len(content) > UPLOAD_LIMIT:
        raise HTTPException(422, "Файл больше 5 МБ")
    suffix = Path(filename).suffix.lower()
    if suffix == ".txt":
        text = _decode_txt(content)
    elif suffix == ".docx":
        text = _read_docx(content)
    else:
        raise HTTPException(422, "Поддерживаются файлы .txt и .docx")
    text = text.strip()
    if not text:
        raise HTTPException(422, "Файл не содержит текста")
    if len(text) > SOURCE_LIMIT:
        raise HTTPException(422, f"Текст длиннее {SOURCE_LIMIT} символов")
    return text


def _decode_txt(content: bytes) -> str:
    for encoding in ("utf-8-sig", "cp1251"):
        try:
            return content.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise HTTPException(422, "Не удалось прочитать текст файла, сохраните его в кодировке UTF-8")


def _read_docx(content: bytes) -> str:
    try:
        document = Document(io.BytesIO(content))
    except Exception as error:
        raise HTTPException(422, "Не удалось прочитать файл .docx") from error
    return "\n".join(paragraph.text for paragraph in document.paragraphs)


def matches(material: Material, needle: str) -> bool:
    version = latest_version(material)
    haystack = f"{material.title} {version.text if version else ''}".lower()
    return needle in haystack


def to_material_out(material: Material) -> MaterialOut:
    current = latest_version(material)
    preparing = current is not None and current.source == "preparation"
    snapshot = expand_saved_facts(current.input_snapshot) if current else {}
    return MaterialOut(
        id=material.id,
        title=material.title,
        publication_type=material.publication_type,
        status=material.status,
        created_at=material.created_at,
        updated_at=material.updated_at,
        publish_at=material.publish_at,
        published_at=material.published_at,
        photo_name=material.photo_name,
        input=MaterialInput(**snapshot) if current and not preparing else None,
        preparation=Preparation(**snapshot) if preparing else None,
        latest_version=VersionOut.model_validate(current) if current else None,
    )
