/** Client for the Ask endpoints: configuration, and one answer streamed as server-sent events. */
import type { ChatConfig, ChatEvent, ViewContext } from "./types";

/** The Ancient world's Ask. Another knowledge base's Ask has the same endpoints under its own address. */
export const ASK_BASE = "/api/atlas/chat";

/** A request the service refused. `code` is the server's reason (rate_limited, queue_full, access_required, …) when it gave one. */
export class AskHttpError extends Error {
  constructor(message: string, readonly status: number, readonly code?: string) { super(message); }
}

/** Read a refusal: `{detail: {code, message}}` from Ask, or a plain `{detail: "…"}`. */
async function refusal(response: Response): Promise<AskHttpError> {
  let message = `The Atlas service answered ${response.status}.`;
  let code: string | undefined;
  try {
    const j = await response.json() as { detail?: unknown };
    if (typeof j.detail === "string") message = j.detail;
    else if (j.detail && typeof j.detail === "object") {
      const d = j.detail as { code?: unknown; message?: unknown };
      if (typeof d.message === "string") message = d.message;
      if (typeof d.code === "string") code = d.code;
    }
  } catch { /* keep the status */ }
  return new AskHttpError(message, response.status, code);
}

/** Give the server the access code. It answers with a session cookie; the code is not kept in the browser. */
export async function sendAccessCode(code: string, base = ASK_BASE): Promise<void> {
  let response: Response;
  try {
    response = await fetch(`${base}/access`, {
      method: "POST", body: JSON.stringify({ code }), headers: { "Content-Type": "application/json" },
    });
  } catch {
    throw new AskHttpError("The Atlas service could not be reached.", 0);
  }
  if (!response.ok) throw await refusal(response);
}

export async function fetchChatConfig(signal?: AbortSignal, base = ASK_BASE): Promise<ChatConfig> {
  let r: Response;
  try {
    r = await fetch(`${base}/config`, { signal, headers: { Accept: "application/json" } });
  } catch (error) {
    if ((error as Error).name === "AbortError") throw error;
    throw new AskHttpError("The Atlas service could not be reached.", 0);
  }
  if (!r.ok) throw new AskHttpError(`The Atlas service answered ${r.status}.`, r.status);
  return await r.json() as ChatConfig;
}

export interface AskBody {
  question: string; conversation: string;
  history: { role: "user" | "assistant"; content: string }[];
  view: ViewContext | null;
}

/** Split an SSE byte stream into `data:` payloads. Exported for tests. */
export function parseSse(buffer: string): { events: string[]; rest: string } {
  const events: string[] = [];
  const blocks = buffer.split(/\r?\n\r?\n/);
  const rest = blocks.pop() ?? "";
  for (const block of blocks) {
    const data = block.split(/\r?\n/).filter(l => l.startsWith("data:")).map(l => l.slice(5).trimStart()).join("\n");
    if (data) events.push(data);
  }
  return { events, rest };
}

export async function streamAsk(body: AskBody, onEvent: (e: ChatEvent) => void, signal: AbortSignal, base = ASK_BASE): Promise<void> {
  let response: Response;
  try {
    response = await fetch(base, {
      method: "POST", signal, body: JSON.stringify(body),
      headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
    });
  } catch (error) {
    if ((error as Error).name === "AbortError") throw error;
    throw new AskHttpError("The Atlas service could not be reached.", 0);
  }
  if (!response.ok || !response.body) throw await refusal(response);
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const { events, rest } = parseSse(buffer);
    buffer = rest;
    for (const data of events) onEvent(JSON.parse(data) as ChatEvent);
  }
  const { events } = parseSse(buffer + "\n\n");
  for (const data of events) onEvent(JSON.parse(data) as ChatEvent);
}
