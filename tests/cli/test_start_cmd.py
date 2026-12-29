"""Behavior tests for the guided getting-started ``snodo start`` command.

The step functions in ``snodo/start`` are faked so these tests describe the
terminal flow itself: questions, marks, continuation, and every exit path.
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from snodo.cli.commands import start_cmd
from snodo.start import first_run, models_step, project_step, steps as steps_module
from snodo.start.first_run import (
    FINISHED,
    Check,
    Diff,
    Outcome,
    Progress,
    Stage,
    StartResult,
    TryOutcome,
)
from snodo.start.memory import StartMemory, load_start, save_start
from snodo.start.models_step import (
    CheckResult,
    ModelChoice,
    OwnKeyResult,
    PullResult,
    RoleCheck,
    SignInResult,
)
from snodo.start.steps import STEP_TITLES, Step
from snodo.start.starters import get_starter

STAGE_TITLES = (
    ("checks", "Checks before coding"),
    ("code", "Writing the code"),
    ("tests", "Running the tests"),
    ("acceptance", "Checking it against the task"),
    ("merge", "Merging"),
)


def passed_progress(*, try_number: int = 1, ended: bool = True) -> Progress:
    facts = {
        "checks": "checks passed",
        "code": "changed hello.py",
        "tests": "tests passed (python -m unittest)",
        "acceptance": "the task was met",
        "merge": "merged into main",
    }
    stages = tuple(
        Stage(stage_id, title, FINISHED, facts[stage_id])
        for stage_id, title in STAGE_TITLES
    )
    return Progress(
        job_id="j_1",
        task_id="task_demo",
        try_number=try_number,
        stages=stages,
        try_count=try_number,
        ended=ended,
    )


def passed_outcome(*, headline: str = "Done on the first try") -> Outcome:
    return Outcome(
        ended=True,
        headline=headline,
        tries=(TryOutcome(number=1, checks=()),),
        merged=True,
        merged_into="main",
        diff=Diff(
            patch="diff --git a/hello.py b/hello.py",
            stat=" hello.py | 1 +",
            command="snodo task show task_demo --diff --max-diff-lines 0",
        ),
    )


def failed_outcome(reason: str = "HEAD did not move") -> Outcome:
    return Outcome(
        ended=True,
        headline=f"Not done: {reason}",
        tries=(TryOutcome(number=1, checks=()),),
        merged=False,
        reason=reason,
    )


def failed_progress(*, try_number: int = 1) -> Progress:
    return Progress(
        job_id="j_2",
        task_id="task_two",
        try_number=try_number,
        stages=(),
        try_count=try_number,
        ended=True,
    )


def make_git_repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["git", "init", "-b", "main"],
        cwd=path,
        check=True,
        capture_output=True,
        text=True,
    )
    return path


class Flow:
    """A small state machine behind the faked step functions."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.home = tmp_path / "snodo-home"
        self.user_home = tmp_path / "user-home"
        self.work = tmp_path / "work"
        self.user_home.mkdir()
        self.work.mkdir()
        monkeypatch.setenv("SNODO_HOME", str(self.home))
        monkeypatch.setenv("HOME", str(self.user_home))
        monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(self.user_home / ".gitconfig"))
        monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
        monkeypatch.chdir(self.work)

        self.model_access_done = False
        self.models_done = False
        self.project_done = False
        self.house_rules_done = False
        self.first_task_done = False
        self.what_happened_done = False
        self.job_running = False
        self.project_missing: tuple[str, ...] = ()
        self.project_commands: tuple[str, ...] = ()
        self.project_ready_after_choose = True
        self.project_path = self.work / "project"
        self.models_check_ok = True
        self.sign_in_ok = True
        self.no_starter = False
        self.require_agreement = False
        self.turn_limit_set = True
        self.model_choices = (
            ModelChoice(
                id="claude",
                model="anthropic/claude",
                name="Claude",
                provider="anthropic",
                tools=True,
            ),
            ModelChoice(
                id="mini",
                model="anthropic/mini",
                name="Mini",
                provider="anthropic",
                tools=False,
            ),
        )
        self.models_message = "The key was stored."

        self.inputs: list[str] = []
        self.prompts: list[str] = []
        self.secret_prompts: list[str] = []
        self.calls: list[tuple] = []
        self.words_started: list[str] = []
        self.trust_answers: list[bool] = []
        self.pull_calls: list[bool] = []
        self.progress_queue: list = []
        self.outcome_queue: list = []

        monkeypatch.setattr("sys.stdin.isatty", lambda: True)
        monkeypatch.setattr("sys.stdout.isatty", lambda: True)
        monkeypatch.setattr(start_cmd, "_is_interactive", lambda: True)
        monkeypatch.setattr("builtins.input", self._input)
        monkeypatch.setattr(start_cmd, "_read_secret", self._secret)
        monkeypatch.setattr(start_cmd.time, "sleep", lambda _seconds: None)
        monkeypatch.setattr(steps_module, "read_steps", self.read_steps)
        monkeypatch.setattr(models_step, "provider_choices", lambda home=None: ("anthropic", "openai"))
        monkeypatch.setattr(models_step, "use_own_key", self.use_own_key)
        monkeypatch.setattr(models_step, "check_models", self.check_models)
        monkeypatch.setattr(models_step, "sign_in", self.sign_in)
        monkeypatch.setattr(models_step, "pull_starter_config", self.pull_starter_config)
        monkeypatch.setattr(project_step, "choose_starter", self.choose_starter)
        monkeypatch.setattr(project_step, "choose_own_project", self.choose_own_project)
        monkeypatch.setattr(project_step, "describe_house_rules", self.describe_house_rules)
        monkeypatch.setattr(project_step, "set_up_house_rules", self.set_up_house_rules)
        monkeypatch.setattr(first_run, "start_first_task", self.start_first_task)
        monkeypatch.setattr(first_run, "first_run_progress", self.first_run_progress)
        monkeypatch.setattr(first_run, "first_run_outcome", self.first_run_outcome)

    def _input(self, prompt: str = "") -> str:
        self.prompts.append(prompt)
        if not self.inputs:
            raise AssertionError(f"unexpected question: {prompt!r}")
        return self.inputs.pop(0)

    def _secret(self, prompt: str = "") -> str:
        self.secret_prompts.append(prompt)
        if not self.inputs:
            raise AssertionError(f"unexpected secret question: {prompt!r}")
        return self.inputs.pop(0)

    def prepare_ready_through_models(self) -> None:
        self.model_access_done = True
        self.models_done = True

    def preselect_project(self, starter: str | None = "dotgap") -> None:
        self.project_path.mkdir(parents=True, exist_ok=True)
        current = load_start()
        save_start(replace(current, project=str(self.project_path), starter=starter))
        self.project_done = True

    def read_steps(self, home=None) -> list[Step]:
        current = load_start()
        result: list[Step] = []
        for step_id, title in STEP_TITLES:
            if step_id == "model_access":
                done = self.model_access_done
                fact = "Key found for anthropic." if done else ""
                missing = () if done else ("No model access is set up yet.",)
                commands = () if done else (
                    "snodo config add <provider> <key>",
                    "snodo cloud login",
                )
            elif step_id == "models":
                done = self.models_done
                fact = (
                    "writes the code: anthropic/claude; checks the work: anthropic/claude"
                    if done
                    else ""
                )
                missing = () if done else ("The models have not answered a check yet.",)
                commands = () if done else ("snodo models --check",)
            elif step_id == "project":
                done = self.project_done
                fact = str(self.project_path) if done or current.project else ""
                if done:
                    missing = ()
                    commands = ()
                elif current.project:
                    missing = self.project_missing or ("Git does not know your name.",)
                    commands = self.project_commands or (
                        'git config --global user.name "Your Name"',
                    )
                else:
                    missing = ("No project is chosen yet.",)
                    commands = ("snodo start",)
            elif step_id == "house_rules":
                done = self.house_rules_done
                fact = str(self.project_path / ".snodo" / "protocol.yml") if done else ""
                missing = () if done else (
                    "The project has no readable .snodo/protocol.yml.",
                )
                commands = () if done else ("snodo init",)
            elif step_id == "first_task":
                done = self.first_task_done
                if done:
                    fact = f"{current.job} has ended."
                    missing = ()
                elif current.job and self.job_running:
                    fact = f"{current.job} is still running."
                    missing = ("The first task has not ended yet.",)
                else:
                    fact = ""
                    missing = ("The first task has not been started yet.",)
                commands = () if done else ("snodo start",)
            else:
                done = self.what_happened_done
                fact = "The outcome of the first task is ready." if done else ""
                missing = () if done else ("There is no first task outcome yet.",)
                commands = () if done else ("snodo start",)
            result.append(Step(step_id, title, done, fact, tuple(missing), tuple(commands)))
        return result

    def use_own_key(self, provider, key, **kwargs):
        self.calls.append(("own_key", provider, key, dict(kwargs)))
        choices = tuple(
            replace(choice, provider=provider) for choice in self.model_choices
        )
        if not kwargs.get("coder_model"):
            self.model_access_done = True
            return OwnKeyResult(
                True,
                provider,
                True,
                choices,
                message=self.models_message,
                max_tool_turns_set=self.turn_limit_set,
            )
        return OwnKeyResult(
            True,
            provider,
            True,
            choices,
            coder_model=kwargs.get("coder_model"),
            validator_model=kwargs.get("validator_model"),
            message=self.models_message,
            max_tool_turns_set=self.turn_limit_set,
        )

    def check_models(self, home=None, **_kwargs):
        self.calls.append(("check_models",))
        if self.models_check_ok:
            self.models_done = True
            return CheckResult(
                ok=True,
                remembered=True,
                roles=(
                    RoleCheck("coder", "anthropic/claude", True, "coder (anthropic/claude) answered."),
                    RoleCheck("validator", "anthropic/claude", True, "validator (anthropic/claude) answered."),
                ),
            )
        return CheckResult(
            ok=False,
            remembered=False,
            roles=(
                RoleCheck(
                    "coder",
                    "model",
                    False,
                    "coder (model) did not answer: no model is named.",
                ),
            ),
        )

    def sign_in(self, on_line=None, *, no_browser: bool = False):
        self.calls.append(("sign_in",))
        if self.sign_in_ok:
            self.model_access_done = True
            return SignInResult(True, True, False, "Signed in to snodo cloud.")
        return SignInResult(False, False, True, "Sign-in was cancelled.")

    def pull_starter_config(self, *, agreed: bool = False):
        self.pull_calls.append(agreed)
        self.calls.append(("pull", agreed))
        if self.no_starter:
            return PullResult(
                False,
                False,
                False,
                False,
                True,
                False,
                "The snodo cloud has no shared config named 'starter' yet; "
                "you can use your own API key instead.",
            )
        if not agreed and self.require_agreement:
            return PullResult(
                True,
                False,
                False,
                True,
                False,
                False,
                "The cloud config 'starter' would change your config; "
                "your agreement is needed before it replaces the file.",
                changes=(SimpleNamespace(path="model", text="model: shared", kind="setting"),),
            )
        if agreed:
            return PullResult(
                True,
                True,
                False,
                False,
                False,
                False,
                "Your config now uses the cloud config 'starter'.",
                max_tool_turns_set=self.turn_limit_set,
            )
        return PullResult(
            True,
            False,
            True,
            False,
            False,
            False,
            "Your config already matches the cloud config 'starter'.",
        )

    def choose_starter(self, starter_id, folder, *, home=None):
        self.calls.append(("choose_starter", starter_id, str(folder)))
        path = Path(folder).expanduser().resolve()
        current = load_start()
        save_start(replace(current, project=str(path), starter=str(starter_id)))
        self.project_path = path
        self.project_done = self.project_ready_after_choose
        return SimpleNamespace(
            kind="starter",
            path=str(path),
            starter=str(starter_id),
            checks=(),
        )

    def choose_own_project(self, folder, *, home=None):
        self.calls.append(("choose_own", str(folder)))
        path = Path(folder).expanduser().resolve()
        current = load_start()
        save_start(replace(current, project=str(path), starter=None))
        self.project_path = path
        self.project_done = self.project_ready_after_choose
        return SimpleNamespace(kind="own", path=str(path), starter=None, checks=())

    def describe_house_rules(self, project, **_kwargs):
        self.calls.append(("describe_house_rules", str(project)))
        return SimpleNamespace(
            before_code=("security", "architecture", "meta-spec"),
            after_code=("quality", "acceptance"),
            test_command="python -m unittest",
            when_all_agree="When the checks all agree, merge into main on this computer.",
            trust_warning="Only continue if this repository is yours or you trust its contents.",
        )

    def set_up_house_rules(self, project, *, trusted=False, **_kwargs):
        self.calls.append(("set_up_house_rules", str(project), bool(trusted)))
        self.trust_answers.append(bool(trusted))
        if trusted:
            self.house_rules_done = True
            return SimpleNamespace(
                sentence="House rules are in place.",
                set_up=True,
                kept_existing=False,
                done=True,
            )
        return SimpleNamespace(
            sentence=(
                "Nothing was written: house rules are set up only after the "
                "trust question is answered yes."
            ),
            set_up=False,
            kept_existing=False,
            done=False,
        )

    def start_first_task(self, project, task, home=None):
        self.calls.append(("start", str(project), task))
        self.words_started.append(task)
        job_id = f"j_{len(self.words_started)}"
        current = load_start()
        save_start(replace(current, job=job_id))
        self.job_running = True
        self.first_task_done = False
        self.what_happened_done = False
        return StartResult(True, job_id)

    def first_run_progress(self, project, job_id=None, home=None):
        self.calls.append(("progress", str(project), job_id))
        if not self.progress_queue:
            raise AssertionError("no faked progress was queued")
        item = self.progress_queue.pop(0)
        if isinstance(item, BaseException):
            raise item
        if callable(item):
            item = item(job_id)
        if getattr(item, "ended", False):
            self.job_running = False
            self.first_task_done = True
            self.what_happened_done = True
        return item

    def first_run_outcome(self, project, job_id=None, home=None, max_diff_lines=80):
        self.calls.append(("outcome", str(project), job_id))
        if not self.outcome_queue:
            raise AssertionError("no faked outcome was queued")
        return self.outcome_queue.pop(0)


