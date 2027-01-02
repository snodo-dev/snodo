# Cloud sync — the emit contract

What snodo sends when cloud sync is enabled, in what shape, and what it
deliberately never sends. This is the authoritative description of the wire.

The contract is 0.x and tracks `main`. It changes when snodo changes, without
notice and without a deprecation window. Treat it as a disclosure of what
leaves the machine, not as a stable integration surface.

Compiled against the code, not against intent. When this file and
`infrastructure/cloud_sync.py` disagree, the code is right and this file is a
bug.

Sync is opt-in: nothing is transmitted unless `cloud.sync_enabled` is true and
a usable cloud API key or OAuth login is available. OAuth takes precedence when
both are present. A run with sync disabled makes no network call.

Mock-coder and benchmark runs are not delivered by default. An explicit
`snodo cloud sync --include-mock` invocation delivers mock sessions, including
audit events, liveness status, and spec bytes; benchmark runs are never
delivered, even with the flag. The exception applies only to that manual
invocation: automatic sync and liveness continue to skip mock sessions. Full
audit history remains local regardless. Mock provenance is read from recorded
coder usage; mixed real/mock task runs are treated as mock for the whole session.

## The wire

```
POST {lease_url}/m                  # mint a lease on the app host; no body
Authorization: Bearer <cloud OAuth access token or full cloud.api_key>
User-Agent: snodo/<version>
X-Snodo-Device: <hostname>

POST {api_url}/i/{jti}              # send audit batch on the API host
Authorization: Bearer <lease token>
User-Agent: snodo/<version>
X-Snodo-Device: <hostname>
```

With the defaults these are `https://app.snodo.dev/m` and
`https://api.snodo.dev/i/{jti}`. Mint returns `jti`, `token`, `expires_at`
(ISO 8601), and `cadence_s`; the client renews before `expires_at`. `jti` is
the lease identifier and is used in the ingest URL. A 401 from ingest causes
one re-mint and one retry. `cloud.lease_url` (or `cloud.lease_api_url`)
overrides the mint app host/base path; `cloud.api_url` sets the ingest host.
Service URL resolution uses a service-specific key first, then `cloud.base_url`, then its default where applicable. The ingest URL is `cloud.api_url`, then `cloud.base_url`, then the public default. Lease and liveness URLs derive from resolved ingest when their own keys are absent: the app host is derived by replacing the `api` hostname label with `app` (or retaining a single-host custom/local host). A deployment is custom when resolved ingest differs from the public default. Models, tunnel and OAuth metadata have no public default on custom deployments and need their own URL keys. Audit events are posted to `{ingest URL}/i/{lease id}` with the short-lived lease token as bearer; the API key is sent only to the lease mint endpoint.

For OAuth login, Snodo discovers the HTTPS authorization, token, registration,
and optional revocation endpoints from `cloud.oauth_metadata_url`. The default
`https://mcp-auth.snodo.dev/.well-known/oauth-authorization-server` applies only
to the default deployment; on a custom deployment without this setting, no
discovery happens and login stops with a message. Login
registers a public client, starts an authorization-code flow with PKCE S256,
and receives the authorization code through a one-shot localhost callback. The
code and verifier go only to the discovered token endpoint; refresh and
best-effort logout revocation send the refresh token only to the discovered
token or advertised revocation endpoint. The OAuth access token is presented
only to `{lease_url}/m` to exchange it for a lease; audit and liveness requests
use the lease token, not the OAuth token. The one other place the sign-in token
is presented is the read-only shared-config endpoint at `cloud.config_api_url`
(`GET <address>/<name>` or `GET <address>/default`) used by `snodo config pull`,
which sends the OAuth access token directly as a Bearer token without a lease. OAuth and cloud requests identify the
client with `User-Agent: snodo/<version>` and `X-Snodo-Device: <hostname>`.
Credentials and OAuth flow secrets are not printed, logged, or recorded in
audit events. OAuth adds no audit event or field.

The successful lease-mint response also advertises the highest accepted
`interface_version`. Missing or invalid values mean v5. Snodo sends event
types, event data, liveness sections and live spec references introduced in a
version only under a lease that advertises that version or later; the current
interface contract is v16. Until then, unchanged compatible events are sent;
the cursor stops before the first event or data that needs a later version and
its chain suffix is retried after a later mint. Data is never stripped from a
hash-chained event. snodo-cloud advertises a version only after its ingest and
liveness accept it.

### Interface v11 — the plan detail event

Under a lease advertising v11 or later, `plan_detail` carries a plan's full
detail snapshot so the cloud can show the same plan detail the dashboard
renders. The envelope has `detail_version` (integer, required), `plan_name`
(string, required), `intent_ref` (string or null, optional), `truncated`
(boolean, optional, present when true) and `detail` (object, required). The
detail content is built and redacted by the payload builder; this contract
transports and validates the envelope only. The event and its hash-chain
suffix are held unchanged under leases below v11 and retried after a later
mint. The cloud advertises v11 only after its ingest accepts `plan_detail`.
`intent_ref` rides on `plan_detail` as it does on `plan_graph`, extending the
"on this event only" wording of the earlier decision records to this second
event.

### Interface v10 — the plan graph event

Under a lease advertising v10 or later, `plan_graph` carries a plan's waves,
ticket titles, owned files, attempts, validators and intent reference so the
cloud can render the plan as a graph. The top-level keys are `graph_version`,
`plan_name`, `intent_ref`, `intent`, `queue`, `integration_branch`,
`truncated` (present when true) and `waves`; the full shape is in the
[plan graph specification](plan-graph.md), and the decision is recorded in
[ADR 073](../decisions/073-plan-graph-event-carries-the-intent-id.md). The event
and its hash-chain suffix are held unchanged under leases below v10 and retried
after a later mint. The cloud advertises v10 only after its ingest accepts
`plan_graph`, and on the receiving side the newest event per project and plan
name wins.

#### Emission

`plan_graph` is sent when a plan is proposed, when a plan run starts, and when
a plan status update or a task spec write changes the graph content digest. A
run start always appends an event, even when the content is unchanged; the
other call sites append only when the digest has changed. The digest leaves out
attempt `started_at` and `completed_at` timestamps. With cloud sync off,
nothing is built or sent. Errors while building or sending the graph never
interrupt planning or a run. The newest event per project and plan name wins on
the receiving side. The [plan graph specification](plan-graph.md) describes the
shape.

### Interface v9 — live task specs by content hash

Under a lease advertising v9 or later, liveness task entries may carry a
`spec_hash`, and the client uploads the exact task spec UTF-8 bytes to
`PUT /v1/live/specs/{sha256}` once per hash. Specs longer than 20,000
characters are omitted; failed uploads are best-effort and never block the
snapshot. The audit event contract is identical to v8, and the decision is
recorded in
[ADR 056](../decisions/056-full-task-spec-by-hash.md).

