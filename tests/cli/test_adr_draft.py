"""CLI tests for ``snodo adr rules --draft``.

FILE: tests/cli/test_adr_draft.py

A stand-in model supplies the suggested rules.  These tests hold the human
gate: accept, edit, skip and stop write only what the person answered;
accepted rules are saved record by record so a second start continues with the
rest; a failed call or a malformed answer is named without stopping the other
records; and only the new Rules section is added, preserving the rest of the
record byte for byte, including CRLF line endings.  They also pin the
non-terminal and --accept-all forms and the prompt context the model sees.
"""

from __future__ import annotations

import json
import sys
from types import SimpleNamespace

from typer.testing import CliRunner

from snodo.cli.commands import adr_draft
from snodo.cli.commands.adr_cmd import app


def _record(
    adr: str,
    title: str,
    *,
    status: str = "Accepted",
    decision: str = "The decision text.",
    rules: str | None = None,
    newline: str = "\n",
) -> str:
    text = (
        f"# ADR {adr} — {title}\n\n"
        "## Status\n\n"
        f"{status}\n\n"
        "## Decision\n\n"
        f"{decision}\n"
    )
    if rules is not None:
        text += f"\n## Rules\n\n{rules}"
    return text.replace("\n", newline)


def _write(folder, name: str, text: str):
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_bytes(text.encode("utf-8"))
    return path


def _setup_model(monkeypatch, tmp_path):
    from snodo import config, recon

    monkeypatch.setattr(
        config.ConfigManager,
        "load",
        lambda self: {"llm": {"recon": {"models": ["draft-model"]}}},
    )
    monkeypatch.setattr(
        recon, "resolve_agent_model", lambda model: model,
    )


class Model:
    """Stand-in recon call keyed by a marker in the prompt."""

    def __init__(self, answers):
        self.answers = answers
        self.calls = []

    def __call__(self, root, models, prompt, paths, label, turns, tokens):
        self.calls.append(
            {
                "root": root,
                "models": models,
                "prompt": prompt,
                "paths": paths,
                "label": label,
            }
        )
        for marker, answer in self.answers.items():
            if marker not in prompt:
                continue
            if isinstance(answer, Exception):
                raise answer
            if isinstance(answer, str):
                return SimpleNamespace(result=answer, error=None)
            if isinstance(answer, dict) and "error" in answer:
                return SimpleNamespace(result="", error=answer["error"])
            return SimpleNamespace(result=json.dumps(answer), error=None)
        return SimpleNamespace(result="[]", error=None)


def _ask_from(answers):
    answers = iter(["y", *answers])

    def ask(_prompt):
        try:
            return next(answers)
        except StopIteration:
            return "s"

    return ask


def _setup(tmp_path, records, monkeypatch):
    folder = tmp_path / "docs" / "decisions"
    for name, text in records.items():
        _write(folder, name, text)
    _setup_model(monkeypatch, tmp_path)
    return folder


def _run(tmp_path, fake, monkeypatch, *, ask=None, accept_all=False):
    return adr_draft.adr_draft_command(
        ask=ask,
        accept_all=accept_all,
        call=fake,
        project_root=tmp_path,
    )


