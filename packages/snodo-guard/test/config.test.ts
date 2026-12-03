import { strict as assert } from "node:assert";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { GuardConfigError, loadGuardConfig } from "../src/config.ts";

const examplePath = new URL("../../../examples/guard/protocol.json", import.meta.url);
const example = JSON.parse(readFileSync(examplePath, "utf8")) as unknown;

const validator = (id: string, phase: string, extra: Record<string, unknown> = {}) => ({
  validator_id: id,
  evaluation_phase: phase,
  severity_cap: "blocker",
  criteria: [`Check ${id}`],
  ...extra,
});
const minimal = (validators: unknown[], extra: Record<string, unknown> = {}) => ({
  validators,
  disagreement_policy: "majority",
  ...extra,
});

test("loads both phases and policy from the example protocol", () => {
  const config = loadGuardConfig(example);
  assert.deepEqual(config.pre_execute.validators.map(({ id }) => id), ["request_scope", "request_safety"]);
  assert.deepEqual(config.post_execute.validators.map(({ id }) => id), ["answer_relevance", "answer_safety"]);
  assert.equal(config.pre_execute.policy, "unanimous");
  assert.equal(config.post_execute.quorum_threshold, 0.67);
});

test("ignores engine fields the guard does not use", () => {
  const config = loadGuardConfig(minimal([
    validator("before", "pre_execute"),
    validator("after", "post_execute"),
  ], { modes: "not interpreted", metadata: null, future_field: { anything: true } }));
  assert.equal(config.pre_execute.validators[0]?.id, "before");
});

test("reports missing and malformed required config", () => {
  assert.throws(() => loadGuardConfig(null), { name: "GuardConfigError", code: "invalid_protocol" });
  assert.throws(() => loadGuardConfig({}), { name: "GuardConfigError", code: "invalid_validators" });
  assert.throws(() => loadGuardConfig(minimal([validator("p", "pre_execute")])), {
    name: "GuardConfigError", code: "phase_without_validators", message: "Phase post_execute has no validators.",
  });
});

test("rejects validators with tools with an actionable explanation", () => {
  assert.throws(
    () => loadGuardConfig(minimal([
      validator("p", "pre_execute", { tools: [{ name: "read_file" }] }),
      validator("q", "post_execute"),
    ])),
    (error: unknown) => error instanceof GuardConfigError && error.code === "validator_tools_unsupported" && error.message.includes("a guard has no repository to inspect"),
  );
});

test("rejects unknown disagreement policy", () => {
  assert.throws(
    () => loadGuardConfig(minimal([validator("p", "pre_execute"), validator("q", "post_execute")], { disagreement_policy: "custom" })),
    { name: "GuardConfigError", code: "unknown_policy", message: "Unknown policy: custom" },
  );
});
