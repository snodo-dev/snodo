"""Tests for scripts/select_affected_tests.py."""

import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "select_affected_tests.py"


def _git(repo: Path, *args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=repo, text=True).strip()


def _commit(repo: Path, message: str) -> str:
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", message)
    return _git(repo, "rev-parse", "HEAD")


def _repo(tmp_path: Path, files: dict[str, str]) -> tuple[Path, str]:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test")
    for name, contents in files.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(contents, encoding="utf-8")
    return repo, _commit(repo, "base")


def _run(repo: Path, base: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--base", base],
        cwd=repo,
        text=True,
        capture_output=True,
    )


def _change(repo: Path, name: str, contents: str) -> None:
    path = repo / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(contents, encoding="utf-8")


def test_nested_conftest_selects_tests_in_its_tree(tmp_path):
    repo, base = _repo(
        tmp_path,
        {
            "tests/e2e/conftest.py": "# before\n",
            "tests/e2e/test_flow.py": "assert True\n",
            "tests/e2e/nested/test_nested.py": "assert True\n",
            "tests/unit/test_other.py": "assert True\n",
        },
    )
    _change(repo, "tests/e2e/conftest.py", "# after\n")
    _commit(repo, "change nested conftest")
    result = _run(repo, base)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [
        "tests/e2e/nested/test_nested.py",
        "tests/e2e/test_flow.py",
    ]


def test_top_level_conftest_selects_entire_suite(tmp_path):
    repo, base = _repo(
        tmp_path,
        {
            "tests/conftest.py": "# before\n",
            "tests/e2e/test_flow.py": "assert True\n",
            "tests/unit/test_other.py": "assert True\n",
        },
    )
    _change(repo, "tests/conftest.py", "# after\n")
    _commit(repo, "change top-level conftest")
    result = _run(repo, base)
    assert result.returncode == 0, result.stderr
    assert result.stdout == "tests/\n"


def test_changed_test_file_is_selected(tmp_path):
    repo, base = _repo(tmp_path, {"tests/cli/test_old.py": "x = 1\n"})
    _change(repo, "tests/cli/test_old.py", "x = 2\n")
    _commit(repo, "change test")
    result = _run(repo, base)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == ["tests/cli/test_old.py"]


def test_source_selects_tests_importing_its_module_across_directories(tmp_path):
    repo, base = _repo(
        tmp_path,
        {
            "snodo/cli/commands/plan_run.py": "x = 1\n",
            "packages/snodo-engine/src/snodo/engine/loop.py": "x = 1\n",
            "tests/other/test_plan.py": "import snodo.cli.commands.plan_run\n",
            "tests/engine/test_loop.py": "from snodo.engine import loop\n",
            "tests/test_unrelated.py": "x = 1\n",
        },
    )
    _change(repo, "snodo/cli/commands/plan_run.py", "x = 2\n")
    _change(repo, "packages/snodo-engine/src/snodo/engine/loop.py", "x = 2\n")
    _commit(repo, "change sources")
    result = _run(repo, base)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [
        "tests/engine/test_loop.py",
        "tests/other/test_plan.py",
    ]


def test_shared_change_selects_entire_suite(tmp_path):
    repo, base = _repo(tmp_path, {"pyproject.toml": "[project]\nname='x'\n"})
    _change(repo, "pyproject.toml", "[project]\nname='y'\n")
    _commit(repo, "change config")
    result = _run(repo, base)
    assert result.returncode == 0, result.stderr
    assert result.stdout == "tests/\n"


@pytest.mark.parametrize("change", ["add", "modify", "delete"])
@pytest.mark.parametrize("changed_path", [
    "packages/snodo-engine/pyproject.toml",
    "packages/snodo-mcp/pyproject.toml",
])
def test_infrastructure_change_selects_entire_suite(tmp_path, changed_path, change):
    files = {
        "tests/scripts/test_check_release_version.py": "x = 1\n",
        "tests/test_unrelated.py": "x = 1\n",
    }
    if change != "add":
        files[changed_path] = "# before\n"
    repo, base = _repo(tmp_path, files)
    if change == "delete":
        (repo / changed_path).unlink()
    else:
        _change(repo, changed_path, "# after\n")
    _commit(repo, f"{change} infrastructure")
    result = _run(repo, base)
    assert result.returncode == 0, result.stderr
    assert result.stdout == "tests/\n"


