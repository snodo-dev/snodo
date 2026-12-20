import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  useExternalStoreRuntime,
  type AppendMessage,
  type AssistantRuntime,
  type ThreadMessageLike,
} from "@assistant-ui/react";
import {
  ChatApiClient,
  DEFAULT_MESSAGE_LIMIT,
  normalizePermission,
  type AssistantMessage,
  type ChatEvent,
  type ConnectionState,
  type Message,
  type MessageError,
  type Part,
  type PermissionDecision,
  type PermissionRepliedData,
  type PermissionRequest,
  type SessionDeltaData,
  type ToolPart,
} from "./api";

const REFRESH_DEBOUNCE_MS = 120;

export type ChatEventSubscriber = (
  onEvent: (event: ChatEvent) => void,
  onConnectionState: (state: ConnectionState) => void,
) => (() => void) | void;

export interface UseChatResult {
  runtime: AssistantRuntime;
  permissions: PermissionRequest[];
  reply: (requestId: string, decision: PermissionDecision) => Promise<void>;
  error: string | null;
  agentInfo: AgentInfo | null;
}

interface DeltaEntry {
  text: string;
  reasoning: string;
}

type DeltaOverlay = Record<string, Record<string, DeltaEntry>>;

type ThreadContentPart = Exclude<ThreadMessageLike["content"], string>[number];
type ToolCallArgs = NonNullable<
  Extract<ThreadContentPart, { type: "tool-call" }>["args"]
>;

type UiPart =
  | { type: "text"; text: string }
  | { type: "reasoning"; text: string }
  | {
      type: "tool-call";
      toolCallId: string;
      toolName: string;
      args: ToolCallArgs;
      argsText: string;
      result?: string;
      isError?: boolean;
    };

const defaultClient = new ChatApiClient();
let defaultClientReady = false;
let defaultClientReadyPromise: Promise<void> | null = null;

function ensureClientReady(client: ChatApiClient): Promise<void> {
  if (client !== defaultClient || defaultClientReady) {
    return Promise.resolve();
  }
  if (defaultClientReadyPromise === null) {
    defaultClientReadyPromise = client.status().then(
      () => {
        defaultClientReady = true;
        defaultClientReadyPromise = null;
      },
      (caught: unknown) => {
        defaultClientReadyPromise = null;
        throw caught;
      },
    );
  }
  return defaultClientReadyPromise;
}

function errorText(caught: unknown): string {
  if (caught instanceof Error) {
    return caught.message;
  }
  if (typeof caught === "string") {
    return caught;
  }
  return String(caught);
}

function formatMessageError(
  error: MessageError | string | null | undefined,
): string | null {
  if (error === null || error === undefined) {
    return null;
  }
  if (typeof error === "string") {
    return error.length > 0 ? error : null;
  }
  return typeof error.message === "string" && error.message.length > 0
    ? error.message
    : null;
}

