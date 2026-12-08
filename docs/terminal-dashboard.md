# Terminal dashboard

Run `snodo dashboard` from a Snodo project to open the terminal dashboard. It
opens on **Now**, which gives a compact view of current work and recent results.

## Now

The header chip summarizes the current state as **Idle**, **Running**, or
**Waiting on you**. Four tiles show **In flight**, **Landed**, **First try**, and
**Cost**. A value may be unavailable when its source data is not recorded.

The in-flight tree lists plans and their tasks. Each plan's segmented bar has one
segment per task, with a glyph for that task's status. Task rows include status,
elapsed time, and available wave or phase details. Validator lines beneath a
task show the validator, selected model, who decided the model, the selection
probability when available, and the validator state.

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
| `Enter` | Open the selected row |
| `/` | Filter rows |
| `Space` | Freeze or resume display updates |
| `r` | Refresh the snapshot |
| `t` | Switch between light and dark themes |
| `b` | Open the web dashboard in a browser |
| `?` | Show help |
| `q` | Quit |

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
