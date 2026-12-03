import type { GuardValidator } from "./config.ts";
import { judge, type Completion, type JudgeSubjectKind, type ValidatorResult } from "./judge.ts";
import { evaluate, type PolicyDecision, type PolicyName } from "./policy.ts";

export interface QuorumOptions {
  /** Maximum number of validators judged at once. Defaults to all validators. */
  concurrency?: number;
  /** Deadline for each validator, in milliseconds. Defaults to 30 seconds. */
  timeoutMs?: number;
  /** Called once for each result, in completion order. Hook errors are ignored. */
  onResult?: (result: ValidatorResult) => void | Promise<void>;
  quorum_threshold?: number;
}

export interface QuorumResult {
  decision: PolicyDecision;
  results: ValidatorResult[];
}

/** Run a phase's text validators concurrently and apply its disagreement policy. */
export async function runQuorum(
  validators: readonly GuardValidator[],
  policy: PolicyName,
  text: string,
  kind: JudgeSubjectKind,
  completion: Completion,
  context?: string,
  options: QuorumOptions = {},
): Promise<QuorumResult> {
  const concurrency = options.concurrency ?? Math.max(1, validators.length);
  if (!Number.isInteger(concurrency) || concurrency < 1) {
    throw new Error("concurrency must be a positive integer");
  }
  const results = new Array<ValidatorResult>(validators.length);
  let nextIndex = 0;
  const subject = { kind, text, ...(context === undefined ? {} : { context }) };
  const worker = async (): Promise<void> => {
    while (true) {
      const index = nextIndex++;
      if (index >= validators.length) return;
      const result = await judge(validators[index], subject, completion, options.timeoutMs);
      results[index] = result;
      try {
        await options.onResult?.(result);
      } catch {
        // Logging hooks must not change validator outcomes or stop the remaining work.
      }
    }
  };
  await Promise.all(Array.from({ length: Math.min(concurrency, validators.length) }, () => worker()));
  return {
    decision: evaluate({
      results,
      policy,
      phase: "text",
      quorum_threshold: options.quorum_threshold,
    }),
    results,
  };
}
