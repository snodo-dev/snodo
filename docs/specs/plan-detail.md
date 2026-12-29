# Plan detail event

## Purpose

The cloud renders the same plan detail view as the local dashboard from the
audit trail. The `plan_detail` event carries a read-only snapshot of a plan's
detail, built by `build_plan_detail` in `snodo.infrastructure.plan_detail` and
enveloped by `snodo.infrastructure.plan_detail_payload`. The shared
`@snodo/plan-view` package consumes the detail shape in both hosts.

## Event name and interface version

The audit event type is `plan_detail`. It is introduced at cloud interface
11. The wire rules are defined in the
[cloud sync specification](cloud-sync.md), and the decision is recorded in
[ADR 074](../decisions/074-plan-detail-event-and-plan-view-library.md).

## Envelope

The event's `data` object is:

| key | type | meaning |
|---|---|---|
| `detail_version` | integer | Envelope shape version, currently `1`. Required. |
| `plan_name` | string | The plan's name. Required. |
| `intent_ref` | string or null | The intent id as a plain string, or `null` when absent. Taken from the detail's `intent_ref` when it is a non-empty string. |
| `truncated` | boolean | Present only when the size guard reduced the detail, with value `true`. |
| `detail` | object | The plan detail JSON without the `now` block. Required. |

## Detail keys

The detail is the dashboard plan detail JSON produced by `build_plan_detail`.
Its top-level keys are:

| key | meaning |
|---|---|
| `usage` | Token and timing totals for the plan's tasks. |
| `validator_models` | Validator model label per task and validator id. A model from usage records is kept, except the `quality` validator always shows `no model (tests)`; a validator without a usage model takes the model recorded in the task's validate audit events. |
| `validator_selection` | Validator selection records per task. |
| `run_window` | The plan run window, with nullable `start` and `end` epoch seconds. |
| `events` | Compact plan audit events. |
| `siblings` | Other plans that share the intent. |
| `name` | The plan name. |
| `intent` | The authored plan intent. |
| `intent_ref` | The intent id, a string or `null`. |
| `intent_text` | The full intent text, at most 10,000 characters. |
| `integration` | `branch`, `base_branch` and `base_sha`, each a string or `null`. |
| `delivery` | The integration branch delivery state. |
| `waves` | The plan waves, with `id`, `depends_on` and `tasks`. |
| `tasks` | A map from task id to `status`, `wave` and `runs` timings. |
| `recons` | Optional. Present only when the plan has recons; items are defined in the interface v13 section of the [cloud sync specification](cloud-sync.md), at most 20. |
| `validators` | A map from validator id to validator type. |
| `now` | Removed from every cloud copy. The dashboard-only live block is absent. |

Known keys are optional in the TypeScript `PlanDetail` type and extra keys are
preserved, so a receiver tolerates absent keys and ignores keys it does not
recognize.

## Run window

`run_window` covers the plan's active history. Its `start` is 300 seconds
before the earliest `plan_run` audit event time. When the plan has no
`plan_run` event, it is 300 seconds before the earliest task run `started_at`.
If neither exists, `start` is null. Its `end` is the latest of the plan audit
event times and task run `completed_at` values, and is null with no such
times.

Plan events are read from the active `.snodo/audit.log` together with the
newest rotated archives, at most three (`MAX_AUDIT_ARCHIVES`). The archives
are read oldest first and the active log last. A plan whose events are older
than those archives reads as having no events.

`end` is also null whenever any task in the plan's `status.json` is
`in_progress` or `running`, or the latest run of any task has status
`in_progress` or `running` with no `completed_at`. Only the latest run of a
task can make the plan count as running: an attempt that a later attempt
replaced cannot be running. The run records are kept as recorded, so a
cut-off attempt still has no `completed_at` in the detail and no end time is
invented for it. The builder does not read the plan job's exit code or its
job state file. A failed plan whose latest runs have all ended therefore
still gets an end, and a job that was killed with a task still marked running
keeps a null end in every later detail.

