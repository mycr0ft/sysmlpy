"""Issue #220: bare subsetting target made visible by an enclosing import.

``find_defining_type_for_feature`` only searched the enclosing definition and
its supertypes, so a bare subsetting target reachable through the enclosing
namespace's import (``readings`` via ``private import Measures::*`` in the
package holding ``Sensor``) was misreported INCOMPATIBLE_SUBSETTING.  The
resolver now also consults enclosing-namespace imports.  A name not visible
from any scope on the chain is still undefined.
"""
import sysmlpy


SRC_IMPORT_VISIBLE = """package Measures { attribute readings[*]; }
package P { private import Measures::*;
    part def Sensor { attribute reading :> readings; }}"""

SRC_NOT_VISIBLE = """package Measures { attribute readings[*]; }
package P { private import Measures::*;
    part def Sensor { attribute broken :> notThere; }}"""


def _errors(src: str):
    model = sysmlpy.loads(src)
    return [
        (i.code, i.reference)
        for i in sysmlpy.analyze(model, style_checks=False)
        if i.severity == "error"
    ]


def test_import_visible_bare_subsetting_target_clean():
    issues = [
        (code, ref)
        for code, ref in _errors(SRC_IMPORT_VISIBLE)
        if code in ("INCOMPATIBLE_SUBSETTING", "UNDEFINED_SYMBOL")
    ]
    assert issues == [], issues


def test_import_invisible_target_still_flagged():
    issues = _errors(SRC_NOT_VISIBLE)
    assert any(
        code == "UNDEFINED_SYMBOL" and ref == "notThere"
        for code, ref in issues
    ), issues