@pytest.mark.parametrize("change", ["add", "modify", "delete"])
@pytest.mark.parametrize("changed_path", [
    "scripts/select_affected_tests.py",
    "scripts/enforce_changelog.py",
    "scripts/enforce_file_length.py",
])
def test_gate_script_change_selects_entire_suite(tmp_path, changed_path, change):
    files = {
        "tests/scripts/test_gate_script.py": "x = 1\n",
        "tests/test_unrelated.py": "x = 1\n",
    }
    if change != "add":
        files[changed_path] = "# before\n"
    repo, base = _repo(tmp_path, files)
    if change == "delete":
        (repo / changed_path).unlink()
    else:
        _change(repo, changed_path, "# after\n")
    _commit(repo, f"{change} gate script")
    result = _run(repo, base)
    assert result.returncode == 0, result.stderr
    assert result.stdout == "tests/\n"


def test_changed_script_selects_tests_that_name_it(tmp_path):
    script = "scripts/run_validation.py"
    repo, base = _repo(tmp_path, {
        script: "x = 1\n",
        "tests/scripts/test_run_validation.py": (
            "SCRIPT = ROOT / 'scripts' / 'run_validation.py'\n"
        ),
        "tests/scripts/test_unrelated.py": "x = 1\n",
        "tests/test_other.py": "x = 1\n",
    })
    _change(repo, script, "x = 2\n")
    _commit(repo, "change script")
    result = _run(repo, base)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == ["tests/scripts/test_run_validation.py"]


def test_changed_script_selects_test_naming_it_in_another_folder(tmp_path):
    script = "scripts/cloud_payload_schema.py"
    consumer = "tests/infrastructure/test_plan_graph_end_to_end.py"
    repo, base = _repo(tmp_path, {
        script: "x = 1\n",
        consumer: "assert 'scripts/cloud_payload_schema.py'\n",
        "tests/scripts/test_other.py": "x = 1\n",
    })
    _change(repo, script, "x = 2\n")
    _commit(repo, "change script named outside scripts tests")
    result = _run(repo, base)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [consumer]


def test_changed_script_with_no_named_test_selects_scripts_tests(tmp_path):
    script = "scripts/new_check.py"
    repo, base = _repo(tmp_path, {
        script: "x = 1\n",
        "tests/scripts/test_existing.py": "x = 1\n",
        "tests/test_unrelated.py": "x = 1\n",
    })
    _change(repo, script, "x = 2\n")
    _commit(repo, "change unnamed script")
    result = _run(repo, base)
    assert result.returncode == 0, result.stderr
    assert result.stdout == "tests/scripts/\n"


def test_deleted_script_selects_tests_that_name_it(tmp_path):
    script = "scripts/removed_script.py"
    test = "tests/scripts/test_removed_script.py"
    repo, base = _repo(tmp_path, {
        script: "x = 1\n",
        test: "assert 'scripts/removed_script.py'\n",
        "tests/scripts/test_unrelated.py": "x = 1\n",
    })
    (repo / script).unlink()
    _commit(repo, "delete script")
    result = _run(repo, base)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [test]


def test_renamed_script_selects_tests_for_old_and_new_names(tmp_path):
    old = "scripts/old_script.py"
    new = "scripts/new_script.py"
    repo, base = _repo(tmp_path, {
        old: "x = 1\n",
        "tests/scripts/test_old_script.py": "assert 'scripts/old_script.py'\n",
        "tests/scripts/test_new_script.py": "assert 'scripts/new_script.py'\n",
    })
    (repo / old).rename(repo / new)
    _commit(repo, "rename script")
    result = _run(repo, base)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [
        "tests/scripts/test_new_script.py",
        "tests/scripts/test_old_script.py",
    ]


def test_changed_script_and_module_select_tests_of_both(tmp_path):
    script = "scripts/run_validation.py"
    module = "snodo/cli/commands/plan_run.py"
    repo, base = _repo(tmp_path, {
        script: "x = 1\n",
        module: "x = 1\n",
        "tests/scripts/test_run_validation.py": "assert 'scripts/run_validation.py'\n",
        "tests/other/test_plan.py": "import snodo.cli.commands.plan_run\n",
        "tests/test_unrelated.py": "x = 1\n",
    })
    _change(repo, script, "x = 2\n")
    _change(repo, module, "x = 2\n")
    _commit(repo, "change script and module")
    result = _run(repo, base)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [
        "tests/other/test_plan.py",
        "tests/scripts/test_run_validation.py",
    ]


