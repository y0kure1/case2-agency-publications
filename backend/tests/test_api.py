import io
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import pytest
from docx import Document
from fastapi.testclient import TestClient

from app.checks import FactCheck, rules_fact_check
from app.classify import suggest_publication_type
from app.config import Settings
from app.facts import extract_facts
from app.main import create_app
from app.ml import MlError, MlResult

SOURCE_TEXT = (
    "В Агентстве прошло совещание с председателями судебных участков. "
    "Совещание состоялось 12 марта 2026 года, в нём приняли участие 25 человек."
)
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64
ISSUE = "Дата «1 января 2030» не найдена в фактах и исходном тексте"


@pytest.fixture
def client(tmp_path):
    settings = Settings(
        ml_mode="pipeline",
        database_url=f"sqlite:///{(tmp_path / 'test.db').as_posix()}",
        frontend_dist=tmp_path / "dist",
        uploads_dir=tmp_path / "uploads",
    )
    with TestClient(create_app(settings)) as test_client:
        test_client.app.state.ml = FakeMl()
        yield test_client


def path(material_id):
    return f"/api/materials/{material_id}"


def headers_for(client, material_id):
    current = client.get(path(material_id)).json()
    return {"X-Version-Id": str(current["latest_version"]["id"])}


def prepare(client, text=SOURCE_TEXT):
    facts = [fact["text"] for fact in client.post("/api/facts/extract", json={"text": text}).json()["facts"]]
    response = client.post("/api/preparations", json={"publication_type": "people_events", "source_text": text, "facts": facts})
    assert response.status_code == 201, response.text
    return response.json()


def generate(client, material_id, corrections=()):
    current = client.get(path(material_id)).json()
    source = current["preparation"] or current["input"]
    previous = current["input"]["corrections"] if current["input"] else []
    body = {
        "publication_type": source["publication_type"],
        "source_text": source["source_text"],
        "prompt_comment": source["prompt_comment"],
        "facts": source["facts"],
        "fact_fields": source["fact_fields"],
        "corrections": [*previous, *corrections],
    }
    response = client.post(f"{path(material_id)}/regenerate", json=body, headers=headers_for(client, material_id))
    assert response.status_code == 200, response.text
    return response.json()


def generated(client):
    return generate(client, prepare(client)["id"])


class FakeMl:
    """Тестовый клиент: классификация и фактчек по правилам, генерация из фактов."""

    provider = "fake"
    model = "fake-model"

    def classify(self, text):
        return suggest_publication_type(text)

    def extract_facts(self, text, publication_type):
        return extract_facts(text)

    def generate(self, data, feedback):
        facts = [fact.rstrip(".") for fact in data.facts]
        titles = [facts[0][:90], f"Агентство: {facts[-1][:80]}", f"Итоги: {facts[-1][:80]}"]
        return MlResult(title_variants=titles, text=" ".join(f"{fact}." for fact in facts), model=self.model)

    def judge(self, data, texts):
        return rules_fact_check(data.facts, data.source_text, texts)


class FailingMl:
    provider = "failing"
    model = "failing"

    def generate(self, data, feedback):
        raise MlError("недоступен")

    def judge(self, data, texts):
        raise MlError("недоступен")

    def extract_facts(self, text, publication_type):
        raise MlError("недоступен")

    def classify(self, text):
        raise MlError("недоступен")


class StrictMl(FakeMl):
    def __init__(self):
        self.feedback_calls: list[list[str]] = []

    def generate(self, data, feedback):
        self.feedback_calls.append(list(feedback))
        return super().generate(data, feedback)

    def judge(self, data, texts):
        return FactCheck(passed=False, issues=[ISSUE], checker="model")


def test_extract_suggests_publication_type_and_marks_verbatim_facts(client):
    body = client.post("/api/facts/extract", json={"text": SOURCE_TEXT}).json()
    assert body["source"] == "model"
    assert body["publication_type"] == "people_events"
    assert body["type_source"] == "model"
    assert body["facts"]
    assert all(fact["verbatim"] for fact in body["facts"])


def test_analytics_text_gets_analytics_publication_type(client):
    text = "Рассмотрено 312 тысяч дел, рост на 4,2 процента по сравнению с прошлым годом."
    assert client.post("/api/facts/extract", json={"text": text}).json()["publication_type"] == "analytics"


def test_extract_blocks_personal_data_before_model(client):
    text = "Ответственный: Иванов, телефон +7 913 123-45-67, мероприятие прошло успешно."
    response = client.post("/api/facts/extract", json={"text": text})
    assert response.status_code == 422
    assert "телефон" in response.json()["detail"]


