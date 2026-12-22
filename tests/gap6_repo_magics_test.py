"""Tests for the repository-backed magics (PLAN-gaps phase 3b, gap 6).

The four commands -- ``%sysml_repo``, ``%sysml_projects``, ``%sysml_publish``
and ``%sysml_load`` -- live in :mod:`sysmlpy.repo_commands` and are thin
wrappers over :class:`sysmlpy.api.SysMLAPIClient`.  That module deliberately
imports no IPython, so the command layer is exercised head-on here against an
in-process ``http.server`` on 127.0.0.1.  No test reaches a real network host.

The magic methods on :class:`sysmlpy.ipython_magic.SysMLMagics` are checked
only when IPython is installed; otherwise that single test skips and the
command layer carries the coverage.
"""

from __future__ import annotations

import json
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

import sysmlpy
from sysmlpy.api import SysMLAPIClient
from sysmlpy.repo_commands import (
    CommandError,
    RepositoryCommands,
    elements_for_publish,
    find_element,
    parse_options,
    qualified_name,
)

MODEL_SRC = """
package Cookbook {
    part def Lens {
        attribute focal : Real;
    }
    part def Camera {
        attribute aperture : Real;
        part lens : Lens;
    }
}
"""

AMBIGUOUS_SRC = """
package Left {
    part def Camera;
}
package Right {
    part def Camera;
}
"""


# ---------------------------------------------------------------------------
# fixtures and helpers
# ---------------------------------------------------------------------------


class Recorder:
    """Collects what the command layer prints."""

    def __init__(self):
        self.lines = []

    def __call__(self, *args, **kwargs):
        self.lines.append(" ".join(str(arg) for arg in args))

    @property
    def text(self):
        return "\n".join(self.lines)


def parse(source=MODEL_SRC):
    model, errors = sysmlpy.parse(source)
    assert not errors
    return model


@pytest.fixture
def model():
    return parse()


@pytest.fixture
def recorder():
    return Recorder()


class MockRepository:
    """In-memory stand-in for the OMG repository service."""

    def __init__(self):
        self.projects = []
        self.branches = {}
        self.commits = {}
        self.elements = {}
        self.requests = []
        self.bodies = []
        self.base_url = ""

    # -- seeding -------------------------------------------------------
    def add_project(self, name=None):
        project = {
            "@type": "Project",
            "identifier": uuid.uuid4().hex,
            "name": name or "project",
        }
        self.projects.append(project)
        self.branches.setdefault(project["identifier"], [])
        return project

    def add_branch(self, project_id, name="main", head=None):
        branch = {"@type": "Branch", "identifier": uuid.uuid4().hex, "name": name}
        if head is not None:
            branch["head"] = {"identifier": head}
        self.branches.setdefault(project_id, []).append(branch)
        return branch

    def add_commit(self, commit_id, elements):
        self.commits[commit_id] = {"@type": "Commit", "identifier": commit_id}
        self.elements[commit_id] = list(elements)
        return commit_id

    # -- inspection ----------------------------------------------------
    def posts(self):
        return [row for row in self.requests if row[0] == "POST"]

    def paths(self):
        return [row[1] for row in self.requests]

    def payloads(self):
        """Element payloads carried by the most recent commit POST."""
        for body in reversed(self.bodies):
            if body.get("@type") == "Commit":
                return [
                    change["payload"] for change in body.get("change", [])
                ]
        return []

    def commit_bodies(self):
        """The ``Commit`` request bodies posted so far, oldest first."""
        return [body for body in self.bodies if body.get("@type") == "Commit"]


