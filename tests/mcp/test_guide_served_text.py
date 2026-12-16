"""Keep MCP guide menus, served topics, and published links in sync."""

import re
from pathlib import Path
from urllib.parse import urlsplit

import yaml

from snodo.mcp.guide import guide_menu, guide_text, guide_topics
from snodo.mcp.server import ProtocolMCPServer
from snodo.protocols import template_protocol

ROOT = Path(__file__).resolve().parents[2]


def _mode_exposures():
    """Use the solo protocol's real modes and server-resolved tool surfaces."""
    import subprocess
    import tempfile

    with tempfile.TemporaryDirectory() as project_root:
        subprocess.run(["git", "init", "-q"], cwd=project_root, check=True)
        server = ProtocolMCPServer(template_protocol("solo"), project_root)
        return {
            mode.mode_id: {
                tool["name"] for tool in ProtocolMCPServer(
                    server.protocol, project_root, mode_id=mode.mode_id
                ).get_tools()
            }
            for mode in server.protocol.modes
        }


def _served_topics(menu: str) -> set[str]:
    return set(re.findall(r"^- `([^`]+)`", menu, re.MULTILINE))


def test_advertised_topics_have_text_and_every_registered_topic_is_served():
    exposures = _mode_exposures()
    registered = guide_topics(str(ROOT))
    served_modes = {topic: [] for topic in registered}
    for mode, exposed in exposures.items():
        menu = guide_menu(str(ROOT), exposed)
        for topic in _served_topics(menu):
            text = guide_text(str(ROOT), exposed, topic)
            assert text.strip(), f"topic {topic!r} advertised in mode {mode!r} has empty text"
            served_modes[topic].append(mode)
    for topic in registered:
        assert served_modes[topic], f"topic {topic!r} is not served in any mode"


def _documented_pages() -> set[str]:
    config = yaml.safe_load((ROOT / "mkdocs.yml").read_text(encoding="utf-8"))
    pages = set()

    def walk(value):
        if isinstance(value, dict):
            for title, target in value.items():
                if isinstance(target, str) and target.endswith(".md"):
                    pages.add(target.lstrip("/").removesuffix(".md"))
                else:
                    walk(target)
        elif isinstance(value, list):
            for item in value:
                walk(item)

    walk(config.get("nav", []))
    return pages


def test_served_automation_topic_leads_with_keep_alive_standing_order():
    topic = "automation"
    served = next(
        guide_text(str(ROOT), exposed, topic)
        for exposed in _mode_exposures().values()
        if topic in guide_topics(str(ROOT))
        and topic in _served_topics(guide_menu(str(ROOT), exposed))
    )
    assert served.index("## Keep the orchestration alive — standing order") < served.index(
        "## Notify the operator"
    )
    standing_order = served.split("## Notify the operator", 1)[0]
    assert "every 3 to 4 minutes" in standing_order
    assert "every 15 minutes" in standing_order


def test_served_automation_topic_names_the_autowork_standing_order():
    topic = "automation"
    exposed = next(
        exposed
        for exposed in _mode_exposures().values()
        if topic in _served_topics(guide_menu(str(ROOT), exposed))
    )
    served = guide_text(str(ROOT), exposed, topic)
    named = served.index("## Named standing orders")
    notify = served.index("## Notify the operator")
    keep_alive = served.index("## Keep the orchestration alive — standing order")
    assert keep_alive < named < notify
    assert "AutoWork" in served[named:notify]
    assert "AutoWork" in guide_text(str(ROOT), exposed)


def test_served_topic_links_resolve_to_documentation_pages():
    pages = _documented_pages()
    docs = ROOT / "docs"
    link_pattern = re.compile(r"(?<!!)\[[^\]]*\]\(([^)]+)\)")
    for mode, exposed in _mode_exposures().items():
        for topic, declaration in guide_topics(str(ROOT)).items():
            text = guide_text(str(ROOT), exposed, topic)
            for raw_target in link_pattern.findall(text):
                parsed = urlsplit(raw_target)
                if raw_target.startswith("#"):
                    continue
                if parsed.scheme and parsed.netloc and parsed.netloc != "docs.snodo.dev":
                    continue
                assert parsed.scheme == "https" and parsed.netloc == "docs.snodo.dev", (
                    f"topic {topic!r} in mode {mode!r} has non-published link {raw_target!r}"
                )
                path = parsed.path.strip("/")
                if not path or path.endswith("/"):
                    page = path.rstrip("/") or "index"
                else:
                    page = path.removesuffix(".html").removesuffix(".md")
                exists = page in pages or (docs / f"{page}.md").is_file() or (docs / page / "index.md").is_file()
                assert exists, f"topic {topic!r} in mode {mode!r} has broken link {raw_target!r}"


def test_served_topics_allow_operator_work_in_checkout_during_a_job():
    root = str(ROOT)
    exposures = _mode_exposures()
    for topic in ("automation", "queues"):
        served = [
            guide_text(root, exposed, topic)
            for exposed in exposures.values()
            if topic in _served_topics(guide_menu(root, exposed))
        ]
        assert served
        for text in served:
            normalized = " ".join(text.split())
            assert "keep working anywhere in the checkout" in normalized
            assert "files the running task owns" in normalized
            assert "remain watched" not in normalized
            assert "Avoid editing" not in normalized

    spec = next(
        guide_text(root, exposed, "spec")
        for exposed in exposures.values()
        if "spec" in _served_topics(guide_menu(root, exposed))
    )
    assert "Files that may change" in spec
    assert "leading" in spec
