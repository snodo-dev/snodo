import type { PolicyName } from "./policy.ts";

export type GuardPhase = "pre_execute" | "post_execute";

export interface GuardValidator {
  id: string;
  criteria: string[];
  severity_cap: "pass" | "warn" | "blocker";
}

export interface GuardPhaseConfig {
  validators: GuardValidator[];
  policy: PolicyName;
  quorum_threshold: number;
}

export interface GuardProtocolConfig {
  pre_execute: GuardPhaseConfig;
  post_execute: GuardPhaseConfig;
}

export type ConfigErrorCode =
  | "invalid_protocol"
  | "invalid_validators"
  | "invalid_validator"
  | "validator_tools_unsupported"
  | "unknown_policy"
  | "phase_without_validators";

export class GuardConfigError extends Error {
  readonly code: ConfigErrorCode;

  constructor(code: ConfigErrorCode, message: string) {
    super(message);
    this.name = "GuardConfigError";
    this.code = code;
  }
}

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);

const phases: readonly GuardPhase[] = ["pre_execute", "post_execute"];
const severities = ["pass", "warn", "blocker"] as const;
const policies = ["unanimous", "majority", "quorum", "any"] as const;

/** Read only the protocol fields required by the tool-free guard. */
export function loadGuardConfig(protocol: unknown): GuardProtocolConfig {
  if (!isRecord(protocol)) {
    throw new GuardConfigError("invalid_protocol", "Protocol config must be an object.");
  }
  if (!Array.isArray(protocol.validators)) {
    throw new GuardConfigError("invalid_validators", "Protocol config must contain a validators array.");
  }

  const policy = protocol.disagreement_policy === undefined ? "unanimous" : protocol.disagreement_policy;
  if (typeof policy !== "string" || !policies.includes(policy as PolicyName)) {
    throw new GuardConfigError("unknown_policy", `Unknown policy: ${String(policy)}`);
  }

  const byPhase: Record<GuardPhase, GuardValidator[]> = {
    pre_execute: [],
    post_execute: [],
  };
  for (const value of protocol.validators) {
    if (!isRecord(value)) {
      throw new GuardConfigError("invalid_validator", "Each validator must be an object.");
    }
    const phase = value.evaluation_phase;
    if (phase !== "pre_execute" && phase !== "post_execute") {
      throw new GuardConfigError("invalid_validator", "Validator evaluation_phase must be pre_execute or post_execute.");
    }
    if (Object.hasOwn(value, "tools")) {
      throw new GuardConfigError(
        "validator_tools_unsupported",
        `Validator ${String(value.validator_id ?? "<unknown>")} declares tools; a guard has no repository to inspect.`,
      );
    }
    if (typeof value.validator_id !== "string" || value.validator_id.length === 0) {
      throw new GuardConfigError("invalid_validator", "Validator validator_id must be a non-empty string.");
    }
    if (!Array.isArray(value.criteria) || !value.criteria.every((item) => typeof item === "string")) {
      throw new GuardConfigError("invalid_validator", `Validator ${value.validator_id} criteria must be an array of strings.`);
    }
    const cap = value.severity_cap;
    if (typeof cap !== "string" || !severities.includes(cap as (typeof severities)[number])) {
      throw new GuardConfigError("invalid_validator", `Validator ${value.validator_id} has an invalid severity_cap.`);
    }
    byPhase[phase].push({
      id: value.validator_id,
      criteria: [...value.criteria] as string[],
      severity_cap: cap as GuardValidator["severity_cap"],
    });
  }

  for (const phase of phases) {
    if (byPhase[phase].length === 0) {
      throw new GuardConfigError("phase_without_validators", `Phase ${phase} has no validators.`);
    }
  }

  const phaseConfig = (validators: GuardValidator[]): GuardPhaseConfig => ({
    validators,
    policy: policy as PolicyName,
    quorum_threshold: 0.67,
  });
  return {
    pre_execute: phaseConfig(byPhase.pre_execute),
    post_execute: phaseConfig(byPhase.post_execute),
  };
}
