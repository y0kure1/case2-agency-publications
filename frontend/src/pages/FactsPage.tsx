import { useEffect, useState } from "react";
import { Navigate, useNavigate, useParams } from "react-router-dom";
import { api, Material, PUBLICATION_LABELS, PublicationType, Preparation } from "../api";
import { WorkflowSteps } from "../components/WorkflowSteps";
import { useUnsavedChanges } from "../useUnsavedChanges";

const FIELD_LABELS: Record<string, string> = {
  dates: "Когда", times: "Время", quantities: "Количества",
  when: "Когда", who: "Кто", what: "Что произошло", where: "Где",
  occasion: "Повод", count: "Количество", significance: "Значение", results: "Итоги",
  effective_from: "Дата и время", scope: "Кого касается", place: "Место", schedule: "График",
  procedure: "Порядок действий", contacts: "Контакты", period: "Период",
  metrics: "Показатели", comparison_base: "База сравнения", dynamics: "Динамика",
  source: "Источник данных", conclusion: "Вывод", topic: "Тема", audience: "Для кого",
  explanation: "Разъяснение", norm_ref: "Норма права", steps: "Шаги", documents: "Документы",
};

type FactBlock = { text: string; fields: Record<string, string> };

const DATE_FIELDS = ["when", "effective_from", "period"];

function visibleFields(fields: FactBlock["fields"]) {
  const hasDateField = DATE_FIELDS.some((key) => Boolean(fields[key]?.trim()));
  return Object.entries(fields).filter(([key]) =>
    key !== "exact_values" && !(hasDateField && (key === "dates" || key === "times")),
  );
}

export function FactsPage() {
  const { id } = useParams();
  const materialId = Number(id);

  const [material, setMaterial] = useState<Material | null>(null);
  const [loadError, setLoadError] = useState("");
  useEffect(() => {
    let active = true;
    setMaterial(null);
    setLoadError("");
    api.getMaterial(materialId)
      .then((next) => { if (active) setMaterial(next); })
      .catch((err: Error) => { if (active) setLoadError(err.message); });
    return () => { active = false; };
  }, [materialId]);

  if (!material) {
    return loadError ? <p className="alert alert-error">{loadError}</p> : <p>Загрузка…</p>;
  }
  const initial = material.preparation ?? material.input;
  if (!initial || !material.latest_version || material.status === "published") {
    return <Navigate to={`/materials/${materialId}`} replace />;
  }
  return <FactsEditor key={materialId} material={material} initial={initial} />;
}

