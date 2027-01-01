#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Cross-check sysmlpy against independent SysML v2 implementations.

Three backends, each reduced to the same verdict shape
``{"status": "clean" | "error" | "warning" | "timeout" | "crash" | "unavailable",
   "diags": [{"level": "error" | "warning", "message": "..."}, ...]}``:

``sysmlpy``    in-process ``load_files`` + ``analyze``; an error-severity
               issue makes the file dirty, warnings are reported but not
               counted against it (same convention as
               ``tests/portability_test.py``).
``opensysml``  ``$OPENSYSML_BIN -validate <files>``; the verdict is read from
               the printed text ("no errors"), because exit codes are not
               stable across versions.
``reference``  the OMG reference implementation, driven head-less through its
               Jupyter kernel (``KernelManager``), one kernel per case
               directory so multi-file cases resolve against each other the
               way the multi-file semantics under test requires.  Java kernel,
               so it needs ``jupyter_client`` in *some* interpreter: this
               module re-executes itself under ``$SYSMLPY_REFERENCE_PYTHON``
               (or the first interpreter on the probe list that can import
               ``jupyter_client``) for that backend.

Cases are directories of ``*.sysml`` files under
``tests/fixtures/reference_crosscheck`` by default: ``iNNN`` is a defect repro
for issue #NNN and ``iNNNctl`` is its control (same model, defect removed), so
a repro that reports nothing and a control that reports something are both
visible as disagreements.

    scripts/crosscheck.py                        # every case, all backends
    scripts/crosscheck.py i136 i136b --json /tmp/x.json
    scripts/crosscheck.py --corpus --limit 40    # SysML-v2-Release self-contained files

Exit status is 0 when every backend that ran agrees with sysmlpy on which
files are dirty, 1 when they disagree, and 2 when no backend was available.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "src"))

CASES = REPO / "tests" / "fixtures" / "reference_crosscheck"
RELEASE = Path(
    os.environ.get(
        "SYSMLPY_RELEASE_TREE", Path.home() / "proj/third_party/SysML-v2-Release"
    )
)
OS_REFERENCE = (
    Path.home() / "proj" / "third_party" / "OpenSysML-reference" / "bin" / "sysml"
)
OS_WORKTREE = Path.home() / "proj" / "third_party" / "OpenSysML" / "bin" / "sysml"
# Durable default: ~/proj/sysml_ref_implementation_check provisions both the
# interpreter and the `sysml` kernelspec (see that project's README); the old
# scratch location survives only as a fallback.
CHECKER_ROOT = Path.home() / "proj" / "sysml_ref_implementation_check"
JUPYTER_PATH_HINT = Path(
    os.environ.get("SYSMLPY_REFERENCE_KERNELS", CHECKER_ROOT / "env/share/jupyter")
)
REFERENCE_PYTHON_PROBE = (
    (
        CHECKER_ROOT / "env/bin/python",
        Path.home() / ".hermes/cache/scratch/sysmlenv/bin/python",
    )
    if os.environ.get("SYSMLPY_REFERENCE_PYTHON_PROBE", "1") != "0"
    else ()
)
# The reference kernel resolves through the SysML v2 API service it is
# configured for; recorded here so a result that silently depended on the
# network can be recognized later.
REFERENCE_API = os.environ.get(
    "ISYSML_API_BASE_PATH", "http://sysml2.intercax.com:9000"
)

_CLEAN = {"status": "clean", "diags": []}


def _diag(level, message):
    return {"level": level, "message": " ".join(str(message).split())[:400]}


# --------------------------------------------------------------------------
# sysmlpy
# --------------------------------------------------------------------------


def sysmlpy_verdict(files, cwd: Path | None = None):
    from sysmlpy.project import load_files
    import sysmlpy

    paths = [str((cwd / f) if cwd else f) for f in files]
    t0 = time.time()
    try:
        model = load_files(paths)
        issues = sysmlpy.analyze(model, style_checks=False)
    except Exception as exc:  # noqa: BLE001 - surfaced, not swallowed
        return {
            "status": "crash",
            "diags": [_diag("error", f"{type(exc).__name__}: {exc}")],
            "secs": round(time.time() - t0, 2),
        }
    diags = [
        _diag(i.severity, f"{i.code}: {getattr(i, 'message', '')}".strip())
        for i in issues
    ]
    if any(d["level"] == "error" for d in diags):
        status = "error"
    elif diags:
        status = "warning"
    else:
        status = "clean"
    return {"status": status, "diags": diags, "secs": round(time.time() - t0, 2)}


