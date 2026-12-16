export { createHttpSink } from "./sink.ts";
export type { HttpSink, HttpSinkOptions } from "./sink.ts";
export type { GuardEvent } from "./events.ts";
export { guard } from "./guard.ts";
export type { GuardConfig, GuardOptions, GuardResult, GuardVerdict } from "./guard.ts";
export type { GuardPhase, GuardProtocolConfig } from "./config.ts";
export type { Completion, CompletionResponse, CompletionUsage, ValidatorResult } from "./judge.ts";

/** Package identifier retained for the package smoke test. */
export const guardPackageName = "@snodo/guard";
