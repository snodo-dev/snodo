"""OpenCode CLI coder adapter — shells `opencode run` on the host.

FILE: snodo/coders/opencode_cli_adapter.py

Runs opencode directly on the host machine via SubprocessCoderAdapter.
"""

import json
import os
import re
import subprocess
from pathlib import Path
from types import MappingProxyType
from typing import Any, List, Optional

from snodo.coders.base import CoderTimeoutError, CoderUnavailableError
from snodo.coders.subprocess_adapter import SubprocessCoderAdapter
from snodo.config import ConfigManager, DEFAULT_CLOUD_MODELS_URL
from snodo.infrastructure.config import REASONING_EFFORT_LEVELS
from snodo.paths import subprocess_env_for_coder


_REASONING_EFFORT_LEVELS = frozenset(REASONING_EFFORT_LEVELS)


def _split_model_reasoning_effort(model: str) -> tuple[str, Optional[str]]:
    """Split opencode's optional ``#level`` model suffix.

    Only the five snodo reasoning levels are interpreted as a variant. Other
    hashes remain part of the model name rather than being silently discarded.
    """
    base, separator, level = model.rpartition("#")
    if separator and base and level in _REASONING_EFFORT_LEVELS:
        return base, level
    return model, None


def _model_and_reasoning_effort(
    model: str, reasoning_effort: Optional[str],
) -> tuple[str, Optional[str], bool]:
    """Return the launch model, effective level, and whether the model named it.

    A level written by the operator after ``#`` belongs to that model and wins
    over the coder-wide setting. The configured model itself is never changed.
    """
    base, model_level = _split_model_reasoning_effort(model)
    return base, model_level or reasoning_effort, model_level is not None


class OpenCodeCLI1Adapter:
    """OpenCode 1.x launch contract."""

    @staticmethod
    def build_launch_argv(
        prompt: str, project_root: str, model: str,
        reasoning_effort: Optional[str] = None,
    ) -> List[str]:
        argv = ["opencode", "run", "--format", "json", "--dir", project_root, "--dangerously-skip-permissions", prompt]
        base_model, level, _ = _model_and_reasoning_effort(model, reasoning_effort)
        if model:
            # 1.x selects a variant with a separate option, not a model suffix.
            argv.extend(["-m", base_model if level else model])
            if level:
                argv.extend(["--variant", level])
        return argv


class OpenCodeCLI2Adapter:
    """OpenCode 2.x launch contract."""

    @staticmethod
    def build_launch_argv(
        prompt: str, project_root: str, model: str,
        reasoning_effort: Optional[str] = None,
    ) -> List[str]:
        argv = ["opencode", "run", "--format", "json", "--standalone", "--auto", prompt]
        if model:
            base_model, level, model_has_level = _model_and_reasoning_effort(
                model, reasoning_effort,
            )
            if level and not model_has_level and "#" not in model:
                model = f"{base_model}#{level}"
            argv.extend(["-m", model])
        return argv


OPENCODE_CLI_ADAPTERS = {1: OpenCodeCLI1Adapter, 2: OpenCodeCLI2Adapter}

# OpenCode 2.x exposes session relocation and worktree creation as built-in
# tools. Deny them per process for every dispatched task run. Nested mapping
# proxies keep callers from mutating the shared declaration.
OPENCODE_TASK_CONFINEMENT = MappingProxyType({
    "permission": MappingProxyType({"edit": "deny"}),
    "tools": MappingProxyType({"session_move": False, "worktree_create": False}),
})


