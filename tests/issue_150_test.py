"""Issue #150: plain attributes inside action definitions are reachable.

The action body dispatcher sent ``AttributeUsage`` under
``NonOccurrenceUsageMember`` to the parameter extractor, which looked one
level too shallow for ``usage.declaration``, so the attribute never entered
the action's children: ``find()`` missed it and the analyzer never saw the
typing reference.
"""
import sysmlpy


SRC_BAD_TYPE = """package P {
    action def Read { attribute sampleX : MissingTypeX; }
}"""

SRC_GOOD_TYPE = """package P {
    action def Read { attribute sampleX : ScalarValues::Real; }
}"""


def _errors(src: str):
    model = sysmlpy.loads(src)
    return [
        (i.code, i.reference)
        for i in sysmlpy.analyze(model, style_checks=False)
        if i.severity == "error"
    ]


def test_find_locates_attribute_in_action_def():
    model = sysmlpy.loads(SRC_BAD_TYPE)
    assert len(model.find("sampleX")) == 1


def test_dump_keeps_attribute():
    model = sysmlpy.loads(SRC_BAD_TYPE)
    assert "attribute sampleX : MissingTypeX;" in model.dump()


def test_missing_type_reported():
    errors = _errors(SRC_BAD_TYPE)
    assert ("UNDEFINED_SYMBOL", "MissingTypeX") in errors, errors


def test_valid_type_clean():
    model = sysmlpy.loads(SRC_GOOD_TYPE)
    assert len(model.find("sampleX")) == 1
    assert _errors(SRC_GOOD_TYPE) == [], _errors(SRC_GOOD_TYPE)
