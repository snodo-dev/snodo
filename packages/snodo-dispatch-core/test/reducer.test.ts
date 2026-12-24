import { strict as assert } from "node:assert";
import { test } from "node:test";
import {
  createChatState,
  eventBelongsToSession,
  isTerminalEvent,
  mergePermissions,
  orderMessages,
  overlayText,
  reduceEvent,
  shouldRefreshHistory,
  type ChatState,
} from "../src/reducer.ts";
import { DEFAULT_MESSAGE_LIMIT } from "../src/constants.ts";
import type {
  Message,
  OpencodeEvent,
  PermissionRequest,
} from "../src/types.ts";

function event(
  type: string,
  data: unknown,
  extra: Partial<OpencodeEvent> = {},
): OpencodeEvent {
  return { type, data, ...extra };
}

function permission(id: string, message = ""): PermissionRequest {
  return {
    id,
    sessionID: "s1",
    action: "bash",
    resources: ["ls"],
    message,
  };
}

test("createChatState starts empty", () => {
  assert.deepEqual(createChatState(), {
    running: false,
    permissions: [],
    deltas: {},
    error: null,
  });
});

test("eventBelongsToSession checks data and top-level session ids", () => {
  assert.equal(
    eventBelongsToSession(
      event("x", { sessionID: "other" }),
      "s1",
    ),
    false,
  );
  assert.equal(
    eventBelongsToSession(event("x", { sessionID: "s1" }), "s1"),
    true,
  );
  assert.equal(
    eventBelongsToSession(event("x", {}, { sessionId: "other" }), "s1"),
    false,
  );
  assert.equal(
    eventBelongsToSession(event("x", { sessionID: "s1" }, { sessionId: "other" }), "s1"),
    true,
  );
  assert.equal(
    eventBelongsToSession(event("x", null, { sessionId: "s1" }), "s1"),
    true,
  );
  assert.equal(
    eventBelongsToSession(event("x", null, { sessionId: "other" }), "s1"),
    false,
  );
});

test("text and reasoning deltas accumulate per message and ordinal", () => {
  let state = createChatState();
  state = reduceEvent(
    state,
    event("session.text.delta", {
      sessionID: "s1",
      assistantMessageID: "m1",
      ordinal: 0,
      delta: "Hel",
    }),
    "s1",
  ).state;
  state = reduceEvent(
    state,
    event("session.text.delta", {
      sessionID: "s1",
      assistantMessageID: "m1",
      ordinal: 0,
      delta: "lo",
    }),
    "s1",
  ).state;
  state = reduceEvent(
    state,
    event("session.reasoning.delta", {
      sessionID: "s1",
      assistantMessageID: "m1",
      ordinal: 1,
      delta: "think",
    }),
    "s1",
  ).state;
  state = reduceEvent(
    state,
    event("session.text.delta", {
      sessionID: "s1",
      assistantMessageID: "m2",
      ordinal: 0,
      delta: "other",
    }),
    "s1",
  ).state;

  assert.deepEqual(state.deltas.m1["0"], { text: "Hello", reasoning: "" });
  assert.deepEqual(state.deltas.m1["1"], { text: "", reasoning: "think" });
  assert.deepEqual(state.deltas.m2["0"], { text: "other", reasoning: "" });
});

test("delta falls back to the top-level delta field", () => {
  const result = reduceEvent(
    createChatState(),
    event(
      "session.text.delta",
      { assistantMessageID: "m1", ordinal: 0 },
      { delta: "top" },
    ),
    "s1",
  );
  assert.equal(result.refresh, false);
  assert.equal(overlayText(result.state.deltas, "m1", "text"), "top");
});

test("data delta wins over the top-level delta", () => {
  const result = reduceEvent(
    createChatState(),
    event(
      "session.text.delta",
      { assistantMessageID: "m1", ordinal: 0, delta: "inner" },
      { delta: "outer" },
    ),
    "s1",
  );
  assert.equal(overlayText(result.state.deltas, "m1", "text"), "inner");
});