class OpenCodeCLIAdapter(SubprocessCoderAdapter):
    """Coder adapter backed by the host ``opencode run`` CLI."""

    coder_name: str = "opencode-cli"
    binary: str = "opencode"
    model_prefix: str = "opencode-cli/"
    honoured_settings = SubprocessCoderAdapter.honoured_settings | frozenset(
        {"reasoning_effort"}
    )
    install_hint: str = (
        "Install opencode: curl -fsSL https://opencode.ai/install | bash"
    )

    def __init__(self, *args: Any, **kwargs: Any):
        super().__init__(*args, **kwargs)
        if self.reasoning_effort is not None and not self._bare_model():
            # Without an opencode model there is no provider/model variant to
            # attach the level to; report the setting as inert at selection.
            self.honoured_settings = SubprocessCoderAdapter.honoured_settings
        self.last_usage: dict[str, Optional[int | float | str]] = self._empty_usage()
        self._last_tool_line: Optional[str] = None
        self._tool_line_count = 0
        self._processed_output_lines = 0
        self._parsed_returned_stdout = False
        self._provider_error_events: list[str] = []

    @staticmethod
    def _empty_usage() -> dict[str, Optional[int | float | str]]:
        return {
            "input_tokens": None,
            "output_tokens": None,
            "reasoning_tokens": None,
            "cache_read_tokens": None,
            "cache_write_tokens": None,
            "cost": None,
            "served_model": None,
            "provider": None,
        }

    def run_prompt(
        self, prompt: str, directory: str | Path, timeout_seconds: int = 30,
    ) -> subprocess.CompletedProcess:
        """Run one raw prompt in an explicit directory, without task bookkeeping."""
        project_root = str(Path(directory))
        argv = self._build_argv(prompt, project_root, self._bare_model())
        previous_timeout = self.timeout_seconds
        self.timeout_seconds = timeout_seconds
        try:
            return self._run_subprocess(argv, project_root)
        except FileNotFoundError as exc:
            raise CoderUnavailableError(
                self.binary, self.install_hint, search_path=os.environ.get("PATH", ""),
            ) from exc
        except subprocess.TimeoutExpired as exc:
            raise CoderTimeoutError(
                f"{self.binary} run timed out after {timeout_seconds}s",
                timeout_seconds=timeout_seconds, timeout_limit="wall_clock",
            ) from exc
        finally:
            self.timeout_seconds = previous_timeout

    def _reported_cli_version(self) -> str:
        from snodo.coders.availability import read_binary_version
        return read_binary_version(self._resolve_binary_path(), self.version_args)

    def _cli_major_version(self) -> int:
        """Return the host opencode major, defaulting to 1 if unreadable."""
        reported = self._reported_cli_version()
        match = re.search(r"(\d+)\.\d+", reported)
        return int(match.group(1)) if match else 1

    def _build_argv(self, prompt: str, project_root: str, model: str) -> List[str]:
        major = self._cli_major_version()
        adapter = OPENCODE_CLI_ADAPTERS.get(major)
        if adapter is None:
            raise CoderUnavailableError(
                self.coder_name,
                message=f"OpenCode CLI version {self._reported_cli_version()} is unsupported; supported majors: 1, 2",
            )
        if self.reasoning_effort is None:
            return adapter.build_launch_argv(prompt, project_root, model)
        return adapter.build_launch_argv(
            prompt, project_root, model, self.reasoning_effort,
        )

    def _reported_cli_version(self) -> str:
        from snodo.coders.availability import read_binary_version
        return read_binary_version(self._resolve_binary_path(), self.version_args)

    def _subprocess_env(self) -> dict[str, str]:
        env = subprocess_env_for_coder()
        try:
            existing = json.loads(env.get("OPENCODE_CONFIG_CONTENT", "{}"))
        except (TypeError, ValueError):
            existing = {}
        if not isinstance(existing, dict):
            existing = {}
        for key, rules in OPENCODE_TASK_CONFINEMENT.items():
            prior = existing.get(key)
            existing[key] = {**(prior if isinstance(prior, dict) else {}), **rules}
        env["OPENCODE_CONFIG_CONTENT"] = json.dumps(existing)
        if not self.model.startswith("opencode-cli/snodo-cloud/"):
            self._merge_reasoning_effort_variant(env)
            return env

        # Importing the foundation capability registers the OAuth resolver with
        # ConfigManager; resolving here refreshes OAuth when needed and safely
        # falls back to a configured API key.
        from snodo.infrastructure import cloud_credentials  # noqa: F401

        manager = ConfigManager()
        model = self.model.removeprefix("opencode-cli/")
        credential_model, _ = _split_model_reasoning_effort(model)
        credential = manager.get_key_for_model(credential_model)
        if not credential:
            raise ValueError("Snodo Cloud credentials unavailable; run snodo cloud login")
        config = manager.load()
        cloud = config.get("cloud", {}) if isinstance(config, dict) else {}
        base_url = cloud.get("models_url") if isinstance(cloud, dict) else None
        base_url = base_url.strip() if isinstance(base_url, str) and base_url.strip() else DEFAULT_CLOUD_MODELS_URL
        model_id = credential_model.removeprefix("snodo-cloud/")
        cloud_config = json.loads(env["OPENCODE_CONFIG_CONTENT"])
        providers = cloud_config.get("provider")
        if not isinstance(providers, dict):
            providers = {}
        providers["snodo-cloud"] = {
            "npm": "@ai-sdk/openai-compatible",
            "name": "Snodo Cloud",
            "options": {"baseURL": base_url, "apiKey": credential},
            "models": {model_id: {"name": model_id}},
        }
        cloud_config["provider"] = providers
        env["OPENCODE_CONFIG_CONTENT"] = json.dumps(cloud_config)
        self._merge_reasoning_effort_variant(env)
        return env

    def _merge_reasoning_effort_variant(self, env: dict[str, str]) -> None:
        """Merge the effective model variant into opencode's inline config.

        OpenCode 2.x needs a configured variant for ``max`` and ``none``;
        ``low``, ``medium`` and ``high`` are handled by the model suffix (or
        1.x's ``--variant`` option) without changing the inline config. The
        existing inline configuration is merged, never replaced wholesale and
        never written to a user configuration file.
        """
        model = self._bare_model()
        base_model, level, _ = _model_and_reasoning_effort(
            model, self.reasoning_effort,
        )
        if level not in {"max", "none"} or not base_model or "/" not in base_model:
            return
        provider_id, model_id = base_model.split("/", 1)
        if not provider_id or not model_id:
            return

        config = json.loads(env["OPENCODE_CONFIG_CONTENT"])
        providers = config.get("provider")
        if not isinstance(providers, dict):
            providers = {}
            config["provider"] = providers
        provider = providers.get(provider_id)
        if not isinstance(provider, dict):
            provider = {}
            providers[provider_id] = provider
        models = provider.get("models")
        if not isinstance(models, dict):
            models = {}
            provider["models"] = models
        model_config = models.get(model_id)
        if not isinstance(model_config, dict):
            model_config = {}
            models[model_id] = model_config
        variants = model_config.get("variants")
        if not isinstance(variants, dict):
            variants = {}
            model_config["variants"] = variants
        variant = variants.get(level)
        if not isinstance(variant, dict):
            variant = {}
            variants[level] = variant
        variant["reasoningEffort"] = level
        env["OPENCODE_CONFIG_CONTENT"] = json.dumps(config)

    def _begin_subprocess_run(self) -> None:
        self.last_usage = self._empty_usage()
        self._last_tool_line = None
        self._tool_line_count = 0
        self._processed_output_lines = 0
        self._parsed_returned_stdout = False
        self._provider_error_events = []

    def _finish_tool_line_run(self) -> str:
        count_line = f"  (x{self._tool_line_count})" if self._tool_line_count > 1 else ""
        self._last_tool_line = None
        self._tool_line_count = 0
        return count_line

    @classmethod
    def _provider_and_model(cls, event: dict) -> tuple[Optional[str], Optional[str]]:
        """Extract the provider and model an event reports serving the run."""
        provider: Optional[str] = None
        model: Optional[str] = None

        def read(obj: Any, depth: int = 0) -> None:
            nonlocal provider, model
            if not isinstance(obj, dict) or depth > 5 or obj.get("role") == "user":
                return
            for key in ("providerID", "providerId", "provider_id", "provider"):
                value = obj.get(key)
                if isinstance(value, str) and value.strip():
                    provider = value.strip()
            for key in ("modelID", "modelId", "model_id", "served_model", "model"):
                value = obj.get(key)
                if isinstance(value, str) and value.strip():
                    model = value.strip()
                elif isinstance(value, dict):
                    read_model_ref(value)
            for key in ("part", "info", "properties", "message"):
                value = obj.get(key)
                if isinstance(value, dict):
                    read(value, depth + 1)

        def read_model_ref(ref: dict) -> None:
            nonlocal provider, model
            for key in ("providerID", "providerId", "provider_id", "provider"):
                value = ref.get(key)
                if isinstance(value, str) and value.strip():
                    provider = value.strip()
            for key in ("modelID", "modelId", "model_id", "served_model", "model", "id"):
                value = ref.get(key)
                if isinstance(value, str) and value.strip():
                    model = value.strip()

        read(event)
        return provider, model

    def _observe_event(self, event: dict) -> None:
        """Collect the served model and provider from one structured event."""
        provider, model = self._provider_and_model(event)
        if model:
            self.last_usage["served_model"] = model
        if provider:
            self.last_usage["provider"] = provider

    def _process_output_line(self, line: str) -> str:
        """Collect JSON usage events and turn event lines into readable output."""
        self._processed_output_lines += 1
        try:
            event = json.loads(line)
        except (TypeError, ValueError):
            rendered = line.rstrip("\n")
            prefix = self._finish_tool_line_run()
            return f"{prefix}\n{rendered}" if prefix else rendered
        if not isinstance(event, dict):
            rendered = line.rstrip("\n")
            prefix = self._finish_tool_line_run()
            return f"{prefix}\n{rendered}" if prefix else rendered

        self._observe_event(event)
        if event.get("type") in {"tool", "tool_use"}:
            part = event.get("part") or {}
            tool = part.get("tool", "tool")
            state = part.get("state") or {}
            title = state.get("title") or state.get("status") or ""
            rendered = f"[{tool}] {title}".rstrip()
            if rendered == self._last_tool_line:
                self._tool_line_count += 1
                return ""
            prefix = self._finish_tool_line_run()
            self._last_tool_line = rendered
            self._tool_line_count = 1
            return f"{prefix}\n{rendered}" if prefix else rendered

        prefix = self._finish_tool_line_run()
        rendered = ""
        if event.get("type") == "step_finish":
            part = event.get("part") or event
            tokens = part.get("tokens") or {}
            values = {
                "input_tokens": tokens.get("input"),
                "output_tokens": tokens.get("output"),
                "reasoning_tokens": tokens.get("reasoning"),
                "cache_read_tokens": (tokens.get("cache") or {}).get("read"),
                "cache_write_tokens": (tokens.get("cache") or {}).get("write"),
                "cost": part.get("cost"),
            }
            for key, value in values.items():
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    self.last_usage[key] = (self.last_usage[key] or 0) + value
        else:
            part = event.get("part") or {}
            if event.get("type") == "text":
                rendered = str(part.get("text", ""))
            elif event.get("type") == "error":
                rendered = self._error_text(event)
            else:
                rendered = str(event.get("text", ""))
        return f"{prefix}\n{rendered}" if prefix and rendered else (prefix or rendered)

    def _line_reports_lost_connection(self, line: str) -> bool:
        """Return whether one raw OpenCode event reports a transport error.

        Only a structured error event whose message starts with ``Transport:``
        counts: error text quoted inside a text event, a plain line, or an
        error event with another message (usage limit, cancellation, websocket
        close) keeps the normal silence handling.
        """
        try:
            event = json.loads(line)
        except (TypeError, ValueError):
            return False
        if not isinstance(event, dict) or event.get("type") != "error":
            return False
        error = event.get("error")
        if not isinstance(error, dict):
            return False
        message = error.get("message")
        return isinstance(message, str) and message.startswith("Transport:")

    @staticmethod
    def _error_text(event: dict) -> str:
        """Render an opencode 2.x error event as one readable line."""
        error = event.get("error") or {}
        if isinstance(error, dict):
            message = error.get("message") or error.get("type") or ""
        else:
            message = str(error)
        return f"[error] {message}".rstrip()

    def _observe_provider_line(self, line: str) -> None:
        try:
            event = json.loads(line)
        except (TypeError, ValueError):
            return
        if isinstance(event, dict) and event.get("type") == "error":
            self._provider_error_events.append(self._error_text(event))

    def _provider_failure_report(self, stdout: str, stderr: str) -> str:
        """Only OpenCode error events are program-reported failures."""
        if self._provider_error_events:
            return self._provider_error_events[-1]
        # Also support subprocess implementations that return buffered output
        # without using the streaming readers. Real runs observe both pipes in
        # reader order above.
        report = ""
        for line in (stdout + "\n" + stderr).splitlines():
            try:
                event = json.loads(line)
            except (TypeError, ValueError):
                continue
            if isinstance(event, dict) and event.get("type") == "error":
                report = self._error_text(event)
        return report

    def _format_output_tail_stdout(self, stdout: str) -> str:
        """Replace structured stream events with their human-readable text."""
        # A test or alternate invocation seam may return the completed output
        # without streaming it through _process_output_line. Observe those
        # events once so usage and served-model attribution still see them.
        if (
            self._processed_output_lines == 0
            and not self._parsed_returned_stdout
            and stdout.strip()
        ):
            self._parsed_returned_stdout = True
            for line in stdout.splitlines():
                try:
                    event = json.loads(line)
                except (TypeError, ValueError):
                    continue
                if not isinstance(event, dict):
                    continue
                self._observe_event(event)
        rendered = []
        last_tool_line: Optional[str] = None
        tool_line_count = 0

        def flush_tool_count() -> None:
            nonlocal last_tool_line, tool_line_count
            if last_tool_line is not None and tool_line_count > 1:
                rendered[-1] = f"{last_tool_line} (x{tool_line_count})"
            last_tool_line = None
            tool_line_count = 0

        for line in stdout.splitlines():
            try:
                event = json.loads(line)
            except (TypeError, ValueError):
                flush_tool_count()
                rendered.append(line)
                continue
            if not isinstance(event, dict):
                flush_tool_count()
                rendered.append(line)
                continue
            part = event.get("part") or {}
            if event.get("type") == "text":
                flush_tool_count()
                text = part.get("text")
                if text:
                    rendered.append(str(text))
            elif event.get("type") in {"tool", "tool_use"}:
                tool = part.get("tool", "tool")
                state = part.get("state") or {}
                title = state.get("title") or state.get("status") or ""
                tool_line = f"[{tool}] {title}".rstrip()
                if tool_line == last_tool_line:
                    tool_line_count += 1
                else:
                    flush_tool_count()
                    rendered.append(tool_line)
                    last_tool_line = tool_line
                    tool_line_count = 1
            elif event.get("type") == "error":
                flush_tool_count()
                rendered.append(self._error_text(event))
            elif event.get("type") not in {"step_finish"}:
                flush_tool_count()
                text = event.get("text")
                if text:
                    rendered.append(str(text))
        flush_tool_count()
        return "\n".join(rendered)