class TestReview:
    def test_accept_appends_rules_and_keeps_the_rest_unchanged(
        self, tmp_path, monkeypatch, capsys
    ):
        original = _record("001", "Alpha", decision="Keep this text.")
        folder = _setup(
            tmp_path,
            {"001-alpha.md": original},
            monkeypatch,
        )
        fake = Model({"# ADR 001 — Alpha": ["Rule one.", "Rule two."]})

        rc = _run(tmp_path, fake, monkeypatch, ask=_ask_from(["a"]))

        out = capsys.readouterr().out
        assert rc == 0
        path = folder / "001-alpha.md"
        updated = path.read_bytes()
        assert updated.startswith(original.encode("utf-8"))
        assert updated.decode("utf-8")[len(original):] == (
            "\n## Rules\n\n- Rule one.\n- Rule two.\n"
        )
        assert "ADR 001 — Alpha" in out
        assert "Rule one." in out
        assert "Wrote 2 rule(s) to docs/decisions/001-alpha.md." in out
        assert (folder / "adr_protocol_rules.yml").is_file()
        assert "snodo adr link" in out

    def test_long_rule_is_shown_and_kept_whole(self, tmp_path, monkeypatch, capsys):
        folder = _setup(tmp_path, {"001-alpha.md": _record("001", "Alpha")}, monkeypatch)
        rule = " ".join(f"word{i}" for i in range(100)) + "."
        fake = Model({"# ADR 001 — Alpha": [rule]})

        assert _run(tmp_path, fake, monkeypatch, ask=_ask_from(["a"])) == 0
        assert rule in capsys.readouterr().out
        assert f"- {rule}\n" in (folder / "001-alpha.md").read_text()

    def test_edit_writes_the_person_rules_instead_of_the_suggested(
        self, tmp_path, monkeypatch
    ):
        original = _record("001", "Alpha")
        folder = _setup(tmp_path, {"001-alpha.md": original}, monkeypatch)
        fake = Model({"# ADR 001 — Alpha": ["Suggested rule."]})
        ask = _ask_from(["e", "Edited one. | Edited two."])

        rc = _run(tmp_path, fake, monkeypatch, ask=ask)

        assert rc == 0
        updated = (folder / "001-alpha.md").read_text(encoding="utf-8")
        assert "Suggested rule." not in updated
        assert "- Edited one.\n- Edited two." in updated

    def test_skip_writes_nothing_for_that_record(self, tmp_path, monkeypatch):
        original = _record("001", "Alpha")
        folder = _setup(tmp_path, {"001-alpha.md": original}, monkeypatch)
        fake = Model({"# ADR 001 — Alpha": ["Suggested rule."]})

        rc = _run(tmp_path, fake, monkeypatch, ask=_ask_from(["s"]))

        assert rc == 0
        assert (folder / "001-alpha.md").read_bytes() == original.encode()
        assert "## Rules" not in (folder / "001-alpha.md").read_text()

    def test_stop_saves_accepted_records_and_second_start_continues(
        self, tmp_path, monkeypatch
    ):
        first = _record("001", "Alpha")
        second = _record("002", "Beta")
        third = _record("003", "Gamma")
        folder = _setup(
            tmp_path,
            {
                "001-alpha.md": first,
                "002-beta.md": second,
                "003-gamma.md": third,
            },
            monkeypatch,
        )
        fake = Model(
            {
                "# ADR 001 — Alpha": ["Alpha rule."],
                "# ADR 002 — Beta": ["Beta rule."],
                "# ADR 003 — Gamma": ["Gamma rule."],
            }
        )
        ask = _ask_from(["a", "q"])

        rc = _run(tmp_path, fake, monkeypatch, ask=ask)

        assert rc == 0
        assert len(fake.calls) <= 3
        assert "## Rules" in (folder / "001-alpha.md").read_text()
        assert (folder / "002-beta.md").read_bytes() == second.encode()
        assert (folder / "003-gamma.md").read_bytes() == third.encode()

        fake2 = Model(
            {
                "# ADR 002 — Beta": ["Beta rule."],
                "# ADR 003 — Gamma": ["Gamma rule."],
            }
        )
        rc2 = _run(
            tmp_path, fake2, monkeypatch, ask=_ask_from(["a", "a"]),
        )

        assert rc2 == 0
        assert len(fake2.calls) == 2
        assert all(
            "## Record to draft\n\n# ADR 001" not in call["prompt"]
            for call in fake2.calls
        )
        assert "- Beta rule." in (folder / "002-beta.md").read_text()
        assert "- Gamma rule." in (folder / "003-gamma.md").read_text()

    def test_failed_call_is_named_and_does_not_stop_the_others(
        self, tmp_path, monkeypatch, capsys
    ):
        first = _record("001", "Alpha")
        second = _record("002", "Beta")
        folder = _setup(
            tmp_path,
            {"001-alpha.md": first, "002-beta.md": second},
            monkeypatch,
        )
        fake = Model(
            {
                "# ADR 001 — Alpha": {"error": "provider unavailable"},
                "# ADR 002 — Beta": ["Beta rule."],
            }
        )

        rc = _run(tmp_path, fake, monkeypatch, ask=_ask_from(["a"]))

        err = capsys.readouterr().err
        assert rc == 0
        assert "docs/decisions/001-alpha.md" in err
        assert "provider unavailable" in err
        assert (folder / "001-alpha.md").read_bytes() == first.encode()
        assert "- Beta rule." in (folder / "002-beta.md").read_text()

    def test_answer_that_is_not_a_list_is_named_and_skipped(
        self, tmp_path, monkeypatch, capsys
    ):
        first = _record("001", "Alpha")
        second = _record("002", "Beta")
        folder = _setup(
            tmp_path,
            {"001-alpha.md": first, "002-beta.md": second},
            monkeypatch,
        )
        fake = Model(
            {
                "# ADR 001 — Alpha": {"rules": ["not a list answer"]},
                "# ADR 002 — Beta": ["Beta rule."],
            }
        )

        rc = _run(tmp_path, fake, monkeypatch, ask=_ask_from(["a"]))

        err = capsys.readouterr().err
        assert rc == 0
        assert "docs/decisions/001-alpha.md" in err
        assert "not a list" in err
        assert (folder / "001-alpha.md").read_bytes() == first.encode()
        assert "- Beta rule." in (folder / "002-beta.md").read_text()

    def test_more_than_three_rules_keeps_only_three(
        self, tmp_path, monkeypatch
    ):
        original = _record("001", "Alpha")
        folder = _setup(tmp_path, {"001-alpha.md": original}, monkeypatch)
        fake = Model(
            {
                "# ADR 001 — Alpha": [
                    "One.", "Two.", "Three.", "Four.", "Five.",
                ]
            }
        )

        rc = _run(tmp_path, fake, monkeypatch, ask=_ask_from(["a"]))

        assert rc == 0
        text = (folder / "001-alpha.md").read_text(encoding="utf-8")
        section = text.split("## Rules", 1)[1]
        bullets = [line for line in section.splitlines() if line.startswith("- ")]
        assert bullets == ["- One.", "- Two.", "- Three."]

    def test_other_line_endings_are_preserved_and_reused(
        self, tmp_path, monkeypatch
    ):
        original = _record("001", "Alpha", newline="\r\n")
        folder = _setup(tmp_path, {"001-alpha.md": original}, monkeypatch)
        fake = Model({"# ADR 001 — Alpha": ["Rule one."]})

        rc = _run(tmp_path, fake, monkeypatch, ask=_ask_from(["a"]))

        assert rc == 0
        updated = (folder / "001-alpha.md").read_bytes()
        assert updated.startswith(original.encode("utf-8"))
        suffix = updated[len(original.encode("utf-8")):]
        assert suffix == b"\r\n## Rules\r\n\r\n- Rule one.\r\n"
        assert b"\n" not in suffix.replace(b"\r\n", b"")


