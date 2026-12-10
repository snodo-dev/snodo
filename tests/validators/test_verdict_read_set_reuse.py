"""Pre-execute verdict reuse follows the observations made by workspace tools."""

from unittest.mock import MagicMock

from snodo.tools.workspace import WorkspaceMCP
from snodo.validators.verdict_cache import VerdictCache
from tests.validators.test_verdict_cache import (
    _ToolCompletion, _protocol, _tool_validator, _run,
)
from snodo.core.interfaces import Task


def test_read_verdict_replays_across_tree_movement_but_not_file_edits(tmp_path):
    (tmp_path / "src").mkdir()
    observed = tmp_path / "src" / "feature.py"
    observed.write_text("before", encoding="utf-8")
    workspace = WorkspaceMCP(str(tmp_path))
    git = MagicMock()
    git.get_head_sha.side_effect = ["one", "two", "three"]
    git.read_diff.side_effect = ["", "new diff", "edited diff"]
    git.get_status.return_value = "modified"
    validator = _tool_validator("pre_execute")
    protocol = _protocol([validator])
    cache = VerdictCache(tmp_path / "cache.json", project_root=str(tmp_path))
    completion = _ToolCompletion(read_before_submit=True)

    def run():
        return _run(
            protocol, [validator], cache, completion, workspace_mcp=workspace,
            git_mcp=git, task=Task(id="task", spec="Inspect feature"),
        )[0][0]

    first = run()
    moved_tree = run()
    assert not first.reused and moved_tree.reused
    assert completion.calls == 2  # one read turn and one submit turn

    observed.write_text("after", encoding="utf-8")
    changed_read = run()
    assert not changed_read.reused
    assert completion.calls == 3


def test_read_setless_fresh_result_is_not_stored(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "feature.py").write_text("content", encoding="utf-8")
    workspace = WorkspaceMCP(str(tmp_path))
    git = MagicMock()
    validator = _tool_validator("pre_execute")
    protocol = _protocol([validator])
    cache = VerdictCache(tmp_path / "cache.json", project_root=str(tmp_path))
    completion = _ToolCompletion()

    first, _ = _run(protocol, [validator], cache, completion,
                    workspace_mcp=workspace, git_mcp=git,
                    task=Task(id="task", spec="Inspect feature"))
    second, _ = _run(protocol, [validator], cache, completion,
                     workspace_mcp=workspace, git_mcp=git,
                     task=Task(id="task", spec="Inspect feature"))
    assert not first[0].reused and not second[0].reused
    assert len(cache) == 0
