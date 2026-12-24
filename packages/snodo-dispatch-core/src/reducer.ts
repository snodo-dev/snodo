import { DEFAULT_MESSAGE_LIMIT } from "./constants.ts";
import type { Message, OpencodeEvent, PermissionRequest } from "./types.ts";

export interface DeltaEntry {
  text: string;
  reasoning: string;
}

export type DeltaOverlay = Record<string, Record<string, DeltaEntry>>;

export interface ChatState {
  running: boolean;
  permissions: PermissionRequest[];
  deltas: DeltaOverlay;
  error: string | null;
}

export interface ReduceResult {
  state: ChatState;
  refresh: boolean;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

/** Make a permission request from opencode safe to render. */
function normalizePermission(raw: unknown): PermissionRequest | null {
  if (!isRecord(raw) || typeof raw.id !== "string") {
    return null;
  }
  const resources = Array.isArray(raw.resources)
    ? raw.resources.filter((item): item is string => typeof item === "string")
    : [];
  const permission = {
    ...raw,
    id: raw.id,
    sessionID: typeof raw.sessionID === "string" ? raw.sessionID : "",
    action: typeof raw.action === "string" ? raw.action : "",
    resources,
  } as PermissionRequest;
  if (typeof raw.message === "string") {
    permission.message = raw.message;
  } else {
    delete permission.message;
  }
  return permission;
}

/** Start a chat with no running turn, permissions, deltas or error. */
export function createChatState(): ChatState {
  return { running: false, permissions: [], deltas: {}, error: null };
}

/**
 * True when the event concerns the given session. A string session id on the
 * data wins; otherwise the top-level session id is checked when present.
 */
export function eventBelongsToSession(
  event: OpencodeEvent,
  sessionId: string,
): boolean {
  const data = event.data;
  if (isRecord(data) && typeof data.sessionID === "string") {
    return data.sessionID === sessionId;
  }
  if (typeof event.sessionId === "string" && event.sessionId !== sessionId) {
    return false;
  }
  return true;
}

/** True for the events that end a run, in either server dialect. */
export function isTerminalEvent(type: string): boolean {
  return (
    type === "session.execution.succeeded" ||
    type === "session.execution.failed" ||
    type === "session.execution.interrupted" ||
    type === "session.idle" ||
    type === "complete"
  );
}

/** True for the events after which the message history should be reloaded. */
export function shouldRefreshHistory(type: string): boolean {
  return (
    type.startsWith("session.step.") ||
    type.startsWith("session.tool.") ||
    type.startsWith("session.text.end") ||
    type.startsWith("session.reasoning.end") ||
    type.startsWith("session.execution.") ||
    type === "session.retry" ||
    type.startsWith("session.retry.") ||
    type === "session.inbox" ||
    type.startsWith("session.inbox.") ||
    type === "session.idle" ||
    type === "complete"
  );
}

function errorRecordMessage(data: unknown): string | null {
  if (!isRecord(data) || !isRecord(data.error)) {
    return null;
  }
  const message = data.error.message;
  return typeof message === "string" && message.length > 0
    ? message
    : "Request failed";
}

/**
 * Fold one event into the chat state. Returns the same state object when the
 * event changes nothing, and a fresh state without mutating the input when it
 * does.
 */
export function reduceEvent(
  state: ChatState,
  event: OpencodeEvent,
  sessionId: string,
): ReduceResult {
  if (!eventBelongsToSession(event, sessionId)) {
    return { state, refresh: false };
  }

  const type = event.type;

  if (type === "session.text.delta" || type === "session.reasoning.delta") {
    const data = event.data;
    if (!isRecord(data)) {
      return { state, refresh: false };
    }
    const messageID = data.assistantMessageID;
    const ordinal = data.ordinal;
    if (typeof messageID !== "string" || typeof ordinal !== "number") {
      return { state, refresh: false };
    }
    let delta: string | null = null;
    if (typeof data.delta === "string") {
      delta = data.delta;
    } else if (typeof event.delta === "string") {
      delta = event.delta;
    }
    if (delta === null) {
      return { state, refresh: false };
    }
    const key = String(ordinal);
    const forMessage = state.deltas[messageID] ?? {};
    const existing = forMessage[key] ?? { text: "", reasoning: "" };
    const entry: DeltaEntry =
      type === "session.text.delta"
        ? { text: existing.text + delta, reasoning: existing.reasoning }
        : { text: existing.text, reasoning: existing.reasoning + delta };
    const deltas: DeltaOverlay = {
      ...state.deltas,
      [messageID]: { ...forMessage, [key]: entry },
    };
    return { state: { ...state, deltas }, refresh: false };
  }

  if (type === "permission.asked") {
    const request = normalizePermission(event.data);
    if (request === null) {
      return { state, refresh: false };
    }
    const permissions = state.permissions.some((item) => item.id === request.id)
      ? state.permissions.map((item) =>
          item.id === request.id ? request : item,
        )
      : [...state.permissions, request];
    return { state: { ...state, permissions }, refresh: false };
  }

  if (type === "permission.replied") {
    const data = event.data;
    if (!isRecord(data) || typeof data.requestID !== "string") {
      return { state, refresh: false };
    }
    const requestID = data.requestID;
    if (!state.permissions.some((item) => item.id === requestID)) {
      return { state, refresh: false };
    }
    const permissions = state.permissions.filter(
      (item) => item.id !== requestID,
    );
    return { state: { ...state, permissions }, refresh: false };
  }

  let running = state.running;
  let error = state.error;
  if (type === "session.execution.started") {
    running = true;
    error = null;
  } else if (type === "session.step.started") {
    error = null;
  } else if (isTerminalEvent(type)) {
    running = false;
  }

  if (type === "session.step.failed" || type === "complete") {
    const message = errorRecordMessage(event.data);
    if (message !== null) {
      error = message;
    }
  }

  const refresh = shouldRefreshHistory(type);
  if (running !== state.running || error !== state.error) {
    return { state: { ...state, running, error }, refresh };
  }
  return { state, refresh };
}

/** Copy a permission list, dropping later entries with an already seen id. */
export function mergePermissions(
  permissions: readonly PermissionRequest[],
): PermissionRequest[] {
  const seen = new Set<string>();
  const result: PermissionRequest[] = [];
  for (const permission of permissions) {
    if (seen.has(permission.id)) {
      continue;
    }
    seen.add(permission.id);
    result.push(permission);
  }
  return result;
}

/** Copy messages sorted by creation time, keeping the last `limit` entries. */
export function orderMessages(
  messages: readonly Message[],
  limit: number = DEFAULT_MESSAGE_LIMIT,
): Message[] {
  const sorted = [...messages].sort((a, b) => a.time.created - b.time.created);
  if (limit <= 0) {
    return [];
  }
  return sorted.slice(-limit);
}

/** Join one kind of delta for a message in ascending ordinal order. */
export function overlayText(
  deltas: DeltaOverlay,
  messageId: string,
  kind: "text" | "reasoning",
): string {
  const entries = deltas[messageId];
  if (!entries) {
    return "";
  }
  return Object.keys(entries)
    .map((ordinal) => ({ ordinal: Number(ordinal), entry: entries[ordinal] }))
    .sort((a, b) => a.ordinal - b.ordinal)
    .map(({ entry }) => entry[kind])
    .join("");
}
