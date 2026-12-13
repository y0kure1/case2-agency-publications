export type PublicationType = "people_events" | "official_info" | "analytics" | "education_services";
export type MaterialStatus = "draft" | "needs_revision" | "ready" | "scheduled" | "published";

export interface MaterialInput {
  publication_type: PublicationType;
  source_text: string;
  prompt_comment: string;
  facts: string[];
  fact_fields: Record<string, string>[];
  corrections: string[];
}

export interface Preparation {
  publication_type: PublicationType;
  source_text: string;
  prompt_comment: string;
  facts: string[];
  fact_fields: Record<string, string>[];
}

export interface FactCandidate {
  text: string;
  fields: Record<string, string>;
  verbatim: boolean;
}

export interface FactsExtraction {
  facts: FactCandidate[];
  source: "model" | "rules";
  publication_type: PublicationType;
  type_source: "model" | "rules";
}

export interface Warning {
  code: string;
  message: string;
}

export interface FactCheck {
  passed: boolean;
  issues: string[];
  checker: string;
  attempts: number;
}

export interface Version {
  id: number;
  number: number;
  source: "generated" | "manual" | "preparation";
  title_variants: string[];
  selected_title: string | null;
  text: string;
  warnings: Warning[];
  fact_check: FactCheck | null;
  model: string;
  created_at: string;
}

export interface Material {
  id: number;
  title: string;
  publication_type: PublicationType;
  status: MaterialStatus;
  created_at: string;
  updated_at: string;
  publish_at: string | null;
  published_at: string | null;
  photo_name: string | null;
  input: MaterialInput | null;
  preparation: Preparation | null;
  latest_version: Version | null;
}

export interface MlInfo {
  provider: string;
  model: string;
}

export const PUBLICATION_LABELS: Record<PublicationType, string> = {
  people_events: "События и люди",
  official_info: "Официальная информация",
  analytics: "Аналитика",
  education_services: "Просвещение и сервисы",
};

export const STATUS_LABELS: Record<MaterialStatus, string> = {
  draft: "Черновик",
  needs_revision: "Требуется доработка",
  ready: "Готова к публикации",
  scheduled: "Запланирована",
  published: "Опубликована",
};

export const SOURCE_LIMIT = 20000;

async function request<T>(path: string, options: RequestInit): Promise<T> {
  const response = await fetch(`/api${path}`, options);
  if (!response.ok) {
    const body = (await response.json().catch(() => null)) as { detail?: unknown } | null;
    let message = `Ошибка ${response.status}`;
    if (typeof body?.detail === "string") {
      message = body.detail;
    } else if (Array.isArray(body?.detail)) {
      message = body.detail.map((item: { msg?: string }) => item.msg ?? "Некорректные данные").join("; ");
    }
    throw new Error(message);
  }
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

interface SendOptions {
  version?: number;
  body?: unknown;
  form?: FormData;
}

function send<T>(path: string, method: string, options: SendOptions = {}): Promise<T> {
  const headers: Record<string, string> = {};
  if (options.version !== undefined) headers["X-Version-Id"] = String(options.version);
  let body: BodyInit | undefined;
  if (options.form) {
    body = options.form;
  } else if (options.body !== undefined) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(options.body);
  }
  return request<T>(path, { method, headers, body });
}

function fileForm(file: File): FormData {
  const form = new FormData();
  form.append("file", file);
  return form;
}

export const api = {
  mlHealth: () => send<MlInfo>("/ml/health", "GET"),
  listMaterials: (params: { status?: MaterialStatus; q?: string } = {}) => {
    const query = new URLSearchParams();
    if (params.status) query.set("status", params.status);
    if (params.q) query.set("q", params.q);
    const suffix = query.toString() ? `?${query}` : "";
    return send<Material[]>(`/materials${suffix}`, "GET");
  },
  getMaterial: (id: number) => send<Material>(`/materials/${id}`, "GET"),
  extractFacts: (text: string) => send<FactsExtraction>("/facts/extract", "POST", { body: { text } }),
  uploadText: (file: File) => send<{ text: string }>("/uploads/text", "POST", { form: fileForm(file) }),
  createPreparation: (data: Preparation) => send<Material>("/preparations", "POST", { body: data }),
  updatePreparation: (id: number, version: number, data: Preparation) =>
    send<Material>(`/materials/${id}/preparation`, "PUT", { version, body: data }),
  regenerate: (id: number, version: number, input: MaterialInput) =>
    send<Material>(`/materials/${id}/regenerate`, "POST", { version, body: input }),
  saveVersion: (id: number, version: number, selectedTitle: string, text: string) =>
    send<Material>(`/materials/${id}/versions`, "POST", { version, body: { selected_title: selectedTitle, text } }),
  submit: (id: number, version: number, publishAt: string | null) =>
    send<Material>(`/materials/${id}/submit`, "POST", { version, body: { publish_at: publishAt } }),
  publish: (id: number, version: number) => send<Material>(`/materials/${id}/publish`, "POST", { version }),
  remove: (id: number) => send<void>(`/materials/${id}`, "DELETE"),
  uploadPhoto: (id: number, version: number, file: File) =>
    send<Material>(`/materials/${id}/photo`, "PUT", { version, form: fileForm(file) }),
  removePhoto: (id: number, version: number) => send<Material>(`/materials/${id}/photo`, "DELETE", { version }),
};

export function photoUrl(material: Material): string {
  return `/api/materials/${material.id}/photo?v=${encodeURIComponent(material.updated_at)}`;
}

export function hasPersonalData(version: Version | null): boolean {
  return version?.warnings.some((warning) => warning.code === "pii") ?? false;
}

export function isReadyToPublish(version: Version | null): boolean {
  return Boolean(version?.fact_check?.passed) && !hasPersonalData(version);
}
