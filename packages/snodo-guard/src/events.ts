import type { GuardPhase } from "./config.ts";
import type { GuardResult } from "./guard.ts";
import type { CompletionUsage, JudgeSeverity } from "./judge.ts";
import type { PolicyAction, PolicyName } from "./policy.ts";
import type { QuorumResult } from "./quorum.ts";

export interface GuardEvent {
  call_id: string;
  phase: GuardPhase;
  started_at: string;
  duration_ms: number;
  allowed: boolean;
  verdict: GuardResult["verdict"];
  policy: PolicyName;
  action: PolicyAction;
  validators: Array<{
    validator_id: string;
    severity: JudgeSeverity;
    error: boolean;
    model?: string;
    usage?: CompletionUsage;
    duration_ms?: number;
    justification?: string;
  }>;
  metadata: Record<string, string>;
  request?: string;
  response?: string;
}

let fallbackSequence = 0;
/** Generate a correlation ID even on platforms without crypto.randomUUID. */
export function createCallId(): string {
  try {
    if (globalThis.crypto?.randomUUID) return globalThis.crypto.randomUUID();
  } catch {
    // A missing or unavailable crypto implementation must not affect the guard.
  }
  return `fallback-${Date.now().toString(36)}-${(++fallbackSequence).toString(36)}-${Math.random().toString(36).slice(2)}`;
}

/** Construct a detached, content-free-by-default snapshot of a phase. */
export function buildGuardEvent(
  callId: string, phase: GuardPhase, policy: PolicyName, quorum: QuorumResult,
  result: GuardResult, started: number, duration: number, metadata?: Record<string, string>,
  content?: { request: string; response?: string },
): GuardEvent {
  return {
    call_id: callId, phase, started_at: new Date(started).toISOString(), duration_ms: duration,
    allowed: result.allowed, verdict: result.verdict, policy, action: quorum.decision.action,
    validators: quorum.results.map((item) => ({
      validator_id: item.validator_id, severity: item.severity, error: item.error,
      ...(item.model === undefined ? {} : { model: item.model }),
      ...(item.usage === undefined ? {} : { usage: { ...item.usage } }),
      ...(item.duration_ms === undefined ? {} : { duration_ms: item.duration_ms }),
      ...(content === undefined ? {} : { justification: item.justification }),
    })),
    metadata: { ...metadata },
    ...(content === undefined ? {} : content),
  };
}
