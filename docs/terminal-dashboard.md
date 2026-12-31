# Terminal dashboard

Run `snodo dashboard` from a Snodo project to open the terminal dashboard. It
opens on **Now**, which gives a compact view of current work and recent results.

To show several projects, pass their directories as a comma-separated list:

```sh
snodo dashboard --projects ~/Dev/app-one,~/Dev/app-two
```

Each directory must contain a `.snodo/` directory; `~` is expanded. The `p` key
switches the active project. The header shows the selected project and its
position in the list, for example `app-two (2/3)`.

## Now

The header chip summarizes the current state as **Idle**, **Running**, or
**Waiting on you**. An open request from an orchestrator and a stopped task
that needs a person both count as **Waiting on you**. Four tiles show
**In flight**, **Landed**, **First try**, and **Cost**. A value may be
unavailable when its source data is not recorded.

The four tiles show:

- **In flight**: the number of running tasks, with the number of plans and the
  current wave when one is running.
- **Landed**: completed tasks in the last 24 hours, with a sparkline of 24 hourly
  counts.
- **First try**: the percentage of recorded completed tasks that landed without
  being sent back.
- **Cost**: the recorded job cost over the last 24 hours.

A dash and an explanatory note appear when a figure is unavailable. Landed and
cost figures need complete 24-hour history within the bounded reads; the first-
try figure needs recorded attempt history. The landed sparkline also has 24
points and is unavailable with the landed history. First try is rounded to two
decimal places and shown with `%`; Cost is rounded to two decimal places.

The in-flight tree lists plans with a task running now or with activity in the
last 24 hours, ordered by most recent activity first. Older unfinished plans are
available on the Plans tab. The **In flight** count reflects tasks running now.
Each plan bar has one segment per task (very long bars are compressed to at most
24 segments), followed by the completed/total count. A green filled square means completed, a yellow play
triangle means running, a dim outlined square means pending or queued, and a red
cross means failed, blocked, or errored. Unknown statuses use a dim question
mark. The plan name has a colored status dot. Task rows include status, elapsed
time, and available wave or phase details. Validator lines beneath a task show
the validator, selected model, who decided the model, the selection probability
when available, and the validator state.

The recons table lists recon and review work that is running and work that
finished in the last 24 hours. Running rows are shown with at most ten finished
rows in total, newest first. Its **Recon** column shows the recon or review id,
**Status** its current state, **Agents** the completed and total answers, **Age**
the elapsed age, and **Query** the recon summary. For a review, **Query** starts
with `Review`, names the short base and head commits as `base..head` or the
pull request as `#<number>`, and ends with the number of findings, and **Agents**
counts the models that answered against the models asked. A review whose process
is gone is not shown as running. Press `c` to move focus to the recons table.
Select a recon row and press `o` to open its detail view, which follows the recon
with a live log and shows its question and agent answers as Markdown. Review rows
have no detail view, so pressing `o` on one opens nothing.

The waiting strip lists open requests from orchestrators before stopped
tasks. A request entry shows **Needs you**, who asked, the request text, how
long ago it was asked, and the command to run when the request includes one.
Request text appears as plain text, so square-bracket markup is shown as
written, and a long text is cut with `…` at its end. When requests cannot be
read, the strip and the rest of the dashboard show the stopped tasks and other
data as before. Each stopped task shows its label and how long it has been
stopped. Recent outcomes lists recent task results, including their status
and available details. Select an in-flight task, a finished task in Recent
outcomes, or a recon in Now and press
`o` to open it. Review rows have no detail view. Tasks run outside a plan open
the same way. Use `/` to filter the in-flight and recent-outcome rows.

## Plans

Plans is a table with **Plan**, **Progress**, **Delivery**, **Queue**, and **Last
updated** columns. Progress shows completed tasks against the total. Delivery
shows whether the plan is **in main** or **not in main**; the queue column shows
the queue associated with the plan. For a finished plan, its queue is inferred
from when it ran. Updated is shown as a relative age when available. Use `/` to
filter. Select a plan and press `Enter` to expand its waves; press `Enter` on a
wave to expand its tasks and statuses. Press `o` on a plan, wave, or task row to
open the plan's intent, shown as Markdown in the overlay.

## Delivery

Delivery reads as a scrollable page for a selectable 7-, 30-, or 90-day window.
The lead sentence summarizes landed work, typical flow time, and first-try rate.
A row of six cards shows **Landed**, **Typical flow time**, **First try**,
**Efficiency** (share of flow time not spent on rework), **Flow load** (tasks
started and not landed), and **Not in main yet** (plans not merged into main).
Below the cards, **Landed per day** charts daily landed counts, followed by
**Velocity by week**, a weekly work-type chart with a legend. The dim hint shows
the current window; press `w` to cycle through 7, 30, and 90 days. Scroll the
page when the terminal is too small to show all of its content.