`delivery` is computed from
`snodo.infrastructure.plan_branch_delivery`. It is `in_main` when the plan's
integration branch ref is contained in the repository's current HEAD and the
plan's `status.json` either lists no tasks or lists at least one task whose
status is `completed`. It is `not_in_main` when the ref is not contained in
HEAD, or when it is contained in HEAD while `status.json` lists tasks and none
is `completed`. It is `no_branch` when the ref does not exist. It is evaluated
whenever a detail is built, so a stored row changes only when another detail is
emitted after the merge.

## Excluded content and redaction

- **The `now` block is removed.** It carries the live running-job output lines
  and owned-file lists for the dashboard. Those stay local, and the cloud copy
  renders the view with the live blocks omitted.
- **No spec text, diffs or log text.** The detail builder reads compact plan
  audit events and task run timing, which carry counts, relative paths, branch
  names, models and outcomes. Task specs, file contents, diffs and log output
  are not detail keys; the live block that reads job logs is the removed `now`
  key.
- **Absolute paths are stripped.** Before the envelope is serialized, every
  string value in the detail passes `_sanitize` in
  `snodo.infrastructure.plan_detail_payload`. It removes the project root
  prefix and leaves the relative remainder.
- **Secrets are filtered.** The emission helper applies the secret filter
  `_redact` from `snodo.infrastructure.plan_files` to every string leaf of the
  detail before the payload is built. It replaces secret-looking strings, such
  as provider keys, bearer tokens, credential assignments, credentialed URLs
  and private keys, with `[redacted]`. This includes `intent_text`, branch
  names and other free text. `build_plan_detail_payload` removes `now` and
  strips the project root; it performs no secret filtering itself.

## Size guard

The serialized envelope is compact UTF-8 JSON with no extra whitespace. Its
encoded size is capped at 256 KiB (262,144 bytes). When the envelope exceeds
the cap, the payload builder applies these steps in order and returns the
first candidate that fits:

1. Keep the newest 500 events (`events[-500:]`).
2. Keep the newest 200 events (`events[-200:]`).
3. Keep the last 3 runs per task (`runs[-3:]`).

Any applied trim sets `truncated` to `true` on the returned envelope. An absent
`truncated` key means the detail was not reduced. When the payload still
exceeds the cap after the last step, the builder returns nothing and the event
is not sent. A receiver treats a detail with `truncated: true` as incomplete.

## When it is emitted

`plan_detail` is emitted through the same helper that emits `plan_graph`: on
plan proposal, at run start, when a plan status write changes the detail, and
at plan end. Each emitter runs in its own try block, so a failure in one does
not skip the other. Errors never interrupt planning or a run.

The event is emitted only when cloud sync is on. It is deduplicated by content
digest (`plan_detail_digest`, a SHA-256 hex of the canonical sorted-key JSON of
the envelope); an unchanged detail is not re-emitted, and a run start forces an
event. The emitter skips when a cached lease advertises an interface below 11
and stores no digest, so the next trigger tries again; with no cached lease it
still emits and the client hold applies. The newest `plan_detail` event per
project and plan name wins on the receiving side.

The optional `recons` key is sent only under a cached lease that advertises
interface 13 or later. With a lease below 13, no cached lease, or a missing or
invalid lease version, the emitter drops `recons` from its copy of the detail
before building the payload and digest. Leases at 11 and 12 still receive the
same `plan_detail` event as before, without `recons`. Because the digest is
computed without the key, a later lease at 13 or later yields a different
digest and the next emit carries the list.

## Interface gate

The event requires cloud interface 11 (`CLOUD_INTERFACE_V11`). Its
data keys are declared in `PLAN_DETAIL_DATA_KEYS`: `detail_version`,
`plan_name`, `intent_ref`, `truncated` and `detail`, with `detail_version`,
`plan_name` and `detail` required. Clients hold the `plan_detail` event and its
hash-chain suffix unchanged while the lease advertises an interface below 11,
and retry the chain after a later mint. The cloud advertises version 11 only
after its ingest accepts `plan_detail`. The `plan_graph` hold at interface 10
is separate and unchanged. The `recons` detail key is gated at interface 13:
it is omitted from the emitted detail and its digest unless the cached lease
advertises interface 13 or later.