# --------------------------------------------------------------------------
# OpenSysML
# --------------------------------------------------------------------------


def opensysml_binary():
    for candidate in (
        Path(os.environ["OPENSYSML_BIN"]) if os.environ.get("OPENSYSML_BIN") else None,
        OS_REFERENCE,
        OS_WORKTREE,
    ):
        if candidate and Path(candidate).is_file():
            return Path(candidate)
    return None


_OS_DIAG_RE = re.compile(
    r"^(?P<file>\S+?):(?P<line>\d+):(?P<col>\d+):\s+"
    r"(?P<level>error|warning)\[(?P<code>[^\]]+)\]:\s*(?P<message>.*)$"
)


def opensysml_verdict(files, cwd: Path | None = None):
    binary = opensysml_binary()
    if binary is None:
        return {"status": "unavailable", "diags": []}
    t0 = time.time()
    try:
        run = subprocess.run(
            [str(binary), "-validate", *files],
            capture_output=True,
            text=True,
            timeout=180,
            cwd=str(cwd) if cwd else None,
        )
    except subprocess.TimeoutExpired:
        return {"status": "timeout", "diags": [], "secs": 180}
    out = (run.stdout or "") + (run.stderr or "")
    diags = []
    for line in out.splitlines():
        stripped = line.strip()
        match = _OS_DIAG_RE.match(stripped)
        if match:
            diags.append(
                _diag(
                    match.group("level"),
                    f"{match.group('file')}:{match.group('line')}: "
                    f"{match.group('code')}: {match.group('message')}",
                )
            )
            continue
        if stripped.startswith(("ERROR", "WARNING")):
            level = "error" if stripped.startswith("ERROR") else "warning"
            diags.append(_diag(level, stripped))
    # "no errors" is OpenSysML's clean marker; "did not analyse cleanly" means it
    # refused to check, which is still a defect report even if no diag lines
    # could be parsed.
    if "no errors" in out:
        status = "clean"
    elif any(d["level"] == "error" for d in diags):
        status = "error"
    elif diags or "did not analyse cleanly" in out:
        status = "warning" if diags else "error"
        if not diags:
            diags.append(_diag("error", "did not analyse cleanly"))
    else:
        status = "error"
        diags.append(_diag("error", "no verdict printed"))
    version = (
        subprocess.run([str(binary), "-version"], capture_output=True, text=True)
        .stdout.strip()
        .splitlines()
    )
    return {
        "status": status,
        "diags": diags,
        "secs": round(time.time() - t0, 2),
        "version": version[0][:80] if version else "unknown",
    }


# --------------------------------------------------------------------------
# Reference implementation (Jupyter kernel)
# --------------------------------------------------------------------------

_DIAG_RE = re.compile(
    r"^(ERROR|WARNING):(.*?)(?:\s*\(([^()]*?) line : (\d+) column : (\d+)\))?\s*$"
)
_PACKAGE_RE = re.compile(r"\b(?:Package|Part|Requirement|Library Package)\s+\w+")
_REFERENCE_SNIPPET = r"""
import json, os, sys, time
from jupyter_client.manager import KernelManager

payload = json.load(open(sys.argv[1]))
os.environ.setdefault("JUPYTER_RUNTIME_DIR", payload["runtime_dir"])
results = {}
for case, files, cwd in payload["cases"]:
    km = KernelManager(kernel_name=payload["kernel"])
    km.start_kernel(env={**os.environ})
    kc = km.client(); kc.start_channels()
    rows = {}
    try:
        kc.wait_for_ready(timeout=payload["timeout"])
        for name in files:
            source = open(os.path.join(cwd, name), encoding="utf-8").read()
            msg_id = kc.execute(source, store_history=False)
            out, res = [], ""
            deadline = time.time() + payload["timeout"]
            while time.time() < deadline:
                try:
                    msg = kc.get_iopub_msg(timeout=1.0)
                except Exception:
                    continue
                if msg["parent_header"].get("msg_id") != msg_id:
                    continue
                kind, content = msg["msg_type"], msg["content"]
                if kind == "status" and content.get("execution_state") == "idle":
                    break
                if kind == "stream":
                    out.append(content.get("text", ""))
                elif kind in ("display_data", "execute_result"):
                    for key, value in content.get("data", {}).items():
                        if "plain" in key:
                            res += str(value)
                elif kind == "error":
                    out.append("%s: %s" % (content.get("ename"), content.get("evalue")))
            rows[name] = {"stdout": "".join(out), "result": res}
    finally:
        try:
            kc.stop_channels()
        except Exception:
            pass
        try:
            km.shutdown_kernel(now=True)
        except Exception:
            pass
    results[case] = rows
json.dump(results, open(sys.argv[2], "w"))
"""


