"""Behavior tests for the guided getting-started ``snodo start`` command.

The step functions in ``snodo/start`` are faked so these tests describe the
terminal flow itself: questions, marks, continuation, and every exit path.
"""

from __future__ import annotations

import logging
import json
import subprocess
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from snodo.cli.commands import start_cmd, start_handover
from snodo.start import models_step, project_step, steps as steps_module
from snodo.start.memory import StartMemory, load_start, save_start
from snodo.start.models_step import (
    CheckResult,
    ModelChoice,
    OwnKeyResult,
    RoleCheck,
)
from snodo.start.steps import STEP_TITLES, Step
from snodo.start.starters import get_starter

_REAL_CHECK_MODELS = models_step.check_models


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
        self.your_agent_done = False
        self.watch_done = False
        self.project_missing: tuple[str, ...] = ()
        self.project_commands: tuple[str, ...] = ()
        self.project_ready_after_choose = True
        self.project_path = self.work / "project"
        self.house_rules_test_command: str | None = "python -m unittest"
        self.house_rules_test_command_editable = False
        self.house_rules_sentence = "House rules are in place."
        self.set_up_test_commands: list[str | None] = []
        self.models_check_ok = True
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
        self.found_agents: list = []
        self.connect_calls: list = []
        self.serve_calls: list = []
        self.dashboard_address = "http://127.0.0.1:44331"

        self.inputs: list[str] = []
        self.prompts: list[str] = []
        self.secret_prompts: list[str] = []
        self.calls: list[tuple] = []
        self.trust_answers: list[bool] = []

        save_start(StartMemory(cloud_offer_declined=True))
        monkeypatch.setattr("sys.stdin.isatty", lambda: True)
        monkeypatch.setattr("sys.stdout.isatty", lambda: True)
        monkeypatch.setattr(start_cmd, "_is_interactive", lambda: True)
        monkeypatch.setattr("builtins.input", self._input)
        monkeypatch.setattr(start_cmd, "_read_secret", self._secret)
        monkeypatch.setattr(steps_module, "read_steps", self.read_steps)
        monkeypatch.setattr(models_step, "provider_choices", lambda home=None: ("anthropic", "openai"))
        monkeypatch.setattr(models_step, "use_own_key", self.use_own_key)
        monkeypatch.setattr(models_step, "check_models", self.check_models)
        monkeypatch.setattr(project_step, "choose_starter", self.choose_starter)
        monkeypatch.setattr(project_step, "choose_own_project", self.choose_own_project)
        monkeypatch.setattr(project_step, "describe_house_rules", self.describe_house_rules)
        monkeypatch.setattr(project_step, "set_up_house_rules", self.set_up_house_rules)
        monkeypatch.setattr(start_handover, "find_agents", self.find_agents)
        monkeypatch.setattr(start_handover, "connect_agents", self.connect_agents)
        monkeypatch.setattr(start_handover, "resolve_explicit_projects", self.resolve_projects)
        monkeypatch.setattr(start_handover, "serve", self.serve)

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

    def find_agents(self, project):
        self.calls.append(("find_agents", str(project)))
        return list(self.found_agents)

    def connect_agents(self, project, names):
        self.connect_calls.append((str(project), list(names)))
        result_agents = []
        restart = []
        for agent in self.found_agents:
            if agent.name not in names:
                continue
            agent.has_entry = True
            result_agents.append(
                SimpleNamespace(
                    name=agent.name,
                    config_path=agent.config_path,
                    connected=True,
                    connected_before=False,
                    left_alone=False,
                    start_command=getattr(agent, "start_command", None),
                    needs_restart=True,
                )
            )
            restart.append(agent.name)
        self.your_agent_done = bool(result_agents)
        return SimpleNamespace(agents=tuple(result_agents), restart=tuple(restart))

    def resolve_projects(self, folders):
        self.calls.append(("resolve_projects", [str(item) for item in folders]))
        return [SimpleNamespace(name=Path(item).name, path=Path(item)) for item in folders]

    def serve(self, projects, on_ready=None, page=None):
        self.serve_calls.append(
            {"projects": list(projects), "page": page, "on_ready": on_ready}
        )
        if on_ready is not None:
            on_ready(self.dashboard_address)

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
            elif step_id == "your_agent":
                done = self.your_agent_done
                fact = "Claude Code has an entry for this project." if done else ""
                missing = () if done else ("No agent has an entry for this project yet.",)
                commands = () if done else ("snodo start",)
            else:
                done = self.watch_done
                fact = "The project has a job or a task." if done else ""
                missing = () if done else ("No job or task has been run in this project yet.",)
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

    def describe_house_rules(self, project, **kwargs):
        self.calls.append(("describe_house_rules", str(project)))
        command = kwargs.get("test_command") or self.house_rules_test_command
        return SimpleNamespace(
            before_code=("security", "architecture", "meta-spec"),
            after_code=("quality", "acceptance"),
            test_command=command,
            test_command_editable=self.house_rules_test_command_editable,
            when_all_agree="When the checks all agree, merge into main on this computer.",
            trust_warning="Only continue if this repository is yours or you trust its contents.",
        )

    def set_up_house_rules(self, project, *, trusted=False, **kwargs):
        self.calls.append(("set_up_house_rules", str(project), bool(trusted)))
        self.trust_answers.append(bool(trusted))
        self.set_up_test_commands.append(kwargs.get("test_command"))
        if trusted:
            self.house_rules_done = True
            return SimpleNamespace(
                sentence=self.house_rules_sentence,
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


@pytest.fixture
def flow(tmp_path, monkeypatch):
    return Flow(tmp_path, monkeypatch)


def test_register_adds_start_command():
    import typer

    app = typer.Typer()
    start_cmd.register(app)
    names = [cmd.name or cmd.callback.__name__ for cmd in app.registered_commands]
    assert "start" in names


def test_full_run_from_nothing_to_handover(flow, capsys):
    starter = get_starter("dotgap")
    flow.found_agents = [
        SimpleNamespace(
            name="Claude Code",
            has_entry=False,
            config_path=flow.user_home / ".claude.json",
            start_command="claude",
        )
    ]
    flow.inputs = ["2", "", "sk-test-key", "1", "", "1", "", "y", ""]

    assert start_cmd.start_command() == 0
    out = capsys.readouterr().out

    assert "snodo runs on this computer. You do not need snodo cloud to use it." in out
    assert "Model access  step 1 of 6" in out
    assert "1. Free models, with your own free key from NVIDIA or OpenRouter" in out
    assert "2. My own API key for another provider" in out
    assert "Provider [1]: " in flow.prompts
    assert flow.secret_prompts and "anthropic" in flow.secret_prompts[0]
    assert "sk-test-key" not in out
    assert "writes the code" in out
    assert "checks the work" in out
    assert "Coder turn limit set to 30." in out
    assert (
        "The model that checks the work also sorts the work and looks around the code."
        in out
    )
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
    assert "Your agent  step 5 of 6" in out
    assert "Connect these agents? [Y/n]: " in flow.prompts
    assert "Claude Code" in out
    assert "Start again: Claude Code" in out
    assert "cd " in out and "claude" in out
    assert str(starter.first_task) in " ".join(out.split())
    assert "Watch it work  step 6 of 6" in out
    assert "#/now" in out and "the work, as it happens" in out
    assert "#/protocol" in out and "the house rules: each check, and what it does to a task" in out
    assert flow.connect_calls == [
        (str(flow.project_path), ["Claude Code"])
    ]
    assert flow.trust_answers == [True]
    assert ("own_key", "anthropic", "sk-test-key", {"coder_model": "anthropic/claude", "validator_model": "anthropic/claude"}) in flow.calls
    assert flow.serve_calls and flow.serve_calls[0]["page"] == "#/now"
    assert [project.path for project in flow.serve_calls[0]["projects"]] == [flow.project_path]


def run_own_key_choice(flow, answers, capsys):
    flow.project_ready_after_choose = False
    flow.inputs = ["2", "", "sk-test-key", *answers, "3", ""]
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
    flow.inputs = ["2", "", secret]

    assert start_cmd.start_command() == 1
    out = capsys.readouterr().out

    assert secret not in out
    assert "[redacted]" in out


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
    flow.inputs = ["y"]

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


def test_no_agent_found_still_reaches_watch(flow, capsys):
    flow.prepare_ready_through_models()
    flow.preselect_project("dotgap")
    flow.house_rules_done = True
    flow.found_agents = []

    assert start_cmd.start_command() == 0
    out = capsys.readouterr().out

    assert "No agent was found on this computer." in out
    assert "`snodo install` connects one later." in out
    assert "Watch it work  step 6 of 6" in out
    assert flow.connect_calls == []
    assert flow.serve_calls


def test_no_to_connecting_still_reaches_watch(flow, capsys):
    flow.prepare_ready_through_models()
    flow.preselect_project("dotgap")
    flow.house_rules_done = True
    flow.found_agents = [
        SimpleNamespace(
            name="Claude Code",
            has_entry=False,
            config_path=flow.user_home / ".claude.json",
            start_command="claude",
        )
    ]
    flow.inputs = ["n"]

    assert start_cmd.start_command() == 0
    out = capsys.readouterr().out

    assert "No agent was connected." in out
    assert "`snodo install` connects one later." in out
    assert "Watch it work  step 6 of 6" in out
    assert flow.connect_calls == []
    assert flow.serve_calls


def test_again_forgets_project_and_first_task_only(flow, capsys):
    save_start(
        StartMemory(
            project=str(flow.work / "chosen"),
            starter="dotgap",
            models_checked_at=123.0,
            models_fingerprint="abc123",
            cloud_offer_declined=True,
        )
    )

    assert start_cmd.start_command(again=True, json_output=True) == 0
    capsys.readouterr()
    after = load_start()

    assert after.project is None
    assert after.starter is None
    assert after.models_checked_at == 123.0
    assert after.models_fingerprint == "abc123"
    assert after.cloud_offer_declined is True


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


def _remember_existing_project(flow, remembered: Path) -> None:
    flow.prepare_ready_through_models()
    flow.project_path = remembered
    flow.preselect_project("dotgap")
    flow.house_rules_done = True
    flow.your_agent_done = True
    flow.watch_done = True
    current = load_start()
    save_start(
        replace(
            current,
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

def test_house_rules_asks_for_test_command_and_uses_the_answer(flow, capsys):
    flow.prepare_ready_through_models()
    flow.preselect_project(None)
    flow.house_rules_test_command = None
    flow.house_rules_test_command_editable = True
    flow.inputs = ["pytest -q", "y"]

    assert start_cmd.start_command() == 0
    out = capsys.readouterr().out

    assert "Which command runs your tests? Enter for none." in flow.prompts
    assert "tests (pytest -q)" in out
    assert flow.trust_answers == [True]
    assert flow.set_up_test_commands == ["pytest -q"]
    assert "no tests will run" not in out.lower()


def test_house_rules_enter_for_none_explains_no_tests_will_run(flow, capsys):
    flow.prepare_ready_through_models()
    flow.preselect_project(None)
    flow.house_rules_test_command = None
    flow.house_rules_test_command_editable = True
    flow.inputs = ["", "y"]

    assert start_cmd.start_command() == 0
    out = capsys.readouterr().out

    assert "Which command runs your tests? Enter for none." in flow.prompts
    assert "tests (None)" not in out
    assert "After the code" in out
    assert "tests, acceptance" in " ".join(out.split())
    assert "No tests will run until `test_command` is set in .snodo/protocol.yml." in out
    assert flow.trust_answers == [True]
    assert flow.set_up_test_commands == [None]


def test_house_rules_found_test_command_is_shown_and_nothing_is_asked(flow, capsys):
    flow.prepare_ready_through_models()
    flow.preselect_project(None)
    flow.house_rules_test_command = "pytest"
    flow.house_rules_test_command_editable = True
    flow.inputs = ["y"]

    assert start_cmd.start_command() == 0
    out = capsys.readouterr().out

    assert "Which command runs your tests? Enter for none." not in flow.prompts
    assert "tests (pytest)" in out
    assert flow.set_up_test_commands == [None]


def test_starter_project_never_asks_for_a_test_command(flow, capsys):
    flow.prepare_ready_through_models()
    flow.preselect_project("dotgap")
    flow.house_rules_test_command = "python3 -m unittest"
    flow.house_rules_test_command_editable = False
    flow.inputs = ["y"]

    assert start_cmd.start_command() == 0
    out = capsys.readouterr().out

    assert "Which command runs your tests? Enter for none." not in flow.prompts
    assert "tests (python3 -m unittest)" in out
    assert flow.set_up_test_commands == [None]


def test_house_rules_no_to_trust_after_test_command_writes_nothing(flow, capsys):
    flow.prepare_ready_through_models()
    flow.preselect_project(None)
    flow.house_rules_test_command = None
    flow.house_rules_test_command_editable = True
    flow.inputs = ["pytest -q", "n"]

    assert start_cmd.start_command() == 1
    out = capsys.readouterr().out

    assert "Which command runs your tests? Enter for none." in flow.prompts
    assert flow.trust_answers == [False]
    assert flow.house_rules_done is False
    assert "Nothing was written" in out
    assert not (flow.project_path / ".snodo").exists()


def test_paths_inside_home_are_shown_with_tilde(flow, capsys):
    flow.project_path = flow.user_home / "dotgap"
    flow.prepare_ready_through_models()
    flow.preselect_project(None)
    flow.house_rules_sentence = (
        f"House rules are in place at {flow.project_path / '.snodo' / 'protocol.yml'}."
    )
    flow.your_agent_done = True
    flow.watch_done = True
    flow.inputs = ["y"]

    assert start_cmd.start_command() == 0
    first_out = capsys.readouterr().out

    assert "✓ Project   ~/dotgap" in first_out
    assert "House rules are in place at ~/dotgap/.snodo/protocol.yml." in first_out
    assert str(flow.user_home) not in first_out

    flow.inputs = []
    assert start_cmd.start_command() == 0
    second_out = capsys.readouterr().out

    assert "✓ Project   ~/dotgap" in second_out
    assert "✓ House rules   ~/dotgap/.snodo/protocol.yml" in second_out
    assert str(flow.user_home) not in second_out


def test_cloud_offer_is_in_watch_step_not_numbered_and_dashboard_starts(
    flow, monkeypatch, capsys
):
    flow.prepare_ready_through_models()
    flow.preselect_project("dotgap")
    flow.house_rules_done = True
    flow.your_agent_done = True
    flow.watch_done = True
    current = load_start()
    save_start(replace(current, cloud_offer_declined=False))
    flow.inputs = [""]

    assert start_cmd.start_command() == 0
    out = capsys.readouterr().out
    after = load_start()

    assert "Optional: create a free account and follow your runs from snodo cloud" in out
    assert "https://app.snodo.dev/" in out
    assert "Connect this computer now? [y/N]: " in flow.prompts
    assert "Watch it work  step 6 of 6" not in out
    assert "✓ Watch it work" in out
    assert "snodo cloud is optional: `snodo cloud login`" not in out
    assert after.cloud_offer_declined is True
    assert flow.serve_calls

    flow.inputs = []
    flow.prompts.clear()
    assert start_cmd.start_command() == 0
    second_out = capsys.readouterr().out

    assert "Connect this computer now? [y/N]: " not in flow.prompts
    assert "snodo cloud is optional: `snodo cloud login`" in second_out
    assert len(flow.serve_calls) == 2

def _write_start_config(flow, data):
    import yaml

    flow.home.mkdir(parents=True, exist_ok=True)
    (flow.home / "config.yml").write_text(
        yaml.safe_dump(data, sort_keys=False), encoding="utf-8",
    )
    return flow.home / "config.yml"


def _finish_steps_after_models(flow, monkeypatch, tmp_path):
    from snodo.config import ConfigManager
    from snodo.start.memory import config_fingerprint, load_start

    flow.model_access_done = True
    flow.project_path.mkdir(parents=True, exist_ok=True)
    flow.preselect_project("dotgap")
    flow.house_rules_done = True
    flow.your_agent_done = True
    flow.watch_done = True
    monkeypatch.setattr(models_step, "check_models", _REAL_CHECK_MODELS)
    monkeypatch.setattr("snodo.infrastructure.paths.resolve_project_root", lambda: str(tmp_path))
    monkeypatch.setattr(
        "snodo.model_selection_config.resolve_model_selection",
        lambda root: (None, None),
    )
    monkeypatch.setattr(
        ConfigManager,
        "_provider_for_model",
        staticmethod(lambda model: model.split("/", 1)[0]),
    )
    monkeypatch.setattr(ConfigManager, "provider_uses_oauth", lambda self, provider: False)
    monkeypatch.setattr(
        ConfigManager,
        "resolve_litellm_model",
        staticmethod(lambda model: model),
    )
    monkeypatch.setattr(ConfigManager, "get_key_for_model", lambda self, model: None)
    monkeypatch.setattr("snodo.coders.availability.check_coder_available", lambda name: None)
    original_read_steps = flow.read_steps

    def read_steps(home=None):
        steps = original_read_steps(home)
        memory = load_start()
        if memory.models_checked_at and memory.models_fingerprint == config_fingerprint():
            return [
                replace(
                    step,
                    done=True,
                    fact="writes the code: openai/good; checks the work: openai/good",
                    missing=(),
                    commands=(),
                )
                if step.id == "models"
                else step
                for step in steps
            ]
        return steps

    monkeypatch.setattr(steps_module, "read_steps", read_steps)


def _install_fake_canary(flow, monkeypatch, *, dead=("openai/dead",), good=("openai/good",)):
    from snodo.cli.commands import models_cmd

    calls: list[tuple[str, str]] = []

    def canary(model, completion_fn=None, role="validator"):
        calls.append((role, model))
        if model in dead or "dead" in model:
            raise RuntimeError(
                "turn 1 failed: litellm.PermissionDeniedError: OpenAIException - "
                "The subscription for this API key's workspace has ended."
            )
        if model in good or "good" in model or "fresh" in model:
            return None
        raise RuntimeError("turn 1 failed: provider said no")

    monkeypatch.setattr(models_cmd, "_run_canary_call", canary)
    return calls


def _dead_checking_roles_config(flow):
    return _write_start_config(
        flow,
        {
            "model": "openai/good",
            "providers": {"openai": {"api_key": "sk-good-key-1234567890"}},
            "llm": {
                "coder": {"model": "openai/good"},
                "validator": {"model": "openai/dead"},
                "classifier": {"model": "openai/dead"},
            },
        },
    )


def test_dead_checking_models_are_replaced_together_with_enter(flow, monkeypatch, tmp_path, capsys):
    _finish_steps_after_models(flow, monkeypatch, tmp_path)
    config_file = _dead_checking_roles_config(flow)
    calls = _install_fake_canary(flow, monkeypatch)
    choices = (
        ModelChoice(
            id="openai/new",
            model="openai/new",
            name="New",
            provider="openai",
            tools=True,
        ),
    )
    monkeypatch.setattr(
        models_step, "configured_model_choices", lambda home=None: choices,
    )
    flow.inputs = [""]

    assert start_cmd.start_command() == 0
    out = capsys.readouterr().out
    lines = out.splitlines()

    assert flow.prompts.count("Model that checks and sorts the work [openai/good]: ") == 1
    assert any(
        "openai/dead" in line and "openai/good" in line and "->" in line
        for line in lines
    )
    assert str(config_file) in out
    assert "snodo config validate" not in out
    assert "snodo models --check" not in out
    config = __import__("yaml").safe_load(config_file.read_text(encoding="utf-8"))
    assert config["llm"]["coder"]["model"] == "openai/good"
    assert config["llm"]["validator"]["model"] == "openai/good"
    assert config["llm"]["classifier"]["model"] == "openai/good"
    recheck_roles = {role for role, model in calls[4:] if model == "openai/good"}
    assert "coder" not in recheck_roles
    assert {"validator", "classifier"} <= recheck_roles


def test_the_answering_model_is_also_in_the_provider_list(flow, monkeypatch, tmp_path, capsys):
    _finish_steps_after_models(flow, monkeypatch, tmp_path)
    config_file = _dead_checking_roles_config(flow)
    _install_fake_canary(flow, monkeypatch)

    def listed(home=None):
        logging.getLogger("snodo.infrastructure.model_discovery").warning(
            "gone model discovery failed: refused"
        )
        return tuple(
            ModelChoice(id=name, model=name, name=name, provider="openai", tools=tools)
            for name, tools in (("openai/good", False), ("openai/new", True))
        )

    monkeypatch.setattr(models_step, "configured_model_choices", listed)
    flow.inputs = [""]

    assert start_cmd.start_command() == 0
    captured = capsys.readouterr()

    assert "    1. openai/good  (answered)" in captured.out.splitlines()
    assert captured.out.count("1. openai/good") == 1
    assert "(openai/dead) did not answer" not in captured.out
    assert "discovery failed" not in captured.out + captured.err
    config = __import__("yaml").safe_load(config_file.read_text(encoding="utf-8"))
    assert config["llm"]["validator"]["model"] == "openai/good"
    assert config["llm"]["classifier"]["model"] == "openai/good"


def test_dead_model_can_be_replaced_with_a_typed_name(flow, monkeypatch, tmp_path, capsys):
    _finish_steps_after_models(flow, monkeypatch, tmp_path)
    config_file = _dead_checking_roles_config(flow)
    calls = _install_fake_canary(flow, monkeypatch)
    monkeypatch.setattr(
        models_step, "configured_model_choices", lambda home=None: (),
    )
    flow.inputs = ["custom/fresh"]

    assert start_cmd.start_command() == 0
    out = capsys.readouterr().out
    config = __import__("yaml").safe_load(config_file.read_text(encoding="utf-8"))

    assert config["llm"]["validator"]["model"] == "custom/fresh"
    assert config["llm"]["classifier"]["model"] == "custom/fresh"
    assert any(
        "openai/dead" in line and "custom/fresh" in line and "->" in line
        for line in out.splitlines()
    )
    assert any(model == "custom/fresh" for _role, model in calls)


def test_no_model_answers_offers_the_first_step_again(flow, monkeypatch, tmp_path, capsys):
    from snodo.cli.commands import start_model_access

    _finish_steps_after_models(flow, monkeypatch, tmp_path)
    config_file = _write_start_config(
        flow,
        {
            "model": "openai/dead",
            "providers": {"openai": {"api_key": "sk-dead-key-1234567890"}},
            "llm": {
                "coder": {"model": "openai/dead"},
                "validator": {"model": "openai/dead"},
                "classifier": {"model": "openai/dead"},
                "recon": {"models": ["openai/dead"]},
            },
        },
    )
    before = config_file.read_bytes()
    _install_fake_canary(flow, monkeypatch)
    first_step_calls = []

    def fake_free_models_flow(screen, *, ask, read_secret):
        first_step_calls.append("free")
        return False

    monkeypatch.setattr(
        start_model_access, "free_models_flow", fake_free_models_flow,
    )
    flow.inputs = [""]

    assert start_cmd.start_command() == 1
    out = capsys.readouterr().out

    assert first_step_calls == ["free"]
    assert "No model answered. Set up model access again." in out
    assert "1. Free models, with your own free key from NVIDIA or OpenRouter" in out
    assert "2. My own API key for another provider" in out
    assert "snodo models --check" in out
    assert config_file.read_bytes() == before


def test_ctrl_c_at_the_model_question_changes_nothing(flow, monkeypatch, tmp_path, capsys):
    _finish_steps_after_models(flow, monkeypatch, tmp_path)
    config_file = _dead_checking_roles_config(flow)
    before = config_file.read_bytes()
    _install_fake_canary(flow, monkeypatch)
    monkeypatch.setattr(
        models_step, "configured_model_choices", lambda home=None: (),
    )

    def interrupt(prompt=""):
        raise KeyboardInterrupt

    monkeypatch.setattr("builtins.input", interrupt)

    assert start_cmd.start_command() == 1
    out = capsys.readouterr().out

    assert config_file.read_bytes() == before
    assert "No model was changed." in out
    assert "snodo models --check" in out


def test_empty_answer_without_a_default_changes_nothing(flow, monkeypatch, tmp_path, capsys):
    _finish_steps_after_models(flow, monkeypatch, tmp_path)
    config_file = _write_start_config(
        flow,
        {
            "model": "openai/good",
            "providers": {"openai": {"api_key": "sk-good-key-1234567890"}},
            "llm": {
                "coder": {"model": "openai/dead"},
                "validator": {"model": "openai/dead"},
                "classifier": {"model": "openai/good"},
                "recon": {"models": ["openai/dead"]},
            },
        },
    )
    before = config_file.read_bytes()
    from snodo.cli.commands import models_cmd

    def canary(model, completion_fn=None, role="validator"):
        if "dead" in model or role == "coder":
            raise RuntimeError("provider said no")
        return None

    monkeypatch.setattr(models_cmd, "_run_canary_call", canary)
    monkeypatch.setattr(
        models_step, "configured_model_choices", lambda home=None: (),
    )
    monkeypatch.setattr(models_step, "_supports_tools", lambda model: False)
    flow.inputs = [""]

    assert start_cmd.start_command() == 1
    out = capsys.readouterr().out

    assert config_file.read_bytes() == before
    assert "Model that writes the code: " in flow.prompts
    assert "No model was changed." in out
    assert "snodo models --check" in out


def test_invalid_config_shows_finding_and_writes_nothing(flow, monkeypatch, tmp_path, capsys):
    _finish_steps_after_models(flow, monkeypatch, tmp_path)
    config_file = _write_start_config(
        flow,
        {
            "model": "openai/good",
            "unexpected": True,
            "providers": {"openai": {"api_key": "sk-good-key-1234567890"}},
            "llm": {
                "coder": {"model": "openai/good"},
                "validator": {"model": "openai/dead"},
                "classifier": {"model": "openai/dead"},
            },
        },
    )
    before = config_file.read_bytes()
    flow.inputs = []

    assert start_cmd.start_command() == 1
    out = capsys.readouterr().out

    assert flow.prompts == []
    assert config_file.read_bytes() == before
    assert "The config is not valid." in out
    assert "unexpected" in out
    assert "Unknown configuration key." in out


def test_json_with_dead_models_asks_nothing_and_changes_nothing(flow, monkeypatch, tmp_path, capsys):
    config_file = _dead_checking_roles_config(flow)
    before = config_file.read_bytes()
    flow.model_access_done = True
    flow.inputs = []

    assert start_cmd.start_command(json_output=True) == 0
    out = capsys.readouterr().out
    payload = json.loads(out)

    assert payload["schema"] == "snodo.start.v1"
    assert flow.prompts == []
    assert config_file.read_bytes() == before
