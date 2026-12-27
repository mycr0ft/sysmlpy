"""#288: istype must honour specialization, never return a false negative."""

import sysmlpy as sp

META = """
package P {
    metadata def Tag {
        ref c : KerML::Root::Comment :>> annotatedElement;
        assert constraint parent { c istype KerML::Root::AnnotatingElement }
        assert constraint chain { c.annotatedElement istype KerML::Root::Element }
    }
    part p;
    comment note about p /* Example */
    metadata tag : Tag about note;
}
"""

PLAIN = """
package P {
    part def A;
    part def B :> A;
    part b : B;
    assert constraint sub { b istype A }
}
"""

UNRELATED = """
package P {
    part def A;
    part def B :> A;
    part def Unrelated;
    part b : B;
    assert constraint not_a { b istype Unrelated }
}
"""


def _results(source):
    model = sp.loads(source)
    return {
        r.qualified_name.split("::")[-1]: r
        for r in sp.check_constraints(model).results
    }


def test_istype_accepts_declared_supertype():
    results = _results(PLAIN)
    assert results["sub"].value is True, results["sub"].error


def test_istype_reads_inherited_library_feature():
    results = _results(META)
    assert results["parent"].value is True, results["parent"].error
    assert results["chain"].value is True, results["chain"].error


def test_istype_rejects_unrelated_type():
    """(c) No supertype of ``B`` is ``Unrelated``, so ``istype`` is False."""
    results = _results(UNRELATED)
    assert results["not_a"].value is False, results["not_a"].error
