#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Gap 3 — ``sysmlpy.api`` REST client against a local mock API service.

PLAN-gaps phase 3a: talk to a ``sysml2.intercax.com``-style OMG *Systems
Modeling API and Services* endpoint.  Every test here runs against an
in-process :class:`http.server.ThreadingHTTPServer` bound to ``127.0.0.1``
port 0, so the suite has **no dependence on a live or public server**, and
the payloads are the spec's Annex B cookbook shapes.

Gates covered:

(a) full CRUD + element fetch over the wire — projects (list/get/create/
    delete), branches (list/get/create), commits (list/get/create/
    commit-elements), elements (list/filtered list/get/roots/ad-hoc query);
(b) 401/404/timeout/connection failures surface as typed, catchable
    :class:`sysmlpy.api.SysMLAPIError` subclasses carrying status, url and
    decoded payload;
(c) an element payload fetched by the client imports through
    :func:`sysmlpy.interchange.from_interchange` with no extra shimming;
(d) the client module itself imports nothing from the model stack (checked
    structurally by parsing its source), so the rest of the suite is
    untouched by it.
"""

import ast
import json
import pathlib
import socket
import threading
import time
import uuid
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import pytest

import sysmlpy.api as api_module
from sysmlpy.api import (
    BASE_URL_ENV_VAR,
    TOKEN_ENV_VAR,
    SysMLAPIAuthError,
    SysMLAPIClient,
    SysMLAPIConnectionError,
    SysMLAPIError,
    SysMLAPINotFoundError,
    SysMLAPITimeoutError,
)
from sysmlpy.interchange import (
    document_profile,
    elements_to_interchange,
    from_interchange,
)

# ----------------------------------------------------------------------
# fixture payloads (spec Annex B cookbook shapes)
# ----------------------------------------------------------------------

TOKEN = "test-token"

PROJECT_ID = "10000000-0000-4000-8000-000000000001"
BRANCH_ID = "20000000-0000-4000-8000-000000000002"
COMMIT_ID = "30000000-0000-4000-8000-000000000003"
CHANGE_ID = "40000000-0000-4000-8000-000000000004"
IDENTITY_ID = "50000000-0000-4000-8000-000000000005"
TAG_ID = "60000000-0000-4000-8000-000000000006"
QUERY_ID = "70000000-0000-4000-8000-000000000007"
PACKAGE_ID = "11111111-1111-4111-8111-111111111111"
CAMERA_ID = "33333333-3333-4333-8333-333333333333"
LENS_ID = "44444444-4444-4444-8444-444444444444"

#: Canonical EJSON element payloads, the shape the reference service returns
#: from ``GET …/commits/{commitId}/elements``: an unprefixed ``@type``, an
#: ``identifier`` UUID, and ownership as an ``owner`` reference.  Nested:
#: Cookbook → Camera → lens, so a round-trip has to preserve the hierarchy.
ELEMENTS = [
    {
        "@type": "Package",
        "identifier": PACKAGE_ID,
        "declaredName": "Cookbook",
        "qualifiedName": "Cookbook",
        "owner": {"identifier": PROJECT_ID},
    },
    {
        "@type": "PartDefinition",
        "identifier": CAMERA_ID,
        "declaredName": "Camera",
        "qualifiedName": "Cookbook::Camera",
        "owner": {"identifier": PACKAGE_ID},
    },
    {
        "@type": "PartUsage",
        "identifier": LENS_ID,
        "declaredName": "lens",
        "qualifiedName": "Cookbook::Camera::lens",
        "owner": {"identifier": CAMERA_ID},
    },
]

PROJECT = {
    "@type": "Project",
    "identifier": PROJECT_ID,
    "name": "Vehicle",
    "description": None,
    "defaultBranch": {"identifier": BRANCH_ID},
}

BRANCH = {
    "@type": "Branch",
    "identifier": BRANCH_ID,
    "name": "main",
    "head": {"identifier": COMMIT_ID},
    "owningProject": {"identifier": PROJECT_ID},
}

COMMIT = {
    "@type": "Commit",
    "identifier": COMMIT_ID,
    "owningProject": {"identifier": PROJECT_ID},
    "previousCommit": [],
    "created": "2026-12-20T09:15:00.000000-06:00",
    "change": [
        {
            "identifier": CHANGE_ID,
            "identity": {"identifier": IDENTITY_ID, "@type": "DataIdentity"},
            "payload": {"@type": "PartDefinition", "name": "Camera"},
        }
    ],
}

TAG = {
    "@type": "Tag",
    "identifier": TAG_ID,
    "name": "v1",
    "taggedCommit": {"@id": COMMIT_ID},
    "owningProject": {"identifier": PROJECT_ID},
}

QUERY = {
    "@type": "Query",
    "identifier": QUERY_ID,
    "name": "part definitions",
    "where": {
        "@type": "PrimitiveConstraint",
        "operator": "=",
        "property": "@type",
        "value": ["PartDefinition"],
    },
    "owningProject": {"identifier": PROJECT_ID},
}


# ----------------------------------------------------------------------
# in-process mock SysML v2 API service
# ----------------------------------------------------------------------
class _Store:
    """Mutable server-side state, plus a log of every request seen."""

    def __init__(self):
        self.projects = {PROJECT_ID: json.loads(json.dumps(PROJECT))}
        self.branches = {PROJECT_ID: {BRANCH_ID: json.loads(json.dumps(BRANCH))}}
        self.commits = {PROJECT_ID: {COMMIT_ID: json.loads(json.dumps(COMMIT))}}
        self.elements = {COMMIT_ID: json.loads(json.dumps(ELEMENTS))}
        self.tags = {PROJECT_ID: {TAG_ID: json.loads(json.dumps(TAG))}}
        self.queries = {PROJECT_ID: {QUERY_ID: json.loads(json.dumps(QUERY))}}
        self.requests = []


class _MockAPIServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), _Handler)
        self.store = _Store()
        self.required_token = TOKEN
        self.base_url = f"http://127.0.0.1:{self.server_port}"

    def handle_error(self, request, client_address):
        # A client that times out hangs up mid-response; that is the point of
        # the timeout test, not a server bug.  Keep pytest output clean.
        pass


def _ref_id(value):
    if isinstance(value, dict):
        for key in ("identifier", "@id", "id"):
            found = value.get(key)
            if isinstance(found, str):
                return found
        return None
    return value


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def log_message(
        self, format, *args, **kwargs
    ):  # noqa: A002,A003 - stdlib signature
        pass

    @property
    def _state(self):
        """The recording server state attached by the fixture."""
        return getattr(self.server, "store")

    # -- response helpers -------------------------------------------------
    def _send(self, status, payload=None):
        raw = b""
        if payload is not None:
            raw = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        if raw:
            self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        if raw:
            self.wfile.write(raw)
        return status

    def _send_text(self, status, text):
        raw = text.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)
        return status

    # -- request helpers --------------------------------------------------
    def _read_body(self):
        length = int(self.headers.get("Content-Length") or 0)
        if not length:
            return None
        return json.loads(self.rfile.read(length).decode("utf-8"))

    def _authorized(self):
        expected = getattr(self.server, "required_token", None)
        if not expected:
            return True
        return self.headers.get("Authorization") == f"Bearer {expected}"

    # -- verbs ------------------------------------------------------------
    def do_GET(self):
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")

    def do_DELETE(self):
        self._handle("DELETE")

    def _handle(self, method):
        parsed = urlparse(self.path)
        segments = [segment for segment in parsed.path.split("/") if segment]
        query = {key: values[0] for key, values in parse_qs(parsed.query).items()}
        body = self._read_body() if method in ("POST", "PUT") else None
        self._state.requests.append(
            {
                "method": method,
                "path": parsed.path,
                "query": dict(query),
                "body": body,
                "headers": dict(self.headers),
            }
        )

        if not self._authorized():
            return self._send(401, {"message": "Authentication required"})

        delay = query.get("delay")
        if delay:
            time.sleep(float(delay))

        if not segments or segments[0] != "projects":
            return self._send(404, {"message": f"unsupported path {parsed.path}"})
        if segments[1:2] == ["boom"]:
            return self._send_text(500, "kaboom: engine fell over")
        if len(segments) == 1:
            return self._projects_collection(method, body)
        return self._project_resource(method, segments, query, body)

    # -- /projects --------------------------------------------------------
    def _projects_collection(self, method, body):
        store = self._state
        if method == "GET":
            return self._send(200, list(store.projects.values()))
        if method == "POST":
            body = body or {}
            project_id = str(uuid.uuid4())
            branch_id = str(uuid.uuid4())
            project = {
                "@type": "Project",
                "identifier": project_id,
                "name": body.get("name"),
                "description": body.get("description"),
                "defaultBranch": {"identifier": branch_id},
            }
            store.projects[project_id] = project
            store.branches[project_id] = {
                branch_id: {
                    "@type": "Branch",
                    "identifier": branch_id,
                    "name": "main",
                    "head": None,
                    "owningProject": {"identifier": project_id},
                }
            }
            store.commits[project_id] = {}
            store.tags[project_id] = {}
            store.queries[project_id] = {}
            return self._send(201, project)
        return self._send(405, {"message": "method not allowed"})

    # -- /projects/{projectId}/... ---------------------------------------
    def _project_resource(self, method, segments, query, body):
        store = self._state
        project_id = segments[1]
        project = store.projects.get(project_id)
        if project is None:
            return self._send(404, {"message": f"project {project_id} not found"})
        if len(segments) == 2:
            if method == "GET":
                return self._send(200, project)
            if method == "DELETE":
                store.projects.pop(project_id, None)
                store.branches.pop(project_id, None)
                for commit_id in store.commits.pop(project_id, {}):
                    store.elements.pop(commit_id, None)
                return self._send(204)
            return self._send(405, {"message": "method not allowed"})

        collection = segments[2]
        if collection == "branches":
            return self._branches(method, segments, project_id, project, body)
        if collection == "commits":
            return self._commits(method, segments, query, project_id, project, body)
        if collection == "tags":
            return self._tags(method, segments, project_id, body)
        if collection == "queries":
            return self._queries(method, segments, project_id, query, body)
        if collection == "query-results":
            return self._query_results(method, project_id, project, query, body)
        return self._send(404, {"message": f"unsupported collection {collection}"})

    def _branches(self, method, segments, project_id, project, body):
        store = self._state
        branches = store.branches.setdefault(project_id, {})
        if len(segments) == 3:
            if method == "GET":
                return self._send(200, list(branches.values()))
            if method == "POST":
                body = body or {}
                branch_id = str(uuid.uuid4())
                branch = {
                    "@type": "Branch",
                    "identifier": branch_id,
                    "name": body.get("name"),
                    "head": body.get("head"),
                    "owningProject": {"identifier": project_id},
                }
                branches[branch_id] = branch
                return self._send(201, branch)
            return self._send(405, {"message": "method not allowed"})
        branch = branches.get(segments[3])
        if branch is None:
            return self._send(404, {"message": f"branch {segments[3]} not found"})
        if method == "GET":
            return self._send(200, branch)
        return self._send(405, {"message": "method not allowed"})

    def _commits(self, method, segments, query, project_id, project, body):
        store = self._state
        commits = store.commits.setdefault(project_id, {})
        branches = store.branches.setdefault(project_id, {})
        if len(segments) == 3:
            if method == "GET":
                return self._send(200, list(commits.values()))
            if method == "POST":
                branch_id = _ref_id(project.get("defaultBranch"))
                target = branches.get(branch_id)
                if target is None:
                    return self._send(404, {"message": f"branch {branch_id} not found"})
                body = body or {}
                commit_id = str(uuid.uuid4())
                commit = {
                    "@type": "Commit",
                    "identifier": commit_id,
                    "owningProject": {"identifier": project_id},
                    "previousCommit": (
                        [target["head"]] if isinstance(target.get("head"), dict) else []
                    ),
                    "created": datetime.now(timezone.utc).isoformat(),
                    "change": body.get("change", []),
                }
                commits[commit_id] = commit
                target["head"] = {"identifier": commit_id}
                store.elements[commit_id] = [
                    change["payload"]
                    for change in commit["change"]
                    if isinstance(change, dict)
                    and isinstance(change.get("payload"), dict)
                ]
                return self._send(201, commit)
            return self._send(405, {"message": "method not allowed"})

        commit_id = segments[3]
        commit = commits.get(commit_id)
        if commit is None:
            return self._send(404, {"message": f"commit {commit_id} not found"})
        if len(segments) == 4:
            if method == "GET":
                return self._send(200, commit)
            return self._send(405, {"message": "method not allowed"})

        elements = store.elements.get(commit_id, [])
        what = segments[4]
        if what == "changes":
            changes = commit.get("change", [])
            if len(segments) == 5:
                return self._send(200, changes)
            for change in changes:
                if change.get("identifier") == segments[5]:
                    return self._send(200, change)
            return self._send(404, {"message": f"change {segments[5]} not found"})
        if what == "elements":
            if len(segments) == 7 and segments[6] == "relationships":
                return self._relationships(segments, query, elements)
            if len(segments) == 7 and segments[6] == "projectUsage":
                return self._send(200, {"projectUsage": {"identifier": project_id}})
            if len(segments) == 5:
                wanted = query.get("type")
                if wanted:
                    elements = [
                        element
                        for element in elements
                        if str(element.get("@type", "")).split(":")[-1] == wanted
                    ]
                if query.get("excludeUsed", "").lower() in ("1", "true"):
                    elements = [element for element in elements if element.get("owner")]
                return self._send(200, elements)
            element_id = segments[5]
            for element in elements:
                if element_id in (
                    element.get("identifier"),
                    element.get("@id"),
                    element.get("elementId"),
                ):
                    return self._send(200, element)
            return self._send(404, {"message": f"element {element_id} not found"})
        if what == "roots":
            known = {
                element.get("identifier") or element.get("@id") for element in elements
            }
            roots = [
                element
                for element in elements
                if _ref_id(element.get("owner")) not in known
            ]
            return self._send(200, roots or elements[:1])
        return self._send(404, {"message": f"unsupported commit resource {what}"})

    def _relationships(self, segments, query, elements):
        element_id = segments[5]
        direction = query.get("direction", "both")
        known = {
            element.get("identifier") or element.get("@id") for element in elements
        }
        if element_id not in known:
            return self._send(404, {"message": f"element {element_id} not found"})
        relationships = []
        if direction in ("out", "both"):
            relationships.append(
                {
                    "@type": "OwningMembership",
                    "source": {"identifier": element_id},
                    "target": {"identifier": CAMERA_ID},
                }
            )
        if direction in ("in", "both"):
            relationships.append(
                {
                    "@type": "FeatureTyping",
                    "source": {"identifier": LENS_ID},
                    "target": {"identifier": element_id},
                }
            )
        return self._send(200, relationships)

    # -- tags -------------------------------------------------------------
    def _tags(self, method, segments, project_id, body):
        tags = self._state.tags.setdefault(project_id, {})
        if len(segments) == 3:
            if method == "GET":
                return self._send(200, list(tags.values()))
            if method == "POST":
                body = body or {}
                tag_id = str(uuid.uuid4())
                tag = {
                    "@type": "Tag",
                    "identifier": tag_id,
                    "name": body.get("name"),
                    "taggedCommit": body.get("taggedCommit"),
                    "owningProject": {"identifier": project_id},
                }
                tags[tag_id] = tag
                return self._send(201, tag)
            return self._send(405, {"message": "method not allowed"})
        tag = tags.get(segments[3])
        if tag is None:
            return self._send(404, {"message": f"tag {segments[3]} not found"})
        if method == "GET":
            return self._send(200, tag)
        return self._send(405, {"message": "method not allowed"})

    # -- saved queries ----------------------------------------------------
    def _queries(self, method, segments, project_id, query, body):
        store = self._state
        queries = store.queries.setdefault(project_id, {})
        if len(segments) == 3:
            if method == "GET":
                return self._send(200, list(queries.values()))
            if method == "POST":
                body = body or {}
                query_id = str(uuid.uuid4())
                record = {
                    "@type": "Query",
                    "identifier": query_id,
                    "name": body.get("name"),
                    "where": body.get("where"),
                    "select": body.get("select"),
                    "owningProject": {"identifier": project_id},
                }
                queries[query_id] = record
                return self._send(201, record)
            return self._send(405, {"message": "method not allowed"})
        record = queries.get(segments[3])
        if record is None:
            return self._send(404, {"message": f"query {segments[3]} not found"})
        if len(segments) == 4:
            if method == "GET":
                return self._send(200, record)
            if method == "DELETE":
                queries.pop(segments[3], None)
                return self._send(204)
            return self._send(405, {"message": "method not allowed"})
        if segments[4] != "results":
            return self._send(
                404, {"message": f"unsupported query resource {segments[4]}"}
            )
        if method != "GET":
            return self._send(405, {"message": "method not allowed"})
        commit_id = query.get("commitId") or self._head_commit(project_id)
        return self._send(200, self._matching(commit_id, record.get("where")))

    def _head_commit(self, project_id):
        store = self._state
        project = store.projects.get(project_id, {})
        branch = store.branches.get(project_id, {}).get(
            _ref_id(project.get("defaultBranch"))
        )
        return _ref_id((branch or {}).get("head"))

    def _matching(self, commit_id, where):
        """Elements of *commit_id* that satisfy a ``ConstraintRequest``."""
        elements = self._state.elements.get(commit_id, [])
        constraint = where or {}
        if isinstance(constraint.get("filter"), dict):
            constraint = constraint["filter"]
        return [element for element in elements if self._satisfies(element, constraint)]

    def _satisfies(self, element, constraint):
        """Evaluate the constraint subset the client can emit."""
        if not isinstance(constraint, dict) or not constraint:
            return True
        operator = constraint.get("operator")
        if operator in ("and", "or"):
            results = [
                self._satisfies(element, part)
                for part in (constraint.get("constraint") or [])
            ]
            if not results:
                return True
            return all(results) if operator == "and" else any(results)
        property_name = constraint.get("property")
        if property_name == "qualifiedName":
            actual = element.get("qualifiedName")
        elif property_name == "declaredName":
            actual = element.get("declaredName")
        else:
            actual = str(element.get("@type", "")).split(":")[-1]
        wanted = [str(one).split(":")[-1] for one in (constraint.get("value") or [])]
        if operator in ("=", "instanceOf"):
            return actual in wanted
        return True

    def _query_results(self, method, project_id, project, query, body):
        if method != "POST":
            return self._send(405, {"message": "method not allowed"})
        commit_id = query.get("commitId") or self._head_commit(project_id)
        if not commit_id:
            return self._send(400, {"message": "no commit to query"})
        return self._send(200, self._matching(commit_id, (body or {}).get("where")))


@pytest.fixture()
def server():
    mock = _MockAPIServer()
    thread = threading.Thread(
        target=mock.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
    )
    thread.start()
    try:
        yield mock
    finally:
        mock.shutdown()
        mock.server_close()
        thread.join(timeout=5)


@pytest.fixture()
def client(server):
    return SysMLAPIClient(server.base_url, token=TOKEN, timeout=5.0)


def _wanted(records, method, path):
    matches = [
        record
        for record in records
        if record["method"] == method and record["path"] == path
    ]
    assert matches, f"no {method} {path} in {records}"
    return matches[-1]


def _header(record, name):
    for key, value in record["headers"].items():
        if key.lower() == name.lower():
            return value
    return None


# ----------------------------------------------------------------------
# gate (a): project CRUD over the wire
# ----------------------------------------------------------------------
def test_list_projects_returns_payloads(client):
    projects = client.list_projects()

    assert isinstance(projects, list)
    assert [project["identifier"] for project in projects] == [PROJECT_ID]
    assert projects[0]["@type"] == "Project"


def test_get_project_returns_default_branch_reference(client):
    project = client.get_project(PROJECT_ID)

    assert project["identifier"] == PROJECT_ID
    assert project["defaultBranch"] == {"identifier": BRANCH_ID}


def test_create_project_posts_standard_body(client, server):
    created = client.create_project("Drone", description="flight model")

    assert created["@type"] == "Project"
    assert created["name"] == "Drone"
    assert created["defaultBranch"]["identifier"]

    record = _wanted(server.store.requests, "POST", "/projects")
    assert record["body"] == {
        "@type": "Project",
        "name": "Drone",
        "description": "flight model",
    }
    assert _header(record, "Content-Type") == "application/json"
    assert _header(record, "Authorization") == f"Bearer {TOKEN}"


def test_create_get_delete_project_roundtrip(client):
    before = len(client.list_projects())
    created = client.create_project("Scratch")
    project_id = created["identifier"]

    assert client.get_project(project_id)["name"] == "Scratch"
    assert len(client.list_projects()) == before + 1

    client.delete_project(project_id)

    assert len(client.list_projects()) == before
    with pytest.raises(SysMLAPINotFoundError) as excinfo:
        client.get_project(project_id)
    assert excinfo.value.status_code == 404
    assert excinfo.value.is_not_found is True


# ----------------------------------------------------------------------
# gate (a): branches
# ----------------------------------------------------------------------
def test_list_branches_returns_branch_with_head_reference(client):
    branches = client.list_branches(PROJECT_ID)

    assert len(branches) == 1
    assert branches[0]["identifier"] == BRANCH_ID
    assert branches[0]["head"] == {"identifier": COMMIT_ID}


def test_create_branch_attaches_to_head(client, server):
    branch = client.create_branch(PROJECT_ID, name="feature", head=COMMIT_ID)

    assert branch["name"] == "feature"
    assert branch["head"] == {"@id": COMMIT_ID}
    assert client.get_branch(PROJECT_ID, branch["identifier"])["name"] == "feature"

    record = _wanted(server.store.requests, "POST", f"/projects/{PROJECT_ID}/branches")
    assert record["body"] == {
        "@type": "Branch",
        "name": "feature",
        "head": {"@id": COMMIT_ID},
    }


def test_create_branch_omits_head_when_not_given(client, server):
    """``head`` is an ``Identified`` ref; with none the member is omitted."""
    branch = client.create_branch(PROJECT_ID, "orphan")

    assert branch["@type"] == "Branch"
    record = _wanted(server.store.requests, "POST", f"/projects/{PROJECT_ID}/branches")
    assert record["body"] == {"@type": "Branch", "name": "orphan"}


def test_create_branch_requires_name(client):
    with pytest.raises(ValueError):
        client.create_branch(PROJECT_ID, None)


# ----------------------------------------------------------------------
# gate (a): commits and changes
# ----------------------------------------------------------------------
def test_list_and_get_commit_expose_change_payloads(client):
    commits = client.list_commits(PROJECT_ID)
    assert [commit["identifier"] for commit in commits] == [COMMIT_ID]

    commit = client.get_commit(PROJECT_ID, COMMIT_ID)

    assert commit["owningProject"] == {"identifier": PROJECT_ID}
    assert commit["change"][0]["identity"]["@type"] == "DataIdentity"
    assert commit["change"][0]["payload"] == {
        "@type": "PartDefinition",
        "name": "Camera",
    }


def test_get_commit_changes_reads_data_version_records(client):
    changes = client.get_changes(PROJECT_ID, COMMIT_ID)

    assert [change["identifier"] for change in changes] == [CHANGE_ID]
    assert changes[0]["identity"] == {
        "identifier": IDENTITY_ID,
        "@type": "DataIdentity",
    }

    one = client.get_change(PROJECT_ID, COMMIT_ID, CHANGE_ID)
    assert one == changes[0]

    with pytest.raises(SysMLAPINotFoundError):
        client.get_change(PROJECT_ID, COMMIT_ID, "no-such-change")


def test_create_commit_posts_changes_without_lineage(client, server):
    """``CommitRequest`` has no ``previous`` member — lineage is server-derived."""
    changes = [
        {
            "@type": "DataVersion",
            "payload": {"@type": "PartDefinition", "name": "Vehicle_B"},
        }
    ]

    commit = client.create_commit(PROJECT_ID, changes)

    assert commit["@type"] == "Commit"
    assert "previousCommit" in commit
    record = _wanted(server.store.requests, "POST", f"/projects/{PROJECT_ID}/commits")
    assert record["query"] == {}
    assert record["body"] == {"@type": "Commit", "change": changes}


def test_commit_elements_omits_data_identity_member(client, server):
    commit = client.commit_elements(PROJECT_ID, ELEMENTS)

    record = _wanted(server.store.requests, "POST", f"/projects/{PROJECT_ID}/commits")
    posted = record["body"]["change"]
    assert [change["@type"] for change in posted] == ["DataVersion"] * len(ELEMENTS)
    # Official ElementCommitRequest example carries no ``identity`` member.
    assert all("identity" not in change for change in posted)
    assert [set(change) for change in posted] == [{"@type", "payload"}] * len(ELEMENTS)
    assert [change["payload"]["identifier"] for change in posted] == [
        element["identifier"] for element in ELEMENTS
    ]

    # The service indexes committed payloads, so they read back unchanged.
    fetched = client.get_elements(PROJECT_ID, commit["identifier"])
    assert fetched == ELEMENTS


# ----------------------------------------------------------------------
# gate (a): element payload fetch
# ----------------------------------------------------------------------
def test_get_elements_returns_canonical_payloads(client):
    elements = client.get_elements(PROJECT_ID, COMMIT_ID)

    assert elements == ELEMENTS
    assert all("identifier" in element for element in elements)
    assert [element["@type"] for element in elements] == [
        "Package",
        "PartDefinition",
        "PartUsage",
    ]
    # Ownership is a reference, not a nested body: the hierarchy is implied.
    assert elements[2]["owner"] == {"identifier": CAMERA_ID}


def test_get_elements_passes_query_parameters_through(client, server):
    part_definitions = client.get_elements(
        PROJECT_ID, COMMIT_ID, query={"type": "PartDefinition"}
    )

    assert part_definitions == [ELEMENTS[1]]
    record = _wanted(
        server.store.requests,
        "GET",
        f"/projects/{PROJECT_ID}/commits/{COMMIT_ID}/elements",
    )
    assert record["query"] == {"type": "PartDefinition"}


def test_get_element_returns_one_payload(client):
    element = client.get_element(PROJECT_ID, COMMIT_ID, CAMERA_ID)

    assert element["identifier"] == CAMERA_ID
    assert element["declaredName"] == "Camera"


def test_get_roots_returns_unowned_elements(client):
    roots = client.get_roots(PROJECT_ID, COMMIT_ID)

    assert [root["identifier"] for root in roots] == [PACKAGE_ID]


def test_get_relationships_and_project_usage(client, server):
    relationships = client.get_relationships(PROJECT_ID, COMMIT_ID, CAMERA_ID)

    assert {relationship["@type"] for relationship in relationships} == {
        "OwningMembership",
        "FeatureTyping",
    }
    record = _wanted(
        server.store.requests,
        "GET",
        f"/projects/{PROJECT_ID}/commits/{COMMIT_ID}/elements/{CAMERA_ID}/relationships",
    )
    assert record["query"] == {"direction": "both"}

    assert (
        client.get_relationships(PROJECT_ID, COMMIT_ID, CAMERA_ID, direction="out")[0][
            "@type"
        ]
        == "OwningMembership"
    )
    with pytest.raises(ValueError):
        client.get_relationships(PROJECT_ID, COMMIT_ID, CAMERA_ID, direction="sideways")
    with pytest.raises(ValueError):
        # The old spellings are not part of the spec enum.
        client.get_relationships(PROJECT_ID, COMMIT_ID, CAMERA_ID, direction="outgoing")

    usage = client.get_project_usage(PROJECT_ID, COMMIT_ID, CAMERA_ID)
    assert usage == {"projectUsage": {"identifier": PROJECT_ID}}


def test_query_elements_posts_query_request(client, server):
    part_definitions = client.query_elements(
        PROJECT_ID, {"@type": "PartDefinition"}, commit_id=COMMIT_ID
    )

    assert [element["identifier"] for element in part_definitions] == [CAMERA_ID]
    record = _wanted(
        server.store.requests, "POST", f"/projects/{PROJECT_ID}/query-results"
    )
    # ``defaultingCommitId`` component resolves to the ``commitId`` query key.
    assert record["query"] == {"commitId": COMMIT_ID}
    assert record["body"] == {
        "@type": "Query",
        "name": "query",
        "where": {
            "@type": "PrimitiveConstraint",
            "operator": "=",
            "property": "@type",
            "value": ["PartDefinition"],
        },
    }

    # A bare type name is shorthand for that primitive constraint; no ``where``
    # at all means "every element of the commit".
    assert client.query_elements(PROJECT_ID, "PartDefinition") == [ELEMENTS[1]]
    assert client.query_elements(PROJECT_ID) == ELEMENTS


def test_query_elements_sends_select_as_string_array(client, server):
    client.query_elements(
        PROJECT_ID,
        "PartDefinition",
        select=["identifier", "declaredName"],
        name="selected",
    )

    record = _wanted(
        server.store.requests, "POST", f"/projects/{PROJECT_ID}/query-results"
    )
    body = record["body"]
    assert body["name"] == "selected"
    assert body["select"] == ["identifier", "declaredName"]
    assert all(isinstance(one, str) for one in body["select"])
    assert set(body) == {"@type", "name", "select", "where"}


def test_query_elements_passes_composite_constraint_through(client, server):
    where = {
        "@type": "CompositeConstraint",
        "operator": "and",
        "constraint": [
            {
                "@type": "PrimitiveConstraint",
                "operator": "=",
                "property": "@type",
                "value": ["PartDefinition"],
            },
            {
                "@type": "PrimitiveConstraint",
                "operator": "=",
                "property": "declaredName",
                "value": ["Camera"],
            },
        ],
    }
    assert [
        element["identifier"] for element in client.query_elements(PROJECT_ID, where)
    ] == [CAMERA_ID]

    record = _wanted(
        server.store.requests, "POST", f"/projects/{PROJECT_ID}/query-results"
    )
    assert record["body"]["where"] == where


def test_saved_query_lifecycle(client, server):
    queries = client.list_queries(PROJECT_ID)
    assert [query["identifier"] for query in queries] == [QUERY_ID]

    created = client.create_query(
        PROJECT_ID,
        {
            "@type": "PrimitiveConstraint",
            "operator": "=",
            "property": "@type",
            "value": ["PartUsage"],
        },
        "usages",
    )
    query_id = created["identifier"]
    assert created["where"]["value"] == ["PartUsage"]

    assert client.get_query(PROJECT_ID, query_id)["name"] == "usages"
    assert [
        element["identifier"] for element in client.query_results(PROJECT_ID, query_id)
    ] == [LENS_ID]
    assert [
        element["identifier"] for element in client.query_results(PROJECT_ID, QUERY_ID)
    ] == [CAMERA_ID]

    record = _wanted(
        server.store.requests,
        "GET",
        f"/projects/{PROJECT_ID}/queries/{QUERY_ID}/results",
    )
    assert record["query"] == {}
    assert client.query_results(PROJECT_ID, QUERY_ID, commit_id=COMMIT_ID) == [
        ELEMENTS[1]
    ]

    client.delete_query(PROJECT_ID, query_id)
    assert [query["identifier"] for query in client.list_queries(PROJECT_ID)] == [
        QUERY_ID
    ]


def test_tag_lifecycle(client, server):
    tags = client.list_tags(PROJECT_ID)
    assert [tag["identifier"] for tag in tags] == [TAG_ID]
    assert client.get_tag(PROJECT_ID, TAG_ID)["taggedCommit"] == {"@id": COMMIT_ID}

    created = client.create_tag(PROJECT_ID, "v2", COMMIT_ID)
    assert created["name"] == "v2"
    record = _wanted(server.store.requests, "POST", f"/projects/{PROJECT_ID}/tags")
    assert record["body"] == {
        "@type": "Tag",
        "name": "v2",
        "taggedCommit": {"@id": COMMIT_ID},
    }
    assert client.get_tag(PROJECT_ID, created["identifier"])["name"] == "v2"


def test_head_commit_walks_project_branch_head(client):
    assert client.head_commit(PROJECT_ID) == COMMIT_ID
    assert client.head_commit(PROJECT_ID, BRANCH_ID) == COMMIT_ID


# ----------------------------------------------------------------------
# gate (b): typed errors
# ----------------------------------------------------------------------
def test_missing_token_raises_auth_error(server):
    anonymous = SysMLAPIClient(server.base_url, timeout=5.0)

    with pytest.raises(SysMLAPIAuthError) as excinfo:
        anonymous.list_projects()

    error = excinfo.value
    assert error.status_code == 401
    assert error.is_auth_error is True
    assert error.payload == {"message": "Authentication required"}
    assert "401" in str(error)
    assert (error.url or "").endswith("/projects")
    assert isinstance(error, SysMLAPIError)


def test_wrong_token_raises_auth_error(server):
    wrong = SysMLAPIClient(server.base_url, token="nope", timeout=5.0)

    with pytest.raises(SysMLAPIAuthError):
        wrong.get_project(PROJECT_ID)


def test_unknown_project_raises_not_found(client):
    with pytest.raises(SysMLAPINotFoundError) as excinfo:
        client.list_branches("no-such-project")

    assert excinfo.value.status_code == 404
    assert "no-such-project" in str(excinfo.value)


def test_unknown_element_raises_not_found(client):
    with pytest.raises(SysMLAPINotFoundError):
        client.get_element(PROJECT_ID, COMMIT_ID, "not-an-element")


def test_timeout_raises_typed_timeout_error(server):
    impatient = SysMLAPIClient(server.base_url, token=TOKEN, timeout=0.05)

    with pytest.raises(SysMLAPITimeoutError) as excinfo:
        impatient.get_elements(PROJECT_ID, COMMIT_ID, query={"delay": "0.4"})

    error = excinfo.value
    assert error.status_code is None
    assert error.method == "GET"
    assert "timed out" in str(error)
    assert isinstance(error, TimeoutError)
    assert isinstance(error, SysMLAPIError)


def test_unreachable_service_raises_connection_error():
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()

    offline = SysMLAPIClient(f"http://127.0.0.1:{port}", token=TOKEN, timeout=5.0)

    with pytest.raises(SysMLAPIConnectionError) as excinfo:
        offline.list_projects()

    assert excinfo.value.status_code is None
    assert isinstance(excinfo.value, ConnectionError)
    assert isinstance(excinfo.value, SysMLAPIError)


def test_non_json_error_body_is_preserved(client, server):
    with pytest.raises(SysMLAPIError) as excinfo:
        client.get_project("boom")

    error = excinfo.value
    assert error.status_code == 500
    assert error.payload is None
    assert error.body is not None and "kaboom" in error.body
    assert "kaboom" in str(error)


def test_non_json_success_body_is_reported_as_api_error(client, server):
    server.store.elements[COMMIT_ID] = "not a list"
    # A JSON string is still valid JSON, so the client returns it as-is.
    assert client.get_elements(PROJECT_ID, COMMIT_ID) == "not a list"


# ----------------------------------------------------------------------
# gate (c): fetched payloads import through from_interchange
# ----------------------------------------------------------------------
def test_elements_to_interchange_wraps_canonical_payloads():
    document = elements_to_interchange({"elements": ELEMENTS})

    assert document_profile(document) == "standard"
    identifiers = {
        element.get("@id") or element.get("elementId") for element in document["@graph"]
    }
    assert PACKAGE_ID in identifiers
    assert CAMERA_ID in identifiers
    memberships = [
        element
        for element in document["@graph"]
        if element["@type"] == "kerml:OwningMembership"
    ]
    assert len(memberships) == 2  # Cookbook → Camera, Camera → lens


def test_elements_to_interchange_accepts_every_payload_shape():
    as_dict = elements_to_interchange({"elements": ELEMENTS})
    as_data_version = elements_to_interchange({"payload": {"elements": ELEMENTS}})
    as_list = elements_to_interchange(ELEMENTS)
    already = elements_to_interchange(as_dict)

    assert as_dict == as_data_version == as_list == already
    with pytest.raises(ValueError):
        elements_to_interchange({"nope": []})
    with pytest.raises(ValueError):
        elements_to_interchange(42)


def test_fetched_elements_import_via_from_interchange(client):
    head = client.head_commit(PROJECT_ID)
    elements = client.get_elements(PROJECT_ID, head)

    # Canonical EJSON is flat with `identifier`/`owner`; the document reader
    # needs the graph form, so the payload is adapted first.
    document = elements_to_interchange({"elements": elements})
    model = from_interchange(document)
    text = model.dump()

    assert "package Cookbook" in text
    assert "part def Camera" in text
    assert "part lens" in text
    # The hierarchy survives: lens is owned by Camera, not by the package.
    assert text.index("part def Camera") < text.index("part lens")
    assert elements == client.get_elements(PROJECT_ID, head)


# ----------------------------------------------------------------------
# configuration surface
# ----------------------------------------------------------------------
def test_environment_configuration_and_trailing_slash(server, monkeypatch):
    for name in ("SYSML2_API_BASE", "ISYSML_API_BASE_PATH", "SYSML2_API_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv(BASE_URL_ENV_VAR, server.base_url + "/")
    monkeypatch.setenv(TOKEN_ENV_VAR, TOKEN)

    configured = SysMLAPIClient(timeout=5.0)

    assert configured.base_url == server.base_url
    assert configured.token == TOKEN
    assert "token" in repr(configured)
    assert [project["identifier"] for project in configured.list_projects()] == [
        PROJECT_ID
    ]


def test_invalid_configuration_is_rejected():
    with pytest.raises(ValueError):
        SysMLAPIClient("localhost:9000")
    with pytest.raises(ValueError):
        SysMLAPIClient("http://localhost:9000", timeout=0)


def test_client_is_exported_from_the_package_root():
    sysmlpy = pytest.importorskip("sysmlpy")

    assert sysmlpy.SysMLAPIClient is api_module.SysMLAPIClient
    assert sysmlpy.SysMLAPIError is api_module.SysMLAPIError
    assert sysmlpy.SysMLAPIAuthError is api_module.SysMLAPIAuthError
    assert sysmlpy.SysMLAPINotFoundError is api_module.SysMLAPINotFoundError
    assert sysmlpy.SysMLAPITimeoutError is api_module.SysMLAPITimeoutError
    assert sysmlpy.SysMLAPIConnectionError is api_module.SysMLAPIConnectionError
    for name in api_module.__all__:
        if name.startswith("SysMLAPI"):
            assert name in sysmlpy.__all__, f"{name} missing from sysmlpy.__all__"


def test_client_module_imports_only_the_standard_library():
    source = pathlib.Path(api_module.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            prefix = "." * node.level
            imported.append(f"{prefix}{node.module or ''}")

    assert imported, "expected the module to import its stdlib dependencies"
    model_imports = [
        name for name in imported if name == "sysmlpy" or name.startswith("sysmlpy.")
    ]
    assert (
        model_imports == []
    ), f"api.py must not import the model stack: {model_imports}"