def reference_python():
    """Interpreter that can import jupyter_client, or None."""
    explicit = os.environ.get("SYSMLPY_REFERENCE_PYTHON")
    candidates = [Path(explicit)] if explicit else []
    candidates.append(Path(sys.executable))
    candidates.extend(REFERENCE_PYTHON_PROBE)
    for python in candidates:
        if not python or not Path(python).exists():
            continue
        probe = subprocess.run(
            [str(python), "-c", "import jupyter_client"], capture_output=True
        )
        if probe.returncode == 0:
            return Path(python)
    return None


def reference_available():
    if reference_python() is None:
        return False, "no interpreter with jupyter_client"
    kernel_dirs = [
        Path(p) for p in os.environ.get("JUPYTER_PATH", "").split(os.pathsep) if p
    ]
    kernel_dirs.append(JUPYTER_PATH_HINT)
    for root in kernel_dirs:
        if (root / "kernels" / "sysml" / "kernel.json").is_file():
            return True, str(root)
    return False, "no 'sysml' Jupyter kernel on JUPYTER_PATH"


def reference_verdicts(cases, timeout=180):
    """{case: {file: {"stdout": ..., "result": ...}}} or None when unavailable."""
    ok, why = reference_available()
    if not ok:
        return None, why
    python = reference_python()
    runtime_dir = Path(
        os.environ.get("JUPYTER_RUNTIME_DIR")
        or Path.home() / ".cache" / "sysmlpy-crosscheck-runtime"
    )
    runtime_dir.mkdir(parents=True, exist_ok=True)
    work = Path(os.environ.get("TMPDIR") or "/tmp") / "sysmlpy-crosscheck"
    work.mkdir(parents=True, exist_ok=True)
    driver, payload, answer = (
        work / "driver.py",
        work / "payload.json",
        work / "answer.json",
    )
    driver.write_text(_REFERENCE_SNIPPET)
    payload.write_text(
        json.dumps(
            {
                "cases": [[case, files, str(cwd)] for case, files, cwd in cases],
                "kernel": os.environ.get("SYSMLPY_REFERENCE_KERNEL", "sysml"),
                "runtime_dir": str(runtime_dir),
                "timeout": timeout,
            }
        )
    )
    env = dict(os.environ)
    kernel_dirs = [p for p in os.environ.get("JUPYTER_PATH", "").split(os.pathsep) if p]
    kernel_dirs.append(str(JUPYTER_PATH_HINT))
    env["JUPYTER_PATH"] = os.pathsep.join(kernel_dirs)
    env.setdefault("JUPYTER_RUNTIME_DIR", str(runtime_dir))
    run = subprocess.run(
        [str(python), str(driver), str(payload), str(answer)],
        capture_output=True,
        text=True,
        timeout=timeout * (len(cases) + 1) + 120,
        env=env,
    )
    if not answer.is_file():
        return None, f"reference driver failed: {run.stderr[-400:]}"
    return json.loads(answer.read_text()), "ok"


def reference_file_verdict(raw):
    """Normalize one kernel cell into the verdict shape."""
    stdout = raw.get("stdout") or ""
    result = raw.get("result") or ""
    diags = []
    for line in stdout.splitlines():
        match = _DIAG_RE.match(line.strip())
        if match:
            level = "error" if match.group(1) == "ERROR" else "warning"
            diags.append(_diag(level, match.group(2)))
    if not diags and stdout.strip() and not _PACKAGE_RE.search(result):
        diags.append(_diag("error", stdout.strip()))
    if diags:
        status = "error" if any(d["level"] == "error" for d in diags) else "warning"
    elif _PACKAGE_RE.search(result) or result.strip():
        status = "clean"
    else:
        status = "error" if stdout.strip() else "clean"
    return {"status": status, "diags": diags}


# --------------------------------------------------------------------------
# Driver
# --------------------------------------------------------------------------


