from ..checks import FactCheck, rules_fact_check
from ..facts import TIME_RE, comparison_fields
from ..schemas import FACT_LIMIT, ExtractedFact, MaterialInput, PublicationType
from .base import MlError, MlResult
from .news_pipeline import config, sections, steps


def _call(action):
    try:
        return action()
    except Exception as error:
        raise MlError(f"Пайплайн недоступен: {error}") from error


def _fact_text(fact: dict, section) -> str:
    if fact.get("evidence"):
        return fact["evidence"]
    return "; ".join(fact[slot.name] for slot in section.slots if fact.get(slot.name))


def _structured(data: MaterialInput, section) -> list[dict]:
    raw = []
    for index, fact in enumerate(data.facts):
        fields = data.fact_fields[index] if index < len(data.fact_fields) else {}
        temporal_fields = "\n".join(fields.get(key, "") for key in ("when", "effective_from", "period"))
        dates = comparison_fields(temporal_fields).get("dates", "") or fields.get("dates", "")
        # Clock times are checked when stated; they are not required in every post.
        exact_values = list(dict.fromkeys(
            value.strip()
            for lines in (fields.get("exact_values", ""), dates, fields.get("quantities", ""))
            for value in lines.splitlines()
            if value.strip() and not TIME_RE.search(value)
        ))
        raw.append({**fields, "id": index + 1, "evidence": fact, "exact_values": exact_values})
    return steps.normalize_facts(raw, section)


def _instruction(data: MaterialInput, feedback: list[str]) -> str:
    lines = []
    if data.prompt_comment:
        lines.append(f"Комментарий редактора: {data.prompt_comment}")
    lines += [f"Правка редактора: {item}" for item in data.corrections]
    lines += [f"Замечание фактчека, исправить: {item}" for item in feedback]
    return "\n".join(lines)


def _verdict_issues(verdict: dict, missing: list[dict]) -> list[str]:
    issues = []
    for item in missing:
        comment = f" — {item['comment']}" if item["comment"] else ""
        issues.append(f"Не хватает данных: {item['slot']}{comment}")
    issues += [f"Добавлено без основания в фактах: {item}" for item in verdict["hallucinations"]["extra"]]
    issues += verdict["distortions"]["details"]
    return issues


class PipelineMlClient:
    """Клиент DeepSeek-пайплайна: классификация, факты, генерация, фактчек и заголовки."""

    provider = "pipeline"

    def __init__(self):
        self.model = config.MODEL

    def classify(self, text: str) -> PublicationType:
        return _call(lambda: steps.step1_classify(text)["section"])

    def extract_facts(self, text: str, publication_type: PublicationType) -> list[ExtractedFact]:
        section = sections.SECTION_BY_ID[publication_type]
        extracted = _call(lambda: steps.step2_extract_facts(text, section))
        facts = []
        for fact in extracted["facts"]:
            summary = _fact_text(fact, section)
            if summary:
                fields = {slot.name: fact[slot.name] for slot in section.slots if fact.get(slot.name)}
                if fact.get("exact_values"):
                    fields["exact_values"] = "\n".join(fact["exact_values"])
                facts.append(ExtractedFact(text=summary, fields=fields))
        return facts[:FACT_LIMIT]

    def generate(self, data: MaterialInput, feedback: list[str]) -> MlResult:
        section = sections.SECTION_BY_ID[data.publication_type]
        facts = _structured(data, section)
        instruction = _instruction(data, feedback)

        def run():
            text = steps.step3_generate_post(facts, instruction, section, section.subtypes[0]).strip()
            return text, steps.step5_generate_titles(text, section)

        text, titles = _call(run)
        if not text:
            raise MlError("Модель вернула пустой текст публикации")
        return MlResult(title_variants=titles or [data.facts[0][:100]], text=text, model=self.model)

    def judge(self, data: MaterialInput, texts: list[str]) -> FactCheck:
        section = sections.SECTION_BY_ID[data.publication_type]
        facts = _structured(data, section)
        unavailable = steps.missing_required_slots(facts, section)
        verdict = _call(lambda: steps.step4_factcheck(
            facts, "\n\n".join(texts), section, unavailable_slots=unavailable,
        ))
        if config.CHECK_EXACT_VALUES:
            absent = steps.check_exact_values(facts, texts[-1])
            if absent:
                verdict = steps.apply_exact_values_to_verdict(verdict, absent)
        missing = [item for item in verdict["completeness"]["missing"] if item["slot"] not in unavailable]
        passed = not missing and verdict["hallucinations"]["ok"] and verdict["distortions"]["ok"]
        facts_for_rules = [*data.facts, *(value for fact in facts for key, value in fact.items()
                           if key not in {"exact_values", "id", "evidence"})]
        numbers = rules_fact_check(facts_for_rules, data.source_text, texts)
        issues = _verdict_issues(verdict, missing) + numbers.issues
        if not issues and not passed:
            issues.append(verdict["feedback"] or "Фактчек не пройден")
        return FactCheck(passed=passed and numbers.passed, issues=issues, checker="model")
