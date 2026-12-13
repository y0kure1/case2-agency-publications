"""Функции пяти шагов пайплайна, нормализация и проверки кодом."""

import logging
import re

from . import config, llm, prompts, sections

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Вспомогательные чистые функции.
# ---------------------------------------------------------------------------

def _clean_str(value):
    """Приводит значение к обрезанной строке; списки объединяет через «; »."""
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        return "; ".join(str(v).strip() for v in value if str(v).strip())
    return str(value).strip()


def _as_str_list(value):
    """Приводит значение к списку непустых строк."""
    if isinstance(value, list):
        return [str(v).strip() for v in value if str(v).strip()]
    if isinstance(value, str) and value.strip():
        return [value.strip()]
    return []


def _to_float(value, default=0.0):
    """Безопасно приводит к float в диапазоне [0, 1]."""
    try:
        result = float(value)
    except (TypeError, ValueError):
        return default
    return max(0.0, min(1.0, result))


# ---------------------------------------------------------------------------
# Шаг 1. Классификация.
# ---------------------------------------------------------------------------

def step1_classify(source_text):
    """Классифицирует текст по одному из четырёх разделов.

    Возвращает словарь: section (id раздела), reason, confidence, notes.
    Вызов модели «дешёвый»: без reasoning/thinking и с temperature=0.
    """
    logger.info("Шаг 1: классификация текста")
    system_prompt = prompts.build_classify_system()

    data = llm.call_model_json(
        system_prompt,
        prompts.build_classify_user(source_text),
        temperature=0,
        use_reasoning=False,
    )

    section_id = _clean_str(data.get("section")).lower()
    reason = _clean_str(data.get("reason"))
    confidence = _to_float(data.get("confidence"))
    notes = []

    if section_id not in sections.SECTION_BY_ID:
        logger.warning("Шаг 1: невалидный раздел %r, повторный запрос", section_id)
        for _ in range(config.CLASSIFY_RETRIES):
            retry_data = llm.call_model_json(
                system_prompt,
                prompts.build_classify_retry_user(source_text, section_id),
                temperature=0,
                use_reasoning=False,
            )
            section_id = _clean_str(retry_data.get("section")).lower()
            if section_id in sections.SECTION_BY_ID:
                reason = _clean_str(retry_data.get("reason")) or reason
                confidence = _to_float(retry_data.get("confidence"), confidence)
                break

    if section_id not in sections.SECTION_BY_ID:
        section_id = config.DEFAULT_SECTION
        notes.append(
            f"Не удалось определить раздел; использован по умолчанию {section_id!r}"
        )

    logger.info(
        "Шаг 1 завершён: раздел=%s, уверенность=%.2f, причина=%s",
        section_id,
        confidence,
        reason,
    )
    return {
        "section": section_id,
        "reason": reason,
        "confidence": confidence,
        "notes": notes,
    }


# ---------------------------------------------------------------------------
# Шаг 2. Извлечение фактов.
# ---------------------------------------------------------------------------

def step2_extract_facts(source_text, section):
    """Извлекает факты и служебную информацию по слотам раздела.

    Возвращает словарь: subtype, instruction, facts.
    """
    logger.info("Шаг 2: извлечение фактов (раздел=%s)", section.id)
    system_prompt = prompts.build_extract_facts_system(section)
    data = llm.call_model_json(
        system_prompt,
        prompts.build_extract_facts_user(source_text),
    )

    subtype = _clean_str(data.get("subtype"))
    instruction = _clean_str(data.get("instruction"))

    raw_facts = data.get("facts")
    facts = normalize_facts(raw_facts, section)

    if subtype not in section.subtypes:
        logger.warning("Шаг 2: невалидный подтип %r, беру первый из раздела", subtype)
        subtype = section.subtypes[0] if section.subtypes else ""

    logger.info("Шаг 2 завершён: подтип=%s, фактов=%d", subtype, len(facts))
    return {"subtype": subtype, "instruction": instruction, "facts": facts}


def normalize_facts(raw_facts, section):
    """Нормализует факты строго по реестру раздела.

    Ключи-слоты берутся из section.slots (а не из захардкоженного списка), поэтому
    новые слоты не теряются. Все строки обрезаются, пустые значения — "", а
    exact_values приводится к списку строк.
    """
    slot_names = [slot.name for slot in section.slots]

    facts = []
    if not isinstance(raw_facts, list):
        return facts

    for index, item in enumerate(raw_facts, start=1):
        if not isinstance(item, dict):
            continue
        fact = {"id": item.get("id", index)}
        for name in slot_names:
            fact[name] = _clean_str(item.get(name))
        fact["evidence"] = _clean_str(item.get("evidence"))
        fact["exact_values"] = _as_str_list(item.get("exact_values"))
        facts.append(fact)

    return facts


