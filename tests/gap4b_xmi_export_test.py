"""Gap 2: XMI export tests (PLAN-gaps Phase 4b).

Hermetic by default: every fixture is a small hand-authored resource written
into ``tmp_path`` in the shape the pilot-generated SysML v2 XMI export uses
(``sysml.library.xmi``), the same shape the Phase 4a import tests use.  The
gate is a round trip: read a resource, write it back out, re-read the export,
and require the structural signatures to be equal.

One optional gate loads the pilot-generated ``Attributes.sysmlx`` /
``Parts.sysmlx`` pair, exports it, re-imports the export and compares
signatures; it is skipped when the pilot tree is absent and never reads
anything outside that directory.
"""

import os

import pytest

from sysmlpy import loads
from sysmlpy import xmi_write
from sysmlpy.xmi_io import (
    ExternalRef,
    XMIElement,
    XMIError,
    load_xmi_files,
    read_xmi,
    read_xmi_files,
)

PILOT_ROOT = "/home/jfox/proj/third_party/SysML-v2-Release"

SYSML = "https://www.omg.org/spec/SysML/20250201"
KERML = "https://www.omg.org/spec/KerML/20250201"

XSI = 'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"'
XMI = 'xmlns:xmi="http://www.omg.org/XMI"'


def resource(
    namespace, package_name, body, root_id, is_standard=True, root_tag="sysml:Namespace"
):
    """Wrap *body* in the envelope every pilot resource uses."""
    standard = ' isStandard="true"' if is_standard else ""
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<{tag} xmi:version="2.0" {xmi} {xsi} '
        'xmlns:sysml="{ns}" xmi:id="{root}" elementId="{root}">\n'
        '  <ownedRelationship xsi:type="sysml:OwningMembership" '
        'xmi:id="{root}-m" elementId="{root}-m">\n'
        '    <ownedRelatedElement xsi:type="sysml:LibraryPackage" '
        'xmi:id="{pkg}" elementId="{pkg}" declaredName="{name}"{standard}>\n'
        "{body}\n"
        "    </ownedRelatedElement>\n"
        "  </ownedRelationship>\n"
        "</{tag}>\n"
    ).format(
        tag=root_tag,
        xmi=XMI,
        xsi=XSI,
        ns=namespace,
        root=root_id,
        pkg=root_id + "-pkg",
        name=package_name,
        standard=standard,
        body=body,
    )


DEMO_BODY = """\
      <ownedRelationship xsi:type="sysml:OwningMembership" xmi:id="d-doc-m" elementId="d-doc-m">
        <ownedRelatedElement xsi:type="sysml:Documentation" xmi:id="d-doc" elementId="d-doc"
          body="A demo package."/>
      </ownedRelationship>
      <ownedRelationship xsi:type="sysml:MembershipImport" xmi:id="d-imp1" elementId="d-imp1"
        visibility="private">
        <importedMembership href="Kernel.kermlx#m-real"/>
      </ownedRelationship>
      <ownedRelationship xsi:type="sysml:NamespaceImport" xmi:id="d-imp2" elementId="d-imp2"
        visibility="public">
        <importedNamespace href="Kernel.kermlx#k-root-pkg"/>
      </ownedRelationship>
      <ownedRelationship xsi:type="sysml:OwningMembership" xmi:id="d-widget-m" elementId="d-widget-m">
        <ownedRelatedElement xsi:type="sysml:PartDefinition" xmi:id="d-widget" elementId="d-widget"
          declaredName="Widget" isAbstract="true">
          <ownedRelationship xsi:type="sysml:FeatureMembership" xmi:id="d-hp-m" elementId="d-hp-m">
            <ownedRelatedElement xsi:type="sysml:AttributeUsage" xmi:id="d-hp" elementId="d-hp"
              declaredName="hp">
              <type href="Kernel.kermlx#m-real"/>
            </ownedRelatedElement>
          </ownedRelationship>
        </ownedRelatedElement>
      </ownedRelationship>
      <ownedRelationship xsi:type="sysml:OwningMembership" xmi:id="d-parts-m" elementId="d-parts-m">
        <ownedRelatedElement xsi:type="sysml:PartUsage" xmi:id="d-parts" elementId="d-parts"
          declaredName="parts">
          <type href="#d-widget"/>
          <multiplicity xsi:type="sysml:MultiplicityRange" xmi:id="d-mult" elementId="d-mult"
            lowerBound="0" upperBound="2"/>
        </ownedRelatedElement>
      </ownedRelationship>
      <ownedRelationship xsi:type="sysml:Membership" xmi:id="d-alias" elementId="d-alias"
        memberName="Horsepower" memberElement="d-hp"/>"""

