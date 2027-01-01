# Web dashboard

Start the web dashboard from a terminal:

```sh
snodo dashboard --web
```

In a terminal, the command offers to open the page when you press Enter.

In an ssh session, the dashboard instead prints a command such as
`ssh -N -L 44331:127.0.0.1:44331 <user>@<server>` and does not offer to open a
browser on the server. Run that command on your own computer, then open the
dashboard address there. The server address is the third field of
`SSH_CONNECTION`, or the computer's hostname when that field is missing. The
tunnel uses the same port on both ends so the dashboard's loopback Host check
still accepts the request.

To scan projects under a folder, pass it as a root:

```sh
snodo dashboard --web --root ~/Dev
```

The dashboard listens on `127.0.0.1`, so it is available on this machine. It
writes only `.snodo/protocol.yml` and backups beside it from the Protocol view,
and the user `config.yml` and a backup beside it from the Config view, after an
explicit save (or a protocol restore). The Now, Delivery, Stats, Gates, and
Plans views are read-only. Projects are found by scanning the
root folders for a `.snodo/` directory. The selected roots are remembered in
`web.yml` in your Snodo folder.
When you launch from inside a project, that project opens first and appears
at the top, followed by projects under the saved roots; it appears only
once. Outside a project, saved roots determine the list as before, while
`--projects` shows exactly the directories you name and is not saved.

To show a specific set of project directories instead of scanning roots, pass
them as a comma-separated list with `--projects`. Each directory must already
contain a `.snodo/` directory; `~` is expanded. This explicit selection takes
the place of `--root` and is not saved in `web.yml`:

```sh
snodo dashboard --web --projects ~/Dev/app-one,~/Dev/app-two
```

Without `--projects`, use `--root` to scan folders and remember those roots for
later launches. `--projects` also works with the terminal dashboard; it cannot
be combined with `--json`.

## Choosing a project

The web dashboard shows one project at a time, like the terminal dashboard, or
all projects together. When the dashboard finds more than one project, a
**Project** picker sits at the top of the page. Its first entry is **All
projects**, followed by the projects. The header beside it shows the chosen
project's name and Git remote; with **All projects** chosen, the header shows
**All projects** and no Git remote. Choosing a project updates the header and
reloads the current page for that project. Choosing **All projects** updates the
header and reloads the current page for every project. The choice is kept for
this tab and remembered in this browser; **All projects** is kept as `*`. In the
page address, `project=*` chooses all projects. With one project, there is no
picker and that project is shown.

A `project` value of `*` in the page address, or a kept choice of **All
projects** for this tab or in this browser, chooses all projects at its place in
this order. Otherwise the first project is chosen in this order:

1. the `project` value in the page address;
2. the choice kept for this tab;
3. the project marked current, which is the one whose folder contains the folder
   where the dashboard was started;
4. the last choice kept in this browser;
5. the first project in the list.

Without a choice for all projects, the first project is chosen in the order
above; **All projects** is never chosen by itself. A value that names no known
project is skipped. When two projects have the same folder name, the choice
names the project by its full path instead of its folder name, and the picker
shows the folder above to tell them apart.

A protocol and the graph of a plan each belong to one project. With **All
projects** chosen, the Protocol page asks you to choose a project, and opening a
plan graph chooses the plan's own project.

Config, Dispatch and Getting started do not depend on the selection.

## Restart after an update

When snodo is updated while the web dashboard is running, a line under the
header says **snodo was updated. Restart the dashboard to use the new version.**
The line sits in the page flow, so the page starts below it, and it is announced
once to screen readers. It shows while `restart_needed` is true or missing from
the `GET /api/identity` answer, and goes away after the dashboard is restarted
and the answer says `false`. The dashboard asks for the line again about once a
minute. The server checks for changes at most once every ten seconds.
If the dashboard cannot be reached, two failed checks make the line say
**This dashboard has stopped. Start it again with snodo dashboard --web.** until the dashboard answers again.

`GET /api/identity` includes `restart_needed`: true when a Python program file
under `snodo/web/` or a page file under `snodo/web/static/` changed or was
removed since the dashboard started, or when the installed version of snodo
changed; false otherwise, including when the files cannot be read.

## Getting started page

When the computer has no project yet, `snodo dashboard --web` opens the Getting started page at `#/start` by itself. With a project it opens on Now instead. You can reach the page later with the **Getting started** link at the end of the navigation, or by opening `#/start`.

