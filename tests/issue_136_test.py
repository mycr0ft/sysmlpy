"""Issue #136: ``:>> name : Type`` lost either the redefinition or the type.

A reference member carries two independent facts — the feature it redefines
(``:>> peer``) and its declared type (``: Node``).  The loader collapsed them
into one field, so a round trip kept the type and dropped the redefinition
(or vice versa), and ``dump()`` emitted the member without ``:>>``.
"""

import sysmlpy

SRC = """package P {
    item def Node { ref item peer; attribute code; }
    item def LinkedNode :> Node { :>> peer : Node; attribute x = peer.code; }
}"""


def _norm(text: str) -> str:
    return " ".join(text.split())


def test_redefinition_and_typing_are_separate_facts():
    model = sysmlpy.loads(SRC)
    ref = model.find_one("LinkedNode").children[0]
    assert ref.name == "peer"
    assert ref._redefined_by_name == "peer"
    assert ref.typed_by_name == "Node"


def test_dump_keeps_the_redefinition():
    model = sysmlpy.loads(SRC)
    ref = model.find_one("LinkedNode").children[0]
    assert _norm(ref.dump()) == _norm(":>> peer : Node;")


def test_dump_is_stable_across_repeated_calls():
    model = sysmlpy.loads(SRC)
    ref = model.find_one("LinkedNode").children[0]
    assert ref.dump() == ref.dump()


def test_round_trip_reloads_to_the_same_text():
    model = sysmlpy.loads(SRC)
    dumped = model.dump()
    assert sysmlpy.loads(dumped).dump() == dumped


def test_member_access_through_the_redefined_feature_still_resolves():
    codes = [i.code for i in sysmlpy.analyze(sysmlpy.loads(SRC), style_checks=False)]
    assert codes == []


def test_typo_through_the_redefined_feature_is_reported():
    bad = sysmlpy.loads(SRC.replace("peer.code", "peer.typo"))
    codes = [i.code for i in sysmlpy.analyze(bad, style_checks=False)]
    assert codes == ["UNRESOLVED_EXPRESSION_IDENTIFIER"]
