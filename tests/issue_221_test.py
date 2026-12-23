"""Issue #221: the leaf-name fallback stops rescuing unresolved prefixes.

Both ``_is_resolved`` and ``_check_feature_specialization`` fell back to the
bare leaf name after qualified lookup failed, so ``sample :> Q::readings``
— with ``Q`` declared but holding no ``readings`` — was silently accepted
whenever some unrelated local ``readings`` feature existed.  The fallback
now only applies when the qualified prefix itself fails to resolve, so a
declared ``Q`` with a missing leaf is reported: UNDEFINED_SYMBOL plus
INCOMPATIBLE_SUBSETTING on ``Q::readings``.
"""
import sysmlpy


SRC_PREFIX_RESOLVES = """package Q { attribute otherValues[*]; }
package P { part def Sensor {
    attribute readings[*];
    attribute sample :> Q::readings; }}"""

SRC_PREFIX_WITHOUT_LOCAL = """package Q { attribute otherValues[*]; }
package P { part def Sensor { attribute sample :> Q::readings; }}"""

# The genuine clean case: the declared prefix holds the subsetted leaf.
SRC_TRULY_CLEAN = """package Q { attribute readings[*]; }
package P { part def Sensor {
    attribute readings[*];
    attribute sample :> Q::readings; }}"""


def _errors(src: str):
    model = sysmlpy.loads(src)
    return [
        (i.code, i.reference)
        for i in sysmlpy.analyze(model, style_checks=False)
        if i.severity == "error"
    ]


def test_prefix_missing_leaf_reported_despite_local_feature():
    # Issue #221: the local same-named `readings` must not mask the
    # unresolved qualified target `Q::readings` (declared `Q`, no leaf).
    issues = _errors(SRC_PREFIX_RESOLVES)
    assert ("UNDEFINED_SYMBOL", "Q::readings") in issues, issues
    assert ("INCOMPATIBLE_SUBSETTING", "Q::readings") in issues, issues


def test_prefix_leaf_still_flagged_without_local_feature():
    issues = _errors(SRC_PREFIX_WITHOUT_LOCAL)
    assert ("UNDEFINED_SYMBOL", "Q::readings") in issues, issues
    assert ("INCOMPATIBLE_SUBSETTING", "Q::readings") in issues, issues


def test_declared_leaf_is_genuinely_clean():
    # A declared `Q` that actually holds `readings` stays silent, local
    # feature or not — the fix is not blanket suppression.
    issues = [
        (code, ref)
        for code, ref in _errors(SRC_TRULY_CLEAN)
        if code in ("INCOMPATIBLE_SUBSETTING", "UNDEFINED_SYMBOL")
    ]
    assert issues == [], issues
