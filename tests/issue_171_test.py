"""Regression tests for issue #171: ``#M`` prefix metadata dropped on
attribute usages and definitions.

``#M attribute x;`` (and combined forms like ``in abstract #M attribute
w;`` or ``ref #M attribute a : T;``) parse the metadata onto
``usageExtensionKeyword`` in the usage prefix; ``#M attribute def A;`` puts
it on the definition prefix. Neither was collected, so ``loads()``
dropped the annotations.
"""

import sysmlpy as sp

_HEAD = "metadata def M; attribute def T; "

_USAGE_CASES = [
    _HEAD + "#M attribute x;",
    _HEAD + "in abstract #M attribute w;",
    _HEAD + "ref #M attribute a : T;",
]

_DEFINITION_CASES = [
    "metadata def M; #M attribute def A;",
]


def _flat(source):
    return " ".join(sp.loads(source).dump().split())


def _wrapped(inner):
    return "package P { %s }" % inner


def test_issue_171_prefix_metadata_on_attribute_usages():
    for inner in _USAGE_CASES:
        src = _wrapped(inner)
        assert _flat(src) == src, src


def test_issue_171_prefix_metadata_on_attribute_definition():
    for inner in _DEFINITION_CASES:
        src = _wrapped(inner)
        assert _flat(src) == src, src


def test_issue_171_round_trip_is_idempotent():
    for inner in _USAGE_CASES + _DEFINITION_CASES:
        src = _wrapped(inner)
        assert _flat(_flat(src)) == src, src
