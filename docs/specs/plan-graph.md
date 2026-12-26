# Plan graph event

## Purpose

The cloud sees plan names and statuses through the plan history and task
events. It lacks wave dependencies, ticket titles, owned files, attempts,
validator models and the intent id, so it links plans to intents by guessing
from plan names. The `plan_graph` event carries a read-only snapshot of a
plan's graph so the cloud can render the plan and attach it to the plan row,
and can link a plan to its intent directly.

## Event name and interface version

The audit event type is `plan_graph`. It is introduced at cloud interface
version 10. The wire contract is defined in the
[cloud sync specification](cloud-sync.md), and the decision is recorded in
[ADR 073](../decisions/073-plan-graph-event-carries-the-intent-id.md).

## Shape

The event's `data` object has these top-level keys:

| key | type | meaning |
|---|---|---|
| `graph_version` | integer | Graph shape version, currently `1`. |
| `plan_name` | string | The plan's name. |
| `intent_ref` | string or null | The intent id, as a plain string. |
| `intent` | string | The authored intent, at most 2,000 characters. |
| `queue` | string or null | The queue that owns or ran the plan, when known. |
| `integration_branch` | string or null | The plan's integration branch, when known. |
| `truncated` | boolean | Present only when the size guard reduced the graph, with value `true`. |
| `waves` | list | The plan's waves, in plan order. |

Each wave has:

| key | type | meaning |
|---|---|---|
| `wave_id` | string | The plan wave identifier, such as `"1"`. |
| `depends_on` | list of strings | The `wave_id` values this wave waits for. |
| `tasks` | list | The wave's tasks. |

Each task has:

| key | type | meaning |
|---|---|---|
| `task_ref` | string | The task reference from the plan. |
| `title` | string or null | The task title, at most 200 characters. |
| `files` | list of strings | The owned files, repository-relative paths, at most 40 entries. |
| `status` | string | The planner status, verbatim. |
| `attempts` | list | The task's attempts, at most 10, oldest first and newest last. |
| `job_id` | string or null | The job that last ran the task, when known. |
| `merge_sha` | string or null | The task's merge commit, when merged. |
| `coder` | object or null | `{name, model}` for the coder that ran the task. |
| `validators` | list | The task's validator records. |

Each attempt has:

| key | type | meaning |
|---|---|---|
| `started_at` | string, number or null | When the attempt started. |
| `completed_at` | string, number or null | When the attempt completed. |
| `status` | string or null | The attempt's recorded status. |
| `halt_type` | string or null | The halt outcome when the attempt halted. |

A coder object has `name` and `model`, each a string or null.

Each validator record has:

| key | type | meaning |
|---|---|---|
| `id` | string | The validator identifier. |
| `category` | string or null | The validator's category. |
| `model` | string or null | The model that returned the verdict. |
| `decided_by` | string or null | The selector that chose the model, such as `jev`. |
| `probability` | number or null | The selector's probability for the chosen model. |
| `outcome` | string or null | The validator's verdict. |

## Field rules and limits

`graph_version` is `1` for this shape. `plan_name`, `wave_id`, `task_ref` and
validator `id` are strings. `intent_ref` is the only place the intent id rides
on the cloud wire; `plan_proposed`, `plan_run` and `intent_recorded` keep their
existing shapes.

`intent` is capped at 2,000 characters using the `… [truncated]` marker.
`title` is capped at 200 characters. `files` carries at most 40
repository-relative paths. `attempts` carries at most 10 entries, ordered
oldest first with the newest last.

`status` uses the planner's existing status values verbatim: `pending`,
`in_progress`, `completed`, `blocked`, `errored` or `unmerged`. `outcome` uses
the existing validator verdict vocabulary: `pass`, `warn` or `blocker`. Every
validator value except `id` may be null.

`truncated` is present only when its value is `true`; an absent `truncated`
key means the graph was not reduced.

## Delivery facts

A task's `merge_sha`, `coder` and validator `outcome` values come from the
audit log. Only the last 2 MiB of the active `.snodo/audit.log` is examined.
When that tail does not settle every fact, the reader also examines the last
2 MiB of each of the newest 3 rotated archives, newest first, filling only
facts the newer file did not settle. A `task_merged` event supplies
`merge_sha`, a `dispatch` event supplies `coder`, and `validate` events
supply validator outcomes; a `post_execute` outcome set beats any other set
across the files read. Older plans whose delivery events have rotated beyond
those archives report empty delivery facts: null `merge_sha`, null `coder`
and no validator outcomes.

## When it is emitted

The event is emitted on plan proposal, at run start and when a plan status
write changes the graph. It is emitted only when cloud sync is on, and is
deduplicated by content digest so an unchanged graph is not re-emitted. The
content digest ignores attempt timestamps.

## Receiver treatment

The receiver keeps the newest `plan_graph` event per project and plan name and
attaches the graph to the plan row. Keys may be added in later
`graph_version` values, so a receiver must tolerate absent keys and ignore
keys it does not recognize. A receiver must not require any optional key that
is absent.

Clients hold the event, with the rest of the chain, until the lease advertises
interface version 10 or later, so older receivers never see it. The cloud
advertises version 10 only after its ingest accepts `plan_graph`.

## Size guard

The encoded graph is capped at 200,000 bytes. When the graph exceeds the cap,
the builder first reduces each task's `files` list to 10 entries. If that is
enough, it sets `truncated` to `true`. If the graph is still over the cap, it
keeps only the newest 3 attempts per task and sets `truncated` to `true`. A
receiver treats a graph with `truncated: true` as incomplete.

## Example

The event's `data` object for a two-wave plan:

```json
{
  "graph_version": 1,
  "plan_name": "cloud-plan-graph",
  "intent_ref": "int_275e51",
  "intent": "Show every plan as a graph in the cloud app.",
  "queue": null,
  "integration_branch": "plan/cloud-plan-graph/integration",
  "waves": [
    {
      "wave_id": "1",
      "depends_on": [],
      "tasks": [
        {
          "task_ref": "1.1_builder-core",
          "title": "Build the plan graph data structure",
          "files": ["plan_graph.py"],
          "status": "completed",
          "attempts": [
            {
              "started_at": "2026-12-24T11:00:00+00:00",
              "completed_at": "2026-12-24T11:10:00+00:00",
              "status": "completed",
              "halt_type": null
            }
          ],
          "job_id": "j_0123abcd",
          "merge_sha": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
          "coder": {"name": "opencode", "model": "openai/gpt-5"},
          "validators": [
            {
              "id": "quality",
              "category": "quality",
              "model": "openai/gpt-5-mini",
              "decided_by": "jev",
              "probability": 0.82,
              "outcome": "pass"
            }
          ]
        }
      ]
    },
    {
      "wave_id": "2",
      "depends_on": ["1"],
      "tasks": []
    }
  ]
}
```
