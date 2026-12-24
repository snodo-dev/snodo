import { strict as assert } from "node:assert";
import { test } from "node:test";
import {
  isRecord,
  normalizeMessage,
  normalizeMessageList,
  normalizePart,
  normalizePermission,
  normalizePermissionList,
  normalizeSession,
  normalizeSessionList,
  unwrapData,
  unwrapList,
} from "../src/normalize.ts";

test("isRecord accepts objects and rejects null, arrays and primitives", () => {
  assert.equal(isRecord({}), true);
  assert.equal(isRecord({ a: 1 }), true);
  assert.equal(isRecord(null), false);
  assert.equal(isRecord([]), false);
  assert.equal(isRecord([1]), false);
  assert.equal(isRecord("x"), false);
  assert.equal(isRecord(1), false);
  assert.equal(isRecord(undefined), false);
});

test("unwrapData returns the data field, a fallback key, or the payload", () => {
  assert.deepEqual(unwrapData({ data: { id: "a" } }), { id: "a" });
  assert.deepEqual(unwrapData({ sessions: [1] }, ["sessions"]), [1]);
  assert.deepEqual(unwrapData({ alternate: [2] }, ["missing", "alternate"]), [2]);
  assert.deepEqual(unwrapData({ data: "first", sessions: ["later"] }, ["sessions"]), "first");
  assert.deepEqual(unwrapData({ other: true }), { other: true });
  assert.equal(unwrapData("raw"), "raw");
  assert.equal(unwrapData(null), null);
});

test("unwrapList returns arrays from bare payloads, data and fallback keys", () => {
  const bare = [1, 2];
  assert.equal(unwrapList(bare, ["items"]), bare);
  assert.deepEqual(unwrapList({ data: ["a"] }, ["items"]), ["a"]);
  assert.deepEqual(unwrapList({ items: ["b"] }, ["items"]), ["b"]);
});

test("unwrapList throws when the payload holds no list", () => {
  assert.throws(() => unwrapList({ data: { nope: true } }, ["items"]), {
    message: "Response was not a list",
  });
  assert.throws(() => unwrapList("nope", ["items"]), /not a list/);
});

test("normalizeSession fills every missing field", () => {
  const session = normalizeSession({ id: "s1", projectID: "p1" });
  assert.deepEqual(session, {
    id: "s1",
    projectID: "p1",
    title: "",
    metadata: {},
    location: { directory: "" },
    time: { created: 0, updated: 0 },
  });
});

test("normalizeSession keeps given fields and passes other fields through", () => {
  const session = normalizeSession({
    id: "s1",
    projectID: "p1",
    title: "Title",
    metadata: { role: "coder" },
    location: { directory: "/work" },
    time: { created: 10, archived: null },
    extra: "kept",
  });
  assert.equal(session.title, "Title");
  assert.deepEqual(session.metadata, { role: "coder" });
  assert.deepEqual(session.location, { directory: "/work" });
  assert.deepEqual(session.time, { created: 10, updated: 10, archived: null });
  assert.equal((session as unknown as Record<string, unknown>).extra, "kept");
  const updated = normalizeSession({
    id: "s2",
    projectID: "p2",
    time: { created: 5, updated: 9 },
  });
  assert.deepEqual(updated.time, { created: 5, updated: 9 });
});

test("normalizePart keeps text and reasoning parts and rejects non-parts", () => {
  assert.deepEqual(normalizePart({ type: "text", text: "hello" }), {
    type: "text",
    text: "hello",
  });
  assert.deepEqual(normalizePart({ type: "reasoning", text: "thinking" }), {
    type: "reasoning",
    text: "thinking",
  });
  assert.deepEqual(normalizePart({ type: "text" }), { type: "text", text: "" });
  assert.deepEqual(normalizePart({ type: "reasoning", text: 3 }), {
    type: "reasoning",
    text: "",
  });
  assert.equal(normalizePart({ type: "unknown", text: "x" }), null);
  assert.equal(normalizePart(null), null);
  assert.equal(normalizePart("text"), null);
  assert.equal(normalizePart([]), null);
});

