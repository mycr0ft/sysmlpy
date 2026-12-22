"""Session-level notebook commands for the sysmlpy IPython magics.

PLAN-gaps phase 2b, gaps 8 and 9.  These are the command-layer counterparts of
the two session commands that stay inside the notebook, kept free of any
IPython import so they can be exercised head-on in tests:

    %sysml_export [PATH]   write the session model as standard interchange JSON
    %sysml_eval EXPR       evaluate an expression against the session model

Both are thin wrappers over code that already exists elsewhere:

* ``%sysml_export`` serializes the session model through
  :func:`sysmlpy.interchange.to_interchange` with ``standard=True`` — the
  KerML-namespaced profile (``kerml:``-qualified ``@type``, ``elementId`` UUIDs,
  ownership as membership-by-reference) added in phase 2a — and writes it with
  :func:`sysmlpy.interchange.interchange_to_json_text`.  Nothing new is
  computed: any document written here loads back through
  :func:`sysmlpy.interchange.from_interchange`, which detects the standard
  profile and normalizes it, so an export is never a one-way door.
* ``%sysml_eval`` wraps :func:`sysmlpy.evaluator.evaluate_expression`, the same
  entry point the REPL's ``%eval`` and the simulator use, so an expression
  means exactly what it means there.

The magics themselves are registered as ``%sysml_export`` and ``%sysml_eval``
(see PLAN-gaps.md phase 3b): the ``sysml_`` prefix keeps them from shadowing
pre-existing helpers such as the ``_publish`` used by ``%%sysml``.
"""

from __future__ import annotations

from pathlib import Path

from sysmlpy.interchange import interchange_to_json_text, to_interchange
from sysmlpy.repo_commands import CommandError, parse_options

__all__ = [
    "DEFAULT_EXPORT_PATH",
    "SessionCommands",
    "format_value",
]

#: ``%sysml_export``'s target when no path is given.  The stable-identity
#: workflow in ``interchange.py`` uses the same name for its registry file, so
#: a bare export lands where a later ``reconcile_with="model.json"`` expects it.
DEFAULT_EXPORT_PATH = "model.json"


def format_value(value) -> str:
    """Render an evaluated value the way the magics print it.

    SysML literal spelling for booleans (``true``/``false``) rather than
    Python's; everything else is ``str``.  Only the printed text is affected —
    the command still returns the live value.
    """
    if isinstance(value, bool):
        return "true" if value else "false"
    if value is None:
        return "null"
    return str(value)


class SessionCommands:
    """The session commands, with no IPython dependency of any kind.

    ``model_source`` is a zero-argument callable returning the session model
    (or ``None``) and ``out`` is injectable, mirroring
    :class:`sysmlpy.repo_commands.RepositoryCommands` so the magic layer stays
    a thin wrapper.
    """

    def __init__(self, model_source=None, *, out=None):
        self.model_source = model_source
        self.out = print if out is None else out

    # -- plumbing ----------------------------------------------------------
    def model(self):
        """The session model, or ``None`` when no cell has been parsed."""
        if self.model_source is None:
            return None
        return self.model_source()

    def run(self, command, line=""):
        """Dispatch ``%sysml_export``/``%sysml_eval`` by name."""
        handler = {
            "export": self.export,
            "eval": self.evaluate,
        }.get(command)
        if handler is None:
            raise CommandError(f"unknown session command {command}")
        return handler(line)

    # -- %sysml_export -----------------------------------------------------
    def export(self, line=""):
        """Write the session model as a standard interchange JSON document.

        Accepts the target as a positional path or ``--path=PATH`` (``-o``
        is the short form); with neither, :data:`DEFAULT_EXPORT_PATH` is
        used.  Returns the path written.
        """
        options, positional = parse_options(
            line,
            command="sysml_export",
            value_options=(("--path", "path"), ("-o", "path")),
        )
        if len(positional) > 1:
            raise CommandError("%sysml_export takes at most one target path")
        if options.get("path") and positional:
            raise CommandError(
                "%sysml_export takes either --path or a positional path, "
                "not both"
            )
        target = (options.get("path")
                  or (positional[0] if positional else DEFAULT_EXPORT_PATH))
        model = self.model()
        if model is None:
            raise CommandError(
                "no session model; parse a %%sysml cell before exporting"
            )
        document = to_interchange(model, standard=True)
        path = Path(target)
        try:
            path.write_text(interchange_to_json_text(document),
                            encoding="utf-8")
        except OSError as exc:
            raise CommandError(f"could not write {target}: {exc}") from exc
        self.out(f"wrote standard interchange JSON to {target}")
        return str(path)

    # -- %sysml_eval -------------------------------------------------------
    def evaluate(self, line=""):
        """Evaluate ``line`` as a SysML expression against the session model.

        The line is taken verbatim (no option parsing, so ``mass - 1`` is
        arithmetic rather than an option).  Returns the evaluated value and
        prints it as ``= <value>``.  An unresolvable name or a malformed
        expression raises :class:`CommandError` carrying the evaluator's
        message, so the magic prints it instead of a traceback.
        """
        expression = (line or "").strip()
        if not expression:
            raise CommandError("%sysml_eval needs an expression")
        model = self.model()
        if model is None:
            raise CommandError(
                "no session model; parse a %%sysml cell before evaluating"
            )
        from sysmlpy.evaluator import EvaluationError, evaluate_expression

        try:
            value = evaluate_expression(expression, model=model)
        except EvaluationError as exc:
            raise CommandError(str(exc)) from exc
        self.out(f"= {format_value(value)}")
        return value