@pytest.fixture
def flow(tmp_path, monkeypatch):
    return Flow(tmp_path, monkeypatch)


def test_register_adds_start_command():
    import typer

    app = typer.Typer()
    start_cmd.register(app)
    names = [cmd.name or cmd.callback.__name__ for cmd in app.registered_commands]
    assert "start" in names


def test_full_first_run_with_own_key_and_starter(flow, capsys):
    starter = get_starter("dotgap")
    flow.progress_queue.append(passed_progress(ended=True))
    flow.outcome_queue.append(passed_outcome())
    flow.inputs = ["", "", "sk-test-key", "1", "", "1", "", "y", "", "n"]

    assert start_cmd.start_command() == 0
    out = capsys.readouterr().out

    assert "snodo runs on this computer. You do not need snodo cloud to use it." in out
    assert "Model access  step 1 of 6" in out
    assert "1. Use my own API key" in out
    assert "2. Sign in to snodo cloud, to get a prefilled setup and a free allowance" in out
    assert "Provider [1]: " in flow.prompts
    assert flow.secret_prompts and "anthropic" in flow.secret_prompts[0]
    assert "sk-test-key" not in out
    assert "writes the code" in out
    assert "checks the work" in out
    assert "Coder turn limit set to 30." in out
    assert "Project  step 3 of 6" in out
    assert f"1. {starter.id}" in out
    assert "A project of mine" in out
    assert "created" in out and "with a first commit" in out
    assert "House rules  step 4 of 6" in out
    assert "Before any code" in out
    assert "security, architecture, task clarity" in out
    assert "After the code" in out
    assert "tests (python -m unittest), acceptance" in out
    assert "When all agree" in out
    assert "merge into main on this computer" in out
    assert "First task  step 5 of 6" in out
    assert str(starter.first_task) in " ".join(out.split())
    assert "Run this task? [Y/n]: " in flow.prompts
    assert "Checks before coding" in out and "checks passed" in out
    assert "What happened  step 6 of 6" in out
    assert "Done on the first try" in out
    assert "Next step:" in out
    assert "See the change" in out
    assert "snodo task show task_demo --diff --max-diff-lines 0" in out
    assert "Browse the run" in out and "snodo dashboard --web" in out
    assert "Use your own code" in out and "cd into it, then snodo start" in out
    assert flow.words_started == [str(starter.first_task)]
    assert flow.trust_answers == [True]
    assert ("own_key", "anthropic", "sk-test-key", {"coder_model": "anthropic/claude", "validator_model": "anthropic/claude"}) in flow.calls


