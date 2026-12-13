import { useEffect, useState } from "react";
import { Navigate, useNavigate, useParams } from "react-router-dom";
import {
  api,
  FactCheck,
  hasPersonalData,
  isReadyToPublish,
  Material,
  PUBLICATION_LABELS,
} from "../api";
import { CorrectionDialog } from "../components/CorrectionDialog";
import { DocumentEditor } from "../components/DocumentEditor";
import { PostPreview } from "../components/PostPreview";
import { StatusBadge } from "../components/StatusBadge";
import { WarningList } from "../components/WarningList";
import { WorkflowSteps } from "../components/WorkflowSteps";
import { useUnsavedChanges } from "../useUnsavedChanges";

export function EditorPage() {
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
  if (material.preparation || !material.latest_version) {
    return <Navigate to={`/materials/${materialId}/facts`} replace />;
  }
  return <PublicationEditor key={materialId} initial={material} />;
}

function PublicationEditor({ initial }: { initial: Material }) {
  const navigate = useNavigate();
  const [material, setMaterial] = useState(initial);
  const version = material.latest_version!;
  const locked = material.status === "published";
  const [title, setTitle] = useState(version.selected_title ?? material.title);
  const [text, setText] = useState(version.text);
  const [dialogOpen, setDialogOpen] = useState(false);
  const [regenerating, setRegenerating] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);

  const dirty = title !== (version.selected_title ?? "") || text !== version.text;
  useUnsavedChanges(dirty);
  const ready = isReadyToPublish(version);
  const check = version.fact_check;

  function applyMaterial(next: Material) {
    setMaterial(next);
    setTitle(next.latest_version?.selected_title ?? next.title);
    setText(next.latest_version?.text ?? "");
  }

  async function run(action: () => Promise<Material>, successText: string) {
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      applyMaterial(await action());
      setMessage(successText);
      return true;
    } catch (err) {
      setError((err as Error).message);
      return false;
    } finally {
      setBusy(false);
    }
  }

  function save() {
    if (!title.trim() || !text.trim()) {
      setError("Заголовок и текст не могут быть пустыми");
      return;
    }
    void run(() => api.saveVersion(material.id, version.id, title.trim(), text.trim()), "Версия сохранена, фактчек выполнен заново");
  }

  async function regenerate(correction: string) {
    if (!material.input) return;
    if (dirty && !window.confirm("Несохранённые правки будут потеряны. Продолжить?")) return;
    setDialogOpen(false);
    setRegenerating(true);
    try {
      await run(
        () => api.regenerate(material.id, version.id, {
          ...material.input!,
          corrections: [...material.input!.corrections, correction],
        }),
        "Создана новая версия публикации",
      );
    } finally {
      setRegenerating(false);
    }
  }

  async function copyPost() {
    try {
      await navigator.clipboard.writeText(`${title}\n\n${text}`);
      setError(null);
      setMessage("Заголовок и текст скопированы. Вставьте их в пост ВКонтакте");
    } catch {
      setError("Копирование не удалось. Выделите заголовок и текст в поле ниже вручную.");
    }
  }

  return (
    <section>
      <div className="page-header">
        <div>
          <h1>{material.title}</h1>
          <p className="meta">
            {PUBLICATION_LABELS[material.publication_type]} · версия {version.number} · модель: {version.model || "—"}
          </p>
        </div>
        <StatusBadge status={material.status} />
      </div>

      <WorkflowSteps current={3} />

      {locked && <p className="alert alert-success">Новость опубликована. Редактирование закрыто, текст доступен для чтения.</p>}
      {regenerating && (
        <div className="progress-banner" role="status">
          <span className="spinner" aria-hidden="true" />
          Генерируем новую версию публикации и проверяем её фактчеком. Это может занять несколько минут.
        </div>
      )}
      {error && <p className="alert alert-error" role="alert">{error}</p>}
      {message && <p className="alert alert-success">{message}</p>}

      <div className="editor-grid">
        <aside className="panel stack">
          <h2>Факты</h2>
          <ol className="fact-list fact-list-readonly">
            {material.input?.facts.map((fact, index) => (
              <li className="fact-item" key={`${fact}-${index}`}>
                <span className="fact-num" aria-hidden="true">{index + 1}</span>
                <div>{fact}</div>
              </li>
            ))}
          </ol>

          {material.input?.prompt_comment && (
            <>
              <h3>Комментарий для промпта</h3>
              <p className="pre">{material.input.prompt_comment}</p>
            </>
          )}

          {material.input && material.input.corrections.length > 0 && (
            <>
              <h3>Правки редактора</h3>
              <ol className="issue-list">
                {material.input.corrections.map((item, index) => <li key={`${item}-${index}`}>{item}</li>)}
              </ol>
            </>
          )}

          {!locked && material.input && (
            <div className="actions">
              <button type="button" className="secondary" onClick={() => navigate(`/materials/${material.id}/facts`)} disabled={busy}>
                Изменить факты
              </button>
              <button type="button" className={`secondary ${regenerating ? "is-loading" : ""}`} onClick={() => setDialogOpen(true)} disabled={busy}>
                {regenerating ? <><span className="spinner" aria-hidden="true" />Перегенерируем текст…</> : "Перегенерировать текст"}
              </button>
            </div>
          )}
        </aside>

        <div className="panel">
          <FactCheckStatus check={check} personalData={hasPersonalData(version)} />

          <h2>Заголовок</h2>
          <div className="variants">
            {version.title_variants.map((variant) => (
              <button
                key={variant}
                type="button"
                className={`chip ${variant === title ? "active" : ""}`}
                onClick={() => setTitle(variant)}
                disabled={locked}
              >
                {variant}
              </button>
            ))}
          </div>
          <label>
            Заголовок публикации
            <input value={title} maxLength={300} onChange={(event) => setTitle(event.target.value)} disabled={locked} />
          </label>

          <h2>Текст публикации</h2>
          <DocumentEditor value={text} onChange={setText} copyable={false} />

          {dirty && <p className="hint">Есть несохранённые изменения. Сохраните их как новую версию.</p>}
          <div className="actions">
            <button type="button" onClick={save} disabled={busy || !dirty || locked}>
              Сохранить как новую версию
            </button>
          </div>

          <h2>Замечания автоматической проверки</h2>
          <WarningList warnings={version.warnings} />

          <h2>Готовый пост для ВК</h2>
          <PostPreview material={material} title={title} text={text} />
          {!material.photo_name && <p className="hint">Фото можно прикрепить на шаге «Публикация».</p>}
          <textarea className="copy-field" rows={8} readOnly value={`${title}\n\n${text}`} />
          <div className="actions">
            <button type="button" className="secondary" onClick={copyPost} disabled={busy}>
              Скопировать пост
            </button>
            <button
              type="button"
              onClick={() => navigate(`/materials/${material.id}/publish`)}
              disabled={busy || dirty || !ready || locked}
            >
              Далее: предпросмотр и публикация
            </button>
          </div>
          {!ready && !locked && (
            <p className="hint">Переход к публикации откроется после успешного фактчека без персональных данных.</p>
          )}
        </div>
      </div>

      {dialogOpen && (
        <CorrectionDialog busy={busy} onCancel={() => setDialogOpen(false)} onSubmit={(correction) => void regenerate(correction)} />
      )}
    </section>
  );
}

function FactCheckStatus({ check, personalData }: {
  check: FactCheck | null;
  personalData: boolean;
}) {
  if (!check) return null;
  if (check.passed && !personalData) {
    return <p className="alert alert-success">Фактчек пройден.</p>;
  }
  return (
    <div className="alert alert-error" role="alert">
      <strong>Фактчек не пройден</strong>
      {personalData && <div>В тексте найдены персональные данные. Удалите их.</div>}
      {check.issues.length > 0 && (
        <ul className="issue-list">
          {check.issues.map((issue, index) => <li key={`${issue}-${index}`}>{issue}</li>)}
        </ul>
      )}
      <div>Исправьте замечания и сохраните новую версию или нажмите «Перегенерировать текст».</div>
    </div>
  );
}