@pytest.mark.parametrize("changed_path", ["scripts/README.md", "docs/pyproject.toml"])
def test_non_infrastructure_paths_still_select_nothing(tmp_path, changed_path):
    repo, base = _repo(tmp_path, {changed_path: "# before\n"})
    _change(repo, changed_path, "# after\n")
    _commit(repo, "change unrelated documentation")
    result = _run(repo, base)
    assert result.returncode == 0, result.stderr
    assert result.stdout == ""


def test_deleted_test_file_is_not_selected(tmp_path):
    path = "tests/test_deleted.py"
    repo, base = _repo(tmp_path, {path: "x = 1\n"})
    (repo / path).unlink()
    _commit(repo, "delete test")
    result = _run(repo, base)
    assert result.returncode == 0, result.stderr
    assert result.stdout == ""


GUIDE_TESTS = [
    "tests/mcp/test_blocked_plan_guidance.py",
    "tests/mcp/test_server.py",
    "tests/mcp/test_structure_guidance.py",
]
GUIDE_MARKER = '<!-- snodo-guide topic="planning" summary="Plan" section="# Plan" -->\n'


def test_docs_only_change_selects_nothing(tmp_path):
    repo, base = _repo(tmp_path, {"docs/guide.md": "before\n"})
    _change(repo, "docs/guide.md", "after\n")
    _commit(repo, "docs")
    result = _run(repo, base)
    assert result.returncode == 0, result.stderr
    assert result.stdout == ""


def test_guide_doc_change_selects_its_consumers_only(tmp_path):
    repo, base = _repo(tmp_path, {
        "docs/authoring-a-plan.md": GUIDE_MARKER,
        "tests/mcp/test_server.py": "x = 1\n",
        "tests/mcp/test_structure_guidance.py": "x = 1\n",
        "tests/mcp/test_blocked_plan_guidance.py": "x = 1\n",
        "tests/test_unrelated.py": "x = 1\n",
    })
    _change(repo, "docs/authoring-a-plan.md", GUIDE_MARKER + "updated\n")
    _commit(repo, "guide docs")
    result = _run(repo, base)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == GUIDE_TESTS


def test_deleted_guide_doc_selects_its_consumers(tmp_path):
    repo, base = _repo(tmp_path, {
        "docs/authoring-a-plan.md": GUIDE_MARKER,
        "tests/mcp/test_server.py": "x = 1\n",
        "tests/mcp/test_structure_guidance.py": "x = 1\n",
        "tests/mcp/test_blocked_plan_guidance.py": "x = 1\n",
    })
    (repo / "docs/authoring-a-plan.md").unlink()
    _commit(repo, "delete guide docs")
    result = _run(repo, base)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == GUIDE_TESTS


def test_docs_file_without_guide_marker_selects_nothing(tmp_path):
    repo, base = _repo(tmp_path, {"docs/plain.md": "plain docs\n"})
    _change(repo, "docs/plain.md", "updated plain docs\n")
    _commit(repo, "plain docs")
    result = _run(repo, base)
    assert result.returncode == 0, result.stderr
    assert result.stdout == ""


@pytest.mark.parametrize(
    ("changed_path", "consumer_tests"),
    [
        ("snodo/cli/commands/model_benchmark_prompt.txt", ["tests/cli/test_models_benchmark.py"]),
        ("schemas/protocol-v1.json", ["tests/scripts/test_protocol_schema_publication.py"]),
    ],
)
def test_runtime_input_change_selects_existing_consumers_only(
    tmp_path, changed_path, consumer_tests
):
    files = {changed_path: "before\n"}
    files.update({test: "x = 1\n" for test in consumer_tests})
    files["tests/test_unrelated.py"] = "x = 1\n"
    repo, base = _repo(tmp_path, files)
    _change(repo, changed_path, "after\n")
    _commit(repo, "change runtime input")
    result = _run(repo, base)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == sorted(consumer_tests)