KERNEL_BODY = """\
      <ownedRelationship xsi:type="sysml:OwningMembership" xmi:id="k-real-m" elementId="k-real-m">
        <ownedRelatedElement xsi:type="sysml:DataType" xmi:id="k-real" elementId="k-real"
          declaredName="Real"/>
      </ownedRelationship>
      <ownedRelationship xsi:type="sysml:Membership" xmi:id="m-real" elementId="m-real"
        memberName="Real" memberElement="k-real"/>"""

DEMO_IDS = {
    "d-root",
    "d-root-m",
    "d-root-pkg",
    "d-doc-m",
    "d-doc",
    "d-imp1",
    "d-imp2",
    "d-widget-m",
    "d-widget",
    "d-hp-m",
    "d-hp",
    "d-parts-m",
    "d-parts",
    "d-mult",
    "d-alias",
}


@pytest.fixture()
def demo(tmp_path):
    demo_path = tmp_path / "Demo.sysmlx"
    kernel_path = tmp_path / "Kernel.kermlx"
    demo_path.write_text(resource(SYSML, "Demo", DEMO_BODY, "d-root"))
    kernel_path.write_text(resource(KERML, "Kernel", KERNEL_BODY, "k-root"))
    return demo_path, kernel_path


def exported(tmp_path, model, directory="out"):
    target = tmp_path / directory
    return xmi_write.write_xmi_files(model, target), target


def reread(paths):
    return read_xmi_files(list(paths))


def import_signature(model):
    """The object-tree signature the Phase 4a tests already use."""
    members = set()
    imports = []
    for package in model.children:
        for child in package.children:
            members.add((package.name, type(child).__name__, child.name))
        for entry in getattr(package, "imports", []) or []:
            imports.append((package.name, type(entry).__name__))
    return sorted(imports), sorted(members)


# ---------------------------------------------------------------------------
# Round trip: XMI in, XMI out, XMI in again
# ---------------------------------------------------------------------------


def test_export_round_trips_structure(demo, tmp_path):
    demo_path, kernel_path = demo
    model = read_xmi_files([demo_path, kernel_path])
    before = xmi_write.xmi_structure(model)
    paths, _ = exported(tmp_path, model)
    after = xmi_write.xmi_structure(read_xmi_files(paths))
    assert before == after
    assert xmi_write.xmi_signature(model) == xmi_write.xmi_signature(
        read_xmi_files(paths)
    )


def test_export_round_trips_object_tree(demo, tmp_path):
    demo_path, kernel_path = demo
    before = import_signature(load_xmi_files([demo_path, kernel_path])[0])
    paths, _ = exported(tmp_path, read_xmi_files([demo_path, kernel_path]))
    after = import_signature(load_xmi_files(paths)[0])
    assert before == after


def test_export_reimports_without_unresolved_references(demo, tmp_path):
    demo_path, kernel_path = demo
    paths, target = exported(tmp_path, read_xmi_files([demo_path, kernel_path]))
    assert sorted(os.path.basename(p) for p in paths) == [
        "Demo.sysmlx",
        "Kernel.kermlx",
    ]
    assert os.path.isfile(target / "Demo.sysmlx")
    assert reread(paths).unresolved == []


def test_export_keeps_reference_targets(demo, tmp_path):
    demo_path, kernel_path = demo
    paths, _ = exported(tmp_path, read_xmi_files([demo_path, kernel_path]))
    again = reread(paths)
    parts = again.by_id["d-parts"]
    assert [element.id for element in parts.refs("type")] == ["d-widget"]
    assert again.by_id["d-hp"].refs("type")[0].id == "m-real"
    assert again.by_id["d-parts"].get("lowerBound") is None
    assert again.by_id["d-mult"].get("upperBound") == "2"