def test_extract_falls_back_to_rules_when_model_fails(client):
    client.app.state.ml = FailingMl()
    body = client.post("/api/facts/extract", json={"text": SOURCE_TEXT}).json()
    assert body["source"] == "rules"
    assert body["type_source"] == "rules"
    assert any("12 марта 2026" in fact["text"] for fact in body["facts"])


def test_pii_in_preparation_is_rejected(client):
    response = client.post("/api/preparations", json={
        "publication_type": "people_events", "source_text": SOURCE_TEXT + " Контакт: +7 913 123-45-67", "facts": [],
    })
    assert response.status_code == 422
    assert client.get("/api/materials").json() == []


def test_generated_post_passes_check_and_is_scheduled_then_published(client):
    material = generated(client)
    material_id = material["id"]
    assert material["status"] == "draft"
    assert material["latest_version"]["number"] == 2
    assert material["latest_version"]["fact_check"]["passed"] is True

    future = (datetime.now() + timedelta(days=3)).replace(second=0, microsecond=0).isoformat()
    scheduled = client.post(f"{path(material_id)}/submit", json={"publish_at": future},
                            headers=headers_for(client, material_id)).json()
    assert scheduled["status"] == "scheduled"
    assert scheduled["publish_at"]

    published = client.post(f"{path(material_id)}/publish", headers=headers_for(client, material_id)).json()
    assert published["status"] == "published"
    assert published["published_at"]

    archive = client.get("/api/materials", params={"status": "published", "q": "совещан"}).json()
    assert [item["id"] for item in archive] == [material_id]
    assert client.post(f"{path(material_id)}/versions", json={"selected_title": "Заголовок", "text": "Текст."},
                       headers=headers_for(client, material_id)).status_code == 409


def test_submit_without_date_marks_ready_and_rejects_past_date(client):
    material_id = generated(client)["id"]
    past = (datetime.now() - timedelta(days=1)).isoformat()
    assert client.post(f"{path(material_id)}/submit", json={"publish_at": past},
                       headers=headers_for(client, material_id)).status_code == 422
    ready = client.post(f"{path(material_id)}/submit", json={"publish_at": None},
                        headers=headers_for(client, material_id)).json()
    assert ready["status"] == "ready"


def test_failed_fact_check_retries_with_feedback_then_needs_revision(client):
    ml = StrictMl()
    client.app.state.ml = ml
    material = generated(client)
    assert material["status"] == "needs_revision"
    assert material["latest_version"]["fact_check"]["attempts"] == 3
    assert material["latest_version"]["fact_check"]["passed"] is False
    assert ml.feedback_calls == [[], [ISSUE], [ISSUE]]
    assert client.post(f"{path(material['id'])}/submit", json={},
                       headers=headers_for(client, material["id"])).status_code == 409


def test_manual_edit_is_rechecked_against_sources(client):
    material_id = generated(client)["id"]
    wrong = client.post(f"{path(material_id)}/versions", headers=headers_for(client, material_id), json={
        "selected_title": "Совещание", "text": "Совещание состоялось 12 марта 2026 года. Участие приняли 40 человек.",
    }).json()
    assert wrong["latest_version"]["source"] == "manual"
    assert wrong["status"] == "needs_revision"

    fixed = client.post(f"{path(material_id)}/versions", headers=headers_for(client, material_id), json={
        "selected_title": "Совещание", "text": "Совещание состоялось 12 марта 2026 года. В нём приняли участие 25 человек.",
    }).json()
    assert fixed["status"] == "draft"


def test_personal_data_in_manual_text_blocks_submit(client):
    material_id = generated(client)["id"]
    edited = client.post(f"{path(material_id)}/versions", headers=headers_for(client, material_id), json={
        "selected_title": "Совещание",
        "text": "Совещание состоялось 12 марта 2026 года, в нём приняли участие 25 человек. Контакт: ivanov@mirsud.ru",
    }).json()
    assert "pii" in [warning["code"] for warning in edited["latest_version"]["warnings"]]
    assert edited["status"] == "needs_revision"
    assert client.post(f"{path(material_id)}/submit", json={},
                       headers=headers_for(client, material_id)).status_code == 409


def test_corrections_accumulate_across_regenerations(client):
    material_id = generated(client)["id"]
    generate(client, material_id, corrections=["Убрать вводное предложение"])
    second = generate(client, material_id, corrections=["Указать место проведения"])
    assert second["input"]["corrections"] == ["Убрать вводное предложение", "Указать место проведения"]
    assert second["latest_version"]["number"] == 4


def test_personal_data_in_correction_blocks_regeneration(client):
    material_id = prepare(client)["id"]
    response = client.post(f"{path(material_id)}/regenerate", headers=headers_for(client, material_id), json={
        "publication_type": "people_events", "source_text": SOURCE_TEXT, "facts": ["Совещание состоялось 12 марта 2026 года."],
        "corrections": ["Позвонить +7 913 123-45-67"],
    })
    assert response.status_code == 422


