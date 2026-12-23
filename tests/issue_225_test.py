"""Issue #225: nested redefinition of an inherited library feature keeps its type.

Redefining an inherited library feature without restating its type
(``attribute :>> unitConversion``) lost the declared type ``UnitConversion``,
so the nested body's scope had nothing to resolve against and every
contained feature fell back to the library simple-name rescue, emitting
IMPLICIT_LIBRARY_IMPORT (e.g. ``conversionFactor``).  ``_feature_scope_types``
now resolves the redefined library feature's declared type through its
defining library supertype chain.  Restating ``: UnitConversion`` explicitly
already worked and stays clean.
"""
import sysmlpy


SRC_LIBRARY_REDEFINITION = """package P { private import MeasurementReferences::*;
    attribute u : DimensionOneUnit {
        attribute :>> unitConversion {
            attribute :>> conversionFactor = 2; } }}"""

SRC_EXPLICIT_TYPE = """package P { private import MeasurementReferences::*;
    attribute u : UnitConversion {
        attribute :>> conversionFactor = 2; }}"""


def _library_imports(src: str):
    model = sysmlpy.loads(src)
    return [
        (i.code, i.reference)
        for i in sysmlpy.analyze(model, style_checks=False)
        if i.code == "IMPLICIT_LIBRARY_IMPORT"
    ]


def test_nested_library_redefinition_resolves_declared_type():
    issues = _library_imports(SRC_LIBRARY_REDEFINITION)
    assert issues == [], issues


def test_explicit_type_control_clean():
    issues = _library_imports(SRC_EXPLICIT_TYPE)
    assert issues == [], issues
