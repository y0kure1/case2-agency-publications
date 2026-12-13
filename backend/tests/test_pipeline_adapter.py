from unittest import mock

import pytest

from app.ml import MlError
from app.ml.pipeline import PipelineMlClient
from app.api import extract
from app.schemas import FactsExtractIn, MaterialInput

DATA = MaterialInput(
    publication_type="people_events",
    source_text="Совещание состоялось 12 марта 2026 года, в нём приняли участие 25 человек.",
    facts=["Совещание состоялось 12 марта 2026 года.", "В нём приняли участие 25 человек."],
    corrections=["Убрать вводное предложение"],
)

PASSED_VERDICT = {
    "passed": True,
    "completeness": {"ok": True, "missing": []},
    "hallucinations": {"ok": True, "extra": []},
    "distortions": {"ok": True, "details": []},
    "feedback": "",
}


def test_judge_passes_when_model_and_numbers_match():
    with mock.patch("app.ml.news_pipeline.steps.step4_factcheck", return_value=PASSED_VERDICT):
        check = PipelineMlClient().judge(DATA, ["Заголовок", "Совещание состоялось 12 марта 2026 года, участие 25 человек."])
    assert check.passed is True
    assert check.checker == "model"


def test_judge_ignores_required_slots_that_are_unavailable_in_source():
    verdict = {**PASSED_VERDICT, "passed": False, "completeness": {"ok": False, "missing": [{"slot": "when", "comment": ""}]}}
    with mock.patch("app.ml.news_pipeline.steps.step4_factcheck", return_value=verdict):
        check = PipelineMlClient().judge(DATA, ["Заголовок", "Совещание состоялось 12 марта 2026 года, участие 25 человек."])
    assert check.passed is True


def test_judge_fails_on_number_missing_from_source_even_if_model_passes():
    with mock.patch("app.ml.news_pipeline.steps.step4_factcheck", return_value=PASSED_VERDICT):
        check = PipelineMlClient().judge(DATA, ["Заголовок", "Совещание собрало 40 человек."])
    assert check.passed is False
    assert any("40" in issue for issue in check.issues)


def test_judge_reports_model_hallucinations_as_issues():
    verdict = {**PASSED_VERDICT, "passed": False, "hallucinations": {"ok": False, "extra": ["оценка без основания"]}}
    with mock.patch("app.ml.news_pipeline.steps.step4_factcheck", return_value=verdict):
        check = PipelineMlClient().judge(DATA, ["Заголовок", "Текст."])
    assert check.passed is False
    assert "оценка без основания" in " ".join(check.issues)


def test_judge_wraps_pipeline_errors():
    with mock.patch("app.ml.news_pipeline.steps.step4_factcheck", side_effect=RuntimeError("сеть")):
        with pytest.raises(MlError):
            PipelineMlClient().judge(DATA, ["Заголовок", "Текст."])


def test_extract_facts_uses_evidence_or_slot_values():
    raw = {
        "subtype": "event",
        "instruction": "",
        "facts": [
            {
                "evidence": "Совещание состоялось 12 марта 2026 года.",
                "when": "12 марта 2026 года",
                "exact_values": ["12 марта 2026 года"],
            },
            {"evidence": "", "when": "12 марта", "what": "совещание"},
        ],
    }
    with mock.patch("app.ml.news_pipeline.steps.step2_extract_facts", return_value=raw):
        facts = PipelineMlClient().extract_facts("текст", "people_events")
    assert [fact.text for fact in facts] == ["Совещание состоялось 12 марта 2026 года.", "12 марта; совещание"]
    assert facts[0].fields["exact_values"] == "12 марта 2026 года"
    assert facts[1].fields == {"when": "12 марта", "what": "совещание"}


def test_judge_checks_confirmed_counts_even_if_the_model_passes():
    data = DATA.model_copy(update={"fact_fields": [{}, {"quantities": "25"}]})
    with mock.patch("app.ml.news_pipeline.steps.step4_factcheck", return_value=PASSED_VERDICT):
        check = PipelineMlClient().judge(data, ["Совещание состоялось 12 марта 2026 года. Участвовало 250 человек."])
    assert not check.passed
    assert "В тексте не найдено точное значение: 25" in check.issues