def test_export_preserves_unresolvable_hrefs(demo, tmp_path):
    demo_path, _ = demo
    model = read_xmi(demo_path)
    assert model.unresolved
    paths, _ = exported(tmp_path, model)
    again = read_xmi(paths[0])
    assert again.unresolved
    targets = [target for _document, target in again.unresolved]
    # A single-document re-read cannot follow the sibling hrefs, so each target
    # arrives whole; the fragment is the identity that has to survive.  The
    # demo reaches m-real twice (the import target and the alias it names), so
    # the multiset, not the set, is the invariant.
    assert sorted(target.rsplit("#", 1)[-1] for target in targets) == [
        "k-root-pkg",
        "m-real",
        "m-real",
    ]
    assert sorted(target for _document, target in model.unresolved) == sorted(targets)


# ---------------------------------------------------------------------------
# Identity
# ---------------------------------------------------------------------------


def test_export_ids_come_from_element_id(demo, tmp_path):
    demo_path, kernel_path = demo
    model = read_xmi_files([demo_path, kernel_path])
    paths, _ = exported(tmp_path, model)
    again = reread(paths)
    identified = {element.id for element in again.elements if element.id}
    assert identified == DEMO_IDS | {
        "k-root",
        "k-root-m",
        "k-root-pkg",
        "k-real-m",
        "k-real",
        "m-real",
    }
    # Anything without an identity has to be a reference the resource does not
    # own: the pilot writes those as an href-carrying child and the reader
    # materialises them as identity-less stubs.  An owned element that lost its
    # xmi:id would show up here as a stub with real content, so the stub shape
    # is asserted, not merely tolerated.
    stubs = [element for element in again.elements if not element.id]
    assert stubs
    for stub in stubs:
        assert set(stub.attrs) == {"href"}, stub.attrs
        assert not stub.features, stub.features
    original = [element for element in model.elements if not element.id]
    assert {element.id for element in model.elements if element.id} == identified
    assert len(original) == len(stubs)


def test_export_element_id_attribute_equals_xmi_id(demo, tmp_path):
    demo_path, kernel_path = demo
    paths, _ = exported(tmp_path, read_xmi_files([demo_path, kernel_path]))
    for path in paths:
        text = open(path, encoding="utf-8").read()
        for chunk in text.split("<")[1:]:
            if 'xmi:id="' not in chunk:
                continue
            head = chunk.split(">")[0]
            identity = head.split('xmi:id="', 1)[1].split('"', 1)[0]
            assert 'elementId="%s"' % identity in head


def test_export_ids_ignore_import_order(tmp_path):
    demo_path = tmp_path / "Demo.sysmlx"
    kernel_path = tmp_path / "Kernel.kermlx"
    first = resource(SYSML, "Demo", DEMO_BODY, "d-root")
    reordered = resource(
        SYSML,
        "Demo",
        DEMO_BODY.replace("d-widget-m", "zz-widget-m").replace(
            'xmi:id="d-widget"', 'xmi:id="zz-widget"'
        ),
        "d-root",
    )
    demo_path.write_text(first)
    kernel_path.write_text(resource(KERML, "Kernel", KERNEL_BODY, "k-root"))
    one, _ = exported(tmp_path, read_xmi_files([demo_path, kernel_path]), "one")
    demo_path.write_text(reordered)
    two, _ = exported(tmp_path, read_xmi_files([demo_path, kernel_path]), "two")
    assert one != two
    ids_one = {e.id for e in read_xmi(one[0]).elements}
    ids_two = {e.id for e in read_xmi(two[0]).elements}
    assert "d-parts" in ids_one and "d-parts" in ids_two
    assert "d-hp" in ids_one and "d-hp" in ids_two


def test_export_falls_back_to_element_id_without_xmi_id(tmp_path):
    body = DEMO_BODY.replace('xmi:id="d-hp" ', "")
    path = tmp_path / "Demo.sysmlx"
    path.write_text(resource(SYSML, "Demo", body, "d-root"))
    model = read_xmi(path)
    assert model.by_id["d-hp"].id == "d-hp"
    text = xmi_write.write_xmi(model)
    assert 'xmi:id="d-hp"' in text


# ---------------------------------------------------------------------------
# Wire format
# ---------------------------------------------------------------------------


def test_export_declares_pilot_envelope(demo, tmp_path):
    demo_path, kernel_path = demo
    paths, _ = exported(tmp_path, read_xmi_files([demo_path, kernel_path]))
    sysml_text = open(paths[0], encoding="utf-8").read()
    kerml_text = open(paths[1], encoding="utf-8").read()
    assert sysml_text.startswith('<?xml version="1.0" encoding="UTF-8"?>')
    assert "http://www.omg.org/XMI" in sysml_text
    assert SYSML in sysml_text
    assert 'xsi:type="sysml:PartUsage"' in sysml_text
    assert "<ownedRelationship" in sysml_text
    assert KERML in kerml_text
    assert 'xsi:type="kerml:DataType"' in kerml_text


