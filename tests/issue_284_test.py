"""#284: `this` as a calculation argument denotes the owning occurrence."""

import sysmlpy as sp

SOURCE = """
package P {
    occurrence def Event { attribute n : ScalarValues::Integer = 7; }
    calc def readN { in e : Event; return y : ScalarValues::Integer = e.n; }
    occurrence x : Event {
        assert constraint contextual { readN(this) == 7 }
    }
    assert constraint named { readN(x) == 7 }
}
"""

# A navigation chain rooted at `this` passed as an argument, a nested
# occurrence reached through `this`, and `this` compared by identity.
CHAIN_SOURCE = """
package P {
    occurrence def Leaf { attribute n : ScalarValues::Integer = 3; }
    occurrence def Event { attribute n : ScalarValues::Integer = 7; }
    calc def twice {
        in v : ScalarValues::Integer;
        return y : ScalarValues::Integer = v * 2;
    }
    calc def readLeaf {
        in q : Leaf;
        return y : ScalarValues::Integer = q.n;
    }
    occurrence x : Event {
        part sub : Leaf [1];
        assert constraint chainArg { twice(this.n) == 14 }
        assert constraint nested { readLeaf(this.sub) == 3 }
        assert constraint identity { this == x }
    }
}
"""

# No occurrence owns these constraints, so `this` has no referent.
UNBOUND_SOURCE = """
package Q {
    occurrence def Event { attribute n : ScalarValues::Integer = 7; }
    calc def readN { in e : Event; return y : ScalarValues::Integer = e.n; }
    assert constraint toplevel { readN(this) == 7 }
    occurrence x : Event {
        assert constraint contextual { readN(this) == 7 }
    }
}
"""


def _results(source):
    model = sp.loads(source)
    return {
        r.qualified_name.split("::")[-1]: r
        for r in sp.check_constraints(model).results
    }


def test_this_is_accepted_as_occurrence_argument():
    results = _results(SOURCE)
    assert results["contextual"].value is True, results["contextual"].error
    assert results["named"].value is True, results["named"].error


def test_this_in_navigation_chain_evaluates():
    results = _results(CHAIN_SOURCE)
    for name in ("chainArg", "nested", "identity"):
        assert results[name].value is True, (
            name, results[name].error)
        assert results[name].error is None, results[name].error


def test_this_outside_occurrence_context_is_diagnosed():
    results = _results(UNBOUND_SOURCE)
    unbound = results["toplevel"]
    # A clean diagnostic, never a wrong value and never the model root.
    assert unbound.value is None
    assert unbound.error
    assert "this" in unbound.error
    # The same source still evaluates where an occurrence owns it.
    assert results["contextual"].value is True, results["contextual"].error
