import type {
  AssistantMessage,
  Message,
  MessageError,
  MessageTime,
  ModelRef,
  Part,
  PermissionRequest,
  Session,
  SessionMetadata,
  ToolContent,
  ToolStatus,
} from "./types.ts";

/** True for a non-null object that is not an array. */
export function isRecord(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

/** Return the payload's data field, or the first fallback key it has, or the payload. */
export function unwrapData<T = unknown>(
  payload: unknown,
  fallbackKeys: readonly string[] = [],
): T {
  if (isRecord(payload)) {
    if ("data" in payload) {
      return payload.data as T;
    }
    for (const key of fallbackKeys) {
      if (key in payload) {
        return payload[key] as T;
      }
    }
  }
  return payload as T;
}

/** Return an array payload or its unwrapped list, and throw when there is no list. */
export function unwrapList<T = unknown>(
  payload: unknown,
  fallbackKeys: readonly string[] = [],
): T[] {
  if (Array.isArray(payload)) {
    return payload as T[];
  }
  const unwrapped = unwrapData<unknown>(payload, fallbackKeys);
  if (Array.isArray(unwrapped)) {
    return unwrapped as T[];
  }
  throw new Error("Response was not a list");
}

/** Fill the session fields that a server may leave out, so the page can rely on them. */
export function normalizeSession(raw: unknown): Session {
  const record: Record<string, unknown> = isRecord(raw) ? raw : {};
  const rawTime: Record<string, unknown> = isRecord(record.time) ? record.time : {};
  const created = typeof rawTime.created === "number" ? rawTime.created : 0;
  const updated = typeof rawTime.updated === "number" ? rawTime.updated : created;
  const rawLocation: Record<string, unknown> = isRecord(record.location)
    ? record.location
    : {};
  const directory = rawLocation.directory;
  return {
    ...record,
    title: typeof record.title === "string" ? record.title : "",
    metadata: (record.metadata ?? {}) as SessionMetadata,
    location: { directory: typeof directory === "string" ? directory : "" },
    time: { ...rawTime, created, updated } as Session["time"],
  } as Session;
}

const TOOL_STATUSES: readonly string[] = ["streaming", "running", "completed", "error"];

/** Make a message part from opencode safe to render, whatever shape it arrives in. */
export function normalizePart(raw: unknown): Part | null {
  if (!isRecord(raw)) {
    return null;
  }
  if (raw.type === "text" || raw.type === "reasoning") {
    return { type: raw.type, text: typeof raw.text === "string" ? raw.text : "" };
  }
  if (raw.type !== "tool") {
    return null;
  }
  const state: Record<string, unknown> = isRecord(raw.state) ? raw.state : {};
  const content = Array.isArray(state.content)
    ? state.content.filter(
        (item): item is ToolContent =>
          isRecord(item) && item.type === "text" && typeof item.text === "string",
      )
    : [];
  const status =
    typeof state.status === "string" && TOOL_STATUSES.includes(state.status)
      ? (state.status as ToolStatus)
      : "running";
  const error = isRecord(state.error) ? (state.error as MessageError) : null;
  return {
    type: "tool",
    id: typeof raw.id === "string" ? raw.id : "",
    name: typeof raw.name === "string" ? raw.name : "tool",
    state: { status, input: state.input, content, error },
  };
}

/** Make a message from opencode safe to render, whatever shape it arrives in. */
export function normalizeMessage(raw: unknown, index: number): Message | null {
  if (!isRecord(raw) || (raw.type !== "user" && raw.type !== "assistant")) {
    return null;
  }
  const rawTime: Record<string, unknown> = isRecord(raw.time) ? raw.time : {};
  const time: MessageTime = {
    ...(rawTime as Partial<MessageTime>),
    created: typeof rawTime.created === "number" ? rawTime.created : index,
  };
  const id = typeof raw.id === "string" && raw.id.length > 0 ? raw.id : `message-${index}`;
  if (raw.type === "user") {
    return { id, type: "user", text: typeof raw.text === "string" ? raw.text : "", time };
  }
  const content: Part[] = [];
  if (Array.isArray(raw.content)) {
    for (const item of raw.content) {
      const part = normalizePart(item);
      if (part !== null) {
        content.push(part);
      }
    }
  }
  const message = {
    ...raw,
    id,
    type: "assistant",
    content,
    time,
  } as AssistantMessage;
  delete message.agent;
  delete message.model;
  if (typeof raw.agent === "string" && raw.agent.length > 0) {
    message.agent = raw.agent;
  }
  if (isRecord(raw.model) && typeof raw.model.id === "string") {
    const model: ModelRef = {
      id: raw.model.id,
      providerID: typeof raw.model.providerID === "string" ? raw.model.providerID : "",
    };
    if (typeof raw.model.variant === "string") {
      model.variant = raw.model.variant;
    }
    message.model = model;
  }
  return message;
}

/** Make a permission request from opencode safe to render. */
export function normalizePermission(raw: unknown): PermissionRequest | null {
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

export function normalizeSessionList(payload: unknown): Session[] {
  return unwrapList<unknown>(payload, ["sessions"]).map((item) => normalizeSession(item));
}

export function normalizeMessageList(payload: unknown): Message[] {
  return unwrapList<unknown>(payload, ["messages"])
    .map((item, index) => normalizeMessage(item, index))
    .filter((message): message is Message => message !== null);
}

export function normalizePermissionList(payload: unknown): PermissionRequest[] {
  return unwrapList<unknown>(payload, ["permissions"])
    .map((item) => normalizePermission(item))
    .filter((request): request is PermissionRequest => request !== null);
}