## Stage modal agent detail

The dashboard stage modal reads `GET /api/plan/stage` for a plan, wave, task or
agent stage. When the stage `kind` is `agent`, the answer includes an
`agent_detail` object:

```json
{
  "role": "validator",
  "model": "qwen4",
  "runs": [
    {
      "t": 1766574600,
      "phase": "post_execute",
      "outcome": "warn",
      "severity": "warn",
      "severity_original": "blocker",
      "justification": "looks good",
      "reused": true,
      "justification_truncated": false
    }
  ],
  "duration_seconds": 42.5
}
```

| key | type | meaning |
|---|---|---|
| `role` | string | `coder` or `validator`. |
| `model` | string or null | The model recorded for the agent, taken from its latest event that carries one. |
| `runs` | array | The agent's runs, oldest first. |
| `duration_seconds` | number or null | The task's recorded duration in seconds for its latest run. |

Each entry in `runs` has `t` (the event time in epoch seconds), `phase`, and
`outcome`. Validator entries also have `severity`, `severity_original`,
`justification`, `reused`, and `justification_truncated`; coder entries omit
those five keys. `justification` is cut to 500 characters and
`justification_truncated` is `true` when that cut happened. Every value may be
null when the recorded evidence has none. Strings in the answer, including
justifications, are redacted like the rest of the stage answer.

`agent_detail` appears only in a stage answer for `kind: "agent"`. A host may
leave the object out, and the modal then shows the stage's events and log.
Verdict text, including validator justifications, is not part of the plan
detail payload.

## Shared view package

`packages/snodo-plan-view` (`@snodo/plan-view`) is the source of truth for the
dashboard plan view. `make plan-ui` copies its sources into `snodo/web/static`;
those copies are generated and must not be edited directly. A host imports the
module and stylesheet and mounts the view:

```ts
import { mountDetail, mountPlanView } from "@snodo/plan-view";
import "@snodo/plan-view/plan.css";
```

`mountPlanView(container, options)` accepts a source with a `detail()` reader
and optional `links()` and `stage()` readers. `mountDetail(container, detail,
options)` wires a source around an already-loaded `PlanDetail` and returns
`update(nextDetail)` and `destroy()`. The cloud detail is passed to
`mountDetail` as the `detail` object from the event envelope; because its `now`
block is absent, the view omits the live blocks and renders the rest of the
plan detail.

## Example

The event's `data` object for a small plan:

```json
{
  "detail_version": 1,
  "plan_name": "cloud-plan-detail",
  "intent_ref": "int_275e51",
  "detail": {
    "name": "cloud-plan-detail",
    "intent": "Show the plan detail in the cloud app.",
    "intent_ref": "int_275e51",
    "intent_text": "Show the plan detail in the cloud app.",
    "delivery": "unmerged",
    "integration": {
      "branch": "plan/cloud-plan-detail/integration",
      "base_branch": "main",
      "base_sha": null
    },
    "waves": [
      {"id": "1", "depends_on": [], "tasks": ["1.1_payload"]}
    ],
    "tasks": {
      "1.1_payload": {
        "status": "completed",
        "wave": "1",
        "runs": [
          {
            "started_at": 1766574000,
            "completed_at": 1766574600,
            "status": "completed"
          }
        ]
      }
    },
    "events": [
      {
        "t": 1766574600,
        "type": "task_merged",
        "task": "1.1_payload",
        "branch": "task/1.1_payload",
        "merge_sha": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
      }
    ],
    "run_window": {"start": 1766573700, "end": 1766574600},
    "siblings": {"intent_known": true, "siblings": []},
    "validators": {"quality": "quality"},
    "validator_models": {},
    "validator_selection": {},
    "usage": {
      "input_tokens": null,
      "output_tokens": null,
      "generation_seconds": null,
      "calls": 0
    }
  }
}
```