def missing_required_slots(facts, section):
    """Возвращает имена обязательных слотов раздела, пустых во всех фактах."""
    required_names = [slot.name for slot in section.slots if slot.required]
    missing = []
    for name in required_names:
        if not any(_clean_str(fact.get(name)) for fact in facts):
            missing.append(name)
    return missing


# ---------------------------------------------------------------------------
# Шаг 3. Генерация текста поста.
# ---------------------------------------------------------------------------

def step3_generate_post(facts, instruction, section, subtype, prev_text=None, feedback=None, attempt=0):
    """Генерирует текст поста. При повторном заходе исправляет замечания судьи."""
    system_prompt = prompts.build_generate_system(section)

    if prev_text is None:
        user_prompt = prompts.build_generate_user(section, subtype, instruction, facts)
        logger.info("Шаг 3: генерация текста поста (раздел=%s, попытка 1)", section.id)
    else:
        user_prompt = prompts.build_generate_user_retry(
            section, subtype, instruction, facts, prev_text, feedback, attempt
        )
        logger.info(
            "Шаг 3: повторная генерация текста поста (раздел=%s, попытка %d)",
            section.id,
            attempt,
        )

    text = llm.call_model(system_prompt, user_prompt).strip()
    return text


# ---------------------------------------------------------------------------
# Шаг 4. Фактчек (LLM-судья).
# ---------------------------------------------------------------------------

def step4_factcheck(facts, text, section, unavailable_slots=()):
    """Проверяет текст по трём критериям и возвращает нормализованный вердикт."""
    logger.info("Шаг 4: фактчек (судья), раздел=%s", section.id)
    system_prompt = prompts.build_factcheck_system(section, unavailable_slots)
    user_prompt = prompts.build_factcheck_user(facts, text)
    verdict = llm.call_model_json(system_prompt, user_prompt)
    return normalize_verdict(verdict)


def normalize_verdict(verdict):
    """Приводит вердикт судьи к единой схеме.

    Отсутствующие критерии считаются НЕпройденными (а не пройденными);
    passed принудительно становится false, если хотя бы один критерий не пройден
    или список missing непуст.
    """
    if not isinstance(verdict, dict):
        verdict = {}

    completeness = verdict.get("completeness")
    hallucinations = verdict.get("hallucinations")
    distortions = verdict.get("distortions")

    if not isinstance(completeness, dict):
        completeness = {}
    if not isinstance(hallucinations, dict):
        hallucinations = {}
    if not isinstance(distortions, dict):
        distortions = {}

    missing = _normalize_missing(completeness.get("missing"))
    extra = _as_str_list(hallucinations.get("extra"))
    details = _as_str_list(distortions.get("details"))

    ok_completeness = bool(completeness.get("ok", False)) and not missing
    ok_hallucinations = bool(hallucinations.get("ok", False))
    ok_distortions = bool(distortions.get("ok", False))

    passed = bool(verdict.get("passed", False))
    if not (ok_completeness and ok_hallucinations and ok_distortions):
        passed = False

    return {
        "passed": passed,
        "completeness": {"ok": ok_completeness, "missing": missing},
        "hallucinations": {"ok": ok_hallucinations, "extra": extra},
        "distortions": {"ok": ok_distortions, "details": details},
        "feedback": _clean_str(verdict.get("feedback")),
    }


def _normalize_missing(value):
    """Приводит список missing к списку объектов {slot, comment}."""
    if not isinstance(value, list):
        return []
    result = []
    for item in value:
        if isinstance(item, dict):
            result.append({
                "slot": _clean_str(item.get("slot")),
                "comment": _clean_str(item.get("comment")),
            })
        elif isinstance(item, str) and item.strip():
            result.append({"slot": item.strip(), "comment": ""})
    return result


# ---------------------------------------------------------------------------
# Проверки кодом.
# ---------------------------------------------------------------------------

def apply_exact_values_to_verdict(verdict, missing_values):
    """Добавляет ненайденные exact_values в distortions.details и валит попытку."""
    verdict = dict(verdict)
    distortions = dict(verdict.get("distortions") or {})
    details = list(distortions.get("details") or [])
    for value in missing_values:
        details.append(f"В тексте не найдено точное значение: {value}")
    distortions["details"] = details
    distortions["ok"] = False
    verdict["distortions"] = distortions
    verdict["passed"] = False
    return verdict


# --- нормализация текста для сопоставления exact_values. -------------------

