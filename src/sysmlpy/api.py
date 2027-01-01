#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SysML v2 API & Services REST client (PLAN-gaps phase 3a, gap 3).

A thin client for the REST/HTTP PSM of the OMG *Systems Modeling API and
Services* specification — the interface a ``sysml2.intercax.com``-style
server speaks — covering the three services a model-exchange workflow
needs:

============= ============================================= =================
service       endpoint                                      client method
============= ============================================= =================
``Project``   ``GET /projects``                             :meth:`~SysMLAPIClient.list_projects`
              ``GET /projects/{projectId}``                 :meth:`~SysMLAPIClient.get_project`
              ``POST /projects``                            :meth:`~SysMLAPIClient.create_project`
              ``DELETE /projects/{projectId}``              :meth:`~SysMLAPIClient.delete_project`
``Branch``    ``GET /projects/{p}/branches``                :meth:`~SysMLAPIClient.list_branches`
              ``GET /projects/{p}/branches/{branchId}``     :meth:`~SysMLAPIClient.get_branch`
              ``POST /projects/{p}/branches``               :meth:`~SysMLAPIClient.create_branch`
``Commit``    ``GET /projects/{p}/commits``                 :meth:`~SysMLAPIClient.list_commits`
              ``GET /projects/{p}/commits/{commitId}``      :meth:`~SysMLAPIClient.get_commit`
              ``POST /projects/{p}/commits``                :meth:`~SysMLAPIClient.create_commit`
                                                            :meth:`~SysMLAPIClient.commit_elements`
``Element``   ``GET …/commits/{c}/elements``                :meth:`~SysMLAPIClient.get_elements`
              ``GET …/commits/{c}/elements/{elementId}``    :meth:`~SysMLAPIClient.get_element`
              ``GET …/commits/{c}/elements/{e}/relationships``
                                                            :meth:`~SysMLAPIClient.get_relationships`
              ``GET …/commits/{c}/elements/{e}/projectUsage``
                                                            :meth:`~SysMLAPIClient.get_project_usage`
              ``GET …/commits/{c}/roots``                   :meth:`~SysMLAPIClient.get_roots`
              ``POST /projects/{p}/query-results``          :meth:`~SysMLAPIClient.query_elements`
``Tag``       ``GET /projects/{p}/tags``                    :meth:`~SysMLAPIClient.list_tags`
              ``GET /projects/{p}/tags/{tagId}``            :meth:`~SysMLAPIClient.get_tag`
              ``POST /projects/{p}/tags``                   :meth:`~SysMLAPIClient.create_tag`
``DataVersion``  ``GET …/commits/{c}/changes``              :meth:`~SysMLAPIClient.get_changes`
              ``GET …/commits/{c}/changes/{changeId}``      :meth:`~SysMLAPIClient.get_change`
``Query``     ``GET /projects/{p}/queries``                 :meth:`~SysMLAPIClient.list_queries`
              ``GET /projects/{p}/queries/{queryId}``       :meth:`~SysMLAPIClient.get_query`
              ``POST /projects/{p}/queries``                :meth:`~SysMLAPIClient.create_query`
              ``DELETE /projects/{p}/queries/{queryId}``    :meth:`~SysMLAPIClient.delete_query`
              ``GET …/queries/{queryId}/results``           :meth:`~SysMLAPIClient.query_results`
============= ============================================= =================

Design constraints (deliberate):

- **Standard library only.**  The transport is :mod:`urllib.request`, so the
  client works in a bare install; ``requests`` is an optional extra of this
  project and is deliberately not required.
- **Zero model imports.**  Every method takes and returns plain ``dict`` /
  ``list`` payloads exactly as the service serializes them.  Nothing here
  imports :mod:`sysmlpy.definition`, :mod:`sysmlpy.grammar` or
  :mod:`sysmlpy.interchange`: turning a fetched payload into a model is
  :func:`sysmlpy.interchange.from_interchange`'s job, and the caller decides
  when to do it.
