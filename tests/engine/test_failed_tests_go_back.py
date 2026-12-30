"""Failed tests go back to the coder for repair before the task stops.

The shipped protocols cap the quality check at ``blocker`` so a failing test is
a recoverable post-execute verdict: it spawns a recovery attempt within
``max_recovery_depth`` and still blocks once the work keeps failing.
"""

import shlex
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock

import yaml

from snodo.coders.mock import MockAdapter
from snodo.compiler.models import Severity
from snodo.core.interfaces import CodeArtifact, FileArtifact, Task
from snodo.engine.closure import run_to_closure
from snodo.engine.loop import GraphBuilder
from snodo.infrastructure.tokens import TokenIssuer
from snodo.infrastructure.worktree import create_worktree, merge_task_branch
from snodo.protocols import list_templates, load_protocol, template_protocol
from snodo.start.starters import PROTOCOL_PATH
from snodo.tools.git import GitMCP
from snodo.tools.shell import ShellMCP
from snodo.tools.workspace import WorkspaceMCP
from tests.conftest import TEST_SECRET

ROOT = Path(__file__).resolve().parents[2]
SOLO_TEMPLATE = (
    ROOT
    / "packages"
    / "snodo-foundation"
    / "src"
    / "snodo"
    / "protocols"
    / "templates"
    / "solo.yml"
)
TEMPLATES_DIR = SOLO_TEMPLATE.parent
SPEC = "Add a multiply function to src/calc.py while keeping add and sub working."
TASK_ID = "task_1"
TEST_COMMAND = (
    f"{shlex.quote(sys.executable)} -m pytest -q -p no:cacheprovider"
)

GOOD_BODY = """def add(a, b):
    return a + b


def sub(a, b):
    return a - b


def multiply(a, b):
    return a * b
"""

# The coder changes a behaviour an existing test checks while adding the
# requested function. The first attempt breaks add; the second breaks sub.
BREAK_ADD_BODY = GOOD_BODY.replace("return a + b", "return a + b + 1")
BREAK_SUB_BODY = GOOD_BODY.replace("return a - b", "return a - b - 1")

TEST_CALC = """import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from calc import add, sub


def test_add():
    assert add(5, 2) == 7


def test_sub():
    assert sub(5, 2) == 3
"""


def _git(*args, cwd):
    return subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, text=True, check=True
    )


def _init_project(tmp_path: Path) -> Path:
    project = tmp_path / "project"
    project.mkdir()
    _git("init", "-q", "-b", "main", cwd=project)
    _git("config", "user.email", "test@test.com", cwd=project)
    _git("config", "user.name", "Test", cwd=project)
    (project / "src").mkdir()
    (project / "tests").mkdir()
    (project / "src" / "calc.py").write_text(
        "def add(a, b):\n    return a + b\n\n\n"
        "def sub(a, b):\n    return a - b\n",
        encoding="utf-8",
    )
    (project / "tests" / "test_calc.py").write_text(TEST_CALC, encoding="utf-8")
    _git("add", "-A", cwd=project)
    _git("commit", "-qm", "initial", cwd=project)
    return project


class _StandInCoder(MockAdapter):
    """A deterministic coder that returns one source body per attempt."""

    def __init__(self, bodies):
        super().__init__()
        self._bodies = list(bodies)
        self._index = 0

    def implement(self, spec):
        self.call_count += 1
        self.last_spec = spec
        if self.workspace_mcp is not None:
            self.workspace_mcp.read_file("src/calc.py")
        body = self._bodies[min(self._index, len(self._bodies) - 1)]
        self._index += 1
        return CodeArtifact(
            files=[FileArtifact(path="src/calc.py", content=body)]
        )


def _solo_protocol():
    protocol = load_protocol(SOLO_TEMPLATE)
    assert protocol is not None
    quality = protocol.get_validator("quality")
    assert quality is not None
    # Configure the new project's test command as `snodo init` would; the
    # recovery gate itself comes from the shipped template's quality check.
    quality.tooling["test_command"] = TEST_COMMAND
    return protocol