test("malformed delta events return the same state", () => {
  const state = createChatState();
  const malformed: OpencodeEvent[] = [
    event("session.text.delta", null),
    event("session.text.delta", { ordinal: 0, delta: "x" }),
    event("session.text.delta", {
      assistantMessageID: "m1",
      ordinal: "0",
      delta: "x",
    }),
    event("session.text.delta", { assistantMessageID: "m1", ordinal: 0 }),
    event("session.reasoning.delta", { assistantMessageID: "m1", ordinal: 0 }),
  ];
  for (const item of malformed) {
    const result = reduceEvent(state, item, "s1");
    assert.equal(result.state, state);
    assert.equal(result.refresh, false);
  }
});

test("events for another session are ignored by data and top-level ids", () => {
  const state = createChatState();
  const otherData = reduceEvent(
    state,
    event("session.execution.started", { sessionID: "s2" }),
    "s1",
  );
  assert.equal(otherData.state, state);
  assert.equal(otherData.refresh, false);

  const otherTop = reduceEvent(
    state,
    event("session.execution.started", {}, { sessionId: "s2" }),
    "s1",
  );
  assert.equal(otherTop.state, state);
  assert.equal(otherTop.refresh, false);

  const delta = reduceEvent(
    state,
    event(
      "session.text.delta",
      { sessionID: "s2", assistantMessageID: "m1", ordinal: 0, delta: "x" },
      { sessionId: "s1" },
    ),
    "s1",
  );
  assert.equal(delta.state, state);
});

test("permission.asked adds and replaces, permission.replied removes", () => {
  let state = createChatState();
  const asked = reduceEvent(
    state,
    event("permission.asked", {
      sessionID: "s1",
      id: "p1",
      action: "bash",
      resources: ["ls"],
      message: "first",
    }),
    "s1",
  );
  assert.equal(asked.refresh, false);
  state = asked.state;
  assert.deepEqual(
    state.permissions.map((item) => [item.id, item.message]),
    [["p1", "first"]],
  );

  const replaced = reduceEvent(
    state,
    event("permission.asked", {
      sessionID: "s1",
      id: "p1",
      action: "bash",
      resources: ["pwd"],
      message: "second",
    }),
    "s1",
  );
  state = replaced.state;
  assert.equal(state.permissions.length, 1);
  assert.equal(state.permissions[0].message, "second");
  assert.deepEqual(state.permissions[0].resources, ["pwd"]);

  const added = reduceEvent(
    state,
    event("permission.asked", {
      sessionID: "s1",
      id: "p2",
      action: "edit",
      resources: ["a.txt"],
    }),
    "s1",
  );
  state = added.state;
  assert.deepEqual(
    state.permissions.map((item) => item.id),
    ["p1", "p2"],
  );

  const replied = reduceEvent(
    state,
    event("permission.replied", { sessionID: "s1", requestID: "p1" }),
    "s1",
  );
  assert.equal(replied.refresh, false);
  state = replied.state;
  assert.deepEqual(
    state.permissions.map((item) => item.id),
    ["p2"],
  );
});

test("malformed permission events leave the state unchanged", () => {
  const state = createChatState();
  const badAsked = reduceEvent(
    state,
    event("permission.asked", { sessionID: "s1", action: "bash" }),
    "s1",
  );
  assert.equal(badAsked.state, state);
  assert.equal(badAsked.refresh, false);

  const badReplied = reduceEvent(
    state,
    event("permission.replied", { sessionID: "s1", requestID: 7 }),
    "s1",
  );
  assert.equal(badReplied.state, state);

  const withPermission = reduceEvent(
    state,
    event("permission.asked", {
      sessionID: "s1",
      id: "p1",
      action: "bash",
      resources: [],
    }),
    "s1",
  ).state;
  const missing = reduceEvent(
    withPermission,
    event("permission.replied", { sessionID: "s1", requestID: "unknown" }),
    "s1",
  );
  assert.equal(missing.state, withPermission);
});

test("execution started sets running and error cleared", () => {
  const state: ChatState = {
    ...createChatState(),
    running: false,
    error: "old",
  };
  const result = reduceEvent(
    state,
    event("session.execution.started", { sessionID: "s1" }),
    "s1",
  );
  assert.equal(result.state.running, true);
  assert.equal(result.state.error, null);
  assert.equal(result.refresh, true);
});

