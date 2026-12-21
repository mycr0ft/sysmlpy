"""Regression test for issue #155: analyze() rejected a locally declared
allocation end type unless its name was qualified. ``end y : Local;``
inside ``allocation def A`` failed with ALLOCATION_END_TYPE_UNRESOLVED
while ``A::Local`` and ``P::A::Local`` succeeded. The end type is resolved
from the declaring allocation definition's namespace (KerML 1.0 8.2.3.5.4
local-namespace-first rule), retaining enclosing-namespace lookup.
"""

import pytest

import sysmlpy as sp

_BODY = """
package P {{
    item def T;
    allocation def A {{
        item def Local;
        end x : T;
        end y : {name};
    }}
}}
"""


@pytest.mark.parametrize("name", ["Local", "A::Local", "P::A::Local"])
def test_issue_155_local_end_type_resolves(name):
    issues = sp.analyze(sp.loads(_BODY.format(name=name)), style_checks=False)
    assert issues == []