def test_full_first_run_with_sign_in(flow, capsys):
    flow.require_agreement = True
    flow.progress_queue.append(passed_progress(ended=True))
    flow.outcome_queue.append(passed_outcome())
    flow.inputs = ["2", "y", "1", "", "y", "", "n"]

    assert start_cmd.start_command() == 0
    out = capsys.readouterr().out

    assert "Signed in to snodo cloud." in out
    assert "model: shared" in out
    assert "Use the cloud config 'starter'? [y/N]: " in flow.prompts
    assert "Your config now uses the cloud config 'starter'." in out
    assert "Done on the first try" in out
    assert flow.pull_calls == [False, True]


def run_own_key_choice(flow, answers, capsys):
    flow.project_ready_after_choose = False
    flow.inputs = ["", "", "sk-test-key", *answers, "3", ""]
    assert start_cmd.start_command() == 1
    out = capsys.readouterr().out
    own_calls = [call for call in flow.calls if call[0] == "own_key"]
    assert len(own_calls) >= 2
    chosen = own_calls[-1][3]
    return chosen, out


def test_own_key_model_choice_by_number_and_enter_keeps_the_same_model(
    flow, capsys,
):
    chosen, out = run_own_key_choice(flow, ["1", ""], capsys)

    assert chosen == {
        "coder_model": "anthropic/claude",
        "validator_model": "anthropic/claude",
    }
    assert "One model for both works; a second model for the checks finds more." in out
    assert "anthropic/mini  (no tools)" in out
    assert "Model that checks the work [anthropic/claude]: " in flow.prompts
    assert "Coder turn limit set to 30." in out


