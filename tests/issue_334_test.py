"""Issue #334: local lookup must not reach outside the lexical scope.

``analysis example { y = f(x); }`` is inside package ``P``, which imports
``Types::*``, so ``x`` is ``Types::x : B`` and ``f(x)`` is an incompatible
argument.  Once ``analyze()`` had materialised the model's root grammar the
lookup instead answered with ``Other::x`` -- a member of an unrelated package
that merely appears earlier in the grammar -- so the *first* call reported
the mismatch and the *second* call (on the same, now dumped, model) did not.

A member of a definition that merely sits somewhere in the grammar is not in
scope for an expression elsewhere: the answer must come from the enclosing
body or from the symbol table, and it must be the same answer on every call.
"""

import sysmlpy as sp

CODE = "CALC_INCOMPATIBLE_ARGUMENT"

REPRODUCER = """
package Other { part x : Types::A; }
package Types { part def A; part def B; part x : B; }
package P {
  private import Types::*;
  calc def f { in arg : A; return : A = arg; }
  analysis example { y = f(x); }
}
"""


def _flags(model):
    return [issue for issue in sp.analyze(model, style_checks=False)
            if issue.code == CODE]


def test_import_outranks_unrelated_package_on_every_run(tmp_path):
    path = tmp_path / "scope.sysml"
    path.write_text(REPRODUCER, encoding="utf-8")
    model = sp.load_files([str(path)])

    runs = [_flags(model) for _ in range(3)]

    assert [[issue.code for issue in run] for run in runs] == [[CODE]] * 3
    message = runs[0][0].message
    # The imported declaration decides: ``Types::x : B``, not ``Other::x : A``.
    assert "of type 'B'" in message
    assert "expected 'A'" in message


def test_import_decides_when_the_root_grammar_exists_up_front():
    """``loads()`` has the whole grammar from the start: same verdict."""
    model = sp.loads(REPRODUCER)

    assert [issue.code for issue in _flags(model)] == [CODE]
    assert [issue.code for issue in _flags(model)] == [CODE]


def test_control_compatible_import_reports_nothing(tmp_path):
    """The mirror image: when the imported ``x`` *is* an ``A``, it is fine."""
    path = tmp_path / "scope_ok.sysml"
    path.write_text(
        """
package Other { part x : Types::B; }
package Types { part def A; part def B; part x : A; }
package P {
  private import Types::*;
  calc def f { in arg : A; return : A = arg; }
  analysis example { y = f(x); }
}
""",
        encoding="utf-8",
    )
    model = sp.load_files([str(path)])

    assert [_flags(model), _flags(model)] == [[], []]


def test_control_enclosing_body_member_still_wins():
    """A real body-local declaration still shadows the import (#315)."""
    model = sp.loads(
        """
package Types { part def A; part def B; }
package P {
  private import Types::*;
  calc def f { in arg : A; return : A = arg; }
  analysis example { part x : Types::B; y = f(x); }
}
"""
    )

    flags = _flags(model)

    assert [issue.code for issue in flags] == [CODE]
    assert "of type 'Types::B'" in flags[0].message