class RepositoryHandler(BaseHTTPRequestHandler):
    server_version = "SysMLRepositoryMock/1.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, format, *args):  # keep pytest output quiet
        pass

    # -- plumbing ------------------------------------------------------
    @property
    def repo(self):
        return self.server.repository

    def _body(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        if not raw:
            return None
        return json.loads(raw.decode("utf-8"))

    def _send(self, payload, status=200):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _parts(self):
        path = self.path.split("?", 1)[0]
        return [chunk for chunk in path.split("/") if chunk]

    def _find_project(self, identifier):
        for project in self.repo.projects:
            if project["identifier"] == identifier:
                return project
        return None

    def _find_branch(self, project_id, branch_id):
        for branch in self.repo.branches.get(project_id, []):
            if branch["identifier"] == branch_id:
                return branch
        return None

    # -- routes --------------------------------------------------------
    def do_GET(self):
        parts = self._parts()
        self.repo.requests.append(("GET", "/" + "/".join(parts), None))
        if parts == ["projects"]:
            return self._send(self.repo.projects)
        if parts and parts[0] == "projects":
            project = self._find_project(parts[1])
            if project is None:
                return self._send({"message": "no such project"}, 404)
            if len(parts) == 2:
                return self._send(project)
            if len(parts) == 3 and parts[2] == "branches":
                return self._send(self.repo.branches.get(project["identifier"], []))
            if len(parts) == 4 and parts[2] == "branches":
                branch = self._find_branch(project["identifier"], parts[3])
                if branch is None:
                    return self._send({"message": "no such branch"}, 404)
                return self._send(branch)
            if len(parts) == 4 and parts[2] == "commits":
                commit = self.repo.commits.get(parts[3])
                if commit is None:
                    return self._send({"message": "no such commit"}, 404)
                return self._send(commit)
            if len(parts) == 5 and parts[2] == "commits" and parts[4] == "elements":
                return self._send(self.repo.elements.get(parts[3], []))
        return self._send({"message": "unhandled GET"}, 404)

    def do_POST(self):
        parts = self._parts()
        body = self._body()
        self.repo.requests.append(("POST", "/" + "/".join(parts), body))
        self.repo.bodies.append(body or {})
        if parts == ["projects"]:
            if not isinstance(body, dict) or body.get("@type") != "Project":
                return self._send({"message": "expected a Project body"}, 400)
            project = {
                "@type": "Project",
                "identifier": uuid.uuid4().hex,
                "name": body.get("name"),
            }
            if body.get("description"):
                project["description"] = body["description"]
            self.repo.projects.append(project)
            self.repo.branches.setdefault(project["identifier"], [])
            return self._send(project, 201)
        if len(parts) == 3 and parts[0] == "projects" and parts[2] == "branches":
            project = self._find_project(parts[1])
            if project is None:
                return self._send({"message": "no such project"}, 404)
            if not isinstance(body, dict) or body.get("@type") != "Branch":
                return self._send({"message": "expected a Branch body"}, 400)
            branch = {
                "@type": "Branch",
                "identifier": uuid.uuid4().hex,
                "name": body.get("name"),
            }
            if body.get("head"):
                branch["head"] = dict(body["head"])
            self.repo.branches.setdefault(project["identifier"], []).append(branch)
            return self._send(branch, 201)
        if len(parts) == 3 and parts[0] == "projects" and parts[2] == "commits":
            project = self._find_project(parts[1])
            if project is None:
                return self._send({"message": "no such project"}, 404)
            if not isinstance(body, dict) or body.get("@type") != "Commit":
                return self._send({"message": "expected a Commit body"}, 400)
            commit_id = uuid.uuid4().hex
            self.repo.commits[commit_id] = {
                "@type": "Commit",
                "identifier": commit_id,
                "change": body.get("change", []),
            }
            self.repo.elements[commit_id] = [
                change.get("payload")
                for change in body.get("change", [])
                if isinstance(change, dict) and isinstance(change.get("payload"), dict)
            ]
            return self._send(self.repo.commits[commit_id], 201)
        return self._send({"message": "unhandled POST"}, 404)


@pytest.fixture
def repository():
    repo = MockRepository()
    server = ThreadingHTTPServer(("127.0.0.1", 0), RepositoryHandler)
    setattr(server, "repository", repo)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        repo.base_url = f"http://127.0.0.1:{server.server_address[1]}"
        yield repo
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.fixture
def client(repository):
    return SysMLAPIClient(base_url=repository.base_url, timeout=10.0)


@pytest.fixture
def commands(model, client, recorder):
    return RepositoryCommands(lambda: model, client=client, out=recorder)


# ---------------------------------------------------------------------------
# element lookup and publishing payloads
# ---------------------------------------------------------------------------


def test_qualified_name_skips_the_generated_model_root(model):
    camera = find_element(model, "Camera")
    assert qualified_name(camera) == "Cookbook::Camera"
    assert qualified_name(find_element(model, "focal")) == "Cookbook::Lens::focal"


def test_find_element_by_qualified_path(model):
    assert find_element(model, "Cookbook::Lens").name == "Lens"


def test_find_element_rejects_unknown_name(model):
    with pytest.raises(CommandError) as caught:
        find_element(model, "Nope")
    assert "Nope" in str(caught.value)


def test_find_element_reports_ambiguity():
    model = parse(AMBIGUOUS_SRC)
    with pytest.raises(CommandError) as caught:
        find_element(model, "Camera")
    message = str(caught.value)
    assert "ambiguous" in message
    assert "Left::Camera" in message
    assert "Right::Camera" in message


def test_find_element_needs_a_model():
    with pytest.raises(CommandError):
        find_element(None, "Camera")


def test_elements_for_publish_builds_owned_payloads(model):
    payloads = elements_for_publish(model, find_element(model, "Camera"))
    assert len(payloads) == 3
    root, aperture, lens = payloads
    assert root["@type"].endswith("Definition")
    assert root["declaredName"] == "Camera"
    assert "owner" not in root
    assert aperture["declaredName"] == "aperture"
    assert aperture["owner"]["identifier"] == root["identifier"]
    assert lens["owner"]["identifier"] == root["identifier"]
    assert all("qualifiedName" not in payload for payload in payloads)


def test_elements_for_publish_identifiers_are_stable(model):
    camera = find_element(model, "Camera")
    first = elements_for_publish(model, camera)
    second = elements_for_publish(model, camera)
    assert [item["identifier"] for item in first] == [
        item["identifier"] for item in second
    ]


def test_elements_for_publish_derived_flag_adds_qualified_names(model):
    payloads = elements_for_publish(
        model, find_element(model, "Camera"), include_derived=True
    )
    assert payloads[0]["qualifiedName"] == "Cookbook::Camera"
    assert payloads[1]["qualifiedName"] == "Cookbook::Camera::aperture"
    assert payloads[2]["qualifiedName"] == "Cookbook::Camera::lens"


def test_elements_for_publish_payloads_are_json_serialisable(model):
    payloads = elements_for_publish(
        model, find_element(model, "Cookbook"), include_derived=True
    )
    assert json.loads(json.dumps(payloads)) == payloads


def test_publish_payloads_round_trip_through_interchange(model):
    from sysmlpy.interchange import elements_to_interchange, from_interchange

    payloads = elements_for_publish(model, find_element(model, "Camera"))
    loaded = from_interchange(elements_to_interchange(payloads))
    text = loaded.dump()
    assert "Camera" in text
    assert "lens" in text


def test_elements_for_publish_needs_an_element(model):
    with pytest.raises(CommandError):
        elements_for_publish(model, None)


# ---------------------------------------------------------------------------
# option parsing
# ---------------------------------------------------------------------------


def test_parse_options_accepts_both_value_spellings():
    options, positional = parse_options(
        "-d --project=Demo --branch dev Camera",
        command="sysml_publish",
        value_options=(("--project", "project"), ("--branch", "branch")),
        flags=(("-d", "derived"),),
    )
    assert options["project"] == "Demo"
    assert options["branch"] == "dev"
    assert options["derived"] is True
    assert positional == ["Camera"]


def test_parse_options_quotes_names():
    options, positional = parse_options(
        '--name="with space"', command="sysml_load",
        value_options=(("--name", "name"),),
    )
    assert options["name"] == "with space"
    assert positional == []


def test_parse_options_rejects_unknown_option():
    with pytest.raises(CommandError) as caught:
        parse_options(
            "--nope=1 Camera",
            command="sysml_publish",
            value_options=(("--project", "project"),),
        )
    assert "unknown option" in str(caught.value)
    assert "--project=VALUE" in str(caught.value)


def test_parse_options_requires_a_value():
    with pytest.raises(CommandError) as caught:
        parse_options(
            "--project", command="sysml_publish",
            value_options=(("--project", "project"),),
        )
    assert "needs a value" in str(caught.value)


# ---------------------------------------------------------------------------
# %repo
# ---------------------------------------------------------------------------


def test_repo_defaults_to_the_pilot_environment_variable(monkeypatch, recorder):
    monkeypatch.setenv("ISYSML_API_BASE_PATH", "http://127.0.0.1:9555")
    monkeypatch.delenv("SYSML_API_BASE", raising=False)
    monkeypatch.delenv("SYSML2_API_BASE", raising=False)
    commands = RepositoryCommands(out=recorder)
    assert commands.repo("") == "http://127.0.0.1:9555"
    assert "http://127.0.0.1:9555" in recorder.text
    assert "token: anonymous" in recorder.text


def test_repo_reports_a_configured_token(monkeypatch, recorder):
    monkeypatch.setenv("ISYSML_API_BASE_PATH", "http://127.0.0.1:9555")
    monkeypatch.setenv("SYSML_API_TOKEN", "secret-token")
    commands = RepositoryCommands(out=recorder)
    commands.repo("")
    assert "token: configured" in recorder.text
    assert "secret-token" not in recorder.text


def test_repo_sets_the_base_path(client, recorder):
    commands = RepositoryCommands(client=client, out=recorder)
    assert commands.repo("http://127.0.0.1:9600") == "http://127.0.0.1:9600"
    assert commands.client.base_url == "http://127.0.0.1:9600"
    assert "api base path set to" in recorder.text


def test_repo_keeps_the_token_when_rebinding(client, recorder):
    token_client = SysMLAPIClient(
        base_url=client.base_url, token="secret-token", timeout=10.0
    )
    commands = RepositoryCommands(client=token_client, out=recorder)
    commands.repo("http://127.0.0.1:9601")
    assert commands.client.token == "secret-token"


def test_repo_rejects_a_path_without_scheme(client, recorder):
    commands = RepositoryCommands(client=client, out=recorder)
    with pytest.raises(CommandError):
        commands.repo("relative/path")


# ---------------------------------------------------------------------------
# %projects
# ---------------------------------------------------------------------------


def test_projects_reports_an_empty_repository(commands, recorder):
    assert commands.projects("") == []
    assert "no projects" in recorder.text


def test_projects_lists_name_and_uuid(commands, recorder, repository):
    repository.add_project("Alpha")
    repository.add_project("Beta")
    rows = commands.projects("")
    assert len(rows) == 2
    text = recorder.text
    assert "Alpha" in text
    assert "Beta" in text
    assert rows[0]["identifier"] in text
    assert "uuid" in text


def test_projects_takes_no_arguments(commands):
    with pytest.raises(CommandError):
        commands.projects("--nope")


# ---------------------------------------------------------------------------
# %publish
# ---------------------------------------------------------------------------


def test_publish_creates_project_branch_and_commit(commands, repository):
    result = commands.publish("Camera")

    assert result["project"] == "Cookbook"
    assert result["branch"] == "main"
    assert result["elements"] == 3
    assert [row[1] for row in repository.posts()] == [
        "/projects",
        f"/projects/{result['project_identifier']}/branches",
        f"/projects/{result['project_identifier']}/commits",
    ]
    assert repository.requests[0][:2] == ("GET", "/projects")
    payloads = repository.payloads()
    assert [item["declaredName"] for item in payloads] == [
        "Camera",
        "aperture",
        "lens",
    ]
    assert set(repository.commit_bodies()[0]) == {"@type", "change"}


def test_publish_reuses_an_existing_project_and_branch(commands, repository):
    project = repository.add_project("Cookbook")
    repository.add_branch(project["identifier"], "main", head="c0ffee")
    result = commands.publish("Camera")

    assert result["project_identifier"] == project["identifier"]
    assert [row[1] for row in repository.posts()] == [
        f"/projects/{project['identifier']}/commits"
    ]
    # Lineage is server-derived (``CommitRequest`` has no ``previous`` member).
    assert "previous" not in repository.commit_bodies()[-1]


def test_publish_honours_project_and_branch_options(commands, repository):
    project = repository.add_project("Demo")
    repository.add_branch(project["identifier"], "dev", head="cafe")
    result = commands.publish("--project=Demo --branch=dev Camera")

    assert result["project"] == "Demo"
    assert result["branch"] == "dev"
    assert result["project_identifier"] == project["identifier"]
    assert "previous" not in repository.commit_bodies()[-1]


def test_publish_creates_a_missing_branch(commands, repository):
    project = repository.add_project("Cookbook")
    repository.add_branch(project["identifier"], "main", head="cafe")
    result = commands.publish("--branch=feature Camera")

    assert result["branch"] == "feature"
    assert any(
        row[1] == f"/projects/{project['identifier']}/branches"
        for row in repository.posts()
    )
    assert "previous" not in repository.commit_bodies()[-1]


def test_publish_derived_flag_sends_qualified_names(commands, repository):
    commands.publish("-d Camera")
    payloads = repository.payloads()
    assert payloads[0]["qualifiedName"] == "Cookbook::Camera"
    assert payloads[2]["qualifiedName"] == "Cookbook::Camera::lens"


def test_publish_without_derived_flag_sends_no_qualified_names(
    commands, repository
):
    commands.publish("Camera")
    assert all(
        "qualifiedName" not in payload for payload in repository.payloads()
    )


def test_publish_reports_the_commit(client, recorder, repository, model):
    project = repository.add_project("Cookbook")
    repository.add_branch(project["identifier"], "main", head="cafe")
    commands = RepositoryCommands(lambda: model, client=client, out=recorder)
    result = commands.publish("Camera")

    assert "published 3 element(s) rooted at Camera" in recorder.text
    assert f"commit: {result['commit']}" in recorder.text
    assert result["commit"] == next(iter(repository.commits))


def test_publish_needs_one_element_name(commands):
    with pytest.raises(CommandError):
        commands.publish("")
    with pytest.raises(CommandError):
        commands.publish("Camera Lens")


def test_publish_unknown_element(commands):
    with pytest.raises(CommandError):
        commands.publish("Nope")


def test_publish_unknown_option(commands):
    with pytest.raises(CommandError):
        commands.publish("--nope=1 Camera")


def test_publish_without_a_session_model(client, recorder):
    commands = RepositoryCommands(lambda: None, client=client, out=recorder)
    with pytest.raises(CommandError) as caught:
        commands.publish("Camera")
    assert "no session model" in str(caught.value)


def test_publish_surfaces_service_errors(client, recorder, model):
    dead = SysMLAPIClient(base_url="http://127.0.0.1:1", timeout=1.0)
    commands = RepositoryCommands(lambda: model, client=dead, out=recorder)
    with pytest.raises(CommandError):
        commands.publish("Camera")


# ---------------------------------------------------------------------------
# %load
# ---------------------------------------------------------------------------


def _seed_published(repository, model, project_name="Cookbook"):
    project = repository.add_project(project_name)
    elements = elements_for_publish(model, find_element(model, "Cookbook"))
    commit_id = repository.add_commit(uuid.uuid4().hex, elements)
    branch = repository.add_branch(project["identifier"], "main", head=commit_id)
    project["defaultBranch"] = {"identifier": branch["identifier"]}
    return project, branch, commit_id, elements


def test_load_by_project_name(commands, recorder, repository, model):
    project, branch, commit_id, elements = _seed_published(repository, model)
    loaded = commands.load("--name=Cookbook")

    assert loaded is not None
    assert "Cookbook" in loaded.dump()
    assert commands.last_target == "model"
    assert f"loaded {len(elements)} element(s)" in recorder.text
    assert commit_id in recorder.text


def test_load_by_project_identifier(commands, repository, model):
    project, branch, commit_id, elements = _seed_published(repository, model)
    loaded = commands.load(f"--id={project['identifier']}")
    assert "Cookbook" in loaded.dump()


def test_load_target_name(commands, recorder, repository, model):
    _seed_published(repository, model)
    commands.load("--name=Cookbook restored")
    assert commands.last_target == "restored"
    assert "into restored" in recorder.text


def test_load_honours_the_branch_option(commands, repository, model):
    project, main_branch, main_commit, _ = _seed_published(repository, model)
    dev_commit = repository.add_commit(
        uuid.uuid4().hex,
        elements_for_publish(model, find_element(model, "Camera")),
    )
    repository.add_branch(project["identifier"], "dev", head=dev_commit)

    loaded = commands.load("--name=Cookbook --branch=dev")
    text = loaded.dump()
    assert "Camera" in text
    assert "Cookbook" not in text


def test_load_needs_an_identifier_or_a_name(commands):
    with pytest.raises(CommandError) as caught:
        commands.load("")
    assert "--id" in str(caught.value)


def test_load_rejects_id_and_name_together(commands):
    with pytest.raises(CommandError):
        commands.load("--id=abc --name=Cookbook")


def test_load_rejects_unknown_project(commands):
    with pytest.raises(CommandError) as caught:
        commands.load("--name=Missing")
    assert "no project named Missing" in str(caught.value)


def test_load_rejects_unknown_identifier(commands):
    with pytest.raises(CommandError) as caught:
        commands.load("--id=deadbeef")
    assert "no project with identifier deadbeef" in str(caught.value)


def test_load_rejects_unknown_branch(commands, repository, model):
    _seed_published(repository, model)
    with pytest.raises(CommandError) as caught:
        commands.load("--name=Cookbook --branch=nope")
    assert "no branch named nope" in str(caught.value)


def test_load_reports_a_branch_without_head(commands, repository, model):
    project = repository.add_project("Cookbook")
    repository.add_branch(project["identifier"], "main", head=None)
    with pytest.raises(CommandError) as caught:
        commands.load("--name=Cookbook")
    assert "declares no head" in str(caught.value)


def test_load_reports_an_empty_commit(commands, repository, model):
    project = repository.add_project("Cookbook")
    commit_id = repository.add_commit(uuid.uuid4().hex, [])
    repository.add_branch(project["identifier"], "main", head=commit_id)
    with pytest.raises(CommandError) as caught:
        commands.load("--name=Cookbook")
    assert "holds no elements" in str(caught.value)


def test_load_falls_back_to_the_first_branch(commands, repository, model):
    project = repository.add_project("Cookbook")
    elements = elements_for_publish(model, find_element(model, "Camera"))
    commit_id = repository.add_commit(uuid.uuid4().hex, elements)
    repository.add_branch(project["identifier"], "trunk", head=commit_id)
    loaded = commands.load("--name=Cookbook")
    assert "Camera" in loaded.dump()


def test_load_takes_at_most_one_target(commands, repository, model):
    _seed_published(repository, model)
    with pytest.raises(CommandError):
        commands.load("--name=Cookbook one two")


def test_bind_pushes_model_sysml_and_target(commands, model):
    pushed = []

    class FakeShell:
        def push(self, namespace):
            pushed.append(namespace)

    commands.bind(FakeShell(), model, "restored")
    assert pushed
    namespace = pushed[0]
    assert namespace["model"] is model
    assert namespace["_sysml"] is model
    assert namespace["restored"] is model


# ---------------------------------------------------------------------------
# dispatch and module hygiene
# ---------------------------------------------------------------------------


def test_run_dispatches_the_four_commands(commands, repository):
    repository.add_project("Alpha")
    assert commands.run("projects") is not None
    assert commands.run("repo") == commands.client.base_url


def test_run_rejects_unknown_commands(commands):
    with pytest.raises(CommandError) as caught:
        commands.run("push")
    assert "unknown repository command" in str(caught.value)


def test_command_layer_imports_no_ipython():
    source = Path(
        sysmlpy.repo_commands.__file__
    ).read_text(encoding="utf-8")
    assert "import IPython" not in source
    assert "from IPython" not in source
    assert "ipython_magic" not in source


def test_magics_expose_the_repository_commands():
    pytest.importorskip("IPython")
    from sysmlpy.ipython_magic import SysMLMagics

    for attribute in (
        "sysml_repo",
        "sysml_projects",
        "sysml_publish",
        "sysml_load",
        "_run_repo_command",
    ):
        assert hasattr(SysMLMagics, attribute)