function fallbackMessageText(message: AssistantMessage): string | null {
  if (message.retry) {
    return `Retrying (attempt ${message.retry.attempt}): ${message.retry.error}`;
  }
  return formatMessageError(message.error);
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function convertToolPart(part: ToolPart): UiPart {
  const args: ToolCallArgs = isRecord(part.state.input)
    ? (part.state.input as ToolCallArgs)
    : {};
  const finished =
    part.state.status === "completed" || part.state.status === "error";
  const result = finished
    ? part.state.content
        .filter((item) => item.type === "text")
        .map((item) => item.text)
        .join("\n")
    : undefined;
  return {
    type: "tool-call",
    toolCallId: part.id,
    toolName: part.name,
    args,
    argsText: JSON.stringify(args, null, 2) ?? "{}",
    ...(finished
      ? { result, isError: part.state.status === "error" }
      : {}),
  };
}

function convertPart(part: Part): UiPart {
  if (part.type === "text") {
    return { type: "text", text: part.text };
  }
  if (part.type === "reasoning") {
    return { type: "reasoning", text: part.text };
  }
  return convertToolPart(part);
}

function overlayTextFor(
  deltas: DeltaOverlay,
  messageID: string,
  kind: "text" | "reasoning",
): string {
  const entries = deltas[messageID];
  if (!entries) {
    return "";
  }
  return Object.keys(entries)
    .map((ordinal) => ({ ordinal: Number(ordinal), entry: entries[ordinal] }))
    .sort((a, b) => a.ordinal - b.ordinal)
    .map(({ entry }) => entry[kind])
    .join("");
}

function applyOverlay(
  content: UiPart[],
  kind: "text" | "reasoning",
  overlayText: string,
): UiPart[] {
  if (overlayText.length === 0) {
    return content;
  }
  const storedText = content
    .map((part) => (part.type === kind ? part.text : ""))
    .join("");
  if (overlayText.length <= storedText.length) {
    return content;
  }
  const replacement: UiPart =
    kind === "text"
      ? { type: "text", text: overlayText }
      : { type: "reasoning", text: overlayText };
  const result: UiPart[] = [];
  let replaced = false;
  for (const part of content) {
    if (part.type !== kind) {
      result.push(part);
    } else if (!replaced) {
      result.push(replacement);
      replaced = true;
    }
  }
  if (!replaced) {
    result.push(replacement);
  }
  return result;
}

function toThreadMessage(
  message: Message,
  deltas: DeltaOverlay,
): ThreadMessageLike {
  const createdAt = new Date(message.time.created);
  if (message.type === "user") {
    return {
      role: "user",
      id: message.id,
      createdAt,
      content: [{ type: "text", text: message.text }],
    };
  }

  let content: UiPart[] = message.content.map(convertPart);
  content = applyOverlay(
    content,
    "text",
    overlayTextFor(deltas, message.id, "text"),
  );
  content = applyOverlay(
    content,
    "reasoning",
    overlayTextFor(deltas, message.id, "reasoning"),
  );

  const fallback = fallbackMessageText(message);
  if (content.length === 0 && fallback !== null) {
    content = [{ type: "text", text: `*${fallback}*` }];
  }

  const hasError = message.error !== null && message.error !== undefined && message.error !== "";
  const converted: ThreadMessageLike = {
    role: "assistant",
    id: message.id,
    createdAt,
    content,
    metadata: { custom: agentCustom(message) },
  };
  if (hasError) {
    return {
      ...converted,
      status: {
        type: "incomplete",
        reason: "error",
        error: formatMessageError(message.error) ?? "error",
      },
    };
  }
  return converted;
}

export interface AgentInfo {
  agent: string;
  model: string;
}

function modelLabel(model: AssistantMessage["model"]): string {
  if (model === undefined) {
    return "";
  }
  return model.providerID.length > 0 ? `${model.providerID}/${model.id}` : model.id;
}

function agentCustom(message: AssistantMessage): Record<string, string> {
  return { agent: message.agent ?? "", model: modelLabel(message.model) };
}

/** The agent and model of the newest assistant reply, when opencode names them. */
export function latestAgentInfo(messages: readonly Message[]): AgentInfo | null {
  for (let index = messages.length - 1; index >= 0; index -= 1) {
    const message = messages[index];
    if (message.type === "assistant" && (message.agent !== undefined || message.model !== undefined)) {
      return { agent: message.agent ?? "", model: modelLabel(message.model) };
    }
  }
  return null;
}

/**
 * Join the assistant messages that follow one another into one reply, so the
 * page can fold the agent's working steps under a single heading and show the
 * closing answer on its own.
 */
function mergeAssistantRuns(messages: readonly ThreadMessageLike[]): ThreadMessageLike[] {
  const merged: ThreadMessageLike[] = [];
  for (const message of messages) {
    const previous = merged[merged.length - 1];
    if (
      message.role !== "assistant" ||
      previous === undefined ||
      previous.role !== "assistant" ||
      typeof previous.content === "string" ||
      typeof message.content === "string"
    ) {
      merged.push(message);
      continue;
    }
    merged[merged.length - 1] = {
      ...previous,
      content: [...previous.content, ...message.content],
      metadata: message.metadata ?? previous.metadata,
      status: message.status ?? previous.status,
    };
  }
  return merged;
}

function orderMessages(messages: readonly Message[]): Message[] {
  return [...messages]
    .sort((a, b) => a.time.created - b.time.created)
    .slice(-DEFAULT_MESSAGE_LIMIT);
}

function mergePermissions(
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

function eventBelongsToSession(event: ChatEvent, sessionID: string): boolean {
  const data = event.data;
  if (data !== null && typeof data === "object" && "sessionID" in data) {
    const eventSession = (data as { sessionID?: unknown }).sessionID;
    if (typeof eventSession === "string" && eventSession !== sessionID) {
      return false;
    }
  }
  return true;
}

function shouldRefresh(eventType: string): boolean {
  return (
    eventType.startsWith("session.step.") ||
    eventType.startsWith("session.tool.") ||
    eventType.startsWith("session.text.end") ||
    eventType.startsWith("session.reasoning.end") ||
    eventType.startsWith("session.execution.") ||
    eventType === "session.retry" ||
    eventType.startsWith("session.retry.") ||
    eventType === "session.inbox" ||
    eventType.startsWith("session.inbox.") ||
    eventType === "session.idle"
  );
}

function appendMessageText(message: AppendMessage): string {
  return message.content
    .map((part) => (part.type === "text" ? part.text : ""))
    .join("");
}

/**
 * Turn an opencode session into the assistant-ui thread runtime and the
 * pending permission questions that need an operator decision.
 *
 * The event stream is injected so the page can share its authenticated client
 * with the hook. When no client is given, the hook uses its own in-memory
 * client and gets the page token from the status route before its first route.
 */
export function useChat(
  sessionId: string | null | undefined,
  subscribe: ChatEventSubscriber,
  readOnly = false,
  providedClient?: ChatApiClient,
  onPromptSent?: (text: string) => void,
): UseChatResult {
  const promptSentRef = useRef(onPromptSent);
  promptSentRef.current = onPromptSent;
  const currentSession =
    sessionId !== null && sessionId !== undefined && sessionId.length > 0
      ? sessionId
      : null;
  const client = providedClient ?? defaultClient;

  const [messages, setMessages] = useState<Message[]>([]);
  const [running, setRunning] = useState(false);
  const [permissions, setPermissions] = useState<PermissionRequest[]>([]);
  const [deltas, setDeltas] = useState<DeltaOverlay>({});
  const [error, setError] = useState<string | null>(null);

  const sessionRef = useRef<string | null>(currentSession);
  const clientRef = useRef<ChatApiClient>(client);
  const subscribeRef = useRef<ChatEventSubscriber>(subscribe);
  const generationRef = useRef(0);
  const refreshTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  sessionRef.current = currentSession;
  clientRef.current = client;
  subscribeRef.current = subscribe;

  const clearRefreshTimer = useCallback((): void => {
    if (refreshTimerRef.current !== null) {
      clearTimeout(refreshTimerRef.current);
      refreshTimerRef.current = null;
    }
  }, []);

  const loadHistory = useCallback(async (target: string): Promise<void> => {
    const generation = generationRef.current;
    try {
      await ensureClientReady(clientRef.current);
      const loaded = await clientRef.current.listMessages(
        target,
        DEFAULT_MESSAGE_LIMIT,
      );
      if (generationRef.current !== generation || sessionRef.current !== target) {
        return;
      }
      setMessages(orderMessages(loaded));
      setError(null);
    } catch (caught) {
      if (generationRef.current === generation && sessionRef.current === target) {
        setError(errorText(caught));
      }
    }
  }, []);

  const scheduleRefresh = useCallback(
    (target: string): void => {
      if (refreshTimerRef.current !== null) {
        clearTimeout(refreshTimerRef.current);
      }
      const generation = generationRef.current;
      refreshTimerRef.current = setTimeout(() => {
        refreshTimerRef.current = null;
        if (generationRef.current === generation && sessionRef.current === target) {
          void loadHistory(target);
        }
      }, REFRESH_DEBOUNCE_MS);
    },
    [loadHistory],
  );

  const handleEvent = useCallback(
    (target: string, event: ChatEvent): void => {
      if (!eventBelongsToSession(event, target)) {
        return;
      }

      if (event.type === "session.text.delta" || event.type === "session.reasoning.delta") {
        const data = event.data as SessionDeltaData | null | undefined;
        if (
          data === null ||
          data === undefined ||
          typeof data.assistantMessageID !== "string" ||
          typeof data.delta !== "string" ||
          typeof data.ordinal !== "number"
        ) {
          return;
        }
        const messageID = data.assistantMessageID;
        const ordinal = String(data.ordinal);
        const delta = data.delta;
        const kind = event.type === "session.text.delta" ? "text" : "reasoning";
        setDeltas((previous) => {
          const forMessage = previous[messageID] ?? {};
          const existing = forMessage[ordinal] ?? { text: "", reasoning: "" };
          return {
            ...previous,
            [messageID]: {
              ...forMessage,
              [ordinal]: {
                text: existing.text + (kind === "text" ? delta : ""),
                reasoning: existing.reasoning + (kind === "reasoning" ? delta : ""),
              },
            },
          };
        });
        return;
      }

      if (event.type === "permission.asked") {
        const request = normalizePermission(event.data);
        if (request === null) {
          return;
        }
        setPermissions((previous) => {
          if (previous.some((item) => item.id === request.id)) {
            return previous.map((item) => (item.id === request.id ? request : item));
          }
          return [...previous, request];
        });
        return;
      }

      if (event.type === "permission.replied") {
        const data = event.data as PermissionRepliedData | null | undefined;
        if (
          data === null ||
          data === undefined ||
          typeof data.requestID !== "string"
        ) {
          return;
        }
        setPermissions((previous) =>
          previous.filter((item) => item.id !== data.requestID),
        );
        return;
      }

      if (event.type === "session.execution.started") {
        setRunning(true);
      } else if (
        event.type === "session.execution.succeeded" ||
        event.type === "session.execution.failed" ||
        event.type === "session.execution.interrupted" ||
        event.type === "session.idle"
      ) {
        setRunning(false);
      }

      if (shouldRefresh(event.type)) {
        scheduleRefresh(target);
      }
    },
    [scheduleRefresh],
  );

  useEffect(() => {
    const target = currentSession;
    generationRef.current += 1;
    const generation = generationRef.current;
    clearRefreshTimer();
    setMessages([]);
    setRunning(false);
    setPermissions([]);
    setDeltas({});
    setError(null);

    if (target !== null) {
      const stillCurrent = (): boolean =>
        generationRef.current === generation && sessionRef.current === target;

      void loadHistory(target);
      void (async () => {
        try {
          await ensureClientReady(clientRef.current);
          const loaded = await clientRef.current.listPermissions(target);
          if (!stillCurrent()) {
            return;
          }
          setPermissions(mergePermissions(loaded));
        } catch (caught) {
          if (stillCurrent()) {
            setError(errorText(caught));
          }
        }
      })();
    }

    return () => {
      if (generationRef.current === generation) {
        generationRef.current += 1;
      }
      clearRefreshTimer();
    };
  }, [currentSession, client, clearRefreshTimer, loadHistory]);

  useEffect(() => {
    if (currentSession === null) {
      return;
    }
    let active = true;
    const unsubscribe = subscribeRef.current(
      (event) => {
        if (active) {
          handleEvent(currentSession, event);
        }
      },
      () => undefined,
    );
    return () => {
      active = false;
      if (typeof unsubscribe === "function") {
        unsubscribe();
      }
    };
  }, [currentSession, handleEvent]);

  const send = useCallback(
    async (message: AppendMessage): Promise<void> => {
      if (readOnly || currentSession === null) {
        return;
      }
      const target = currentSession;
      const text = appendMessageText(message);
      if (text.trim().length === 0) {
        return;
      }
      promptSentRef.current?.(text);
      try {
        await ensureClientReady(clientRef.current);
        await clientRef.current.sendPrompt(target, text);
        if (sessionRef.current !== target) {
          return;
        }
        setError(null);
        await loadHistory(target);
      } catch (caught) {
        if (sessionRef.current === target) {
          setError(errorText(caught));
        }
      }
    },
    [readOnly, currentSession, loadHistory],
  );

  const stop = useCallback(async (): Promise<void> => {
    if (currentSession === null) {
      return;
    }
    const target = currentSession;
    try {
      await ensureClientReady(clientRef.current);
      await clientRef.current.interrupt(target);
      if (sessionRef.current === target) {
        setError(null);
      }
    } catch (caught) {
      if (sessionRef.current === target) {
        setError(errorText(caught));
      }
    }
  }, [currentSession]);

  const reply = useCallback(
    async (requestId: string, decision: PermissionDecision): Promise<void> => {
      if (currentSession === null) {
        return;
      }
      const target = currentSession;
      try {
        await ensureClientReady(clientRef.current);
        await clientRef.current.replyPermission(target, requestId, decision);
        if (sessionRef.current !== target) {
          return;
        }
        setPermissions((previous) =>
          previous.filter((item) => item.id !== requestId),
        );
        setError(null);
      } catch (caught) {
        if (sessionRef.current === target) {
          setError(errorText(caught));
        }
      }
    },
    [currentSession],
  );

  const displayMessages = useMemo(
    () => mergeAssistantRuns(messages.map((message) => toThreadMessage(message, deltas))),
    [messages, deltas],
  );
  const agentInfo = useMemo(() => latestAgentInfo(messages), [messages]);

  const runtime = useExternalStoreRuntime<ThreadMessageLike>({
    messages: displayMessages,
    convertMessage: (message) => message,
    isRunning: running,
    isSendDisabled: readOnly,
    onNew: send,
    onCancel: stop,
  });

  return { runtime, permissions, reply, error, agentInfo };
}
