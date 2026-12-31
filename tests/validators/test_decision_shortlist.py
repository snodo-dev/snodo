import sqlite3

from snodo.validators import decision_shortlist as shortlist


class Workspace:
    def __init__(self, files):
        self.files = files

    def list_files(self, directory):
        prefix = "" if directory == "." else directory.rstrip("/") + "/"
        entries = set()
        for path in self.files:
            if path.startswith(prefix):
                tail = path[len(prefix):]
                entries.add(tail.split("/", 1)[0])
        return sorted(entries)

    def read_file(self, path):
        return self.files[path]


def record(title, decision, padding=""):
    return f"# {title}\n\n## Status\nAccepted\n\n## Decision\n{decision}\n{padding}"


def test_matching_decision_ranks_first_and_order_is_deterministic():
    ws = Workspace({"adr/b.md": record("B", "unrelated"), "adr/a.md": record("A", "Use sqlite ranking")})
    first = shortlist.rank_decision_records("sqlite ranking", ws, "adr")
    assert first == shortlist.rank_decision_records("sqlite ranking", ws, "adr")
    assert first[0]["path"] == "adr/a.md"


def test_ties_break_by_path():
    ws = Workspace({"adr/z.md": record("same", "common word"), "adr/a.md": record("same", "common word")})
    result = shortlist.rank_decision_records("common word", ws, "adr")
    assert [item["path"] for item in result] == ["adr/a.md", "adr/z.md"]


def test_empty_and_unusable_specs_return_empty():
    ws = Workspace({"adr/a.md": record("A", "alpha")})
    assert shortlist.rank_decision_records("", ws, "adr") == []
    assert shortlist.rank_decision_records(" !!! ??? ", ws, "adr") == []


def test_fts_unavailable_fails_closed(monkeypatch):
    original_connect = sqlite3.connect

    class NoFTS:
        def __init__(self):
            self.connection = original_connect(":memory:")

        def execute(self, sql, *args):
            if "CREATE VIRTUAL TABLE" in sql:
                raise sqlite3.OperationalError("no fts5")
            return self.connection.execute(sql, *args)

        def close(self):
            self.connection.close()

    monkeypatch.setattr(shortlist.sqlite3, "connect", lambda *args, **kwargs: NoFTS())
    assert shortlist.rank_decision_records("alpha", Workspace({"a.md": record("A", "alpha")}), ".") == []


def test_sql_and_fts_operators_are_search_text():
    ws = Workspace({"a.md": record("A", "safe text")})
    assert shortlist.rank_decision_records("'; DROP TABLE records; OR * NEAR(", ws, ".") == []


def test_result_count_honours_eight_record_limit():
    ws = Workspace({f"{i:03}.md": record("A", "shared term") for i in range(12)})
    result = shortlist.rank_decision_records("shared term", ws, ".")
    assert len(result) == shortlist._MAX_RESULTS == 8


def test_excerpt_limits_depend_on_rank():
    decision = "needle " + "x" * 1_300
    ws = Workspace({f"{i:03}.md": record(f"Record {i}", decision) for i in range(8)})
    result = shortlist.rank_decision_records("needle", ws, ".")
    assert len(result) == 8
    assert [len(item["excerpt"]) for item in result[:3]] == [1_200] * 3
    assert [len(item["excerpt"]) for item in result[3:]] == [500] * 5


def test_total_result_size_is_bounded():
    ws = Workspace({f"{i}" + "p" * 900 + ".md": record("Record", "shared " + "x" * 1_200) for i in range(12)})
    result = shortlist.rank_decision_records("shared", ws, ".")
    total = sum(sum(map(len, item.values())) for item in result)
    assert result
    assert len(result) < shortlist._MAX_RESULTS  # the full eight-record payload exceeds the budget
    assert total <= shortlist._MAX_TOTAL_CHARS == 8_000
    assert total > shortlist._MAX_TOTAL_CHARS - 2_000


def test_late_record_in_a_large_directory_is_ranked():
    files = {
        f"{i:03}.md": record(f"Record {i}", "filler " + "x" * 8_900)
        for i in range(119)
    }
    files["119.md"] = record("Record 119", "lateunique fits the ticket")
    result = shortlist.rank_decision_records("lateunique", Workspace(files), ".")
    assert result
    assert result[0]["path"] == "119.md"


def test_words_after_the_first_hundred_are_counted():
    words = " ".join(f"word{i}" for i in range(150))
    ws = Workspace({"a.md": record("A", "needle at the end")})
    result = shortlist.rank_decision_records(words + " needle", ws, ".")
    assert [item["path"] for item in result] == ["a.md"]


def test_readme_is_not_suggested():
    ws = Workspace({
        "README.md": record("Index", "needle common words"),
        "a.md": record("A", "needle common words"),
    })
    result = shortlist.rank_decision_records("needle common words", ws, ".")
    assert [item["path"] for item in result] == ["a.md"]
