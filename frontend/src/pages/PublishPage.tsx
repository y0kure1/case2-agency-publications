import { useEffect, useState } from "react";
import { Link, Navigate, useNavigate, useParams } from "react-router-dom";
import { api, isReadyToPublish, Material } from "../api";
import { VkWallPreview } from "../components/VkWallPreview";
import { StatusBadge } from "../components/StatusBadge";
import { WorkflowSteps } from "../components/WorkflowSteps";
import { toInputValue } from "../format";

export function PublishPage() {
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
  return <PublishEditor key={materialId} initial={material} />;
}

function PublishEditor({ initial }: { initial: Material }) {
  const navigate = useNavigate();
  const [material, setMaterial] = useState(initial);
  const version = material.latest_version!;
  const locked = material.status === "published";
  const ready = isReadyToPublish(version);
  const [publishAt, setPublishAt] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [minDate] = useState(() => toInputValue(new Date()));

  async function withBusy(action: () => Promise<Material | void>) {
    setBusy(true);
    setError(null);
    try {
      const next = await action();
      if (next) setMaterial(next);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  function attachPhoto(file: File) {
    void withBusy(() => api.uploadPhoto(material.id, version.id, file));
  }

  async function addPublication() {
    if (publishAt && new Date(publishAt) <= new Date()) {
      setError("Дата публикации должна быть в будущем");
      return;
    }
    await withBusy(async () => {
      await api.submit(material.id, version.id, publishAt || null);
      navigate("/materials");
    });
  }

  return (
    <section>
      <div className="page-header">
        <div>
          <h1>{material.title}</h1>
          <p className="subtitle">Проверьте, как текст и фото выглядят в макете стены ВКонтакте.</p>
        </div>
        <StatusBadge status={material.status} />
      </div>

      <WorkflowSteps current={4} />

      {locked && <p className="alert alert-success">Новость опубликована. Изменения закрыты.</p>}
      {!ready && !locked && (
        <p className="alert alert-warning">
          Публикацию пока нельзя добавить: фактчек не пройден или в тексте есть персональные данные. Исправьте замечания в редакторе.
          <Link className="inline-link" to={`/materials/${material.id}`}> Открыть редактор</Link>
        </p>
      )}
      {error && <p className="alert alert-error" role="alert">{error}</p>}

      <section className="panel">
        <h2>Предпросмотр</h2>
        <VkWallPreview material={material} title={version.selected_title ?? material.title} text={version.text} />
      </section>

      <section className="panel stack top-gap">
        <h2>Дата и время публикации</h2>
        <p className="hint">
          Если дату не указать, публикация попадёт в список «Готовые к публикации» и будет опубликована вручную.
        </p>
        <label>
          Дата и время
          <input
            type="datetime-local"
            min={minDate}
            value={publishAt}
            onChange={(event) => setPublishAt(event.target.value)}
            disabled={locked}
          />
        </label>
      </section>

      <section className="panel stack top-gap">
        <h2>Фото к публикации</h2>
        <p className="hint">Фото загружается с вашего компьютера и сохраняется вместе с публикацией. JPG или PNG, до 5 МБ.</p>
        {material.photo_name && <p className="meta">Прикреплено: {material.photo_name}</p>}
        <div className="actions">
          <label className="file-input">
            <span className="file-input-button">{material.photo_name ? "Заменить фото" : "Выбрать фото"}</span>
            <input
              type="file"
              accept="image/jpeg,image/png"
              disabled={busy || locked}
              onChange={(event) => {
                const file = event.target.files?.[0];
                event.target.value = "";
                if (file) attachPhoto(file);
              }}
            />
          </label>
          {material.photo_name && (
            <button
              type="button"
              className="secondary"
              disabled={busy || locked}
              onClick={() => void withBusy(() => api.removePhoto(material.id, version.id))}
            >
              Убрать фото
            </button>
          )}
        </div>
      </section>

      <div className="actions top-gap">
        <button type="button" onClick={addPublication} disabled={busy || !ready || locked}>
          {busy ? "Сохраняем…" : "Добавить публикацию"}
        </button>
        <Link className="inline-link" to={`/materials/${material.id}`}>Назад к редактированию</Link>
      </div>
    </section>
  );
}
