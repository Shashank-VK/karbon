import type { Answer, ProofResponse } from "./types";

const TIMEOUT_MS = 45_000;

export class ApiTimeoutError extends Error {
  constructor() {
    super("The request timed out.");
    this.name = "ApiTimeoutError";
  }
}

async function fetchWithTimeout(
  input: string,
  init: RequestInit,
): Promise<Response> {
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), TIMEOUT_MS);

  try {
    return await fetch(input, { ...init, signal: controller.signal });
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") {
      throw new ApiTimeoutError();
    }
    throw error;
  } finally {
    window.clearTimeout(timer);
  }
}

function chatHeaders(chatId: string): HeadersInit {
  return { "X-Chat-Id": chatId };
}

export async function askQuestion(
  chatId: string,
  text: string,
): Promise<Answer> {
  const response = await fetchWithTimeout("/api/ask", {
    method: "POST",
    headers: {
      ...chatHeaders(chatId),
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ text }),
  });

  // A 429 still carries a normal Answer body with status "error".
  if (response.ok || response.status === 429) {
    return (await response.json()) as Answer;
  }

  throw new Error(`Ask failed with status ${response.status}`);
}

export async function startNewChat(chatId: string): Promise<void> {
  const response = await fetchWithTimeout("/api/new", {
    method: "POST",
    headers: chatHeaders(chatId),
  });

  if (!response.ok) {
    throw new Error(`New chat failed with status ${response.status}`);
  }
}

export async function fetchProof(
  chatId: string,
  answerId: string,
): Promise<ProofResponse> {
  const response = await fetchWithTimeout(
    `/api/answers/${encodeURIComponent(answerId)}/proof`,
    {
      method: "GET",
      headers: chatHeaders(chatId),
    },
  );

  if (!response.ok) {
    throw new Error(`Proof failed with status ${response.status}`);
  }

  return (await response.json()) as ProofResponse;
}

/** Returns the words in a recording. The server's message is safe to show. */
export async function hearRecording(
  chatId: string,
  wav: Blob,
): Promise<string> {
  const response = await fetchWithTimeout("/api/voice", {
    method: "POST",
    headers: { ...chatHeaders(chatId), "Content-Type": "audio/wav" },
    body: wav,
  });
  const body = (await response.json()) as { text?: string; detail?: string };
  if (!response.ok || !body.text) {
    throw new Error(body.detail ?? "I couldn't hear that. Please try again.");
  }
  return body.text;
}

export async function fetchSpeech(
  chatId: string,
  answerId: string,
  language: string,
): Promise<string> {
  const response = await fetchWithTimeout(
    `/api/answers/${encodeURIComponent(answerId)}/voice?lang=${encodeURIComponent(language)}`,
    { method: "GET", headers: chatHeaders(chatId) },
  );
  if (!response.ok) {
    throw new Error(`Voice failed with status ${response.status}`);
  }
  return URL.createObjectURL(await response.blob());
}

export type FileKind = "xlsx" | "pdf" | "docx";

export async function downloadFile(
  chatId: string,
  answerId: string,
  kind: FileKind,
): Promise<void> {
  const response = await fetchWithTimeout(
    `/api/answers/${encodeURIComponent(answerId)}/file/${kind}`,
    {
      method: "GET",
      headers: chatHeaders(chatId),
    },
  );

  if (!response.ok) {
    throw new Error(`Download failed with status ${response.status}`);
  }

  const blob = await response.blob();
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = `karbon-${answerId}.${kind}`;
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1_000);
}