_NBSP_CHARS = "\u00a0\u2009\u202f"
_DASH_CHARS = "\u2014\u2013\u2212\u2010\u2011"
_PUNCT = ".,%:-"


def normalize_for_match(text):
    """Нормализует строку для сопоставления: регистр, пробелы, тире, ё/е."""
    if text is None:
        return ""
    s = str(text).lower()
    for ch in _NBSP_CHARS:
        s = s.replace(ch, " ")
    for ch in _DASH_CHARS:
        s = s.replace(ch, "-")
    s = s.replace("ё", "е")
    s = re.sub(r"\s+", " ", s)
    return s.strip()


def _compact(s):
    """Убирает пробелы вокруг знаков препинания для неточного сопоставления."""
    return re.sub(r"\s*([" + re.escape(_PUNCT) + r"])\s*", r"\1", s)


def _value_variants(norm_value):
    """Порождает варианты записи значения (числа-слова, проценты, инициалы)."""
    variants = {norm_value}

    # числа со словами «тысяч/млн» <-> цифры
    replacements = (
        (r"(\d+(?:[.,]\d+)?)\s*тысяч(?:и|а)?\b", r"\1 000"),
        (r"(\d+(?:[.,]\d+)?)\s*тыс\.?\b", r"\1 000"),
        (r"(\d+(?:[.,]\d+)?)\s*миллион(?:а|ов)?\b", r"\1 000 000"),
        (r"(\d+(?:[.,]\d+)?)\s*млн\.?\b", r"\1 000 000"),
    )
    for pattern, repl in replacements:
        m = re.search(pattern, norm_value)
        if m:
            variants.add(re.sub(pattern, repl, norm_value))

    # обратные замены: «000» -> «тысяч», «000000» -> «миллион»
    rev = re.sub(r"(\d+)\s*000000(?=\s|$)", r"\1 миллион", norm_value)
    if rev != norm_value:
        variants.add(rev)
    rev = re.sub(r"(\d+)\s*000(?=\s|$)", r"\1 тысяч", norm_value)
    if rev != norm_value:
        variants.add(rev)

    # проценты: «4,2 процента» -> «4,2%»
    pct = re.sub(r"(\d+(?:[.,]\d+)?)\s*процент(?:а|ов)?", r"\1%", norm_value)
    if pct != norm_value:
        variants.add(pct)

    # десятичная запятая <-> точка
    variants.add(norm_value.replace(",", "."))
    variants.add(norm_value.replace(".", ","))

    # инициалы: «Иван Сергеевич Волков» -> «И. С. Волков», «И.С. Волков»
    parts = norm_value.split()
    if len(parts) >= 3 and all(len(p) > 1 for p in parts[:2]):
        tail = " ".join(parts[2:])
        variants.add(f"{parts[0][0]}. {parts[1][0]}. {tail}".strip())
        variants.add(f"{parts[0][0]}.{parts[1][0]}. {tail}".strip())

    return variants


def check_exact_values(facts, text):
    """Возвращает список exact_values, не найденных в тексте после нормализации."""
    norm_text = normalize_for_match(text)
    compact_text = _compact(norm_text)

    missing = []
    for fact in facts:
        for value in fact.get("exact_values", []):
            norm_value = normalize_for_match(value)
            if not norm_value:
                continue
            if _contains_value(norm_text, compact_text, norm_value):
                continue
            missing.append(str(value))
    return missing


def _contains_value(norm_text, compact_text, norm_value):
    """Проверяет, присутствует ли значение (с вариантами) в тексте.

    Сначала — точное вхождение и числовые варианты (числа-слова, проценты,
    инициалы, запятая/точка). Если в значении есть цифры, проверяется их наличие
    (устойчиво к падежным окончаниям «ноябрь/ноября»). Для чисто текстовых значений
    используется нестрогое совпадение по словам с допуском на склонение.
    """
    if re.fullmatch(r"\d+(?:[.,]\d+)?", norm_value):
        return _normalize_digit(norm_value) in {
            _normalize_digit(digit) for digit in re.findall(r"\d+(?:[.,]\d+)?", norm_text)
        }

    for variant in _value_variants(norm_value):
        if variant and (variant in norm_text or variant in compact_text):
            return True

    digits = re.findall(r"\d+(?:[.,]\d+)?", norm_value)
    if digits:
        text_digits = {
            _normalize_digit(d)
            for d in re.findall(r"\d+(?:[.,]\d+)?", norm_text)
        }
        for digit in digits:
            if _normalize_digit(digit) not in text_digits:
                return False
        return True

    return _loose_phrase_match(norm_text, norm_value)


def _normalize_digit(digit):
    """Приводит десятичный разделитель к единому виду."""
    return digit.replace(",", ".")


