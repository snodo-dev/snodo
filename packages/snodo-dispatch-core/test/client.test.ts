import { strict as assert } from "node:assert";
import { test } from "node:test";
import {
  createOpencodeClient,
  opencodeRoutes,
  requestJson,
  type OpencodeClientOptions,
  type OpencodeRoutes,
} from "../src/client.ts";
import { OpencodeHttpError } from "../src/errors.ts";
import type {
  ConnectionState,
  FetchLike,
  PermissionDecision,
  SessionCreateRequest,
  SessionUpdateRequest,
} from "../src/types.ts";

interface RecordedRequest {
  url: string;
  method: string;
  headers: Record<string, string>;
  body?: string;
}

function headersToRecord(headers: RequestInit["headers"]): Record<string, string> {
  const record: Record<string, string> = {};
  if (!headers) {
    return record;
  }
  if (headers instanceof Headers) {
    headers.forEach((value, key) => {
      record[key] = value;
    });
    return record;
  }
  if (Array.isArray(headers)) {
    for (const [key, value] of headers) {
      record[key] = value;
    }
    return record;
  }
  return { ...(headers as Record<string, string>) };
}

function recordingFetch(
  responder: (request: RecordedRequest) => Response | Promise<Response>,
): { fetch: FetchLike; requests: RecordedRequest[] } {
  const requests: RecordedRequest[] = [];
  const fetchImpl: FetchLike = async (input, init) => {
    const request: RecordedRequest = {
      url: input,
      method: init?.method ?? "GET",
      headers: headersToRecord(init?.headers),
      body: typeof init?.body === "string" ? init.body : undefined,
    };
    requests.push(request);
    return responder(request);
  };
  return { fetch: fetchImpl, requests };
}