- **Typed failures.**  HTTP status and transport failures surface as
  :class:`SysMLAPIError` subclasses (:class:`SysMLAPIAuthError` for 401/403,
  :class:`SysMLAPINotFoundError` for 404, :class:`SysMLAPITimeoutError`,
  :class:`SysMLAPIConnectionError`), each carrying ``status_code``, ``url``,
  ``method``, the raw ``body`` text and the decoded JSON ``payload`` when
  there was one.

Authentication is a bearer token sent as ``Authorization: Bearer <token>``.
Both the base URL and the token default to environment variables so a
notebook or the planned magics (PLAN-gaps phase 3b) can pick up a configured
endpoint without threading arguments through::

    SYSML_API_BASE          # also SYSML2_API_BASE, ISYSML_API_BASE_PATH
    SYSML_API_TOKEN         # also SYSML2_API_TOKEN

Typical use — fetch the elements at a branch head and feed them to the
standard-profile interchange importer::

    from sysmlpy.api import SysMLAPIClient
    from sysmlpy.interchange import elements_to_interchange, from_interchange

    client = SysMLAPIClient("http://localhost:9000", token=...)
    commit = client.head_commit(project_id)
    elements = client.get_elements(project_id, commit)
    model = from_interchange(elements_to_interchange({"elements": elements}))

The payloads (spec Annex B cookbook shapes, as the reference service emits
them) are canonical EJSON: every reference is ``{"identifier": uuid}``, an
element carries an unprefixed ``@type`` plus its ``qualifiedName``, and
ownership is an ``owner`` reference rather than a nested body.  A commit
carries ``change`` entries — ``DataVersion`` records with an optional
``identity`` and a required ``payload``.  Element payloads are flat, so
:func:`sysmlpy.interchange.elements_to_interchange` turns them into the
``@graph`` document that :func:`sysmlpy.interchange.from_interchange` reads;
membership is derived from ``owner``.

Public surface:

