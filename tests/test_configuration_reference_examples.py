"""Keep the configuration examples on the guide valid for Snodo's loader."""

import re
from pathlib import Path

import pytest

from snodo.config import ConfigManager


def _reference_configurations() -> list[tuple[str, str]]:
    documentation = Path(__file__).parents[1] / "docs" / "configuration.md"
    text = documentation.read_text()
    section = re.search(
        r"^## Reference configurations\s*$\n(.*?)(?=^##?\s|\Z)",
        text,
        re.MULTILINE | re.DOTALL,
    )
    assert section is not None, "Missing Reference configurations section"

    configurations = []
    current_heading = "Reference configurations"
    lines = section.group(1).splitlines()
    index = 0
    while index < len(lines):
        heading = re.match(r"^###\s+(.+?)\s*$", lines[index])
        if heading:
            current_heading = heading.group(1)
        if lines[index].strip() == "```yaml":
            index += 1
            block = []
            while index < len(lines) and lines[index].strip() != "```":
                block.append(lines[index])
                index += 1
            if index == len(lines):
                pytest.fail(f"Unclosed YAML block in example {current_heading!r}")
            configurations.append((current_heading, "\n".join(block) + "\n"))
        index += 1

    return configurations


@pytest.mark.parametrize(
    ("heading", "yaml_text"),
    _reference_configurations(),
    ids=lambda value: value if isinstance(value, str) and "\n" not in value else None,
)
def test_reference_configuration_loads(
    tmp_path: Path, heading: str, yaml_text: str
) -> None:
    config_dir = tmp_path / heading.lower().replace(" ", "-")
    config_dir.mkdir()
    (config_dir / "config.yml").write_text(yaml_text)

    try:
        ConfigManager(config_dir=config_dir).load()
    except Exception as error:
        pytest.fail(f"Reference configuration {heading!r} failed to load: {error}")


def test_reference_configurations_include_at_least_five_examples() -> None:
    assert len(_reference_configurations()) >= 5
