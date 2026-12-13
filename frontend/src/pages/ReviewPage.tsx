import { useEffect, useState } from "react";
import { Link, Navigate, useNavigate, useParams } from "react-router-dom";
import { api, Material, PUBLICATION_LABELS } from "../api";
import { VkWallPreview } from "../components/VkWallPreview";
import { StatusBadge } from "../components/StatusBadge";
import { formatDateTime } from "../format";

export function ReviewPage() {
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
  if (!["ready", "scheduled", "published"].includes(material.status)) {
    return <Navigate to={`/materials/${materialId}`} replace />;
  }
  return <ReviewEditor key={materialId} material={material} />;
}

function ReviewEditor({ material }: { material: Material }) {
  const navigate = useNavigate();
  const version = material.latest_version!;
  const title = version.selected_title ?? material.title;
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);

  async function copyPost() {
    setCopied(false);
    setError(null);
    try {
      await navigator.clipboard.writeText(`${title}\n\n${version.text}`);
      setCopied(true);
    } catch {
      setError("Не удалось скопировать пост. Выделите заголовок и текст в предпросмотре и скопируйте вручную.");
    }
  }

  async function publish() {
    setBusy(true);
    setError(null);
    try {
      await api.publish(material.id, version.id);
      navigate("/materials");
    } catch (err) {
      setError((err as Error).message);
      setBusy(false);
    }
  }

  const published = material.status === "published";
  const date = published
    ? `опубликовано ${formatDateTime(material.published_at)}`
    : material.publish_at && `запланировано на ${formatDateTime(material.publish_at)}`;

  return (
    <section>
      <div className="page-header">
        <div>
          <h1>{material.title}</h1>
          <p className="meta">
            {PUBLICATION_LABELS[material.publication_type]} · версия {version.number}
            {date && ` · ${date}`}
          </p>
        </div>
        <StatusBadge status={material.status} />
      </div>

      {error && <p className="alert alert-error" role="alert">{error}</p>}

      <section className="panel top-gap">
        <h2>Предпросмотр публикации</h2>
        <VkWallPreview material={material} title={title} text={version.text} />
        {published && (
          <div className="actions top-gap">
            <button type="button" onClick={copyPost}>Скопировать содержимое</button>
            <span className="hint" role="status">{copied && "Заголовок и текст скопированы"}</span>
          </div>
        )}
      </section>

      {published ? (
        <div className="actions top-gap">
          <Link className="inline-link" to="/materials">Назад на главную</Link>
        </div>
      ) : (
        <div className="actions top-gap">
          <button type="button" onClick={publish} disabled={busy}>
            {busy ? "Публикуем…" : "Опубликовать"}
          </button>
          <button type="button" className="secondary" onClick={() => navigate(`/materials/${material.id}`)} disabled={busy}>
            Вернуть на редактирование
          </button>
          <Link className="inline-link" to="/materials">Назад на главную</Link>
        </div>
      )}
    </section>
  );
}