def test_own_key_model_choice_by_full_name(flow, capsys):
    chosen, out = run_own_key_choice(flow, ["anthropic/mini", "anthropic/claude"], capsys)

    assert chosen == {
        "coder_model": "anthropic/mini",
        "validator_model": "anthropic/claude",
    }
    assert "anthropic/claude" in out


def test_own_key_model_choice_by_part_of_a_name_filters_the_list(flow, capsys):
    chosen, out = run_own_key_choice(flow, ["clau", "1", ""], capsys)

    assert chosen == {
        "coder_model": "anthropic/claude",
        "validator_model": "anthropic/claude",
    }
    assert "anthropic/mini" in out
    assert "1. anthropic/claude" in out


def test_own_key_first_question_has_no_default_on_enter(flow, capsys):
    chosen, out = run_own_key_choice(flow, ["", "2", ""], capsys)

    assert chosen == {
        "coder_model": "anthropic/mini",
        "validator_model": "anthropic/mini",
    }
    assert flow.prompts.count("Model that writes the code: ") == 2
    assert "Type a number or a model name." in out


def test_own_key_when_models_cannot_be_listed_accepts_a_typed_name(
    flow, capsys,
):
    flow.model_choices = ()
    flow.models_message = (
        "The key was stored, but the provider's models could not be listed."
    )

    chosen, out = run_own_key_choice(flow, ["custom/model-a", ""], capsys)

    assert chosen == {
        "coder_model": "custom/model-a",
        "validator_model": "custom/model-a",
    }
    assert "could not be listed" in out
    assert "Error" not in out


