"""Issue #219: subsetting re-exported ISQ symbols resolves.

``_library_own_members`` only unioned a KerML namespace table's own
``_symbols``; the ISQ namespace re-exports the symbols of the namespaces it
imports (``ISQ::length`` is a re-exported ``ISQBase`` symbol) via its
``_imported_symbols`` table.  Membership now consults the import table too,
so ``width :> ISQ::length`` is recognized as subsetting a real library
feature instead of raising INCOMPATIBLE_SUBSETTING.
"""
import sysmlpy


SRC_ISQ_REEXPORT = """package P { part def Beam {
    attribute width :> ISQ::length;
    attribute loadLimit :> ISQ::force; }}"""

SRC_ISQ_UNKNOWN = """package P { part def Beam {
    attribute width :> ISQ::nonsuch; }}"""


def _errors(src: str):
    model = sysmlpy.loads(src)
    return [
        (i.code, i.reference)
        for i in sysmlpy.analyze(model, style_checks=False)
        if i.severity == "error"
    ]


def test_subsetting_reexported_isq_symbols_clean():
    issues = [
        (code, ref)
        for code, ref, _ in _errors(SRC_ISQ_REEXPORT)
        if code in ("INCOMPATIBLE_SUBSETTING", "UNDEFINED_SYMBOL")
    ]
    assert issues == [], issues


def test_unknown_isq_target_still_flagged():
    issues = _errors(SRC_ISQ_UNKNOWN)
    assert any(
        code == "INCOMPATIBLE_SUBSETTING" and "ISQ::nonsuch" in ref
        for code, ref in issues
    ), issues
