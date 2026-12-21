from dataclasses import FrozenInstanceError

import pytest

from snodo.cloud_discovery import DiscoveryError, parse_cloud_discovery


URL_FIELDS = (
    "base_url", "oauth_metadata_url", "lease_url", "liveness_url", "models_url",
    "tunnel_api_url", "config_api_url",
)


def test_full_document_and_immutable_result():
    urls = {key: f"https://example.test/{key}" for key in URL_FIELDS}
    result = parse_cloud_discovery({
        "schema_version": 1, **urls, "edition": " hosted ", "version": " 2.0 ",
        "min_client_version": "1.0", "future_field": {"anything": True},
    }, running_version="1.0")
    assert result.schema_version == 1
    assert all(getattr(result, key) == value for key, value in urls.items())
    assert result.cloud_config() == {k: v for k, v in urls.items() if k != "config_api_url"}
    assert (result.edition, result.version, result.min_client_version) == ("hosted", "2.0", "1.0")
    assert not result.client_is_older
    with pytest.raises(FrozenInstanceError):
        result.version = "other"


def test_partial_document_and_url_syntax_not_checked():
    result = parse_cloud_discovery({"schema_version": 1, "base_url": "not a URL", "models_url": " "})
    assert result.cloud_config() == {"base_url": "not a URL", "models_url": " "}
    assert all(getattr(result, key) is None for key in URL_FIELDS if key not in result.cloud_config())
    assert result.min_client_version is None
    assert result.edition is None and result.version is None


@pytest.mark.parametrize("value", [None, [], "SECRET", 12])
def test_not_object(value):
    with pytest.raises(DiscoveryError, match="object") as exc:
        parse_cloud_discovery(value)
    assert "SECRET" not in str(exc.value)


def test_missing_schema():
    with pytest.raises(DiscoveryError, match="missing schema_version"):
        parse_cloud_discovery({})


@pytest.mark.parametrize("value", [2, True, 1.0, "SECRET", None])
def test_bad_schema(value):
    with pytest.raises(DiscoveryError, match="schema 1.*update snodo") as exc:
        parse_cloud_discovery({"schema_version": value})
    assert "SECRET" not in str(exc.value)


@pytest.mark.parametrize("field", URL_FIELDS)
@pytest.mark.parametrize("value", [None, "", 3, ["SECRET"]])
def test_bad_url_fields(field, value):
    with pytest.raises(DiscoveryError, match=field) as exc:
        parse_cloud_discovery({"schema_version": 1, field: value})
    assert "SECRET" not in str(exc.value)


@pytest.mark.parametrize("value", [None, 1, "", "SECRET"])
def test_bad_minimum(value):
    with pytest.raises(DiscoveryError, match="min_client_version") as exc:
        parse_cloud_discovery({"schema_version": 1, "min_client_version": value})
    assert "SECRET" not in str(exc.value)
    assert exc.value.__cause__ is None


def test_display_text_cleaning():
    result = parse_cloud_discovery({"schema_version": 1, "edition": " \x1bhost\ned\x7f ", "version": "  " + "x" * 45 + "  "})
    assert result.edition == "hosted"
    assert result.version == "x" * 40
    result = parse_cloud_discovery({"schema_version": 1, "edition": 3, "version": []})
    assert result.edition is None and result.version is None


@pytest.mark.parametrize(("running", "minimum", "older"), [
    ("1.0", "2.0", True), ("1.0", "1.0", False), ("2.0", "1.0", False),
    ("unknown", "2.0", False), (None, "2.0", False), ("1.0.dev1", "2.0", False),
    ("1.0+b123.gabc", "2.0", True),
])
def test_version_comparison(running, minimum, older):
    result = parse_cloud_discovery({"schema_version": 1, "min_client_version": minimum}, running_version=running)
    assert result.client_is_older is older