def test_preparation_can_be_edited_and_converted_in_place(client):
    draft = prepare(client)
    material_id = draft["id"]
    headers = headers_for(client, material_id)
    facts = draft["preparation"]["facts"][:1]
    fields = [{"what": "Совещание"}]
    updated = client.put(f"{path(material_id)}/preparation", headers=headers, json={
        "publication_type": "official_info", "source_text": SOURCE_TEXT, "prompt_comment": "Коротко", "facts": facts,
        "fact_fields": fields,
    }).json()
    assert updated["id"] == material_id
    assert updated["preparation"]["facts"] == facts
    assert updated["preparation"]["fact_fields"] == fields
    assert updated["latest_version"]["id"] == int(headers["X-Version-Id"])

    result = generate(client, material_id)
    assert result["preparation"] is None
    assert result["input"]["publication_type"] == "official_info"
    assert result["input"]["prompt_comment"] == "Коротко"
    assert result["input"]["fact_fields"] == fields
    assert len(client.get("/api/materials").json()) == 1


def test_saved_whole_source_fact_is_split_on_preparation_and_editor_pages(client):
    text = (
        "12 марта 2026 года в Красноярске прошёл семинар. "
        "Следующая встреча состоится 9 апреля 2026 года в Ачинске."
    )
    data = {"publication_type": "people_events", "source_text": text, "facts": [text]}
    draft = client.post("/api/preparations", json=data).json()
    url = path(draft["id"])
    expected = [{"dates": "12 марта 2026 года"}, {"dates": "9 апреля 2026 года"}]
    assert client.get(url).json()["preparation"]["fact_fields"] == expected

    generated = client.post(f"{url}/regenerate", json=data, headers=headers_for(client, draft["id"]))
    generated.raise_for_status()
    assert client.get(url).json()["input"]["fact_fields"] == expected


def test_stale_editor_cannot_save_over_new_version(client):
    material_id = generated(client)["id"]
    stale = headers_for(client, material_id)
    generate(client, material_id)
    response = client.post(f"{path(material_id)}/versions", headers=stale,
                           json={"selected_title": "Заголовок", "text": "Новый текст"})
    assert response.status_code == 409


def test_two_writers_cannot_both_replace_the_same_version(client):
    material_id = generated(client)["id"]
    headers = headers_for(client, material_id)

    def save(number):
        return client.post(f"{path(material_id)}/versions", headers=headers,
                           json={"selected_title": str(number), "text": "Исправленный текст"}).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(save, [1, 2])) == [200, 409]


def test_upload_accepts_txt_and_docx_and_rejects_other_formats(client):
    txt = client.post("/api/uploads/text", files={"file": ("news.txt", SOURCE_TEXT.encode("utf-8"), "text/plain")})
    assert txt.status_code == 200
    assert txt.json()["text"] == SOURCE_TEXT

    buffer = io.BytesIO()
    document = Document()
    document.add_paragraph(SOURCE_TEXT)
    document.save(buffer)
    docx = client.post("/api/uploads/text", files={"file": ("news.docx", buffer.getvalue(), "application/octet-stream")})
    assert docx.json()["text"] == SOURCE_TEXT

    pdf = client.post("/api/uploads/text", files={"file": ("news.pdf", b"%PDF-1.4", "application/pdf")})
    assert pdf.status_code == 422


def test_photo_is_attached_served_and_removed(client):
    material_id = generated(client)["id"]
    uploaded = client.put(f"{path(material_id)}/photo", headers=headers_for(client, material_id),
                          files={"file": ("cover.png", PNG, "image/png")})
    assert uploaded.status_code == 200
    assert uploaded.json()["photo_name"] == "cover.png"
    served = client.get(f"{path(material_id)}/photo")
    assert served.status_code == 200
    assert served.content == PNG

    fake = client.put(f"{path(material_id)}/photo", headers=headers_for(client, material_id),
                      files={"file": ("cover.png", b"not an image", "image/png")})
    assert fake.status_code == 422

    removed = client.delete(f"{path(material_id)}/photo", headers=headers_for(client, material_id)).json()
    assert removed["photo_name"] is None
    assert client.get(f"{path(material_id)}/photo").status_code == 404


def test_delete_removes_material(client):
    material_id = prepare(client)["id"]
    assert client.delete(path(material_id)).status_code == 204
    assert client.get(path(material_id)).status_code == 404


def test_unknown_material_returns_404(client):
    assert client.get("/api/materials/999").status_code == 404