def discover_cases(names):
    if names:
        found = []
        for name in names:
            path = Path(name)
            if not path.is_absolute() and (CASES / name).is_dir():
                path = CASES / name
            found.append(path)
        return found
    return sorted(d for d in CASES.iterdir() if d.is_dir())


def corpus_files(limit=None):
    roots = [
        p
        for p in (
            RELEASE / "sysml" / "src" / "training",
            RELEASE / "sysml" / "src" / "examples",
        )
        if p.is_dir()
    ]
    files = []
    for root in roots:
        for path in sorted(root.rglob("*.sysml")):
            try:
                text = path.read_text(encoding="utf-8")
            except OSError:
                continue
            if re.search(r"^\s*(private\s+|public\s+)?import\b", text, re.M):
                continue
            files.append(path)
    return files[:limit] if limit else files


def run(case_dirs, backends, json_out=None, timeout=180, quiet=False):
    cases = []
    for directory in case_dirs:
        files = sorted(p.name for p in directory.glob("*.sysml"))
        if files:
            cases.append((directory.name, files, directory))

    report = {
        "generated": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "reference_api": REFERENCE_API,
        "cases": {},
    }

    reference_raw, reference_note = (None, "not requested")
    if "reference" in backends:
        reference_raw, reference_note = reference_verdicts(cases, timeout=timeout)
        report["reference_note"] = reference_note
    if "opensysml" in backends:
        binary = opensysml_binary()
        report["opensysml_binary"] = str(binary) if binary else None

    disagreements = 0
    for name, files, directory in cases:
        entry = {"files": {}, "opensysml": None}
        for filename in files:
            entry["files"][filename] = {
                "sysmlpy": sysmlpy_verdict([filename], directory)
            }
        if "opensysml" in backends:
            verdict = opensysml_verdict(files, directory)
            entry["opensysml"] = verdict
            if verdict.get("version"):
                report["opensysml_version"] = verdict["version"]
        if reference_raw is not None:
            rows = reference_raw.get(name) or {}
            for filename in files:
                raw = rows.get(filename)
                entry["files"][filename]["reference"] = (
                    reference_file_verdict(raw)
                    if raw
                    else {
                        "status": "crash",
                        "diags": [_diag("error", "no kernel output")],
                    }
                )
        report["cases"][name] = entry

        if not quiet:
            print(f"== {name}")
            for filename in files:
                row = entry["files"][filename]
                cells = [f"sysmlpy={row['sysmlpy']['status']}"]
                if "reference" in row:
                    cells.append(f"reference={row['reference']['status']}")
                    if row["sysmlpy"]["status"] != row["reference"]["status"]:
                        disagreements += 1
                        cells.append("DISAGREE")
                first = (row["sysmlpy"]["diags"] or [{"message": ""}])[0]["message"][
                    :80
                ]
                print(f"   {filename:<14} {'  '.join(cells):<46} {first}")
            if entry["opensysml"] is not None:
                print(f"   {'(open sysml)':<14} {entry['opensysml']['status']}")

    report["disagreements"] = disagreements
    if json_out:
        Path(json_out).write_text(json.dumps(report, indent=1))
        if not quiet:
            print(f"-> {json_out}")
    if not quiet:
        ran = ", ".join(
            sorted(b for b in backends if b != "reference" or reference_raw is not None)
        )
        print(
            f"backends: {ran or 'none'}"
            + (f" | reference: {reference_note}" if "reference" in backends else "")
            + f" | disagreements: {disagreements}"
        )
    return report


def record(report, target):
    """Write the pinned expectations file, carrying over existing reasons."""
    target = Path(target)
    previous = json.loads(target.read_text()) if target.is_file() else {}
    reasons = {
        (d["case"], d.get("file")): d.get("why", "UNEXPLAINED")
        for d in previous.get("divergences", [])
    }
    doc = {
        "_note": (
            "Measured verdicts for the cross-check fixtures. Regenerate with "
            "`scripts/crosscheck.py --record` after confirming any change is a real "
            "improvement, then explain every divergence in `divergences`; the test "
            "fails while a divergence still says UNEXPLAINED."
        ),
        "versions": {
            "sysmlpy": _sysmlpy_version(),
            "reference_release": _release_version(),
            "reference_api": REFERENCE_API,
            "opensysml": report.get("opensysml_version"),
        },
        "generated": report.get("generated"),
        "cases": {},
        "divergences": [],
    }
    for case, entry in report["cases"].items():
        pinned = {
            "opensysml": (entry.get("opensysml") or {}).get("status"),
            "files": {},
        }
        for filename, row in entry["files"].items():
            pinned["files"][filename] = {
                "sysmlpy": row["sysmlpy"]["status"],
                "sysmlpy_codes": sorted(
                    d["message"].split(":")[0] for d in row["sysmlpy"]["diags"]
                ),
            }
            if "reference" in row:
                pinned["files"][filename]["reference"] = row["reference"]["status"]
                if row["sysmlpy"]["status"] != row["reference"]["status"]:
                    doc["divergences"].append(
                        {
                            "case": case,
                            "file": filename,
                            "sysmlpy": row["sysmlpy"]["status"],
                            "reference": row["reference"]["status"],
                            "opensysml": pinned["opensysml"],
                            "why": reasons.get((case, filename), "UNEXPLAINED"),
                        }
                    )
        doc["cases"][case] = pinned
    target.write_text(json.dumps(doc, indent=1) + "\n")
    return target


