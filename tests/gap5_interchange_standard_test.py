#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Standard (KerML-namespaced) interchange profile — gap 5 / Phase 2a.

The sysmlpy interchange document is owned by sysmlpy: it labels elements
with bare metaclass names, uses ``sysml:``-scheme ``@id`` values and inlines
grammar wrappers.  The SysML v2 API-services exchange format instead uses

* ``kerml:``-qualified ``@type`` values resolved against the published KerML
  namespace,
* UUID ``elementId`` values, and
* ownership expressed **by reference** — a container lists membership ids in
  ``ownedMembership`` and each ``kerml:OwningMembership`` names its owned
  element in ``ownedRelatedElement``.

This module covers the standard profile on both sides:

- export in the standard shape (``to_interchange(..., standard=True)`` and the
  ``profile=`` spelling),
- import of standard documents, including sparse API-services payloads whose
  root is not itself a graph element,
- the detect-and-fallback contract: legacy documents keep loading and the
  default emitter output is byte-for-byte what it was before the profile
  existed,
- round-trip stability: standard -> model -> standard reproduces the graph.
"""

import json

import pytest

import sysmlpy
from sysmlpy import loads
from sysmlpy.grammar import classes as grammar_classes
from sysmlpy.interchange import (
    INTERCHANGE_STANDARD_VOCABULARY,
    INTERCHANGE_VOCABULARY,
    LEGACY_PROFILE,
    PROFILE_ENV_VAR,
    STANDARD_PROFILE,
    document_profile,
    from_interchange,
    interchange_to_json_text,
    reconcile_ids,
    to_interchange,
    to_standard_document,
)

KERML_NS = INTERCHANGE_STANDARD_VOCABULARY

CAMERA = """
package P {
    part def Camera {
        attribute mass : Real = 1.0;
    }
    part cam : Camera;
}
"""

RICHER = """
package P {
    part def C {
        part p : D;
        attribute a : Real;
        port q : Port;
        action act;
        item it;
        ref part r : D;
        perform act;
    }
    part def D;
    part c : C;
    action def Act;
    state def Mode {
        entry action enter;
        state Idle;
        state Busy;
        transition first Idle then Busy;
    }
}
"""

#: The payload shape the SysML v2 API services return: a document root that is
#: named but not itself a graph element, memberships by reference, and
#: elements carrying nothing but their kind and declared name.
API_SERVICES_DOC = {
    "@context": {"@vocab": "http://www.omg.org/spec/kerml.xmi#"},
    "@type": "kerml:Root",
    "elementId": "00000000-0000-0000-0000-000000000000",
    "@graph": [
        {
            "elementId": "11111111-1111-1111-1111-111111111111",
            "@type": "kerml:Package",
            "declaredName": "P",
            "ownedMembership": ["22222222-2222-2222-2222-222222222222"],
        },
        {
            "elementId": "22222222-2222-2222-2222-222222222222",
            "@type": "kerml:OwningMembership",
            "ownedRelatedElement": ["33333333-3333-3333-3333-333333333333"],
        },
        {
            "elementId": "33333333-3333-3333-3333-333333333333",
            "@type": "kerml:PartDefinition",
            "declaredName": "Camera",
        },
    ],
}


def _text(model):
    dumped = model.dump()
    return dumped.decode() if isinstance(dumped, bytes) else dumped


def _graph_key(document):
    return json.dumps(document["@graph"], sort_keys=True)


# ---------------------------------------------------------------------------
# exported documents speak the standard vocabulary
# ---------------------------------------------------------------------------


def test_standard_profile_is_detected_and_uses_kerml_context():
    document = to_interchange(loads(CAMERA), standard=True)

    assert document_profile(document) == STANDARD_PROFILE
    assert document["@type"] == "kerml:Root"
    assert document["@context"]["@vocab"].rstrip("/#") == KERML_NS.rstrip("/#")
    assert INTERCHANGE_VOCABULARY not in json.dumps(document["@context"])


def test_standard_elements_use_element_id_and_membership_references():
    document = to_interchange(loads(CAMERA), standard=True)

    for element in document["@graph"]:
        assert "elementId" in element
        assert "@id" not in element
        assert "ownedRelationship" not in element
    root_id = document["elementId"]
    root = [e for e in document["@graph"] if e["elementId"] == root_id][0]
    assert root["@type"] == "kerml:Root"
    assert root["ownedMembership"], "root should list membership ids"
    for member_id in root["ownedMembership"]:
        assert isinstance(member_id, str), "memberships are bare id strings"
        assert any(e["elementId"] == member_id for e in document["@graph"])


def test_standard_types_are_kerml_qualified_grammar_shapes():
    document = to_interchange(loads(RICHER), standard=True)

    shapes = [e["@type"] for e in document["@graph"]]
    assert all(isinstance(s, str) and s.startswith("kerml:") for s in shapes)
    unknown = sorted(
        s[len("kerml:") :]
        for s in shapes
        if s[len("kerml:") :] != "Root"
        and getattr(grammar_classes, s[len("kerml:") :], None) is None
    )
    assert unknown == [], f"types outside the shape vocabulary: {unknown}"
    assert shapes.count("kerml:Root") == 1


def test_element_ids_are_uuids():
    document = to_interchange(loads(CAMERA), standard=True)

    import uuid as _uuid

    for element in document["@graph"]:
        _uuid.UUID(element["elementId"])  # raises if it is not a UUID


def test_standard_export_is_byte_identical_on_repeat():
    model = loads(CAMERA)
    first = interchange_to_json_text(to_interchange(model, standard=True))
    second = interchange_to_json_text(to_interchange(model, standard=True))
    assert first == second


def test_emitter_default_stays_legacy():
    model = loads(CAMERA)
    legacy = to_interchange(model)

    assert document_profile(legacy) == LEGACY_PROFILE
    assert legacy["@context"]["@vocab"] == INTERCHANGE_VOCABULARY
    assert all("elementId" not in e for e in legacy["@graph"])
    assert all(e["@id"].startswith("sysml:") for e in legacy["@graph"])


def test_profile_keyword_selects_the_same_document():
    model = loads(CAMERA)
    via_flag = to_interchange(model, standard=True)

    for alias in ("standard", "kerml", "interop"):
        assert _graph_key(to_interchange(model, profile=alias)) == _graph_key(
            via_flag
        ), alias
    for alias in ("sysmlpy", "legacy", "private"):
        assert (
            document_profile(to_interchange(model, profile=alias)) == LEGACY_PROFILE
        ), alias


def test_unknown_profile_is_rejected():
    with pytest.raises(ValueError):
        to_interchange(loads(CAMERA), profile="yaml")


def test_environment_variable_sets_the_default_profile(monkeypatch):
    model = loads(CAMERA)
    monkeypatch.setenv(PROFILE_ENV_VAR, "standard")
    assert document_profile(to_interchange(model)) == STANDARD_PROFILE

    monkeypatch.setenv(PROFILE_ENV_VAR, "sysmlpy")
    assert document_profile(to_interchange(model)) == LEGACY_PROFILE


def test_explicit_keyword_overrides_the_environment(monkeypatch):
    monkeypatch.setenv(PROFILE_ENV_VAR, "standard")
    assert (
        document_profile(to_interchange(loads(CAMERA), standard=False))
        == LEGACY_PROFILE
    )


# ---------------------------------------------------------------------------
# round-trips
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("source", [CAMERA, RICHER])
def test_standard_round_trip_reproduces_the_model(source):
    model = loads(source)
    document = to_interchange(model, standard=True)

    reimported = from_interchange(document)
    assert _text(reimported) == _text(model)


def test_standard_round_trip_is_stable():
    model = loads(RICHER)
    document = to_interchange(model, standard=True)

    again = to_interchange(from_interchange(document), standard=True)
    assert _graph_key(again) == _graph_key(document)


def test_standard_round_trip_keeps_legacy_export_identical():
    model = loads(RICHER)
    legacy_before = json.dumps(to_interchange(model), sort_keys=True)

    reimported = from_interchange(to_interchange(model, standard=True))
    assert json.dumps(to_interchange(reimported), sort_keys=True) == legacy_before


# ---------------------------------------------------------------------------
# import: standard documents, old documents, sparse payloads
# ---------------------------------------------------------------------------


def test_old_private_vocabulary_document_still_imports():
    model = loads(CAMERA)
    legacy = to_interchange(model)

    assert document_profile(legacy) == LEGACY_PROFILE
    assert _text(from_interchange(legacy)) == _text(model)


def test_old_document_imports_after_json_text_round_trip():
    legacy_text = interchange_to_json_text(to_interchange(loads(CAMERA)))

    assert document_profile(legacy_text) == LEGACY_PROFILE
    assert _text(from_interchange(legacy_text)) == _text(loads(CAMERA))


def test_api_services_payload_imports_with_its_content():
    """Gate (a): the sparse standard payload must not lose Camera."""
    assert document_profile(API_SERVICES_DOC) == STANDARD_PROFILE

    model = from_interchange(API_SERVICES_DOC)
    text = _text(model)
    assert "Camera" in text
    assert "package P" in text


def test_standard_document_accepted_as_json_text():
    text = interchange_to_json_text(to_interchange(loads(CAMERA), standard=True))

    assert document_profile(text) == STANDARD_PROFILE
    assert _text(from_interchange(text)) == _text(loads(CAMERA))


def test_to_standard_document_is_idempotent():
    document = to_interchange(loads(CAMERA), standard=True)

    assert _graph_key(to_standard_document(document)) == _graph_key(document)


def test_reconcile_ids_works_on_standard_documents():
    previous = to_interchange(loads(CAMERA), standard=True)
    document = to_interchange(loads(CAMERA), standard=True)

    reconciled = reconcile_ids(document, previous)
    assert document_profile(reconciled) == STANDARD_PROFILE
    assert _graph_key(reconciled) == _graph_key(previous)
    assert _text(from_interchange(reconciled)) == _text(loads(CAMERA))


def test_standard_import_rejects_malformed_documents():
    with pytest.raises(ValueError):
        from_interchange({"@context": {"@vocab": KERML_NS}, "@type": "kerml:Root"})
