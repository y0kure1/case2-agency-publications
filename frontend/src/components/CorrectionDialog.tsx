import { useEffect, useState } from "react";

interface CorrectionDialogProps {
  busy: boolean;
  onCancel: () => void;
  onSubmit: (correction: string) => void;
}

export function CorrectionDialog({ busy, onCancel, onSubmit }: CorrectionDialogProps) {
  const [text, setText] = useState("");

  useEffect(() => {
    function closeOnEscape(event: KeyboardEvent) {
      if (event.key === "Escape" && !busy) onCancel();
    }
    window.addEventListener("keydown", closeOnEscape);
    return () => window.removeEventListener("keydown", closeOnEscape);
  }, [busy, onCancel]);

  return (
    <div className="modal-backdrop" onClick={() => !busy && onCancel()}>
      <div className="modal" role="dialog" aria-modal="true" aria-labelledby="correction-title" onClick={(event) => event.stopPropagation()}>
        <h2 id="correction-title">Перегенерировать текст</h2>
        <p className="hint">
          Опишите, что исправить. Правка добавится к основному промпту, факты и комментарий останутся прежними.
        </p>
        <label>
          Правки
          <textarea rows={5} maxLength={1000} value={text} onChange={(event) => setText(event.target.value)}
            placeholder="Например: сделать текст короче, убрать вводное предложение" autoFocus />
        </label>
        <div className="actions">
          <button type="button" onClick={() => onSubmit(text.trim())} disabled={busy || !text.trim()}>
            {busy ? "Генерируем…" : "Перегенерировать текст"}
          </button>
          <button type="button" className="secondary" onClick={onCancel} disabled={busy}>
            Отмена
          </button>
        </div>
      </div>
    </div>
  );
}