test("each terminal event ends the run", () => {
  const types = [
    "session.execution.succeeded",
    "session.execution.failed",
    "session.execution.interrupted",
    "session.idle",
    "complete",
  ];
  for (const type of types) {
    assert.equal(isTerminalEvent(type), true);
    const state: ChatState = { ...createChatState(), running: true };
    const result = reduceEvent(state, event(type, {}), "s1");
    assert.equal(result.state.running, false, type);
    assert.notEqual(result.state, state);
    assert.equal(result.refresh, shouldRefreshHistory(type));
  }
  assert.equal(isTerminalEvent("session.step.started"), false);
});

test("step failed and complete set an error message", () => {
  const failed = reduceEvent(
    createChatState(),
    event("session.step.failed", {
      sessionID: "s1",
      error: { message: "boom" },
    }),
    "s1",
  );
  assert.equal(failed.state.error, "boom");
  assert.equal(failed.refresh, true);

  const completed = reduceEvent(
    createChatState(),
    event("complete", { sessionID: "s1", error: { message: "bad" } }),
    "s1",
  );
  assert.equal(completed.state.error, "bad");
  assert.equal(completed.state.running, false);
  assert.equal(completed.refresh, true);
});

test("error records without a message use the default text", () => {
  const noMessage = reduceEvent(
    createChatState(),
    event("session.step.failed", { sessionID: "s1", error: {} }),
    "s1",
  );
  assert.equal(noMessage.state.error, "Request failed");

  const nonString = reduceEvent(
    createChatState(),
    event("complete", { sessionID: "s1", error: { message: 42 } }),
    "s1",
  );
  assert.equal(nonString.state.error, "Request failed");

  const notRecord = reduceEvent(
    createChatState(),
    event("session.step.failed", { sessionID: "s1", error: "oops" }),
    "s1",
  );
  assert.equal(notRecord.state.error, null);
});

test("step started and execution started clear an error", () => {
  const state: ChatState = { ...createChatState(), error: "boom" };
  const step = reduceEvent(
    state,
    event("session.step.started", { sessionID: "s1" }),
    "s1",
  );
  assert.equal(step.state.error, null);
  assert.equal(step.state.running, false);
  assert.equal(step.refresh, true);

  const running: ChatState = {
    ...createChatState(),
    running: true,
    error: "boom",
  };
  const execution = reduceEvent(
    running,
    event("session.execution.started", { sessionID: "s1" }),
    "s1",
  );
  assert.equal(execution.state.error, null);
  assert.equal(execution.state.running, true);
});

test("shouldRefreshHistory covers the expected event families", () => {
  const refreshing = [
    "session.step.started",
    "session.step.done",
    "session.tool.started",
    "session.tool.finished",
    "session.text.end",
    "session.text.end.extra",
    "session.reasoning.end",
    "session.execution.started",
    "session.execution.succeeded",
    "session.retry",
    "session.retry.scheduled",
    "session.inbox",
    "session.inbox.message",
    "session.idle",
    "complete",
  ];
  for (const type of refreshing) {
    assert.equal(shouldRefreshHistory(type), true, type);
  }
  const quiet = [
    "session.text.delta",
    "session.reasoning.delta",
    "permission.asked",
    "permission.replied",
    "session.unknown",
  ];
  for (const type of quiet) {
    assert.equal(shouldRefreshHistory(type), false, type);
  }
});

test("refresh flags for deltas and permission events are false", () => {
  const delta = reduceEvent(
    createChatState(),
    event("session.text.delta", {
      sessionID: "s1",
      assistantMessageID: "m1",
      ordinal: 0,
      delta: "a",
    }),
    "s1",
  );
  assert.equal(delta.refresh, false);

  const asked = reduceEvent(
    createChatState(),
    event("permission.asked", {
      sessionID: "s1",
      id: "p1",
      action: "bash",
      resources: [],
    }),
    "s1",
  );
  assert.equal(asked.refresh, false);
});

test("refresh is true for step, tool, text ended, execution, inbox and complete", () => {
  const types = [
    "session.step.started",
    "session.tool.started",
    "session.text.end",
    "session.execution.started",
    "session.inbox",
    "complete",
  ];
  for (const type of types) {
    const result = reduceEvent(createChatState(), event(type, {}), "s1");
    assert.equal(result.refresh, true, type);
  }
});

