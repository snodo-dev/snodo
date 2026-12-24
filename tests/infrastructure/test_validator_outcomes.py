from datetime import UTC, datetime

from snodo.infrastructure.validator_outcomes import (
    aggregate_model_outcomes,
    aggregate_validator_outcomes,
)


def validate(timestamp, phase="pre", *, invoked=None, results=None):
    return {
        "event_type": "validate",
        "timestamp": timestamp,
        "data": {
            "phase": phase,
            "validators_invoked": invoked or [],
            "results": results or [],
        },
    }


def verdict(validator_id, severity, reused=False, model=None):
    entry = {"validator_id": validator_id, "severity": severity, "reused": reused}
    if model is not None:
        entry["model"] = model
    return entry


def test_counts_severity_and_block_rate_per_validator_and_phase():
    stats = aggregate_validator_outcomes([
        validate(
            "2026-01-01T00:00:00Z",
            invoked=["alpha"],
            results=[
                verdict("alpha", "pass"),
                verdict("alpha", "blocker"),
                verdict("beta", "warn"),
            ],
        ),
        validate("2026-01-01T00:01:00Z", "post", invoked=["alpha"], results=[
            verdict("alpha", "blocker")
        ]),
    ])
    pre = stats.validators["alpha"]["pre"]
    assert dict(pre.severity_counts) == {"pass": 1, "blocker": 1}
    assert pre.block_rate == 0.5
    assert stats.validators["alpha"]["post"].block_rate == 1.0
    assert stats.validators["beta"]["pre"].severity_counts["warn"] == 1


def test_window_filters_old_events_and_preserves_invoked_without_verdict():
    stats = aggregate_validator_outcomes([
        validate(
            "2026-01-01T00:00:00Z",
            invoked=["old"],
            results=[verdict("old", "blocker")],
        ),
        validate("2026-01-09T00:00:00Z", invoked=["quiet"]),
    ], days=2, now=datetime(2026, 1, 10, tzinfo=UTC))
    assert "old" not in stats.validators
    assert stats.validators["quiet"]["pre"].verdict_count == 0
    assert stats.validators["quiet"]["pre"].block_rate is None


def test_reused_verdicts_are_separate_and_do_not_change_rate():
    stats = aggregate_validator_outcomes([validate(
        "2026-01-01T00:00:00Z", invoked=["alpha"], results=[
            verdict("alpha", "blocker"), verdict("alpha", "pass", reused=True),
        ]
    )])
    bucket = stats.validators["alpha"]["pre"]
    assert dict(bucket.severity_counts) == {"blocker": 1}
    assert dict(bucket.reused_severity_counts) == {"pass": 1}
    assert bucket.block_rate == 1.0


def test_malformed_and_older_events_are_skipped_without_crashing():
    stats = aggregate_validator_outcomes([
        {"event_type": "validate", "data": None},
        validate("2026-01-01T00:00:00Z", "legacy-phase"),
        validate("2026-01-01T00:00:00Z", results=[verdict("alpha", "unknown")]),
        {"event_type": "validate", "timestamp": "not-a-time", "data": {"phase": "pre"}},
        {"event_type": "other", "data": None},
    ], days=30, now=datetime(2026, 1, 10, tzinfo=UTC))
    assert stats.skipped_events == 4
    assert stats.validators == {}


def test_model_outcomes_count_severities_and_shares_per_model():
    stats = aggregate_model_outcomes([
        validate(
            "2026-01-01T00:00:00Z",
            results=[
                verdict("alpha", "pass", model="nano"),
                verdict("alpha", "warn", model="nano"),
                verdict("alpha", "blocker", model="nano"),
                verdict("alpha", "pass", model="qwen4"),
                verdict("alpha", "warn", model="qwen4"),
            ],
        ),
    ], 40, now=datetime(2026, 1, 2, tzinfo=UTC))
    assert sorted(stats) == ["nano", "qwen4"]
    nano = stats["nano"]
    assert (nano.verdicts, nano.pass_count, nano.warn_count, nano.block_count) == (
        3, 1, 1, 1,
    )
    assert nano.warn_share == 1 / 3
    assert nano.block_share == 1 / 3
    qwen = stats["qwen4"]
    assert (qwen.verdicts, qwen.pass_count, qwen.warn_count, qwen.block_count) == (
        2, 1, 1, 0,
    )
    assert qwen.warn_share == 0.5
    assert qwen.block_share == 0.0