function jsonResponse(payload: unknown, status = 200): Response {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function emptyResponse(status = 200): Response {
  return new Response(null, { status });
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

const sampleSession = {
  id: "s1",
  projectID: "p1",
  title: "Session one",
  metadata: { role: "coder" },
  location: { directory: "/work" },
  time: { created: 10, updated: 20 },
};

const createInput: SessionCreateRequest = {
  title: "New session",
  metadata: { role: "coder" },
  location: { directory: "/work" },
};

const updatePatch: SessionUpdateRequest = {
  title: "Renamed",
  archived: false,
};

test("default routes produce the opencode 2.x paths with encoded values", () => {
  assert.equal(
    opencodeRoutes.sessions("p/1 2", 500),
    "/api/session?project=p%2F1%202&limit=500",
  );
  assert.equal(opencodeRoutes.createSession(), "/api/session");
  assert.equal(opencodeRoutes.session("s/1 2"), "/api/session/s%2F1%202");
  assert.equal(
    opencodeRoutes.messages("s/1 2", 200),
    "/api/session/s%2F1%202/message?limit=200",
  );
  assert.equal(opencodeRoutes.prompt("s/1 2"), "/api/session/s%2F1%202/prompt");
  assert.equal(
    opencodeRoutes.interrupt("s/1 2"),
    "/api/session/s%2F1%202/interrupt",
  );
  assert.equal(
    opencodeRoutes.permissions("s/1 2"),
    "/api/session/s%2F1%202/permission",
  );
  assert.equal(
    opencodeRoutes.permissionReply("s/1 2", "r/1 2"),
    "/api/session/s%2F1%202/permission/r%2F1%202/reply",
  );
  assert.equal(opencodeRoutes.events(), "/api/event");
});

for (const basePath of ["/api/chat/oc", "/api/chat/oc/"]) {
  test(`every method sends the expected method, URL and body for base ${JSON.stringify(basePath)}`, async () => {
    const { fetch: fetchImpl, requests } = recordingFetch((request) => {
      if (request.url.includes("/api/session?")) {
        return jsonResponse({ data: [sampleSession] });
      }
      if (request.url.endsWith("/message?limit=200")) {
        return jsonResponse({ data: [] });
      }
      if (request.url.endsWith("/permission")) {
        return jsonResponse({ data: [] });
      }
      if (request.method === "POST" && request.url.endsWith("/api/session")) {
        return jsonResponse({ data: sampleSession });
      }
      if (request.method === "PATCH") {
        return jsonResponse({ data: sampleSession });
      }
      return emptyResponse();
    });
    const client = createOpencodeClient({
      basePath,
      fetch: fetchImpl,
      headers: () => ({ "X-Test": "1" }),
    });
    const prefix = basePath.replace(/\/+$/, "");
    const projectId = "p/1 2";
    const sessionId = "s/1 2";
    const requestId = "r/1 2";
    const encodedProject = encodeURIComponent(projectId);
    const encodedSession = encodeURIComponent(sessionId);
    const encodedRequest = encodeURIComponent(requestId);

    const sessions = await client.listSessions(projectId);
    assert.equal(sessions.length, 1);
    assert.deepEqual(requests.at(-1), {
      url: `${prefix}/api/session?project=${encodedProject}&limit=500`,
      method: "GET",
      headers: { Accept: "application/json", "X-Test": "1" },
      body: undefined,
    });

    const created = await client.createSession(createInput);
    assert.equal(created.id, "s1");
    assert.deepEqual(requests.at(-1), {
      url: `${prefix}/api/session`,
      method: "POST",
      headers: {
        Accept: "application/json",
        "Content-Type": "application/json",
        "X-Test": "1",
      },
      body: JSON.stringify(createInput),
    });

    const updated = await client.updateSession(sessionId, updatePatch);
    assert.equal(updated?.title, "Session one");
    assert.deepEqual(requests.at(-1), {
      url: `${prefix}/api/session/${encodedSession}`,
      method: "PATCH",
      headers: {
        Accept: "application/json",
        "Content-Type": "application/json",
        "X-Test": "1",
      },
      body: JSON.stringify(updatePatch),
    });

    const messages = await client.listMessages(sessionId);
    assert.deepEqual(messages, []);
    assert.deepEqual(requests.at(-1), {
      url: `${prefix}/api/session/${encodedSession}/message?limit=200`,
      method: "GET",
      headers: { Accept: "application/json", "X-Test": "1" },
      body: undefined,
    });

    await client.sendPrompt(sessionId, "Hello there");
    assert.deepEqual(requests.at(-1), {
      url: `${prefix}/api/session/${encodedSession}/prompt`,
      method: "POST",
      headers: {
        Accept: "application/json",
        "Content-Type": "application/json",
        "X-Test": "1",
      },
      body: JSON.stringify({ text: "Hello there" }),
    });

    await client.interrupt(sessionId);
    assert.deepEqual(requests.at(-1), {
      url: `${prefix}/api/session/${encodedSession}/interrupt`,
      method: "POST",
      headers: { Accept: "application/json", "X-Test": "1" },
      body: undefined,
    });

    const permissions = await client.listPermissions(sessionId);
    assert.deepEqual(permissions, []);
    assert.deepEqual(requests.at(-1), {
      url: `${prefix}/api/session/${encodedSession}/permission`,
      method: "GET",
      headers: { Accept: "application/json", "X-Test": "1" },
      body: undefined,
    });

    const decision: PermissionDecision = "always";
    await client.replyToPermission(sessionId, requestId, decision);
    assert.deepEqual(requests.at(-1), {
      url: `${prefix}/api/session/${encodedSession}/permission/${encodedRequest}/reply`,
      method: "POST",
      headers: {
        Accept: "application/json",
        "Content-Type": "application/json",
        "X-Test": "1",
      },
      body: JSON.stringify({ decision }),
    });
  });
}

test("custom limits replace the default query values", async () => {
  const { fetch: fetchImpl, requests } = recordingFetch(() =>
    jsonResponse({ data: [] }),
  );
  const client = createOpencodeClient({
    basePath: "/base",
    fetch: fetchImpl,
    headers: () => ({}),
  });
  await client.listSessions("p/1", 7);
  await client.listMessages("s/1", 9);
  assert.equal(requests[0].url, "/base/api/session?project=p%2F1&limit=7");
  assert.equal(requests[1].url, "/base/api/session/s%2F1/message?limit=9");
});

test("list methods accept wrapped payloads and bare arrays", async () => {
  const message = {
    type: "user",
    id: "u1",
    text: "hi",
    time: { created: 1 },
  };
  const permission = {
    id: "perm1",
    sessionID: "s1",
    action: "read",
    resources: ["a.txt"],
  };
  const payloads = [
    {
      sessions: { data: [sampleSession] },
      messages: { data: [message] },
      permissions: { data: [permission] },
    },
    {
      sessions: [sampleSession],
      messages: [message],
      permissions: [permission],
    },
  ];

  for (const payload of payloads) {
    const { fetch: fetchImpl } = recordingFetch((request) => {
      if (request.url.includes("/message?")) {
        return jsonResponse(payload.messages);
      }
      if (request.url.endsWith("/permission")) {
        return jsonResponse(payload.permissions);
      }
      return jsonResponse(payload.sessions);
    });
    const client = createOpencodeClient({
      basePath: "/base",
      fetch: fetchImpl,
      headers: () => ({}),
    });

    const sessions = await client.listSessions("p1");
    assert.equal(sessions.length, 1);
    assert.equal(sessions[0].title, "Session one");
    assert.deepEqual(sessions[0].location, { directory: "/work" });

    const messages = await client.listMessages("s1");
    assert.equal(messages.length, 1);
    assert.equal(messages[0].type, "user");
    assert.equal(messages[0].id, "u1");

    const permissions = await client.listPermissions("s1");
    assert.equal(permissions.length, 1);
    assert.equal(permissions[0].id, "perm1");
    assert.deepEqual(permissions[0].resources, ["a.txt"]);
  }
});

test("createSession unwraps the data field and normalises the session", async () => {
  const raw = { id: "s9", projectID: "p9" };
  const { fetch: fetchImpl } = recordingFetch(() => jsonResponse({ data: raw }));
  const client = createOpencodeClient({
    basePath: "/base",
    fetch: fetchImpl,
    headers: () => ({}),
  });
  const session = await client.createSession(createInput);
  assert.deepEqual(session, {
    id: "s9",
    projectID: "p9",
    title: "",
    metadata: {},
    location: { directory: "" },
    time: { created: 0, updated: 0 },
  });
});

test("updateSession returns null for an empty or non-record reply", async () => {
  const replies = [
    new Response(null, { status: 200 }),
    new Response("", { status: 200 }),
    jsonResponse({ data: "not a record" }),
    jsonResponse(null),
  ];
  let index = 0;
  const { fetch: fetchImpl } = recordingFetch(() => replies[index++]);
  const client = createOpencodeClient({
    basePath: "/base",
    fetch: fetchImpl,
    headers: () => ({}),
  });
  for (const reply of replies) {
    assert.ok(reply instanceof Response);
    const updated = await client.updateSession("s1", updatePatch);
    assert.equal(updated, null);
  }
});

test("requestJson returns undefined for 204 and an empty body", async () => {
  const replies = [emptyResponse(204), emptyResponse(200), new Response("")];
  let index = 0;
  const { fetch: fetchImpl, requests } = recordingFetch(() => replies[index++]);
  const options: OpencodeClientOptions = {
    basePath: "/base/",
    fetch: fetchImpl,
    headers: () => ({}),
  };
  assert.equal(await requestJson(options, "/one"), undefined);
  assert.equal(await requestJson(options, "/two"), undefined);
  assert.equal(await requestJson(options, "/three"), undefined);
  assert.equal(requests[0].url, "/base/one");
});

test("requestJson throws OpencodeHttpError with the response status", async () => {
  const { fetch: fetchImpl } = recordingFetch(() => emptyResponse(503));
  const options: OpencodeClientOptions = {
    basePath: "/base",
    fetch: fetchImpl,
    headers: () => ({}),
  };
  await assert.rejects(
    () => requestJson(options, "/fail"),
    (error: unknown) => {
      assert.ok(error instanceof OpencodeHttpError);
      assert.equal(error.status, 503);
      assert.match(error.message, /503/);
      return true;
    },
  );
});

test("requestJson reports a fetch failure with the stable message", async () => {
  const options: OpencodeClientOptions = {
    basePath: "/base",
    headers: () => ({}),
    fetch: async () => {
      throw new Error("network down");
    },
  };
  await assert.rejects(
    () => requestJson(options, "/fail"),
    { message: "Opencode request failed" },
  );
});

test("requestJson rejects an invalid JSON body with the stable message", async () => {
  const { fetch: fetchImpl } = recordingFetch(
    () => new Response("not json", { status: 200 }),
  );
  const options: OpencodeClientOptions = {
    basePath: "/base",
    fetch: fetchImpl,
    headers: () => ({}),
  };
  await assert.rejects(
    () => requestJson(options, "/bad-json"),
    { message: "Opencode response was not valid JSON" },
  );
});

test("a headers provider failure propagates unchanged before any request", async () => {
  const { fetch: fetchImpl, requests } = recordingFetch(() =>
    jsonResponse({ data: [] }),
  );
  const options: OpencodeClientOptions = {
    basePath: "/base",
    fetch: fetchImpl,
    headers: () => {
      throw new Error("headers exploded");
    },
  };
  await assert.rejects(
    () => requestJson(options, "/anything"),
    { message: "headers exploded" },
  );
  assert.equal(requests.length, 0);

  const asyncOptions: OpencodeClientOptions = {
    basePath: "/base",
    fetch: fetchImpl,
    headers: async () => {
      throw new Error("async headers exploded");
    },
  };
  await assert.rejects(
    () => requestJson(asyncOptions, "/anything"),
    { message: "async headers exploded" },
  );
  assert.equal(requests.length, 0);
});

test("injected headers are awaited and sent on every request with JSON headers", async () => {
  const { fetch: fetchImpl, requests } = recordingFetch((request) =>
    request.url.endsWith("/prompt") ? emptyResponse() : jsonResponse({ data: [] }),
  );
  const client = createOpencodeClient({
    basePath: "/base",
    fetch: fetchImpl,
    headers: async () => ({
      "X-Page-Token": "secret",
      "X-Extra": "yes",
    }),
  });

  await client.listSessions("p1");
  await client.sendPrompt("s1", "hello");

  assert.equal(requests.length, 2);
  for (const request of requests) {
    assert.equal(request.headers.Accept, "application/json");
    assert.equal(request.headers["X-Page-Token"], "secret");
    assert.equal(request.headers["X-Extra"], "yes");
  }
  assert.equal(requests[0].headers["Content-Type"], undefined);
  assert.equal(requests[1].headers["Content-Type"], "application/json");
});

test("custom routes change every request URL", async () => {
  const customRoutes: OpencodeRoutes = {
    sessions: (projectId, limit) =>
      `/custom/sessions?project=${encodeURIComponent(projectId)}&limit=${limit}`,
    createSession: () => "/custom/sessions/new",
    session: (sessionId) => `/custom/session/${encodeURIComponent(sessionId)}`,
    messages: (sessionId, limit) =>
      `/custom/messages/${encodeURIComponent(sessionId)}?limit=${limit}`,
    prompt: (sessionId) => `/custom/prompt/${encodeURIComponent(sessionId)}`,
    interrupt: (sessionId) => `/custom/interrupt/${encodeURIComponent(sessionId)}`,
    permissions: (sessionId) =>
      `/custom/permissions/${encodeURIComponent(sessionId)}`,
    permissionReply: (sessionId, requestId) =>
      `/custom/permission/${encodeURIComponent(sessionId)}/${encodeURIComponent(requestId)}`,
    events: () => "/custom/events",
  };
  const { fetch: fetchImpl, requests } = recordingFetch((request) => {
    if (
      request.method === "GET" &&
      (request.url.includes("/custom/sessions?") ||
        request.url.includes("/custom/messages/") ||
        request.url.includes("/custom/permissions/"))
    ) {
      return jsonResponse({ data: [] });
    }
    return emptyResponse();
  });
  const client = createOpencodeClient({
    basePath: "/prefix/",
    routes: customRoutes,
    fetch: fetchImpl,
    headers: () => ({}),
  });

  await client.listSessions("p 1");
  await client.createSession(createInput);
  await client.updateSession("s 1", updatePatch);
  await client.listMessages("s 1");
  await client.sendPrompt("s 1", "hi");
  await client.interrupt("s 1");
  await client.listPermissions("s 1");
  await client.replyToPermission("s 1", "r 1", "reject");

  assert.deepEqual(
    requests.map((request) => request.url),
    [
      "/prefix/custom/sessions?project=p%201&limit=500",
      "/prefix/custom/sessions/new",
      "/prefix/custom/session/s%201",
      "/prefix/custom/messages/s%201?limit=200",
      "/prefix/custom/prompt/s%201",
      "/prefix/custom/interrupt/s%201",
      "/prefix/custom/permissions/s%201",
      "/prefix/custom/permission/s%201/r%201",
    ],
  );
});

test("subscribe requests the events URL with injected headers and stops the stream", async () => {
  const requests: Array<{
    url: string;
    headers: Record<string, string>;
    signal: AbortSignal | null | undefined;
  }> = [];
  const states: ConnectionState[] = [];
  const fetchImpl: FetchLike = async (input, init) => {
    requests.push({
      url: input,
      headers: headersToRecord(init?.headers),
      signal: init?.signal,
    });
    const body = new ReadableStream<Uint8Array>({
      start(controller) {
        init?.signal?.addEventListener("abort", () => controller.close());
      },
    });
    return new Response(body, { status: 200 });
  };
  const client = createOpencodeClient({
    basePath: "/proxy/",
    fetch: fetchImpl,
    headers: async () => ({ "X-Page-Token": "secret" }),
  });

  const stop = client.subscribe(
    () => {},
    (state) => states.push(state),
    { reconnectDelayMs: 5 },
  );
  await waitFor(() => states.includes("open"));
  assert.equal(requests.length, 1);
  assert.equal(requests[0].url, "/proxy/api/event");
  assert.equal(requests[0].headers.Accept, "text/event-stream");
  assert.equal(requests[0].headers["X-Page-Token"], "secret");
  assert.equal(states[0], "connecting");

  stop();
  assert.equal(requests[0].signal?.aborted, true);
  assert.equal(states.at(-1), "closed");
  await delay(20);
  assert.equal(requests.length, 1);
});

test("subscribe honours custom event routes and stream options", async () => {
  const routes: OpencodeRoutes = {
    ...opencodeRoutes,
    events: () => "/custom/events",
  };
  const states: ConnectionState[] = [];
  let calls = 0;
  const fetchImpl: FetchLike = async (input) => {
    calls += 1;
    assert.equal(input, "/base/custom/events");
    return new Response(null, { status: 403 });
  };
  const client = createOpencodeClient({
    basePath: "/base",
    routes,
    fetch: fetchImpl,
    headers: () => ({}),
  });
  const stop = client.subscribe(
    () => {},
    (state) => states.push(state),
    { reconnectDelayMs: 5, stopOnStatus: [403] },
  );
  await waitFor(() => states.includes("closed"));
  stop();
  assert.equal(calls, 1);
  assert.ok(states.includes("reconnecting") === false);
});
