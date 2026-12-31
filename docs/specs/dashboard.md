# Terminal dashboard

`snodo dashboard` opens on **Now**, the dashboard's primary view of current work
and recent outcomes. **Plans** shows plan progress and delivery status, while
**History** summarizes delivery and validation records. The terminal dashboard is
described in detail in the [terminal dashboard guide](../terminal-dashboard.md).

The terminal UI and other consumers use the same versioned JSON snapshot. Run
`snodo dashboard --json` to print one snapshot and exit; its schema is documented
in the [machine interface](../machine-interface.md).

The dashboard is layered around a shared, UI-independent data snapshot: existing
record sources are aggregated into dashboard data, then presented by the
terminal or web interface. The presentation layers do not introduce new records
or reshape the underlying engine data model. See the [web dashboard guide](../web-dashboard.md)
for the browser interface.


## Stops on the terminal dashboard

Every unresolved stop in the terminal dashboard carries a label from
`snodo/dashboard/stop_words.py`:

- **Needs you** — an escalation, merge conflict, failed merge, or unverified
  merge block that only a person can clear.
- **Stopped, being sorted out** — any other stop less than one hour old, or a
  stop whose time is unknown.
- **Stopped, not picked up** — any other stop one hour old or more.

The header says **Waiting on you** only when at least one stop has the label
**Needs you**, and counts only those stops. Otherwise it says **Running** when
tasks are running. When nothing runs and stops are waiting as **Stopped, not
picked up**, the header names that state with their number. A stop with a later
attempt is no longer listed.

The waiting strip lists stops that **Need you** first, then those that are
**Stopped, not picked up**, then those **Stopped, being sorted out**. Each entry
shows its label and how long it has been stopped.