def test_own_key_lists_tools_first_marks_others_and_shows_at_most_ten(
    flow, capsys,
):
    choices = [
        ModelChoice(
            id=f"m{index}",
            model=f"anthropic/model-{index:02d}",
            name=f"Model {index}",
            provider="anthropic",
            tools=index == 11,
        )
        for index in range(12)
    ]
    flow.model_choices = tuple(choices)

    chosen, out = run_own_key_choice(flow, ["1", ""], capsys)

    assert chosen["coder_model"] == "anthropic/model-11"
    assert "... and 2 more" in out
    assert "no tools" in out
    assert "1. anthropic/model-11" in out
    assert "anthropic/model-10" not in out
    assert out.count("anthropic/model-11") == 2


def test_own_key_never_shows_the_key_in_an_error(flow, monkeypatch, capsys):
    secret = "sk-start-secret-1234567890"

    def failing_use_own_key(provider, key, **kwargs):
        raise RuntimeError(f"could not save key {key}")

    monkeypatch.setattr(models_step, "use_own_key", failing_use_own_key)
    flow.inputs = ["", "", secret]

    assert start_cmd.start_command() == 1
    out = capsys.readouterr().out

    assert secret not in out
    assert "[redacted]" in out


def test_sign_in_address_reaches_the_screen_before_sign_in_ends(
    flow, monkeypatch, capsys,
):
    seen_during_sign_in = []

    def streaming_sign_in(*, on_line=None, no_browser=False):
        flow.calls.append(("sign_in",))
        assert on_line is not None
        on_line("Open https://sign-in.example.test/start and compare ABCD")
        seen_during_sign_in.append(capsys.readouterr().out)
        flow.model_access_done = True
        return SignInResult(True, True, False, "Signed in to snodo cloud.")

    flow.no_starter = True
    flow.project_ready_after_choose = False
    monkeypatch.setattr(models_step, "sign_in", streaming_sign_in)
    flow.inputs = ["2", "3", ""]

    assert start_cmd.start_command() == 1
    capsys.readouterr()

    assert "https://sign-in.example.test/start" in seen_during_sign_in[0]
    assert "ABCD" in seen_during_sign_in[0]


def test_models_step_shows_recon_in_plain_words(flow, monkeypatch, capsys):
    flow.model_access_done = True

    def fake_check_models(home=None, **_kwargs):
        return CheckResult(
            ok=True,
            remembered=True,
            roles=(
                RoleCheck(
                    "recon",
                    "anthropic/claude",
                    True,
                    "looks around the code (anthropic/claude) answered.",
                ),
            ),
        )

    monkeypatch.setattr(models_step, "check_models", fake_check_models)

    assert start_cmd.start_command() == 1
    out = capsys.readouterr().out

    assert "looks around the code" in out
    assert "recon" not in out


def test_no_starter_config_names_own_key_way(flow, capsys):
    flow.no_starter = True
    flow.models_check_ok = False
    flow.inputs = ["2"]

    assert start_cmd.start_command() == 1
    out = capsys.readouterr().out

    assert "no shared config named 'starter' yet" in out
    assert "own API key" in out
    assert "The models have not answered a check yet." in out
    assert "snodo models --check" in out
    assert "`snodo start` carries on from there." in out
    assert flow.trust_answers == []


def test_missing_git_name_and_second_start_carries_on(flow, capsys):
    flow.prepare_ready_through_models()
    flow.project_ready_after_choose = False
    flow.project_missing = ("Git does not know your name.",)
    flow.project_commands = ('git config --global user.name "Your Name"',)
    flow.inputs = ["3", ""]

    assert start_cmd.start_command() == 1
    first_out = capsys.readouterr().out
    assert "Git does not know your name." in first_out
    assert 'git config --global user.name "Your Name"' in first_out
    assert "`snodo start` carries on from there." in first_out
    choose_calls = [call for call in flow.calls if call[0] == "choose_own"]
    assert len(choose_calls) == 1

    flow.project_missing = ()
    flow.project_commands = ()
    flow.project_done = True
    flow.progress_queue.append(passed_progress(ended=True))
    flow.outcome_queue.append(passed_outcome())
    flow.inputs = ["y", "Add a test", ""]

    assert start_cmd.start_command() == 0
    second_out = capsys.readouterr().out
    assert "✓ Project" in second_out
    assert "A project of mine" not in second_out
    assert "House rules  step 4 of 6" in second_out
    choose_calls = [call for call in flow.calls if call[0] == "choose_own"]
    assert len(choose_calls) == 1


