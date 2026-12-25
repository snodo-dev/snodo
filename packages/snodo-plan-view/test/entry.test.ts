import { strict as assert } from "node:assert";
import { readFileSync } from "node:fs";
import { test } from "node:test";

(globalThis as unknown as { window: unknown }).window = globalThis;
const entry = await import("../src/index.ts");

interface PlanWindow {
  snodoPlan: {
    layout: {
      build(detail: unknown): { nodes?: unknown[]; edges?: unknown[] };
    };
    timeline: {
      build(detail: unknown): { duration?: unknown };
    };
  };
}

test("entry exports the two mount functions", () => {
  assert.equal(typeof entry.mountPlanView, "function");
  assert.equal(typeof entry.mountDetail, "function");
});

test("fixture layout and timeline build in node", () => {
  const fixture = JSON.parse(
    readFileSync(
      new URL("./fixtures/plan_detail_sample.json", import.meta.url),
      "utf8",
    ),
  ) as unknown;
  const plan = (globalThis as unknown as PlanWindow).snodoPlan;
  const layout = plan.layout.build(fixture);
  assert.ok(Array.isArray(layout.nodes) && layout.nodes.length > 0);
  const timeline = plan.timeline.build(fixture);
  assert.equal(typeof timeline.duration, "number");
  assert.ok((timeline.duration as number) > 0);
});

test("entry publishes global d3 selection for bundlers", () => {
  const d3 = (
    globalThis as unknown as { d3?: { select?: unknown; selectAll?: unknown } }
  ).d3;
  assert.equal(typeof d3?.select, "function");
  assert.equal(typeof d3?.selectAll, "function");
});