test("reduceEvent never mutates the input state", () => {
  const initial: ChatState = {
    running: false,
    permissions: [permission("p1")],
    deltas: { m1: { "0": { text: "a", reasoning: "r" } } },
    error: null,
  };
  const snapshot = structuredClone(initial);

  reduceEvent(
    initial,
    event("session.execution.started", { sessionID: "s1" }),
    "s1",
  );
  reduceEvent(
    initial,
    event("session.text.delta", {
      sessionID: "s1",
      assistantMessageID: "m1",
      ordinal: 1,
      delta: "b",
    }),
    "s1",
  );
  reduceEvent(
    initial,
    event("permission.asked", {
      sessionID: "s1",
      id: "p2",
      action: "bash",
      resources: [],
    }),
    "s1",
  );
  reduceEvent(
    initial,
    event("permission.replied", { sessionID: "s1", requestID: "p1" }),
    "s1",
  );
  reduceEvent(
    initial,
    event("session.step.failed", {
      sessionID: "s1",
      error: { message: "x" },
    }),
    "s1",
  );

  assert.deepEqual(initial, snapshot);
  assert.notEqual(initial.permissions, snapshot.permissions);
});

test("unchanged updates return the same state object", () => {
  const state = createChatState();
  const unknown = reduceEvent(state, event("session.unknown", { x: 1 }), "s1");
  assert.equal(unknown.state, state);
  assert.equal(unknown.refresh, false);

  const step = reduceEvent(
    state,
    event("session.step.started", { sessionID: "s1" }),
    "s1",
  );
  assert.equal(step.state, state);
  assert.equal(step.refresh, true);

  const started: ChatState = { ...createChatState(), running: true };
  const again = reduceEvent(
    started,
    event("session.execution.started", { sessionID: "s1" }),
    "s1",
  );
  assert.equal(again.state, started);
});

test("mergePermissions drops later duplicates by id", () => {
  const first = permission("p1", "first");
  const duplicate = permission("p1", "second");
  const second = permission("p2", "third");
  const merged = mergePermissions([first, duplicate, second]);
  assert.deepEqual(
    merged.map((item) => [item.id, item.message]),
    [
      ["p1", "first"],
      ["p2", "third"],
    ],
  );
  assert.equal(merged[0], first);
});

function message(id: string, createdAt: number): Message {
  return {
    id,
    type: "user",
    text: id,
    time: { created: createdAt },
  };
}

test("orderMessages sorts by created time and keeps the last limit", () => {
  const input = [
    message("b", 30),
    message("a", 10),
    message("d", 40),
    message("c", 20),
  ];
  const ordered = orderMessages(input, 3);
  assert.deepEqual(
    ordered.map((item) => item.id),
    ["c", "b", "d"],
  );
  assert.deepEqual(
    input.map((item) => item.id),
    ["b", "a", "d", "c"],
  );
  assert.equal(orderMessages(input, 0).length, 0);
});

test("orderMessages uses the default message limit", () => {
  const input: Message[] = [];
  for (let index = 0; index < DEFAULT_MESSAGE_LIMIT + 5; index += 1) {
    input.push(message(`m${index}`, index));
  }
  const ordered = orderMessages(input);
  assert.equal(ordered.length, DEFAULT_MESSAGE_LIMIT);
  assert.equal(ordered[0].id, "m5");
  assert.equal(ordered[ordered.length - 1].id, `m${DEFAULT_MESSAGE_LIMIT + 4}`);
});

test("overlayText joins one kind in ascending numeric ordinal order", () => {
  const deltas = {
    m1: {
      "10": { text: "c", reasoning: "z" },
      "2": { text: "a", reasoning: "y" },
      "1": { text: "b", reasoning: "x" },
    },
  };
  assert.equal(overlayText(deltas, "m1", "text"), "bac");
  assert.equal(overlayText(deltas, "m1", "reasoning"), "xyz");
  assert.equal(overlayText(deltas, "missing", "text"), "");
  assert.equal(overlayText({ m1: {} }, "m1", "reasoning"), "");
});
