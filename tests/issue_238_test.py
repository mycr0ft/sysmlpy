"""Issue #238: nested redefinition through a local library subtype.

``attribute def LocalUnit :> MeasurementReferences::DimensionOneUnit`` is a
model-local alias for a library unit.  Redefining the inherited
``unitConversion`` under a usage typed with that local subtype lost the
#225 resolution: the enclosing-type walk canonicalized only scope names
that are library names directly, ``LocalUnit`` canonicalized to nothing,
and the walk never followed the local subtype's supertype chain up to
``MeasurementUnit`` where ``unitConversion : UnitConversion`` is declared.
The member then fell back to the library simple-name rescue, emitting
IMPLICIT_LIBRARY_IMPORT (``conversionFactor``).  ``_library_scope_types_
for_redefinition`` now chases model-local supertypes until a library-
canonical name appears (the same chase the library side already does with
``_library_type_supertypes``).
"""
import sysmlpy


SRC_LOCAL_SUBTYPE = """package P {
    private import MeasurementReferences::*;
    attribute def LocalUnit :> MeasurementReferences::DimensionOneUnit;
    attribute u : LocalUnit {
        attribute :>> unitConversion {
            attribute :>> conversionFactor = 2.0; } }}"""

SRC_DIRECT_LIBRARY_TYPE = """package P {
    private import MeasurementReferences::*;
    attribute u : MeasurementReferences::DimensionOneUnit {
        attribute :>> unitConversion {
            attribute :>> conversionFactor = 2.0; } }}"""

SRC_MISSPELLED_MEMBER = """package P {
    private import MeasurementReferences::*;
    attribute def LocalUnit :> MeasurementReferences::DimensionOneUnit;
    attribute u : LocalUnit {
        attribute :>> unitConversion {
            attribute :>> conversionFacto = 2.0; } }}"""


def _issues(src: str):
    model = sysmlpy.loads(src)
    return [
        (i.code, i.reference)
        for i in sysmlpy.analyze(model, style_checks=False)
    ]


def test_local_subtype_redefinition_no_implicit_import():
    assert _issues(SRC_LOCAL_SUBTYPE) == [], _issues(SRC_LOCAL_SUBTYPE)


def test_direct_library_type_control_clean():
    assert _issues(SRC_DIRECT_LIBRARY_TYPE) == [], \
        _issues(SRC_DIRECT_LIBRARY_TYPE)


def test_misspelled_member_still_undefined():
    issues = _issues(SRC_MISSPELLED_MEMBER)
    assert ("UNDEFINED_SYMBOL", "conversionFacto") in issues, issues