The page shows the same six steps as `snodo start` and reads the same facts. You can stop in one and go on in the other. It can create a starter project or remember a folder, write the project's house rules and commit them after you answer the trust question yes, save the chosen model names in the user configuration, connect an agent after you say yes, and start the snodo cloud sign-in. It keeps the chosen project and a few other facts in `start.json` in your Snodo folder. It never accepts an API key; the key is typed in the terminal only.

The Getting started page does not depend on the selection. Like the rest of the
dashboard, the page answers only on this computer.

The dashboard has nine views:

- **Now** shows activity in the chosen project, or in every project when **All
  projects** is chosen, over the last 24 hours. Its page head shows how old the
  data is and provides a **Refetch** control. The counter cards summarize
  **Plans / Queues**, **Waves**, **Tasks** (with a per-status breakdown),
  **Recons**, **Reviews**, and **Commits** over that window. The **Recons** card
  shows running and completed recons over the 24-hour window; a run counts as
  running only while its process is alive, so a stale record left by a killed run
  is not counted as running. A running recon keeps the project from reading as
  idle.

  With **All projects** chosen, the Now page asks for each project on its own,
  starting with the current project and at most three projects at a time, and
  shows each project as soon as its answer arrives. Until every project is
  loaded, a line says how many are loaded, such as **4 of 12 projects**. Projects
  that are working come first, then the others by last activity. Each project is
  a row that can be opened, showing its name, liveness, plan, wave, task and
  commit counts, and last activity; a row you opened stays open after a refresh. The counter cards
  sum the loaded projects, with an **Active projects** tile. Requests, the
  attention strip, and **Not in main yet** entries name their project. A project
  whose answer fails has its own row saying it could not be loaded, and the
  other projects stay as they were. A project with activity in the last hour is
  asked for again every ten seconds; a project without activity in that hour is
  asked for again every minute. No project is asked for twice while its answer
  is still missing. **Refetch** asks for every project again. Each plan's **View
  graph** button and **Open plan** link use that plan's project. With one
  project chosen, the page behaves as before.

  The **Reviews** card sits next to **Recons** and shows running and completed
  reviews in the same form. A review is not counted as a recon. When the review
  records in the snodo home cannot be read, the card shows **unavailable** and the
  rest of the page stays as it was. A running review appears immediately below the project name, above its plans,
  in both the single-project and All projects views: the word **Review**, what is compared (the short base and head commits,
  or the pull request number), each model with its steps and whether it answered,
  the elapsed time, and a **CI** marker when it runs in CI. The line has no graph,
  because a review belongs to no plan. Like a running recon, a running review
  keeps the project from reading as idle.

  An attention strip appears only when a stopped task is **failed**, **blocked**,
  or **errored**. It shows the stop's label, how long ago it stopped, and the
  ticket: **Needs you** for an escalation, a merge conflict, a failed merge or an
  unverified merge block; **Stopped, being sorted out** for every other stop less
  than an hour old; and **Stopped, not picked up** from an hour on. When a
  stopped ticket has no job of its own, its stop time comes from its project
  records: the time in its record under `.snodo/tasks/`, otherwise that record's
  change time, otherwise the change time of its plan's `status.json`. It picks a
  **Needs you** ticket first, then one **Stopped, not picked up**, then the
  newest stop, and leaves out a ticket that is running again. Its **Show task**
  button opens that task in the detail panel. These labels are screen words only:
  the ticket's recorded status stays unchanged in its row, and every other status
  shown is carried by the project's own records; the dashboard adds none.

  Open requests from orchestrators appear above the stopped-ticket strip,
  labelled **Needs you**, with who asks, the request text, how long ago it was
  asked, and, when present, the suggested `snodo` command in fixed-width letters
  with a **Copy command** button. The text and command are shown as plain text
  and nothing on the page runs the command. The oldest request is shown first;
  when there are more, the page says how many others there are and offers
  **Show all requests**. The requests come from the chosen project's `GET
  /api/now?project=<project>` answer. If requests cannot be read, the rest of
  the page still renders as before.

  The **In flight** card shows the chosen project. Its header summarizes the
  project's liveness and its plan and task counts. Below it, plan rows have a
  segmented progress bar, one segment per task, followed by waves and compact
  one-line task rows. Each plan row has a **View graph** button that opens its
  live graph in a modal, which refreshes every five seconds. Tasks outside a
  plan appear in their own group. Completed waves are summarized as counts. The
  project is described as **working**, **reporting, not progressing**, or **no
  recent signal**; these are liveness summaries, not task or plan states. Where
  local files cannot support a figure, it is shown as unavailable.

  The task tree uses the full width until a task is selected. Select a task row
  to open its detail panel on the right; the tree narrows to make room. The
  panel header identifies the task and provides close and copy actions; the
  facts include status, plan, wave, job, and elapsed time. Close the panel with
  its close button or press **Escape** to return the tree to full width. The
  selected task stays open when the page refreshes.

  The panel shows the task's ticket spec rendered from Markdown. While the spec
  loads, a progress bar estimates the wait: its first expected duration is ten
  seconds, then it follows the average duration of the last ten loads, kept in
  the browser's local storage. If there is no spec for the task on this machine,
  the panel says so. The built-in Markdown renderer is intentionally small: bare
  lines made up of capital letters are section headings, line breaks are kept,
  and underscores inside identifiers are left alone. Unsupported Markdown
  syntax is displayed as plain text; the renderer creates DOM nodes only.

  The theme follows the system preference, with dark as the default; the
  **Theme** button overrides it. The shipped page uses local font stacks and
  loads no fonts or other files from external hosts. The visual reference,
  [`docs/design/now-redesign.html`](design/now-redesign.html), is kept in the
  repository and uses sample data. Its webfont links and illustrative styling
  are not shipped page behavior; use the local stacks and status vocabulary
  documented here rather than copying those details.

  The local page deliberately differs from the cloud Now page: it sees only
  this machine and the chosen project, and keeps a **Not in main yet** section
  for plans not yet merged into `main` and uncommitted files. The section is
  shown only when it has something to list. When nothing on the page needs a
  person — no request, no stopped ticket labelled **Needs you**, and nothing in
  **Not in main yet** — the line **Nothing is waiting on you.** stands where the
  requests would be.
- **Protocol** shows the chosen project's protocol: the schema state in its head,
  with **Reload from disk**, six
  summary tiles, the initial-mode pipeline, validator groups with expandable row
  editors, execution settings, and the rules checked on save. You can edit a
  validator's type, phase, severity cap, tools, and criteria. The Execution
  section lets you edit `max_retries`, `branch_ttl_days`, `max_recovery_depth`,
  `max_total_fix_attempts`, `branch_prefix`, and `base_branch`, and the queue
  settings `parallel_runs` and `non_blocking`. The server refuses every other
  setting and checks the ranges: `max_retries` 0 to 10, `branch_ttl_days` 1 to
  30, `max_recovery_depth` 0 to 20, `max_total_fix_attempts` 1 to 100, and
  `parallel_runs` at least 1. An empty value for an optional setting removes the
  key so the default applies. The view shows `delivery` and `auto_merge`, and
  they are not edited there. `delivery`, `auto_merge`, tools granted to modes,
  integrations, rules, paths, and `prepare_command` are changed in the file by
  hand. These edits use the same review diff, backup, and restore as validator
  edits. The initial-mode pipeline is shown, but changing whether a validator
  runs there is not saved. Adding validators is not available. Saving first
  lets you review a diff, then writes `.snodo/protocol.yml`; committing and
  pushing stay with you. Comments and formatting outside edited validators and
  settings are kept. A file changed on disk or an invalid result stops the save
  with a message. Every save first copies the file it replaces to a backup beside
  `.snodo/protocol.yml`, with a timestamp in its name. The view reads the
  pending protocol proposal from `/api/protocol/proposal?project=<project>`. When an agent has
  stored a proposal, the Protocol view shows a banner with its justification and
  diff; **Review** loads the proposed edits into the editor so you can review
  them and save like any other edit. Saving makes a backup first and clears the
  proposal once it is applied. The MCP tool `propose_protocol_edit` only stores a
  proposal: nothing changes in `.snodo/protocol.yml` until the operator saves it
  in this view or runs `snodo protocol apply`. See the
  [command reference](command-reference.md) for `snodo protocol apply` and the
  [protocol reference](protocol.md) for `snodo protocol analyze` to judge a
  change afterwards. **Backups** in the view head lists those copies newest
  first with their time and size. Restoring one
  asks for confirmation, saves a backup of the current file first, and reloads
  the view; an error from the endpoint is shown as a message in the tab.
  Committing and pushing the restored file stay with you. The write routes are
  restricted to loopback Host values; a supplied Origin must match the Host,
  and saves and restores require JSON and the per-process page token. Only the
  chosen project's protocol file can be written. With **All projects** chosen,
  the page says **Choose a project to see its protocol.** and shows a button
  for each project; it asks for no protocol and nothing can be saved until a
  project is chosen. If the Protocol page has unsaved changes and you choose
  another project or **All projects**, it asks before leaving them.
  The visual
  reference, [`docs/design/protocol-editor.html`](design/protocol-editor.html),
  uses web fonts and sample data that the shipped page does not.
- **Config** does not depend on the selection. It shows the model selection
  policy (selector, objective, applied_to,
  and scorer) and the coder and validator limits. It reads the user
  configuration in your Snodo folder, filling in defaults when a setting is
  absent. Four numeric limits are editable: `llm.coder.max_tool_turns` (1 to
  200), `llm.coder.timeout_seconds` (at least 1),
  `llm.coder.silence_timeout_seconds` (at least 1), and
  `llm.validator.max_tool_turns` (1 to 200). Use **Review diff** to see the
  proposed change, then save it to the user `config.yml`; the diff contains only
  the changed allowlisted lines. The server checks the loopback Host, a supplied
  Origin matching the Host, and JSON bodies; save also requires the per-process
  page token. Both routes check the on-disk etag and validate the whole config,
  and save replaces the file atomically with mode `0600`. A replaced file is
  backed up beside `config.yml` with mode `0600`, and the save reports the
  backup name. Model selection remains read-only, and credentials, provider
  keys, key references, endpoints, notification targets, integrations, and
  every other setting are never shown, returned, diffed, or written. Other
  settings are edited in the file or with the config command line. Saving does
  not commit or run git. Saved edits affect later runs and config reads; running
  jobs are not interrupted.
- **Delivery** reports flow for the chosen project, or for all projects when
  **All projects** is chosen, over 7, 30, or 90 days. A summary states how many
  tasks landed, the typical time and first-try rate, and how many plans are not
  in main yet. Its five cards show flow velocity with weekly bars by work type,
  flow time with its 85th percentile, flow efficiency, flow load, and flow
  distribution. The blocks below show landed tasks per day, weekly landed tasks,
  flow-time ranges by work type, and a by-type detail table. With **All
  projects** chosen, the figures are combined and a **By project** table compares
  each project's landed tasks, first-try rate, median time, flow load, and
  efficiency. Date labels are sampled for longer windows so they remain readable.
  The response's `by_type`, `by_week`, and `efficiency` fields supply the
  corresponding type breakdown, weekly series, and efficiency measure.

  Work type comes from `task_classified` audit events. The dashboard indexes
  those events once and caches the index outside the project, in the user's
  cache directory. Flow efficiency is the share of start-to-landed time not
  spent after the first send-back. Tasks with unknown send-back history are
  excluded; a task that lands on its first try counts as fully efficient. This
  is a rework measure, not the Flow Framework's active-time-over-total-time
  measure.
- **Stats** summarizes recorded model usage for the chosen project, or for all
  projects when **All projects** is chosen, over 7, 30, or 90 days. Five cards
  show calls, input tokens, output tokens, cache hit rate, and estimated cost.
  With **All projects** chosen the cards and table are the sums across projects,
  with a note saying how many projects the totals cover.
  The **Daily tokens** chart shows input and output tokens by day. In **By
  model**, **Calls** is the number of model calls; **Input** and **Output** are
  their token totals; **Cache hit** is the share of input tokens served from
  cache, normalized across providers and always between 0 and 100 percent;
  **Tokens/s** is output-token throughput; **Avg call** is average call
  duration; **Est. cost** keeps the recorded cost of calls that have a positive
  one and prices all other calls from models.dev rates, trying OpenRouter
  entries first and using a best fit match when the model name is not an exact
  catalog id. Pricing reads the locally cached catalog only, and calls it
  cannot price add nothing; **Landed** is the number of completed plan tasks
  attributed to that model from coder records; and **First try** is the share of
  those landed tasks completed without a send-back. Columns with no data are
  hidden. Tasks without a coder record are left out of **Landed** and **First
  try** and are included in the table's unattributed-task note. The read-only
  endpoint is `GET /api/stats?project=<project>&days=7|30|90`.
- **Gates** reports validator send-backs and retry outcomes for the chosen
  project, or for all projects when **All projects** is chosen, over a
  selectable 7-, 21-, or 30-day window (21 days by default). Its summary reports
  tasks sent back and those that landed after a retry. **What the validators
  caught** bars compare each validator's send-back count with the highest count
  in the list; a missing validator ID is shown as **unknown**. With **All
  projects** chosen, a **Per project** part shows each project's send-back
  count, and **The record** table has a **Project** column. The **The record**
  table lists the newest gate records with task, stopping validator, outcome,
  and relative time; it keeps every record that needs action and up to 100
  resolved ones. **Landed after a retry** means the task's recorded
  plan status is completed; **Not landed yet** means it is not recorded as
  completed. When blocked halts in task state or archived attempts identify
  send-backs, whether or not a fix task record exists. When attempts do not
  contain a timestamp or stopping validator, those values are unavailable (the
  validator displays as **unknown**); records without a usable attempt timestamp
  cannot be included. With no records in the window, the page says so.
- **Plans** lists the chosen project's plans, or the plans of every project when
  **All projects** is chosen, in a table with plan name, task completion count,
  progress bar, delivery status, and last-updated date. With **All projects**
  chosen, the table also has a **Project** column and each plan opens in its own
  project. The plan name's hover title shows its intent when recorded. The
  progress bar tracks
  completed tasks out of the plan's recorded task total, also shown as a
  fraction. Delivery pills read **running** when any task is in progress, **in
  main** when the plan's integration branch is in `main`, **not in main** when it
  is not, or **no branch on record** when no delivery status is available. Task
  counts use the plan's recorded statuses; a missing status file modification
  time appears as **n/a** in Updated. If the plan has no recorded task statuses,
  the task fraction is 0 / 0 and its bar is empty. Selecting a plan name opens
  its graph. When the project has no plans, the page says so.
- **Plan** opens from a plan name in the Plans table at
  `#/plan?project=<project>&plan=<plan>` and shows that plan for the chosen
  project. A graph needs one project: opening a plan from **All projects**
  chooses the plan's own project, and an address without a project says
  **Select a project and plan.** Choosing another project or **All projects**
  leaves the graph and returns to the Plans page for the new choice. The graph
  shows the plan's intent,
  other plans with the same intent dimmed (select one to switch to it), its waves
  and tasks, the coder and validators that ran for each task, merge points, and
  the integration branch. Each validator shows the name of its judging model
  after its id when that name is known. The `main` track appears below the
  integration branch, and its line starts there; it has a check when the plan has
  been delivered. Use **Play** and **Pause**, **Restart**,
  the position slider, and the **0.5x**, **1x**, and **2x** speed controls to
  replay the run. With reduced motion enabled in the system settings, the graph
  opens on its finished picture. Timing comes from audit events and task run
  records; validator agents appear when their validate phase starts, since
  per-turn timing is not recorded. Elements are coloured by kind, and the legend
  under the graph names each colour and shape. Agents show a pie that fills while
  they work and take the outcome colour when finished. Replay time compresses
  long gaps on a logarithmic scale applied to the gaps between recorded times,
  preserving order and keeping longer waits visibly longer while the replay
  length stays the same. While a plan is running, its main track has no check,
  and it is not shown as delivered until the plan is done. A pulsing live dot
  marks the coder or validators still to report; it is derived from existing
  audit events, where a validator is recorded only after it finishes. The
  graph refreshes automatically while keeping your zoom and follows the live
  end unless you move the replay slider back. While at least one task is running,
  finished waves fold into one chip per task, showing its task id and duration;
  chips also show the attempt count when a task had more than one attempt. When
  nothing is running, every agent is shown. Running tasks and their agents pulse
  softly, and the edges leading into them flow. Validators that have not started
  appear dimmed with a dashed outline. A Now card below the graph appears for
  each running task. It shows the task id, coder model and chooser (for example,
  “via jev”), attempt number, job id, start time with a ticking elapsed clock,
  files the task may change, and the latest line of the job log. Validators are
  coloured by category: security,
  architecture, quality, and acceptance each have a colour; unknown categories
  use a neutral colour. Click the plan, a wave, task, coder, or validator to open
  a read-only stage modal with that stage's recorded events and relevant log:
  the task's own log for tasks and coders, verdicts for validators, the wave's
  section of the queue log for waves, or the queue log header for the plan. The
  modal reads `GET /api/plan/stage`. For a coder stage it shows the role and
  model, the latest run's outcome, the task's recorded time labelled as the
  task's time, an earlier-runs list when there is more than one run, and the
  task log. For a validator stage it adds the verdict severity as a coloured
  word and the justification as readable text, and says when a justification
  was cut; earlier validator runs appear in the same compact list. Values the
  stage answer lacks are left out, and a stage without agent details shows its
  recorded events and log. Logs in the modal keep their limit: they show only
  the last part, with a note when truncated, and values that look like secrets
  are masked. Selecting a sibling plan still switches the graph to that plan.
  The view is read-only and refreshes every ten seconds while keeping the replay
  position. D3's selection module is included as `plan-d3.js` under the ISC
  licence.

  A real-time timeline strip below the main line marks when the run started and
  its worktree was created, each wave's start and end with its duration, and when
  work merged back to `main`. The total execution time is shown in hours and
  minutes, labelled **so far** while the plan is still running; the strip uses
  timestamps already present in the plan answer's audit events and task run
  records.

  The Plan view also has a links lane when the plan has cross-project links. It
  shows upstream and downstream messages, and linked plans in other registered
  projects. Clicking a linked plan chooses that project and opens the plan
  there. Only registered
  projects are followed; messages from unregistered senders appear without a
  plan. The lane reads the projects’ mailboxes, so it reflects messages still
  stored there. It stays hidden when there are no links.

  The read-only `GET /api/plan` answer includes `validator_models`, a map from
  task id to validator id to model name. It comes from usage recorded by each
  task's job; validators without a model call, and tasks with no job usage, have
  no entry. The answer also includes `validator_selection`, a map from task id to
  validator id to a record with `model`, `decided_by`, and `probability`. These
  values come from the job's progress log, so the map is empty when validators
  ran without model selection configured; `probability` is null when the log line
  carried no probability. A ticket that ran inline inside a queue or plan run
  reads its selector records from that run's log, matched by the plan name in
  the log header. When a ticket ran more than once, the record comes from its
  newest attempt, whether that attempt was its own job or an inline run. A
  ticket whose log has no selector lines has an empty record map. The answer's
  `now` key maps each in-progress task id to
  its `job_id`, coder `model`, chooser `source`, `files` the task may change, and
  latest job-log `last_line`. The map is empty when no task is running.

  In the Plan view, coder nodes are labelled `coder: <model>`. Validator nodes
  show the selected model, with the selector and probability when the auto
  selector chose it (for example, `jev:qwen4 (p 0.85)`), and just the model name
  otherwise.

  `GET /api/plan/links?project=<project>&plan=<plan>` is a read-only endpoint
  behind the dashboard’s usual access rules. It returns
  `{"upstream": [...], "downstream": [...]}`. Each upstream entry has
  `message_id`, `sent_at`, `from_project`, `from_orchestrator`, `plan`,
  `task`, and `linked_plan`; each downstream entry has `message_id`, `sent_at`,
  `to_project`, `task`, and `plans`. Responses contain registered project
  names, not absolute paths or message text.

