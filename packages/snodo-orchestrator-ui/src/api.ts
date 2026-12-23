/**
 * Typed client for the dashboard chat routes and the opencode 2.x routes they
 * forward. Every request is same-origin, so no base URL is accepted.
 *
 * This module is the only place that knows the dashboard chat paths and the
 * opencode paths behind the `/api/chat/oc` prefix. The page token is held in
 * memory only and is sent in `X-Snodo-Page-Token` on every request except
 * `GET /api/chat/status`.
 */

export const PAGE_TOKEN_HEADER = "X-Snodo-Page-Token";
export const CHAT_STATUS_PATH = "/api/chat/status";
export const CHAT_START_PATH = "/api/chat/start";
export const CHAT_STOP_PATH = "/api/chat/stop";
export const OPENCODE_PREFIX = "/api/chat/oc";
export const CHAT_QUESTIONS_PATH = "/api/chat/questions";
export const CHAT_QUESTION_ANSWER_PATH = "/api/chat/questions/answer";
export const CHAT_MODELS_PATH = "/api/chat/models";
export const EVENT_RECONNECT_DELAY_MS = 1000;
export const DEFAULT_SESSION_LIMIT = 500;
export const DEFAULT_MESSAGE_LIMIT = 200;

export interface OpencodeStatus {
  found: boolean;
  version: string;
  major?: number | null;
  supported: boolean;
  message: string;
}

export interface ChatStatus {
  opencode: OpencodeStatus;
  running: boolean;
  project: string | null;
  page_token: string;
  token?: string;
}

export interface ChatServerState {
  running: boolean;
  project: string | null;
  version?: string | null;
}

export interface ChatStartRequest {
  project: string;
  model?: string;
}

export interface ServerInfo {
  version: string;
}

export interface Project {
  id: string;
  canonical: string;
}

export interface DashboardProject {
  name: string;
  path: string;
}

export interface SessionLocation {
  directory: string;
}

export interface SessionTime {
  created: number;
  updated: number;
  archived?: number | null;
}

export type SessionMetadata = Record<string, unknown>;

export interface Session {
  id: string;
  projectID: string;
  title: string;
  metadata: SessionMetadata;
  location: SessionLocation;
  time: SessionTime;
}

export interface SessionCreateRequest {
  title: string;
  metadata: SessionMetadata;
  location: SessionLocation;
}

export interface SessionUpdateRequest {
  title?: string;
  metadata?: SessionMetadata;
  archived?: boolean;
}

export interface MessageTime {
  created: number;
  completed?: number;
}

export interface MessageError {
  message: string;
  name?: string;
  [key: string]: unknown;
}

export interface MessageRetry {
  attempt: number;
  error: string;
}

export interface TextPart {
  type: "text";
  text: string;
}

export interface ReasoningPart {
  type: "reasoning";
  text: string;
}

export type ToolStatus = "streaming" | "running" | "completed" | "error";

export interface ToolContent {
  type: "text";
  text: string;
}

export interface ToolState {
  status: ToolStatus;
  input: unknown;
  content: ToolContent[];
  error?: MessageError | null;
}

export interface ToolPart {
  type: "tool";
  id: string;
  name: string;
  state: ToolState;
}

export type Part = TextPart | ReasoningPart | ToolPart;
export type MessagePart = Part;

export interface UserMessage {
  id: string;
  type: "user";
  text: string;
  time: MessageTime;
}

export interface ModelRef {
  id: string;
  providerID: string;
  variant?: string;
}

export interface AssistantMessage {
  id: string;
  type: "assistant";
  agent?: string;
  model?: ModelRef;
  content: Part[];
  time: MessageTime;
  error?: MessageError | string | null;
  retry?: MessageRetry | null;
  finish?: string | null;
}

export type Message = UserMessage | AssistantMessage;

export interface PermissionRequest {
  id: string;
  sessionID: string;
  action: string;
  resources: string[];
  message?: string;
}

export type PermissionDecision = "once" | "always" | "reject";

export interface ChatEvent<TType extends string = string, TData = unknown> {
  type: TType;
  data: TData;
}

export type OpencodeEvent<
  TType extends string = string,
  TData = unknown,
> = ChatEvent<TType, TData>;