def test_no_to_trust_question_writes_nothing(flow, capsys):
    flow.prepare_ready_through_models()
    flow.preselect_project("dotgap")
    flow.inputs = ["n"]

    assert start_cmd.start_command() == 1
    out = capsys.readouterr().out

    assert flow.trust_answers == [False]
    assert flow.house_rules_done is False
    assert "Nothing was written" in out
    assert "snodo init" in out
    assert "`snodo start` carries on from there." in out
    assert not (flow.project_path / ".snodo").exists()


def test_task_sent_back_once_shows_check_words_and_second_try(flow, capsys):
    flow.prepare_ready_through_models()
    flow.preselect_project("dotgap")
    flow.house_rules_done = True
    flow.progress_queue.extend(
        [
            passed_progress(try_number=1, ended=False),
            passed_progress(try_number=2, ended=True),
        ]
    )
    sent_back = Outcome(
        ended=True,
        headline="Done on try number 2",
        tries=(
            TryOutcome(
                number=1,
                checks=(Check("acceptance", "The task misses the requested change."),),
            ),
            TryOutcome(number=2, checks=()),
        ),
        merged=True,
        merged_into="main",
        diff=Diff(patch="diff", stat="hello.py | 1 +", command="snodo task show task_demo --diff"),
    )
    flow.outcome_queue.append(sent_back)
    flow.inputs = [""]

    assert start_cmd.start_command() == 0
    out = capsys.readouterr().out

    assert "acceptance: The task misses the requested change." in out
    assert "Second try" in out
    assert out.index("acceptance: The task misses the requested change.") < out.index("Second try")
    assert "Done on try number 2" in out
    assert flow.words_started == [str(get_starter("dotgap").first_task)]


def test_first_try_passes_and_offers_second_task(flow, capsys):
    flow.prepare_ready_through_models()
    flow.preselect_project("dotgap")
    flow.house_rules_done = True
    flow.progress_queue.append(passed_progress(ended=True))
    flow.outcome_queue.append(passed_outcome())
    flow.inputs = ["", "n"]
    starter = get_starter("dotgap")

    assert start_cmd.start_command() == 0
    out = capsys.readouterr().out

    flattened = " ".join(out.split())
    assert str(starter.second_task) in flattened
    assert "A check may say no" in flattened
    assert starter.second_task_against_decision in flattened
    assert flow.words_started == [str(starter.first_task)]


def test_ctrl_c_leaves_job_running_and_says_how_to_look_again(flow, capsys):
    flow.prepare_ready_through_models()
    flow.preselect_project("dotgap")
    flow.house_rules_done = True
    flow.progress_queue.append(KeyboardInterrupt())
    flow.inputs = [""]

    assert start_cmd.start_command() == 130
    out = capsys.readouterr().out

    assert "The task is still running." in out
    assert "Look again: snodo start" in out
    assert "snodo logs j_1 --watch" in out
    assert load_start().job == "j_1"
    assert flow.words_started == [str(get_starter("dotgap").first_task)]


def test_again_forgets_project_and_first_task_only(flow, capsys):
    save_start(
        StartMemory(
            project=str(flow.work / "chosen"),
            starter="dotgap",
            job="j_old",
            models_checked_at=123.0,
            models_fingerprint="abc123",
        )
    )

    assert start_cmd.start_command(again=True, json_output=True) == 0
    capsys.readouterr()
    after = load_start()

    assert after.project is None
    assert after.starter is None
    assert after.job is None
    assert after.models_checked_at == 123.0
    assert after.models_fingerprint == "abc123"


def test_json_prints_steps_and_asks_nothing(flow, capsys):
    flow.model_access_done = True

    assert start_cmd.start_command(json_output=True) == 0
    out = capsys.readouterr().out
    payload = json.loads(out)

    assert payload["schema"] == "snodo.start.v1"
    assert payload["complete"] is False
    assert payload["next_step"] == "models"
    assert len(payload["steps"]) == 6
    assert payload["steps"][0]["done"] is True
    models_row = payload["steps"][1]
    assert models_row["id"] == "models"
    assert models_row["missing"]
    assert models_row["commands"]
    assert "snodo runs on this computer" not in out
    assert flow.prompts == []
    assert flow.secret_prompts == []


