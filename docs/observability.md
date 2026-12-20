# Observability and telemetry

Snodo can export OpenTelemetry metrics and structured log records over OTLP.
Telemetry is opt-in per process. It is off by default, and every Snodo process
turns it on only when the optional `telemetry` extra is installed and the
standard `OTEL_EXPORTER_OTLP_ENDPOINT` environment variable is set to a
non-empty value.

## Turn on telemetry

Install the optional telemetry extra:

    pip install "snodo[telemetry]"

For a tool installed with uv, use:

    uv tool install "snodo[telemetry]"

To add the extra to an existing uv tool installation, include `--force`:

    uv tool install --force "snodo[telemetry]"

Point the standard OTLP endpoint variable at an OpenTelemetry Collector and run
Snodo commands as usual:

```sh
export OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4318
```

The endpoint must include a scheme, such as `http://` or `https://`. The
exporter uses OTLP over HTTP with protobuf payloads and appends the standard
`/v1/metrics` and `/v1/logs` paths.

### Try a local viewer

You do not need to configure a collector and backend just to try telemetry. Run
[otel-tui](https://github.com/ymtdzzz/otel-tui), a local OpenTelemetry viewer
that listens for OTLP over HTTP on port 4318 (install it with Homebrew):

```sh
brew install otel-tui
otel-tui
```

Or run the Grafana [otel-lgtm](https://github.com/grafana/docker-otel-lgtm)
container for a local Grafana dashboard, with OTLP ports and the UI exposed:

```sh
docker run --rm -p 3000:3000 -p 4317:4317 -p 4318:4318 grafana/otel-lgtm
```

In either case, point `OTEL_EXPORTER_OTLP_ENDPOINT` at
`http://localhost:4318` as above.

### Environment variables

`OTEL_EXPORTER_OTLP_ENDPOINT` is the switch. Every process reads it when it
starts: the CLI, queue runs, and background job wrappers. A process with the
variable unset or blank emits nothing, even when the extra is installed.

Because export uses the OpenTelemetry OTLP/HTTP exporter, that exporter also
reads these standard OpenTelemetry environment variables:

| Variable | Effect |
|---|---|
| `OTEL_EXPORTER_OTLP_ENDPOINT` | Base OTLP/HTTP endpoint and the opt-in switch. |
| `OTEL_EXPORTER_OTLP_HEADERS` | Headers added to HTTP export requests. |
| `OTEL_EXPORTER_OTLP_TIMEOUT` | Export request timeout in milliseconds. |
| `OTEL_EXPORTER_OTLP_METRICS_ENDPOINT` | Overrides the metrics URL derived from the base endpoint. |
| `OTEL_EXPORTER_OTLP_LOGS_ENDPOINT` | Overrides the logs URL derived from the base endpoint. |

A signal-specific endpoint overrides the destination for that signal. The base
`OTEL_EXPORTER_OTLP_ENDPOINT` variable still controls whether telemetry is on.

### When telemetry is off

With `OTEL_EXPORTER_OTLP_ENDPOINT` unset, blank, or the extra missing, the
process imports no OpenTelemetry package, starts no exporter, thread, or network
connection, and every emission is an immediate no-op. Telemetry failures are
swallowed and never change a command's output or exit status. Exporter errors
are silent by default; set `SNODO_TELEMETRY_DEBUG` to any non-empty value to
show them when diagnosing a collector that is down.

### Existing records are unchanged

Telemetry reads facts that Snodo already records. The hash-chained audit log
keeps its existing events, fields, and bytes; the listener observes audit
events after they are appended and never writes to the log. The cloud sync wire
contract keeps its current schema and contents. Telemetry adds no state,
status, severity, halt type, or audit event.

## What Snodo emits

Every exported metric and log record carries these resource attributes:

- `service.name` is `snodo`.
- `service.version` is the installed Snodo version.
- `snodo.role` is the process role, such as `task`, `plan_runner`,
  `orchestrator`, `recon`, `dashboard`, `server`, `agent`, `job wrapper`, or
  `cli`.

Metrics are pushed every 5 seconds and flushed briefly when a process exits.
Log records are batched with a short schedule delay and flushed in the same
bounded shutdown. Missing measurements are omitted and are never recorded as
zero.

### Metrics

Metric attributes come from a closed allow-list. Allowed keys are `outcome`,
`halt_type`, `validator_name`, `verdict`, `model`, `provider`, `token_kind`,
`phase`, and `role`. A value outside the allowed set for its key becomes
`other`, and any other key is dropped. `model` is reduced to its model family
such as `claude`, `gpt`, `deepseek`, `gemini`, `llama`, or `other`.

| Metric | Type | Unit | Bounded attributes | Emitted when |
|---|---|---|---|---|
| `snodo.tasks.completed` | Counter | count | `outcome` | An audit `task_complete` event is seen. |
| `snodo.task.duration` | Histogram | `ms` | `outcome` | A `task_complete` event carries a duration. |
| `snodo.halts` | Counter | count | `halt_type` | An audit `halt` event is seen. |
| `snodo.validator.results` | Counter | count | `validator_name`, `verdict` | An audit `validate` or `validator_results` event has result records. |
| `snodo.plan.runs` | Counter | count | `outcome` | An audit `plan_run` event carries an outcome. |
| `snodo.recon.completions` | Counter | count | `outcome` | An audit `recon_completed` event carries an outcome. |
| `snodo.usage.tokens` | Histogram | `{token}` | `model`, `provider`, `token_kind` | A usage record has a token count. |
| `snodo.usage.cost.provider` | Histogram | `USD` | `model`, `provider` | A usage record carries a cost with a provider or non-estimate source. |
| `snodo.usage.cost.estimate` | Histogram | `USD` | `model`, `provider` | A usage record carries a cost with `cost_source` equal to `estimate`. |
| `snodo.usage.duration` | Histogram | `ms` | `model`, `provider` | A usage record has a duration. |
| `snodo.usage.calls` | Counter | count | `model`, `provider`, `outcome` | One usage record is emitted. |
| `snodo.jobs.<job_type>.finished` | Counter | count | `role`, `outcome` | A job wrapper finishes a job. |
| `snodo.jobs.<job_type>.duration` | Histogram | `ms` | `role`, `outcome` | A finished job has start and completion timestamps. |
| `snodo.queue.runs` | Counter | count | `outcome` | A queue run finishes. |
| `snodo.queue.duration` | Histogram | `ms` | `outcome` | A queue run finishes with a duration. |
| `snodo.process.alive` | Gauge | `1` | `role` | The liveness reporter runs while the process is alive. |
| `snodo.process.last_activity` | Gauge | Unix seconds | `role` | The liveness reporter runs after the process has seen an audit event. |

`<job_type>` is one of `plan`, `queue`, `task`, or `other`. The `token_kind`
values are `input`, `output`, `cache_read`, `cache_write`, `reasoning`, and
`total`. The `verdict` values are `pass`, `warn`, `blocker`, `error`,
`skipped`, and `reused`. The liveness gauges are reported every 60 seconds;
`snodo.process.alive` is `1` for the running process, and
`snodo.process.last_activity` carries the real timestamp of the latest audit
event observed by that process.

Expect metrics and logs only; Snodo does not export traces. A short, read-only
command such as `snodo queue validate` may show nothing: it records no audit
events, and the liveness gauge is not reported until about 60 seconds. A
long-running process, such as the web dashboard or a plan or queue run, reports
the liveness gauge after about a minute and emits audit, usage, and job metrics
as work happens.

### Log records

Structured log records carry the record name as the body and event name, at
INFO severity. Identifiers, paths, status text, error classes, and usage
details appear only in log fields. They are never metric attributes.

| Log record | Fields |
|---|---|
| `snodo.audit.<event_type>` | One record for each mapped audit event: `task_complete`, `halt`, `validate`, `validator_results`, `plan_run`, and `recon_completed`. Present fields are copied from this identifier-only set: `task_ref`, `task_id`, `plan_name`, `plan_wave`, `wave_id`, `job_id`, `session_id`, `recon_id`, `commit`, `branch`, `queue`, `phase`, `validator_id`. Free text such as reasons, justifications, intent, and summaries is omitted. |
| `usage.record` | Present fields from `job_id`, `task_id`, `role`, `model`, `served_model`, `provider`, `outcome`, `error_class`, `cost_source`, `source`, `coder`, the numeric token fields (`input_tokens`, `output_tokens`, `prompt_tokens`, `completion_tokens`, `cache_read_tokens`, `cache_write_tokens`, `reasoning_tokens`, `total_tokens`), `cost`, `duration_ms`, `timeout_seconds`, and `timed_out` when true. |
| `job.finished` | `job_id`, `job_type`, `plan`, `task`, `wave`, `status`, `exit_code`, and `duration_ms` when computable. |
| `queue.run` | `queue`, `outcome`, and `duration_ms` when known. |

Only fields with a value are included. The facade never adds prompts,
credentials, or secrets to a record.

### Process-local measurements and resets

Snodo runs a plan or queue across several short-lived processes, including the
CLI process, the job wrapper, and child task processes. Each process creates its
own providers and exports its own measurements:

- Counters and histograms are cumulative within one process and start from
  zero when a process starts. They are not saved to disk or carried to another
  process. Compute totals by summing the exported measurements in the backend;
  use the backend's rate or increase functions for a counter as each process's
  series begins and resets on its own lifecycle.
- Gauges describe a running process. `snodo.process.alive` reads `1` while the
  reporting process is running, and `snodo.process.last_activity` is the latest
  audit event timestamp that process has seen. When a process exits, its gauges
  stop updating, so treat a gauge series that stopped reporting as stale and
  combine recent values when you need a fleet view.
- Restarting a process resets its measurements. A new process begins exporting
  fresh series with its own `snodo.role` resource attribute.

## Example OpenTelemetry Collector configuration

The following is an example configuration for an OpenTelemetry Collector. It
receives OTLP over HTTP on port 4318, exposes metrics through the Prometheus
exporter on port 9464 for Prometheus to scrape, and forwards logs to a Loki
instance through Loki's native OTLP endpoint. Replace the example service
addresses and port bindings for your environment, and confirm the collector
distribution includes the `prometheus` and `otlphttp` exporters.

```yaml
# Example OpenTelemetry Collector configuration for Snodo telemetry.
receivers:
  otlp:
    protocols:
      http:
        endpoint: 0.0.0.0:4318

processors:
  batch: {}

exporters:
  # Prometheus scrapes http://<collector>:9464/metrics.
  prometheus:
    endpoint: 0.0.0.0:9464
  # Loki 3+ native OTLP ingestion endpoint.
  otlphttp/loki:
    endpoint: http://loki:3100/otlp

service:
  pipelines:
    metrics:
      receivers: [otlp]
      processors: [batch]
      exporters: [prometheus]
    logs:
      receivers: [otlp]
      processors: [batch]
      exporters: [otlphttp/loki]
```

With this example, set `OTEL_EXPORTER_OTLP_ENDPOINT` in each Snodo process to
the collector's OTLP HTTP address, for example `http://localhost:4318`. Add a
Prometheus scrape target pointing at the collector's port 9464 to collect the
exported metrics.
