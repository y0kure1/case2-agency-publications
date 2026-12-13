import re
from collections import Counter
from dataclasses import dataclass

from .facts import TIME_RE

PII_PATTERNS: dict[str, re.Pattern[str]] = {
    "телефон": re.compile(r"(?<!\d)(?:\+7|8)[\s(-]*\d{3}[\s)-]*\d{3}[\s-]*\d{2}[\s-]*\d{2}(?!\d)"),
    "email": re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"),
    "серия и номер паспорта": re.compile(r"(?<!\d)\d{4}\s\d{6}(?!\d)"),
    "СНИЛС": re.compile(r"(?<!\d)\d{3}-\d{3}-\d{3}\s?\d{2}(?!\d)"),
}

EMOJI_RE = re.compile("[\U0001F300-\U0001FAFF\u2600-\u27BF]")
SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+|\n+")
NUMBER_RE = re.compile(r"\d+(?:[.,:/]\d+)*")
TITLE_LIMIT = 100
TITLE_COUNT = (3, 5)


@dataclass(frozen=True)
class FactCheck:
    passed: bool
    issues: list[str]
    checker: str


def _warning(code: str, message: str) -> dict[str, str]:
    return {"code": code, "message": message}


def find_pii(texts: list[str]) -> list[str]:
    joined = "\n".join(texts)
    return [label for label, pattern in PII_PATTERNS.items() if pattern.search(joined)]


def rules_fact_check(facts: list[str], source: str, texts: list[str], checker: str = "rules") -> FactCheck:
    """Проверяет числа, даты и указанное в публикации время по источникам."""
    reference = "\n".join([*facts, source])
    publication = "\n".join(texts)
    allowed = set(NUMBER_RE.findall(TIME_RE.sub(" ", reference)))
    issues = []
    for number in dict.fromkeys(NUMBER_RE.findall(TIME_RE.sub(" ", publication))):
        if number not in allowed:
            issues.append(f"Число или дата «{number}» не найдены в фактах и исходном тексте")
    allowed_times = {time.zfill(5) for time in TIME_RE.findall(reference)}
    for time in dict.fromkeys(time.zfill(5) for time in TIME_RE.findall(publication)):
        if time not in allowed_times:
            issues.append(f"Время «{time}» не найдено в фактах и исходном тексте")
    return FactCheck(passed=not issues, issues=issues, checker=checker)


def check_style(text: str) -> list[dict[str, str]]:
    warnings = []
    length = len(text)
    if length < 300:
        warnings.append(_warning("too_short", f"Текст короче 300 символов ({length})"))
    if length > 3000:
        warnings.append(_warning("too_long", f"Текст длиннее 3000 символов ({length})"))
    if "!" in text:
        warnings.append(_warning("exclamation", "В тексте есть восклицательные знаки, для официальной публикации их лучше убрать"))
    if EMOJI_RE.search(text):
        warnings.append(_warning("emoji", "В тексте есть эмодзи, для официальной публикации их лучше убрать"))

    sentences = [
        sentence.strip().lower()
        for sentence in SENTENCE_SPLIT_RE.split(text)
        if len(sentence.strip()) >= 30
    ]
    repeated = [sentence for sentence, count in Counter(sentences).items() if count > 1]
    if repeated:
        warnings.append(_warning("repeat", f"Повторяющихся предложений: {len(repeated)}, проверьте текст"))
    return warnings


def check_titles(titles: list[str]) -> list[dict[str, str]]:
    warnings = []
    low, high = TITLE_COUNT
    if not low <= len(titles) <= high:
        warnings.append(_warning("title_count", f"Ожидается от {low} до {high} вариантов заголовка, получено: {len(titles)}"))
    if any(len(title) > TITLE_LIMIT for title in titles):
        warnings.append(_warning("title_long", f"Некоторые заголовки длиннее {TITLE_LIMIT} символов"))
    return warnings


def check_output(titles: list[str], text: str, selected_title: str | None = None) -> list[dict[str, str]]:
    warnings = []

    checked = [text, *titles, *([selected_title] if selected_title else [])]
    pii = find_pii(checked)
    if pii:
        warnings.append(_warning("pii", f"В тексте найдены персональные данные: {', '.join(pii)}. Удалите их перед согласованием"))

    warnings += check_style(text)
    warnings += check_titles(titles)
    if selected_title and len(selected_title) > TITLE_LIMIT:
        warnings.append(_warning("title_long", f"Заголовок длиннее {TITLE_LIMIT} символов"))
    return warnings
