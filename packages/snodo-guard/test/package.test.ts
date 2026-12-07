import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import test from "node:test";

const packageDir = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const metadata = JSON.parse(readFileSync(resolve(packageDir, "package.json"), "utf8"));

test("package metadata points only to build outputs generated from src", () => {
  assert.equal(metadata.type, "module");
  assert.match(metadata.version, /^\d+\.\d+\.\d+$/);
  assert.deepEqual(metadata.files, ["dist", "README.md", "LICENSE"]);
  assert.ok(metadata.scripts.build);

  const exportsEntries = typeof metadata.exports === "string"
    ? [metadata.exports]
    : Object.values(metadata.exports).flatMap((entry: unknown) =>
        typeof entry === "string" ? [entry] : Object.values(entry as Record<string, string>));
  assert.ok(exportsEntries.length > 0);
  for (const output of exportsEntries) {
    assert.match(output, /^\.\/dist\//);
    const source = resolve(packageDir, "src", output.slice("./dist/".length).replace(/\.d\.ts$|\.js$/, ".ts"));
    assert.ok(existsSync(source), `${output} must be generated from ${source}`);
  }
});
