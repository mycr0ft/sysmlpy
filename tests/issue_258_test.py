"""Issue #258: package-level member visibility (private) round trip.

Prior art (see issue #249): a package-level member's visibility
(``private`` / ``public`` / ``protected``) was dropped on the dump round
trip while the same member inside a body kept it.  The member prefix
(``VisibilityIndicator`` -> ``MemberPrefix``) parsed in
``MemberPrefixContext`` was threaded into the occurrence-usage makers but
either misrouted into the usage-level ``prefix`` slot (which expects an
OccurrenceUsagePrefix — that even made the classes layer fail with
``ValueError: The name of the element did not match.`` for port/item) or
dropped entirely, so the ``PackageMember`` wrapper arrived with
``prefix: null`` and the dump had no visibility to emit.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

# pylint: disable=wrong-import-position
from sysmlpy import loads


def _roundtrip_dump(source: str) -> str:
    """Load a snippet and return member lines of the re-dumped package."""
    dump = loads(source).dump()
    return "\n".join(
        line for line in dump.splitlines()
        if line.strip() not in ("package P {", "}")
    )


def _loads_ok(source: str, needle: str):
    """Round trip and assert the needle reached the dump verbatim."""
    dumped = _roundtrip_dump(source)
    assert needle in dumped, f"{needle!r} missing from dump: {dumped!r}"
    return dumped


# The three rows from the issue body: all dump with ``private`` kept.
def test_issue_258_package_level_ref():
    _loads_ok("package P { private ref z0; }", "private  ref z0;")


def test_issue_258_package_level_ref_typed():
    _loads_ok(
        "package P { private ref r : A; part def A; }",
        "private  ref r : A;",
    )


def test_issue_258_package_level_attribute():
    _loads_ok("package P { private attribute a; }", "private  attribute a;")


# Generic plumbing: the member prefix must survive on every usage kind,
# not just ref/attribute.
def test_issue_258_package_level_part():
    _loads_ok("package P { private part p1; }", "private  part p1;")


def test_issue_258_package_level_part_def():
    _loads_ok("package P { private part def A1; }", "private  part def A1;")


def test_issue_258_package_level_port():
    _loads_ok("package P { private port pt1; }", "private  port pt1;")


def test_issue_258_package_level_action():
    _loads_ok("package P { private action a1; }", "private  action a1;")


def test_issue_258_package_level_state():
    _loads_ok("package P { private state s1; }", "private  state s1;")


def test_issue_258_package_level_flow():
    _loads_ok("package P { private flow f1; }", "private  flow f1;")


def test_issue_258_package_level_constraint():
    _loads_ok("package P { private constraint c1; }", "private  constraint c1;")


def test_issue_258_package_level_requirement():
    _loads_ok(
        "package P { private requirement r1; }", "private  requirement r1;")


def test_issue_258_package_level_allocations_and_views():
    _loads_ok("package P { private allocation al1; }",
              "private  allocation al1;")
    _loads_ok("package P { private view v1; }", "private  view v1;")


def test_issue_258_package_level_case_and_message():
    _loads_ok("package P { private case cs1; }", "private  case cs1;")
    _loads_ok("package P { private message mg1; }", "private  message mg1;")


# The in-body equivalent keeps working (control from the issue body).
def test_issue_258_body_level_ref_control():
    _loads_ok(
        "package P { part def D { private ref z0; } }",
        "private ref z0;",
    )


# A member without a prefix must not grow one.
def test_issue_258_no_prefix_control():
    dumped = _roundtrip_dump("package P { ref z2; }")
    assert "private" not in dumped, dumped
    assert "ref z2;" in dumped, dumped


# public / protected cover the other VisibilityIndicator arms.
def test_issue_258_public_and_protected():
    _loads_ok("package P { public ref z0; }", "public  ref z0;")
    _loads_ok("package P { protected ref z0; }", "protected  ref z0;")
