"""Tests for the small ``start.json`` memory of the getting-started flow."""

from __future__ import annotations

import json

from snodo.start.memory import (
    START_FILE,
    StartMemory,
    load_start,
    save_start,
    start_path,
)


def test_missing_start_json_reads_empty(tmp_path):
    home = tmp_path / "snodo-home"

    assert load_start(home) == StartMemory()


def test_cloud_offer_declined_round_trips_and_keeps_other_fields(tmp_path):
    home = tmp_path / "snodo-home"
    memory = StartMemory(
        project="/tmp/project",
        starter="dotgap",
        models_checked_at=123.5,
        models_fingerprint="abc123",
        trusted_project="/tmp/project",
        trusted_fingerprint="def456",
        cloud_offer_declined=True,
    )

    save_start(memory, home)

    assert load_start(home) == memory


def test_cloud_offer_declined_defaults_false_for_an_older_file(tmp_path):
    home = tmp_path / "snodo-home"
    home.mkdir()
    (home / START_FILE).write_text(
        json.dumps({"project": "/tmp/project", "starter": "dotgap"}),
        encoding="utf-8",
    )

    loaded = load_start(home)

    assert loaded.project == "/tmp/project"
    assert loaded.starter == "dotgap"
    assert loaded.cloud_offer_declined is False


def test_cloud_offer_declined_is_written_as_a_plain_boolean(tmp_path):
    home = tmp_path / "snodo-home"
    save_start(StartMemory(cloud_offer_declined=True), home)

    saved = json.loads(start_path(home).read_text(encoding="utf-8"))

    assert saved["cloud_offer_declined"] is True
    assert set(saved) == {
        "project",
        "starter",
        "models_checked_at",
        "models_fingerprint",
        "trusted_project",
        "trusted_fingerprint",
        "cloud_offer_declined",
    }


def test_non_boolean_cloud_offer_answer_reads_as_false(tmp_path):
    home = tmp_path / "snodo-home"
    home.mkdir()
    (home / START_FILE).write_text(
        json.dumps({"cloud_offer_declined": "yes"}),
        encoding="utf-8",
    )

    assert load_start(home).cloud_offer_declined is False