class TestNonInteractive:
    def test_without_terminal_and_without_accept_all_writes_nothing(
        self, tmp_path, monkeypatch, capsys
    ):
        original = _record("001", "Alpha")
        folder = _setup(tmp_path, {"001-alpha.md": original}, monkeypatch)
        fake = Model({"# ADR 001 — Alpha": ["Rule one."]})
        monkeypatch.setattr(sys.stdin, "isatty", lambda: False)

        rc = adr_draft.adr_draft_command(
            call=fake, project_root=tmp_path,
        )

        out = capsys.readouterr()
        assert rc == 1
        assert "terminal" in out.err
        assert fake.calls == []
        assert (folder / "001-alpha.md").read_bytes() == original.encode()

    def test_accept_all_without_terminal_writes_every_record(
        self, tmp_path, monkeypatch, capsys
    ):
        first = _record("001", "Alpha")
        second = _record("002", "Beta")
        folder = _setup(
            tmp_path,
            {"001-alpha.md": first, "002-beta.md": second},
            monkeypatch,
        )
        fake = Model(
            {
                "# ADR 001 — Alpha": ["Alpha rule."],
                "# ADR 002 — Beta": ["Beta rule."],
            }
        )
        monkeypatch.setattr(sys.stdin, "isatty", lambda: False)

        rc = adr_draft.adr_draft_command(
            accept_all=True, call=fake, project_root=tmp_path,
        )

        out = capsys.readouterr().out
        assert rc == 0
        assert "Drafting rules for 2 record(s) with model draft-model." in out
        assert "Alpha rule." in (folder / "001-alpha.md").read_text()
        assert "Beta rule." in (folder / "002-beta.md").read_text()

    def test_cli_draft_accept_all_uses_the_stand_in_model(
        self, tmp_path, monkeypatch
    ):
        folder = tmp_path / "docs" / "decisions"
        original = _record("001", "Alpha")
        _write(folder, "001-alpha.md", original)
        _setup_model(monkeypatch, tmp_path)
        from snodo import recon

        def fake_chain(*args):
            return SimpleNamespace(result=json.dumps(["CLI rule."]), error=None)

        monkeypatch.setattr(recon, "call_agent_chain", fake_chain)
        monkeypatch.chdir(tmp_path)

        result = CliRunner().invoke(app, ["rules", "--draft", "--accept-all"])

        assert result.exit_code == 0, result.output
        assert "- CLI rule." in (folder / "001-alpha.md").read_text()
        assert "snodo adr link" in result.output


