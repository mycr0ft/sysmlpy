"""Repository-backed notebook commands for the sysmlpy IPython magics.

PLAN-gaps phase 3b, gap 6.  These are the command-layer counterparts of the
four Pilot kernel commands that talk to a SysML v2 model repository, kept
free of any IPython import so they can be exercised head-on in tests:

    %repo      set or print the repository API base path
    %projects  list repository projects as name plus UUID
    %publish   publish the model elements rooted at a name
    %load      load a previously published model into the session

Everything here is a thin wrapper over :mod:`sysmlpy.api`
(:class:`~sysmlpy.api.SysMLAPIClient`) and :mod:`sysmlpy.interchange`, so the
transport stays standard-library-only and no new dependency is introduced.

Command spellings mirror the Pilot implementation (see
``docs/sysml-magics.md``):

    %publish -d --project=P --branch=B NAME
    %load --id=ID --name=N --branch=B TARGET
    %projects
    %repo BASE_PATH

``-d`` asks for derived properties to be included.  sysmlpy computes only a
small derived subset (the qualified name path and the declared short name),
so ``-d`` sends exactly those and omits the remaining spec-derived
properties; that limitation is documented in ``docs/sysml-magics.md``.

Base-path resolution is left to :class:`~sysmlpy.api.SysMLAPIClient`, which
already honors ``ISYSML_API_BASE_PATH`` (the Pilot variable) alongside
``SYSML_API_BASE`` and ``SYSML2_API_BASE``.
"""

from __future__ import annotations

import shlex
import uuid

from sysmlpy.api import SysMLAPIClient, SysMLAPIError

__all__ = [
    "CommandError",
    "DEFAULT_BRANCH",
    "DEFAULT_PROJECT",
    "RepositoryCommands",
    "elements_for_publish",
    "find_element",
    "parse_options",
    "qualified_name",
]

#: Branch used by ``%publish`` and ``%load`` when ``--branch`` is omitted.
DEFAULT_BRANCH = "main"

#: Project used by ``%publish`` when ``--project`` is omitted and the
#: published element offers no root package name to borrow.
DEFAULT_PROJECT = "sysmlpy"

#: ``%load``'s bare-invocation target name in the user namespace.
DEFAULT_LOAD_TARGET = "model"


class CommandError(Exception):
    """A repository command could not be carried out.

    Raised for user mistakes (bad option, missing name, unknown element) as
    well as for repository failures, so the magic layer can report one shape
    of message for both.
    """


# ---------------------------------------------------------------------------
# small payload helpers
# ---------------------------------------------------------------------------

def _payload_identifier(payload, *keys):
    """Identifier of a service payload, tolerating the reference forms."""
    if not isinstance(payload, dict):
        return None
    for key in keys:
        value = payload.get(key)
        if isinstance(value, str) and value:
            return value
        if isinstance(value, dict):
            for ref_key in ("identifier", "@id", "id"):
                ref = value.get(ref_key)
                if isinstance(ref, str) and ref:
                    return ref
    return None


def _payload_name(payload):
    """Declared name of a service payload, tolerating both spellings."""
    if not isinstance(payload, dict):
        return None
    for key in ("name", "declaredName", "declared_name"):
        value = payload.get(key)
        if isinstance(value, str) and value:
            return value
    return None


def _looks_like_identifier(value):
    try:
        uuid.UUID(str(value))
    except (TypeError, ValueError, AttributeError):
        return False
    return True


# ---------------------------------------------------------------------------
# element names inside the session model
# ---------------------------------------------------------------------------

def _iter_elements(root):
    """Yield ``root`` and every element below it, depth first."""
    stack = [root]
    seen = set()
    while stack:
        node = stack.pop()
        marker = id(node)
        if marker in seen:
            continue
        seen.add(marker)
        yield node
        children = getattr(node, "children", None)
        if isinstance(children, (list, tuple)):
            stack.extend(reversed(list(children)))


