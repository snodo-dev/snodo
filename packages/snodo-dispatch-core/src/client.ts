import { DEFAULT_MESSAGE_LIMIT, DEFAULT_SESSION_LIMIT } from "./constants.ts";
import { OpencodeHttpError } from "./errors.ts";
import { openEventStream } from "./event-stream.ts";
import {
  isRecord,
  normalizeMessageList,
  normalizePermissionList,
  normalizeSession,
  normalizeSessionList,
  unwrapData,
} from "./normalize.ts";
import type {
  ConnectionState,
  FetchLike,
  HeadersProvider,
  Message,
  OpencodeEvent,
  PermissionDecision,
  PermissionRequest,
  Session,
  SessionCreateRequest,
  SessionUpdateRequest,
} from "./types.ts";

/** Route builders relative to the client's base path. */
export interface OpencodeRoutes {
  sessions(projectId: string, limit: number): string;
  createSession(): string;
  session(sessionId: string): string;
  messages(sessionId: string, limit: number): string;
  prompt(sessionId: string): string;
  interrupt(sessionId: string): string;
  permissions(sessionId: string): string;
  permissionReply(sessionId: string, requestId: string): string;
  events(): string;
}

/** The opencode 2.x route shapes, with every dynamic part URL-encoded. */
export const opencodeRoutes: OpencodeRoutes = {
  sessions(projectId: string, limit: number): string {
    const query = `project=${encodeURIComponent(projectId)}&limit=${encodeURIComponent(String(limit))}`;
    return `/api/session?${query}`;
  },
  createSession(): string {
    return "/api/session";
  },
  session(sessionId: string): string {
    return `/api/session/${encodeURIComponent(sessionId)}`;
  },
  messages(sessionId: string, limit: number): string {
    const query = `limit=${encodeURIComponent(String(limit))}`;
    return `/api/session/${encodeURIComponent(sessionId)}/message?${query}`;
  },
  prompt(sessionId: string): string {
    return `/api/session/${encodeURIComponent(sessionId)}/prompt`;
  },
  interrupt(sessionId: string): string {
    return `/api/session/${encodeURIComponent(sessionId)}/interrupt`;
  },
  permissions(sessionId: string): string {
    return `/api/session/${encodeURIComponent(sessionId)}/permission`;
  },
  permissionReply(sessionId: string, requestId: string): string {
    return `/api/session/${encodeURIComponent(sessionId)}/permission/${encodeURIComponent(requestId)}/reply`;
  },
  events(): string {
    return "/api/event";
  },
};

export interface OpencodeClientOptions {
  basePath: string;
  routes?: OpencodeRoutes;
  fetch?: FetchLike;
  headers?: HeadersProvider;
}

export type OpencodeHttpMethod = "GET" | "POST" | "PATCH";

export interface OpencodeRequestInit {
  method?: OpencodeHttpMethod;
  body?: unknown;
}

export interface OpencodeStreamOptions {
  reconnectDelayMs?: number;
  stopOnStatus?: readonly number[];
}

export interface OpencodeClient {
  listSessions(projectId: string, limit?: number): Promise<Session[]>;
  createSession(input: SessionCreateRequest): Promise<Session>;
  updateSession(
    sessionId: string,
    patch: SessionUpdateRequest,
  ): Promise<Session | null>;
  listMessages(sessionId: string, limit?: number): Promise<Message[]>;
  sendPrompt(sessionId: string, text: string): Promise<void>;
  interrupt(sessionId: string): Promise<void>;
  listPermissions(sessionId: string): Promise<PermissionRequest[]>;
  replyToPermission(
    sessionId: string,
    requestId: string,
    decision: PermissionDecision,
  ): Promise<void>;
  subscribe(
    onEvent: (event: OpencodeEvent) => void,
    onConnectionState: (state: ConnectionState, error?: unknown) => void,
    streamOptions?: OpencodeStreamOptions,
  ): () => void;
}

function normalizeBasePath(basePath: string): string {
  return basePath.replace(/\/+$/, "");
}

function joinUrl(basePath: string, path: string): string {
  return `${normalizeBasePath(basePath)}${path}`;
}

function resolveFetch(options: OpencodeClientOptions): FetchLike {
  return options.fetch ?? ((input, init) => fetch(input, init));
}