def test_model_outcomes_window_cutoff_and_unreadable_timestamps():
    now = datetime(2026, 1, 2, 12, 0, tzinfo=UTC)
    stats = aggregate_model_outcomes([
        validate("2026-01-02T11:00:00Z", results=[
            verdict("alpha", "warn", model="recent"),
        ]),
        validate("2026-01-01T11:59:59Z", results=[
            verdict("alpha", "warn", model="old"),
        ]),
        {"event_type": "validate", "timestamp": "not-a-time", "data": {
            "phase": "pre", "validators_invoked": [], "results": [
                verdict("alpha", "warn", model="unreadable"),
            ],
        }},
    ], 24, now=now)
    assert list(stats) == ["recent"]


def test_model_outcomes_exclude_reused_verdicts():
    stats = aggregate_model_outcomes([
        validate("2026-01-01T00:00:00Z", results=[
            verdict("alpha", "blocker", model="nano"),
            verdict("alpha", "pass", reused=True, model="nano"),
            verdict("alpha", "warn", reused=True, model="reused-only"),
        ]),
    ], 40, now=datetime(2026, 1, 2, tzinfo=UTC))
    assert list(stats) == ["nano"]
    assert stats["nano"].verdicts == 1
    assert stats["nano"].block_count == 1
    assert stats["nano"].warn_count == 0


def test_model_outcomes_skip_entries_without_a_model():
    stats = aggregate_model_outcomes([
        validate("2026-01-01T00:00:00Z", results=[
            verdict("alpha", "warn"),
            verdict("alpha", "warn", model=""),
            verdict("alpha", "warn", model="nano"),
        ]),
    ], 40, now=datetime(2026, 1, 2, tzinfo=UTC))
    assert list(stats) == ["nano"]
    assert stats["nano"].verdicts == 1


def test_model_outcomes_filter_by_validator_id():
    events = [
        validate("2026-01-01T00:00:00Z", results=[
            verdict("adr", "warn", model="nano"),
            verdict("security", "blocker", model="nano"),
            verdict("security", "pass", model="qwen4"),
        ]),
    ]
    adr = aggregate_model_outcomes(
        events, 40, now=datetime(2026, 1, 2, tzinfo=UTC), validator_id="adr"
    )
    assert list(adr) == ["nano"]
    assert adr["nano"].warn_share == 1.0
    assert adr["nano"].block_count == 0
    security = aggregate_model_outcomes(
        events, 40, now=datetime(2026, 1, 2, tzinfo=UTC), validator_id="security"
    )
    assert security["nano"].block_share == 1.0
    assert security["qwen4"].warn_share == 0.0


def test_model_outcomes_count_blocker_as_block():
    stats = aggregate_model_outcomes([
        validate("2026-01-01T00:00:00Z", results=[
            verdict("adr", "blocker", model="nano"),
        ]),
    ], 40, now=datetime(2026, 1, 2, tzinfo=UTC))
    assert stats["nano"].block_count == 1
    assert stats["nano"].block_share == 1.0


def test_existing_validator_aggregate_output_is_unchanged_for_same_events():
    events = [
        validate(
            "2026-01-01T00:00:00Z",
            invoked=["alpha"],
            results=[
                verdict("alpha", "pass", model="nano"),
                verdict("alpha", "blocker", model="nano"),
                verdict("beta", "warn", model="qwen4"),
                verdict("alpha", "pass", reused=True, model="nano"),
            ],
        ),
    ]
    validator_stats = aggregate_validator_outcomes(events, days=2,
                                                  now=datetime(2026, 1, 2, tzinfo=UTC))
    alpha = validator_stats.validators["alpha"]["pre"]
    assert dict(alpha.severity_counts) == {"pass": 1, "blocker": 1}
    assert dict(alpha.reused_severity_counts) == {"pass": 1}
    assert alpha.block_rate == 0.5
    assert validator_stats.validators["beta"]["pre"].severity_counts["warn"] == 1
    assert validator_stats.skipped_events == 0

    model_stats = aggregate_model_outcomes(
        events, 48, now=datetime(2026, 1, 2, tzinfo=UTC)
    )
    assert model_stats["nano"].verdicts == 2
    assert model_stats["qwen4"].verdicts == 1
