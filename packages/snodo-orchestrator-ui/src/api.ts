/**
 * Typed client for the dashboard chat routes and the opencode 2.x routes they
 * forward. Every request is same-origin, so no base URL is accepted.
 *
 * This module is the only place that knows the dashboard chat paths and the
 * opencode paths behind the `/api/chat/oc` prefix. The page token is held in
 * memory only and is sent in `X-Snodo-Page-Token` on every request except
 * `GET /api/chat/status`.
 */

import {
  DEFAULT_MESSAGE_LIMIT,
  DEFAULT_SESSION_LIMIT,
  EVENT_RECONNECT_DELAY_MS,
  OpencodeHttpError,
  createOpencodeClient,
  isRecord,
  normalizePermission,
  openEventStream as openOpencodeEventStream,
  opencodeRoutes,
  unwrapData,
  unwrapList,
} from "@snodo/dispatch-core";
import type {
  ConnectionState,
  Message,
  OpencodeClient,
  OpencodeEvent,
  Part,
  PermissionDecision,
  PermissionRepliedData,
  PermissionRequest,
  Session,
  SessionCreateRequest,
  SessionDeltaData,
  SessionMetadata,
  SessionUpdateRequest,
} from "@snodo/dispatch-core";

export {
  DEFAULT_MESSAGE_LIMIT,
  DEFAULT_SESSION_LIMIT,
  EVENT_RECONNECT_DELAY_MS,
  OpencodeHttpError,
  normalizePermission,
};
export type {
  AssistantMessage,
  MessageError,
  MessageRetry,
  MessageTime,
  ModelRef,
  ReasoningPart,
  SessionLocation,
  SessionTime,
  TextPart,
  ToolContent,
  ToolPart,
  ToolState,
  ToolStatus,
  UserMessage,
} from "@snodo/dispatch-core";
export type {
  ConnectionState,
  Message,
  OpencodeEvent,
  Part,
  PermissionDecision,
  PermissionRepliedData,
  PermissionRequest,
  Session,
  SessionCreateRequest,
  SessionDeltaData,
  SessionMetadata,
  SessionUpdateRequest,
};

export type MessagePart = Part;

export const PAGE_TOKEN_HEADER = "X-Snodo-Page-Token";
export const CHAT_STATUS_PATH = "/api/chat/status";
export const CHAT_START_PATH = "/api/chat/start";
export const CHAT_STOP_PATH = "/api/chat/stop";
export const OPENCODE_PREFIX = "/api/chat/oc";
export const CHAT_QUESTIONS_PATH = "/api/chat/questions";
export const CHAT_QUESTION_ANSWER_PATH = "/api/chat/questions/answer";
export const CHAT_MODELS_PATH = "/api/chat/models";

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

export type ChatEvent<TType extends string = string, TData = unknown> =
  OpencodeEvent<TType, TData>;

export type SessionDeltaEvent = ChatEvent<
  "session.text.delta" | "session.reasoning.delta",
  SessionDeltaData
