import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  useExternalStoreRuntime,
  type AppendMessage,
  type AssistantRuntime,
  type ThreadMessageLike,
} from "@assistant-ui/react";
import {
  createChatState,
  eventBelongsToSession,
  mergePermissions,
  orderMessages,
  overlayText,
  reduceEvent,
  type ChatState,
  type DeltaOverlay,
} from "@snodo/dispatch-core";
import {
  ChatApiClient,
  DEFAULT_MESSAGE_LIMIT,
  type AssistantMessage,
  type ChatEvent,
  type ConnectionState,
  type Message,
  type MessageError,
  type Part,
  type PermissionDecision,
  type PermissionRequest,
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

function applyOverlay(
  content: UiPart[],
  kind: "text" | "reasoning",
  overlay: string,
): UiPart[] {
  if (overlay.length === 0) {
    return content;
  }
  const storedText = content
    .map((part) => (part.type === kind ? part.text : ""))
    .join("");
  if (overlay.length <= storedText.length) {
    return content;
  }
  const replacement: UiPart =
    kind === "text"
      ? { type: "text", text: overlay }
      : { type: "reasoning", text: overlay };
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
    overlayText(deltas, message.id, "text"),
  );
  content = applyOverlay(
    content,
    "reasoning",
    overlayText(deltas, message.id, "reasoning"),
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
  const [chatState, setChatState] = useState<ChatState>(createChatState);
  const [error, setError] = useState<string | null>(null);

  const sessionRef = useRef<string | null>(currentSession);
  const clientRef = useRef<ChatApiClient>(client);
  const subscribeRef = useRef<ChatEventSubscriber>(subscribe);
  const chatStateRef = useRef<ChatState>(chatState);
  const generationRef = useRef(0);
  const refreshTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  sessionRef.current = currentSession;
  clientRef.current = client;
  subscribeRef.current = subscribe;

  const applyChatState = useCallback((next: ChatState): void => {
    chatStateRef.current = next;
    setChatState(next);
  }, []);

  const updateChatState = useCallback(
    (change: (previous: ChatState) => ChatState): void => {
      applyChatState(change(chatStateRef.current));
    },
    [applyChatState],
  );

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
      setMessages(orderMessages(loaded, DEFAULT_MESSAGE_LIMIT));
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
      const result = reduceEvent(chatStateRef.current, event, target);
      applyChatState(result.state);
      if (result.refresh) {
        scheduleRefresh(target);
      }
    },
    [applyChatState, scheduleRefresh],
  );

  useEffect(() => {
    const target = currentSession;
    generationRef.current += 1;
    const generation = generationRef.current;
    clearRefreshTimer();
    setMessages([]);
    updateChatState(() => createChatState());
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
          updateChatState((previous) => ({
            ...previous,
            permissions: mergePermissions(loaded),
          }));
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
  }, [currentSession, client, clearRefreshTimer, loadHistory, updateChatState]);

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
        updateChatState((previous) => ({
          ...previous,
          permissions: previous.permissions.filter(
            (item) => item.id !== requestId,
          ),
        }));
        setError(null);
      } catch (caught) {
        if (sessionRef.current === target) {
          setError(errorText(caught));
        }
      }
    },
    [currentSession, updateChatState],
  );

  const displayMessages = useMemo(
    () =>
      mergeAssistantRuns(
        messages.map((message) => toThreadMessage(message, chatState.deltas)),
      ),
    [messages, chatState.deltas],
  );
  const agentInfo = useMemo(() => latestAgentInfo(messages), [messages]);

  const runtime = useExternalStoreRuntime<ThreadMessageLike>({
    messages: displayMessages,
    convertMessage: (message) => message,
    isRunning: chatState.running,
    isSendDisabled: readOnly,
    onNew: send,
    onCancel: stop,
  });

  return { runtime, permissions: chatState.permissions, reply, error, agentInfo };
}