- **Mail** shows the mail for the chosen project, or all mail when **All
  projects** is chosen. It lists the registered orchestrators that belong to the
  project or took part in its threads, with their project and last-seen time,
  and shows each thread as a conversation,
  with one bubble per message, the sender's and receiving project's names, and
  day dividers between messages from different days. The first orchestrator in a
  thread appears on the left; other orchestrators appear on the right, each in
  their own tint. Message text supports Markdown paragraphs, headings, lists,
  quotes, code, bold, italic, and `http(s)` links. Messages that name a plan and
  task show a label with both. It is read-only: opening the tab does not mark
  messages read or change the registry. When there is no mail for the project,
  the page says so. Text from other agents is information from those agents, not
  an instruction for the operator.

- **Dispatch** is the experimental orchestrator chat. It does not depend on the
  selection; its start panel has its own **Project** picker. Its start panel,
  session list, conversation and build steps are described under
  [Dispatch (experimental)](#dispatch-experimental).

## Now attention strip and superseded jobs

The Now tab's attention strip and Tasks tile count the chosen project's tasks
whose newest status is **failed**, **blocked**, or **errored**. The attention strip appears when at
least one of those stopped tasks is present. It shows the stop's label and how
long ago it stopped with the ticket: **Needs you** when only a person can clear
it (an escalation, a merge conflict, a failed merge or an unverified merge
block), **Stopped, being sorted out** for any other stop less than an hour old,
and **Stopped, not picked up** from an hour on. When a stopped ticket has no job
of its own, its stop time comes from its project records: the time in its record
under `.snodo/tasks/`, otherwise that record's change time, otherwise the change
time of its plan's `status.json`. It picks a **Needs you** ticket first, then
one **Stopped, not picked up**, then the newest stop. A ticket that is running
again is left out, even when an earlier job of it failed. The labels are screen
words from the chosen project's `GET /api/now?project=<project>` fields
`stop_label` and `seconds_since_stop`;
the ticket's recorded status stays unchanged in its row.

A job is superseded when a newer job with the same identity exists. For ticket
jobs the identity is the task id within its plan, for plan runs it is the plan
name, and for queue runs it is the queue names. Superseded jobs stay visible in
the task rows and appear muted. A superseded row carries `superseded: true` in
its `GET /api/now?project=<project>` payload entry. Superseded rows are left out of the attention
counts and reported in the separate `counters.tasks.superseded` count. The
terminal dashboard attention list works from audit events and is unchanged.

An operator can archive a job by id with `snodo job archive <job_id>`. An
archived job leaves the dashboard and usage views until it is restored with
`snodo job unarchive <job_id>`.

## Dispatch (experimental)

The dashboard serves the server side of an experimental orchestrator chat, and
the **Dispatch** tab shows its page. The tab is labelled experimental. The
direction is recorded in
[ADR 070](decisions/070-orchestrator-chat-talks-through-the-dashboard.md).

The chat needs `opencode` version 2 or later on `PATH`. The dashboard checks
this when it reports chat status. When `opencode` is missing, the dashboard
says so and gives an install hint. When it is present with an older or
unreadable version, the dashboard says that the orchestrator chat needs
opencode version 2 or later and that the coder path is unaffected.

Opencode starts only after the operator clicks **Start**, and runs for one
project at a time for the dashboard. The project comes from the **Project**
picker in the start panel, not from the selection at the top of the page. It
listens on loopback on a random port
with a random password generated for that launch. The browser never sees the
password, the address, or the private authentication header the dashboard adds
when it forwards a request. The process stops on **Stop** or when the dashboard
exits.

In this first slice the agent has the snodo producer tools that the project's
active protocol mode grants. File edits are denied, and shell commands require
the operator's approval in the page. Session move and worktree creation are
off.

The dashboard serves chat routes under `/api/chat/`: status, start, stop, and a
forwarding prefix. Only a fixed allow-list of opencode chat routes is forwarded
through the prefix — project and session listing, session creation, archiving
and renaming, message listing, prompts, interrupt, permission listing and
reply, the event stream, and server info. Every other opencode route is
refused. Chat routes check the loopback Host; state-changing routes check the
Origin header against the Host and require JSON for a body; the start, stop and
forwarding routes require the per-process page token. The status route hands
the token to the dashboard page.

Snodo handles no provider keys for the chat. Provider keys and the default
model come from the operator's own opencode configuration; a start action may
name a model for that launch.

### Dispatch tab

The **Dispatch** tab opens on a start panel while no server is running. The panel
checks `opencode` and, when version 2 or later is available, offers a
**Project** picker, an optional **Model** field that uses opencode's default
model when left empty, an experimental notice, and a **Start** button. When
`opencode` is missing or too old, the panel shows the matching message in place
of the form.

After a start, the page becomes a workspace. Its sidebar selects the opencode
project, offers **New orchestrator chat**, shows the opencode version, and has
a **Stop** button. The session list is grouped into **Orchestrator sessions**,
**Coder sessions**, and, when any exist, **Other opencode sessions**. Coder
sessions also show the last two segments of their worktree path and open
read-only, with the messages visible and a note in place of the composer.
Archive controls appear on the orchestrator and other session rows. The lists
are the operator's own opencode sessions for the project, so sessions created
outside the dashboard appear there too.

The thread renders messages from Markdown, shows reasoning text, and shows
tool calls with their arguments and results. When the agent asks to run a shell
command, the thread shows a permission question with the command and its
resources, and offers **Allow once**, **Always allow (remembered)**, and
**Deny**. The remembered answer applies to later actions in the project.

When the built page files are absent, the tab shows a plain message pointing to
the package README.

### Questions and model choice

When the agent needs a decision, it calls the snodo `ask` tool. The page shows
a form for the pending questions, the operator answers or declines, and the
agent continues with the answer. opencode's own question tool is turned off for
this chat, and the `ask` tool is offered only when the dashboard started the
chat.

Pending questions and answers pass through small transient files under
`.snodo/questions` in the project directory, which Git ignores, and the files
are removed once the call ends.

The model picker lists the coder models in the operator's configuration that
run through `opencode-cli` first (the `llm.coder.model` and `llm.coder.models`
entries beginning with `opencode-cli/`), then every other chat model opencode
reports, grouped by provider. The operator can change a session's model at any
time from the page.

Sessions can be renamed from the sidebar or by double-clicking the title in the
thread header. A new chat takes its name from the first sentence of the first
message unless it has already been renamed. Replies use the full width of the
chat panel.

Under each reply, tool calls and the agent's reasoning sit in a collapsed
**Agent activity** section. The thread header shows the agent and the provider
and model of the latest reply.

### Building the chat page

The page is a React application whose source lives in
`packages/snodo-orchestrator-ui`. Its build writes `chat.js` and `chat.css` into
`snodo/web/static`, and those built files are committed so the dashboard can
serve the page without a front-end toolchain. Contributors rebuild them from
the repository root with `make chat-ui`. Node is needed only for that rebuild;
the package README, `packages/snodo-orchestrator-ui/README.md`, describes the
build.

## Endpoints

The dashboard header identifies the chosen project by name and Git remote. When
the project id is itself the remote, that identity is shown only once. When
there is more than one project, the **Project** picker sits at the top of the
page beside it. The read-only `GET /api/identity?project=<project>` route
provides this header identity and `restart_needed`. With **All projects**
chosen, the header shows only **All projects** and asks `GET /api/identity`
without a project for `restart_needed`.

The endpoints behind the pages that follow the selection take the query value
`project` with the chosen project's folder name, or its absolute path when two
projects share a folder name. For Now, Delivery, Stats, Gates, Plans, and Mail,
a missing `project` answers for all projects; Protocol and the Plan endpoints
require a project. The value is looked up in the dashboard's own project list;
an unknown value returns **404**.

- `GET /api/now?project=<project>`, `GET /api/plans?project=<project>`, and
  `GET /api/mail?project=<project>` answer for the chosen project, or for all
  projects when `project` is absent.
- `GET /api/delivery?project=<project>&days=7|30|90`,
  `GET /api/stats?project=<project>&days=7|30|90`, and
  `GET /api/gates?project=<project>&days=7|21|30` answer for the chosen project,
  or for all projects when `project` is absent, and for the chosen window.
- `GET /api/identity?project=<project>` answers with the chosen project's header
  identity.
- `GET /api/protocol?project=<project>`,
  `GET /api/protocol/backups?project=<project>`, and
  `GET /api/protocol/proposal?project=<project>` require `project`; a missing
  value returns **400**. Protocol preview, save, and restore carry `project` in
  their JSON body.
- `GET /api/plan?project=<project>&plan=<plan>`,
  `GET /api/plan/links?project=<project>&plan=<plan>`, and
  `GET /api/plan/stage?project=<project>&plan=<plan>&kind=<kind>&ref=<ref>` read
  a plan and its stage from the chosen project.
- `GET /api/now/spec?project=<project>&plan=<plan>&task=<task>` reads a task spec
  from the chosen project.

The read-only `GET /api/now/spec` route returns JSON with `project`, `plan`,
`task`, and `markdown` keys. A missing value returns **400**; an unknown
project, plan or task, or a name that is not a plain name, returns **404**. The
project is looked up in the dashboard's own project list by folder name or
absolute path, so a value outside that list is refused. Every route runs its
blocking work in a worker thread, so one slow answer does not hold up other
requests.

Figures come from files Snodo already writes in the chosen project's `.snodo/`
folder and from Git. When the records cannot support a figure, it appears as
“n/a”. The dashboard does not add new project records.

Use `--port` to choose the web server port; by default, the dashboard
uses the first free port from 44331 upward, so the address stays predictable. The terminal
dashboard remains available with the `--cli` option on `snodo dashboard`.

For the terminal interface, see the [terminal dashboard guide](terminal-dashboard.md).