### Interface v8 — background job ids on task events

Under a lease advertising v8 or later, per-task audit events may carry the
optional `job_id` of the background job that ran the task. Foreground events
omit it. Plan-run job ids stay on `plan_run` and are never attributed to child
tasks. Older leases hold an event containing this field and its hash-chain
suffix unchanged; events recorded before the field existed remain valid.

### Interface v7 — usage on audit events

Under a lease advertising v7 or later, `task_complete`, `halt`, `validate` and
`recon_completed` may carry `data.usage`. This is v7-only hash-chained data:
v5/v6 leases stop the cursor before the first such event and retry that event
and its suffix unchanged when a v7 lease is available. Usage is projected from
locally persisted per-call records; estimated costs are never sent.

Each item requires `role` (`coder`, `validator` or `recon`), `model` (the
configured model asked for), and `outcome` (`succeeded`, `failed` or
`timed_out`). Optional fields: `task_ref`, `attempt`, `validator_id`, `phase`
(`pre` or `post`), `agent`, `coder`, `served_model`, `provider`, `calls`,
`input_tokens`, `output_tokens`, `cache_read_tokens`, `cache_write_tokens`,
`cost_usd`, `duration_ms`, and `error_class`. Irrelevant identity fields are
null/omitted (recon has null `task_ref`; validator and recon have null
`attempt`). Token and cost aggregates are null if any contributing call is
unknown. `cost_usd` is provider-reported only; estimates are null, never zero.
Local outcomes `success` and `error` normalize to `succeeded` and `failed`.

On `validate` events, `usage` carries one row per validator and requested model for that phase: `validator_id` identifies the validator, `phase` is `pre` or `post`, and `model` is the model that was asked for. A validator with a fallback model can therefore give two rows, one per requested model. A phase without model calls, such as one where every verdict was reused or a run without a job id, gives an empty list. The rows hold only usage identities and aggregates, never spec text, paths or message content.

Batched 1-50 events. Dispatched from bounded background threads during
`snodo run` teardown, after recon completion, from `snodo cloud sync`, from
every liveness push (the 60-second floor while work runs and the terminal
push), at plan end (`emit_plan_end` in
`snodo/cli/commands/plan_cloud_end.py`), and at queue end
(`_queue_run` in `snodo/cli/commands/queue_run_cmd.py`). Liveness
pushes, plan end and queue end start a coalesced pass through
`push_pending_events` in `infrastructure/cloud_sync.py`. That function sends
only events past each session's cursor and runs at most one pass per project
at a time. It prints nothing and starts no pass when sync is off or no usable
credential is available. A refused session, or one whose events are held for
a later interface version, is left for the next pass. Recon completion starts
this best-effort sync even when there is no session; the shared project cursor
tracks that same project audit chain. Session and project cursors share
delivered progress to prevent duplicate sends. The cursor advances only on a
2xx, so a failed batch re-sends rather than being lost. An interface version
is sent only after the cloud accepts it; until then the client continues
sending the version the lease advertises. New events are recorded locally
while waiting. Liveness is a second, separate wire, described below.
Audit logs are sent from sequence 0, including the first event with the
64-zero previous hash. Resetting cursors means nothing was sent yet, so event
0 is sent again too.

```json
{
  "session_id":   "sess_20260902_prod_363b8e",
  "project_path": "/absolute/path/to/project",
  "display_name": "nfc-card-v2",
  "events": [
    {
      "sequence":      15,
      "timestamp":     "2026-09-02T21:50:01.701669+00:00",
      "event_type":    "task_merged",
      "project_id":    "local:6bd1d012554546c4b9462bfaaa4183d8",
      "scope":         "local",
      "data":          {},
      "previous_hash": "9f2c...",
      "event_hash":    "sha256 over sequence|timestamp|event_type|project_id|data|previous_hash"
    }
  ]
}
```

Response handling: 2xx advances the cursor; 401 re-mints once; 429 respects
`Retry-After`; 5xx and network errors retry with exponential backoff up to five
times. A 404 is a route mismatch and remains retryable (it never marks a
session refused). Other 4xx, including batch-level 413/422, mark the session
refused and stop until `--force`; the URL, status, and server message are shown.
Admission errors also show the mint URL and response details. “Cloud admission
unreachable” is reserved for cases where no server response was received.

`project_id` is an input to `event_hash` and always has been. Transmitting it
therefore changes no hash and invalidates no chain — it was simply being
dropped by the transmit path until #202.

`display_name` is the project's directory basename. There is exactly one name
field on the envelope; an earlier draft of #202 also sent `project_name` with
the same value and it was removed. Consumers read `display_name`.

`scope` is transmitted alongside `project_id` on every event. It is derived
from the id itself (`scope_for_project_id`), so the two cannot disagree: a
`local:` id carries `"local"`, anything else carries `"remote"`. Its purpose is
to tell the consumer when *not* to reconcile — a `local` id is a leaf and must
never be merged with anything, however many clones report the same
`display_name`.

## Project identity

Identity has three states and one of them is deliberately a dead end.

| scope | id | meaning |
|---|---|---|
| `remote` | normalized git remote URL | The same project on every machine. Engineers working from one remote converge on one id. |
| `local` | `local:<uuid>` | A single checkout. **Intentionally unreconcilable** — nothing can establish that two local checkouts are the same project, across machines or across paths on one machine. |

Two `local:` projects sharing a display name are two projects. That is the
correct reading, not a duplicate to be merged.

Promotion is one-way: a project acquires a remote and its id becomes the remote
id. There is no demotion. Once established, project identity is stable: a cached
`remote` or `override` id is returned as-is. If a git remote is repointed or
changed, snodo warns on stderr that the identity is unchanged and that running
`snodo init` adopts the new remote if desired. It does not automatically change
the project id or split the audit history.
`get_project_id` re-resolves only cached `local:` identities; cached `remote`
and `override` identities are stable and returned without repeated subprocess
calls.

The decision governing all of this is documented in ADR 012 (`docs/decisions/012-project-identity-from-git-remote.md`).

## Liveness — what is running right now