class TestPrompt:
    def test_prompt_requests_lasting_standalone_rules(self, tmp_path):
        target = adr_draft._Record(
            path=tmp_path / "001.md", source="001.md", adr="001", title="Target",
            state="Accepted", text="Target decision.", rules=(),
        )
        prompt = adr_draft._prompt_for(target, [target], [])
        for instruction in (
            "Usually give one rule", "second only for an independent boundary",
            "third only rarely", "about 25 words per rule",
            "must or must not do", "reasonable future change break it",
            "would that be a real problem", "If not, leave it out",
            "backed by the text of the record being drafted",
            "cases the record does not name",
            "an accepted trade-off into a prohibition",
            "as general as the decision", "standalone for a reader",
            "boundaries and prohibitions first",
            "names, files, flags, numbers or tests only when they are the decision itself",
            "what the change itself added", "version-by-version history",
            "nothing new is introduced", "reasons", "another record's rules",
            "only from the text in this question", "do not open a rules file",
        ):
            assert instruction in prompt
        assert prompt.count("Weak:") == 2
        assert prompt.count("Good:") == 2
        assert "Return only a JSON list of one to three rule strings" in prompt

    def test_model_gets_record_others_and_records_that_name_it(
        self, tmp_path, monkeypatch, capsys
    ):
        target = _record(
            "001",
            "Alpha Target",
            decision="Target decision text.",
        )
        later = _record(
            "002",
            "Beta Later",
            decision="Later decision text that names ADR 001.",
            rules="- Existing beta rule.\n",
        )
        _setup(
            tmp_path,
            {"001-alpha.md": target, "002-beta.md": later},
            monkeypatch,
        )
        fake = Model({"# ADR 001 — Alpha": ["Alpha rule."]})

        rc = _run(tmp_path, fake, monkeypatch, ask=_ask_from(["a"]))

        out = capsys.readouterr().out
        assert rc == 0
        prompt = fake.calls[0]["prompt"]
        assert "Target decision text." in prompt
        assert "ADR 002 — Beta Later [Accepted]: Existing beta rule." in prompt
        assert "Later decision text that names ADR 001." in prompt
        assert "what holds today" in prompt
        assert fake.calls[0]["models"] == ["draft-model"]
        assert "Drafting rules for 1 record(s) with model draft-model." in out


def test_draft_prefixed_records_and_warn_when_none(tmp_path, monkeypatch, capsys):
    folder = _setup(tmp_path, {
        "ADR-010-one.md": _record("010", "Alpha"),
        "ADR-0010-two.md": _record("0010", "Beta"),
    }, monkeypatch)
    fake = Model({"# ADR": ["A rule"]})
    assert _run(tmp_path, fake, monkeypatch, accept_all=True) == 0
    assert len(fake.calls) == 2
    assert all("## Rules" in p.read_text() for p in folder.glob("*.md"))
    for path in folder.glob("*.md"):
        path.unlink()
    _write(folder, "README.md", "readme")
    _write(folder, "template.md", "template")
    _run(tmp_path, fake, monkeypatch, accept_all=True)
    out = capsys.readouterr().out
    assert "No decision records recognized" in out
    assert "README.md" in out and "template.md" in out


def test_cli_model_selection_and_validation(tmp_path, monkeypatch):
    folder = _setup(tmp_path, {"001-one.md": _record("001", "One")}, monkeypatch)
    from snodo import recon

    calls = []

    def fake_chain(*args):
        calls.append(args[1])
        return SimpleNamespace(result='["Chosen model rule"]', error=None)

    monkeypatch.setattr(recon, "call_agent_chain", fake_chain)
    monkeypatch.chdir(tmp_path)
    runner = CliRunner()
    refused = runner.invoke(app, ["rules", "--model", "local/free"])
    assert refused.exit_code == 2
    assert "--model is used only with --draft" in refused.output
    result = runner.invoke(app, ["rules", "--draft", "--accept-all", "--model", "local/free"])
    assert result.exit_code == 0, result.output
    assert calls == [["local/free"]]
    assert "Chosen model rule" in (folder / "001-one.md").read_text()