export interface SessionDeltaData {
  sessionID: string;
  assistantMessageID: string;
  ordinal: number;
  delta: string;
}

export type SessionDeltaEvent = ChatEvent<
  "session.text.delta" | "session.reasoning.delta",
  SessionDeltaData
>;

export interface PermissionRepliedData {
  sessionID: string;
  requestID: string;
}

export type PermissionAskedEvent = ChatEvent<"permission.asked", PermissionRequest>;
export type PermissionRepliedEvent = ChatEvent<"permission.replied", PermissionRepliedData>;

export type SessionStepEventType = `session.step.${string}`;
export type SessionToolEventType = `session.tool.${string}`;
export type SessionExecutionEventType =
  | "session.execution.started"
  | "session.execution.succeeded"
  | "session.execution.failed"
  | "session.execution.interrupted";
export type SessionLifecycleEventType =
  | "session.created"
  | "session.archived"
  | "session.unarchived"
  | "session.renamed"
  | "session.metadata.updated";

export type ChatEventType =
  | "session.text.delta"
  | "session.reasoning.delta"
  | SessionStepEventType
  | SessionToolEventType
  | SessionExecutionEventType
  | "session.idle"
  | "permission.asked"
  | "permission.replied"
  | SessionLifecycleEventType;

export type SessionStepEvent = ChatEvent<SessionStepEventType, Record<string, unknown>>;
export type SessionToolEvent = ChatEvent<SessionToolEventType, Record<string, unknown>>;
export type SessionExecutionEvent = ChatEvent<
  SessionExecutionEventType,
  { sessionID?: string } & Record<string, unknown>
>;
export type SessionIdleEvent = ChatEvent<
  "session.idle",
  { sessionID?: string } & Record<string, unknown>
>;
export type SessionLifecycleEvent = ChatEvent<
  SessionLifecycleEventType,
  Session | Record<string, unknown>
>;

export type KnownChatEvent =
  | SessionDeltaEvent
  | SessionStepEvent
  | SessionToolEvent
  | SessionExecutionEvent
  | SessionIdleEvent
  | PermissionAskedEvent
  | PermissionRepliedEvent
  | SessionLifecycleEvent;

export type ConnectionState = "connecting" | "open" | "reconnecting" | "closed";
export type EventStreamState = ConnectionState;

export interface EventStreamOptions {
  reconnectDelayMs?: number;
}

export type SessionRole = "orchestrator" | "coder" | "other";

export interface SessionRoleInput {
  metadata?: SessionMetadata | null;
  location?: { directory?: string | null } | null;
}

/** Classify a session by its orchestrator metadata or worktree directory. */
export function sessionRole(session: SessionRoleInput): SessionRole {
  if (session.metadata?.snodoRole === "orchestrator") {
    return "orchestrator";
  }
  const directory = session.location?.directory;
  if (typeof directory === "string" && directory.includes("/.snodo-worktrees/")) {
    return "coder";
  }
  return "other";
}

export const getSessionRole = sessionRole;
export const classifySession = sessionRole;

/** Fill the session fields that opencode may leave out, so the page can rely on them. */
function normalizeSession(raw: Session): Session {
  const time: Partial<SessionTime> = raw.time ?? {};
  const created = typeof time.created === "number" ? time.created : 0;
  const updated = typeof time.updated === "number" ? time.updated : created;
  const directory = raw.location?.directory;
  return {
    ...raw,
    title: typeof raw.title === "string" ? raw.title : "",
    metadata: raw.metadata ?? {},
    location: { directory: typeof directory === "string" ? directory : "" },
    time: { ...time, created, updated },
  };
}