def qualified_name(element, limit=256):
    """The ``A::B::C`` path of an element, or an empty string at the root.

    The model root is left out: a parsed root namespace carries a generated
    identifier as its name, which would make every derived path unreadable.
    """
    parts = []
    node = element
    while node is not None and len(parts) < limit:
        parent = getattr(node, "parent", None)
        if parent is None or parent is node:
            break
        name = getattr(node, "name", None)
        if isinstance(name, str) and name:
            parts.append(name)
        node = parent
    return "::".join(reversed(parts))


def find_element(model, name):
    """Resolve ``name`` to one element of ``model``.

    An exact declared name wins; an ``A::B::C`` path is matched against the
    qualified path of every element.  Ambiguity is an error rather than a
    guess, and the message names the paths that would disambiguate.
    """
    if model is None:
        raise CommandError(
            "no session model; parse a %%sysml cell before publishing"
        )
    if not name:
        raise CommandError("an element name is required")
    candidates = [
        element
        for element in _iter_elements(model)
        if getattr(element, "name", None) == name
    ]
    if "::" in name:
        by_path = [
            element
            for element in _iter_elements(model)
            if qualified_name(element) == name
        ]
        if by_path:
            if len(by_path) == 1:
                return by_path[0]
            candidates = by_path
    if not candidates:
        raise CommandError(f"no element named {name} in the session model")
    if len(candidates) > 1:
        paths = sorted({qualified_name(element) for element in candidates})
        raise CommandError(
            f"{name} is ambiguous; qualify it as one of: " + ", ".join(paths)
        )
    return candidates[0]


# ---------------------------------------------------------------------------
# publish payloads
# ---------------------------------------------------------------------------

def _stable_identifier(model, element, cache):
    """Stable UUID for ``element``, matching the interchange ``@id`` scheme."""
    if cache is None:
        from sysmlpy.interchange import stable_ids

        cache = stable_ids(model)
    identifier = cache.get(element)
    if not identifier:
        from sysmlpy.interchange import STABLE_NAMESPACE

        identifier = "sysml:" + str(
            uuid.uuid5(STABLE_NAMESPACE, qualified_name(element))
        )
    _, _, value = str(identifier).partition(":")
    return value or str(identifier)


def _metaclass_name(element):
    """The EJSON ``@type`` of an element ("PartUsage", "Package", ...)."""
    grammar = getattr(element, "grammar", None)
    if grammar is not None:
        name = type(grammar).__name__
        if name and name not in ("dict", "object"):
            return name
    kind = getattr(element, "sysml_type", None)
    if not kind:
        return "Namespace"
    kind = "".join(
        part.capitalize() for part in str(kind).replace("_", " ").split()
    )
    if kind.lower() in ("model", "namespace", "package", "rootnamespace"):
        return "Package" if kind.lower() == "package" else "Namespace"
    suffix = "Definition" if getattr(element, "is_definition", False) else "Usage"
    return kind + suffix


def elements_for_publish(model, element, *, include_derived=False, ids=None):
    """Flat service element payloads for the subtree rooted at ``element``.

    The traversal follows ownership only, so every payload after the first
    carries an ``owner`` reference to its parent in the published set.  The
    root itself carries no owner: its owner lies outside the published set,
    and inventing a stub for it would overwrite repository content that this
    call never read.

    ``include_derived`` adds the derived properties sysmlpy can compute
    (``qualifiedName``, and ``shortName`` when declared).  The remaining
    spec-derived properties are not computed anywhere in sysmlpy, so they are
    simply absent.
    """
    if element is None:
        raise CommandError("nothing to publish")
    from sysmlpy.interchange import stable_ids

    if ids is None:
        ids = stable_ids(model if model is not None else element)
    payloads = []

    def visit(node, owner_id):
        identifier = _stable_identifier(model, node, ids)
        payload = {"@type": _metaclass_name(node), "identifier": identifier}
        declared = getattr(node, "name", None)
        if isinstance(declared, str) and declared:
            payload["declaredName"] = declared
        if owner_id:
            payload["owner"] = {"identifier": owner_id}
        if include_derived:
            path = qualified_name(node)
            if path:
                payload["qualifiedName"] = path
            short = getattr(node, "short_name", None)
            if isinstance(short, str) and short:
                payload["shortName"] = short
        payloads.append(payload)
        children = getattr(node, "children", None)
        if isinstance(children, (list, tuple)):
            for child in children:
                visit(child, identifier)

    visit(element, None)
    return payloads


