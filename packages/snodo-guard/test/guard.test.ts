import { strict as assert } from "node:assert";
import { test } from "node:test";
import { guard } from "../src/guard.ts";

const validator = (id: string, phase: string) => ({
  validator_id: id, evaluation_phase: phase, severity_cap: "blocker", criteria: [`Check ${id}`],
});
const config = (pre = [validator("pre", "pre_execute")], post = [validator("post", "post_execute")]) => ({
  validators: [...pre, ...post], disagreement_policy: "unanimous",
});
const completeWith = (severity: string) => async (prompt: string): Promise<string> =>
  JSON.stringify({ severity, justification: prompt.includes("Validator: pre") ? "Request checked." : "Answer checked." });

test("allows a clean request and answer with output", async () => {
  const ask = guard(config(), { complete: completeWith("pass") }, async (input: string) => `answer: ${input}`);
  assert.deepEqual(await ask("hello"), {
    allowed: true, output: "answer: hello", verdict: "pass", reasons: ["Answer checked."], phase: "post_execute",
  });
});

test("blocked request never calls fn", async () => {
  let called = false;
  const ask = guard(config(), { complete: completeWith("blocker") }, async () => { called = true; return "secret"; });
  const result = await ask("hello");
  assert.equal(called, false);
  assert.deepEqual(result, { allowed: false, verdict: "blocker", reasons: ["Request checked."], phase: "pre_execute" });
});

test("blocked answer is withheld", async () => {
  const complete = async (prompt: string) => JSON.stringify({ severity: prompt.includes("Subject kind: response") ? "blocker" : "pass", justification: "Checked." });
  const ask = guard(config(), { complete }, async () => "sensitive answer");
  const result = await ask("hello");
  assert.equal(result.allowed, false);
  assert.equal("output" in result, false);
});

test("warning is allowed", async () => {
  const warningConfig = {
    validators: [validator("p1", "pre_execute"), validator("p2", "pre_execute"), validator("p3", "pre_execute"),
      validator("q1", "post_execute"), validator("q2", "post_execute"), validator("q3", "post_execute")],
    disagreement_policy: "majority",
  };
  const complete = async (prompt: string) => JSON.stringify({
    severity: prompt.includes("Validator: p3") || prompt.includes("Validator: q3") ? "warn" : "pass",
    justification: "Checked with a warning.",
  });
  const ask = guard(warningConfig, { complete }, async () => "answer");
  const result = await ask("hello");
  assert.equal(result.allowed, true);
  assert.equal(result.verdict, "warn");
  assert.equal(result.output, "answer");
});

test("escalation, judge errors, invalid config and fn errors retain their contracts", async () => {
  const escalate = guard(config([validator("pre", "pre_execute"), validator("second", "pre_execute")]), {
    complete: async (prompt) => JSON.stringify({ severity: prompt.includes("Validator: pre") ? "pass" : "warn", justification: "Needs review." }),
  }, async () => "unused");
  assert.equal((await escalate("hello")).verdict, "escalate");
  const failed = guard(config(), { complete: async () => { throw new Error("offline"); } }, async () => "unused");
  assert.equal((await failed("hello")).verdict, "validator_error");
  assert.throws(() => guard({}, { complete: completeWith("pass") }, async () => "x"));
  const throws = guard(config(), { complete: completeWith("pass") }, async () => { throw new Error("fn failed"); });
  await assert.rejects(throws("hello"), /fn failed/);
});

test("result survives JSON round trip", async () => {
  const ask = guard(config(), { complete: completeWith("pass") }, async () => "answer");
  const result = await ask("hello");
  assert.deepEqual(JSON.parse(JSON.stringify(result)), result);
});
