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


class _ReadScript(_ToolCompletion):
    def __init__(self, tool, arguments):
        super().__init__()
        self.tool = tool
        self.arguments = arguments

    def __call__(self, **kwargs):
        if self.calls == 0:
            self.calls += 1
            from unittest.mock import MagicMock
            import json
            resp, msg, call = MagicMock(), MagicMock(), MagicMock()
            msg.content = ""
            call.id = "read"
            call.function.name = self.tool
            call.function.arguments = json.dumps(self.arguments)
            msg.tool_calls = [call]
            resp.choices = [MagicMock()]
            resp.choices[0].message = msg
            resp.usage = MagicMock(prompt_tokens=1, completion_tokens=1)
            return resp
        self.calls += 1
        return super().__call__(**kwargs)


def _dispatch_read(tmp_path, tool, arguments, mutate):
    (tmp_path / "src").mkdir(exist_ok=True)
    (tmp_path / "src" / "feature.py").write_text("before", encoding="utf-8")
    workspace = WorkspaceMCP(str(tmp_path))
    git = MagicMock()
    validator = _tool_validator("pre_execute")
    protocol = _protocol([validator])
    cache = VerdictCache(tmp_path / "cache.json", project_root=str(tmp_path))
    completion = _ReadScript(tool, arguments)

    def run():
        return _run(protocol, [validator], cache, completion,
                    workspace_mcp=workspace, git_mcp=git,
                    task=Task(id="task", spec="Inspect feature"))[0][0]

    first = run()
    mutate(tmp_path)
    second = run()
    assert not first.reused and not second.reused
    assert completion.calls == 5


def test_replays_listed_directory_and_rejudges_when_entry_is_added(tmp_path):
    _dispatch_read(tmp_path, "list_files", {"directory": "src"},
                   lambda root: (root / "src" / "added.py").write_text("new"))


def test_replays_missing_file_and_rejudges_when_it_appears(tmp_path):
    _dispatch_read(tmp_path, "read_file", {"path": "src/absent.py"},
                   lambda root: (root / "src" / "absent.py").write_text("now exists"))


def test_cache_record_without_or_with_empty_read_set_is_a_miss(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "feature.py").write_text("content", encoding="utf-8")
    workspace, git = WorkspaceMCP(str(tmp_path)), MagicMock()
    validator, = [_tool_validator("pre_execute")]
    protocol, cache = _protocol([validator]), VerdictCache(tmp_path / "cache.json", project_root=str(tmp_path))
    completion = _ToolCompletion(read_before_submit=True)
    first = _run(protocol, [validator], cache, completion, workspace_mcp=workspace, git_mcp=git,
                 task=Task(id="task", spec="Inspect feature"))[0][0]
    assert not first.reused
    key = next(iter(cache._entries))
    cache._entries[key].pop("read_set", None)
    again = _run(protocol, [validator], cache, completion, workspace_mcp=workspace, git_mcp=git,
                 task=Task(id="task", spec="Inspect feature"))[0][0]
    assert not again.reused
    key = next(iter(cache._entries))
    cache._entries[key]["read_set"] = []
    third = _run(protocol, [validator], cache, completion, workspace_mcp=workspace, git_mcp=git,
                 task=Task(id="task", spec="Inspect feature"))[0][0]
    assert not third.reused