function resolveHeaders(options: OpencodeClientOptions): HeadersProvider {
  return options.headers ?? (() => ({}));
}

/**
 * Request a JSON route relative to the options' base path. The headers
 * provider is consulted before any request runs, so its failures propagate
 * unchanged; fetch failures and malformed JSON get stable messages.
 */
export async function requestJson<T = unknown>(
  options: OpencodeClientOptions,
  path: string,
  init: OpencodeRequestInit = {},
): Promise<T | undefined> {
  const extraHeaders = await resolveHeaders(options)();
  const headers: Record<string, string> = {
    Accept: "application/json",
    ...extraHeaders,
  };
  const requestInit: RequestInit = {
    method: init.method ?? "GET",
    headers,
  };
  if (init.body !== undefined) {
    headers["Content-Type"] = "application/json";
    requestInit.body = JSON.stringify(init.body);
  }

  const fetchImpl = resolveFetch(options);
  let response: Response;
  try {
    response = await fetchImpl(joinUrl(options.basePath, path), requestInit);
  } catch {
    throw new Error("Opencode request failed");
  }
  if (!response.ok) {
    throw new OpencodeHttpError(response.status);
  }
  if (response.status === 204) {
    return undefined;
  }

  const text = await response.text();
  if (text.length === 0) {
    return undefined;
  }
  try {
    return JSON.parse(text) as T;
  } catch {
    throw new Error("Opencode response was not valid JSON");
  }
}

/** Build an opencode client bound to injected routes, fetch and headers. */
export function createOpencodeClient(
  options: OpencodeClientOptions,
): OpencodeClient {
  const routes = options.routes ?? opencodeRoutes;

  return {
    async listSessions(
      projectId: string,
      limit: number = DEFAULT_SESSION_LIMIT,
    ): Promise<Session[]> {
      const body = await requestJson<unknown>(
        options,
        routes.sessions(projectId, limit),
      );
      return normalizeSessionList(body);
    },

    async createSession(input: SessionCreateRequest): Promise<Session> {
      const body = await requestJson<unknown>(options, routes.createSession(), {
        method: "POST",
        body: input,
      });
      return normalizeSession(unwrapData<Session>(body));
    },

    async updateSession(
      sessionId: string,
      patch: SessionUpdateRequest,
    ): Promise<Session | null> {
      const body = await requestJson<unknown>(options, routes.session(sessionId), {
        method: "PATCH",
        body: patch,
      });
      const data = unwrapData<unknown>(body);
      return isRecord(data) ? normalizeSession(data) : null;
    },

    async listMessages(
      sessionId: string,
      limit: number = DEFAULT_MESSAGE_LIMIT,
    ): Promise<Message[]> {
      const body = await requestJson<unknown>(
        options,
        routes.messages(sessionId, limit),
      );
      return normalizeMessageList(body);
    },

    async sendPrompt(sessionId: string, text: string): Promise<void> {
      await requestJson<unknown>(options, routes.prompt(sessionId), {
        method: "POST",
        body: { text },
      });
    },

    async interrupt(sessionId: string): Promise<void> {
      await requestJson<unknown>(options, routes.interrupt(sessionId), {
        method: "POST",
      });
    },

    async listPermissions(sessionId: string): Promise<PermissionRequest[]> {
      const body = await requestJson<unknown>(
        options,
        routes.permissions(sessionId),
      );
      return normalizePermissionList(body);
    },

    async replyToPermission(
      sessionId: string,
      requestId: string,
      decision: PermissionDecision,
    ): Promise<void> {
      await requestJson<unknown>(
        options,
        routes.permissionReply(sessionId, requestId),
        { method: "POST", body: { decision } },
      );
    },

    subscribe(
      onEvent: (event: OpencodeEvent) => void,
      onConnectionState: (state: ConnectionState, error?: unknown) => void,
      streamOptions: OpencodeStreamOptions = {},
    ): () => void {
      const url = joinUrl(options.basePath, routes.events());
      return openEventStream(url, onEvent, onConnectionState, {
        fetch: resolveFetch(options),
        headers: resolveHeaders(options),
        reconnectDelayMs: streamOptions.reconnectDelayMs,
        stopOnStatus: streamOptions.stopOnStatus,
      });
    },
  };
}