def test_no_terminal_prints_steps_and_missing_without_asking(flow, monkeypatch, capsys):
    flow.model_access_done = True
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    monkeypatch.setattr("sys.stdout.isatty", lambda: False)
    monkeypatch.setattr(start_cmd, "_is_interactive", lambda: False)

    assert start_cmd.start_command() == 1
    out = capsys.readouterr().out

    assert "✓ Model access" in out
    assert "! Models  step 2 of 6" in out
    assert "The models have not answered a check yet." in out
    assert "snodo models --check" in out
    assert "! Project  step 3 of 6" in out
    assert "`snodo start` carries on from there." in out
    assert "Choose [" not in out
    assert "Continue? [y/N]" not in out
    assert flow.prompts == []
    assert flow.secret_prompts == []
    assert flow.trust_answers == []


def test_narrow_terminal_and_no_color(flow, monkeypatch, capsys):
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.setenv("COLUMNS", "36")
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    monkeypatch.setattr("sys.stdout.isatty", lambda: False)
    monkeypatch.setattr(start_cmd, "_is_interactive", lambda: False)
    flow.model_access_done = True

    assert start_cmd.start_command() == 1
    out = capsys.readouterr().out

    assert "\x1b[" not in out
    assert max(len(line) for line in out.splitlines()) <= 36


def test_merged_first_task_then_failed_second_names_the_failure(flow, capsys):
    flow.prepare_ready_through_models()
    flow.preselect_project("dotgap")
    flow.house_rules_done = True
    flow.progress_queue.extend([passed_progress(ended=True), failed_progress()])
    flow.outcome_queue.extend([passed_outcome(), failed_outcome()])
    flow.inputs = ["", "", "n"]
    starter = get_starter("dotgap")

    assert start_cmd.start_command() == 0
    out = capsys.readouterr().out

    assert "Not done: HEAD did not move" in out
    assert "snodo start --again" in out
    tail = out[out.rindex("Not done: HEAD did not move") :]
    assert "merged" not in tail
    assert "every check passed at once" not in tail
    assert flow.words_started == [str(starter.first_task), str(starter.second_task)]
    outcome_jobs = [call[2] for call in flow.calls if call[0] == "outcome"]
    assert outcome_jobs == ["j_1", "j_2"]


def test_merged_second_task_shows_the_second_outcome(flow, capsys):
    flow.prepare_ready_through_models()
    flow.preselect_project("dotgap")
    flow.house_rules_done = True
    second = Outcome(
        ended=True,
        headline="Done on try number 2",
        tries=(TryOutcome(number=1, checks=()),),
        merged=True,
        merged_into="main",
        diff=Diff(patch="diff", stat="hello.py | 1 +", command="snodo task show task_two --diff"),
    )
    flow.progress_queue.extend([passed_progress(ended=True), failed_progress()])
    flow.outcome_queue.extend([passed_outcome(), second])
    flow.inputs = ["", ""]

    assert start_cmd.start_command() == 0
    out = capsys.readouterr().out

    assert "Done on try number 2" in out
    assert "snodo task show task_two --diff" in out
    assert "snodo task show task_demo" not in out
    outcome_jobs = [call[2] for call in flow.calls if call[0] == "outcome"]
    assert outcome_jobs == ["j_1", "j_2"]


def test_failed_first_task_tried_again_runs_the_same_task(flow, capsys):
    flow.prepare_ready_through_models()
    flow.preselect_project("dotgap")
    flow.house_rules_done = True
    flow.progress_queue.extend([failed_progress(), passed_progress(ended=True)])
    flow.outcome_queue.extend([failed_outcome(), passed_outcome()])
    flow.inputs = ["", "y"]
    starter = get_starter("dotgap")

    assert start_cmd.start_command() == 0
    out = capsys.readouterr().out

    assert "Not done: HEAD did not move" in out
    assert "Done on the first try" in out
    assert "Try again? [Y/n]: " in flow.prompts
    assert flow.words_started == [str(starter.first_task), str(starter.first_task)]
    outcome_jobs = [call[2] for call in flow.calls if call[0] == "outcome"]
    assert outcome_jobs == ["j_1", "j_2"]


def test_failed_first_task_no_ends_guide_and_names_again(flow, capsys):
    flow.prepare_ready_through_models()
    flow.preselect_project("dotgap")
    flow.house_rules_done = True
    flow.progress_queue.append(failed_progress())
    flow.outcome_queue.append(failed_outcome())
    flow.inputs = ["", "n"]

    assert start_cmd.start_command() == 0
    out = capsys.readouterr().out

    assert "Try again? [Y/n]: " in flow.prompts
    assert "snodo start --again" in out
    assert "Next step:" not in out
    assert flow.words_started == [str(get_starter("dotgap").first_task)]


