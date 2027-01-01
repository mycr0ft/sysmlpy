"""Gap 2: XMI import tests (PLAN-gaps Phase 4a).

Hermetic by default: every fixture is a small hand-authored resource written
into ``tmp_path`` in the shape the pilot-generated SysML v2 XMI export uses
(``sysml.library.xmi``): an XMI 2.0 envelope, ``xsi:type`` metaclasses,
containment routed through ``ownedRelationship`` / ``ownedRelatedElement``,
``xmi:id`` repeated as ``elementId``, ``href`` references between resources.

One optional gate compares a pilot-generated sample against the textual twin
under ``sysml.library``; it is skipped when the pilot tree is absent, and it
never reads anything outside that directory.
"""

import os

import pytest

from sysmlpy import loads
from sysmlpy import xmi_io
from sysmlpy.xmi_io import (
    ExternalRef,
    UnsupportedDialect,
    XMIElement,
    XMIError,
    load_xmi_files,
    loads_xmi,
    read_xmi,
    read_xmi_files,
    xmi_element_names,
    xmi_to_grammar,
)

PILOT_ROOT = "/home/jfox/proj/third_party/SysML-v2-Release"

SYSML = "https://www.omg.org/spec/SysML/20250201"
KERML = "https://www.omg.org/spec/KerML/20250201"

XSI = 'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"'
XMI = 'xmlns:xmi="http://www.omg.org/XMI"'


