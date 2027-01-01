# -*- coding: utf-8 -*-
"""Pin sysmlpy's verdicts against two independent SysML v2 implementations.

The fixtures under ``tests/fixtures/reference_crosscheck`` are the repros and
controls from the #128-#137 sweep: ``iNNN`` reproduces defect #NNN,
``iNNNctl`` is the same model with the defect removed.  ``expectations.json``
records what each backend said about them, so this file answers two questions
that a plain "does it still parse" test cannot:

* did sysmlpy's verdict (clean / dirty / which codes) change? -- a regression
  or an improvement, either way it must be a deliberate edit of the pin;
* does an external implementation still agree with us? -- and if it does not,
  is that a divergence someone already looked at?

The reference backend needs the OMG reference implementation's Jupyter kernel
plus ``jupyter_client`` in some interpreter (``SYSMLPY_REFERENCE_PYTHON``) and
network access to the SysML v2 API service its kernel is configured for, so it
is skipped when absent.  ``scripts/crosscheck.py`` is the same harness from the
command line; ``--record`` rewrites the pins.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
CASES = REPO / "tests" / "fixtures" / "reference_crosscheck"
EXPECTATIONS = CASES / "expectations.json"
sys.path.insert(0, str(REPO / "scripts"))

import crosscheck  # noqa: E402  (scripts/ is not a package)

pytestmark = pytest.mark.crosscheck


@pytest.fixture(scope="module")
def pinned():
    assert (
        EXPECTATIONS.is_file()
    ), f"missing {EXPECTATIONS}; regenerate it with scripts/crosscheck.py --record"
    return json.loads(EXPECTATIONS.read_text())


@pytest.fixture(scope="module")
def case_dirs(pinned):
    dirs = [CASES / name for name in sorted(pinned["cases"])]
    missing = [d.name for d in dirs if not d.is_dir()]
    assert not missing, f"pinned cases with no fixture directory: {missing}"
    return dirs


@pytest.fixture(scope="module")
def reference_rows(case_dirs):
    ok, why = crosscheck.reference_available()
    if not ok:
        pytest.skip(f"reference implementation unavailable: {why}")
    rows, note = crosscheck.reference_verdicts(
        [(d.name, sorted(p.name for p in d.glob("*.sysml")), d) for d in case_dirs]
    )
    if rows is None:
        pytest.skip(f"reference kernel did not run: {note}")
    return rows


def _measured_sysmlpy(case_dirs):
    measured = {}
    for directory in case_dirs:
        for path in sorted(directory.glob("*.sysml")):
            measured[(directory.name, path.name)] = crosscheck.sysmlpy_verdict(
                [path.name], directory
            )
    return measured


def test_sysmlpy_verdicts_match_the_pin(pinned, case_dirs):
    """Every fixture still gets the verdict sysmlpy gave when the pin was recorded."""
    measured = _measured_sysmlpy(case_dirs)
    assert len(measured) == sum(
        len(c["files"]) for c in pinned["cases"].values()
    ), "fixture files on disk do not match the pinned set"
    problems = []
    for case, entry in pinned["cases"].items():
        for filename, expected in entry["files"].items():
            got = measured[(case, filename)]
            codes = sorted({d["message"].split(":")[0] for d in got["diags"]})
            if got["status"] != expected["sysmlpy"]:
                problems.append(
                    f"{case}/{filename}: status {got['status']} != {expected['sysmlpy']}"
                )
            elif codes != expected["sysmlpy_codes"]:
                problems.append(
                    f"{case}/{filename}: codes {codes} != {expected['sysmlpy_codes']}"
                )
    assert not problems, "sysmlpy verdicts drifted from the pin:\n  " + "\n  ".join(
        problems
    )


def test_opensysml_verdicts_match_the_pin(pinned, case_dirs):
    binary = crosscheck.opensysml_binary()
    if binary is None:
        pytest.skip("OpenSysML binary not installed")
    problems = []
    for directory in case_dirs:
        expected = (pinned["cases"][directory.name] or {}).get("opensysml")
        if expected is None:
            continue
        files = sorted(p.name for p in directory.glob("*.sysml"))
        got = crosscheck.opensysml_verdict(files, directory)["status"]
        if got != expected:
            problems.append(f"{directory.name}: {got} != {expected}")
    assert not problems, "OpenSysML verdicts drifted from the pin:\n  " + "\n  ".join(
        problems
    )


def test_reference_verdicts_match_the_pin(pinned, reference_rows):
    """The reference implementation agrees with the pinned verdicts, divergences aside."""
    problems = []
    for case, entry in pinned["cases"].items():
        for filename, expected in entry["files"].items():
            if "reference" not in expected:
                continue
            raw = (reference_rows.get(case) or {}).get(filename)
            got = crosscheck.reference_file_verdict(raw)["status"] if raw else "crash"
            if got != expected["reference"]:
                problems.append(
                    f"{case}/{filename}: reference {got} != {expected['reference']}"
                )
    assert not problems, (
        "the reference implementation's verdict changed; if that is a reference-side "
        "change, re-record the pin:\n  " + "\n  ".join(problems)
    )


def test_divergences_are_explained_and_still_real(pinned, case_dirs):
    """A divergence must carry a reason, and must still be a divergence.

    An entry that says UNEXPLAINED is a newly found disagreement nobody has
    triaged; an entry whose two backends now agree is stale and would otherwise
    silently mask a future regression.
    """
    measured = _measured_sysmlpy(case_dirs)
    documented = {(d["case"], d.get("file")): d for d in pinned["divergences"]}
    unexplained, stale = [], []
    for (case, filename), item in documented.items():
        if item.get("why", "UNEXPLAINED") == "UNEXPLAINED" or not item.get("why"):
            unexplained.append(
                f"{case}/{filename}: sysmlpy={item['sysmlpy']} "
                f"reference={item['reference']} (no reason recorded)"
            )
        expected = pinned["cases"][case]["files"][filename]
        got = measured[(case, filename)]["status"]
        if got == expected.get("reference"):
            stale.append(f"{case}/{filename}: both now report {got}; drop the entry")
    new = []
    for case, entry in pinned["cases"].items():
        for filename, expected in entry["files"].items():
            if (case, filename) in documented or expected.get("reference") is None:
                continue
            got = measured[(case, filename)]["status"]
            if got != expected["reference"]:
                new.append(
                    f"{case}/{filename}: sysmlpy={got} reference={expected['reference']}"
                )
    assert not unexplained, "undocumented divergences:\n  " + "\n  ".join(unexplained)
    assert not stale, "stale divergence entries:\n  " + "\n  ".join(stale)
    assert not new, f"new divergences: {new}"


def test_reference_kernel_is_recorded(pinned):
    """The pins name the implementation they were taken against."""
    versions = pinned["versions"]
    assert versions["reference_release"].startswith("SysML-v2-Release"), versions
    assert versions["reference_api"], "the API service the kernel resolved against"
    assert versions["sysmlpy"] != "unknown"


def test_absent_backends_report_unavailable_rather_than_failing(monkeypatch):
    """CI without Java or the OpenSysML build must skip, not go red."""
    monkeypatch.setattr(crosscheck, "opensysml_binary", lambda: None)
    verdict = crosscheck.opensysml_verdict(["m.sysml"], CASES / "i136")
    assert verdict["status"] == "unavailable", verdict

    monkeypatch.setattr(crosscheck, "reference_python", lambda: None)
    assert crosscheck.reference_available() == (
        False,
        "no interpreter with jupyter_client",
    )
    assert (
        crosscheck.reference_verdicts([("i136", ["m.sysml"], CASES / "i136")])[0]
        is None
    )
