"""Glue for the getting-started Your agent step.

The existing MCP installer in ``snodo.mcp.installer`` already knows which
agents are on the computer, writes this project's entries into their configs
and lists what is there. This module turns that work into plain data for the
guide: the agents that were found, the result of connecting the ones the
person chose, and the words to say to an agent once it is connected.

Every function returns data. None prints or asks a question, and the caller
asks the person before anything is connected.
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Iterator

import yaml

from snodo.compiler.models import Protocol
from snodo.mcp import installer
from snodo.start.memory import load_start
from snodo.start.starters import StarterError, get_starter, list_starters

__all__ = [
    "Agent",
    "AgentConnection",
    "AgentText",
    "AgentStepError",
    "ConnectResult",
    "agent_text",
    "connect_agents",
    "find_agents",
    "second_agent_text",
    "start_command",
]

#: How to start the agents that run in a terminal.  Only the names that the
#: installer detects are handled; there is no separate list of agents here.
_TERMINAL_PROGRAMS = {
    "Claude Code": "claude",
    "Codex / ChatGPT desktop": "codex",
    "Gemini CLI": "gemini",
    "GitHub Copilot CLI": "copilot",
}

_OWN_TASK_PLACEHOLDER = "<what you want>"
_GUIDE_HEADER = (
    "Read the snodo guide (call the `guide` tool), then dispatch this task "
    "with snodo:"
)


class AgentStepError(ValueError):
    """The project's protocol could not be read for the agent step."""


@dataclass(frozen=True)
class Agent:
    """One agent found on the computer and whether it knows this project."""

    name: str
    has_entry: bool
    config_path: Path
    start_command: str | None = None

    @property
    def connected(self) -> bool:
        """Whether this agent already has an entry for this project."""
        return self.has_entry

    @property
    def connected_before(self) -> bool:
        """Alias for :attr:`connected`."""
        return self.has_entry

    @property
    def entry_for_project(self) -> bool:
        """Alias for :attr:`has_entry`."""
        return self.has_entry

    @property
    def has_project_entry(self) -> bool:
        """Alias for :attr:`has_entry`."""
        return self.has_entry

    @property
    def is_connected(self) -> bool:
        """Alias for :attr:`connected`."""
        return self.has_entry

    @property
    def path(self) -> str:
        """The agent's config path as plain text."""
        return str(self.config_path)

    @property
    def command(self) -> str | None:
        """The terminal command that starts this agent, when available."""
        return self.start_command


@dataclass(frozen=True)
class AgentConnection:
    """What happened while connecting one agent."""

    name: str
    config_path: Path
    connected: bool = False
    connected_before: bool = False
    left_alone: bool = False
    start_command: str | None = None

    @property
    def already_connected(self) -> bool:
        """Whether the agent already had this project's entry before."""
        return self.connected_before

    @property
    def was_connected(self) -> bool:
        """Alias for :attr:`connected_before`."""
        return self.connected_before

    @property
    def existing(self) -> bool:
        """Alias for :attr:`connected_before`."""
        return self.connected_before

    @property
    def skipped(self) -> bool:
        """Whether the config could not be read and was left alone."""
        return self.left_alone

    @property
    def needs_restart(self) -> bool:
        """Whether the agent must be started again to see the entry."""
        return self.connected or self.connected_before

    @property
    def restart(self) -> bool:
        """Alias for :attr:`needs_restart`."""
        return self.needs_restart

    @property
    def path(self) -> str:
        """The agent's config path as plain text."""
        return str(self.config_path)

    @property
    def status(self) -> str:
        """A short machine word for what happened to this agent."""
        if self.connected:
            return "connected"
        if self.connected_before:
            return "connected_before"
        return "left_alone"

    @property
    def command(self) -> str | None:
        """The terminal command that starts this agent, when available."""
        return self.start_command


@dataclass(frozen=True)
class ConnectResult:
    """The result of connecting the chosen agents."""

    agents: tuple[AgentConnection, ...] = ()
    restart: tuple[str, ...] = ()

    @property
    def connections(self) -> tuple[AgentConnection, ...]:
        """Alias for :attr:`agents`."""
        return self.agents

    @property
    def results(self) -> tuple[AgentConnection, ...]:
        """Alias for :attr:`agents`."""
        return self.agents

    @property
    def restart_names(self) -> tuple[str, ...]:
        """The agents that have to be started again."""
        return self.restart

    @property
    def restart_agents(self) -> tuple[str, ...]:
        """Alias for :attr:`restart`."""
        return self.restart

    @property
    def to_restart(self) -> tuple[str, ...]:
        """Alias for :attr:`restart`."""
        return self.restart

    @property
    def left_alone(self) -> tuple[AgentConnection, ...]:
        """The agents whose config could not be read."""
        return tuple(agent for agent in self.agents if agent.left_alone)

    def __iter__(self) -> Iterator[AgentConnection]:
        return iter(self.agents)

    def __len__(self) -> int:
        return len(self.agents)

    def __getitem__(self, index: int) -> AgentConnection:
        return self.agents[index]


