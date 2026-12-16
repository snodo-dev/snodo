import { loadGuardConfig, type GuardPhase } from "./config.ts";
import type { Completion, ValidatorResult } from "./judge.ts";
import { runQuorum } from "./quorum.ts";
import { buildGuardEvent, createCallId, type GuardEvent } from "./events.ts";

export type GuardVerdict = "pass" | "warn" | "blocker" | "escalate" | "validator_error";

export interface GuardOptions {
  complete: Completion;
  concurrency?: number;
  timeoutMs?: number;
  onResult?: (result: ValidatorResult) => void | Promise<void>;
  /** Observability is fail-open; hook errors are ignored. */
  onEvent?: (event: GuardEvent) => void | Promise<void>;
  metadata?: Record<string, string>;
  /** Include request, response and validator justifications in events. */
  includeContent?: boolean;
}

export interface GuardResult<Output = unknown> {
  allowed: boolean;
  output?: Output;
  verdict: GuardVerdict;
  reasons: string[];
  phase: GuardPhase;
}

export interface GuardConfig {
  validators: Array<{
    validator_id: string;
    evaluation_phase: GuardPhase;
    severity_cap: "pass" | "warn" | "blocker";
    criteria: string[];
    tools?: unknown;
  }>;
  disagreement_policy?: string;
  [key: string]: unknown;
}

function resultFor<Output>(
  phase: GuardPhase,
  decision: Awaited<ReturnType<typeof runQuorum>>,
  output?: Output,
): GuardResult<Output> {
  const { action } = decision.decision;
  const ordered = [...decision.results].sort((a, b) => {
    const priority = (r: ValidatorResult) => r.error || r.severity === "blocker" || r.severity === "warn" ? 0 : 1;
    return priority(a) - priority(b);
  });
  const reasons = ordered.map((item) => item.justification);
  if (action === "halt") {
    return { allowed: false, verdict: decision.results.some((item) => item.error) ? "validator_error" : "blocker", reasons, phase };
  }
  if (action === "escalate") return { allowed: false, verdict: "escalate", reasons, phase };
  if (action === "log") return { allowed: true, ...(output === undefined ? {} : { output }), verdict: "warn", reasons, phase };
  return { allowed: true, ...(output === undefined ? {} : { output }), verdict: "pass", reasons, phase };
}

/** Wrap an async call with protocol pre-execution and post-execution validators. */
export function guard<Input extends string, Output>(
  config: GuardConfig,
  options: GuardOptions,
  fn: (input: Input) => Promise<Output>,
): (input: Input) => Promise<GuardResult<Output>> {
  const protocol = loadGuardConfig(config);
  return async (input: Input): Promise<GuardResult<Output>> => {
    const callId = options.onEvent ? createCallId() : "";
    const preStarted = Date.now();
    const pre = await runQuorum(
      protocol.pre_execute.validators, protocol.pre_execute.policy, input, "request", options.complete, undefined,
      { concurrency: options.concurrency, timeoutMs: options.timeoutMs, onResult: options.onResult, quorum_threshold: protocol.pre_execute.quorum_threshold },
    );
    const preDuration = Date.now() - preStarted;
    const preResult = resultFor<Output>("pre_execute", pre);
    try {
      if (options.onEvent) await options.onEvent(buildGuardEvent(
        callId, "pre_execute", protocol.pre_execute.policy, pre, preResult, preStarted, preDuration,
        options.metadata, options.includeContent ? { request: input } : undefined,
      ));
    } catch {
      // Event construction and delivery must not affect guard decisions.
    }
    if (!preResult.allowed) return preResult;

    const output = await fn(input);
    const response = String(output);
    const postStarted = Date.now();
    const post = await runQuorum(
      protocol.post_execute.validators, protocol.post_execute.policy, response, "response", options.complete, input,
      { concurrency: options.concurrency, timeoutMs: options.timeoutMs, onResult: options.onResult, quorum_threshold: protocol.post_execute.quorum_threshold },
    );
    const postDuration = Date.now() - postStarted;
    const postResult = resultFor("post_execute", post, output);
    try {
      if (options.onEvent) await options.onEvent(buildGuardEvent(
        callId, "post_execute", protocol.post_execute.policy, post, postResult, postStarted, postDuration,
        options.metadata, options.includeContent ? { request: input, response } : undefined,
      ));
    } catch {
      // Event construction and delivery must not affect guard decisions.
    }
    return postResult;
  };
}