HISTORY (the ingest path above) is append-only and outlives the machine.
LIVENESS is mutable and worthless once stale: "task 2.1 is in_progress" is
true for forty minutes and then false. So it travels a separate wire with
opposite mechanics (Fixes #291) — on the app host rather than the ingest host:
giving liveness the cursor's delivery guarantee would replay a stale status
after a failed push, which is worse than the gap it covered.

```
POST {liveness_url}/i/{jti}
Authorization: Bearer <lease token>
User-Agent: snodo/<version>
X-Snodo-Device: <hostname>
Content-Type: application/json
Body: full liveness snapshot including session_id
```

With defaults the client sends `POST https://app.snodo.dev/i/{jti}` with the
same lease minted at `POST https://app.snodo.dev/m`; audit ingest sends to
`https://api.snodo.dev/i/{jti}`. `cloud.api_url` or `cloud.base_url` configures ingest and derives the app host; `cloud.liveness_url` overrides the liveness base independently.
The client renews near expiry and re-mints once on a 401. Its push cadence
follows the lease's `cadence_s` when available.

The machine pushes; nothing reaches inward. The tunnel remains a convenience,
not a requirement.

**Change-driven, with a floor while running.** A push starts when something
actually changes: a plan/task status write (planner `update_status`), a recon
start or end (`recon_started`, `recon_completed`), or an engine transition
observed through the audit log of a running process (`dispatch`, `transition`,
`halt`, `task_complete`, `task_merged`, `token_consumed`,
`post_validation_route`, `verification_executed`, `unverified_merge_blocked`,
`execution_failed`, `session_started`, `session_task_changed`). Both recon
events bypass the interval throttle: a recon is often shorter than the push
interval, so neither its start nor its completion is lost to it. The task's
final word is on the wire regardless of when its `state.json` was last
rewritten: every snapshot carries what the last event was, and a terminal
event (`halt`, `task_complete`, …) forces the push past the throttle. But a
run that is quiet is still a run: while a session has work running — a begun
plan, a task or job record, or a running recon — at least one push per
interval is sent even when nothing changed, so silence on the far side means
the machine stopped rather than that the session had nothing new to say
(Fixes #323). The floor is not a heartbeat — a repeat carries the same true
snapshot and no state is fabricated — and a session with nothing running
still sends nothing: if no plan has begun and there is no task, job or running
recon record, the snapshot is not built. A snapshot with only a running recon
is sent under a lease advertising interface 6 or later, with `recons` filled
and `plans`, `tasks` and `jobs` empty; under an older lease, or one advertising
no interface version, it is not posted and no push error is recorded, and
when other work is running such a lease receives the snapshot without
`recons`. When a project has no active session, a recon event still pushes
under the project-level id `project:<project_id>` that audit sync uses:
`session_id` holds that id, a session is never created for a recon, and the
snapshot carries the project's own `project_id` and `scope`. Once
every task and job has settled and no recon is running, the terminal push is
the run's last word and the floor stops. When the last recon ends and nothing
else runs, no closing snapshot is sent: `recon_completed` is the record of its
end.

**Two clocks, deliberately distinct** (Fixes #324). A plan/task status write
changes what is running *and* fires a push, but it appends no audit event — so
"the last audit event" is not "the last thing that happened", and a consumer
that conflates them renders a working machine as idle. The snapshot carries
both. `last_event` is the last recorded decision — event type and timestamp
from the audit tail, the governance log — and it does not move when a status
write happens without one. `last_activity_at` is when something last happened
in this session, across everything the snapshot reports: the newest of the
plan `status.json` and task/job `state.json` modification times and the last
audit event's own timestamp. Render "last activity" from `last_activity_at`;
read `last_event` for what was last decided. No audit event is appended to
move either clock, and neither is a heartbeat: with nothing changing, both
stand still.

**At most one push per interval per session, and at least one while
running**, so a burst of transitions coalesces into one write and a quiet
session is still heard from. The interval is 60 seconds by default and
configurable with `cloud.liveness_interval_seconds`; lowering it trades
bandwidth for freshness. Fast reports sent while Now is open are the one
exception, described under
[Interface v15](#interface-v15-fast-reports-while-now-is-open). The snapshot
is built at send time inside the worker, so the coalesced write carries the
later state. A transition that
ends a run's claim to be live — a terminal audit event or a plan-task status
of `completed`/`blocked`/`errored`/`unmerged` — bypasses the throttle:
dropping the sole record of "this stopped" would strand a false "running"
until some later event displaced it.

**A full snapshot, never a delta, and it carries the plan's shape.** A lost
push is harmless; the next supersedes it entirely. A failed push is dropped —
no queue or cursor. `cloud_sync.json` records the last push attempt, last
liveness error and failure count independently of the audit cursor; the first
failure per run warns with URL, status and server message. Shape, not flat
lists (Fixes #303): plans arrive as plan → waves →
tasks → the jobs beneath them, the structure `snodo plan status` renders. A
branch that has completed — a wave whose every task has settled, a plan whose
every wave has — is carried as a count plus the summary needed to render
"wave 1: 3/3 done" (`total` and a per-status `status_counts`), not as a full
list of its members. A collapsed wave also carries `wave_ids`, the distinct
durable registry identifiers already carried by its tasks, when any exist. The
running frontier keeps its detail, because that is the part a viewer is
watching: unsettled waves enumerate their started tasks, and each enumerated
task carries its own `wave_id` when classified. Each task node also carries the
*live* jobs beneath it. Terminal jobs inside an
incomplete plan stay in the picture as the plan's `job_status_counts`. Task or
job records that no plan claims ride the top level: live ones enumerated in
full, settled ones tallied in `task_status_counts` / `job_status_counts`.
Nothing still running is ever reduced to a count or hidden by the collapsing;
a live record whose plan node settled is enumerated. What is sent grows with
the plan's shape and what is in flight, never with elapsed time — a session
kept open for weeks re-ships its settled history as digits, not as lists.

**The key is the session.** A session is already project-scoped, persisted,
and survives a restart (a resumed run rejoins it), so it accumulates no rows
the way an instance id would. The project rides along so the far side can join
on it; machine identity adds nothing a session does not already imply. No user
identifier is sent — the credential identifies the person, and attribution is
taken from it on the far side so a sender cannot claim to be someone else.

```json
{
  "session_id":     "sess_20260902_prod_363b8e",
  "project_id":     "local:6bd1d012554546c4b9462bfaaa4183d8",
  "scope":          "local",
  "display_name":   "nfc-card-v2",
  "run_started_at": "2026-09-02T21:10:04+00:00",
  "plans": [
    {
      "name": "wave8",
      "total": 6,
      "status_counts": {"completed": 4, "in_progress": 1, "pending": 1},
      "job_status_counts": {"completed": 8},
      "waves": [
        {"id": 1, "total": 3, "status_counts": {"completed": 3},
         "wave_ids": ["w_0009"]},
        {
          "id": 2, "total": 3,
          "status_counts": {"completed": 1, "in_progress": 1, "pending": 1},
          "tasks": [
            {"id": "2.1", "status": "completed", "wave_id": "w_0009"},
            {
              "id": "2.2", "status": "in_progress",
              "started_at": "2026-09-02T21:10:05+00:00",
              "jobs": [
                {"id": "j_20260902_211005_a1b2", "status": "running",
                 "started_at": "2026-09-02T21:10:06+00:00"}
              ]
            }
          ]
        }
      ]
    }
  ],
  "tasks": [
    {"id": "implement-oob", "status": "running", "started_at": "2026-09-02T21:10:05+00:00"}
  ],
  "jobs": [
    {"id": "j_20260902_211100_c3d4", "status": "running", "started_at": "2026-09-02T21:11:00+00:00", "task_ref": "implement-oob"}
  ],
  "calls": [
    {"id": "call_7f3a", "role": "coder", "model": "openai/gpt-5",
     "task_ref": "2.2", "started_at": "2026-09-02T21:49:58+00:00"},
    {"id": "call_9b1c", "role": "validator:quality", "model": "openai/gpt-5-mini",
     "task_ref": "2.2", "started_at": "2026-09-02T21:50:04+00:00"}
  ],
  "task_status_counts": {"completed": 12, "failed": 1},
  "job_status_counts": {"completed": 40, "failed": 2},
  "last_event":  {"event_type": "dispatch", "timestamp": "2026-09-02T21:50:01.7+00:00"},
  "last_activity_at": "2026-09-02T21:50:02.5+00:00",
  "snapshot_at": "2026-09-02T21:50:02.9+00:00"
}
```

The plan ordinal (`waves[].id`, such as `1` or `2`) and the registry identifier
(`wave_id` / `wave_ids`, such as `w_0009`) are different groupings. The ordinal
means execution order and membership in this plan; the registry identifier is
assigned independently per task by classification and may be shared by tasks
in different plan waves. One plan wave can therefore carry several registry
identifiers, or none. Consumers must join history to liveness through the
task-level `wave_id`, or a settled wave's `wave_ids`, not by treating the plan
ordinal as a durable wave identifier.

Statuses are the ones the machine already records — planner statuses, task
and job `state.json` statuses — passed through verbatim; this path adds no
status, halt type or state value. Counts (`total`, `status_counts`,
`job_status_counts`, `task_status_counts`) tally those existing statuses;
they introduce no vocabulary. Only *when* and *how* they travel is changing.
A job is linked to its plan task by the task identity the engine already
records for the job; the link's own payload fields (the spec, the
description) stay on the disk. `started_at` values (epoch on disk) are
normalised to ISO. `run_started_at` is the session file's `created_at`.
`display_name` is the project directory basename. `last_activity_at` is ISO
too — the newest of the record-file modification times and the `last_event`
timestamp — so a status write that appends no audit event still moves it.

What the liveness wire never carries is what the ingest path never carries:
payloads, prompts, messages, diffs, file contents, log text, absolute paths,
`usage` records, halt payloads — and, unlike the ingest envelope, no
`project_path`. The `calls` entries carry only call identity, role, model,
task reference and start time, never prompts, messages, log text or paths.
Opt-in is the same single gate: `cloud.sync_enabled` off or no usable API
key/OAuth credential means a run makes no network call on this path either.
Log streaming is out of scope.

Every long-lived process reports liveness: `snodo run`, the MCP server and
`snodo queue run`. Recon entries are included in the full snapshot while their
process is running (id, question excerpt, agent count and start time); a recon
whose process is gone is treated as stale and omitted. At interface 14 and
later each recon item also carries per-agent progress in `agents` (see below).
These entries describe currently running work, not recon history.

### Interface v12 — liveness join keys

Under a lease advertising v12 or later, the liveness snapshot carries the keys
needed to place a live plan, task, job and model call on the cloud's plan
detail view. All new keys are optional, so a body without them remains valid.

- `plan_name` on every plan node is the plan folder name, the same string as
  `plan_name` in `plan_detail`.
- `task_ref` on every plan task node equals its `id`. On every job row it is
  the `plan_detail` task id with retry and recovery suffixes (`_fresh_<job
  id>`, `_fix_<n>`) stripped, so a retried ticket nests under its original
  task node and a recovery task points at its original ticket. A top-level
  task row carries `task_ref` equal to its normalized id, and the existing
  `task_ref` value on a top-level job row is normalized the same way. Task
  ids declared by a plan's status or plan file are kept unchanged.
- The top-level `calls` list holds in-flight model calls
  `{id, role, model, task_ref, started_at}`. `role` is `coder`, `classifier` or
  `validator:<id>`; `started_at` is ISO UTC. `model` is empty when the call
  runs a command without a model, such as a quality test command; such an
  entry belongs to no model and does not count as an in-flight call of any
  model. Only calls that are running are listed, newest first, at most 50
  entries, and all five keys are required on each entry. At interface 12 and
  later the key is present on every snapshot, as an empty list when nothing is
  in flight, so the cloud can clear stale entries. Calls are read only from the
  in-flight store of running jobs and never carry prompts, messages, log text
  or paths.

The join identity is the snapshot's `project_id` together with `plan_name` and
`task_ref`. No project name or basename key is added, and a name is never used
to reconcile projects ([ADR 012](../decisions/012-project-identity-from-git-remote.md)).
A lease below 12 gains no new key: the body omits `plan_name`, the new
`task_ref` keys on task nodes, nested jobs and top-level task rows, and
`calls`; the stripping is done per lease when the body is built. The one
value that can differ is the pre-existing top-level job `task_ref`: a
fresh-start job's retry suffix is now normalized to its plan task id. This
refines ADR 075's "same snapshot as before" for that one value; the
interface adds no state, status value, severity or halt type, and the audit
event types and ingest batch stay at interface 11. The liveness wire never
carries prompts, log text, absolute paths or secrets. The decision is
recorded in
[ADR 075](../decisions/075-liveness-join-keys-at-interface-12.md).

### Interface v13 — plan detail recons

Under a lease advertising v13 or later, the plan detail event's `detail`
object may carry an optional `recons` list, sent only under a lease that
advertises 13 or later; older leases omit it. Each item has `recon_id`,
`created_at`, `completed_at` (null while running), `status`, `agent_count`,
`succeeded_agents`, `failed_agents` and `inferred` (always true, because the
recon is linked to the plan by time window). Items never carry the query,
paths, agent names or results; at most 20 items are included. The detail
content is built and redacted by the payload builder; this contract transports
the list only. The ingest batch stays at interface 11 and the liveness shape
at interface 12.

### Interface v14 — recon progress and answers

Under a lease advertising v14 or later, each item of `recons` in the live
snapshot carries `agents`, one entry per agent: `lane` (integer), `model`,
`turns` (tool turns so far), `last_event` (a kind already recorded in the
recon's event log: `start`, `tool_turn`, `failover`, `finish`, `failure`),
`last_tool` (the tool's name only), `last_activity_at`, and `answer_hash` once
that agent has answered.

Each agent's full answer is uploaded once by content hash to
`PUT /v1/live/answers/{sha256}`, with the same credentials and rules as task
specs under interface v9 ([ADR 056](../decisions/056-full-task-spec-by-hash.md)).
The hash is the SHA-256 digest of the uploaded answer. An answer is at most
64,000 characters, including the truncation marker. The hash may arrive before
the body.

Under the same lease, `recon_completed` carries `answers`, one entry per agent
with `lane`, `model` and `answer_hash`, which is null when the agent failed.
`summary` stays as it is.

None of this is written or sent under a lease below v14. Nothing is held back
under an older lease; such a recon keeps its summary only and its
`recon_completed` event is sent as before. The snapshot still omits tool
arguments, file paths and error texts of a running recon; `last_tool` carries
the tool's name only. A full answer can quote code. `cloud.sync_enabled`
remains the single switch, and the full question is not sent again because
`recon_started` already carries it. The ingest batch stays at interface 11.
This adds no state, status value, severity, halt type or audit event type. The
decision is recorded in
[ADR 079](../decisions/079-recon-progress-and-answers-at-interface-14.md).

### Interface v15 — fast reports while Now is open

Under a lease advertising v15 or later, the ordinary liveness snapshot stays as
it is, and the cloud's answer to it is JSON that may carry `now` (true while
somebody has Now open for this session) and `every_seconds`. The answer to a
fast report carries the same `now` flag. When an answer has `now: true`, snodo
also sends a fast report to the same address as the snapshot and with the same
lease token. A body with `"report": "now"` at the top level is a fast report; a
body without `report` is an ordinary snapshot.

A fast report body holds `report`, `session_id`, `snapshot_at`, `calls` and
`recons`. A call has `id`, `role`, `model`, `task_ref` and `started_at`, at most
50 calls. A recon has `id`, `started_at` and `agents`, with `lane` and `model`
for each agent that has not answered yet. Empty lists are sent too: they say
that nothing runs. The question of a recon, tool names, paths, prompts and
error texts are not in it. The cloud refuses a body over 16 KB.

Fast reports are sent every 10 seconds by default. `every_seconds` in an answer
changes the interval, between 10 and 60 seconds; a value outside that range is
taken as the nearest of the two. The setting
`cloud.liveness_interval_seconds` holds for ordinary snapshots only.

The answers to both kinds of report carry the flag and are counted together.
After three answers in a row without `now: true`, the fast reports stop. A fast
report that fails counts as an answer without the flag. The next answer to a
snapshot with `now: true` starts them again. A 429 answer to a fast report skips
that one report and is not counted. A 400 or 404 answer stops the fast reports
for this session until the process ends, without a message to the person. No
answer to a fast report changes the ordinary snapshots or refuses the session.
For one session, one process at a time sends fast reports. They end when nothing
runs any more. There is no client-side longest time for fast reports; that is
the cloud's matter, and it stops sending the flag.

`cloud.sync_enabled` stays the single switch. Under a lease of interface 14 or
lower, nothing of this happens. The ingest batch stays at interface 11, and this
adds no state, status value, severity, halt type or audit event type. The
decision is recorded in
[ADR 081](../decisions/081-fast-reports-while-now-is-open.md).

An example answer to a snapshot:

```json
{
  "now": true,
  "every_seconds": 10
}
```

An example fast report body:

```json
{
  "report": "now",
  "session_id": "sess_20261229_example_1a2b",
  "snapshot_at": "2026-12-29T10:15:30+00:00",
  "calls": [
    {
      "id": "call_7f3a",
      "role": "coder",
      "model": "openai/gpt-5",
      "task_ref": "2.2",
      "started_at": "2026-12-29T10:15:02+00:00"
    }
  ],
  "recons": [
    {
      "id": "recon_4c2d",
      "started_at": "2026-12-29T10:14:50+00:00",
      "agents": [
        {"lane": 0, "model": "openai/gpt-5-mini"}
      ]
    }
  ]
}
```

### Interface v16 — running reviews beside recons

Under a lease advertising v16 or later, a running review is reported in the
`recons` list of the live snapshot. An entry for a review has `id` (starting
with `review_`), `kind` (`"review"`), `started_at`, `agent_count`, `base` and
`head` as short commit ids or `pull_request` as a number, `origin` (`"local"`
or `"ci"`), and `agents`, one entry per agent with `lane`, `model`, `turns`,
`last_event`, `last_tool` and `last_activity_at`. In the fast report under
the same lease, a review entry has `id`, `kind`, `started_at` and `agents`
with `lane` and `model`. An entry of a recon has no `kind`.

The two recon events may carry the fields of a review. Under the same lease,
`recon_started` may carry `kind`, `base`, `head`, `pull_request` and `origin`,
and `recon_completed` may carry `kind` and `finding_count`. For a review,
`query` and `summary` are empty strings, `paths` is an empty list, and there is
no `answers`. A recon has none of these new fields, and its events are the same
as today.

A review is sent only with `cloud.sync_enabled`, in a repository that is a
snodo project, and under a lease that advertises interface 16 or later. A
review that was stopped ends as failed. What is never sent is the diff, file
names, the title of a pull request, findings and error texts. The text of the
change stays out of both the audit log and the cloud; ADR 082 is amended only
in that the review's metadata and progress may now be sent.

Under a lease below 16, nothing of a review is sent and nothing is held back
for later. Receivers of interface v5 and later get what they get today. The
ingest batch stays at interface 11. This adds no state, status value, severity,
halt type or audit event type. The decision is recorded in
[ADR 084](../decisions/084-a-running-review-is-reported-like-a-recon.md).

## What is in `data`

Everything the event carries, verbatim. That is the whole audit payload, so it
includes task specs, validator justifications quoting file contents, shell
commands, absolute working directories and captured test output. "Opaque" is
not an adequate description of a field that leaves the machine; the table below
is.

Every audit event type emitted by snodo is declared and transmitted; the
event tag is part of the hash chain and no event is skipped client-side. The
ingest service must accept an interface version before a lease advertises
it and the client sends that version's contract; until acceptance, the client
holds the newer events and data and sends the version the lease advertises.
Data for
some tags is intentionally an opaque JSON object (`additionalProperties` is
allowed): the event type is pinned on the wire even when its data shape is not.
This expands what the cloud receives, but creates no engine state, severity,
halt type or status value. The existing never-transmitted rules below still
apply.

The v6 additions include `recon_started` (the full recon question and run
metadata) and `recon_completed` (the existing final status, agent outcome
counts, duration and answer summary capped at about 2,000 characters with a
truncation marker). Thus, when `cloud.sync_enabled` is on, recon questions and
answer summaries now leave the machine in audit events. `task_merged` also
includes the pre-merge base SHA, full commit count, up to 50 commit SHAs and
subjects (with a truncation marker when capped), changed-file count, insertions
and deletions. Measurement is best-effort; diffs, file contents and commits
outside snodo's merge range are not sent. The plan-owned task events
`task_classified`, `dispatch`, `task_complete`, `task_merged` and `halt` carry
`plan_name` and the plan's `plan_wave` when applicable. A plan delivery's
`task_merged` event carries `plan_name` equal to the plan's name and no
`plan_wave`; a `task_ref` equal to `plan_name` with no `plan_wave` marks the
event as a delivery of the plan rather than a task merge. `task_unmerged`
carries the pinned `task_ref`, `branch`, `reason` and `session_id`, plus
`plan_name` and
`plan_wave` when the task ran in a plan. `plan_proposed` and `plan_run` carry the
authored `intent` (capped at 2,000 characters with the same `… [truncated]`
marker) and the pinned hierarchy `{plan_name, waves: [{wave_id, task_refs}]}`;
each run reports the intent present in `plan.yml` for that run, even if edited
since proposal. Plan runs also identify their trigger and, for queue-triggered
runs, the queue. Each `plan_run` also carries `job_id` (the background job
running it, for any trigger, or null for a foreground run) and the protocol
`mode` at run start. MCP-dispatched task plans also emit `plan_run` history.

`disagreement_escalated` is pinned on v6 with `task_ref`, `phase` and `policy`,
plus `plan_name` and `plan_wave` when the task ran in a plan. It carries no
validator output: the cloud can identify which planned task is waiting for
`snodo authorize` without receiving verdict justifications or full results.
The event and plan fields remain behind the v6 lease gate; a v5 sender holds
the event and its chain suffix unchanged.

At interface 14, `recon_completed` also carries `answers`, one entry per agent
with `lane`, `model` and `answer_hash` (null when the agent failed). Each full
answer is at most 64,000 characters, including the truncation marker, and is
uploaded once by content hash to `PUT /v1/live/answers/{sha256}`. The full
question is not sent again because `recon_started` already carries it. An
older lease receives the event with its summary only and no part of this data
is held back.

At interface 16, a review's `recon_started` and `recon_completed` carry the
review fields described under "Interface v16 — running reviews beside
recons": `kind` is `"review"`, `recon_started` carries `base`, `head` or
`pull_request`, and `origin`; `recon_completed` carries `finding_count`. A
review has an empty `query`, an empty `summary`, an empty `paths` list and no
`answers`. A recon event has none of those fields and stays exactly as before.

These two v6 event definitions are intentionally explicit: `task_unmerged` has
the six declared keys above, and `disagreement_escalated` has the five declared
keys above. Their data models allow extra fields for forward-compatible
ingestion, but those extra fields are not part of the pinned Snodo contract.

| event_type | data keys |
|---|---|
| `project_announced` | project_id, scope, display_name |
| `readiness_checked` | project_id, scope, display_name, protocol_id, score, total_checks, passed_checks, repository_findings_count, workstation_findings_count, findings |
| `recon_started` | recon_id, query, paths, agent_count, agent_models, session_id, created_at; for a review at interface 16: kind, base, head, pull_request, origin |
| `recon_completed` | recon_id, existing final status, succeeded_agents, failed_agents, duration, completed_at, answer summary (about 2,000 characters maximum), answers (interface 14: lane, model, answer_hash, null on failure), usage; for a review at interface 16: kind, finding_count |
| `dispatch` | task_ref, mode, token_id, artifacts_count, plan_name, plan_wave (when applicable), job_id |
| `work_already_present` | task_ref, base_ref, artifacts_count, files, job_id |
| `governance_check` | task_ref, mode, constraints_checked, job_id |
| `validate` | phase, task_ref, validators_invoked, results, outcome, policy_decision, usage, job_id |
| `task_classified` | task_ref, flow_type, wave_id, task_summary, plan_name, plan_wave (when applicable), job_id |
| `wave_created` | wave_id, feature_description |
| `task_complete` | task_ref, artifacts, session_id, commit, change_size, usage, job_id |
| `task_merged` | task_ref, branch, merge_sha, spec, session_id, base_sha, commit_count, commits (up to 50), files_changed, insertions, deletions, plan_name, plan_wave (when applicable), job_id |
| `task_unmerged` | task_ref, branch, reason, session_id, plan_name, plan_wave (when applicable), job_id |
| `halt` | task_ref, reason, blocker_validators, halt_type, raw_halt_type, usage, job_id |
| `disagreement_escalated` | task_ref, phase, policy, plan_name, plan_wave (when applicable), job_id |
| `transition` | from_mode, to_mode, task_ref, job_id |
| `token_consumed` | task_ref, session_id, job_id |
| `post_validation_route` | decision, task_ref, job_id |
| `post_validate_bypassed` | mode, reason, task_ref, job_id |
| `session_started` | session_id, mode, project_root |
| `session_task_changed` | old_task, new_task |
| `session_decision_updated` | key, value, removed (optional) |
| `recovery_resolved` | depth, attempts_used |
| `recovery_internal_error` | depth, error |
| `execution_failed` | error, task_ref, job_id |
| `verification_executed` | command, commit, returncode, outcome, validator_id, working_directory, output_tail |
| `coder_test_run` | command_type, exit_code, test_path, turn_index, job_id |
| `test_modified` | mutations, task_id, job_id |
| `unverified_merge_blocked` | task_ref, branch, target_commit, reason, session_id, job_id |
| `adjudication_carry_forward` | opaque object |
| `coder_respawned` | opaque object |
| `coder_timed_out` | opaque object |
| `coder_turn_budget_exhausted` | opaque object |
| `coder_unavailable` | opaque object |
| `decision_record_task_mismatch` | opaque object |
| `disagreement_resolved` | opaque object |
| `dispatch_refused_coder_unavailable` | opaque object |
| `dispatch_request` | opaque object |
| `environment_prep_failed` | opaque object |
| `head_not_moved` | opaque object |
| `human_review_recorded` | opaque object |
| `job_state_corrupt` | opaque object |
| `merge_conflict_escalated` | opaque object |
| `merge_failed_escalated` | opaque object |
| `mode_change` | opaque object |
| `no_file_operations` | opaque object |
| `plan_proposed` | plan_name, intent (up to 2,000 characters), waves (wave_id, task_refs) |
| `plan_run` | plan_name, intent (up to 2,000 characters), waves (wave_id, task_refs), trigger, queue (for queue trigger), job_id (nullable), mode |
| `plan_graph` | graph_version, plan_name, intent_ref, intent, queue, integration_branch, truncated (when true), waves |
| `plan_detail` | detail_version, plan_name, intent_ref, truncated (when true), detail |
| `protected_path_blocked` | opaque object |
| `protected_paths_unchecked` | opaque object |
| `recovery_exhausted` | opaque object |
| `recovery_stalled` | opaque object |
| `session_audited_but_missing` | opaque object |
| `session_corrupt` | opaque object |
| `session_deleted` | opaque object |
| `session_memory_updated` | opaque object |
| `session_pointer_audited_but_missing` | opaque object |
| `session_resumed` | opaque object |
| `severity_cap_applied` | opaque object |
| `snodo_mutation_blocked` | opaque object |
| `spec_authored` | opaque object |
| `spec_authored_failed` | opaque object |
| `spec_premise_stale` | opaque object |
| `subtask_spawned` | opaque object |
| `task_add_rejected` | opaque object |
| `task_added` | opaque object |
| `task_replaced` | opaque object |
| `task_status_corrected` | opaque object |
| `token_store_unavailable` | opaque object |
| `tool_call` | opaque object |
| `validator_contradiction_detected` | opaque object |
| `validator_results` | opaque object |
| `wf3_runtime_violation` | opaque object |
| `worktree_isolation_failed` | opaque object |

`job_id` is an optional v8 field on the listed task-level events. It is omitted
for foreground tasks and when the only `SNODO_JOB_ID` names an enclosing
plan-run job; legacy event shapes without it remain valid.

The schema gate scans literal calls to `append_event()` and `_audit()` under
`packages/` and `snodo/`; a newly emitted literal event type must be added to
the contract before the gate passes. All `data` values remain JSON objects, and
the ingest service must be updated to accept these additional event tags.

`session_id` is injected into every engine event by `_audit()`, so it is
present on events whose call site does not name it.

`task_complete.commit` is the commit the completed task produced, or `null`.
An explicit null is the honest answer for a task that completed without
committing — a documentation task, an investigation, a no-op outcome — and is
deliberately distinguishable from an older event recorded before the field
existed, which carries no key at all.

`task_complete.change_size` records how much the task changed and the
repository-relative paths it covered, without recording what was in them:
line totals and per-shape file counts of the task branch against
its own branch point — the merge-base of the resolved base branch and the
branch, never the base branch's current tip, so a long-running task is
never credited with work others merged while it ran. The diff itself is
never recorded; only counts leave the machine. A `null` `change_size` is
the honest absence of a measurement (no repository, no task branch, an
unresolvable base), never a fabricated zero. Inside the record:
`lines_added`/`lines_deleted` count only lines that exist to be counted; a
binary file carries no line count and appears in `files_binary`, so a
zero-line binary change is distinguishable from a zero-line text change;
renames appear in `files_renamed` (line totals still reflect any content
edit they carry); a mode-only change moves no line and appears in
`files_mode_only`; a deletion's removed text lines land in
`lines_deleted`. Past `CHANGE_SIZE_MAX_FILES` changed files the line
totals are not computed at all — `lines_added`/`lines_deleted` are `null`
and `capped` is true — because a plan run must never stall on a statistic
nobody is waiting for; `files_changed` stays real. `paths` contains every
changed path when the comparison is measured. When `capped` is true, it
contains only the bounded prefix and is therefore incomplete; `files_changed`
remains the real total. The interface version moved to 4 for this field.

`readiness_checked.findings` carries repository method scaffolding findings
with relative paths only and never workstation detail (such as local binaries on
`PATH` or environment variables). Workstation prerequisites are recorded in
`workstation_findings_count` only, ensuring that audit logs from different
machines remain consistent for the same repository state.

`work_already_present` is emitted when a retry finds the task's work already
committed on its task branch — the coder wrote nothing this attempt, but the
branch is ahead of its base — and carries it into post-execute validation
instead of halting as `no_file_operations`. `base_ref` is the branch base the
post-execute judges diff against (`base_ref..HEAD`). `files` lists the produced
file paths and carries repository-relative paths only, never absolute paths or
contents.

`verification_executed.outcome` is `"pass"`, `"fail"`, `"error"`, or
`"no_tests"`. `"no_tests"` is the honest record of an ungated run: the shipped
no-op default test command ran and no tests were executed (no
`tooling.test_command` configured and no marker file detected). A consumer
counting ungated projects or distinguishing a real pass from a placeholder
must key on that outcome — an ungated run never carries `"pass"` (ADR 031).

When a quality run fails, it may rerun only the reported pytest failure node
ids in a detached worktree at the task's base commit. If those same tests fail
there, the failure is reported as pre-existing and remains a blocking,
fail-closed validator error; it is not sent through task recovery and is not
silently converted to a pass. If the baseline rerun passes, the original
failure remains blocking and is treated as a task failure for routing. This is
also the flaky-test rule: a passing rerun never clears a failure unless the
failure is reproduced at the base commit.

`project_announced` is emitted on session creation (`SessionManager.create_session`)
and on session resume (`_resolve_session` in `run_cmd` when adopting an existing
session or explicitly resuming; Fixes #214, #219), where the project identity is
already resolved. It carries the resolved `project_id`, its `scope`, and the
`display_name` (the project's directory basename) so a consumer reading only the
event stream can create the project row without inspecting the transport
envelope. It is deliberately re-emitted on every run — a consumer that joined late,
lost a batch, or rebuilt from an advanced cursor still sees a project that is being
worked on. The payload is identity, scope and display name only: no paths, no machine
details. `display_name` remains on the sync envelope for now; removing it is a
separate wire-trim.

`flow_type` and `wave_id` are emitted on `task_classified`. When they are
absent it is because the classifier failed, not because they are unplumbed —
the run prints "Classifier failed after N attempts, leaving task unwaved".
`wave_created` is emitted once when a wave is created, carrying `wave_id` and
`feature_description`.

`halt` distinguishes *why* a task stopped and *who* stopped it. `halt_type` is
the canonical five-outcome name (`escalate`, `blocker`, `validator_error`,
`internal_error`, `environment_error`; ADR 015); `raw_halt_type` is the specific
value the loop actually set
(e.g. `turn_budget_exhausted`, `recovery_stalled`), preserved next to the
canonical one so the coarse outcome never erases the precise cause.
`blocker_validators` names the judges that returned a blocking verdict. A judge
that could not reach a verdict is an operational error (``error=True``) and is
counted there like any other blocker; there is no separate no-verdict list.
The `halt` event carries a single outcome field
(`halt_type`); the legacy duplicate `final_decision`, which always equalled
`halt_type`, was retired from the event once consumers read `halt_type`
(the persisted job/session halt *payload* still carries it and is a different
shape, not this wire event).

## session_decision_updated

The event records that a session decision changed, with enough to identify the
changed record. The session checkpoint still keeps the full decision; the
audited `value` carries only what changed, and for `halt` and `task_failure` a
compact summary plus a digest of the full entry. No task spec or validator
justification text appears in those summaries.

Every key except `classification` writes one event when the stored value
changed. Writing the same value again writes no event, for any key. When
entries are removed from a decision whose value is a map, the event is still
written with the remaining added or changed entries as `value`, which may be
`{}`. It then also carries an optional `removed` field: the names of the
entries that left, sorted. Only the names are sent (task refs, or the word
`protocol`), never the removed content. When nothing was removed, `removed` is
absent and the event is exactly as before.

`removed` is an optional added field on `session_decision_updated`, an event
that interface v5 and later receivers already read. Older receivers ignore
fields they do not know, so no new interface version is needed.

The shape of `value` depends on `key`:

- `halt`: a map from task ref to a summary with `task_ref`, `status`,
  `halt_type`, `raw_halt_type`, `phase`, `reason`, `blocker_validators`,
  `abstained_validators`, `validators` and `sha256`. `reason` is one line of at
  most 200 characters. `blocker_validators` and `abstained_validators` list
  validator ids and `validators` lists `{validator_id, severity}`, all derived
  from the entry's `validator_results`; an abstention is a result whose
  `severity` is `null` and is not an error. Fields the entry does not have are
  left out.
- `task_failure`: a map from task ref to a summary with `task_ref`, `attempt`,
  `branch`, `phase`, `timestamp`, `validators` (from `failed_validators`, as
  `{validator_id, severity}`) and `sha256`. Fields the entry does not have are
  left out.
- `classification`: the checkpoint is updated and no event is written, because
  `task_classified` already carries the flow type, wave and summary.
- `operator_requests`: a map from request id (`req_...`) to a request from an
  orchestrator to the person. Each request has `id`, `text` (1 to 500
  characters), `asked_by` (1 to 120 characters), `asked_at` (ISO 8601
  timestamp), and optionally `command` (one line of at most 300 characters
  starting with `snodo `, read by sh, bash, zsh and PowerShell as one simple
  `snodo` command with quoted arguments allowed; shell operators, command
  substitution, shell variables, redirection, line breaks and unclosed quotes
  are refused, and a stored command that does not pass is left out when the
  request is given), `plan` and `task` (up to 120 letters, digits, dots,
  dashes or underscores). Control characters are refused in every string
  field. It is a further `key` of `session_decision_updated`, sent under
  `cloud.sync_enabled` like every other decision key: added or changed
  requests travel in `value`, and an ended request is named in `removed`
  without its content. The key adds no event type, state, status value,
  severity or halt type. Receivers that do not know the key ignore it,
  including those of interface v5, so no new interface version is needed.
  See [ADR 083](../decisions/083-an-orchestrator-asks-the-person.md).
- `pending_decisions` and every other key: audited as before, with the added
  or changed entries (or the scalar value) in `value`.

`sha256` is the SHA-256 hex digest of the full entry serialised as canonical
JSON (sorted keys, compact separators, UTF-8), so the checkpoint record can be
checked against the hash-chained log. Existing audit logs are never rewritten.

Measured over one small session before trimming:

| key | events | value bytes | disposition |
|---|---:|---:|---|
| `halt` | 20 | 460,509 | Summarised per changed task as above; no spec, justification, attempts or validation blocks. |
| `classification` | 20 | 17,149 | No event; checkpoint updated only. |
| `task_failure` | 12 | 14,150 | Summarised per changed task as above; no spec or superseded spec. |
| `pending_decisions` | 6 | 1,757 | Kept in full. Escalations awaiting `snodo authorize`, emitted nowhere else. |

## Planned changes

Coming off the wire:

- `verification_executed.output_tail` — 400 characters of unfiltered test
  output, the highest-risk field on the wire.
- Absolute paths carrying the operator's home directory: envelope
  `project_path`, `session_started.project_root`,
  `verification_executed.working_directory`. Now redundant beside `project_id`
  and `display_name`.
- Raw exception text in the `error` fields.

Coming onto the wire:

- Protocol identity: `protocol_id` and a content hash, never the file itself.
  A receiver can currently see which validators ran but not which the protocol
  declared.
- Cost and duration per task, aggregated. `.snodo/tasks/<id>/state.json` holds
  usage and, since #69, an attribution record for in-place coder runs.

## Never transmitted

Not omissions — stated non-goals. A change that would send any of these needs
to argue against this list.

- `config.yml` — live provider and cloud credentials in plaintext.
- `checkpoints.db` — serialized graph state including full prompts.
- `tokens.db` — the single-use token ledger; consumption is attested by
  `token_consumed` events instead.
- Job `stdout.log` and `stderr.log` — unbounded, unredacted toolchain output.
- File contents and diffs. snodo transmits what happened, never the code it
  happened to. The one exception is a recon agent's answer: it can quote code,
  because agents quote it, and leaves the machine under the content-hash
  contract of interface 14.
- For a review, the diff, file names, the title of a pull request, findings
  and error texts. A review reports only its metadata, progress and outcome
  count under interface 16.
- The RS256 signing key, which lives outside the project tree entirely.

## Where the code is

| Concern | Location |
|---|---|
| Cursor state | `infrastructure/cloud_sync.py` — `CloudSyncState`, `~/.snodo/cloud_sync.json` |
| Batching, retry, refusal | `infrastructure/cloud_sync.py` — `CloudSyncDispatcher` |
| Payload construction | `CloudSyncDispatcher._post_batch` |
| Liveness snapshot, throttle, push | `infrastructure/cloud_liveness.py` |
| Liveness triggering from engine events | `infrastructure/audit.py` — `register_event_listener` |
| Run-teardown hook | `cli/commands/run_cmd.py` |
| Connect / disconnect / status / sync | `cli/commands/cloud_cmd.py` |
| Config schema | `snodo/config.py` — `cloud.api_key`, `cloud.api_url`, `cloud.lease_url`, `cloud.sync_enabled`, `cloud.liveness_interval_seconds` |

## History

This file began as the implementation ticket for `snodo cloud connect` and
audit sync — config schema, cursor, dispatcher, retry policy, and the
acceptance criteria for each. That work shipped, and those behaviours are now
pinned by tests rather than by prose, so the ticket has been replaced by the
contract it produced. The retry and cursor semantics described above are
unchanged from the original specification.
