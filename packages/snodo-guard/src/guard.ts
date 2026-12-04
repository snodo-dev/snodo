import { loadGuardConfig, type GuardPhase } from "./config.ts";
import type { Completion, ValidatorResult } from "./judge.ts";
import { runQuorum } from "./quorum.ts";

export type GuardVerdict = "pass" | "warn" | "blocker" | "escalate" | "validator_error";

export interface GuardOptions {
  complete: Completion;
  concurrency?: number;
  timeoutMs?: number;
  onResult?: (result: ValidatorResult) => void | Promise<void>;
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
    const pre = await runQuorum(
      protocol.pre_execute.validators, protocol.pre_execute.policy, input, "request", options.complete, undefined,
      { concurrency: options.concurrency, timeoutMs: options.timeoutMs, onResult: options.onResult, quorum_threshold: protocol.pre_execute.quorum_threshold },
    );
    const preResult = resultFor<Output>("pre_execute", pre);
    if (!preResult.allowed) return preResult;

    const output = await fn(input);
    const post = await runQuorum(
      protocol.post_execute.validators, protocol.post_execute.policy, String(output), "response", options.complete, input,
      { concurrency: options.concurrency, timeoutMs: options.timeoutMs, onResult: options.onResult, quorum_threshold: protocol.post_execute.quorum_threshold },
    );
    return resultFor("post_execute", post, output);
  };
}