def test_judge_allows_omitted_hours_but_rejects_an_incorrect_time():
    date = "12 марта 2026 года"
    text = f"Совещание состоялось {date} с 10:00 до 15:30."
    data = DATA.model_copy(update={
        "source_text": text,
        "facts": [text],
        "fact_fields": [{"when": date, "times": "10:00\n15:30", "exact_values": f"{date}\n10:00\n15:30"}],
    })
    with mock.patch("app.ml.news_pipeline.steps.step4_factcheck", return_value=PASSED_VERDICT):
        client = PipelineMlClient()
        assert client.judge(data, [f"Совещание состоялось {date}."]).passed
        incorrect = client.judge(data, [f"Совещание состоялось {date} в 15:45."])
        no_date = client.judge(data, ["Состоялось совещание."])

    assert not incorrect.passed
    assert "Время «15:45» не найдено в фактах и исходном тексте" in incorrect.issues
    assert not no_date.passed
    assert any(date in issue for issue in no_date.issues)


def test_extract_prefers_the_count_assigned_to_each_fact_over_shared_evidence():
    text = "11 сотрудников подтвердили соответствие должностям, а двое вошли в кадровый резерв."
    extracted = {"facts": [
        {"evidence": text, "count": "11 сотрудников", "exact_values": ["11"]},
        {"evidence": text, "count": "двое", "exact_values": ["двое"]},
    ]}
    with mock.patch("app.ml.news_pipeline.steps.step1_classify", return_value={"section": "people_events"}), \
            mock.patch("app.ml.news_pipeline.steps.step2_extract_facts", return_value=extracted):
        result = extract(FactsExtractIn(text=text), PipelineMlClient())
    assert [fact.fields["quantities"] for fact in result.facts] == ["11", "двое"]
    assert [fact.text for fact in result.facts] == [
        "11 сотрудников подтвердили соответствие должностям",
        "двое вошли в кадровый резерв.",
    ]
    assert all(fact.verbatim for fact in result.facts)


def test_extract_splits_evidence_only_into_a_date_and_two_results():
    text = (
        "20 октября 2026 года в Агентстве состоялась аттестация. "
        "11 сотрудников подтвердили соответствие должностям, а двое рекомендованы в кадровый резерв."
    )
    extracted = {"facts": [{"evidence": text}]}
    with mock.patch("app.ml.news_pipeline.steps.step1_classify", return_value={"section": "people_events"}), \
            mock.patch("app.ml.news_pipeline.steps.step2_extract_facts", return_value=extracted):
        result = extract(FactsExtractIn(text=text), PipelineMlClient())
    assert [fact.fields for fact in result.facts] == [
        {"dates": "20 октября 2026 года"},
        {"quantities": "11"},
        {"quantities": "двое"},
    ]
    assert all(fact.verbatim for fact in result.facts)


def test_extract_splits_one_model_fact_with_ambiguous_fields_and_a_long_quotation():
    text = (
        "12 марта 2026 года в Красноярске прошёл семинар. "
        "Семинар начался в 10:00, в нём приняли участие 38 человек. "
        "Сотрудники обработали 1 240 архивных дел. "
        "Следующую встречу запланировали на 9 апреля 2026 года в Ачинске."
    )
    extracted = {"facts": [{
        "evidence": text, "when": "12 марта 2026 года", "count": "38 человек",
        "exact_values": ["12 марта 2026 года", "38", "1 240", "9 апреля 2026 года"],
    }]}
    with mock.patch("app.ml.news_pipeline.steps.step1_classify", return_value={"section": "people_events"}), \
            mock.patch("app.ml.news_pipeline.steps.step2_extract_facts", return_value=extracted):
        result = extract(FactsExtractIn(text=text), PipelineMlClient())
    assert [fact.fields for fact in result.facts] == [
        {"dates": "12 марта 2026 года"},
        {"times": "10:00", "quantities": "38"},
        {"quantities": "1 240"},
        {"dates": "9 апреля 2026 года"},
    ]


def test_classify_returns_section_id():
    with mock.patch("app.ml.news_pipeline.steps.step1_classify", return_value={"section": "analytics", "notes": []}):
        assert PipelineMlClient().classify("текст") == "analytics"


def test_generate_passes_corrections_and_feedback_as_instruction():
    edited = DATA.model_copy(update={"fact_fields": [{"when": "12 марта 2026 года", "what": "Совещание"}]})
    with mock.patch("app.ml.news_pipeline.steps.step3_generate_post", return_value="Новый текст.") as generate_post, \
            mock.patch("app.ml.news_pipeline.steps.step5_generate_titles", return_value=["Заголовок публикации о совещании"]):
        result = PipelineMlClient().generate(edited, ["Дата не найдена в фактах"])
    assert generate_post.call_args.args[0][0]["what"] == "Совещание"
    instruction = generate_post.call_args.args[1]
    assert "Правка редактора: Убрать вводное предложение" in instruction
    assert "Дата не найдена в фактах" in instruction
    assert result.text == "Новый текст."
    assert result.title_variants == ["Заголовок публикации о совещании"]
