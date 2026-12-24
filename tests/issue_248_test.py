"""Regression tests for issue #248: round trip drops prefix metadata on a
dependency.

``#Tag dependency A to B;`` carries its prefix metadata in the dependency
rule itself (``prefixMetadataAnnotation*``).  ``_make_dependency_dict``
never read it, so the ``PackageMember`` dict emitted a plain ``Dependency``
with no ``prefixMetadata`` anywhere, and the grammar ``Dependency`` class
had no ``prefixMetadata`` field and rendered no ``#`` prefix — the tag was
silently dropped on dump.

Pin the visitor dict carries the prefix, the round trip renders ``#Tag``,
multi-prefix forms, and a plain (no-prefix) dependency control.
"""

import sysmlpy as sp
from sysmlpy.antlr_visitor import parse_to_dict


def _roundtrip(src):
    return sp.loads(src).dump()


def _find_dependency_dict(d):
    stack = [d]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            if node.get("name") == "Dependency":
                return node
            stack.extend(node.values())
        elif isinstance(node, list):
            stack.extend(node)
    return None


def test_issue_248_plain_dependency_control():
    """Positive control: an unprefixed dependency already survived."""
    out = _roundtrip("package P { part def A; part def B; dependency A to B; }")
    assert "dependency A to B" in out, out
    assert "#Tag" not in out, out


def test_issue_248_dict_carries_prefix_metadata():
    """parse_to_dict emits the prefix metadata inside the Dependency dict."""
    d = parse_to_dict("package P { #Tag dependency A to B; }")
    dep = _find_dependency_dict(d)
    assert dep is not None, d
    prefix = dep.get("prefixMetadata")
    assert prefix, dep
    assert prefix[0]["declaredKeyword"] == "#", dep
    typing = prefix[0]["ownedFeatureTyping"]
    assert "Tag" in str(typing), dep


def test_issue_248_prefix_round_trip():
    out = _roundtrip("package P { #Tag dependency A to B; }")
    assert "#Tag dependency A to B;" in out, out


def test_issue_248_prefix_double_round_trip():
    out = _roundtrip("package P { #Tag dependency A to B; }")
    out2 = _roundtrip(out)
    assert "#Tag dependency A to B;" in out2, out2


def test_issue_248_multiple_prefixes():
    out = _roundtrip("package P { #Tag1 #Tag2 dependency A to B; }")
    assert "#Tag1" in out, out
    assert "#Tag2" in out, out
    assert "dependency A to B" in out, out
