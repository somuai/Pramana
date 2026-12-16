import type {
  ChatSessionDetail,
  ChatSessionSummary,
  DeleteDocumentResponse,
  DocumentsListResponse,
  HealthResponse,
  UploadDocumentsResponse,
} from "@/types/pramana";

async function handleJson<T>(res: Response): Promise<T> {
  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      const data = (await res.json()) as { detail?: string };
      if (data?.detail) detail = data.detail;
    } catch {
      // ignore json parse failure
    }
    throw new Error(detail);
  }
  return (await res.json()) as T;
}

export async function fetchHealth(): Promise<HealthResponse> {
  const res = await fetch("/api/health");
  return handleJson<HealthResponse>(res);
}

export async function fetchDocuments(): Promise<DocumentsListResponse> {
  const res = await fetch("/api/documents");
  return handleJson<DocumentsListResponse>(res);
}

export async function uploadDocuments(files: File[]): Promise<UploadDocumentsResponse> {
  const form = new FormData();
  for (const file of files) {
    form.append("files", file);
  }
  const res = await fetch("/api/documents/upload", {
    method: "POST",
    body: form,
  });
  return handleJson<UploadDocumentsResponse>(res);
}

export async function deleteDocument(documentId: string): Promise<DeleteDocumentResponse> {
  const res = await fetch(`/api/documents/${encodeURIComponent(documentId)}`, {
    method: "DELETE",
  });
  return handleJson<DeleteDocumentResponse>(res);
}

export async function fetchDocumentText(documentId: string): Promise<string> {
  const res = await fetch(`/api/documents/${encodeURIComponent(documentId)}/file`);
  if (!res.ok) {
    throw new Error(`HTTP ${res.status}`);
  }
  return await res.text();
}

export async function fetchSessions(): Promise<{
  sessions: ChatSessionSummary[];
  total: number;
}> {
  const res = await fetch("/api/sessions");
  return handleJson<{ sessions: ChatSessionSummary[]; total: number }>(res);
}

export async function fetchSessionDetail(
  sessionId: string,
): Promise<ChatSessionDetail> {
  const res = await fetch(`/api/sessions/${encodeURIComponent(sessionId)}`);
  return handleJson<ChatSessionDetail>(res);
}

export async function deleteSession(
  sessionId: string,
): Promise<{ deleted: boolean; id: string }> {
  const res = await fetch(`/api/sessions/${encodeURIComponent(sessionId)}`, {
    method: "DELETE",
  });
  return handleJson<{ deleted: boolean; id: string }>(res);
}

export async function synthesizeTtsSpeech(
  text: string,
  lang?: string,
): Promise<{ voice: string; mime_type: string; audio_b64: string; clean_text: string }> {
  const res = await fetch("/api/voice/tts", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      text,
      lang: lang && ["en", "hi", "bn"].includes(lang) ? lang : "auto",
    }),
  });
  return handleJson<{
    voice: string;
    mime_type: string;
    audio_b64: string;
    clean_text: string;
  }>(res);
}
