"""Regression tests for issue #197.

Two unnamed ``:> annotatedElement : Type`` subsettings in one metadata def
derive the same name; the same-name-sibling occurrence index was computed for
the registry branch but omitted from the unnamed-fallback ID input, so both
references hashed to identical stable IDs (one dict entry was lost to the
collision).
"""

import sysmlpy as sp

SRC = """
package P {
    metadata def M {
        :> annotatedElement : SysML::Systems::OccurrenceDefinition;
        :> annotatedElement : SysML::Systems::OccurrenceUsage;
    }
}
"""


def _refs(model):
    refs = model.find("annotatedElement")
    assert len(refs) == 2
    return refs


def test_refs_are_distinct_objects_with_distinct_types():
    m = sp.loads(SRC)
    r1, r2 = _refs(m)
    assert r1.typed_by_name == "SysML::Systems::OccurrenceDefinition"
    assert r2.typed_by_name == "SysML::Systems::OccurrenceUsage"
    assert r1 is not r2


def test_refs_have_distinct_stable_ids():
    m = sp.loads(SRC)
    r1, r2 = _refs(m)
    ids = sp.stable_ids(m)
    assert r1 in ids and r2 in ids
    assert ids[r1] != ids[r2]
    assert r1.stable_id != r2.stable_id
    assert ids[r1] == r1.stable_id
    assert ids[r2] == r2.stable_id


def test_ref_stable_ids_stable_across_reparse():
    r1a, r2a = _refs(sp.loads(SRC))
    r1b, r2b = _refs(sp.loads(SRC))
    assert r1a.stable_id == r1b.stable_id
    assert r2a.stable_id == r2b.stable_id