def test_parallel_order_and_limit(tmp_path, monkeypatch, capsys):
    import threading
    import time

    records = {f"{i:03}-record.md": _record(f"{i:03}", f"Record {i}") for i in range(1, 7)}
    folder = _setup(tmp_path, records, monkeypatch)
    lock = threading.Lock()
    barrier = threading.Barrier(3)
    active = peak = 0
    completed = []

    def fake(root, models, prompt, paths, label, turns, tokens):
        nonlocal active, peak
        number = int(prompt.split("# ADR ", 1)[1][:3])
        with lock:
            active += 1
            peak = max(active, peak)
        if number <= 3:
            barrier.wait(timeout=5)
            if number == 1:
                time.sleep(0.15)
        with lock:
            completed.append(number)
            active -= 1
        return SimpleNamespace(result=json.dumps([f"Rule {number}"]), error=None)

    assert _run(tmp_path, fake, monkeypatch, ask=_ask_from(["a"] * 6)) == 0
    out = capsys.readouterr().out
    assert peak == 3
    assert completed.index(1) > completed.index(2)
    assert [out.index(f"{i} of 6:") for i in range(1, 7)] == sorted(
        out.index(f"{i} of 6:") for i in range(1, 7)
    )
    for i in range(1, 7):
        assert f"Rule {i}" in (folder / f"{i:03}-record.md").read_text()


def test_accept_all_parallel_failure_and_summary(tmp_path, monkeypatch, capsys):
    import threading

    records = {f"{i:03}-record.md": _record(f"{i:03}", f"Record {i}") for i in range(1, 5)}
    folder = _setup(tmp_path, records, monkeypatch)
    barrier = threading.Barrier(3)
    lock = threading.Lock()
    active = peak = 0

    def fake(root, models, prompt, paths, label, turns, tokens):
        nonlocal active, peak
        number = int(prompt.split("# ADR ", 1)[1][:3])
        with lock:
            active += 1
            peak = max(peak, active)
        if number <= 3:
            barrier.wait(timeout=5)
        with lock:
            active -= 1
        if number == 2:
            raise ValueError("unavailable")
        return SimpleNamespace(result='["A rule"]', error=None)

    assert _run(tmp_path, fake, monkeypatch, accept_all=True) == 0
    out = capsys.readouterr().out
    assert peak == 3
    assert "3 record(s) got rules; 0 skipped; 1 failed" in out
    assert "Failed: docs/decisions/002-record.md" in out
    assert all(f"{i} of 4:" in out for i in range(1, 5))
    assert "## Rules" not in (folder / "002-record.md").read_text()


def test_decline_confirmation_makes_no_calls(tmp_path, monkeypatch, capsys):
    folder = _setup(tmp_path, {"001-one.md": _record("001", "One")}, monkeypatch)
    fake = Model({"# ADR": ["rule"]})
    assert _run(tmp_path, fake, monkeypatch, ask=lambda _: "n") == 0
    assert not fake.calls
    assert "tokens" in capsys.readouterr().out
    assert "## Rules" not in (folder / "001-one.md").read_text()


def test_stop_does_not_submit_more_questions(tmp_path, monkeypatch):
    import threading

    records = {f"{i:03}-record.md": _record(f"{i:03}", f"Record {i}") for i in range(1, 7)}
    folder = _setup(tmp_path, records, monkeypatch)
    started = threading.Barrier(3)
    release = threading.Event()
    calls = []

    def fake(root, models, prompt, paths, label, turns, tokens):
        number = int(prompt.split("# ADR ", 1)[1][:3])
        calls.append(number)
        started.wait(timeout=5)
        if number != 1:
            release.wait(timeout=5)
        return SimpleNamespace(result='["A rule"]', error=None)

    try:
        assert _run(tmp_path, fake, monkeypatch, ask=_ask_from(["q"])) == 0
        assert sorted(calls) == [1, 2, 3]
        assert all("## Rules" not in path.read_text() for path in folder.glob("*.md"))
    finally:
        release.set()


