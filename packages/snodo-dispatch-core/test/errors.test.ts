import { strict as assert } from "node:assert";
import { test } from "node:test";
import { OpencodeHttpError } from "../src/errors.ts";
import {
  DEFAULT_MESSAGE_LIMIT,
  DEFAULT_SESSION_LIMIT,
  EVENT_RECONNECT_DELAY_MS,
} from "../src/constants.ts";
import * as typesModule from "../src/types.ts";

test("default message contains the status", () => {
  const error = new OpencodeHttpError(503);
  assert.match(error.message, /503/);
  assert.equal(error.status, 503);
});

test("custom message replaces the default", () => {
  const error = new OpencodeHttpError(404, "Not here");
  assert.equal(error.message, "Not here");
  assert.equal(error.status, 404);
});

test("error has the OpencodeHttpError name", () => {
  const error = new OpencodeHttpError(500);
  assert.equal(error.name, "OpencodeHttpError");
});

test("error is an instance of Error and OpencodeHttpError", () => {
  const error = new OpencodeHttpError(500);
  assert.ok(error instanceof Error);
  assert.ok(error instanceof OpencodeHttpError);
});

test("a subclass instance still passes instanceof and keeps its status", () => {
  class CustomError extends OpencodeHttpError {}
  const error = new CustomError(418, "teapot");
  assert.ok(error instanceof OpencodeHttpError);
  assert.ok(error instanceof CustomError);
  assert.equal(error.status, 418);
  assert.equal(error.message, "teapot");
});

test("types module has no runtime exports", () => {
  assert.deepEqual(Object.keys(typesModule), []);
});

test("constants have the expected values", () => {
  assert.equal(DEFAULT_SESSION_LIMIT, 500);
  assert.equal(DEFAULT_MESSAGE_LIMIT, 200);
  assert.equal(EVENT_RECONNECT_DELAY_MS, 1000);
});
