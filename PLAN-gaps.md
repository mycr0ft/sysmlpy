# Gap-Closure Plan: sysmlpy vs SysML v2 Pilot Implementation

Source: grounded probe report (2026-12-21, deleg_94d9f86b). Only probed gaps
listed; each phase ships with regression tests reproducing the probe failure.
Version baseline: 0.106.29.

Order rationale: semantic gaps first (they change what the library MEANS,
not just what it exchanges), then interop features on top.

## Phase 1 — Semantic core (gaps 4, 10, 7)

### 1a. Redefinition conformance validation (gap 10)
- semantic.analyze() must flag redefinition whose type does not conform to
  the redefined feature's type (pilot KerMLValidator/SysMLValidator parity).
- Gate: probe10 sample (`attribute wheels : Real redefines wheels` over
  Integer) yields an error diagnostic. Add tests for subtype-OK,
  same-type-OK, missing-redefine-target, circular redefinition.
- Risk: false positives against the existing 2627-test corpus — gate = full
  suite stays green with zero new failures.
- Effort: M.

### 1b. Model evaluation with instance materialization (gap 4)
- evaluate_expression must resolve feature chains (vehicle::a.m0) by
  materializing instances per the KerML evaluation semantics, applying
  feature defaults down the chain.
- Design: an instancing engine (definition graph -> instance graph with
  default bindings), feeding the existing expression evaluator.
- Gate: probe4 samples evaluate to numeric values; nested chains, redefined
  defaults, multiplicity-1 picks (first or error on >1) covered by tests.
- Effort: L. Biggest user-visible semantic win.

### 1c. KerML textual notation into the Model pipeline (gap 7)
- loads() accepts KerML constructs (classifier, datatype, class, assoc)
  alongside SysML; kerml.parse grammar + visitor already exist — wire into
  Model/semantic/interchange instead of staying parse-only.
- Gate: probe7 sample parses into Model with children/semantic resolution;
  .kerml file load_test + round-trip dump.
- Effort: M.

## Phase 2 — Standard interchange shape (gaps 5, 8, 9)

### 2a. Standard kerml-namespaced interchange JSON (gap 5)
- to_interchange/from_interchange adopt the standard shape (kerml:-namespaced
  @type, elementId UUIDs, membership-by-reference), keeping the sysmlpy
  private vocab readable for backward compat (detect-and-fallback).
- Gate: probe5 standard-shaped doc imports; emitted doc validates against
  the API-services payload examples; old-format docs still load.
- Effort: M.

### 2b. %export and %eval magics (gaps 8, 9)
- Small once 2a and 1b land: export session model to standard JSON; eval
  magic wraps evaluate_expression.
- Gate: magic smoke tests mirroring existing %%sysml tests.
- Status: done. `%sysml_export` / `%sysml_eval` live in
  `sysmlpy.session_commands` (IPython-free) with thin wrappers in
  `ipython_magic.py`; gated by `tests/gap8_export_test.py` and
  `tests/gap9_eval_test.py`.
- Effort: S each.

## Phase 3 — API & services (gaps 3, 6)

### 3a. REST client module (gap 3)
- sysmlpy.api client: project/commit/branch CRUD + element payload fetch
  against sysml2.intercax.com-style services; auth via token.
- Gate: integration test against a mock server (recorded cookbook
  payloads) — no live-network dependency in CI.
- Status: done. Request/response shapes conform to the official OpenAPI
  (closed CommitRequest, no `previous`; `identity` omitted per the official
  ElementCommitRequest example; `{@id}` head/tagged references;
  `taggedCommit`; spec QueryRequest select/where with a bare-type
  shorthand; in/out/both direction enum; `?commitId=` with the
  defaultingCommitId component). Gated by `tests/gap3_rest_client_test.py`.
- Effort: M.

### 3b. Repo magics %publish/%load/%repo/%projects (gap 6)
- Thin wrappers over 3a client; magics registered as `%sysml_publish`,
  `%sysml_load`, `%sysml_projects`, `%sysml_repo` so the pre-existing
  `_publish` helper is never shadowed.
- Gate: `tests/gap6_repo_magics_test.py` drives the IPython-free command
  layer (`sysmlpy.repo_commands`) against an in-process 127.0.0.1 mock.
- Effort: S–M after 3a.

## Phase 4 — XMI interop (gaps 2, 1)

Prior art directive (user, 2026-12-22): mine the `umlmeta` work FIRST
before designing — `~/proj/umlmeta` has a proven XMI reader
(`src/umlmeta/xmi21.py`, four-table extension recipe for new
metaclasses), XMI/CMOF writers (`check_xmi_write.py`/`check_cmof_write.py`
suites), the CAMEO XMI doc (`docs/CAMEO_XMI.md`), and machine-readable
normative XMI tracing technique (`references/umlmeta-conformance.md`,
sysmlpy-development skill). Repo: `mycr0ft/umlmeta` on GitHub.

### 4a. XMI import (gap 2)
- Reader for EMF/XMI resources incl. the official XMI-serialized standard
  library; maps to existing model classes.
- Gate: import the pilot-generated SysML2XMI sample, diff against loads()
  of the same textual model (member sets equal).
- Effort: M–L.

### 4b. XMI export (gap 1)
- SysML2XMI-equivalent writer with stable UUIDs.
- Gate: round-trip XMI -> model -> XMI on the standard library subset AND
  load our XMI in the Eclipse pilot (manual verification) — pilot-side
  acceptance is the real interop proof.
- Effort: M.

## Phase 5 — Ecosystem polish (gaps 11, 12) — optional/deferred
- Standalone Jupyter kernel (kernel.json) + JupyterLab highlighting.
- LSP: rename, formatting, references, code actions.
- Defer unless interop work shows demand.

## Working agreement (from the 0.106.29 batch, keep what worked)
- One regression test file per feature/gap, reproducing the probe failure.
- Agents work in /tmp copies with PYTHONPATH to the worktree; disjoint file
  sets; merge back by copy; never commit from agents.
- Full suite green (currently 2627 passed / 81 skipped) before any release.
- Black unavailable in venv — match existing style by hand.
- Comment on progress; release notes per phase; no live-network CI deps.
