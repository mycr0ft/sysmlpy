"""Issue #235: configurable REQUIREMENT_UNCOVERED scope in ``analyze()``.

Reporter fixture::

    package P {
        requirement goal;
        requirement spec {
            requirement r;
        }
    }

Default behavior is preserved (three warnings for ``P::goal``,
``P::spec``, ``P::spec::r``).  ``uncovered_scope`` limits the warnings
to the given qualified-name prefixes; ``uncovered_leaf_only`` flags
leaves only.  The filter applies only to this diagnostic — the full
traceability report and the satisfy-or-verify rule are unchanged.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from sysmlpy import loads
from sysmlpy.semantic import analyze
from sysmlpy.traceability import extract_traceability

FIXTURE = """
package P {
    requirement goal;
    requirement spec {
        requirement r;
    }
}
"""


def _uncovered_codes(model, **kwargs):
    result = analyze(model, **kwargs)
    return [i for i in result if i.code == "REQUIREMENT_UNCOVERED"]


def _refs(issues):
    return sorted(i.reference for i in issues)


def test_default_reports_all_three():
    """Default: warn for P::goal, P::spec and P::spec::r (unchanged)."""
    model = loads(FIXTURE)
    issues = _uncovered_codes(model)
    assert _refs(issues) == sorted(["P::goal", "P::spec", "P::spec::r"])


def test_scope_limits_to_package():
    """uncovered_scope=['P::spec'] → warn only for P::spec::r (and the
    container P::spec itself is still a non-leaf requirement)."""
    model = loads(FIXTURE)
    issues = _uncovered_codes(model, uncovered_scope=["P::spec"])
    assert _refs(issues) == sorted(["P::spec", "P::spec::r"])


def test_scope_with_leaf_only():
    """leaf-only under a scope → warn only for the leaf P::spec::r."""
    model = loads(FIXTURE)
    issues = _uncovered_codes(
        model, uncovered_scope=["P::spec"], uncovered_leaf_only=True
    )
    assert _refs(issues) == ["P::spec::r"]


def test_leaf_only_without_scope():
    """leaf-only globally: P::spec has nested requirement r, so only the
    true leaves P::goal and P::spec::r are flagged."""
    model = loads(FIXTURE)
    issues = _uncovered_codes(model, uncovered_leaf_only=True)
    assert _refs(issues) == sorted(["P::goal", "P::spec::r"])


def test_covered_requirement_makes_parent_non_leaf():
    """A nested requirement that IS covered still makes its parent a
    container: leaf-only skips the parent but never adds the covered
    child to the warnings (the satisfy/verify rule is unchanged)."""
    src = """
package P {
    requirement goal;
    requirement spec {
        requirement r;
        part p1;
        satisfy r by p1;
    }
}
"""
    model = loads(src)
    issues = _uncovered_codes(model, uncovered_leaf_only=True)
    # P::spec keeps a nested (covered) requirement r → not a leaf; the
    # satisfied r is never flagged; goal is a leaf and still flagged.
    assert _refs(issues) == ["P::goal"]


def test_traceability_report_itself_unfiltered():
    """The full traceability report must be unaffected by the filter
    (the diagnostic filter never trims report.requirements)."""
    model = loads(FIXTURE)
    _uncovered_codes(model, uncovered_scope=["P::spec"], uncovered_leaf_only=True)
    report = extract_traceability(model)
    assert len(report.requirements) == 3


def test_out_of_scope_package_untouched_by_other_diagnostics():
    """The filter applies only to REQUIREMENT_UNCOVERED: scope filtering
    must not suppress or alter any other diagnostic."""
    src = """
package P {
    requirement goal;
    requirement spec {
        requirement r;
    }
}
package Q {
    part x = 1;
}
"""
    model = loads(src)
    plain = _uncovered_codes(model)
    scoped = _uncovered_codes(model, uncovered_scope=["P::spec"])
    # only REQUIREMENT_UNCOVERED refs shrink; nothing else changes shape
    assert _refs(plain) == sorted(["P::goal", "P::spec", "P::spec::r"])
    assert _refs(scoped) == sorted(["P::spec", "P::spec::r"])