def _run(tmp_path: Path, bodies):
    project = _init_project(tmp_path)
    wt = create_worktree(str(project), TASK_ID, SPEC)
    protocol = _solo_protocol()
    coder = _StandInCoder(bodies)
    audit = MagicMock()
    builder = GraphBuilder(
        protocol,
        workspace_mcp=WorkspaceMCP(str(wt)),
        git_mcp=GitMCP(str(wt)),
        shell_mcp=ShellMCP(str(wt)),
        coder=coder,
        worktree_path=str(wt),
        project_root=str(project),
        token_issuer=TokenIssuer(
            secret=TEST_SECRET,
            ttl_seconds=3600,
            store_path=wt.parent / ".tokens.db",
        ),
        audit_log=audit,
    )
    final_state, tree = run_to_closure(
        builder.build_graph().compile(),
        {"id": TASK_ID, "spec": SPEC, "depth": 0},
        mode=protocol.initial_mode,
        audit_log=audit,
        max_recovery_depth=protocol.max_recovery_depth_for(protocol.initial_mode),
    )

    from snodo.cli.commands.launch_base import _should_auto_merge

    branch = _git("rev-parse", "--abbrev-ref", "HEAD", cwd=wt).stdout.strip()
    if _should_auto_merge(
        protocol,
        protocol.initial_mode,
        tree,
        str(wt),
        False,
        project_root=str(project),
        task=Task(id=TASK_ID, spec=SPEC),
    ):
        status, conflicts = merge_task_branch(str(project), branch)
        assert status == "merged", conflicts

    merged_tree = _git("show", "main:src/calc.py", cwd=project).stdout
    return final_state, tree, coder, merged_tree


def test_failing_test_once_then_passing_is_resolved(tmp_path, monkeypatch):
    monkeypatch.delenv("SNODO_BENCHMARK", raising=False)

    _, tree, coder, main_calc = _run(
        tmp_path, [BREAK_ADD_BODY, GOOD_BODY]
    )

    assert tree.outcome == "resolved"
    assert tree.attempts_used == 2
    assert coder.call_count == 2
    assert "multiply" in main_calc


def test_keeping_failing_tests_end_without_merge_after_allowed_attempts(
    tmp_path, monkeypatch
):
    monkeypatch.delenv("SNODO_BENCHMARK", raising=False)
    max_depth = template_protocol("solo").max_recovery_depth_for("producer")

    _, tree, coder, main_calc = _run(
        tmp_path,
        [BREAK_ADD_BODY, BREAK_SUB_BODY, BREAK_ADD_BODY, BREAK_SUB_BODY],
    )

    assert tree.outcome == "recovery_exhausted"
    assert coder.call_count == max_depth + 1
    assert "multiply" not in main_calc


def test_every_shipped_quality_check_has_blocker_severity_cap():
    checked = set()
    for path in sorted(TEMPLATES_DIR.glob("*.yml")):
        text = path.read_text(encoding="utf-8")
        data = yaml.safe_load(text)
        for validator in data.get("validators", []):
            if (
                validator.get("validator_id") == "quality"
                or validator.get("validator_type") == "quality"
            ):
                assert validator.get("severity_cap") == "blocker", path.name
                assert "recovery limit" in text, path.name
                checked.add(path.stem)

    expected = {
        "2+n",
        "design",
        "docs",
        "greenfield",
        "product",
        "research",
        "solo",
        "team",
    }
    assert expected <= checked

    starter_text = PROTOCOL_PATH.read_text(encoding="utf-8")
    starter = yaml.safe_load(starter_text)
    starter_quality = next(
        validator
        for validator in starter["validators"]
        if validator["validator_id"] == "quality"
    )
    assert starter_quality["severity_cap"] == "blocker"
    assert "recovery limit" in starter_text


def test_template_protocol_quality_severity_cap_is_blocker():
    for name in list_templates():
        protocol = template_protocol(name)
        for validator in protocol.validators:
            if validator.validator_id == "quality" or validator.validator_type == "quality":
                assert validator.severity_cap == Severity.BLOCKER, name