# ---------------------------------------------------------------------------
# option parsing
# ---------------------------------------------------------------------------

def parse_options(line, *, command, value_options=(), flags=()):
    """Split a magic line into flag/value options and positional arguments.

    Accepts ``--opt=value`` and ``--opt value``; ``-d`` and ``--derived`` are
    booleans.  Unknown options are errors, so a typo cannot silently publish
    to the wrong branch.
    """
    value_map = dict(value_options)
    flag_map = dict(flags)
    tokens = shlex.split(line or "")
    options = {}
    positional = []
    index = 0
    while index < len(tokens):
        token = tokens[index]
        index += 1
        if token.startswith("--") and "=" in token:
            key, _, value = token.partition("=")
            if key not in value_map:
                raise CommandError(
                    f"%{command}: unknown option {key}; "
                    f"known options are {_option_list(value_map, flag_map)}"
                )
            options[value_map[key]] = value
        elif token in value_map:
            if index >= len(tokens):
                raise CommandError(f"%{command}: {token} needs a value")
            options[value_map[token]] = tokens[index]
            index += 1
        elif token in flag_map:
            options[flag_map[token]] = True
        elif token.startswith("-") and token != "-":
            raise CommandError(
                f"%{command}: unknown option {token}; "
                f"known options are {_option_list(value_map, flag_map)}"
            )
        else:
            positional.append(token)
    return options, positional


def _option_list(value_map, flag_map):
    names = list(flag_map) + [f"{name}=VALUE" for name in value_map]
    return ", ".join(names) if names else "none"


# ---------------------------------------------------------------------------
# the command layer
# ---------------------------------------------------------------------------