- :class:`SysMLAPIClient` — the client
- :class:`SysMLAPIError` and its subclasses
- :data:`DEFAULT_BASE_URL`, :data:`BASE_URL_ENV_VAR`, :data:`TOKEN_ENV_VAR`
"""

from __future__ import annotations

import json as _json
import os as _os
import socket as _socket
import urllib.error as _urllib_error
import urllib.parse as _urllib_parse
import urllib.request as _urllib_request

__all__ = [
    "SysMLAPIClient",
    "SysMLAPIError",
    "SysMLAPIAuthError",
    "SysMLAPINotFoundError",
    "SysMLAPITimeoutError",
    "SysMLAPIConnectionError",
    "DEFAULT_BASE_URL",
    "BASE_URL_ENV_VAR",
    "TOKEN_ENV_VAR",
    "USER_AGENT",
]

#: Base URL used when neither the constructor nor the environment names one.
DEFAULT_BASE_URL = "http://localhost:9000"

#: Primary environment variable for the service base URL.
BASE_URL_ENV_VAR = "SYSML_API_BASE"

#: Primary environment variable for the bearer token.
TOKEN_ENV_VAR = "SYSML_API_TOKEN"

#: Alternate spelling accepted for the base URL — ``SYSML2_API_BASE`` for this
#: project's own tooling, ``ISYSML_API_BASE_PATH`` because that is the name the
#: OMG reference implementation's Jupyter kernel exports.
_BASE_URL_ENV_ALIASES = (BASE_URL_ENV_VAR, "SYSML2_API_BASE", "ISYSML_API_BASE_PATH")

#: Alternate spelling accepted for the token.
_TOKEN_ENV_ALIASES = (TOKEN_ENV_VAR, "SYSML2_API_TOKEN")

#: ``User-Agent`` sent with every request.  Kept static: importing the package
#: for ``__version__`` would make this module depend on the model stack.
USER_AGENT = "sysmlpy-api-client"


class SysMLAPIError(Exception):
    """Base class for every failure the API client reports.

    Carries the HTTP status (``None`` for transport failures), the request
    method and URL, the raw response body text and — when the body was JSON —
    the decoded payload, so a caller can log or re-raise with context::

        try:
            client.create_commit(project, changes)
        except SysMLAPIError as exc:
            print(exc.status_code, exc.url, exc.payload)
    """

    def __init__(
        self,
        message,
        *,
        status_code=None,
        method=None,
        url=None,
        body=None,
        payload=None,
    ):
        super().__init__(message)
        self.status_code = status_code
        #: Alias for callers that think in ``response.status``.
        self.status = status_code
        self.method = method
        self.url = url
        self.body = body
        self.payload = payload

    @property
    def is_auth_error(self) -> bool:
        return self.status_code in (401, 403)

    @property
    def is_not_found(self) -> bool:
        return self.status_code == 404


class SysMLAPIAuthError(SysMLAPIError):
    """401/403 — credentials missing, expired or insufficient."""


class SysMLAPINotFoundError(SysMLAPIError):
    """404 — the project, branch, commit or element does not exist."""


class SysMLAPITimeoutError(SysMLAPIError, TimeoutError):
    """The service did not answer within the client timeout.

    Also a builtin :class:`TimeoutError`, so ``except TimeoutError`` catches it.
    """


class SysMLAPIConnectionError(SysMLAPIError, ConnectionError):
    """The service could not be reached (DNS, refused, TLS, reset)."""


def _error_text(payload) -> str:
    """Return a human-readable message from a decoded error payload."""
    if isinstance(payload, str):
        return payload.strip()
    if not isinstance(payload, dict):
        return ""
    for key in ("message", "error", "detail", "title", "reason"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    errors = payload.get("errors")
    if isinstance(errors, list):
        messages = [
            _error_text(item) for item in errors if isinstance(item, (dict, str))
        ]
        messages = [m for m in messages if m]
        if messages:
            return "; ".join(messages)
    return ""


def _quote(value) -> str:
    """URL-quote a path segment (UUIDs pass through unchanged)."""
    return _urllib_parse.quote(str(value), safe="")


def _require(value, name) -> str:
    """Return *value* as a non-empty string or raise ``ValueError``."""
    if value is None or not str(value).strip():
        raise ValueError(f"{name} must be a non-empty identifier, got {value!r}")
    return str(value)


def _ref_id(value):
    """Identifier inside a spec reference, or *value* itself if it is one.

    Canonical EJSON spells every reference ``{"identifier": uuid}``; older
    documents and the pilot service also emit ``{"@id": uuid}`` or ``{"id": …}``.
    """
    if isinstance(value, dict):
        for key in ("identifier", "@id", "id", "elementId"):
            found = value.get(key)
            if isinstance(found, str):
                return found
        return None
    return value


class SysMLAPIClient:
    """REST client for a SysML v2 API & Services endpoint.

    Parameters
    ----------
    base_url : str, optional
        Service root, e.g. ``http://sysml2.intercax.com:9000`` or
        ``https://example.org/api``.  A trailing ``/`` is ignored.  When
        omitted, ``$SYSML_API_BASE`` (then ``$SYSML2_API_BASE``,
        ``$ISYSML_API_BASE_PATH``) is used, falling back to
        :data:`DEFAULT_BASE_URL`.
    token : str, optional
        Bearer token for ``Authorization: Bearer <token>``.  When omitted,
        ``$SYSML_API_TOKEN`` (then ``$SYSML2_API_TOKEN``) is used.  An absent
        token sends no ``Authorization`` header at all, so an unauthenticated
        service still works.
    timeout : float, optional
        Per-request timeout in seconds (default 30).  Exceeding it raises
        :class:`SysMLAPITimeoutError`.
    user_agent : str, optional
        Override for the ``User-Agent`` header.

    Instances are stateless between calls (no connection is pooled), so one
    client can be shared freely.
    """

    def __init__(self, base_url=None, token=None, *, timeout=30.0, user_agent=None):
        resolved_base = base_url
        if resolved_base is None:
            for name in _BASE_URL_ENV_ALIASES:
                value = _os.environ.get(name)
                if value:
                    resolved_base = value
                    break
        if resolved_base is None:
            resolved_base = DEFAULT_BASE_URL
        if not isinstance(resolved_base, str) or not resolved_base.strip():
            raise ValueError(f"base_url must be a URL string, got {resolved_base!r}")
        self.base_url = resolved_base.strip().rstrip("/")
        if "://" not in self.base_url:
            raise ValueError(f"base_url must include a scheme, got {self.base_url!r}")

        resolved_token = token
        if resolved_token is None:
            for name in _TOKEN_ENV_ALIASES:
                value = _os.environ.get(name)
                if value:
                    resolved_token = value
                    break
        self.token = resolved_token or None

        try:
            self.timeout = float(timeout)
        except (TypeError, ValueError):
            raise ValueError(f"timeout must be a number of seconds, got {timeout!r}")
        if self.timeout <= 0:
            raise ValueError(f"timeout must be positive, got {timeout!r}")

        self.user_agent = user_agent or USER_AGENT

    def __repr__(self) -> str:
        auth = "token" if self.token else "anonymous"
        return f"SysMLAPIClient(base_url={self.base_url!r}, {auth})"

    # ------------------------------------------------------------------
    # transport
    # ------------------------------------------------------------------
    def _url(self, path: str, params=None) -> str:
        url = f"{self.base_url}{path}"
        if params:
            query = _urllib_parse.urlencode(
                {k: v for k, v in params.items() if v is not None}, doseq=True
            )
            if query:
                url = f"{url}?{query}"
        return url

    def _request(self, method: str, path: str, *, body=None, params=None):
        """Perform one request and return the decoded body (or ``None``)."""
        url = self._url(path, params)
        headers = {"Accept": "application/json", "User-Agent": self.user_agent}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        data = None
        if body is not None:
            data = _json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"

        request = _urllib_request.Request(
            url, data=data, headers=headers, method=method
        )
        try:
            with _urllib_request.urlopen(request, timeout=self.timeout) as response:
                status = getattr(response, "status", None) or response.getcode()
                raw = response.read()
        except _urllib_error.HTTPError as exc:
            raise self._http_error(method, url, exc) from None
        except _urllib_error.URLError as exc:
            reason = getattr(exc, "reason", exc)
            if isinstance(reason, (_socket.timeout, TimeoutError)):
                raise SysMLAPITimeoutError(
                    f"{method} {url} timed out after {self.timeout:g}s",
                    method=method,
                    url=url,
                ) from exc
            raise SysMLAPIConnectionError(
                f"{method} {url} failed: {reason}",
                method=method,
                url=url,
            ) from exc
        except (_socket.timeout, TimeoutError) as exc:
            raise SysMLAPITimeoutError(
                f"{method} {url} timed out after {self.timeout:g}s",
                method=method,
                url=url,
            ) from exc
        except OSError as exc:
            # Connection refused/reset can also arrive bare from urllib.
            raise SysMLAPIConnectionError(
                f"{method} {url} failed: {exc}",
                method=method,
                url=url,
            ) from exc
        return self._decode(method, url, status, raw)

    @staticmethod
    def _http_error(method: str, url: str, exc) -> SysMLAPIError:
        try:
            raw = exc.read()
        except Exception:  # pragma: no cover - body already consumed/absent
            raw = b""
        text = raw.decode("utf-8", "replace") if raw else ""
        payload = None
        if text.strip():
            try:
                payload = _json.loads(text)
            except ValueError:
                payload = None
        detail = _error_text(payload) or " ".join(text.split())[:200]
        message = f"{method} {url} failed with HTTP {exc.code}"
        if detail:
            message = f"{message}: {detail}"
        if exc.code in (401, 403):
            error_cls = SysMLAPIAuthError
        elif exc.code == 404:
            error_cls = SysMLAPINotFoundError
        else:
            error_cls = SysMLAPIError
        return error_cls(
            message,
            status_code=exc.code,
            method=method,
            url=url,
            body=text,
            payload=payload,
        )

    @staticmethod
    def _decode(method: str, url: str, status: int, raw: bytes):
        if status == 204 or not raw or not raw.strip():
            return None
        text = raw.decode("utf-8", "replace")
        try:
            return _json.loads(text)
        except ValueError:
            raise SysMLAPIError(
                f"{method} {url} returned a non-JSON body",
                status_code=status,
                method=method,
                url=url,
                body=text,
            ) from None

    # ------------------------------------------------------------------
    # projects
    # ------------------------------------------------------------------
    def list_projects(self):
        """``GET /projects`` — every project, as cookbook ``Project`` dicts."""
        return self._request("GET", "/projects") or []

    def get_project(self, project_id):
        """``GET /projects/{projectId}`` — one project."""
        path = f"/projects/{_quote(_require(project_id, 'project_id'))}"
        return self._request("GET", path)

    def create_project(self, name, description=None):
        """``POST /projects`` — create a project and return the service's copy."""
        project = {"@type": "Project", "name": _require(name, "name")}
        if description is not None:
            project["description"] = description
        return self._request("POST", "/projects", body=project)

    def delete_project(self, project_id):
        """``DELETE /projects/{projectId}`` — returns the body, usually ``None``."""
        path = f"/projects/{_quote(_require(project_id, 'project_id'))}"
        return self._request("DELETE", path)

    # ------------------------------------------------------------------
    # branches
    # ------------------------------------------------------------------
    def list_branches(self, project_id):
        """``GET /projects/{projectId}/branches`` — every branch of a project."""
        path = f"/projects/{_quote(_require(project_id, 'project_id'))}/branches"
        return self._request("GET", path) or []

    def get_branch(self, project_id, branch_id):
        """``GET /projects/{p}/branches/{branchId}`` — one branch."""
        path = (
            f"/projects/{_quote(_require(project_id, 'project_id'))}"
            f"/branches/{_quote(_require(branch_id, 'branch_id'))}"
        )
        return self._request("GET", path)

    def create_branch(self, project_id, name, head=None):
        """``POST /projects/{p}/branches`` — branch off ``head`` (a commit id).

        ``BranchRequest`` requires ``name`` and spells its ``head`` reference as
        ``Identified``, so the parent commit goes out as ``{"@id": …}``.  With no
        ``head`` the member is omitted and the service derives it.
        """
        branch = {"@type": "Branch", "name": _require(name, "name")}
        head_id = _ref_id(head)
        if head_id:
            branch["head"] = {"@id": head_id}
        path = f"/projects/{_quote(_require(project_id, 'project_id'))}/branches"
        return self._request("POST", path, body=branch)

    # ------------------------------------------------------------------
    # commits
    # ------------------------------------------------------------------
    def list_commits(self, project_id):
        """``GET /projects/{p}/commits`` — every commit of a project."""
        path = f"/projects/{_quote(_require(project_id, 'project_id'))}/commits"
        return self._request("GET", path) or []

    def get_commit(self, project_id, commit_id):
        """``GET /projects/{p}/commits/{commitId}`` — one commit."""
        path = (
            f"/projects/{_quote(_require(project_id, 'project_id'))}"
            f"/commits/{_quote(_require(commit_id, 'commit_id'))}"
        )
        return self._request("GET", path)

    def create_commit(self, project_id, changes):
        """``POST /projects/{p}/commits`` — commit raw ``change`` entries.

        ``changes`` is the spec's change list, each entry a ``DataVersion``
        such as ``{"@type": "DataVersion", "payload": {...}}``.  The service
        records them as the commit's change records, then readable at
        ``…/commits/{commitId}/changes``.

        The body is the spec's ``CommitRequest`` and nothing else — ``@type``,
        ``alias``, ``change``, ``description``, ``name`` (schema sets
        ``additionalProperties: false``).  Lineage is server-derived: the
        service fills ``previousCommit`` from the branch the commit lands on, so
        no ``previous`` member is sent.
        """
        if isinstance(changes, dict):
            changes = [changes]
        body = {"@type": "Commit", "change": [dict(change) for change in changes]}
        path = f"/projects/{_quote(_require(project_id, 'project_id'))}/commits"
        return self._request("POST", path, body=body)

    def commit_elements(self, project_id, elements):
        """Commit element payloads — the convenience over :meth:`create_commit`.

        Each element dict is wrapped as a ``DataVersion`` change entry, so a
        payload fetched with :meth:`get_elements` can be committed to another
        project unchanged.  The optional ``identity`` member is omitted, per the
        official ``ElementCommitRequest`` example: ``DataIdentityRequest``
        requires a real UUID ``@id``, and the service mints identities for
        payloads that arrive without one.
        """
        if isinstance(elements, dict):
            elements = [elements]
        changes = [{"@type": "DataVersion", "payload": element} for element in elements]
        return self.create_commit(project_id, changes)

    def head_commit(self, project_id, branch_id=None):
        """Resolve the head commit id of a branch (default branch by default).

        Walks the spec's own discovery chain — project → ``defaultBranch`` →
        branch → ``head`` — so a caller never has to hard-code a commit id.
        """
        project = None
        if branch_id is None:
            project = self.get_project(project_id)
            branch_id = _ref_id(
                project.get("defaultBranch") or project.get("default_branch")
            )
            if not branch_id:
                raise SysMLAPIError(
                    f"project {project_id} declares no defaultBranch",
                    url=self._url(f"/projects/{_quote(project_id)}"),
                    method="GET",
                    payload=project,
                )
        branch = self.get_branch(project_id, branch_id)
        commit_id = _ref_id(branch.get("head"))
        if not commit_id:
            raise SysMLAPIError(
                f"branch {branch_id} in project {project_id} declares no head",
                url=self._url(
                    f"/projects/{_quote(project_id)}/branches/{_quote(branch_id)}"
                ),
                method="GET",
                payload=branch,
            )
        return commit_id

    def get_changes(self, project_id, commit_id):
        """``GET …/commits/{cid}/changes`` — the commit's ``DataVersion`` records."""
        path = (
            f"/projects/{_quote(_require(project_id, 'project_id'))}"
            f"/commits/{_quote(_require(commit_id, 'commit_id'))}/changes"
        )
        return self._request("GET", path) or []

    def get_change(self, project_id, commit_id, change_id):
        """``GET …/changes/{changeId}`` — one ``DataVersion`` record."""
        path = (
            f"/projects/{_quote(_require(project_id, 'project_id'))}"
            f"/commits/{_quote(_require(commit_id, 'commit_id'))}"
            f"/changes/{_quote(_require(change_id, 'change_id'))}"
        )
        return self._request("GET", path)

    # ------------------------------------------------------------------
    # tags
    # ------------------------------------------------------------------
    def list_tags(self, project_id):
        """``GET /projects/{p}/tags`` — every tag of a project."""
        path = f"/projects/{_quote(_require(project_id, 'project_id'))}/tags"
        return self._request("GET", path) or []

    def get_tag(self, project_id, tag_id):
        """``GET /projects/{p}/tags/{tagId}`` — one tag."""
        path = (
            f"/projects/{_quote(_require(project_id, 'project_id'))}"
            f"/tags/{_quote(_require(tag_id, 'tag_id'))}"
        )
        return self._request("GET", path)

    def create_tag(self, project_id, name, commit_id):
        """``POST /projects/{p}/tags`` — tag a commit with a name.

        ``TagRequest`` requires both members and names the target
        ``taggedCommit``, an ``Identified`` reference (``{"@id": …}``).
        """
        tag = {
            "@type": "Tag",
            "name": _require(name, "name"),
            "taggedCommit": {"@id": _require(commit_id, "commit_id")},
        }
        path = f"/projects/{_quote(_require(project_id, 'project_id'))}/tags"
        return self._request("POST", path, body=tag)

    # ------------------------------------------------------------------
    # elements
    # ------------------------------------------------------------------
    def get_elements(self, project_id, commit_id, *, query=None):
        """``GET …/commits/{commitId}/elements`` — element payloads as dicts.

        ``query`` is an optional mapping of query parameters appended to the
        request (servers that filter server-side — ``{"select": "name"}``,
        ``{"@type": "PartDefinition"}`` …).  Values of ``None`` are dropped.
        """
        path = (
            f"/projects/{_quote(_require(project_id, 'project_id'))}"
            f"/commits/{_quote(_require(commit_id, 'commit_id'))}/elements"
        )
        return self._request("GET", path, params=query) or []

    def get_element(self, project_id, commit_id, element_id):
        """``GET …/elements/{elementId}`` — one element payload."""
        path = (
            f"/projects/{_quote(_require(project_id, 'project_id'))}"
            f"/commits/{_quote(_require(commit_id, 'commit_id'))}"
            f"/elements/{_quote(_require(element_id, 'element_id'))}"
        )
        return self._request("GET", path)

    def get_roots(self, project_id, commit_id):
        """``GET …/commits/{commitId}/roots`` — the commit's root elements."""
        path = (
            f"/projects/{_quote(_require(project_id, 'project_id'))}"
            f"/commits/{_quote(_require(commit_id, 'commit_id'))}/roots"
        )
        return self._request("GET", path) or []

    def get_relationships(self, project_id, commit_id, element_id, direction="both"):
        """``GET …/elements/{eid}/relationships`` — relationships of an element.

        ``direction`` is one of ``"in"``, ``"out"`` or ``"both"``, matching the
        spec's ``getRelationshipsByRelatedElement`` parameter enum.
        """
        if direction not in ("in", "out", "both"):
            raise ValueError(
                "direction must be 'in', 'out' or 'both', " f"got {direction!r}"
            )
        path = (
            f"/projects/{_quote(_require(project_id, 'project_id'))}"
            f"/commits/{_quote(_require(commit_id, 'commit_id'))}"
            f"/elements/{_quote(_require(element_id, 'element_id'))}/relationships"
        )
        return self._request("GET", path, params={"direction": direction}) or []

    def get_project_usage(self, project_id, commit_id, element_id):
        """``GET …/elements/{eid}/projectUsage`` — the derived project reference."""
        path = (
            f"/projects/{_quote(_require(project_id, 'project_id'))}"
            f"/commits/{_quote(_require(commit_id, 'commit_id'))}"
            f"/elements/{_quote(_require(element_id, 'element_id'))}/projectUsage"
        )
        return self._request("GET", path)

    @staticmethod
    def _query_body(name, where=None, select=None):
        """Build the spec's ``QueryRequest`` body (``openapi.json`` schemas).

        ``name`` is required by the schema.  ``select`` is the list of property
        names to return (``array of string``).  ``where`` is a
        ``ConstraintRequest``: a full ``PrimitiveConstraint`` /
        ``CompositeConstraint`` mapping is passed through, while a bare type
        name (or the ``{"@type": …}`` shorthand) becomes the equivalent
        ``PrimitiveConstraint`` equality test on ``@type``.
        """
        body = {"@type": "Query", "name": _require(name, "name")}
        if select is not None:
            body["select"] = (
                [select] if isinstance(select, str) else [str(one) for one in select]
            )
        if where is None:
            return body
        if isinstance(where, str):
            constraint = {"@type": where}
        elif isinstance(where, dict):
            constraint = dict(where)
        else:
            raise ValueError(
                f"where must be a constraint mapping or a type name, got {where!r}"
            )
        if constraint and "operator" not in constraint:
            for key, prop in (
                ("@type", "@type"),
                ("type", "@type"),
                ("name", "declaredName"),
                ("qualifiedName", "qualifiedName"),
            ):
                value = constraint.get(key)
                if value:
                    constraint = {
                        "@type": "PrimitiveConstraint",
                        "operator": "=",
                        "property": prop,
                        "value": [str(value)],
                    }
                    break
        if constraint:
            body["where"] = constraint
        return body

    def query_elements(
        self, project_id, where=None, *, select=None, name="query", commit_id=None
    ):
        """``POST /projects/{p}/query-results`` — run an ad-hoc element query.

        The body is the spec's ``QueryRequest``: ``name`` (required by the
        schema, defaulted here to ``"query"``), ``select`` — the properties to
        return, as a list of strings — and ``where``, a ``ConstraintRequest``
        such as ``{"@type": "PrimitiveConstraint", "operator": "=",
        "property": "@type", "value": ["PartDefinition"]}``.  A bare type name
        is shorthand for that primitive constraint; with no ``where`` at all
        the query matches every element.  ``commit_id`` adds the ``commitId``
        query parameter (the spec's ``defaultingCommitId``).  Returns the
        matching element payloads.
        """
        body = self._query_body(name, where, select)
        path = (
            f"/projects/{_quote(_require(project_id, 'project_id'))}" "/query-results"
        )
        return (
            self._request("POST", path, body=body, params={"commitId": commit_id}) or []
        )

    # ------------------------------------------------------------------
    # saved queries
    # ------------------------------------------------------------------
    def list_queries(self, project_id):
        """``GET /projects/{p}/queries`` — every saved query of a project."""
        path = f"/projects/{_quote(_require(project_id, 'project_id'))}/queries"
        return self._request("GET", path) or []

    def get_query(self, project_id, query_id):
        """``GET /projects/{p}/queries/{queryId}`` — one saved query."""
        path = (
            f"/projects/{_quote(_require(project_id, 'project_id'))}"
            f"/queries/{_quote(_require(query_id, 'query_id'))}"
        )
        return self._request("GET", path)

    def create_query(self, project_id, where, name, *, select=None):
        """``POST /projects/{p}/queries`` — persist a query for later reuse.

        ``where`` and ``name`` build the spec's ``QueryRequest`` body (see
        :meth:`query_elements`); ``name`` is required by the schema and
        ``select`` is the returned-property list.
        """
        query = self._query_body(name, where, select)
        path = f"/projects/{_quote(_require(project_id, 'project_id'))}/queries"
        return self._request("POST", path, body=query)

    def delete_query(self, project_id, query_id):
        """``DELETE /projects/{p}/queries/{queryId}`` — usually ``None``."""
        path = (
            f"/projects/{_quote(_require(project_id, 'project_id'))}"
            f"/queries/{_quote(_require(query_id, 'query_id'))}"
        )
        return self._request("DELETE", path)

    def query_results(self, project_id, query_id, *, commit_id=None):
        """``GET …/queries/{queryId}/results`` — execute a saved query.

        ``commit_id`` adds the ``commitId`` query parameter (the spec's
        ``defaultingCommitId``), so a query is evaluated at one commit's element
        slice rather than at the project head.
        """
        path = (
            f"/projects/{_quote(_require(project_id, 'project_id'))}"
            f"/queries/{_quote(_require(query_id, 'query_id'))}/results"
        )
        return self._request("GET", path, params={"commitId": commit_id}) or []
