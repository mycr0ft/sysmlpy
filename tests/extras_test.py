"""Packaging gates: the declared extras must actually cover what they gate.

Motivation (0.106.19): ``pip install 'sysmlpy[sim]'`` on a clean machine
installed only ``transitions``, and then ``sysmlpy.StateSimulator(...)``
died with ``ImportError: boxes_view requires the 'diagramboxes' package``
-- because ``build_state_machine()`` imports ``sysmlpy.boxes_view``, which
hard-requires ``diagramboxes``.  A documented one-line install must be
sufficient for the documented entry point, so this test reads the extras
table and asserts the ``sim`` extra names every third-party module the
simulator cannot start without.
"""

from __future__ import annotations

import re
from pathlib import Path

PYPROJECT = Path(__file__).resolve().parents[1] / "pyproject.toml"


def _extras() -> dict[str, list[str]]:
    """Parse ``[tool.poetry.extras]`` into ``{extra: [dist, ...]}``."""
    text = PYPROJECT.read_text(encoding="utf-8")
    match = re.search(
        r"^\[tool\.poetry\.extras\]\s*$(.*?)(?=^\[|\Z)",
        text,
        re.MULTILINE | re.DOTALL,
    )
    assert match, "pyproject.toml has no [tool.poetry.extras] table"
    extras: dict[str, list[str]] = {}
    for line in match.group(1).splitlines():
        line = line.split("#", 1)[0].strip()
        if not line or "=" not in line:
            continue
        name, _, value = line.partition("=")
        extras[name.strip()] = re.findall(r'"([^"]+)"', value)
    return extras


def test_sim_extra_covers_the_simulator_imports() -> None:
    """`sysmlpy[sim]` must install transitions *and* diagramboxes."""
    sim = _extras().get("sim")
    assert sim is not None, "pyproject.toml declares no 'sim' extra"
    # transitions: the state-machine engine itself.
    assert "transitions" in sim, f"sim extra lost 'transitions': {sim}"
    # diagramboxes: build_state_machine() reads the machine via boxes_view.
    assert "diagramboxes" in sim, (
        "sim extra must include 'diagramboxes': StateSimulator imports "
        f"sysmlpy.boxes_view, which cannot import without it. sim={sim}"
    )


def test_boxes_extra_covers_boxes_view() -> None:
    """The `boxes` extra must keep naming diagramboxes."""
    boxes = _extras().get("boxes")
    assert boxes is not None, "pyproject.toml declares no 'boxes' extra"
    assert "diagramboxes" in boxes, f"boxes extra lost 'diagramboxes': {boxes}"


def test_optional_import_errors_name_an_installable_dist() -> None:
    """Guarded imports must tell the user a real ``pip install`` command."""
    source = (PYPROJECT.parent / "src" / "sysmlpy" / "boxes_view.py").read_text(
        encoding="utf-8"
    )
    assert "pip install -e ~/boxes" not in source, (
        "the diagramboxes ImportError still points at a local checkout; "
        "diagramboxes is published on PyPI"
    )
    assert "diagramboxes" in source


def test_sim_import_error_points_at_the_extra() -> None:
    """The transitions ImportError must name the `sim` extra."""
    source = (PYPROJECT.parent / "src" / "sysmlpy" / "sim.py").read_text(
        encoding="utf-8"
    )
    assert "sysmlpy[sim]" in source
