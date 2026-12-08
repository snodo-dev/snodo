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
