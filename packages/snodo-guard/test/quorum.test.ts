import { strict as assert } from "node:assert";
import { test } from "node:test";
import { runQuorum } from "../src/quorum.ts";
import type { GuardValidator } from "../src/config.ts";
import type { Completion } from "../src/judge.ts";

const validators: GuardValidator[] = ["a", "b", "c"].map((id) => ({
  id, criteria: ["Check text"], severity_cap: "blocker",
}));
const answer = (severity = "pass") => JSON.stringify({ severity, justification: "Checked." });
const delayedCompletion = (delays: Record<string, number>, active?: { count: number; max: number }): Completion => async (prompt) => {
  const id = validators.find((validator) => prompt.includes(`Validator: ${validator.id}`))?.id ?? "";
  if (active) { active.count++; active.max = Math.max(active.max, active.count); }
  await new Promise((resolve) => setTimeout(resolve, delays[id] ?? 0));
  if (active) active.count--;
  return answer();
};

test("returns results in configured order and hooks in completion order", async () => {
  const hooked: string[] = [];
  const { results, decision } = await runQuorum(validators, "unanimous", "text", "request", delayedCompletion({ a: 20, b: 1, c: 5 }), undefined, {
    concurrency: 3, onResult: (result) => { hooked.push(result.validator_id); },
  });
  assert.deepEqual(results.map((result) => result.validator_id), ["a", "b", "c"]);
  assert.deepEqual(hooked, ["b", "c", "a"]);
  assert.equal(decision.action, "proceed");
});

test("bounds concurrency", async () => {
  const active = { count: 0, max: 0 };
  await runQuorum(validators, "any", "text", "response", delayedCompletion({ a: 5, b: 5, c: 5 }, active), undefined, { concurrency: 2 });
  assert.equal(active.max, 2);
});

test("times out a validator and fails closed", async () => {
  const { results, decision } = await runQuorum([validators[0]], "any", "text", "request", () => new Promise((resolve) => setTimeout(() => resolve(answer()), 40)), undefined, { timeoutMs: 2 });
  assert.equal(results[0].error, true);
  assert.equal(decision.action, "halt");
});

test("a throwing validator does not prevent other results", async () => {
  const seen: string[] = [];
  const completion: Completion = async (prompt) => {
    if (prompt.includes("Validator: a")) throw new Error("broken");
    return answer();
  };
  const { results } = await runQuorum(validators, "majority", "text", "request", completion, undefined, {
    concurrency: 2, onResult: (result) => { seen.push(result.validator_id); },
  });
  assert.equal(results[0].error, true);
  assert.equal(results[1].error, false);
  assert.equal(results[2].error, false);
  assert.equal(seen.length, 3);
});

test("decision matches direct policy evaluation", async () => {
  const run = await runQuorum(validators, "quorum", "text", "request", delayedCompletion({}), undefined, { quorum_threshold: 0.67 });
  assert.deepEqual(run.decision, (await import("../src/policy.ts")).evaluate({ results: run.results, policy: "quorum", phase: "text", quorum_threshold: 0.67 }));
});
