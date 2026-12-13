import { useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api, SOURCE_LIMIT } from "../api";
import { WorkflowSteps } from "../components/WorkflowSteps";
import { useUnsavedChanges } from "../useUnsavedChanges";

export function SourcePage() {
  const navigate = useNavigate();
  const fileInput = useRef<HTMLInputElement>(null);
  const [sourceText, setSourceText] = useState("");
  const [fileName, setFileName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const trimmed = sourceText.trim();
  const allowNavigation = useUnsavedChanges(trimmed.length > 0 && !busy);

  async function loadFile(file: File) {
    setBusy(true);
    setError(null);
    try {
      const { text } = await api.uploadText(file);
      setSourceText(text);
      setFileName(file.name);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
      if (fileInput.current) fileInput.current.value = "";
    }
  }

  async function findFacts() {
    if (trimmed.length < 10) {
      setError("Введите текст не короче 10 символов");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const extraction = await api.extractFacts(trimmed);
      const material = await api.createPreparation({
        publication_type: extraction.publication_type,
        source_text: trimmed,
        prompt_comment: "",
        facts: extraction.facts.map((fact) => fact.text),
        fact_fields: extraction.facts.map((fact) => fact.fields ?? {}),
      });
      allowNavigation();
      navigate(`/materials/${material.id}/facts`);
    } catch (err) {
      setError((err as Error).message);
      setBusy(false);
    }
  }

  return (
    <section>
      <div className="page-header">
        <div>
          <h1>Новая новость</h1>
          <p className="subtitle">Вставьте исходный текст или загрузите файл. Система выделит факты для проверки.</p>
        </div>
      </div>

      <WorkflowSteps current={1} />

      <div className="notice">
        <div>
          <strong>Не вносите персональные данные.</strong> Фамилии, телефоны и паспортные данные в текст не нужны.
          Система проверяет часть таких данных автоматически, ответственность за содержание остаётся за сотрудником.
        </div>
      </div>

      <section className="panel stack top-gap">
        <label>
          Исходный текст
          <textarea
            rows={14}
            maxLength={SOURCE_LIMIT}
            value={sourceText}
            onChange={(event) => {
              setSourceText(event.target.value);
              setFileName("");
            }}
            placeholder="Вставьте новость, пресс-релиз или описание события"
          />
        </label>
        <div className="hint">Символов: {sourceText.length} из {SOURCE_LIMIT}</div>

        <div className="actions">
          <button type="button" className="secondary" onClick={() => fileInput.current?.click()} disabled={busy}>
            Загрузить файл
          </button>
          <input
            ref={fileInput}
            type="file"
            accept=".txt,.docx"
            hidden
            onChange={(event) => {
              const file = event.target.files?.[0];
              if (file) void loadFile(file);
            }}
          />
          <span className="hint">
            {fileName ? `Файл: ${fileName}` : "Форматы .txt и .docx, до 5 МБ"}
          </span>
        </div>

        {error && <p className="alert alert-error" role="alert">{error}</p>}

        <div className="actions">
          <button type="button" onClick={findFacts} disabled={busy || trimmed.length < 10}>
            {busy ? "Ищем факты…" : "Начать генерацию фактов"}
          </button>
        </div>
      </section>
    </section>
  );
}
