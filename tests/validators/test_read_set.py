import hashlib

from snodo.tools.workspace import PathValidationError, WorkspaceMCP
from snodo.validators import decision_shortlist
from snodo.validators.read_set import (
    build_observation,
    build_shortlist_entry,
    replay_read_set,
)


class Git:
    pass


def setup_workspace(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    (root / "src").mkdir()
    (root / "src" / "a.py").write_text("print('hello')\n", encoding="utf-8")
    return root, WorkspaceMCP(str(root))


def test_observation_is_stable_and_hashes_raw_return(tmp_path):
    root, workspace = setup_workspace(tmp_path)
    raw = workspace.read_file("src/a.py")
    expected = build_observation("read_file", {"path": "src/a.py"}, raw, root)
    assert expected == build_observation("read_file", {"path": "src/a.py"}, raw, root)
    assert expected["sha256"] == hashlib.sha256(raw.encode()).hexdigest()


def test_aliases_are_one_canonical_call(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    first = build_observation("list_files", {"directory": "src"}, "a.py", root)
    alias = build_observation("list_files", {"directory": "./src/"}, "a.py", root)
    assert first == alias
    assert first["arguments"] == {"directory": "src"}


def test_replay_tracks_files_missing_paths_and_listings(tmp_path):
    root, workspace = setup_workspace(tmp_path)
    git = Git()
    observed = build_observation("read_file", {"path": "src/a.py"}, workspace.read_file("src/a.py"), root)
    assert replay_read_set([observed], workspace, git, "task")
    (root / "src" / "a.py").write_text("changed", encoding="utf-8")
    assert not replay_read_set([observed], workspace, git, "task")

    missing = build_observation("read_file", {"path": "later"}, FileNotFoundError(), root)
    assert replay_read_set([missing], workspace, git, "task")
    (root / "later").write_text("now exists", encoding="utf-8")
    assert not replay_read_set([missing], workspace, git, "task")

    listing = build_observation("list_files", {"directory": "src"}, "a.py", root)
    (root / "src" / "new.py").write_text("new", encoding="utf-8")
    assert not replay_read_set([listing], workspace, git, "task")


def test_refused_unknown_empty_and_replay_exception(tmp_path, monkeypatch):
    root, workspace = setup_workspace(tmp_path)
    refused = build_observation("read_file", {"path": "../outside"}, PathValidationError(), root)
    assert refused["outcome"] == "refused"
    assert replay_read_set([refused], workspace, Git(), "task")
    assert not replay_read_set([], workspace, Git(), "task")
    assert not replay_read_set([{"tool": "unknown", "arguments": {}, "outcome": "ok"}], workspace, Git(), "task")
    monkeypatch.setattr(workspace, "read_file", lambda _path: (_ for _ in ()).throw(RuntimeError("boom")))
    valid = build_observation("read_file", {"path": "src/a.py"}, "print('hello')\n", root)
    assert not replay_read_set([valid], workspace, Git(), "task")


def test_shortlist_digest_tracks_edits_and_additions(tmp_path):
    root, workspace = setup_workspace(tmp_path)
    adr = root / "adr"
    adr.mkdir()
    (adr / "one.md").write_text("# Alpha\n\n## Status\nAccepted\n\n## Decision\nalpha approach", encoding="utf-8")
    first = decision_shortlist.rank_decision_records("alpha", workspace, "adr")
    entry = build_shortlist_entry("adr", 8, first)
    (adr / "one.md").write_text("# Alpha\n\n## Status\nAccepted\n\n## Decision\nchanged approach", encoding="utf-8")
    edited = decision_shortlist.rank_decision_records("alpha", workspace, "adr")
    assert entry != build_shortlist_entry("adr", 8, edited)
    (adr / "two.md").write_text("# Alpha Two\n\n## Status\nAccepted\n\n## Decision\nalpha second", encoding="utf-8")
    added = decision_shortlist.rank_decision_records("alpha", workspace, "adr")
    assert build_shortlist_entry("adr", 8, edited) != build_shortlist_entry("adr", 8, added)