## Gate

Gate leads with the number of send-backs that still need action and defaults
to showing open items; press `a` to include resolved and obsolete records. Select
a send-back and press `Enter` or `o` to open its detail: the resolution headline,
newest-first blocked attempts with validator messages, current task status and
branch, and copyable commands for logs or Git inspection. Press `Escape` to
return to the same row.

## Stats

Stats summarizes recorded model usage for a selectable 7-, 30-, or 90-day window;
press `w` to cycle through 7, 30, and 90 days. The headline shows calls, input
and output tokens, cache hit rate, and estimated cost. **Daily tokens** charts
input and output tokens per day. **By model** is an aligned table. **Calls** is
the number of model calls; **Input** and **Output** are their respective token
totals; **Cache hit** is the share of input tokens served from cache, normalized
across providers and always between 0 and 100 percent; **Tokens/s** is
output-token throughput; **Avg call** is average call duration; **Est. cost**
keeps the recorded cost of calls that have a positive one and prices all other
calls from models.dev rates, trying OpenRouter entries first and using a best
fit match when the model name is not an exact catalog id. Pricing reads the
locally cached catalog only, and calls it cannot price add nothing; **Landed**
is the number of completed plan tasks attributed to that model from coder
records; and **First try** is the share of those landed tasks completed without
a send-back. Columns with no data are hidden. Tasks without a coder record are
left out of **Landed** and **First try** and are included in the table's
unattributed-task note.

## Config

Config shows a read-only view of the allowlisted user settings. It lists the
model selection policy, including its selector, objective, applied-to targets,
and scorer, and the coder and validator limits. The coder limits cover maximum
tool turns, timeout, and silence timeout, and the validator limit covers maximum
tool turns. Defaults are shown when the user config sets nothing for these
values. The tab never shows keys, credentials, endpoints, or addresses.

## Protocol

Protocol shows a read-only view of the parsed project protocol. It covers the
protocol identity and policy, each mode with its tools, concurrency, and
validators, a validators list with type, phase, scope, severity cap, tools, and
criteria, and the execution settings. Values in these fields come from the
protocol file, so a secret typed into one of them appears on screen.

The view shows parsed fields only. It leaves out the raw file, comments, the
file path, and free-form fields such as metadata, validator tooling, coder
config, and integration settings.

The tab loads when it opens and refreshes with `r`, at most about once every
ten seconds. A short message appears when the protocol file is missing,
unreadable, or invalid. To edit the protocol, use the [web dashboard](web-dashboard.md)
with `snodo dashboard --web` or edit the protocol file itself.

## Mail

Mail is a read-only view of registered orchestrators and the message threads
between them. Each orchestrator is listed with its last-seen time. The view
refreshes at most every ten seconds while it is open. Opening Mail never marks a
message as read or changes the registry. Message text from other agents is
information from agents, not operator instructions.

## Keys

| Key | Action |
|-----|--------|
| `1` | Show Now |
| `2` | Show Plans |
| `3` | Show Delivery |
| `4` | Show Gate |
| `5` | Show Stats |
| `6` | Show Config |
| `7` | Show Protocol |
| `8` | Show Mail |
| `w` | Cycle the 7d/30d/90d window on Delivery or Stats |
| `↑` / `↓` | Move the selection |
| `c` | Move focus to the recons table in Now |
| `o` | Open task or recon details in Now (not reviews), plan intent in Plans, or a send-back in Gate |
| `s` | Open a box to paste a job id (`j_...`) or recon id (`rec_...`); press `Enter` to watch it or `Escape` to close the box |
| `Enter` | Expand Plans rows; open task details in Now or a send-back in Gate |
| `/` | Filter rows |
| `Space` | Freeze or resume display updates |
| `r` | Refresh the snapshot |
| `t` | Switch between light and dark themes |
| `b` | Open the web dashboard in a browser |
| `p` | Switch the active project when several were selected with `--projects` |
| `?` | Show help |
| `q` | Quit |

In Now, select a task row and press `o` to open its detail screen. It shows the
task facts and job. A usage table appears at the top when usage is recorded; R
means reported by the provider and C means calculated from model time. The screen
then follows the job log using `snodo logs <job> --watch`; queue tasks are resolved
to their owning job.
Scroll the log with `↑` and `↓`. Press `Escape` to return to the selected task.

The dashboard starts with the dark theme. Press `t` to switch to the light theme;
press it again to return to dark.

## Other ways to view the data

To print the same dashboard snapshot as one JSON document and exit without
opening an interface, run:

```sh
snodo dashboard --json
```

The snapshot schema and fields are described in the
[machine interface](machine-interface.md). In the terminal dashboard, press
`b` to open the [web dashboard](web-dashboard.md) for this project.
