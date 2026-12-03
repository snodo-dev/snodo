import { strict as assert } from "node:assert";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { evaluate } from "../src/policy.ts";

interface FixtureCase {
  name: string;
  policy: string;
  phase: string;
  quorum_threshold?: number;
  results: { severity: "pass" | "warn" | "blocker"; error: boolean }[];
  expected: {
    action: string;
    consensus_achieved: boolean;
    pass_count: number;
    warn_count: number;
    blocker_count: number;
    total_count: number;
  };
}

const fixturePath = new URL("../../../tests/fixtures/guard/policy_conformance.json", import.meta.url);
const cases = JSON.parse(readFileSync(fixturePath, "utf8")) as FixtureCase[];

test("policy evaluator matches every shared conformance case", () => {
  cases.forEach((fixture, index) => {
    const actual = evaluate({
      results: fixture.results,
      policy: fixture.policy,
      phase: fixture.phase,
      quorum_threshold: fixture.quorum_threshold,
    });
    try {
      assert.deepEqual(actual, fixture.expected);
    } catch {
      assert.fail(
        `Policy fixture case ${index} (${fixture.name}) differs:\n` +
          `expected ${JSON.stringify(fixture.expected)}\n` +
          `actual   ${JSON.stringify(actual)}`,
      );
    }
  });
});

test("policy evaluator rejects unknown policy names clearly", () => {
  assert.throws(
    () => evaluate({ results: [], policy: "unrecognized", phase: "post_execute" }),
    { message: "Unknown policy: unrecognized" },
  );
});
