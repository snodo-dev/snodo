import assert from "node:assert/strict";
import test from "node:test";
import { createHttpSink, type HttpSinkOptions } from "../src/sink.ts";

const url = "https://receiver.example/events";

function recordRequests() {
  const requests: { url: string; init: RequestInit; events: unknown[] }[] = [];
  const fetch: NonNullable<HttpSinkOptions["fetch"]> = async (url, init) => {
    requests.push({ url, init, events: JSON.parse(init.body as string).events });
    return { ok: true };
  };
  return { requests, fetch };
}

test("queues events synchronously and posts a batch when it reaches batchSize", async () => {
  const { requests, fetch } = recordRequests();
  const sink = createHttpSink({ url, batchSize: 2, fetch });
  try {
    sink.onEvent({ id: 1 });
    await Promise.resolve();
    assert.equal(requests.length, 0);
    assert.equal(sink.onEvent({ id: 2 }), undefined);
    assert.equal(requests.length, 0);
    await Promise.resolve();
    assert.deepEqual(requests.map(({ events }) => events), [[{ id: 1 }, { id: 2 }]]);
    assert.equal(sink.dropped, 0);
  } finally {
    await sink.close();
  }
});

test("flush sends a partial batch on demand with the bearer token and extra headers", async () => {
  const { requests, fetch } = recordRequests();
  const sink = createHttpSink({ url, token: "test-token", headers: { "X-Source": "guard" }, fetch });
  try {
    sink.onEvent({ id: 1 });
    await sink.flush();
    assert.equal(requests.length, 1);
    const [request] = requests;
    assert.equal(request.url, url);
    assert.equal(request.init.method, "POST");
    assert.deepEqual(JSON.parse(request.init.body as string), { events: [{ id: 1 }] });
    const headers = new Headers(request.init.headers);
    assert.equal(headers.get("content-type"), "application/json");
    assert.equal(headers.get("authorization"), "Bearer test-token");
    assert.equal(headers.get("x-source"), "guard");
  } finally {
    await sink.close();
  }
});

test("the interval posts a partial batch and close flushes the remaining events", async (t) => {
  t.mock.timers.enable({ apis: ["setInterval"] });
  const { requests, fetch } = recordRequests();
  const sink = createHttpSink({ url, flushIntervalMs: 100, fetch });
  try {
    sink.onEvent({ id: 1 });
    t.mock.timers.tick(99);
    await Promise.resolve();
    assert.equal(requests.length, 0);
    t.mock.timers.tick(1);
    await Promise.resolve();
    assert.deepEqual(requests.map(({ events }) => events), [[{ id: 1 }]]);
    sink.onEvent({ id: 2 });
  } finally {
    await sink.close();
  }
  assert.deepEqual(requests.map(({ events }) => events), [[{ id: 1 }], [{ id: 2 }]]);
  sink.onEvent({ id: 3 });
  t.mock.timers.tick(100);
  await sink.flush();
  assert.equal(requests.length, 2);
});

test("drops and counts a non-2xx batch, then continues without retrying it", async () => {
  const { requests, fetch } = recordRequests();
  const sink = createHttpSink({
    url, batchSize: 2,
    fetch: async (target, init) => {
      await fetch(target, init);
      return new Response(null, { status: requests.length === 1 ? 503 : 204 });
    },
  });
  try {
    sink.onEvent({ id: 1 });
    sink.onEvent({ id: 2 });
    sink.onEvent({ id: 3 });
    await sink.flush();
    assert.deepEqual(requests.map(({ events }) => events), [[{ id: 1 }, { id: 2 }], [{ id: 3 }]]);
    assert.equal(sink.dropped, 2);
  } finally {
    await sink.close();
  }
});

test("a timeout aborts the request and drops the batch even when fetch ignores the signal", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  let signal: AbortSignal | undefined;
  let rejectRequest: (error: Error) => void;
  const pendingResponse = new Promise<Response>((_, reject) => { rejectRequest = reject; });
  const sink = createHttpSink({
    url, timeoutMs: 50,
    fetch: (_, init) => {
      signal = init.signal ?? undefined;
      return pendingResponse;
    },
  });
  try {
    sink.onEvent({ id: 1 });
    const flushing = sink.flush();
    await Promise.resolve();
    assert.equal(signal?.aborted, false);
    t.mock.timers.tick(50);
    await assert.doesNotReject(flushing);
    assert.equal(signal?.aborted, true);
    assert.equal(sink.dropped, 1);
    rejectRequest!(new Error("late transport error"));
  } finally {
    await sink.close();
  }
});

test("queue overflow drops the oldest pending events", async () => {
  const { requests, fetch } = recordRequests();
  const sink = createHttpSink({ url, batchSize: 2, maxQueue: 3, fetch });
  try {
    for (let id = 1; id <= 5; id++) sink.onEvent({ id });
    assert.equal(sink.dropped, 2);
    await sink.flush();
    assert.deepEqual(requests.map(({ events }) => events), [[{ id: 3 }, { id: 4 }], [{ id: 5 }]]);
  } finally {
    await sink.close();
  }
});

test("onEvent never throws and flush resolves without exposing URL, token, or header errors", async (t) => {
  const secretUrl = "https://private.example/events";
  const token = "private-token";
  const secretHeader = "private-header-value";
  const failure = new Error(`${secretUrl} ${token} ${secretHeader}`);
  const log = t.mock.method(console, "log", () => {});
  const warn = t.mock.method(console, "warn", () => {});
  const error = t.mock.method(console, "error", () => {});
  let attempts = 0;
  const sink = createHttpSink({
    url: secretUrl, token, headers: { "X-Private": secretHeader }, batchSize: 1,
    fetch: () => {
      if (++attempts === 1) throw failure;
      return Promise.reject(failure);
    },
  });
  try {
    assert.doesNotThrow(() => sink.onEvent({ id: 1 }));
    await assert.doesNotReject(sink.flush());
    assert.doesNotThrow(() => sink.onEvent({ id: 2 }));
    await assert.doesNotReject(sink.flush());
    assert.doesNotThrow(() => sink.onEvent({ toJSON() { throw failure; } }));
    await assert.doesNotReject(sink.flush());
    assert.equal(attempts, 2);
    assert.equal(sink.dropped, 3);
    assert.equal(log.mock.callCount() + warn.mock.callCount() + error.mock.callCount(), 0);
  } finally {
    await sink.close();
  }
});