class RepositoryCommands:
    """The repository commands, with no IPython dependency of any kind.

    ``model_source`` is a zero-argument callable returning the session model
    (or ``None``); ``client`` lets tests inject a client pointed at an
    in-process server; ``environ`` and ``out`` are injectable for the same
    reason.
    """

    def __init__(self, model_source=None, *, client=None, out=None):
        self.model_source = model_source
        self._client = client
        self.out = print if out is None else out
        self.last_target = None

    # -- plumbing ----------------------------------------------------------
    @property
    def client(self):
        """The repository client, created on first use."""
        if self._client is None:
            self._client = SysMLAPIClient()
        return self._client

    def model(self):
        """The session model, or ``None`` when no cell has been parsed."""
        if self.model_source is None:
            return None
        return self.model_source()

    def run(self, command, line=""):
        """Dispatch ``%repo``/``%projects``/``%publish``/``%load`` by name."""
        handler = {
            "repo": self.repo,
            "projects": self.projects,
            "publish": self.publish,
            "load": self.load,
        }.get(command)
        if handler is None:
            raise CommandError(f"unknown repository command {command}")
        return handler(line)

    # -- %repo -------------------------------------------------------------
    def repo(self, line=""):
        """Set or print the API base path used by the other commands."""
        argument = (line or "").strip()
        if argument.startswith(("\"", "'")) and len(argument) > 1:
            argument = shlex.split(argument)[0]
        if not argument:
            client = self.client
            self.out(f"api base path: {client.base_url}")
            if getattr(client, "token", None):
                self.out("token: configured")
            else:
                self.out("token: anonymous")
            return client.base_url
        token = getattr(self._client, "token", None) if self._client else None
        try:
            self._client = SysMLAPIClient(base_url=argument, token=token)
        except ValueError as exc:
            raise CommandError(str(exc)) from exc
        self.out(f"api base path set to {self._client.base_url}")
        return self._client.base_url

    # -- %projects ---------------------------------------------------------
    def projects(self, line=""):
        """List repository projects as name plus UUID."""
        options, positional = parse_options(line, command="sysml_projects")
        if options or positional:
            raise CommandError("%sysml_projects takes no arguments")
        try:
            rows = self.client.list_projects()
        except SysMLAPIError as exc:
            raise CommandError(str(exc)) from exc
        if not rows:
            self.out(
                f"no projects in the repository at {self.client.base_url}"
            )
            return []
        self.out("name".ljust(24) + "uuid")
        for row in rows:
            name = _payload_name(row) or "-"
            identifier = _payload_identifier(row, "identifier", "@id") or "-"
            self.out(f"{name:<24} {identifier}")
        return rows

    # -- %publish ----------------------------------------------------------
    def publish(self, line=""):
        """Publish the model elements rooted at NAME to the repository."""
        options, positional = parse_options(
            line,
            command="sysml_publish",
            value_options=(("--project", "project"), ("--branch", "branch")),
            flags=(("-d", "derived"), ("--derived", "derived")),
        )
        if len(positional) != 1:
            raise CommandError(
                "%sysml_publish needs exactly one element name, "
                "for example %sysml_publish --project=Demo Camera"
            )
        model = self.model()
        if model is None:
            raise CommandError(
                "no session model; parse a %%sysml cell before publishing"
            )
        element = find_element(model, positional[0])
        project_name = options.get("project") or self._default_project(element)
        branch_name = options.get("branch") or DEFAULT_BRANCH
        elements = elements_for_publish(
            model, element, include_derived=bool(options.get("derived"))
        )
        try:
            project = self._resolve_project(project_name)
            project_id = _payload_identifier(project, "identifier", "@id")
            if not project_id:
                raise CommandError(
                    f"project {project_name} came back without an identifier"
                )
            branch = self._resolve_branch(project_id, branch_name)
            branch_id = _payload_identifier(branch, "identifier", "@id")
            previous = _payload_identifier(branch.get("head") if isinstance(
                branch, dict) else None, "identifier", "@id")
            commit = self.client.commit_elements(
                project_id, elements, previous=previous
            )
        except SysMLAPIError as exc:
            raise CommandError(str(exc)) from exc
        commit_id = (
            _payload_identifier(commit, "identifier", "@id")
            or _payload_identifier(commit, "commit", "head")
            or "-"
        )
        self.out(
            f"published {len(elements)} element(s) rooted at "
            f"{positional[0]} to project {project_name} "
            f"branch {branch_name}"
        )
        self.out(f"commit: {commit_id}")
        return {
            "project": project_name,
            "project_identifier": project_id,
            "branch": branch_name,
            "branch_identifier": branch_id,
            "commit": commit_id,
            "elements": len(elements),
        }

    def _default_project(self, element):
        """Project name to publish into when ``--project`` is omitted."""
        names = []
        node = element
        while node is not None:
            parent = getattr(node, "parent", None)
            if parent is None or parent is node:
                break
            candidate = getattr(node, "name", None)
            if isinstance(candidate, str) and candidate:
                names.append(candidate)
            node = parent
        return names[-1] if names else DEFAULT_PROJECT

    def _resolve_project(self, name):
        """Find the project called ``name`` (or by UUID), creating it if new."""
        for row in self.client.list_projects():
            if _payload_name(row) == name:
                return row
            if _payload_identifier(row, "identifier", "@id") == name:
                return row
        if _looks_like_identifier(name):
            try:
                return self.client.get_project(name)
            except SysMLAPIError as exc:
                if not exc.is_not_found:
                    raise
        project = self.client.create_project(name)
        self.out(f"created project {name}")
        return project

    def _resolve_branch(self, project_id, name):
        """Find the branch called ``name``, creating it if new."""
        for row in self.client.list_branches(project_id):
            if _payload_name(row) == name:
                return row
            if _payload_identifier(row, "identifier", "@id") == name:
                return row
        branch = self.client.create_branch(project_id, name=name)
        self.out(f"created branch {name}")
        return branch

    # -- %load -------------------------------------------------------------
    def load(self, line=""):
        """Load a published model by project UUID or project name."""
        options, positional = parse_options(
            line,
            command="sysml_load",
            value_options=(
                ("--id", "identifier"),
                ("--name", "name"),
                ("--branch", "branch"),
            ),
        )
        if len(positional) > 1:
            raise CommandError("%sysml_load takes at most one target name")
        target = positional[0] if positional else DEFAULT_LOAD_TARGET
        self.last_target = target
        identifier = options.get("identifier")
        project_name = options.get("name")
        if identifier and project_name:
            raise CommandError(
                "%sysml_load takes either --id or --name, not both"
            )
        if not identifier and not project_name:
            raise CommandError(
                "%sysml_load needs --id=PROJECT-UUID or --name=PROJECT-NAME"
            )
        from sysmlpy.interchange import elements_to_interchange, from_interchange

        try:
            project = self._load_project(identifier, project_name)
            project_id = _payload_identifier(project, "identifier", "@id")
            if not project_id:
                raise CommandError("the project payload has no identifier")
            branch = self._load_branch(project, project_id, options.get("branch"))
            commit_id = _payload_identifier(
                branch.get("head") if isinstance(branch, dict) else None,
                "identifier", "@id",
            )
            if not commit_id:
                raise CommandError(
                    f"branch {_payload_name(branch) or options.get('branch')} "
                    f"of project {project_name or identifier} declares no head"
                )
            payload = self.client.get_elements(project_id, commit_id)
        except SysMLAPIError as exc:
            raise CommandError(str(exc)) from exc
        elements = payload if isinstance(payload, list) else []
        if not elements:
            raise CommandError(
                f"commit {commit_id} of project {project_name or identifier} "
                "holds no elements"
            )
        model = from_interchange(elements_to_interchange(elements))
        self.out(
            f"loaded {len(elements)} element(s) from project "
            f"{project_name or identifier} commit {commit_id} into {target}"
        )
        return model

    def _load_project(self, identifier, name):
        if identifier:
            try:
                return self.client.get_project(identifier)
            except SysMLAPIError as exc:
                if not exc.is_not_found:
                    raise
                raise CommandError(
                    f"no project with identifier {identifier}"
                ) from exc
        for row in self.client.list_projects():
            if _payload_name(row) == name:
                return row
        raise CommandError(f"no project named {name}")

    def _load_branch(self, project, project_id, name):
        if name:
            for row in self.client.list_branches(project_id):
                if _payload_name(row) == name:
                    return row
                if _payload_identifier(row, "identifier", "@id") == name:
                    return row
            raise CommandError(
                f"no branch named {name} in project "
                f"{_payload_name(project) or project_id}"
            )
        default = _payload_identifier(
            project.get("defaultBranch") if isinstance(project, dict) else None,
            "identifier", "@id",
        )
        if default:
            return self.client.get_branch(project_id, default)
        branches = self.client.list_branches(project_id)
        if not branches:
            raise CommandError(
                f"project {_payload_name(project) or project_id} has no branches"
            )
        for row in branches:
            if _payload_name(row) == DEFAULT_BRANCH:
                return row
        return branches[0]

    # -- binding -----------------------------------------------------------
    def bind(self, shell, model, target=None):
        """Bind a loaded model as ``model``, ``_sysml`` and ``target``."""
        namespace = {"model": model, "_sysml": model}
        if target and target not in ("model", "_sysml"):
            namespace[target] = model
        if shell is not None and hasattr(shell, "push"):
            shell.push(namespace)
        return namespace