class AgentText(str):
    """The words to say to an agent, with its task and decision kept beside it."""

    def __new__(
        cls,
        text: str,
        *,
        task: str = "",
        against_decision: str | None = None,
        second: bool = False,
    ) -> "AgentText":
        value = super().__new__(cls, text)
        value._task = task
        value._against_decision = against_decision or None
        value._second = bool(second)
        return value

    @property
    def text(self) -> str:
        """The text as a plain string."""
        return str(self)

    @property
    def words(self) -> str:
        """Alias for :attr:`text`."""
        return str(self)

    @property
    def prompt(self) -> str:
        """Alias for :attr:`text`."""
        return str(self)

    @property
    def task(self) -> str:
        """The task words inside this text."""
        return self._task

    @property
    def against_decision(self) -> str | None:
        """The written decision the second task goes against, if any."""
        return self._against_decision

    @property
    def decision(self) -> str | None:
        """Alias for :attr:`against_decision`."""
        return self._against_decision

    @property
    def second(self) -> bool:
        """Whether this is the second task for a starter project."""
        return self._second


@dataclass(frozen=True)
class _ProjectInfo:
    root: Path
    protocol_path: Path
    project_name: str
    protocol: Protocol | None

    @property
    def entry_names(self) -> set[str]:
        if self.protocol is None:
            return set()
        return {
            f"snodo-{self.project_name}-{mode.mode_id}"
            for mode in self.protocol.modes
        }


def _same_path(value: Any, project: Path) -> bool:
    if not isinstance(value, (str, Path)) or not str(value).strip():
        return False
    try:
        return Path(value).expanduser().resolve() == project.resolve()
    except (OSError, RuntimeError):
        return Path(value).expanduser() == project


def _protocol_from_file(path: Path) -> Protocol | None:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, yaml.YAMLError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    try:
        return Protocol(**data)
    except Exception:
        return None


def _project_info(
    project: str | Path | None,
    *,
    protocol: Protocol | None = None,
    protocol_path: str | Path | None = None,
    project_name: str | None = None,
    strict: bool = False,
) -> _ProjectInfo:
    if protocol is None and isinstance(project, Protocol):
        protocol = project
        project = None
    if project is not None and not isinstance(project, (str, Path)):
        # A ProjectChoice or StartMemory shaped object may be passed along.
        path = getattr(project, "path", None) or getattr(project, "project", None)
        if path is not None:
            project = path
    path = Path(protocol_path).expanduser() if protocol_path is not None else None
    if path is None and project is not None:
        candidate = Path(project).expanduser()
        if candidate.name in ("protocol.yml", "protocol.yaml") or (
            candidate.is_file() and candidate.suffix in (".yml", ".yaml")
        ):
            path = candidate
        else:
            path = candidate / ".snodo" / "protocol.yml"
    if path is None:
        raise AgentStepError("A project or protocol path is needed.")
    try:
        resolved_protocol = path.resolve()
    except (OSError, RuntimeError):
        resolved_protocol = path
    parent = resolved_protocol.parent
    root = parent.parent if parent.name == ".snodo" else parent
    name = project_name or installer.derive_project_name(str(resolved_protocol))
    if protocol is None:
        protocol = _protocol_from_file(resolved_protocol)
    if protocol is None and strict:
        raise AgentStepError(f"The project has no readable protocol at {resolved_protocol}.")
    return _ProjectInfo(
        root=root,
        protocol_path=resolved_protocol,
        project_name=name,
        protocol=protocol,
    )


# The installer functions stay reachable through this module so callers and
# tests can replace them, while the default always uses the installer's list.
client_targets = installer.client_targets
install_clients = installer.install_clients
mutate_clients = installer.mutate_clients
_ORIGINAL_CLIENT_TARGETS = installer.client_targets
_ORIGINAL_INSTALL_CLIENTS = installer.install_clients
_ORIGINAL_MUTATE_CLIENTS = installer.mutate_clients


def _found_targets() -> list[installer.ClientTarget]:
    if client_targets is not _ORIGINAL_CLIENT_TARGETS:
        return client_targets()
    return installer.client_targets()


