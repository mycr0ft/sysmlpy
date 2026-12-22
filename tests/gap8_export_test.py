"""Tests for ``%sysml_export`` (PLAN-gaps phase 2b, gap 8).

The command lives in :mod:`sysmlpy.session_commands`, which imports no IPython,
so it is exercised head-on here.  Every fixture is hand-authored inline and
every write lands under ``tmp_path`` (or a ``monkeypatch.chdir`` scratch dir);
no test touches the network or the real working tree.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import sysmlpy
from sysmlpy.interchange import (
    INTERCHANGE_STANDARD_VOCABULARY,
    LEGACY_PROFILE,
    STANDARD_PROFILE,
    document_profile,
    from_interchange,
    standard_to_legacy_document,
)
from sysmlpy.repo_commands import CommandError
from sysmlpy.session_commands import DEFAULT_EXPORT_PATH, SessionCommands

MODEL_SRC = """
package Demo {
    attribute mass = 5;
    attribute speed = 4;

    part def Engine {
        attribute cylinders = 6;
    }

    part def Vehicle {
        part engine : Engine;
    }
}
"""


@pytest.fixture()
def model():
    return sysmlpy.loads(MODEL_SRC)


@pytest.fixture()
def output():
    return []


@pytest.fixture()
def commands(model, output):
    return SessionCommands(lambda: model, out=output.append)


# ---------------------------------------------------------------------------
# the document written
# ---------------------------------------------------------------------------


def test_export_writes_a_standard_profile_document(commands, tmp_path):
    target = tmp_path / "export.json"
    assert commands.export(str(target)) == str(target)

    document = json.loads(target.read_text(encoding="utf-8"))
    assert document_profile(document) == STANDARD_PROFILE
    assert document["@context"]["@vocab"] == INTERCHANGE_STANDARD_VOCABULARY
    assert document["@type"] == "kerml:Root"
    assert document["@graph"]


def test_export_qualifies_every_type_with_the_kerml_prefix(commands, tmp_path):
    target = tmp_path / "export.json"
    commands.export(str(target))
    text = target.read_text(encoding="utf-8")

    assert "kerml:Package" in text
    assert "kerml:PartDefinition" in text
    assert '"declaredName": "Engine"' in text
    for node in json.loads(text)["@graph"]:
        assert node["@type"].startswith("kerml:")


def test_export_uses_element_ids_not_bare_graph_ids(commands, tmp_path):
    target = tmp_path / "export.json"
    commands.export(str(target))
    graph = json.loads(target.read_text(encoding="utf-8"))["@graph"]

    assert graph
    for node in graph:
        assert "elementId" in node
        assert "@id" not in node


# ---------------------------------------------------------------------------
# round trip: the export loses nothing
# ---------------------------------------------------------------------------


def test_export_round_trips_through_from_standard_profile_and_from_interchange(
    commands, model, tmp_path
):
    target = tmp_path / "export.json"
    commands.export(str(target))

    document = json.loads(target.read_text(encoding="utf-8"))
    assert document_profile(document) == STANDARD_PROFILE

    restored = from_interchange(document)
    assert restored.dump() == model.dump()
    assert [child.name for child in restored.children] == [
        child.name for child in model.children
    ]


def test_export_round_trips_from_the_written_text(commands, model, tmp_path):
    target = tmp_path / "export.json"
    commands.export(str(target))

    restored = from_interchange(target.read_text(encoding="utf-8"))
    assert restored.dump() == model.dump()


def test_export_normalizes_through_the_legacy_profile(commands, model, tmp_path):
    target = tmp_path / "export.json"
    commands.export(str(target))

    legacy = standard_to_legacy_document(
        json.loads(target.read_text(encoding="utf-8"))
    )
    assert document_profile(legacy) == LEGACY_PROFILE
    assert from_interchange(legacy).dump() == model.dump()


def test_export_keeps_nested_and_typed_members(commands, model, tmp_path):
    target = tmp_path / "export.json"
    commands.export(str(target))
    restored = from_interchange(target.read_text(encoding="utf-8"))

    demo = restored.children[0]
    kinds = {child.name: type(child).__name__ for child in demo.children}
    assert kinds["Engine"] == kinds["Vehicle"] == "Part"
    vehicle = [c for c in demo.children if c.name == "Vehicle"][0]
    assert vehicle.children[0].name == "engine"
    assert vehicle.children[0].typed_by_name == "Engine"


# ---------------------------------------------------------------------------
# paths: explicit and default
# ---------------------------------------------------------------------------


def test_export_honours_an_explicit_positional_path(commands, tmp_path):
    target = tmp_path / "explicit.json"
    commands.export(str(target))
    assert target.is_file()


def test_export_honours_the_path_option(commands, tmp_path):
    target = tmp_path / "option.json"
    commands.export(f"--path={target}")
    assert target.is_file()


def test_export_honours_the_short_path_option(commands, tmp_path):
    target = tmp_path / "short.json"
    commands.export(f"-o {target}")
    assert target.is_file()


def test_export_defaults_to_model_json(commands, model, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert commands.export("") == DEFAULT_EXPORT_PATH
    written = tmp_path / DEFAULT_EXPORT_PATH
    assert DEFAULT_EXPORT_PATH == "model.json"
    assert written.is_file()
    assert from_interchange(written.read_text(encoding="utf-8")).dump() == (
        model.dump()
    )


def test_export_reports_the_target(commands, output, tmp_path):
    target = tmp_path / "loud.json"
    commands.export(str(target))
    assert output == [f"wrote standard interchange JSON to {target}"]


# ---------------------------------------------------------------------------
# option and state errors
# ---------------------------------------------------------------------------


def test_export_rejects_a_path_option_and_a_positional_path(commands, tmp_path):
    with pytest.raises(CommandError) as caught:
        commands.export(f"--path={tmp_path / 'a.json'} {tmp_path / 'b.json'}")
    assert "not both" in str(caught.value)


def test_export_rejects_two_positional_paths(commands, tmp_path):
    with pytest.raises(CommandError) as caught:
        commands.export(f"{tmp_path / 'a.json'} {tmp_path / 'b.json'}")
    assert "at most one target path" in str(caught.value)


def test_export_rejects_unknown_options(commands):
    with pytest.raises(CommandError) as caught:
        commands.export("--compress")
    assert "unknown option" in str(caught.value)


def test_export_reports_an_unwritable_target(commands, tmp_path):
    with pytest.raises(CommandError) as caught:
        commands.export(str(tmp_path / "missing" / "model.json"))
    assert "could not write" in str(caught.value)


def test_export_without_a_session_model(tmp_path):
    commands = SessionCommands(lambda: None, out=lambda _line: None)
    with pytest.raises(CommandError) as caught:
        commands.export(str(tmp_path / "model.json"))
    assert "no session model" in str(caught.value)
    assert not (tmp_path / "model.json").exists()


# ---------------------------------------------------------------------------
# dispatch and module hygiene
# ---------------------------------------------------------------------------


def test_run_dispatches_export(commands, tmp_path):
    target = tmp_path / "dispatch.json"
    assert commands.run("export", str(target)) == str(target)


def test_run_rejects_unknown_session_commands(commands):
    with pytest.raises(CommandError) as caught:
        commands.run("evaluate")
    assert "unknown session command" in str(caught.value)


def test_command_layer_imports_no_ipython():
    source = Path(sysmlpy.session_commands.__file__).read_text(encoding="utf-8")
    assert "import IPython" not in source
    assert "from IPython" not in source
    assert "ipython_magic" not in source


def test_magics_expose_the_export_command():
    pytest.importorskip("IPython")
    from sysmlpy.ipython_magic import SysMLMagics

    for attribute in ("sysml_export", "_run_session_command", "_session"):
        assert hasattr(SysMLMagics, attribute)
