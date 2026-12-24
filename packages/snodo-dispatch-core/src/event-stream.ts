import type {
  ConnectionState,
  FetchLike,
  HeadersProvider,
  OpencodeEvent,
} from "./types.ts";
import { EVENT_RECONNECT_DELAY_MS } from "./constants.ts";
import { OpencodeHttpError } from "./errors.ts";

const DEFAULT_STOP_STATUSES: readonly number[] = [401, 403];

function isRecord(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

/**
 * Parse one Server-Sent-Events frame's joined data text as an opencode event.
 * Malformed frames, non-records and frames without a string type are ignored.
 */
export function parseEventFrame(raw: string): OpencodeEvent | null {
  let value: unknown;
  try {
    value = JSON.parse(raw);
  } catch {
    // Not valid JSON: the stream reader ignores malformed frames.
    return null;
  }
  if (!isRecord(value) || typeof value.type !== "string") {
    return null;
  }
  const event: OpencodeEvent = { type: value.type, data: value.data };
  if (typeof value.sessionId === "string") {
    event.sessionId = value.sessionId;
  }
  if (typeof value.delta === "string") {
    event.delta = value.delta;
  }
  return event;
}

export interface SseDecoder {
  push(text: string): void;
  finish(): void;
}

/**
 * Incrementally decode Server-Sent-Events text. Lines end with LF, CR or CRLF,
 * a blank line emits the collected data lines joined by LF, comment lines and
 * non-data fields are ignored, and frames may be split across pushes.
 */
export function createSseDecoder(onFrame: (raw: string) => void): SseDecoder {
  let buffer = "";
  let dataLines: string[] = [];

  const emitBlock = (): void => {
    if (dataLines.length === 0) {
      return;
    }
    const raw = dataLines.join("\n");
    dataLines = [];
    onFrame(raw);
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

  return {
    push(text: string): void {
      consume(text, false);
    },
    finish(): void {
      consume("", true);
    },
  };
}

export interface OpenEventStreamOptions {
  fetch?: FetchLike;
  headers?: HeadersProvider;
  reconnectDelayMs?: number;
  stopOnStatus?: readonly number[];
}

/**
 * Read an opencode event stream with an injected fetch and headers provider,
 * reconnecting after a short delay. Returns an idempotent stop function.
 */
export function openEventStream(
  url: string,
  onEvent: (event: OpencodeEvent) => void,
  onConnectionState: (state: ConnectionState, error?: unknown) => void,
  options: OpenEventStreamOptions = {},
): () => void {
  const fetchImpl: FetchLike =
    options.fetch ?? ((input, init) => fetch(input, init));
  const headersProvider: HeadersProvider = options.headers ?? (() => ({}));
  const reconnectDelay = options.reconnectDelayMs ?? EVENT_RECONNECT_DELAY_MS;
  const stopOnStatus = options.stopOnStatus ?? DEFAULT_STOP_STATUSES;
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
      const extraHeaders = await headersProvider();
      if (stopped) {
        return;
      }
      const response = await fetchImpl(url, {
        method: "GET",
        headers: {
          Accept: "text/event-stream",
          ...extraHeaders,
        },
        cache: "no-store",
        signal: currentController.signal,
      });
      if (!response.ok) {
        throw new OpencodeHttpError(response.status);
      }
      if (!response.body) {
        throw new Error("Event stream is unavailable");
      }
      if (stopped) {
        return;
      }

      onConnectionState("open");
      reader = response.body.getReader();
      const textDecoder = new TextDecoder();
      const decoder = createSseDecoder((raw) => {
        const event = parseEventFrame(raw);
        if (event !== null) {
          onEvent(event);
        }
      });

      while (!stopped) {
        const { done, value } = await reader.read();
        if (done) {
          break;
        }
        if (value !== undefined) {
          decoder.push(textDecoder.decode(value, { stream: true }));
        }
      }
      if (!stopped) {
        decoder.push(textDecoder.decode());
        decoder.finish();
      }
    } catch (error) {
      if (
        !stopped &&
        error instanceof OpencodeHttpError &&
        stopOnStatus.includes(error.status)
      ) {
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
