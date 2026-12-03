/** Existing validator finding severities accepted by Snodo policies. */
export type ValidatorSeverity = "pass" | "warn" | "blocker";

/** A single validator's verdict. Operational errors fail closed. */
export interface ValidatorResult {
  severity: ValidatorSeverity;
  error: boolean;
}

export type PolicyName = "unanimous" | "majority" | "quorum" | "any";
export type PolicyAction = "proceed" | "log" | "escalate" | "halt";

/** The decision and severity counts produced by the Python policy evaluator. */
export interface PolicyDecision {
  action: PolicyAction;
  consensus_achieved: boolean;
  pass_count: number;
  warn_count: number;
  blocker_count: number;
  total_count: number;
}

export interface EvaluatePolicyOptions {
  results: readonly ValidatorResult[];
  policy: PolicyName | string;
  /** Included for callers passing phase-aware policy inputs; policy rules are phase-independent. */
  phase: string;
  /** Required fraction for quorum. Defaults to the engine's 0.67. */
  quorum_threshold?: number;
}

/**
 * Apply Snodo's disagreement policy synchronously, without side effects.
 * Unknown policy names and invalid quorum thresholds are rejected.
 */
export function evaluate({
  results,
  policy,
  quorum_threshold = 0.67,
}: EvaluatePolicyOptions): PolicyDecision {
  if (policy !== "unanimous" && policy !== "majority" && policy !== "quorum" && policy !== "any") {
    throw new Error(`Unknown policy: ${policy}`);
  }
  if (!Number.isFinite(quorum_threshold) || quorum_threshold < 0 || quorum_threshold > 1) {
    throw new Error("quorum_threshold must be between 0.0 and 1.0");
  }

  const total_count = results.length;
  const pass_count = results.filter((result) => result.severity === "pass").length;
  const warn_count = results.filter((result) => result.severity === "warn").length;
  const blocker_count = results.filter((result) => result.severity === "blocker").length;
  const counts = { pass_count, warn_count, blocker_count, total_count };
  const decision = (action: PolicyAction, consensus_achieved: boolean): PolicyDecision => ({
    action,
    consensus_achieved,
    ...counts,
  });

  if (total_count === 0) return decision("halt", false);
  if (results.some((result) => result.error)) return decision("halt", false);
  if (blocker_count > 0) return decision("halt", false);

  let approved: boolean;
  switch (policy) {
    case "unanimous":
      approved = pass_count === total_count;
      break;
    case "majority":
      approved = pass_count > total_count / 2;
      break;
    case "quorum":
      approved = pass_count >= total_count * quorum_threshold;
      break;
    case "any":
      approved = pass_count >= 1;
      break;
  }

  if (!approved) return decision("escalate", false);
  return decision(warn_count > 0 ? "log" : "proceed", true);
}
