import { strict as assert } from "node:assert";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import * as core from "../src/index.ts";

const EXPECTED_RUNTIME_EXPORTS = [
  "DEFAULT_MESSAGE_LIMIT",
  "DEFAULT_SESSION_LIMIT",
  "EVENT_RECONNECT_DELAY_MS",
  "OpencodeHttpError",
  "createChatState",
  "createOpencodeClient",
  "createSseDecoder",
  "eventBelongsToSession",
  "isRecord",
  "isTerminalEvent",
  "mergePermissions",
  "normalizeMessage",
  "normalizeMessageList",
  "normalizePart",
  "normalizePermission",
  "normalizePermissionList",
  "normalizeSession",
  "normalizeSessionList",
  "opencodeRoutes",
  "openEventStream",
  "orderMessages",
  "overlayText",
  "parseEventFrame",
  "reduceEvent",
  "requestJson",
  "shouldRefreshHistory",
  "unwrapData",
  "unwrapList",
].sort();

const TYPE_ONLY_NAMES = [
  "AssistantMessage",
  "ChatState",
  "ConnectionState",
  "DeltaEntry",
  "DeltaOverlay",
  "FetchLike",
  "HeadersProvider",
  "Message",
  "MessageError",
  "MessageRetry",
  "MessageTime",
  "ModelRef",
  "OpencodeClient",
  "OpencodeClientOptions",
  "OpencodeEvent",
  "OpencodeHttpMethod",
  "OpencodeMessage",
  "OpencodeRequestInit",
  "OpencodeRoutes",
  "OpencodeSession",
  "OpencodeStreamOptions",
  "OpenEventStreamOptions",
  "Part",
  "PermissionDecision",
  "PermissionRepliedData",
  "PermissionRequest",
  "ReasoningPart",
  "ReduceResult",
  "Session",
  "SessionCreateRequest",
  "SessionDeltaData",
  "SessionLocation",
  "SessionMetadata",
  "SessionTime",
  "SessionUpdateRequest",
  "SseDecoder",
  "TextPart",
  "ToolContent",
  "ToolPart",
  "ToolState",
  "ToolStatus",
  "UserMessage",
];

test("index exports the exact runtime surface", () => {
  assert.deepEqual(Object.keys(core).sort(), EXPECTED_RUNTIME_EXPORTS);
});

test("index exports no value named after a type", () => {
  const runtimeNames = new Set(Object.keys(core));
  for (const name of TYPE_ONLY_NAMES) {
    assert.equal(runtimeNames.has(name), false, `${name} should be type-only`);
  }
});

test("README samples import only names exported by the package", () => {
  const readme = readFileSync(new URL("../README.md", import.meta.url), "utf8");
  const importPattern =
    /import\s*(?:type\s*)?\{([^}]*)\}\s*from\s*["']@snodo\/dispatch-core["']/g;
  const exported = new Set([...EXPECTED_RUNTIME_EXPORTS, ...TYPE_ONLY_NAMES]);
  let matches = 0;
  for (const match of readme.matchAll(importPattern)) {
    matches += 1;
    const names = match[1]
      .split(",")
      .map((part: string) => part.trim())
      .filter((part: string) => part.length > 0)
      .map((part: string) =>
        part.replace(/^type\s+/, "").split(/\s+as\s+/)[0].trim(),
      );
    for (const name of names) {
      assert.equal(
        exported.has(name),
        true,
        `${name} is not exported by the package`,
      );
    }
  }
  assert.ok(matches > 0, "README should contain a package import sample");
});
