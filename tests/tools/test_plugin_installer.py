from __future__ import annotations

import subprocess

import pytest

from snodo.tools import plugin_installer as installer


@pytest.mark.parametrize(
    ("interpreter", "environ", "kind"),
    [
        ("/home/user/.local/share/uv/tools/snodo/bin/python", {}, "uv-tool"),
        ("/venv/bin/python", {"VIRTUAL_ENV": "/venv"}, "virtualenv"),
        ("/usr/bin/python", {}, "other"),
    ],
)
def test_detect_install_environment(interpreter, environ, kind):
    result = installer.detect_install_environment(interpreter, environ=environ)
    assert result.kind == kind
    assert result.interpreter == interpreter


@pytest.mark.parametrize("name", ["pkg; rm -rf", "-e .", "git+https://x/y", "pkg==1", "../pkg", "two words", ""])
def test_rejects_non_plain_distribution_names(name):
    with pytest.raises(ValueError, match="Invalid distribution name"):
        installer.validate_distribution_name(name)


@pytest.mark.parametrize("name", ["pkg", "snodo_provider.github", "my-plugin_2"])
def test_accepts_plain_distribution_names(name):
    assert installer.validate_distribution_name(name) == name


def test_catalogue_distribution_is_pinned_to_running_snodo_version(monkeypatch):
    monkeypatch.setattr(installer, "version", lambda package: "7.8.9")
    environment = installer.InstallEnvironment("other", "/python")
    assert installer.build_install_args("snodo-provider-gitlab", environment, uv_available=False) == [
        "/python", "-m", "pip", "install", "snodo-provider-gitlab==7.8.9"
    ]


def test_non_catalogue_distribution_is_unpinned():
    environment = installer.InstallEnvironment("other", "/python")
    assert installer.build_install_args("some-plugin", environment, uv_available=False)[-1] == "some-plugin"


def test_uv_tool_commands_use_uv_when_available():
    environment = installer.InstallEnvironment("uv-tool", "/tool/python")
    assert installer.build_install_args("some-plugin", environment, uv_available=True) == [
        "uv", "pip", "install", "--python", "/tool/python", "some-plugin"
    ]
    assert installer.build_uninstall_args("some-plugin", environment, uv_available=True) == [
        "uv", "pip", "uninstall", "--python", "/tool/python", "some-plugin"
    ]


def test_uv_tool_falls_back_to_interpreter_pip_without_uv():
    environment = installer.InstallEnvironment("uv-tool", "/tool/python")
    assert installer.build_install_args("some-plugin", environment, uv_available=False) == [
        "/tool/python", "-m", "pip", "install", "some-plugin"
    ]


def test_runner_passes_argv_without_shell_and_returns_captured_output():
    calls = []

    def fake_runner(args, **kwargs):
        calls.append((args, kwargs))
        return subprocess.CompletedProcess(args, 3, stdout="out", stderr="err")

    assert installer.run_installer(["pip", "install", "pkg"], runner=fake_runner) == (3, "outerr")
    assert calls == [(["pip", "install", "pkg"], {
        "shell": False, "capture_output": True, "text": True, "check": False
    })]
