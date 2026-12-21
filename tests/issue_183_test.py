# Issue #183: dump() moves a single doc to the start of a part definition
# or usage — Usage._load_body_members() kept only the doc text in
# ``self.doc`` and Usage._ensure_body() re-inserted it at index 0 before
# every child.  A doc must stay at its source position among the body's
# members.

import sysmlpy


def test_issue_183_doc_after_member_stays_after():
    source = 'package P { part def A { part p; doc /* About A */ } }'
    dumped = sysmlpy.loads(source).dump()
    assert dumped.index('part p;') < dumped.index('doc /* About A */')


def test_issue_183_doc_between_members_stays_between():
    source = 'package P { part def A { part p; doc /* mid */ part q; } }'
    dumped = sysmlpy.loads(source).dump()
    assert dumped.index('part p;') < dumped.index('doc /* mid */')
    assert dumped.index('doc /* mid */') < dumped.index('part q;')


def test_issue_183_doc_position_stable_over_round_trip():
    source = 'package P { part def A { part p; doc /* mid */ part q; } }'
    first = sysmlpy.loads(source).dump()
    assert sysmlpy.loads(first).dump() == first