def _loose_phrase_match(norm_text, norm_value):
    """Нестрогое совпадение фразы по значащим словам (допускает склонение)."""
    value_words = [
        w for w in re.findall(r"[а-яa-zё0-9]+", norm_value) if len(w) >= 4
    ]
    if not value_words:
        return True

    text_words = set(re.findall(r"[а-яa-zё0-9]+", norm_text))
    return all(_word_matches(word, text_words) for word in value_words)


def _word_matches(word, text_words):
    """Проверяет, есть ли в тексте слово, совпадающее с данным с учётом склонения."""
    if word in text_words:
        return True
    if any(tw.startswith(word[:4]) for tw in text_words if len(tw) >= 4):
        return True
    if any(
        tw.startswith(word[:3]) and abs(len(tw) - len(word)) <= 2
        for tw in text_words
        if len(tw) >= 3
    ):
        return True
    return False


# --- проверка заголовков. --------------------------------------------------

def dedupe_key(title):
    """Нормализованный ключ заголовка для снятия дублей."""
    return "".join(ch for ch in title.lower() if ch.isalnum())


def title_rejection_reason(title):
    """Возвращает причину отклонения заголовка или None, если заголовок валиден."""
    length = len(title)
    if length < config.TITLE_MIN_LENGTH:
        return f"слишком короткий ({length} симв.)"
    if length > config.TITLE_MAX_LENGTH:
        return f"слишком длинный ({length} симв.)"
    if "—" in title:
        return "длинное тире"
    if '"' in title:
        return "прямые кавычки"
    return None


def filter_titles(candidates):
    """Отбирает валидные заголовки: снимает дубли и отбрасывает не по правилам.

    Возвращает кортеж (accepted, rejected), где rejected — список (title, reason).
    """
    accepted = []
    rejected = []
    seen = set()
    for raw in candidates:
        title = _clean_str(raw)
        if not title:
            continue
        key = dedupe_key(title)
        if key in seen:
            rejected.append((title, "дубликат"))
            continue
        seen.add(key)
        reason = title_rejection_reason(title)
        if reason:
            rejected.append((title, reason))
            continue
        accepted.append(title)
    return accepted, rejected


def check_titles(titles):
    """Возвращает список проблем с итоговым набором заголовков."""
    problems = []
    if not (config.TITLE_MIN_COUNT <= len(titles) <= config.TITLE_MAX_COUNT):
        problems.append(
            f"число заголовков {len(titles)} вне диапазона "
            f"{config.TITLE_MIN_COUNT}–{config.TITLE_MAX_COUNT}"
        )
    for title in titles:
        reason = title_rejection_reason(title)
        if reason:
            problems.append(f"заголовок «{title}» отклонён: {reason}")
    return problems


# ---------------------------------------------------------------------------
# Шаг 5. Генерация заголовков.
# ---------------------------------------------------------------------------

def step5_generate_titles(text, section):
    """Генерирует 3–5 заголовков длиной 40–100 символов.

    Длина, тире и кавычки проверяются кодом; невалидные перегенерируются,
    дубли снимаются по нормализованному ключу.
    """
    logger.info("Шаг 5: генерация заголовков (раздел=%s)", section.id)
    accepted = []
    seen = set()

    for generation in range(1, config.TITLE_GENERATION_MAX_ATTEMPTS + 1):
        needed = config.TITLE_MAX_COUNT - len(accepted)
        if needed <= 0:
            break

        system_prompt = prompts.build_titles_system(section)
        user_prompt = prompts.build_titles_user(
            text,
            accepted=accepted or None,
            count=needed,
        )
        data = llm.call_model_json(system_prompt, user_prompt)

        raw_titles = data.get("titles")
        if not isinstance(raw_titles, list):
            continue

        for raw in raw_titles:
            title = _clean_str(raw)
            if not title:
                continue
            key = dedupe_key(title)
            if key in seen:
                logger.info("Шаг 5: заголовок отклонён (дубликат): %r", title)
                continue
            seen.add(key)
            reason = title_rejection_reason(title)
            if reason:
                logger.info("Шаг 5: заголовок отклонён (%s): %r", reason, title)
                continue
            accepted.append(title)
            logger.info(
                "Шаг 5: принят заголовок (%d симв.) на итерации %d",
                len(title),
                generation,
            )

        if len(accepted) >= config.TITLE_MAX_COUNT:
            break

    if len(accepted) < config.TITLE_MIN_COUNT:
        logger.warning(
            "Шаг 5: валидных заголовков %d, меньше минимума %d",
            len(accepted),
            config.TITLE_MIN_COUNT,
        )

    return accepted[: config.TITLE_MAX_COUNT]