function isPlainRecord(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

const TOOL_STATUSES: readonly string[] = ["streaming", "running", "completed", "error"];

function normalizePart(raw: unknown): Part | null {
  if (!isPlainRecord(raw)) {
    return null;
  }
  if (raw.type === "text" || raw.type === "reasoning") {
    return { type: raw.type, text: typeof raw.text === "string" ? raw.text : "" };
  }
  if (raw.type !== "tool") {
    return null;
  }
  const state = isPlainRecord(raw.state) ? raw.state : {};
  const content = Array.isArray(state.content)
    ? state.content.filter(
        (item): item is ToolContent =>
          isPlainRecord(item) && item.type === "text" && typeof item.text === "string",
      )
    : [];
  const status = typeof state.status === "string" && TOOL_STATUSES.includes(state.status)
    ? (state.status as ToolStatus)
    : "running";
  const error = isPlainRecord(state.error) ? (state.error as MessageError) : null;
  return {
    type: "tool",
    id: typeof raw.id === "string" ? raw.id : "",
    name: typeof raw.name === "string" ? raw.name : "tool",
    state: { status, input: state.input, content, error },
  };
}

/** Make a message from opencode safe to render, whatever shape it arrives in. */
function normalizeMessage(raw: unknown, index: number): Message | null {
  if (!isPlainRecord(raw) || (raw.type !== "user" && raw.type !== "assistant")) {
    return null;
  }
  const rawTime: Partial<MessageTime> = isPlainRecord(raw.time) ? (raw.time as Partial<MessageTime>) : {};
  const time: MessageTime = {
    ...rawTime,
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
  const message: AssistantMessage = {
    ...(raw as object),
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
  if (isPlainRecord(raw.model) && typeof raw.model.id === "string") {
    message.model = {
      id: raw.model.id,
      providerID: typeof raw.model.providerID === "string" ? raw.model.providerID : "",
      ...(typeof raw.model.variant === "string" ? { variant: raw.model.variant } : {}),
    };
  }
  return message;
}

/** Make a permission request from opencode safe to render. */
export function normalizePermission(raw: unknown): PermissionRequest | null {
  if (!isPlainRecord(raw) || typeof raw.id !== "string") {
    return null;
  }
  const resources = Array.isArray(raw.resources)
    ? raw.resources.filter((item): item is string => typeof item === "string")
    : [];
  return {
    ...(raw as object),
    id: raw.id,
    sessionID: typeof raw.sessionID === "string" ? raw.sessionID : "",
    action: typeof raw.action === "string" ? raw.action : "",
    resources,
    ...(typeof raw.message === "string" ? { message: raw.message } : {}),
  } as PermissionRequest;
}

export interface AskOption {
  label: string;
  description?: string;
}

export interface AskQuestion {
  question: string;
  header?: string;
  options: AskOption[];
  multiple: boolean;
}

export interface PendingQuestion {
  id: string;
  created: number;
  questions: AskQuestion[];
}

export interface ModelChoice {
  ref: string;
  providerID: string;
  modelID: string;
  note?: string;
  /** Display name opencode reports for the model. */
  name?: string;
  /** True for models from the coder configuration. */
  configured?: boolean;
}

export interface ModelChoices {
  models: ModelChoice[];
  default: string | null;
}

function normalizeAskQuestion(raw: unknown): AskQuestion | null {
  if (!isPlainRecord(raw) || typeof raw.question !== "string" || raw.question.length === 0) {
    return null;
  }
  const options: AskOption[] = [];
  if (Array.isArray(raw.options)) {
    for (const entry of raw.options) {
      if (isPlainRecord(entry) && typeof entry.label === "string" && entry.label.length > 0) {
        options.push({
          label: entry.label,
          ...(typeof entry.description === "string" && entry.description.length > 0
            ? { description: entry.description }
            : {}),
        });
      }
    }
  }
  return {
    question: raw.question,
    ...(typeof raw.header === "string" && raw.header.length > 0 ? { header: raw.header } : {}),
    options,
    multiple: raw.multiple === true,
  };
}

export function normalizePendingQuestions(raw: unknown): PendingQuestion[] {
  const list = isPlainRecord(raw) && Array.isArray(raw.questions) ? raw.questions : [];
  const result: PendingQuestion[] = [];
  for (const entry of list) {
    if (!isPlainRecord(entry) || typeof entry.id !== "string" || !Array.isArray(entry.questions)) {
      continue;
    }
    const questions = entry.questions
      .map(normalizeAskQuestion)
      .filter((question): question is AskQuestion => question !== null);
    if (questions.length === 0) {
      continue;
    }
    result.push({
      id: entry.id,
      created: typeof entry.created === "number" ? entry.created : 0,
      questions,
    });
  }
  return result;
}

export function normalizeModelChoices(raw: unknown): ModelChoices {
  const models: ModelChoice[] = [];
  const list = isPlainRecord(raw) && Array.isArray(raw.models) ? raw.models : [];
  for (const entry of list) {
    if (
      isPlainRecord(entry) &&
      typeof entry.ref === "string" &&
      typeof entry.providerID === "string" &&
      typeof entry.modelID === "string" &&
      entry.ref.length > 0 &&
      entry.providerID.length > 0 &&
      entry.modelID.length > 0
    ) {
      models.push({
        ref: entry.ref,
        providerID: entry.providerID,
        modelID: entry.modelID,
        ...(typeof entry.note === "string" && entry.note.length > 0 ? { note: entry.note } : {}),
      });
    }
  }
  const fallback = isPlainRecord(raw) && typeof raw.default === "string" ? raw.default : null;
  return { models, default: fallback };
}

/** Chat models opencode reports from GET /api/model, one choice per model. */
export function normalizeOpencodeModels(raw: unknown): ModelChoice[] {
  const list = unwrapData<unknown>(raw);
  const result: ModelChoice[] = [];
  const seen = new Set<string>();
  if (!Array.isArray(list)) {
    return result;
  }
  for (const entry of list) {
    if (!isPlainRecord(entry) || entry.enabled === false) {
      continue;
    }
    const providerID = typeof entry.providerID === "string" ? entry.providerID : "";
    const modelID =
      typeof entry.modelID === "string" && entry.modelID.length > 0
        ? entry.modelID
        : typeof entry.id === "string"
          ? entry.id
          : "";
    if (providerID.length === 0 || modelID.length === 0) {
      continue;
    }
    const ref = `${providerID}/${modelID}`;
    if (seen.has(ref)) {
      continue;
    }
    seen.add(ref);
    result.push({
      ref,
      providerID,
      modelID,
      ...(typeof entry.name === "string" && entry.name.length > 0 ? { name: entry.name } : {}),
    });
  }
  return result;
}

export const STALE_TOKEN_MESSAGE = "The chat page token is out of date. Reload this page to continue.";

export function isStaleTokenError(error: unknown): error is ChatApiError {
  return error instanceof ChatApiError && error.status === 403;
}

export class ChatApiError extends Error {
  readonly status: number;

  constructor(status: number) {
    super(`Chat request failed with status ${status}`);
    this.name = "ChatApiError";
    this.status = status;
  }
}

interface RequestOptions {
  method?: "GET" | "POST" | "PATCH";
  body?: unknown;
  auth?: boolean;
}

function opencodePath(path: string): string {
  return `${OPENCODE_PREFIX}${path.startsWith("/") ? path : `/${path}`}`;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function unwrapData<T>(payload: unknown, fallbackKeys: readonly string[] = []): T {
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

function unwrapList<T>(payload: unknown, fallbackKeys: readonly string[]): T[] {
  if (Array.isArray(payload)) {
    return payload as T[];
  }
  const unwrapped = unwrapData<unknown>(payload, fallbackKeys);
  if (Array.isArray(unwrapped)) {
    return unwrapped as T[];
  }
  throw new Error("Chat response was not a list");
}

function parseEvent(raw: string): ChatEvent | null {
  let value: unknown;
  try {
    value = JSON.parse(raw);
  } catch {
    return null;
  }
  if (!isRecord(value) || typeof value.type !== "string") {
    return null;
  }
  return { type: value.type, data: value.data };
}

/**
 * Read the opencode event stream through the dashboard proxy with fetch and a
 * stream reader, reconnecting after a short delay. Returns a stop function.
 */
export function openEventStream(
  pageToken: string,
  onEvent: (event: ChatEvent) => void,
  onConnectionState: (state: ConnectionState, error?: ChatApiError) => void,
  options: EventStreamOptions = {},
): () => void {
  if (!pageToken) {
    throw new Error("Chat page token is missing");
  }
  const reconnectDelay = options.reconnectDelayMs ?? EVENT_RECONNECT_DELAY_MS;
  let stopped = false;
  let retryTimer: ReturnType<typeof setTimeout> | null = null;
  let controller: AbortController | null = null;

  const connect = async (): Promise<void> => {
    if (stopped) {
      return;
    }
    const currentController = new AbortController();
    controller = currentController;
    let reader: ReadableStreamDefaultReader<Uint8Array> | null = null;

    try {
      const response = await fetch(opencodePath("/api/event"), {
        method: "GET",
        headers: {
          Accept: "text/event-stream",
          [PAGE_TOKEN_HEADER]: pageToken,
        },
        cache: "no-store",
        signal: currentController.signal,
      });
      if (!response.ok) {
        throw new ChatApiError(response.status);
      }
      if (!response.body) {
        throw new Error("Chat event stream is unavailable");
      }
      if (stopped) {
        return;
      }

      onConnectionState("open");
      reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      let dataLines: string[] = [];

      const emitBlock = (): void => {
        if (dataLines.length === 0) {
          return;
        }
        const raw = dataLines.join("\n");
        dataLines = [];
        const event = parseEvent(raw);
        if (event !== null) {
          onEvent(event);
        }
      };

      const processLine = (line: string): void => {
        if (line === "") {
          emitBlock();
          return;
        }
        if (line.startsWith(":")) {
          return;
        }
        if (line.startsWith("data:")) {
          let value = line.slice(5);
          if (value.startsWith(" ")) {
            value = value.slice(1);
          }
          dataLines.push(value);
        }
      };

      const consume = (text: string, final: boolean): void => {
        buffer += text;
        let lineStart = 0;
        for (let index = 0; index < buffer.length; index += 1) {
          const code = buffer.charCodeAt(index);
          if (code === 10) {
            let line = buffer.slice(lineStart, index);
            if (line.endsWith("\r")) {
              line = line.slice(0, -1);
            }
            processLine(line);
            lineStart = index + 1;
          } else if (code === 13) {
            if (index + 1 < buffer.length) {
              if (buffer.charCodeAt(index + 1) !== 10) {
                processLine(buffer.slice(lineStart, index));
                lineStart = index + 1;
              }
            } else if (final) {
              processLine(buffer.slice(lineStart, index));
              lineStart = index + 1;
            }
          }
        }
        buffer = buffer.slice(lineStart);
        if (final) {
          if (buffer.length > 0) {
            processLine(buffer.endsWith("\r") ? buffer.slice(0, -1) : buffer);
            buffer = "";
          }
          emitBlock();
        }
      };

      while (!stopped) {
        const { done, value } = await reader.read();
        if (done) {
          break;
        }
        if (value !== undefined) {
          consume(decoder.decode(value, { stream: true }), false);
        }
      }
      if (!stopped) {
        consume(decoder.decode(), true);
      }
    } catch (error) {
      if (!stopped && isStaleTokenError(error)) {
        stopped = true;
        onConnectionState("closed", error);
      }
      // Other network and HTTP failures reconnect below without exposing a body.
    } finally {
      if (reader !== null) {
        try {
          await reader.cancel();
        } catch {
          // The stream is already closed or aborted.
        }
      }
      if (controller === currentController) {
        controller = null;
      }
    }

    if (!stopped) {
      onConnectionState("reconnecting");
      retryTimer = setTimeout(() => {
        retryTimer = null;
        void connect();
      }, reconnectDelay);
    }
  };

  onConnectionState("connecting");
  void connect();

  return () => {
    if (stopped) {
      return;
    }
    stopped = true;
    if (retryTimer !== null) {
      clearTimeout(retryTimer);
      retryTimer = null;
    }
    if (controller !== null) {
      controller.abort();
      controller = null;
    }
    onConnectionState("closed");
  };
}

/** In-memory, same-origin client for the dashboard chat and opencode routes. */
export class ChatApiClient {
  private token: string | null;

  constructor(token?: string | null) {
    this.token = token ?? null;
  }

  setToken(token: string | null): void {
    this.token = token;
  }

  clearToken(): void {
    this.token = null;
  }

  private requireToken(): string {
    if (!this.token) {
      throw new Error("Chat page token is missing");
    }
    return this.token;
  }

  private async request<T>(path: string, options: RequestOptions = {}): Promise<T> {
    const headers: Record<string, string> = { Accept: "application/json" };
    const auth = options.auth !== false;
    if (auth) {
      headers[PAGE_TOKEN_HEADER] = this.requireToken();
    }

    const init: RequestInit = {
      method: options.method ?? "GET",
      headers,
    };
    if (options.body !== undefined) {
      headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(options.body);
    }

    let response: Response;
    try {
      response = await fetch(path, init);
    } catch {
      throw new Error("Chat request failed");
    }
    if (!response.ok) {
      throw new ChatApiError(response.status);
    }
    if (response.status === 204) {
      return undefined as T;
    }

    let text: string;
    try {
      text = await response.text();
    } catch {
      throw new Error("Chat response could not be read");
    }
    if (text.length === 0) {
      return undefined as T;
    }
    try {
      return JSON.parse(text) as T;
    } catch {
      throw new Error("Chat response was not valid JSON");
    }
  }

  async status(): Promise<ChatStatus> {
    const body = await this.request<ChatStatus>(CHAT_STATUS_PATH, { auth: false });
    const pageToken = typeof body.page_token === "string" && body.page_token
      ? body.page_token
      : body.token;
    if (typeof pageToken === "string" && pageToken.length > 0) {
      this.token = pageToken;
    }
    return body;
  }

  async start(project: string, model?: string | null): Promise<ChatServerState>;
  async start(input: ChatStartRequest): Promise<ChatServerState>;
  async start(
    projectOrInput: string | ChatStartRequest,
    model?: string | null,
  ): Promise<ChatServerState> {
    const payload: ChatStartRequest =
      typeof projectOrInput === "string"
        ? { project: projectOrInput }
        : { project: projectOrInput.project, model: projectOrInput.model };
    const chosenModel = typeof projectOrInput === "string" ? model : projectOrInput.model;
    if (typeof chosenModel === "string" && chosenModel.length > 0) {
      payload.model = chosenModel;
    } else {
      delete payload.model;
    }
    return this.request<ChatServerState>(CHAT_START_PATH, {
      method: "POST",
      body: payload,
    });
  }

  async stop(): Promise<ChatServerState> {
    return this.request<ChatServerState>(CHAT_STOP_PATH, { method: "POST" });
  }

  async info(): Promise<ServerInfo> {
    const body = await this.request<unknown>(opencodePath("/api/info"));
    return unwrapData<ServerInfo>(body);
  }

  async listProjects(): Promise<Project[]> {
    const body = await this.request<unknown>(opencodePath("/api/project"));
    return unwrapList<Project>(body, ["projects"]);
  }

  async projects(): Promise<Project[]> {
    return this.listProjects();
  }

  async listDashboardProjects(): Promise<DashboardProject[]> {
    const body = await this.request<unknown>("/api/projects", { auth: false });
    return unwrapList<DashboardProject>(body, ["projects"]);
  }

  async listSessions(
    projectID: string,
    limit: number = DEFAULT_SESSION_LIMIT,
  ): Promise<Session[]> {
    const query = `project=${encodeURIComponent(projectID)}&limit=${encodeURIComponent(String(limit))}`;
    const body = await this.request<unknown>(opencodePath(`/api/session?${query}`));
    return unwrapList<Session>(body, ["sessions"]).map(normalizeSession);
  }

  async sessions(
    projectID: string,
    limit: number = DEFAULT_SESSION_LIMIT,
  ): Promise<Session[]> {
    return this.listSessions(projectID, limit);
  }

  async createSession(input: SessionCreateRequest): Promise<Session> {
    const body = await this.request<unknown>(opencodePath("/api/session"), {
      method: "POST",
      body: input,
    });
    return normalizeSession(unwrapData<Session>(body));
  }

  /** Update a session; opencode may answer with an empty body, which gives null. */
  async updateSession(
    sessionID: string,
    patch: SessionUpdateRequest,
  ): Promise<Session | null> {
    const body = await this.request<unknown>(
      opencodePath(`/api/session/${encodeURIComponent(sessionID)}`),
      { method: "PATCH", body: patch },
    );
    const data = unwrapData<unknown>(body);
    return isPlainRecord(data) ? normalizeSession(data as unknown as Session) : null;
  }

  async archiveSession(sessionID: string): Promise<Session | null> {
    return this.updateSession(sessionID, { archived: true });
  }

  async unarchiveSession(sessionID: string): Promise<Session | null> {
    return this.updateSession(sessionID, { archived: false });
  }

  async renameSession(sessionID: string, title: string): Promise<Session | null> {
    return this.updateSession(sessionID, { title });
  }

  async listMessages(
    sessionID: string,
    limit: number = DEFAULT_MESSAGE_LIMIT,
  ): Promise<Message[]> {
    const query = `limit=${encodeURIComponent(String(limit))}`;
    const body = await this.request<unknown>(
      opencodePath(`/api/session/${encodeURIComponent(sessionID)}/message?${query}`),
    );
    return unwrapList<unknown>(body, ["messages"])
      .map(normalizeMessage)
      .filter((message): message is Message => message !== null);
  }

  async messages(
    sessionID: string,
    limit: number = DEFAULT_MESSAGE_LIMIT,
  ): Promise<Message[]> {
    return this.listMessages(sessionID, limit);
  }

  async sendPrompt(sessionID: string, text: string): Promise<void> {
    await this.request<unknown>(
      opencodePath(`/api/session/${encodeURIComponent(sessionID)}/prompt`),
      { method: "POST", body: { text } },
    );
  }

  async prompt(sessionID: string, text: string): Promise<void> {
    return this.sendPrompt(sessionID, text);
  }

  async interrupt(sessionID: string): Promise<void> {
    await this.request<unknown>(
      opencodePath(`/api/session/${encodeURIComponent(sessionID)}/interrupt`),
      { method: "POST" },
    );
  }

  async listPermissions(sessionID: string): Promise<PermissionRequest[]> {
    const body = await this.request<unknown>(
      opencodePath(`/api/session/${encodeURIComponent(sessionID)}/permission`),
    );
    return unwrapList<unknown>(body, ["permissions"])
      .map(normalizePermission)
      .filter((request): request is PermissionRequest => request !== null);
  }

  async permissions(sessionID: string): Promise<PermissionRequest[]> {
    return this.listPermissions(sessionID);
  }

  async replyPermission(
    sessionID: string,
    requestID: string,
    decision: PermissionDecision,
  ): Promise<void> {
    await this.request<unknown>(
      opencodePath(
        `/api/session/${encodeURIComponent(sessionID)}/permission/${encodeURIComponent(requestID)}/reply`,
      ),
      { method: "POST", body: { decision } },
    );
  }

  async replyToPermission(
    sessionID: string,
    requestID: string,
    decision: PermissionDecision,
  ): Promise<void> {
    return this.replyPermission(sessionID, requestID, decision);
  }

  async listQuestions(project: string): Promise<PendingQuestion[]> {
    const body = await this.request<unknown>(
      `${CHAT_QUESTIONS_PATH}?project=${encodeURIComponent(project)}`,
    );
    return normalizePendingQuestions(body);
  }

  async answerQuestion(
    project: string,
    id: string,
    answers: string[][],
    declined: boolean,
  ): Promise<void> {
    await this.request<unknown>(CHAT_QUESTION_ANSWER_PATH, {
      method: "POST",
      body: { project, id, answers: declined ? [] : answers, declined },
    });
  }

  async listModelChoices(): Promise<ModelChoices> {
    const body = await this.request<unknown>(CHAT_MODELS_PATH);
    return normalizeModelChoices(body);
  }

  async listOpencodeModels(): Promise<ModelChoice[]> {
    const body = await this.request<unknown>(opencodePath("/api/model"));
    return normalizeOpencodeModels(body);
  }

  async switchSessionModel(
    sessionID: string,
    providerID: string,
    modelID: string,
  ): Promise<void> {
    await this.request<unknown>(
      opencodePath(`/api/session/${encodeURIComponent(sessionID)}/model`),
      { method: "POST", body: { model: { providerID, id: modelID } } },
    );
  }

  openEvents(
    onEvent: (event: ChatEvent) => void,
    onConnectionState: (state: ConnectionState, error?: ChatApiError) => void,
    options?: EventStreamOptions,
  ): () => void {
    return openEventStream(this.requireToken(), onEvent, onConnectionState, options);
  }

  streamEvents(
    onEvent: (event: ChatEvent) => void,
    onConnectionState: (state: ConnectionState, error?: ChatApiError) => void,
    options?: EventStreamOptions,
  ): () => void {
    return this.openEvents(onEvent, onConnectionState, options);
  }
}

export default ChatApiClient;