def _sysmlpy_version():
    # Prefer the in-tree source version: an editable install's dist-info can lag
    # behind the code being cross-checked.
    try:
        import sysmlpy

        return str(sysmlpy.__version__)
    except Exception:  # noqa: BLE001
        pass
    try:
        from importlib.metadata import version

        return version("sysmlpy")
    except Exception:  # noqa: BLE001
        return "unknown"


def _release_version():
    try:
        run = subprocess.run(
            ["git", "describe", "--always", "--dirty"],
            cwd=str(RELEASE),
            capture_output=True,
            text=True,
            timeout=30,
        )
        sha = run.stdout.strip()
        run = subprocess.run(
            ["git", "log", "-1", "--format=%cs"],
            cwd=str(RELEASE),
            capture_output=True,
            text=True,
            timeout=30,
        )
        return f"SysML-v2-Release {sha} ({run.stdout.strip()})" if sha else "unknown"
    except Exception:  # noqa: BLE001
        return "unknown"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("cases", nargs="*", help="case directory names or paths")
    parser.add_argument(
        "--backends",
        default="sysmlpy,opensysml,reference",
        help="comma-separated: sysmlpy,opensysml,reference",
    )
    parser.add_argument(
        "--corpus",
        action="store_true",
        help="run self-contained SysML-v2-Release files instead of cases",
    )
    parser.add_argument("--limit", type=int, help="cap the corpus run")
    parser.add_argument("--json", dest="json_out", help="write the full report here")
    parser.add_argument(
        "--record",
        nargs="?",
        const=str(CASES / "expectations.json"),
        help="rewrite the pinned expectations file (default: %(const)s)",
    )
    parser.add_argument(
        "--timeout", type=int, default=180, help="per-cell kernel timeout"
    )
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)

    backends = [b.strip() for b in args.backends.split(",") if b.strip()]
    if args.corpus:
        files = corpus_files(args.limit)
        if not files:
            print(f"no self-contained files under {RELEASE}", file=sys.stderr)
            return 2
        # Corpus files stand alone: one case per file.
        staging = Path(os.environ.get("TMPDIR") or "/tmp") / "sysmlpy-crosscheck-corpus"
        staging.mkdir(parents=True, exist_ok=True)
        case_dirs = []
        for path in files:
            target = staging / path.parent.name
            target.mkdir(exist_ok=True)
            shutil.copy2(path, target / path.name)
            case_dirs.append(target)
        report = run(case_dirs, backends, args.json_out, args.timeout, args.quiet)
    else:
        case_dirs = discover_cases(args.cases)
        if not case_dirs:
            print(f"no cases under {CASES}", file=sys.stderr)
            return 2
        report = run(case_dirs, backends, args.json_out, args.timeout, args.quiet)

    if "reference" in backends and report.get("reference_note") not in (None, "ok"):
        print(
            f"reference backend unavailable: {report['reference_note']}",
            file=sys.stderr,
        )
    if args.record:
        written = record(report, args.record)
        print(f"recorded -> {written}")
        for item in json.loads(Path(written).read_text())["divergences"]:
            print(
                f"   divergence {item['case']}/{item['file']}: "
                f"sysmlpy={item['sysmlpy']} reference={item['reference']} why={item['why'][:60]}"
            )
    if (
        not any(b in backends for b in ("sysmlpy", "opensysml"))
        and report.get("reference_note") == "not requested"
    ):
        return 2
    return 1 if report.get("disagreements") else 0


if __name__ == "__main__":
    sys.exit(main())