def _install_found(
    protocol: Protocol,
    protocol_path: str,
    project_name: str,
    targets: list[installer.ClientTarget],
):
    if install_clients is not _ORIGINAL_INSTALL_CLIENTS:
        return install_clients(protocol, protocol_path, project_name, targets)
    return installer.install_clients(protocol, protocol_path, project_name, targets)


def _list_found(targets: list[installer.ClientTarget]):
    if mutate_clients is not _ORIGINAL_MUTATE_CLIENTS:
        return mutate_clients("list", targets=targets)
    return installer.mutate_clients("list", targets=targets)


def _audit_global(event_type: str, data: dict[str, Any]) -> None:
    from snodo.cli.commands.install_cmd import _audit_global as record

    record(event_type, data)


def start_command(agent_name: str) -> str | None:
    """Return the terminal command that starts *agent_name*, when it is on PATH.

    Only agents that run in a terminal have a command.  The program is looked
    up with :func:`shutil.which`; when it is absent the result is ``None``.
    """
    program = _TERMINAL_PROGRAMS.get(agent_name)
    if program is None and agent_name in _TERMINAL_PROGRAMS.values():
        program = agent_name
    if not program or shutil.which(program) is None:
        return None
    return program


def _project_has_entry(
    target: installer.ClientTarget,
    info: _ProjectInfo,
) -> bool:
    try:
        listed = _list_found([target])
    except Exception:
        listed = []
    entries = listed[0][1] if listed else []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        if entry.get("entry_name") in info.entry_names:
            return True
        if _same_path(entry.get("project_path"), info.root):
            return True
    expected = info.entry_names
    if expected:
        try:
            config = installer._read_target(target)
        except Exception:
            return False
        servers = config.get(target.servers_key, {})
        if isinstance(servers, dict) and any(name in servers for name in expected):
            return True
    return False


def find_agents(
    project: str | Path | Protocol | None = None,
    protocol_path: str | Path | None = None,
    project_name: str | None = None,
    *,
    protocol: Protocol | None = None,
    targets: list[installer.ClientTarget] | None = None,
    home: str | Path | None = None,
) -> list[Agent]:
    """Return the agents found on this computer for *project*.

    Each result carries the agent's name, whether it already has an entry for
    this project, its config path and, for terminal agents whose program is on
    the PATH, the command that starts it.  No config or folder is created.
    """
    info = _project_info(
        project,
        protocol=protocol,
        protocol_path=protocol_path,
        project_name=project_name,
    )
    found = targets if targets is not None else _found_targets()
    agents: list[Agent] = []
    for target in found:
        agents.append(
            Agent(
                name=target.name,
                has_entry=_project_has_entry(target, info),
                config_path=target.config_path,
                start_command=start_command(target.name),
            )
        )
    return agents


def _record_install(
    info: _ProjectInfo,
    connections: list[AgentConnection],
) -> None:
    successful = [item for item in connections if not item.left_alone]
    if not successful:
        return
    data = {
        "modes": len(info.protocol.modes) if info.protocol is not None else 0,
        "config_paths": [str(item.config_path) for item in successful],
        "project_name": info.project_name,
    }
    _audit_global("install_registered", data)


def connect_agents(
    project: str | Path | Protocol | None = None,
    names: Iterable[str] | str | None = None,
    *extra: Any,
    protocol: Protocol | None = None,
    protocol_path: str | Path | None = None,
    project_name: str | None = None,
    targets: list[installer.ClientTarget] | None = None,
    home: str | Path | None = None,
) -> ConnectResult:
    """Connect the named agents that are found on this computer.

    Only found agents whose names were given are passed to the installer.  An
    agent whose config cannot be read is left alone, byte for byte, and the
    result names it as such.  The returned result also carries the names of
    the agents that have to be started again.
    """
    if isinstance(project, Protocol) or (
        project is not None and hasattr(project, "modes") and not isinstance(project, (str, Path))
    ):
        protocol = project
        project = None
        if extra:
            protocol_path = names
            project_name = extra[0]
            names = extra[1] if len(extra) > 1 else None
    elif isinstance(project, (str, Path)) and str(project).endswith((".yml", ".yaml")):
        if isinstance(names, str) and extra:
            protocol_path = project
            project_name = names
            names = extra[0]
        else:
            protocol_path = project
            project = None
    if isinstance(names, str):
        names = [names]
    info = _project_info(
        project,
        protocol=protocol,
        protocol_path=protocol_path,
        project_name=project_name,
        strict=True,
    )
    found = targets if targets is not None else _found_targets()
    wanted = None if names is None else {str(name) for name in names}
    selected = [
        target
        for target in found
        if wanted is None or target.name in wanted
    ]
    if not selected:
        return ConnectResult()

    results = _install_found(
        info.protocol,
        str(info.protocol_path),
        info.project_name,
        selected,
    )
    connections: list[AgentConnection] = []
    for target, added, updated in results:
        if added:
            connected = AgentConnection(
                name=target.name,
                config_path=target.config_path,
                connected=True,
                start_command=start_command(target.name),
            )
        elif updated:
            connected = AgentConnection(
                name=target.name,
                config_path=target.config_path,
                connected_before=True,
                start_command=start_command(target.name),
            )
        else:
            connected = AgentConnection(
                name=target.name,
                config_path=target.config_path,
                left_alone=True,
                start_command=start_command(target.name),
            )
        connections.append(connected)

    restart = tuple(item.name for item in connections if item.needs_restart)
    _record_install(info, connections)
    return ConnectResult(agents=tuple(connections), restart=restart)


