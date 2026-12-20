# Cross-checking against other SysML v2 implementations

`scripts/crosscheck.py` runs the same SysML v2 source through sysmlpy and through
independent implementations, reduces each to one verdict per file
(`clean` / `warning` / `error`), and prints where they disagree. The point is not
that the others are right: it is that a disagreement is either a sysmlpy defect or
a deliberate, documented difference, and that this stays true release to release.

## The three backends

| backend | what runs | needs |
| --- | --- | --- |
| `sysmlpy` | `load_files` + `analyze(style_checks=False)` in-process; an error-severity issue makes the file dirty | nothing |
| `opensysml` | `bin/sysml -validate <files>` in the case directory; the verdict is read from the printed `file:line:col: error[code]: msg` lines and the `no errors` marker | the OpenSysML build at `$OPENSYSML_BIN`, `~/proj/third_party/OpenSysML-reference/bin/sysml`, or `~/proj/third_party/OpenSysML/bin/sysml` |
| `reference` | the OMG reference implementation driven head-less through its Jupyter kernel, one kernel per case directory | the `sysml` kernelspec on `JUPYTER_PATH`, `jupyter_client`, Java, and whatever the kernel resolves references against |

The reference kernel is a JVM that answers each cell with either
`Package <Name> (<uuid>)` (accepted) or one `ERROR:…` / `WARNING:…` line per
finding, with a positional filename (`1.sysml`, `2.sysml`). The harness strips the
UUID, keeps the message, and maps the line level onto the verdict.

`jupyter_client` does not have to live in the repo venv: the harness re-executes
itself for this backend under the first interpreter that can import it, in this
order — `$SYSMLPY_REFERENCE_PYTHON`, the current interpreter, then the probing list
in `REFERENCE_PYTHON_PROBE` (which points at a venv that has the kernelspec
installed). Missing pieces make the backend report `unavailable` rather than fail
the run.

### Which reference implementation

`~/proj/third_party/SysML-v2-Release` — currently tag `2026-08`, commit
`fb97b75` (2026-09-11). Its `install/jupyter` tree is the kernel; the kernelspec's
`env.ISYSML_API_BASE_PATH` names the SysML v2 API service the kernel resolves
against (`http://sysml2.intercax.com:9000` at the time of writing), so a reference
run can depend on a remote service. That URL is copied into every recorded
expectation file as `versions.reference_api`, which is how a later reader can tell
whether a verdict was taken against a service or resolved locally.

## Fixtures

`tests/fixtures/reference_crosscheck/` holds one directory per case: `iNNN` is the
reproducer from issue #NNN of the #128–#137 sweep, `iNNNctl` is the same model with
the defect removed. Both halves matter — a repro that goes quiet and a control that
starts complaining are both regressions, and the second is easy to miss when only
"does the repro report" is tested.

Cases are directories so multi-file semantics (imports, cross-file resolution,
`i131a`/`i131c` ordering) are exercised the way the reference resolves them.

## Expectations, or how this becomes a gate

`tests/fixtures/reference_crosscheck/expectations.json` records what each backend
said about each file, plus the versions it was recorded against. `--record`
rewrites it:

    scripts/crosscheck.py --record           # every case, all backends
    scripts/crosscheck.py i136 i136ctl --record

`tests/reference_crosscheck_test.py` then enforces four things:

1. sysmlpy's verdict and diagnostic codes per file still match the pin;
2. OpenSysML's verdict per case still matches (skipped when the binary is absent);
3. the reference implementation's verdict per file still matches (skipped when the
   kernel cannot be driven);
4. every divergence is explained and still real — `UNEXPLAINED` fails, and an entry
   whose two backends now agree fails as stale, so a divergence cannot silently
   outlive itself.

So when sysmlpy's answer changes, the pin has to move in the same commit; when the
reference or OpenSysML changes answer, the pin moves with a diff that says so. Both
directions are deliberate.

Re-recording is only legitimate after confirming that the new verdict is a real
improvement. Never re-record to make a red test go away; that is exactly the event
the file exists to make visible.

## Current divergences

Two, both recorded in the expectations file with reasons:

- `i129ctl/m.sysml` — **sysmlpy is permissive**: `action z : u` types an action by a
  use case. Both external implementations reject it ("An action must be typed by
  action definitions"); sysmlpy accepts any definition kind as an action type. This
  is a sysmlpy gap the cross-check found, not a fixture accident.
- `i133b/m.sysml` — **the reference over-reports**: `attribute z = 7; return z;`
  draws `Duplicate of other owned member name` twice from the reference, while
  sysmlpy and OpenSysML are both clean. Consistent with the reference treating a
  return expression's referenced feature as a declaration.

## The whole-release corpus

`--corpus` runs every self-contained `*.sysml` file under
`sysml/ src/training` and `sysml/src/examples` of the release tree (files with
`import` are skipped because they only make sense with their package tree):

    scripts/crosscheck.py --corpus --limit 40

This is the broad regression net; it is not run by the test suite because it needs
the release tree, the kernel, and minutes of wall clock. Raise `--limit` for a
fuller sweep, and keep the sysmlpy-side verdicts as the pin — the reference will
have its own opinions on training material.

## Reading a disagreement

Disagreement classes, in the order they should be taken seriously:

1. sysmlpy reports **less** than both others — a missed defect; fix sysmlpy, then
   re-record.
2. sysmlpy reports **more** than both others — usually a false positive on legal
   input; the fixture becomes a regression test before the pin moves.
3. sysmlpy agrees with one and not the other — check the standard's text; the pair
   disagreement is worth recording in the reference's own tracker if it is a
   reference fault.
4. All three disagree, or one backend errors out of the run — the fixture or the
   harness is probably wrong, not the tools.