function FactsEditor({ material, initial }: { material: Material; initial: Preparation }) {
  const navigate = useNavigate();
  const isPreparation = material.preparation !== null;
  const sourceText = initial.source_text;
  const [version, setVersion] = useState(material.latest_version!.id);
  const [publicationType, setPublicationType] = useState<PublicationType>(initial.publication_type);
  const [blocks, setBlocks] = useState<FactBlock[]>(() =>
    initial.facts.map((text, index) => ({ text, fields: initial.fact_fields?.[index] ?? {} })),
  );
  const [editing, setEditing] = useState<{ index: number; block: FactBlock } | null>(null);
  const [promptComment, setPromptComment] = useState(initial.prompt_comment);
  const [busy, setBusy] = useState<"save" | "generate" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);

  const snapshot = JSON.stringify({ publicationType, blocks, promptComment });
  const [baseline, setBaseline] = useState(snapshot);
  const dirty = snapshot !== baseline;
  const allowNavigation = useUnsavedChanges(dirty || editing !== null);

  function applyFact() {
    if (!editing) return;
    const fields = Object.fromEntries(
      Object.entries(editing.block.fields).map(([key, value]) => [key, value.trim()]).filter(([, value]) => value),
    );
    const text = editing.block.text.trim();
    if (!text) return;
    const previous = blocks[editing.index];
    if (previous && (previous.text !== text || JSON.stringify(previous.fields) !== JSON.stringify(fields))) {
      delete fields.exact_values;
      if (DATE_FIELDS.some((key) => previous.fields[key] !== fields[key])) {
        delete fields.dates;
        delete fields.times;
      }
    }
    const block = { text, fields };
    setBlocks((current) => editing.index === current.length
      ? [...current, block]
      : current.map((item, index) => index === editing.index ? block : item));
    setEditing(null);
  }

  function payload(): Preparation {
    return {
      publication_type: publicationType,
      source_text: sourceText,
      prompt_comment: promptComment.trim(),
      facts: blocks.map(({ text }) => text),
      fact_fields: blocks.map(({ fields }) => fields),
    };
  }

  async function save(): Promise<number> {
    const saved = await api.updatePreparation(material.id, version, payload());
    const savedVersion = saved.latest_version!.id;
    setVersion(savedVersion);
    setBaseline(snapshot);
    return savedVersion;
  }

  async function handleSave() {
    if (!blocks.length) {
      setError("Оставьте хотя бы один факт");
      return;
    }
    setBusy("save");
    setError(null);
    setMessage(null);
    try {
      await save();
      setMessage("Изменения сохранены");
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(null);
    }
  }

  async function handleContinue() {
    if (!blocks.length) {
      setError("Оставьте хотя бы один факт");
      return;
    }
    setBusy("generate");
    setError(null);
    setMessage(null);
    try {
      const input = { ...payload(), corrections: material.input?.corrections ?? [] };
      const savedVersion = isPreparation ? await save() : version;
      await api.regenerate(material.id, savedVersion, input);
      allowNavigation();
      navigate(`/materials/${material.id}`);
    } catch (err) {
      setError((err as Error).message);
      setBusy(null);
    }
  }

  return (
    <section>
      <div className="page-header">
        <div>
          <h1>{material.title}</h1>
          <p className="subtitle">Проверьте факты: каждый пункт должен соответствовать исходному тексту.</p>
        </div>
      </div>

      <WorkflowSteps current={2} />

      <div className="editor-grid facts-grid">
        <div className="panel stack facts-panel">
          <h2>Факты из исходного текста</h2>
          <p className="hint">Сверьте каждое поле с исходником. Лишние факты можно удалить.</p>
          {!blocks.length && <p className="alert alert-warning">Фактов пока нет. Добавьте факт вручную.</p>}
          <div className="fact-cards">
            {blocks.map((block, index) => {
              const fields = visibleFields(block.fields);
              return (
              <section className="fact-card" key={index}>
                <h3>
                  Факт {index + 1}
                  {block.fields.quantities ? " · Количество" : block.fields.dates ? " · Дата" : ""}
                </h3>
                {fields.length > 0 && (
                  <dl>
                    {fields.map(([key, value]) => (
                      <div key={key}><dt>{FIELD_LABELS[key] ?? key}</dt><dd>{value}</dd></div>
                    ))}
                  </dl>
                )}
                <div className="fact-original">
                  <strong>Текст факта</strong>
                  <p className="pre">{block.text}</p>
                </div>
                <div className="actions">
                  <button type="button" className="secondary" disabled={busy !== null || editing !== null}
                    onClick={() => setEditing({ index, block })}>Изменить факт</button>
                  <button type="button" className="ghost" disabled={busy !== null || editing !== null}
                    onClick={() => setBlocks((current) => current.filter((_, position) => position !== index))}>Удалить</button>
                </div>
              </section>
              );
            })}
          </div>
          {editing && (
            <form className="fact-card stack" onSubmit={(event) => { event.preventDefault(); applyFact(); }}>
              <h3>{editing.index === blocks.length ? "Новый факт" : `Изменить факт ${editing.index + 1}`}</h3>
              {visibleFields(blocks[editing.index]?.fields ?? {}).map(([key]) => (
                <label key={key}>{FIELD_LABELS[key] ?? key}
                  <textarea rows={2} value={editing.block.fields[key]} onChange={(event) => setEditing({
                    ...editing, block: { ...editing.block, fields: { ...editing.block.fields, [key]: event.target.value } },
                  })} />
                </label>
              ))}
              <label>Текст факта
                <textarea rows={3} required autoFocus value={editing.block.text} onChange={(event) => setEditing({
                  ...editing, block: { ...editing.block, text: event.target.value },
                })} />
              </label>
              <div className="actions">
                <button type="submit" disabled={!editing.block.text.trim()}>Применить</button>
                <button type="button" className="secondary" onClick={() => setEditing(null)}>Отмена</button>
              </div>
            </form>
          )}
          <button type="button" className="secondary" disabled={busy !== null || editing !== null || blocks.length >= 30}
            onClick={() => setEditing({ index: blocks.length, block: { text: "", fields: {} } })}>Добавить факт</button>

          <details className="source-details">
            <summary>Исходный текст для сверки</summary>
            <p className="pre source-text">{sourceText}</p>
          </details>
        </div>

        <div className="panel stack">
          <label>
            Тип публикации
            <select value={publicationType} disabled={busy !== null} onChange={(event) => setPublicationType(event.target.value as PublicationType)}>
              {(Object.keys(PUBLICATION_LABELS) as PublicationType[]).map((type) => (
                <option key={type} value={type}>{PUBLICATION_LABELS[type]}</option>
              ))}
            </select>
          </label>
          <p className="hint">Тип предложен системой по тексту. Измените его, если выбран неверно.</p>

          <label>
            Комментарий для промпта (необязательно)
            <textarea
              rows={4}
              maxLength={1000}
              disabled={busy !== null}
              value={promptComment}
              onChange={(event) => setPromptComment(event.target.value)}
              placeholder="Например: подчеркнуть практическую пользу обучения"
            />
          </label>

          {error && <p className="alert alert-error" role="alert">{error}</p>}
          {message && <p className="alert alert-success">{message}</p>}

          <div className="actions">
            {isPreparation ? (
              <button type="button" className="secondary" onClick={handleSave} disabled={busy !== null || editing !== null || !dirty || !blocks.length}>
                {busy === "save" ? "Сохраняем…" : "Сохранить изменения"}
              </button>
            ) : (
              <button type="button" className="secondary" onClick={() => navigate(`/materials/${material.id}`)} disabled={busy !== null}>
                Назад к тексту
              </button>
            )}
            <button type="button" onClick={handleContinue} disabled={busy !== null || editing !== null || !blocks.length}>
              {busy === "generate" ? "Формируем публикацию…" : isPreparation ? "Продолжить" : "Сохранить факты и перегенерировать текст"}
            </button>
          </div>
          {busy === "generate" && (
            <p className="hint">Генерация и фактчек могут занять несколько минут. Не закрывайте страницу.</p>
          )}
        </div>
      </div>
    </section>
  );
}
