# Issue #240: a bound reference feature must be navigable.
#
# ``ref part x : Cell = b.c`` binds x to an occurrence, so ``x.n`` must
# navigate the occurrence structure through its declared type (``Cell``)
# exactly like the direct chain ``b.c.n`` does.  On 0.108.1 the
# initializer's failed materialization masked the occurrence and ``x.n``
# died with "Cannot chain into value 'x'".

import sysmlpy

SRC = """\
package P {
  part def Cell { attribute n = 7; }
  part b { part c : Cell; }
  ref part x : Cell = b.c;
  assert constraint { b.c.n == 7 }
  assert constraint { x.n == 7 }
}
"""


def test_issue_240_ref_part_chain_navigates():
    model = sysmlpy.loads(SRC)
    report = sysmlpy.check_constraints(model)
    texts = [r.expression_text for r in report.results]
    assert len(report.results) == 2, texts
    for result in report.results:
        assert result.error is None, (result.expression_text, result.error)
        assert result.passed, (result.expression_text, result.value)


def test_issue_240_misspelled_member_still_unknown():
    # Negative control: a misspelled member stays unknown, never True.
    model = sysmlpy.loads(SRC.replace("x.n == 7", "x.m == 7"))
    report = sysmlpy.check_constraints(model)
    target = [r for r in report.results if "x.m" in r.expression_text][0]
    assert not target.passed
    assert target.error is not None
