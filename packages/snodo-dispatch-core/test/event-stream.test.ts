import { strict as assert } from "node:assert";
import { test } from "node:test";
import {
  createSseDecoder,
  openEventStream,
  parseEventFrame,
} from "../src/event-stream.ts";
import { OpencodeHttpError } from "../src/errors.ts";
import type {
  ConnectionState,
  FetchLike,
  OpencodeEvent,
} from "../src/types.ts";

const encoder = new TextEncoder();

function sseResponse(chunks: readonly string[]): Response {
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      for (const chunk of chunks) {
        controller.enqueue(encoder.encode(chunk));
      }
      controller.close();
    },
  });
  return new Response(body, { status: 200 });
}

function hangingResponse(signal?: AbortSignal | null): Response {
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      signal?.addEventListener("abort", () => {
        controller.close();
      });
    },
  });
  return new Response(body, { status: 200 });
}

function delay(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function waitFor(
  check: () => boolean,
  timeoutMs = 1000,
): Promise<void> {
  const started = Date.now();
  while (!check()) {
    if (Date.now() - started > timeoutMs) {
      throw new Error("timed out waiting for condition");
    }
    await delay(1);
  }
}

interface StateEntry {
  state: ConnectionState;
  error?: unknown;
}

test("parseEventFrame carries sessionId and delta strings", () => {
  const raw = JSON.stringify({
    type: "message",
    data: { id: "m1" },
    sessionId: "s1",
    delta: "chunk",
  });
  assert.deepEqual(parseEventFrame(raw), {
    type: "message",
    data: { id: "m1" },
    sessionId: "s1",
    delta: "chunk",
  });
});

test("parseEventFrame ignores non-string sessionId and delta", () => {
  const raw = JSON.stringify({
    type: "message",
    data: 42,
    sessionId: 7,
    delta: { text: "no" },
  });
  assert.deepEqual(parseEventFrame(raw), { type: "message", data: 42 });
});

test("parseEventFrame leaves data undefined when it is absent", () => {
  const event = parseEventFrame(JSON.stringify({ type: "ping" }));
  assert.ok(event !== null);
  assert.equal(event.type, "ping");
  assert.equal(event.data, undefined);
});

test("parseEventFrame returns null for unusable frames", () => {
  assert.equal(parseEventFrame("not json"), null);
  assert.equal(parseEventFrame("[]"), null);
  assert.equal(parseEventFrame("null"), null);
  assert.equal(parseEventFrame(JSON.stringify({ data: 1 })), null);
  assert.equal(parseEventFrame(JSON.stringify({ type: 5, data: 1 })), null);
});

test("decoder reassembles a frame split across pushes", () => {
  const frames: string[] = [];
  const decoder = createSseDecoder((raw) => frames.push(raw));
  decoder.push('data: {"type":"message",');
  decoder.push('"data":1}\n\n');
  assert.deepEqual(frames, ['{"type":"message","data":1}']);
});

test("decoder handles LF and CR line endings", () => {
  const frames: string[] = [];
  const decoder = createSseDecoder((raw) => frames.push(raw));
  decoder.push('data: {"type":"lf","data":1}\n\n');
  decoder.push('data: {"type":"cr","data":2}\r\r');
  decoder.push('data: {"type":"crlf","data":3}\r\n\r\n');
  decoder.finish();
  assert.deepEqual(frames, [
    '{"type":"lf","data":1}',
    '{"type":"cr","data":2}',
    '{"type":"crlf","data":3}',
  ]);
});

test("decoder ignores comment lines and blank blocks without data", () => {
  const frames: string[] = [];
  const decoder = createSseDecoder((raw) => frames.push(raw));
  decoder.push("\n\n: keepalive\n\n");
  decoder.push(': comment\ndata: {"type":"visible","data":1}\n\n');
  assert.deepEqual(frames, ['{"type":"visible","data":1}']);
});

test("decoder accepts a data line without the leading space", () => {
  const frames: string[] = [];
  const decoder = createSseDecoder((raw) => frames.push(raw));
  decoder.push('data:{"type":"tight","data":1}\n\n');
  assert.deepEqual(frames, ['{"type":"tight","data":1}']);
});

test("decoder joins multiple data lines with a line feed", () => {
  const frames: string[] = [];
  const decoder = createSseDecoder((raw) => frames.push(raw));
  decoder.push('data: {"type":"joined",\ndata: "data":[1,2]}\n\n');
  assert.deepEqual(frames, ['{"type":"joined",\n"data":[1,2]}']);
  assert.deepEqual(parseEventFrame(frames[0]), {
    type: "joined",
    data: [1, 2],
  });
});

test("decoder ignores other fields", () => {
  const frames: string[] = [];
  const decoder = createSseDecoder((raw) => frames.push(raw));
  decoder.push(
    'event: message\nid: 7\nretry: 10\ndata: {"type":"t","data":1}\n\n',
  );
  assert.deepEqual(frames, ['{"type":"t","data":1}']);
});

test("finish flushes a last frame with no blank line after it", () => {
  const frames: string[] = [];
  const decoder = createSseDecoder((raw) => frames.push(raw));
  decoder.push('data: {"type":"last","data":1}');
  assert.deepEqual(frames, []);
  decoder.finish();
  assert.deepEqual(frames, ['{"type":"last","data":1}']);
});

test("openEventStream delivers events in order and reports connecting then open", async () => {
  const events: OpencodeEvent[] = [];
  const states: ConnectionState[] = [];
  const fetchImpl: FetchLike = async () =>
    sseResponse([
      'data: {"type":"first","data":1}\n\n',
      'data: {"type":"second","data":2}\n\n',
    ]);
  const stop = openEventStream(
    "http://example.test/event",
    (event) => events.push(event),
    (state) => states.push(state),
    { fetch: fetchImpl, reconnectDelayMs: 1000 },
  );
  await waitFor(() => events.length === 2);
  stop();
  assert.deepEqual(events, [
    { type: "first", data: 1 },
    { type: "second", data: 2 },
  ]);
  assert.equal(states[0], "connecting");
  assert.equal(states[1], "open");
  assert.equal(states.at(-1), "closed");
});

test("openEventStream sends the accept header and injected headers", async () => {
  const requests: Array<{ input: string; init?: RequestInit }> = [];
  const fetchImpl: FetchLike = async (input, init) => {
    requests.push({ input, init });
    return hangingResponse(init?.signal);
  };
  const stop = openEventStream(
    "http://example.test/events",
    () => {},
    () => {},
    {
      fetch: fetchImpl,
      headers: async () => ({
        "X-Page-Token": "secret",
        "X-Extra": "yes",
      }),
      reconnectDelayMs: 5,
    },
  );
  await waitFor(() => requests.length === 1);
  stop();
  const request = requests[0];
  assert.equal(request.input, "http://example.test/events");
  assert.equal(request.init?.method, "GET");
  assert.equal(request.init?.cache, "no-store");
  assert.ok(request.init?.signal instanceof AbortSignal);
  const headers = request.init?.headers as Record<string, string>;
  assert.equal(headers.Accept, "text/event-stream");
  assert.equal(headers["X-Page-Token"], "secret");
  assert.equal(headers["X-Extra"], "yes");
});

test("a stream that ends reconnects after the configured delay", async () => {
  const events: OpencodeEvent[] = [];
  const states: ConnectionState[] = [];
  const requestTimes: number[] = [];
  let calls = 0;
  const fetchImpl: FetchLike = async (_input, init) => {
    calls += 1;
    requestTimes.push(Date.now());
    if (calls === 1) {
      return sseResponse(['data: {"type":"first","data":1}\n\n']);
    }
    return hangingResponse(init?.signal);
  };
  const stop = openEventStream(
    "http://example.test/events",
    (event) => events.push(event),
    (state) => states.push(state),
    { fetch: fetchImpl, headers: () => ({}), reconnectDelayMs: 30 },
  );
  await waitFor(() => calls >= 2);
  stop();
  assert.equal(calls, 2);
  assert.ok(requestTimes[1] - requestTimes[0] >= 20);
  assert.deepEqual(events, [{ type: "first", data: 1 }]);
  assert.ok(states.includes("reconnecting"));
  assert.equal(states[0], "connecting");
});

test("a non-ok 500 response reconnects", async () => {
  const states: ConnectionState[] = [];
  let calls = 0;
  const fetchImpl: FetchLike = async (_input, init) => {
    calls += 1;
    if (calls === 1) {
      return new Response(null, { status: 500 });
    }
    return hangingResponse(init?.signal);
  };
  const stop = openEventStream(
    "http://example.test/events",
    () => {},
    (state) => states.push(state),
    { fetch: fetchImpl, headers: () => ({}), reconnectDelayMs: 5 },
  );
  await waitFor(() => calls >= 2);
  assert.ok(states.includes("reconnecting"));
  assert.equal(states.includes("closed"), false);
  stop();
});

test("a 403 response stops with closed and an OpencodeHttpError", async () => {
  const entries: StateEntry[] = [];
  let calls = 0;
  const fetchImpl: FetchLike = async () => {
    calls += 1;
    return new Response(null, { status: 403 });
  };
  const stop = openEventStream(
    "http://example.test/events",
    () => {},
    (state, error) => entries.push({ state, error }),
    { fetch: fetchImpl, headers: () => ({}), reconnectDelayMs: 5 },
  );
  await waitFor(() => entries.some((entry) => entry.state === "closed"));
  stop();
  const closed = entries.filter((entry) => entry.state === "closed");
  assert.equal(closed.length, 1);
  assert.ok(closed[0].error instanceof OpencodeHttpError);
  assert.equal(closed[0].error.status, 403);
  assert.equal(calls, 1);
  await delay(20);
  assert.equal(calls, 1);
});

test("custom stopOnStatus changes which statuses stop", async () => {
  const stoppedEntries: StateEntry[] = [];
  let stoppedCalls = 0;
  const stoppingFetch: FetchLike = async () => {
    stoppedCalls += 1;
    return new Response(null, { status: 500 });
  };
  const stopStopping = openEventStream(
    "http://example.test/events",
    () => {},
    (state, error) => stoppedEntries.push({ state, error }),
    {
      fetch: stoppingFetch,
      headers: () => ({}),
      reconnectDelayMs: 5,
      stopOnStatus: [500],
    },
  );
  await waitFor(() =>
    stoppedEntries.some((entry) => entry.state === "closed"),
  );
  const stopped = stoppedEntries.filter((entry) => entry.state === "closed");
  assert.equal(stopped.length, 1);
  assert.ok(stopped[0].error instanceof OpencodeHttpError);
  assert.equal(stopped[0].error.status, 500);
  assert.equal(stoppedCalls, 1);
  stopStopping();

  const reconnectingStates: ConnectionState[] = [];
  let reconnectingCalls = 0;
  const reconnectingFetch: FetchLike = async (_input, init) => {
    reconnectingCalls += 1;
    if (reconnectingCalls === 1) {
      return new Response(null, { status: 403 });
    }
    return hangingResponse(init?.signal);
  };
  const stopReconnecting = openEventStream(
    "http://example.test/events",
    () => {},
    (state) => reconnectingStates.push(state),
    {
      fetch: reconnectingFetch,
      headers: () => ({}),
      reconnectDelayMs: 5,
      stopOnStatus: [500],
    },
  );
  await waitFor(() => reconnectingCalls >= 2);
  assert.ok(reconnectingStates.includes("reconnecting"));
  assert.equal(reconnectingStates.includes("closed"), false);
  stopReconnecting();
});

test("stop aborts the request and reports closed exactly once", async () => {
  const entries: StateEntry[] = [];
  let capturedSignal: AbortSignal | null = null;
  const fetchImpl: FetchLike = async (_input, init) => {
    capturedSignal = init?.signal ?? null;
    return hangingResponse(init?.signal);
  };
  const stop = openEventStream(
    "http://example.test/events",
    () => {},
    (state, error) => entries.push({ state, error }),
    { fetch: fetchImpl, headers: () => ({}), reconnectDelayMs: 5 },
  );
  await waitFor(() => entries.some((entry) => entry.state === "open"));
  stop();
  stop();
  assert.equal(capturedSignal?.aborted, true);
  const closed = entries.filter((entry) => entry.state === "closed");
  assert.equal(closed.length, 1);
  assert.equal(entries.at(-1)?.state, "closed");
  await delay(20);
  assert.equal(
    entries.filter((entry) => entry.state === "closed").length,
    1,
  );
});

test("stop cancels a pending retry", async () => {
  const states: ConnectionState[] = [];
  let calls = 0;
  const fetchImpl: FetchLike = async () => {
    calls += 1;
    return sseResponse([]);
  };
  const stop = openEventStream(
    "http://example.test/events",
    () => {},
    (state) => states.push(state),
    { fetch: fetchImpl, headers: () => ({}), reconnectDelayMs: 25 },
  );
  await waitFor(() => states.includes("reconnecting"));
  stop();
  stop();
  await delay(60);
  assert.equal(calls, 1);
  const closedCount = states.filter((state) => state === "closed").length;
  assert.equal(closedCount, 1);
});