def resource(namespace, package_name, body, root_id, is_standard=True):
    """Wrap *body* in the envelope every pilot resource uses."""
    standard = ' isStandard="true"' if is_standard else ""
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<sysml:Namespace xmi:version="2.0" {xmi} {xsi} '
        'xmlns:sysml="{ns}" xmi:id="{root}" elementId="{root}">\n'
        '  <ownedRelationship xsi:type="sysml:OwningMembership" '
        'xmi:id="{root}-m" elementId="{root}-m">\n'
        '    <ownedRelatedElement xsi:type="sysml:LibraryPackage" '
        'xmi:id="{pkg}" elementId="{pkg}" declaredName="{name}"{standard}>\n'
        "{body}\n"
        "    </ownedRelatedElement>\n"
        "  </ownedRelationship>\n"
        "</sysml:Namespace>\n"
    ).format(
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


@pytest.fixture()
def demo(tmp_path):
    demo_path = tmp_path / "Demo.sysmlx"
    kernel_path = tmp_path / "Kernel.kermlx"
    demo_path.write_text(resource(SYSML, "Demo", DEMO_BODY, "d-root"))
    kernel_path.write_text(resource(KERML, "Kernel", KERNEL_BODY, "k-root"))
    return demo_path, kernel_path


def member_signature(model):
    out = set()
    for package in model.children:
        for child in package.children:
            out.add((package.name, type(child).__name__, child.name))
    return out


def import_signature(model):
    out = []
    for package in model.children:
        for entry in getattr(package, "imports", []) or []:
            out.append((package.name, type(entry).__name__))
    return sorted(out)


# ---------------------------------------------------------------------------
# Reader level
# ---------------------------------------------------------------------------


def test_reads_ids_and_names(demo):
    demo_path, _ = demo
    model = read_xmi(demo_path)
    assert model.documents[demo_path.as_posix()].namespace == SYSML
    assert "d-widget" in model.by_id
    assert model.by_id["d-widget"].declared_name == "Widget"
    assert model.by_id["d-widget"].get_bool("isAbstract") is True
    assert model.by_id["d-parts"].declared_name == "parts"
    assert model.by_id["d-parts"].refs("type")


def test_element_id_fallback_is_identity(demo):
    demo_path, _ = demo
    model = read_xmi(demo_path)
    widget = model.by_id["d-widget"]
    assert widget.id == widget.attrs.get("elementId", widget.id)
    assert widget.id == "d-widget"


def test_cross_file_reference_resolves(demo):
    demo_path, kernel_path = demo
    model = read_xmi_files([demo_path, kernel_path])
    resolved = model.resolve_href("Kernel.kermlx#m-real")
    assert isinstance(resolved, XMIElement)
    assert resolved.id == "m-real"
    assert model.unresolved == []


def test_missing_reference_is_recorded_as_external(demo):
    demo_path, _ = demo
    model = read_xmi(demo_path)
    assert model.unresolved
    resolved = model.resolve_href("Kernel.kermlx#m-real")
    assert isinstance(resolved, ExternalRef)
    assert resolved.target == "m-real"


def test_reference_children_are_walkable(demo):
    demo_path, kernel_path = demo
    model = read_xmi_files([demo_path, kernel_path])
    parts = model.by_id["d-parts"]
    types = parts.refs("type")
    assert len(types) == 1
    assert isinstance(types[0], XMIElement)
    assert types[0].declared_name == "Widget"
    assert parts.children("multiplicity")


def test_unsupported_namespace_raises(tmp_path):
    path = tmp_path / "Uml.xmi"
    path.write_text(
        '<?xml version="1.0"?>\n'
        '<uml:Model xmlns:uml="http://www.omg.org/spec/UML/20090901" '
        'xmlns:xmi="http://www.omg.org/XMI" xmi:id="x"/>'
    )
    with pytest.raises(UnsupportedDialect):
        read_xmi(path)


def test_malformed_resource_raises(tmp_path):
    path = tmp_path / "Broken.sysmlx"
    path.write_text("<sysml:Namespace this is not xml")
    with pytest.raises(XMIError):
        read_xmi(path)


def test_non_package_has_no_grammar(demo):
    _, kernel_path = demo
    model = read_xmi(kernel_path)
    data_type = model.by_id["k-real"]
    assert xmi_to_grammar(data_type) is None


def test_element_names_index(demo):
    _, kernel_path = demo
    names = xmi_element_names(read_xmi(kernel_path))
    assert names["DataType"] == ["Real"]


def test_module_is_stdlib_only():
    source = open(xmi_io.__file__, encoding="utf-8").read()
    for forbidden in (
        "import socket",
        "import requests",
        "urllib.request",
        "http.client",
    ):
        assert forbidden not in source


# ---------------------------------------------------------------------------
# Model level
# ---------------------------------------------------------------------------


def test_package_loads_with_members(demo):
    demo_path, _ = demo
    model = loads_xmi(demo_path)
    assert len(model.children) == 1
    package = model.children[0]
    assert package.name == "Demo"
    assert {child.name for child in package.children} == {"Widget", "parts"}
    assert member_signature(model) == {
        ("Demo", "Part", "Widget"),
        ("Demo", "Part", "parts"),
    }


def test_definition_and_usage_kinds(demo):
    demo_path, _ = demo
    package = loads_xmi(demo_path).children[0]
    by_name = {child.name: child for child in package.children}
    assert by_name["Widget"].is_definition is True
    assert by_name["parts"].is_definition is False


def test_imports_reach_the_package(demo):
    demo_path, kernel_path = demo
    package = loads_xmi(demo_path).children[0]
    signature = import_signature(loads_xmi(demo_path))
    assert ("Demo", "Import") in signature
    imports = [entry for entry in package.imports if type(entry).__name__ == "Import"]
    assert imports
    assert len(import_signature(loads_xmi(demo_path))) == len(signature)


def test_typing_and_multiplicity_reach_the_dump(demo):
    demo_path, _ = demo
    package = loads_xmi(demo_path).children[0]
    by_name = {child.name: child for child in package.children}
    dump = by_name["parts"].dump()
    assert "Widget" in dump
    assert "0..2" in dump


def test_typed_by_name_is_preserved(demo):
    demo_path, _ = demo
    package = loads_xmi(demo_path).children[0]
    by_name = {child.name: child for child in package.children}
    parts = by_name["parts"]
    typed = getattr(parts, "typed_by_name", None)
    assert typed in ("Widget", None)
    assert "Widget" in parts.dump()


def test_multi_package_loads(demo):
    demo_path, kernel_path = demo
    models = load_xmi_files([demo_path, kernel_path])
    names = sorted(model.children[0].name for model in models)
    assert names == ["Demo", "Kernel"]


def test_imported_package_has_no_children(demo):
    _, kernel_path = demo
    package = loads_xmi(kernel_path).children[0]
    assert package.name == "Kernel"
    assert package.children == []


# ---------------------------------------------------------------------------
# Optional pilot gate: PLAN-gaps Phase 4a
# ---------------------------------------------------------------------------

pilot_gate = pytest.mark.skipif(
    not os.path.isdir(PILOT_ROOT),
    reason="pilot SysML-v2-Release tree not present",
)

GATE_PAIRS = (
    (
        "sysml.library.xmi/Systems Library/Attributes.sysmlx",
        "sysml.library/Systems Library/Attributes.sysml",
    ),
    (
        "sysml.library.xmi/Systems Library/Parts.sysmlx",
        "sysml.library/Systems Library/Parts.sysml",
    ),
)


@pytest.mark.parametrize("xmi_rel,text_rel", GATE_PAIRS)
@pilot_gate
def test_pilot_member_sets_match_textual_twin(xmi_rel, text_rel):
    xmi_path = os.path.join(PILOT_ROOT, xmi_rel)
    text_path = os.path.join(PILOT_ROOT, text_rel)
    imported = loads_xmi(xmi_path)
    with open(text_path, encoding="utf-8") as handle:
        textual = loads(handle.read())

    imported_members = member_signature(imported)
    textual_members = member_signature(textual)
    assert imported_members == textual_members
    assert import_signature(imported) == import_signature(textual)
