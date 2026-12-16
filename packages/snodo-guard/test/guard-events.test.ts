import { strict as assert } from "node:assert";
import { test } from "node:test";
import { guard, createHttpSink, type GuardEvent } from "../src/index.ts";

const config = {
  validators: ["pre_execute", "post_execute"].map((phase) => ({
    validator_id: phase, evaluation_phase: phase as "pre_execute" | "post_execute",
    severity_cap: "blocker" as const, criteria: ["Check"],
  })),
  disagreement_policy: "unanimous",
};
const complete = async () => JSON.stringify({ severity: "pass", justification: "private justification" });
const fn = async () => "private response";
const request = "private request";

test("emits one event per phase with a shared call id and phase decisions", async () => {
  const events: GuardEvent[] = [];
  const ask = guard(config, { complete, onEvent: (event) => { events.push(event); } }, fn);
  const result = await ask(request);
  assert.equal(result.verdict, "pass");
  assert.equal(events.length, 2);
  assert.ok(events[0].call_id);
  assert.equal(events[0].call_id, events[1].call_id);
  assert.deepEqual(events.map((e) => e.phase), ["pre_execute", "post_execute"]);
  for (const event of events) {
    assert.equal(event.allowed, true);
    assert.equal(event.verdict, "pass");
    assert.equal(event.policy, "unanimous");
    assert.equal(event.action, "proceed");
    assert.equal(event.validators[0].validator_id, event.phase);
    assert.equal(event.validators[0].severity, "pass");
    assert.equal(event.validators[0].error, false);
    assert.ok(Number.isFinite(Date.parse(event.started_at)));
    assert.ok(event.duration_ms >= 0);
  }
  await ask(request);
  assert.notEqual(events[0].call_id, events[2].call_id);
  assert.equal(typeof createHttpSink, "function");
});

test("a blocked pre phase emits only its event", async () => {
  const events: GuardEvent[] = [];
  let called = false;
  const ask = guard(config, {
    complete: async () => JSON.stringify({ severity: "blocker", justification: "blocked" }),
    onEvent: (event) => { events.push(event); },
  }, async () => { called = true; return "unused"; });
  const result = await ask(request);
  assert.equal(called, false);
  assert.equal(result.verdict, "blocker");
  assert.equal(events.length, 1);
  assert.equal(events[0].phase, "pre_execute");
  assert.equal(events[0].allowed, false);
  assert.equal(events[0].action, "halt");
});

test("includes validator model, usage and duration", async () => {
  const events: GuardEvent[] = [];
  const usage = { input_tokens: 12, output_tokens: 3, cost_usd: 0.01 };
  const ask = guard(config, {
    complete: async () => ({ text: await complete(), model: "test-model", usage }),
    onEvent: (event) => { events.push(event); },
  }, fn);
  await ask(request);
  for (const event of events) {
    const validator = event.validators[0];
    assert.equal(validator.model, "test-model");
    assert.deepEqual(validator.usage, usage);
    assert.notEqual(validator.usage, usage);
    assert.ok(typeof validator.duration_ms === "number" && validator.duration_ms >= 0);
  }
});

test("content is absent by default and included only when requested", async () => {
  for (const includeContent of [false, true]) {
    const events: GuardEvent[] = [];
    await guard(config, { complete, includeContent, onEvent: (event) => { events.push(event); } }, fn)(request);
    if (!includeContent) {
      const serialized = JSON.stringify(events);
      for (const text of [request, "private response", "private justification"]) assert.ok(!serialized.includes(text));
      assert.ok(!("request" in events[0]));
      assert.ok(!("justification" in events[0].validators[0]));
    } else {
      assert.equal(events[0].request, request);
      assert.ok(!("response" in events[0]));
      assert.equal(events[1].request, request);
      assert.equal(events[1].response, "private response");
      assert.equal(events[0].validators[0].justification, "private justification");
      assert.equal(events[1].validators[0].justification, "private justification");
    }
  }
});

test("throwing and rejecting hooks cannot change results", async () => {
  const expected = await guard(config, { complete }, fn)(request);
  for (const onEvent of [() => { throw new Error("sync"); }, async () => { throw new Error("async"); }]) {
    assert.deepEqual(await guard(config, { complete, onEvent }, fn)(request), expected);
    const blocker = async () => JSON.stringify({ severity: "blocker", justification: "blocked" });
    assert.deepEqual(await guard(config, { complete: blocker, onEvent }, fn)(request),
      await guard(config, { complete: blocker }, fn)(request));
  }
});

test("metadata is copied for each event", async () => {
  const metadata = { service: "api", environment: "test" };
  const events: GuardEvent[] = [];
  await guard(config, { complete, metadata, onEvent: (event) => { events.push(event); } }, fn)(request);
  assert.deepEqual(events.map((event) => event.metadata), [metadata, metadata]);
  assert.notEqual(events[0].metadata, metadata);
  assert.notEqual(events[0].metadata, events[1].metadata);
  events[0].metadata.service = "changed";
  assert.equal(metadata.service, "api");
  assert.equal(events[1].metadata.service, "api");
});

test("without an event callback the existing result is unchanged", async () => {
  assert.deepEqual(await guard(config, { complete }, fn)(request), {
    allowed: true, output: "private response", verdict: "pass", reasons: ["private justification"], phase: "post_execute",
  });
});