def test_retry_answers_and_settings(tmp_path, monkeypatch, capsys):
    # Exercise both response failures and a non-retryable provider failure.
    for first, second, expected_efforts, succeeds in [
        (SimpleNamespace(error='all models failed; tried m5 (Output was truncated (finish_reason=length).)', result=''),
         SimpleNamespace(error=None, result='["Recovered"]'), ['high', 'low'], True),
        (SimpleNamespace(error='Output was truncated (finish_reason=length).', result=''),
         SimpleNamespace(error='Output was truncated (finish_reason=length).', result=''), ['high', 'low'], False),
        (SimpleNamespace(error=None, result='not JSON'),
         SimpleNamespace(error=None, result='["Recovered"]'), ['high', 'high'], True),
        (SimpleNamespace(error='key refused', result=''), None, ['high'], False),
    ]:
        case = tmp_path / str(len(list(tmp_path.iterdir())))
        folder = _setup(case, {'001-one.md': _record('001', 'One')}, monkeypatch)
        monkeypatch.setattr(adr_draft, '_resolve_model_and_settings', lambda: (
            'model', {'max_tool_turns': 4, 'max_tokens': 1234, 'reasoning_effort': 'high'}))
        calls = []

        def fake(*args, reasoning_effort=None):
            calls.append((args, reasoning_effort))
            return first if len(calls) == 1 else second

        rc = _run(case, fake, monkeypatch, accept_all=True)
        output = capsys.readouterr()
        assert [effort for _, effort in calls] == expected_efforts
        assert all(args == calls[0][0] for args, _ in calls)
        assert ('Recovered' in (folder / '001-one.md').read_text()) == succeeds
        assert rc == (0 if succeeds else 1)
        assert ('Asking again for docs/decisions/001-one.md' in output.out) == (len(calls) == 2)
        if not succeeds:
            assert (second.error if second else first.error) in output.err


def test_retry_works_with_caller_without_reasoning_argument(tmp_path, monkeypatch):
    folder = _setup(tmp_path, {'001-one.md': _record('001', 'One')}, monkeypatch)
    calls = []

    def fake(root, models, prompt, paths, label, turns, tokens):
        calls.append(prompt)
        if len(calls) == 1:
            return SimpleNamespace(error='Output was truncated (finish_reason=length).', result='')
        return SimpleNamespace(error=None, result='["Recovered"]')

    assert _run(tmp_path, fake, monkeypatch, accept_all=True) == 0
    assert len(calls) == 2
    assert 'Recovered' in (folder / '001-one.md').read_text()


def test_retry_keeps_order_and_parallel_limit(tmp_path, monkeypatch, capsys):
    import threading

    records = {f'{i:03}-record.md': _record(f'{i:03}', f'Record {i}') for i in range(1, 5)}
    _setup(tmp_path, records, monkeypatch)
    lock = threading.Lock()
    barrier = threading.Barrier(3)
    calls = []
    active = peak = 0

    def fake(root, models, prompt, paths, label, turns, tokens):
        nonlocal active, peak
        number = int(prompt.split('# ADR ', 1)[1][:3])
        with lock:
            calls.append(number)
            attempt = calls.count(number)
            active += 1
            peak = max(peak, active)
        if number <= 3 and attempt == 1:
            barrier.wait(timeout=5)
        with lock:
            active -= 1
        if number == 1 and attempt == 1:
            return SimpleNamespace(error=None, result='[]')
        return SimpleNamespace(error=None, result='["Rule"]')

    assert _run(tmp_path, fake, monkeypatch, ask=_ask_from(['a'] * 4)) == 0
    out = capsys.readouterr().out
    assert peak == 3
    assert calls.count(1) == 2
    assert calls.index(1, calls.index(1) + 1) < calls.index(4)
    positions = [out.index(f'{i} of 4:') for i in range(1, 5)]
    assert positions == sorted(positions)


def test_stop_during_another_records_retry(tmp_path, monkeypatch):
    import threading

    records = {f'{i:03}-record.md': _record(f'{i:03}', f'Record {i}') for i in range(1, 5)}
    folder = _setup(tmp_path, records, monkeypatch)
    retry_started = threading.Event()
    release = threading.Event()
    calls = []

    def fake(root, models, prompt, paths, label, turns, tokens):
        number = int(prompt.split('# ADR ', 1)[1][:3])
        calls.append(number)
        if number == 1:
            assert retry_started.wait(timeout=5)
        if number == 2:
            if calls.count(2) == 1:
                return SimpleNamespace(error=None, result='[]')
            retry_started.set()
            release.wait(timeout=5)
        return SimpleNamespace(error=None, result='["Rule"]')

    try:
        assert _run(tmp_path, fake, monkeypatch, ask=_ask_from(['q'])) == 0
        assert calls.count(2) == 2
        assert 4 not in calls
        assert all('## Rules' not in p.read_text() for p in folder.glob('*.md'))
    finally:
        release.set()