def test_no_see_the_change_when_outcome_has_no_command(flow, capsys):
    flow.prepare_ready_through_models()
    flow.preselect_project("dotgap")
    flow.house_rules_done = True
    outcome = Outcome(
        ended=True,
        headline="Done on the first try",
        tries=(TryOutcome(number=1, checks=()),),
        merged=True,
        merged_into="main",
        diff=None,
    )
    flow.progress_queue.append(passed_progress(ended=True))
    flow.outcome_queue.append(outcome)
    flow.inputs = ["", "n"]

    assert start_cmd.start_command() == 0
    out = capsys.readouterr().out

    assert "See the change" not in out
    assert "Browse the run" in out


def test_no_see_the_change_when_diff_command_is_empty(flow, capsys):
    flow.prepare_ready_through_models()
    flow.preselect_project("dotgap")
    flow.house_rules_done = True
    outcome = replace(
        passed_outcome(),
        diff=Diff(patch="diff", stat="hello.py | 1 +", command=""),
    )
    flow.progress_queue.append(passed_progress(ended=True))
    flow.outcome_queue.append(outcome)
    flow.inputs = ["", "n"]

    assert start_cmd.start_command() == 0
    out = capsys.readouterr().out

    assert "See the change" not in out


def _remember_existing_project(flow, remembered: Path) -> None:
    flow.prepare_ready_through_models()
    flow.project_path = remembered
    flow.preselect_project("dotgap")
    flow.house_rules_done = True
    flow.first_task_done = True
    flow.what_happened_done = True
    current = load_start()
    save_start(
        replace(
            current,
            job="j_old",
            models_checked_at=123.0,
            models_fingerprint="abc123",
        )
    )


def test_another_repository_can_be_chosen_as_the_project(flow, monkeypatch, capsys):
    remembered = make_git_repo(flow.work / "remembered")
    _remember_existing_project(flow, remembered)
    other = make_git_repo(flow.work / "other")
    monkeypatch.chdir(other)
    flow.inputs = [""]

    assert start_cmd.start_command() == 0
    out = capsys.readouterr().out
    after = load_start()

    assert "Choose [1]: " in flow.prompts
    assert "this git repository" in out
    assert "remembered project" in out
    assert after.project == str(other.resolve())
    assert after.starter is None
    assert after.job is None
    assert after.models_checked_at == 123.0
    assert after.models_fingerprint == "abc123"
    assert not (remembered / ".snodo").exists()


def test_remembered_project_can_be_kept_instead(flow, monkeypatch, capsys):
    remembered = make_git_repo(flow.work / "remembered")
    _remember_existing_project(flow, remembered)
    other = make_git_repo(flow.work / "other")
    monkeypatch.chdir(other)
    flow.inputs = ["2"]

    assert start_cmd.start_command() == 0
    capsys.readouterr()
    after = load_start()

    assert "Choose [1]: " in flow.prompts
    assert after.project == str(remembered.resolve())
    assert after.starter == "dotgap"
    assert after.job == "j_old"
    assert after.models_checked_at == 123.0
    assert after.models_fingerprint == "abc123"
    assert not (remembered / ".snodo").exists()


def test_subfolder_of_remembered_project_asks_nothing(flow, monkeypatch, capsys):
    remembered = make_git_repo(flow.work / "remembered")
    subfolder = remembered / "src"
    subfolder.mkdir()
    _remember_existing_project(flow, remembered)
    monkeypatch.chdir(subfolder)
    flow.inputs = []

    assert start_cmd.start_command() == 0
    capsys.readouterr()
    after = load_start()

    assert flow.prompts == []
    assert after.project == str(remembered.resolve())
    assert after.starter == "dotgap"
    assert after.job == "j_old"


def test_json_in_another_repository_asks_nothing_and_changes_nothing(
    flow, monkeypatch, capsys,
):
    remembered = make_git_repo(flow.work / "remembered")
    _remember_existing_project(flow, remembered)
    other = make_git_repo(flow.work / "other")
    monkeypatch.chdir(other)
    before = load_start()
    flow.inputs = []

    assert start_cmd.start_command(json_output=True) == 0
    out = capsys.readouterr().out
    payload = json.loads(out)

    assert flow.prompts == []
    assert load_start() == before
    assert payload["schema"] == "snodo.start.v1"
    assert str(remembered) in out
    assert not (remembered / ".snodo").exists()


def test_no_terminal_in_another_repository_asks_nothing_and_changes_nothing(
    flow, monkeypatch, capsys,
):
    remembered = make_git_repo(flow.work / "remembered")
    _remember_existing_project(flow, remembered)
    other = make_git_repo(flow.work / "other")
    monkeypatch.chdir(other)
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    monkeypatch.setattr("sys.stdout.isatty", lambda: False)
    monkeypatch.setattr(start_cmd, "_is_interactive", lambda: False)
    before = load_start()
    flow.inputs = []

    assert start_cmd.start_command() == 0
    capsys.readouterr()

    assert flow.prompts == []
    assert load_start() == before