def test_template_change_discovers_consumers_in_test_sources(tmp_path):
    changed = "packages/snodo-foundation/src/snodo/protocols/templates/solo.yml"
    consumer = "tests/new/test_future_consumer.py"
    unrelated = "tests/new/test_unrelated.py"
    repo, base = _repo(tmp_path, {
        changed: "before\n",
        consumer: "from snodo.protocols import PROTOCOL_TEMPLATES\n",
        unrelated: "assert True\n",
    })
    _change(repo, changed, "after\n")
    _commit(repo, "change protocol template")
    result = _run(repo, base)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [consumer]


def test_unknown_or_missing_base_fails_clearly(tmp_path):
    repo, _ = _repo(tmp_path, {"README.md": "hello\n"})
    for base in ("missing-ref", ""):
        args = [sys.executable, str(SCRIPT)]
        if base:
            args.extend(["--base", base])
        result = subprocess.run(args, cwd=repo, text=True, capture_output=True)
        assert result.returncode != 0
        assert "base" in result.stderr.lower() or "base" in result.stdout.lower()


def test_template_change_selects_indirect_consumers_only(tmp_path):
    changed = "packages/snodo-foundation/src/snodo/protocols/templates/team.yml"
    consumers = [
        "tests/golden/test_template_snapshots.py",
        "tests/cli/test_main.py",
        "tests/mcp/test_planner.py",
        "tests/cli/test_retry_prompt_construction.py",
    ]
    files = {changed: "before\n", "tests/test_unrelated.py": "assert True\n"}
    references = {
        consumers[0]: "from .conftest import verify_golden\n",
        consumers[1]: "from snodo.cli.main import DEFAULT_PROTOCOL\n",
        consumers[2]: "from snodo.cli.main import DEFAULT_PROTOCOL, load_protocol\n",
        consumers[3]: "snodo.cli.commands.run_cmd.load_protocol(path)\n",
    }
    files.update(references)
    repo, base = _repo(tmp_path, files)
    _change(repo, changed, "after\n")
    _commit(repo, "change protocol template")
    result = _run(repo, base)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == sorted(consumers)


def test_golden_snapshot_change_selects_snapshot_test(tmp_path):
    snapshot = "tests/golden/snapshots/solo.golden.json"
    consumer = "tests/golden/test_template_snapshots.py"
    repo, base = _repo(
        tmp_path,
        {
            snapshot: "{}\n",
            "tests/golden/conftest.py": "def verify_golden(*args): pass\n",
            consumer: "from .conftest import verify_golden\n",
        },
    )
    _change(repo, snapshot, '{"changed": true}\n')
    _commit(repo, "refresh golden snapshot")
    result = _run(repo, base)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [consumer]


def test_source_imported_only_by_conftest_selects_using_test(tmp_path):
    source = "packages/snodo-foundation/src/snodo/compiler/models.py"
    conftest = "tests/golden/conftest.py"
    consumer = "tests/golden/test_template_snapshots.py"
    repo, base = _repo(
        tmp_path,
        {
            source: "class Protocol: pass\n",
            conftest: "from snodo.compiler.models import Protocol\n",
            consumer: "from .conftest import verify_golden\n",
        },
    )
    _change(repo, source, "class Protocol: ...\n")
    _commit(repo, "change protocol model")
    result = _run(repo, base)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [consumer]
    assert all(Path(path).name != "conftest.py" for path in result.stdout.splitlines())


def test_guard_package_change_selects_node_test_bridge(tmp_path):
    changed = "packages/snodo-guard/src/index.ts"
    bridge = "tests/guard/test_guard_js_package.py"
    repo, base = _repo(
        tmp_path,
        {changed: "export const value = 1;\n", bridge: "assert True\n"},
    )
    _change(repo, changed, "export const value = 2;\n")
    _commit(repo, "change guard package source")
    result = _run(repo, base)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [bridge]


def test_dispatch_core_package_change_selects_node_test_bridge(tmp_path):
    changed = "packages/snodo-dispatch-core/src/normalize.ts"
    bridge = "tests/web/test_dispatch_core.py"
    repo, base = _repo(
        tmp_path,
        {changed: "export const value = 1;\n", bridge: "assert True\n"},
    )
    _change(repo, changed, "export const value = 2;\n")
    _commit(repo, "change dispatch-core package source")
    result = _run(repo, base)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [bridge]