def test_export_is_deterministic(demo, tmp_path):
    demo_path, kernel_path = demo
    model = read_xmi_files([demo_path, kernel_path])
    one, _ = exported(tmp_path, model, "one")
    two, _ = exported(tmp_path, model, "two")
    for left, right in zip(one, two):
        assert (
            open(left, encoding="utf-8").read() == open(right, encoding="utf-8").read()
        )


def test_export_single_document_requires_choice(demo, tmp_path):
    demo_path, kernel_path = demo
    model = read_xmi_files([demo_path, kernel_path])
    with pytest.raises(XMIError):
        xmi_write.write_xmi(model)
    text = xmi_write.write_xmi(model, document="Kernel.kermlx")
    assert KERML in text
    assert 'declaredName="Kernel"' in text


def test_export_accepts_element_source(demo):
    demo_path, _ = demo
    model = read_xmi(demo_path)
    text = xmi_write.write_xmi(model.by_id["d-widget"])
    assert 'xsi:type="sysml:PartDefinition"' in text
    assert 'declaredName="Widget"' in text


# ---------------------------------------------------------------------------
# Textual model to XMI
# ---------------------------------------------------------------------------


TEXT = """package Demo {
    doc /* Demonstration package. */

    private import ScalarValues::*;

    part def Widget {
        attribute hp : Real;
        part inner : Widget;
    }

    part def Engine;

    part parts : Widget;
}
"""


def test_textual_model_exports_and_reimports(tmp_path):
    model = loads(TEXT)
    before = xmi_write.model_structure(model)
    path = tmp_path / "Demo.sysmlx"
    xmi_write.write_xmi(model, path)
    again = read_xmi(path)
    assert again.elements
    assert again.packages()[0].get("declaredName") == "Demo"
    reimported = load_xmi_files([path])[0]
    assert xmi_write.model_structure(reimported) == before
    assert xmi_write.model_signature(reimported) == xmi_write.model_signature(model)


def test_textual_model_ids_are_stable_not_python_identity(tmp_path):
    one = xmi_write.write_xmi(loads(TEXT))
    two = xmi_write.write_xmi(loads(TEXT))
    assert one == two
    ids = [element.id for element in read_xmi_from_text(one)]
    assert ids
    assert len(ids) == len(set(ids))


def read_xmi_from_text(text):
    import tempfile

    handle = tempfile.NamedTemporaryFile(
        "w", suffix=".sysmlx", delete=False, encoding="utf-8"
    )
    with handle:
        handle.write(text)
    try:
        return read_xmi(handle.name).elements
    finally:
        os.unlink(handle.name)


# ---------------------------------------------------------------------------
# Pilot gate (skipped when the release tree is absent)
# ---------------------------------------------------------------------------


def pilot_pair():
    root = os.path.join(PILOT_ROOT, "sysml.library.xmi", "Systems Library")
    paths = [os.path.join(root, name) for name in ("Attributes.sysmlx", "Parts.sysmlx")]
    if not all(os.path.isfile(path) for path in paths):
        pytest.skip("pilot SysML v2 release tree is not available")
    return paths


def test_pilot_pair_round_trips(tmp_path):
    paths = pilot_pair()
    model = read_xmi_files(paths)
    before = xmi_write.xmi_structure(model)
    written, _ = exported(tmp_path, model)
    again = read_xmi_files(written)
    after = xmi_write.xmi_structure(again)
    assert sorted(os.path.basename(p) for p in written) == [
        "Attributes.sysmlx",
        "Parts.sysmlx",
    ]
    assert len(before) == len(after)
    assert before == after
    assert xmi_write.xmi_signature(model) == xmi_write.xmi_signature(again)


def test_pilot_pair_object_tree_survives_export(tmp_path):
    paths = pilot_pair()
    before = [import_signature(m) for m in load_xmi_files(paths)]
    written, _ = exported(tmp_path, read_xmi_files(paths))
    after = [import_signature(m) for m in load_xmi_files(written)]
    assert before == after