def _starter_id(
    project: str | Path | None,
    starter: str | None,
    home: str | Path | None,
) -> str | None:
    starter_ids = {item.id for item in list_starters()}
    if isinstance(project, str) and project in starter_ids:
        if not Path(project).expanduser().exists():
            starter = starter or project
            project = None
    elif project is not None and not isinstance(project, (str, Path)):
        choice_starter = getattr(project, "starter", None)
        if starter is None and isinstance(choice_starter, str) and choice_starter:
            starter = choice_starter
        path = getattr(project, "path", None) or getattr(project, "project", None)
        if path is not None:
            project = path
    if starter is not None:
        text = str(starter).strip()
        if not text or text.lower() in ("own", "mine", "none"):
            return None
        return text
    memory = load_start(home)
    if not memory.starter:
        return None
    if project is None or memory.project is None:
        return memory.starter
    try:
        remembered = Path(memory.project).expanduser().resolve()
        current = Path(project).expanduser().resolve()
    except (OSError, RuntimeError):
        remembered = Path(memory.project).expanduser()
        current = Path(project).expanduser()
    return memory.starter if remembered == current else None


def _build_text(
    task: str,
    *,
    against_decision: str | None = None,
    second: bool = False,
) -> AgentText:
    lines = [_GUIDE_HEADER, "", task]
    if against_decision:
        lines.extend(
            [
                "",
                "This task goes against a written decision of the project: "
                f"{against_decision}",
            ]
        )
    return AgentText(
        "\n".join(lines),
        task=task,
        against_decision=against_decision,
        second=second,
    )


def agent_text(
    project: str | Path | None = None,
    starter: str | None = None,
    *,
    starter_id: str | None = None,
    home: str | Path | None = None,
    second: bool = False,
) -> AgentText | None:
    """Return the words to say to the agent for this project.

    For a starter project the text carries the starter's first task (or its
    second task when ``second`` is true, with the decision it goes against).
    For a person's own project the text carries a place to write the task.
    """
    if starter is None:
        starter = starter_id
    starter_id = _starter_id(project, starter, home)
    if starter_id is None:
        if second:
            return None
        return _build_text(_OWN_TASK_PLACEHOLDER)
    try:
        chosen = get_starter(starter_id)
    except StarterError:
        if second:
            return None
        return _build_text(_OWN_TASK_PLACEHOLDER)
    if second:
        task = chosen.second_task
        decision = task.against_decision or chosen.second_task_decision
        return _build_text(str(task), against_decision=decision, second=True)
    return _build_text(str(chosen.first_task))


def second_agent_text(
    project: str | Path | None = None,
    starter: str | None = None,
    *,
    starter_id: str | None = None,
    home: str | Path | None = None,
) -> AgentText | None:
    """Return the second task text for a starter project, with its decision."""
    return agent_text(
        project,
        starter=starter,
        starter_id=starter_id,
        home=home,
        second=True,
    )


# Common names callers may use for the same plain-data operations.
list_agents = find_agents
detect_agents = find_agents
found_agents = find_agents
words_for_agent = agent_text
words_to_say = agent_text
agent_words = agent_text
second_words_for_agent = second_agent_text
second_task_text = second_agent_text
tell_agent = agent_text
agent_instruction = agent_text
instruction_for_agent = agent_text
agent_prompt = agent_text
start_command_for = start_command
agent_start_command = start_command
FoundAgent = Agent
AgentInfo = Agent
AgentResult = AgentConnection
ConnectAgentsResult = ConnectResult
ConnectionResult = ConnectResult
AgentTextResult = AgentText
