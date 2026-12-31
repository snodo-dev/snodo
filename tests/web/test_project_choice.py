from pathlib import Path
from types import SimpleNamespace

from starlette.testclient import TestClient

from snodo.web.app import create_app
from snodo.web.project_choice import chosen_projects, find_project
from snodo.web.projects import Project


def _request(projects, **query):
    return SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(projects=projects)),
        query_params=query,
    )


def test_find_project_by_name():
    alpha = Project("alpha", Path("/work/alpha"))
    beta = Project("beta", Path("/work/beta"))

    assert find_project(_request([alpha, beta]), "beta") is beta


def test_find_project_by_absolute_path():
    alpha = Project("alpha", Path("/work/alpha"))
    beta = Project("beta", Path("/work/beta"))

    assert find_project(_request([alpha, beta]), str(beta.path)) is beta
    assert find_project(_request([alpha, beta]), beta.path) is beta


def test_same_folder_name_finds_first_by_name_and_either_by_path():
    first = Project("app", Path("/work/one/app"))
    second = Project("app", Path("/work/two/app"))
    request = _request([first, second])

    assert find_project(request, "app") is first
    assert find_project(request, str(first.path)) is first
    assert find_project(request, str(second.path)) is second


def test_find_project_unknown_name_and_path_return_none():
    alpha = Project("alpha", Path("/work/alpha"))
    request = _request([alpha])

    assert find_project(request, "missing") is None
    assert find_project(request, "/work/missing") is None


def test_chosen_projects_without_value_returns_all_projects():
    alpha = Project("alpha", Path("/work/alpha"))
    beta = Project("beta", Path("/work/beta"))
    projects = [alpha, beta]

    assert chosen_projects(_request(projects)) == projects
    assert chosen_projects(_request(projects, project="")) is None


def test_chosen_projects_with_known_and_unknown_values():
    alpha = Project("alpha", Path("/work/alpha"))
    beta = Project("beta", Path("/work/beta"))
    projects = [alpha, beta]

    assert chosen_projects(_request(projects, project="beta")) == [beta]
    assert chosen_projects(_request(projects, project=str(alpha.path))) == [alpha]
    assert chosen_projects(_request(projects, project="missing")) is None


def _make_projects(tmp_path):
    alpha = tmp_path / "alpha"
    beta = tmp_path / "beta"
    for project in (alpha, beta):
        (project / ".snodo").mkdir(parents=True)
    return (
        [Project("alpha", alpha.resolve()), Project("beta", beta.resolve())],
        alpha,
        beta,
    )


def test_api_projects_marks_project_containing_start_folder(monkeypatch, tmp_path):
    projects, alpha, _beta = _make_projects(tmp_path)
    monkeypatch.chdir(alpha)

    with TestClient(create_app(projects), base_url="http://localhost") as client:
        response = client.get("/api/projects")

    assert response.status_code == 200
    assert response.json() == [
        {"name": "alpha", "path": str(alpha.resolve()), "current": True},
        {"name": "beta", "path": str(alpha.parent / "beta"), "current": False},
    ]


def test_api_projects_marks_project_started_from_subfolder(monkeypatch, tmp_path):
    projects, alpha, beta = _make_projects(tmp_path)
    nested = alpha / "nested" / "deeper"
    nested.mkdir(parents=True)
    monkeypatch.chdir(nested)

    with TestClient(create_app(projects), base_url="http://localhost") as client:
        current = {row["name"]: row["current"] for row in client.get("/api/projects").json()}

    assert current == {"alpha": True, "beta": False}


def test_api_projects_marks_none_current_started_outside_projects(monkeypatch, tmp_path):
    projects, _alpha, _beta = _make_projects(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    monkeypatch.chdir(outside)

    with TestClient(create_app(projects), base_url="http://localhost") as client:
        current = [row["current"] for row in client.get("/api/projects").json()]

    assert current == [False, False]
