import { strict as assert } from "node:assert";
import { test } from "node:test";
import { guardPackageName } from "../src/index.ts";

test("guard package exports its package name", () => {
  assert.equal(guardPackageName, "@snodo/guard");
});