test("normalizePart normalises tool parts, statuses, content and errors", () => {
  const tool = normalizePart({
    type: "tool",
    id: "t1",
    name: "read",
    state: {
      status: "completed",
      input: { path: "a.ts" },
      content: [
        { type: "text", text: "ok" },
        { type: "text", text: "" },
        { type: "text", text: 5 },
        { type: "image", text: "no" },
        null,
        "plain",
      ],
      error: { message: "boom" },
    },
  });
  assert.deepEqual(tool, {
    type: "tool",
    id: "t1",
    name: "read",
    state: {
      status: "completed",
      input: { path: "a.ts" },
      content: [
        { type: "text", text: "ok" },
        { type: "text", text: "" },
      ],
      error: { message: "boom" },
    },
  });

  const badStatus = normalizePart({
    type: "tool",
    state: { status: "paused", error: "not a record" },
  });
  assert.deepEqual(badStatus, {
    type: "tool",
    id: "",
    name: "tool",
    state: { status: "running", input: undefined, content: [], error: null },
  });

  for (const status of ["streaming", "running", "completed", "error"] as const) {
    const part = normalizePart({ type: "tool", state: { status } });
    assert.ok(part !== null && part.type === "tool");
    assert.equal(part.state.status, status);
  }
});

test("normalizeMessage normalises a user message", () => {
  assert.deepEqual(normalizeMessage({ type: "user", id: "u1", text: "hi" }, 4), {
    id: "u1",
    type: "user",
    text: "hi",
    time: { created: 4 },
  });
  assert.deepEqual(normalizeMessage({ type: "user", id: "u2", text: 9, time: { created: 7, completed: 8 } }, 2), {
    id: "u2",
    type: "user",
    text: "",
    time: { created: 7, completed: 8 },
  });
});

test("normalizeMessage normalises an assistant message with parts", () => {
  const message = normalizeMessage(
    {
      type: "assistant",
      id: "a1",
      content: [
        { type: "text", text: "hello" },
        { type: "mystery" },
        null,
        { type: "tool", id: "t1", name: "run", state: { status: "error" } },
      ],
      time: { created: 100, completed: 200 },
      finish: "stop",
      error: "failed",
    },
    0,
  );
  assert.deepEqual(message, {
    type: "assistant",
    id: "a1",
    content: [
      { type: "text", text: "hello" },
      {
        type: "tool",
        id: "t1",
        name: "run",
        state: { status: "error", input: undefined, content: [], error: null },
      },
    ],
    time: { created: 100, completed: 200 },
    finish: "stop",
    error: "failed",
  });
  assert.deepEqual(normalizeMessage({ type: "assistant", content: "bad" }, 3), {
    type: "assistant",
    id: "message-3",
    content: [],
    time: { created: 3 },
  });
});

test("normalizeMessage falls back to the index id and time", () => {
  const message = normalizeMessage({ type: "user", id: "", text: "hi", time: { completed: 5 } }, 12);
  assert.deepEqual(message, {
    id: "message-12",
    type: "user",
    text: "hi",
    time: { created: 12, completed: 5 },
  });
  assert.equal(normalizeMessage({ type: "system" }, 0), null);
  assert.equal(normalizeMessage(null, 0), null);
  assert.equal(normalizeMessage([], 0), null);
});

test("normalizeMessage keeps agent and model only when valid", () => {
  const valid = normalizeMessage(
    {
      type: "assistant",
      id: "a1",
      agent: "coder",
      model: { id: "m1", providerID: "p1", variant: "fast", extra: true },
    },
    0,
  );
  assert.equal(valid !== null && valid.type === "assistant" ? valid.agent : null, "coder");
  assert.deepEqual(
    valid !== null && valid.type === "assistant" ? valid.model : null,
    { id: "m1", providerID: "p1", variant: "fast" },
  );
  const minimalModel = normalizeMessage(
    { type: "assistant", id: "a2", model: { id: "m2" } },
    0,
  );
  assert.deepEqual(
    minimalModel !== null && minimalModel.type === "assistant" ? minimalModel.model : null,
    { id: "m2", providerID: "" },
  );
  const dropped = normalizeMessage(
    { type: "assistant", id: "a3", agent: "", model: { providerID: "p1" } },
    0,
  );
  assert.ok(dropped !== null && dropped.type === "assistant");
  assert.equal("agent" in dropped, false);
  assert.equal("model" in dropped, false);
  const badVariant = normalizeMessage(
    { type: "assistant", id: "a4", model: { id: "m4", variant: 7 } },
    0,
  );
  assert.deepEqual(
    badVariant !== null && badVariant.type === "assistant" ? badVariant.model : null,
    { id: "m4", providerID: "" },
  );
});

