from app.facts import comparison_fields, extract_facts


def test_comparison_fields_separate_full_date_from_counts_written_in_digits_and_words():
    text = "20 октября 2026 года состоялась аттестация. 11 сотрудников прошли её, двое рекомендованы в кадровый резерв."
    assert comparison_fields(text) == {"dates": "20 октября 2026 года", "quantities": "11\nдвое"}

SOURCE = """Исходная информация:

С 16 по 27 ноября 2026 года в Юридическом институте Сибирского федерального университета проходило обучение мировых судей Красноярского края по дополнительной профессиональной программе повышения квалификации «Актуальные проблемы организации и деятельности мировых судей в Российской Федерации». Необходимо подготовить новость об обучении, подчеркнуть его профессиональную значимость.
Знания, которые работают на правосудие: мировые судьи Красноярского края прошли обучение в СФУ
В ноябре 2026 года в Юридическом институте Сибирского федерального университета состоялось обучение мировых судей Красноярского края по дополнительной профессиональной программе повышения квалификации «Актуальные проблемы организации и деятельности мировых судей в Российской Федерации».
Образовательная программа объединила актуальные вопросы организации и осуществления правосудия, позволив участникам углубить профессиональные знания, обсудить современные подходы к решению практических задач и рассмотреть актуальные аспекты деятельности мировой юстиции.
ОПУБЛИКОВАННЫЙ ПОСТ:
Занятия проходили в очном формате с участием преподавателей Сибирского федерального университета. Такой формат обучения стал возможностью не только получить новые знания, но и обменяться профессиональным опытом.
Профессиональное развитие судей — важная составляющая эффективного правосудия."""


def test_facts_are_taken_verbatim_from_source():
    facts = extract_facts(SOURCE)
    assert facts
    for fact in facts:
        assert fact in SOURCE


def test_date_sentence_is_selected():
    facts = extract_facts(SOURCE)
    assert any("С 16 по 27 ноября 2026 года" in fact for fact in facts)


def test_headings_labels_and_instructions_are_skipped():
    facts = extract_facts(SOURCE)
    assert not any(fact.startswith("Знания, которые") for fact in facts)
    assert not any("ОПУБЛИКОВАННЫЙ" in fact for fact in facts)
    assert not any(fact.startswith("Необходимо подготовить") for fact in facts)
    assert not any(fact.startswith("Исходная информация") for fact in facts)


def test_duplicate_sentences_are_not_repeated():
    text = (
        "В ноябре 2026 года в институте состоялось обучение мировых судей Красноярского края. "
        "В ноябре 2026 года в институте состоялось обучение мировых судей Красноярского края."
    )
    assert len(extract_facts(text)) == 1


def test_facts_keep_original_order():
    facts = extract_facts(SOURCE)
    positions = [SOURCE.index(fact) for fact in facts]
    assert positions == sorted(positions)


def test_fallback_returns_sentences_when_nothing_scores():
    text = "Это обычный текст без цифр и дат, в котором просто описано, как прошёл рабочий день в коллективе."
    assert extract_facts(text) == [text]
