# Terminal dashboard

Run `snodo dashboard` from a Snodo project to open the terminal dashboard. It
opens on **Now**, which gives a compact view of current work and recent results.

## Now

The header chip summarizes the current state as **Idle**, **Running**, or
**Waiting on you**. Four tiles show **In flight**, **Landed**, **First try**, and
**Cost**. A value may be unavailable when its source data is not recorded.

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
points and is unavailable with the landed history.

The in-flight tree lists plans and their tasks. Each plan bar has one segment per
task (very long bars are compressed to at most 24 segments), followed by the
completed/total count. A green filled square means completed, a yellow play
triangle means running, a dim outlined square means pending or queued, and a red
cross means failed, blocked, or errored. Unknown statuses use a dim question
mark. The plan name has a colored status dot. Task rows include status, elapsed
time, and available wave or phase details. Validator lines beneath a task show
the validator, selected model, who decided the model, the selection probability
when available, and the validator state.

The waiting strip lists tasks that are waiting to run. Recent outcomes lists
recent task results, including their status and available details. Use `/` to
filter the in-flight and recent-outcome rows.

## Plans

Plans lists plan progress, delivery status, and the last-updated time. Progress
shows completed tasks against the plan's task count. Use `/` to filter the list.

## History

History summarizes delivery and validation records: landed work, typical flow
time, first-try rate, and efficiency; validator send-back counts; and the newest
send-back records with their task, validator, and outcome where recorded.

## Keys

| Key | Action |
|-----|--------|
| `1` | Show Now |
| `2` | Show Plans |
| `3` | Show History |
| `↑` / `↓` | Move the selection |
| `o` | Open task details for the selected task row in Now |
| `Enter` | Open task details when a task row is selected in Now |
| `/` | Filter rows |
| `Space` | Freeze or resume display updates |
| `r` | Refresh the snapshot |
| `t` | Switch between light and dark themes |
| `b` | Open the web dashboard in a browser |
| `?` | Show help |
| `q` | Quit |

In Now, select a task row and press `o` or `Enter` to open its detail screen.
The screen shows the plan and task IDs, status, wave, phase, elapsed time,
validators and job ID, plus recorded usage when available. Its log follows the
job output live and can be scrolled with `↑` and `↓`. If no log appears, the
screen says that no log is available and notes that the task may be running in
the foreground. Press `Escape` to close the detail screen and return to the
selected task row.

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