test("normalizePermission fills missing fields and filters resources", () => {
  assert.deepEqual(normalizePermission({ id: "p1" }), {
    id: "p1",
    sessionID: "",
    action: "",
    resources: [],
  });
  assert.deepEqual(
    normalizePermission({
      id: "p2",
      sessionID: "s1",
      action: "read",
      resources: ["a", 1, null, { x: 1 }, "b"],
      message: "allow?",
      extra: true,
    }),
    {
      id: "p2",
      sessionID: "s1",
      action: "read",
      resources: ["a", "b"],
      message: "allow?",
      extra: true,
    },
  );
  const nonStringMessage = normalizePermission({
    id: "p3",
    sessionID: 4,
    action: false,
    resources: "nope",
    message: 42,
  });
  assert.deepEqual(nonStringMessage, {
    id: "p3",
    sessionID: "",
    action: "",
    resources: [],
  });
  assert.equal(normalizePermission({ id: 1 }), null);
  assert.equal(normalizePermission(null), null);
  assert.equal(normalizePermission([]), null);
});

test("normalizeSessionList handles bare and wrapped payloads", () => {
  const bare = normalizeSessionList([{ id: "s1", projectID: "p1" }]);
  assert.equal(bare.length, 1);
  assert.equal(bare[0].id, "s1");
  assert.equal(bare[0].title, "");
  const data = normalizeSessionList({ data: [{ id: "s2", projectID: "p1" }] });
  assert.equal(data[0].id, "s2");
  const fallback = normalizeSessionList({
    sessions: [{ id: "s3", projectID: "p1", title: "T" }],
  });
  assert.equal(fallback[0].title, "T");
});

test("normalizeMessageList handles bare and wrapped payloads and drops malformed items", () => {
  const payload = [
    { type: "user", text: "one" },
    { type: "system" },
    null,
    { type: "assistant", content: [] },
  ];
  const bare = normalizeMessageList(payload);
  assert.equal(bare.length, 2);
  assert.equal(bare[0].id, "message-0");
  assert.equal(bare[1].id, "message-3");
  assert.equal(bare[1].type, "assistant");

  const data = normalizeMessageList({
    data: [{ type: "user", id: "u1", text: "two" }, { type: "nope" }],
  });
  assert.equal(data.length, 1);
  assert.equal(data[0].id, "u1");
  const fallback = normalizeMessageList({
    messages: [{ type: "user", id: "u2", text: "three" }, 7],
  });
  assert.equal(fallback.length, 1);
  assert.equal(fallback[0].id, "u2");
});

test("normalizePermissionList handles bare and wrapped payloads and drops malformed items", () => {
  const bare = normalizePermissionList([
    { id: "p1" },
    { id: 2 },
    null,
    { id: "p2", resources: ["x", 3] },
  ]);
  assert.equal(bare.length, 2);
  assert.equal(bare[0].id, "p1");
  assert.deepEqual(bare[1].resources, ["x"]);

  const data = normalizePermissionList({ data: [{ id: "p3" }, "bad"] });
  assert.equal(data.length, 1);
  assert.equal(data[0].id, "p3");
  const fallback = normalizePermissionList({ permissions: [{ id: "p4" }, {}] });
  assert.equal(fallback.length, 1);
  assert.equal(fallback[0].id, "p4");
});

test("list helpers throw for payloads that are not lists", () => {
  assert.throws(() => normalizeSessionList({ sessions: "no" }), /not a list/);
  assert.throws(() => normalizeMessageList({ data: {} }), {
    message: "Response was not a list",
  });
  assert.throws(() => normalizePermissionList(null), /not a list/);
});
