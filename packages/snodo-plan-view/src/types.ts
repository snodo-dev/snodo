/** Shape of a plan detail payload consumed by the plan view. */
type PlanRun = {
  started_at?: number | null;
  completed_at?: number | null;
  status?: string | null;
  [key: string]: unknown;
};

type PlanTask = {
  status?: string | null;
  wave?: string | number | null;
  runs?: PlanRun[];
  [key: string]: unknown;
};

type PlanWave = {
  id?: string | number | null;
  tasks?: string[];
  depends_on?: Array<string | number>;
  [key: string]: unknown;
};

type PlanEvent = {
  type?: string;
  t?: number;
  task?: string;
  coder?: string;
  validators?: string[];
  outcome?: string | null;
  [key: string]: unknown;
};

type PlanNowEntry = {
  job_id?: string;
  model?: string;
  source?: string;
  files?: string[];
  last_line?: string;
  [key: string]: unknown;
};

type PlanSibling = {
  name?: string;
  [key: string]: unknown;
};

type PlanLinks = {
  upstream?: Array<Record<string, unknown>>;
  downstream?: Array<Record<string, unknown>>;
  error?: unknown;
  [key: string]: unknown;
};

type PlanStage = {
  kind: string;
  ref?: string | number | null;
  agent?: string | null;
  [key: string]: unknown;
};

/** A reconciled commit inferred from timing. */
export interface PlanRecon {
  recon_id: string;
  created_at?: number;
  completed_at?: number | null;
  status?: "running" | "complete" | "failed";
  agent_count?: number;
  succeeded_agents?: number;
  failed_agents?: number;
  inferred?: boolean;
  [key: string]: unknown;
}

/** Plan detail data. Known keys are optional and extra keys are preserved. */
export interface PlanDetail {
  name?: string;
  intent?: string;
  intent_ref?: string | null;
  intent_text?: string | null;
  delivery?: string;
  kind?: string;
  title?: string;
  note?: string;
  log?: unknown;
  error?: string | null;
  integration?: Record<string, unknown> | null;
  waves?: PlanWave[];
  tasks?: Record<string, PlanTask>;
  events?: PlanEvent[];
  validators?: Record<string, unknown>;
  validator_models?: Record<string, unknown>;
  validator_selection?: Record<string, unknown>;
  now?: Record<string, PlanNowEntry> | null;
  usage?: Record<string, unknown>;
  siblings?: {
    intent_known?: boolean;
    siblings?: PlanSibling[];
    [key: string]: unknown;
  };
  links?: PlanLinks;
  recons?: PlanRecon[];
  run_window?: {
    start?: number | null;
    end?: number | null;
    [key: string]: unknown;
  };
  [key: string]: unknown;
}

/** Data source passed to the plan view when the host fetches its own data. */
export interface PlanViewSource {
  detail(): Promise<PlanDetail> | PlanDetail;
  links?(): Promise<PlanLinks | undefined> | PlanLinks | undefined;
  stage?(stage: PlanStage): Promise<PlanDetail> | PlanDetail;
}

/** Options accepted by the plan view mount function. */
export interface PlanViewOptions {
  project?: string;
  plan?: string;
  source?: PlanViewSource;
  onSelectPlan?: (plan: string, project?: string) => void;
  withLinks?: boolean;
  autoplay?: boolean;
}

/** Handle returned by mounting the plan view with a data source. */
export interface PlanViewHandle {
  refresh(): Promise<void>;
  destroy(): void;
}