>;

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
  if (!isRecord(raw) || typeof raw.question !== "string" || raw.question.length === 0) {
    return null;
  }
  const options: AskOption[] = [];
  if (Array.isArray(raw.options)) {
    for (const entry of raw.options) {
      if (isRecord(entry) && typeof entry.label === "string" && entry.label.length > 0) {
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
  const list = isRecord(raw) && Array.isArray(raw.questions) ? raw.questions : [];
  const result: PendingQuestion[] = [];
  for (const entry of list) {
    if (!isRecord(entry) || typeof entry.id !== "string" || !Array.isArray(entry.questions)) {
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
  const list = isRecord(raw) && Array.isArray(raw.models) ? raw.models : [];
  for (const entry of list) {
    if (
      isRecord(entry) &&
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
  const fallback = isRecord(raw) && typeof raw.default === "string" ? raw.default : null;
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
    if (!isRecord(entry) || entry.enabled === false) {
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

export function isStaleTokenError(error: unknown): error is OpencodeHttpError {
  return error instanceof OpencodeHttpError && error.status === 403;
}

export class ChatApiError extends OpencodeHttpError {
  constructor(status: number) {
    super(status, `Chat request failed with status ${status}`);
    this.name = "ChatApiError";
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

/**
 * Read the opencode event stream through the dashboard proxy with fetch and a
 * stream reader, reconnecting after a short delay. Returns a stop function.
 */
export function openEventStream(
  pageToken: string,
  onEvent: (event: ChatEvent) => void,
  onConnectionState: (state: ConnectionState, error?: OpencodeHttpError) => void,
  options: EventStreamOptions = {},
): () => void {
  if (!pageToken) {
    throw new Error("Chat page token is missing");
  }
  // The library sets stopped = true and calls onConnectionState("closed", error)
  // when stopOnStatus rejects the page token.
  return openOpencodeEventStream(
    opencodePath(opencodeRoutes.events()),
    (event) => onEvent(event),
    (state, error) => {
      onConnectionState(
        state,
        error instanceof OpencodeHttpError ? error : undefined,
      );
    },
    {
      headers: () => ({ [PAGE_TOKEN_HEADER]: pageToken }),
      reconnectDelayMs: options.reconnectDelayMs ?? EVENT_RECONNECT_DELAY_MS,
      stopOnStatus: [403],
    },
  );
}

/** In-memory, same-origin client for the dashboard chat and opencode routes. */
export class ChatApiClient {
  private token: string | null;
  private coreClient: OpencodeClient | null = null;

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

  private core(): OpencodeClient {
    if (this.coreClient === null) {
      this.coreClient = createOpencodeClient({
        basePath: OPENCODE_PREFIX,
        headers: () => ({ [PAGE_TOKEN_HEADER]: this.requireToken() }),
      });
    }
    return this.coreClient;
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
    return this.core().listSessions(projectID, limit);
  }

  async sessions(
    projectID: string,
    limit: number = DEFAULT_SESSION_LIMIT,
  ): Promise<Session[]> {
    return this.listSessions(projectID, limit);
  }

  async createSession(input: SessionCreateRequest): Promise<Session> {
    return this.core().createSession(input);
  }

  /** Update a session; opencode may answer with an empty body, which gives null. */
  async updateSession(
    sessionID: string,
    patch: SessionUpdateRequest,
  ): Promise<Session | null> {
    return this.core().updateSession(sessionID, patch);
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
    return this.core().listMessages(sessionID, limit);
  }

  async messages(
    sessionID: string,
    limit: number = DEFAULT_MESSAGE_LIMIT,
  ): Promise<Message[]> {
    return this.listMessages(sessionID, limit);
  }

  async sendPrompt(sessionID: string, text: string): Promise<void> {
    await this.core().sendPrompt(sessionID, text);
  }

  async prompt(sessionID: string, text: string): Promise<void> {
    return this.sendPrompt(sessionID, text);
  }

  async interrupt(sessionID: string): Promise<void> {
    await this.core().interrupt(sessionID);
  }

  async listPermissions(sessionID: string): Promise<PermissionRequest[]> {
    return this.core().listPermissions(sessionID);
  }

  async permissions(sessionID: string): Promise<PermissionRequest[]> {
    return this.listPermissions(sessionID);
  }

  async replyPermission(
    sessionID: string,
    requestID: string,
    decision: PermissionDecision,
  ): Promise<void> {
    await this.core().replyToPermission(sessionID, requestID, decision);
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
    onConnectionState: (state: ConnectionState, error?: OpencodeHttpError) => void,
    options?: EventStreamOptions,
  ): () => void {
    return openEventStream(this.requireToken(), onEvent, onConnectionState, options);
  }

  streamEvents(
    onEvent: (event: ChatEvent) => void,
    onConnectionState: (state: ConnectionState, error?: OpencodeHttpError) => void,
    options?: EventStreamOptions,
  ): () => void {
    return this.openEvents(onEvent, onConnectionState, options);
  }
}

export default ChatApiClient;
