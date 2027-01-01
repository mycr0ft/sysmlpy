# CHANGELOG

## Unreleased

**Requires Python 3.11 or newer.** The declared floor moves from 3.9 to 3.11
(`python = "^3.11"`), so pip on 3.9/3.10 now resolves to 0.125.0 instead of
installing a release it cannot run. Nothing in the code needed the newer
interpreter (the parallel pool only uses `mp.get_context` and
`ProcessPoolExecutor(mp_context=, initializer=)`); the floor moved because 3.9
and 3.10 are long past end of life and CI never ran them, so the old claim was
untested. CI now installs `matrix.python-version` (3.11) rather than `3.x` and
gates the floor with `vermin -t=3.11- --violations --eval-annotations`.

- **DFA cache writes survive the 3.11 recursion limit (`dfa_cache.py`).** A warm
  DFA graph nests several thousand frames deep (ATNConfigSet → ATNConfig →
  SemanticContext → ATNState), so `pickle.dumps` at the default 1000-frame limit
  raises `RecursionError`. On 3.13+ the dump happened to clear it; on 3.11 every
  `save_dfa_cache()` returned `False` and the cache never persisted, so each
  process paid cold adaptive-prediction costs (nine tests caught it once CI ran
  the floor). Dumps now retry on threads with progressively larger C stacks and
  raised recursion limits (64 MB/50k, then 128 MB/200k, then 256 MB/800k
  frames), restoring both afterwards; loads were already fine. The ladder is
  walked rather than fixed because the depth that matters is the payload's:
  ambient recursion limits set by callers (`evaluator.py` raises it to 5000)
  multiply the frame cost of the same graph.

## 0.125.0 (2026-12-31)

**Safe and faster parallel parsing.** Parse work can now run on more than one
core without corrupting prediction state. Three separate races were removed:
the ANTLR runtime's class-level `decisionsToDFA`/`sharedContextCache` (mutated
in place by adaptive prediction), a DFA-cache "loaded" flag published before the
payload was installed, and `antlr_visitor._PARSE_SOURCE`, a module global that
made threaded `dump()` silently non-deterministic. Measurements, protocol and
sizing guidance: [docs/concurrency.md](concurrency.md).

- **Per-thread prediction tables (`src/sysmlpy/recognizers.py`, new).** Each
  thread gets its own `decisionsToDFA` and `PredictionContextCache`; only the
  immutable `atn` is shared, and it travels *with* the tables because
  `ATNConfig` equality is ATN-state identity. Memoized in `threading.local()`
  and reached from `_make_parser()` for both SysML and KerML, so no call site
  changed. `dfa_cache._install()` invalidates the memo; `SYSMLPY_THREAD_DFA_COLD=1`
  forces the cold path.
- **`dump()` is deterministic under threads.** `_PARSE_SOURCE` became a
  `threading.local()` and `parse_to_dict()` restores the previous value instead
  of clearing it. Before: 25 threaded runs on one file gave 7 distinct
  `parse_to_dict` hashes and 8 distinct `dump()` hashes (diverging on
  `(a, b)` vs `(a,b)` in a rescued quantity expression). After: 32/32 identical,
  matching the serial signature.
- **The DFA cache no longer publishes `load_attempted` before installing**, so a
  second thread can no longer parse against empty tables. `save_dfa_cache()`
  takes exactly one snapshot.
- **`src/sysmlpy/parallel.py` (new).** `parse_files(paths, workers=..., result=...)`
  and `dump_hashes(paths)` over a process pool: warm the parent's DFA cache,
  then fork so children share it copy-on-write instead of each unpickling
  81.6 MB. On the 58-file library, 12-core/24-thread host: 7.7x at 12 workers
  (6.5x at 8, 7.9x at 16, 7.5x at 24), 692 MB total at every worker count,
  per-file errors returned rather than raised. `default_workers()` caps at 12
  (where throughput stops paying; the physical core count).
- **The pool never forks a threaded caller.** `parallel._pool_context()` returns
  a `fork` context only while `threading.active_count() == 1`, and an explicit
  `spawn` context otherwise, instead of falling back to the interpreter default
  (`forkserver` on 3.14). Threaded children therefore start from a clean
  interpreter and load the DFA cache through the pool's initializer; forked
  children inherit the parent's warm tables copy-on-write and skip the load.
- **`tests/concurrency_test.py` (new, 12 tests).** Threaded `dump()` equals
  serial, threaded visitor dict equals serial, `_PARSE_SOURCE` isolation and
  restore, per-thread table identity, secondary threads never touching class
  tables, install invalidation, load-flag publication order, pool equals serial,
  per-file error reporting, `spawn` context under threads, and a threaded
  caller's pool round-trip.
- Threads remain a **0.87x regression** on a GIL build; use the process pool
  there. Free-threaded 3.14t threads reach 5.3x at 8 workers but cost ~4.5 GB
  and ~1.3 s per worker of table construction.
- **The tree is `black`-clean again** — the first repo-wide format pass since
  2024-05-29 touches 358 files and changes no behaviour.

## 0.124.0 (2026-12-31)

**The five defects from the seventh external report (#364–#368), filed against
v0.123.0.** Two root causes dominate: a parameter that declares no type of its
own was invisible to the conformance and resolution layers (#364, #365), and
two checks read a value off the child tree where it lives on a prefix chain or
a feature chain (#366, #367). Every issue carries a regression test
(`tests/issue_<n>_test.py`, 25 new tests); each was replayed against a read-only
worktree at the v0.123.0 tag, where 12 of the 25 fail.

- **A positional redefinition keeps its inherited direction (#364).**
  `_check_redefinition_conformance()` compared declared types and returned
  early for a parameter with no type, so `in request :>> request;` was never
  compared at all. The new `_check_parameter_direction_conformance()` builds a
  table of action definitions from `_walk_usages()` → `action_parameters`,
  resolves the inherited parameter at the same position through
  `_typed_by_names` (leaf-name match, qualified names included), and raises
  `REDEFINITION_DIRECTION_CONFLICT` on a redefining parameter whose direction
  differs — the analogue of the Pilot's
  `validateRedefinitionDirectionConformance`. The reporter's three bodies give
  0, 1 and 2 diagnostics.
- **A redefined parameter's inherited name leaves the body's scope (#365).**
  The positional veto in `_resolve_through_context()` was handed the type
  *name* where it expected the type element, so
  `getattr(context_type, "action_parameters")` was always `None` and it
  returned `False`; the single-segment fallback through
  `_context_feature_members()` had no veto at all. `_parameter_redefined_by_position()`
  now takes the symbol table, resolves the definition element through
  `_definition_element_for()`, and walks to the nearest enclosing scope
  actually typed by that type. The redefinition target itself stays exempt via
  `_redefined_refs`, so `in item msg :>> request;` loads while a body reference
  to `request` reports `UNRESOLVED_EXPRESSION_IDENTIFIER`.
- **Both ends of a binding are references, and each must resolve (#366).** A
  multi-segment endpoint is an `OwnedReferenceSubsetting` whose
  `OwnedFeatureChain` hangs under `elements`, with the segments below
  `OwnedFeatureChain.feature`; `_binding_endpoint_names()` never descended
  there and came back with the bare head `sub`, which resolves. The harvest now
  descends `feature` (depth 8 → 10), a dotted endpoint must resolve segment by
  segment through `_is_resolved()`, and the deliberately lenient
  `_expression_reference_resolves()` fallback is kept only for single-segment
  ends. `bind src = sub.missing;` reports `UNRESOLVED_CONNECTOR_END` with
  `sub.missing` as its reference.
- **A case body declares its subject before its input parameters (#367).**
  `_check_case_subject_position()` classified the body items correctly but
  asked each for its own `direction`, which lives in the prefix chain
  (`AttributeUsage → UsagePrefix → BasicUsagePrefix → RefPrefix.direction`) and
  is not part of the child tree, so no item ever looked like an input.
  `_case_body_direction()` follows `prefix` and `child` as well as
  `children`/`elements`; `in attribute count;` now raises
  `CASE_SUBJECT_PARAMETER_POSITION`, while a subject-first body and an empty
  body stay clean.
- **Every directed parameter reaches `action_parameters` (#368).**
  `Action._load_body_members()` routed `in request;` through the parameter
  extractor because it arrives as a `NonOccurrenceUsageMember`; the typed forms
  arrive as an `OccurrenceUsageMember` (`in item request;`) or a
  `StructureUsageElement` (`in attribute request;`), and those arms only looked
  for nested actions and items, so the direction was discarded even though
  `dump()` kept it. `_unwrap_member_usage()` peels the member wrapper,
  `_usage_direction()` reads the `FeatureDirection` from the prefix chain
  (deliberately prefix-only, so a nested direction cannot be mistaken for the
  parameter's own), and `_record_parameter_usage()` classifies once for all
  three forms. Bare, `item` and `attribute` kinds now all yield
  `('in','request'), ('out','reply')` in declaration order; `inout` is
  unchanged since #193.

## 0.123.0 (2026-12-31)

**The fourteen defects from the sixth external report (#350–#363), filed against
v0.122.0.** Five root causes dominate: prefix and body rendering in
`grammar/classes.py` (#350, #355, #356, #363), the use case/subject/actor load
path across `antlr_visitor.py` + `usage.py` + `definition.py` (#352, #357, #358,
#359), reference harvesting for performed actions (#351, #360, #361), the
transition payload scope (#353), anonymous interface endpoint scoping (#354),
and duplicate expression diagnostics (#362). Every issue carries a regression
test (`tests/issue_<n>_test.py`, 48 new tests); each was replayed against a
read-only worktree at the v0.122.0 tag, where 19 of the 48 fail.

- **Prefix metadata stays after `ref` (#350).** `OccurrenceUsagePrefix.dump()`
  emitted `#M ref part x;`, which the grammar cannot re-parse
  (`mismatched input 'ref' expecting {'default', ':=', ';', '=', '{'}`). The
  prefix is now emitted after the basic usage prefix, so the dump reloads.
- **A qualified subsetting still sees inherited members (#351).**
  `part replica :> Catalog::original` resolved the supertype but kept the raw
  `Catalog::original` text in the specialization name list, so the descent into
  the supertype's features never happened and `attribute :>> sampleCount` was a
  false `UNDEFINED_SYMBOL`. `_extract_specialization_info` now splits qualified
  names into segments.
- **A package-level perform action survives `loads()` (#352).** The loader had
  no `PerformActionUsage` arm, so `perform action takeSample { … }` in a package
  vanished and `takeSample.reading` dangled. `_load_behavior_child` is reused
  from `definition.py`.
- **A named accept payload resolves in its guard (#353).** Transitions are not
  model elements, so `accept msg : Signal` never registered a binding and
  `msg.reading` was unresolved. `_payload_bindings()` reads the payload from
  the owning element's grammar; `msg.nosuch` and a foreign payload are still
  reported.
- **Interface endpoint resolution no longer depends on file order (#354).** An
  anonymous `InterfaceUsage` was keyed by the bare container name, so two
  anonymous interfaces in different packages collided and `device.signalPort`
  resolved or not depending on which package registered last (`A+B` failed,
  `B+A` passed). Scope frames carry a path-unique key alongside the container
  name; `device.noSuchPort` still reports `UNRESOLVED_INTERFACE_END`.
- **A shorthand performed action gets its implicit name (#355).** `perform
  Jobs::inspect;` has no `UsageDeclaration` identification, so `station.inspect`
  could not be allocated. The name is the reference's last segment (SysML v2
  §8.3.17.14), which the explicit `references` form already produced.
- **A qualified include enters the included case's scope (#356).** `include
  Cases::scan;` kept the reference but never descended into the target, so
  `scan.specimen` and `scan.technician` were unresolved until an unrelated
  import was added. The include factory records the referenced names and the
  resolver enters the referenced case.
- **A use case subject loads without a stray actor (#357).** The visitor walked
  the usage body but not
  `usageCompletion().usageBody().definitionBody()`, so `subject device;` never
  reached the model and `testCase.specimen` dangled; adding an actor fixed it by
  accident because the body was then walked. `subject` is now a real child
  (`Subject(Usage)` unwrapping `SubjectMember`, wrapper kept in `self.grammar`
  so dumps stay byte-identical), with a `SubjectMember` arm in
  `_load_body_members`.
- **Use case specialization resolves an inherited actor (#358).** `testCase :>
  baseCase` resolved the supertype against the root symbol table, where
  `baseCase` does not live, so `testCase.technician` was unresolved. The descent
  now walks the table in hand.
- **Subject and actor bodies survive the load (#359).** `actor technician {
  perform action assessUnit { out item sample; } }` lost its body, and
  `assessUnit.sample` was also missing a dotted feature-chain descent. The
  visitor harvests bodies, the loader falls back to
  `grammar.completion.body`, and `_resolve_dotted_reference` walks the chain.
- **A performed action can redefine an inherited output (#360).** `perform
  action runJob references collect { out item :>> reading; }` states its
  subsetting through an `OwnedReferenceSubsetting` that neither target collector
  visited, and the `references` clause sat behind an early return. Both
  collectors read `_referenced_refs` and the harvest runs unconditionally;
  `:>> notAnOutput` and an unknown target still report.
- **A feature chain through a performed action resolves (#361).**
  `station.runJob.reading` walks a part to a performed action to an output it
  only inherits. Reference subsetting is now treated as inheritance inside
  `_specialized_member_scope`, falling back through `_feature_scope_types` when
  the performer declares no type.
- **One undefined identifier, one diagnostic (#362).** `out item : Sample =
  missingSample;` reached the collector twice, once for the `Action` and once
  for the unnamed `Item` nested under it, and both findings shared a scope. The
  reporting layer dedupes by identifier and scope and re-attributes the finding
  to the deepest owner; an unrelated identifier, two independent identifiers and
  a resolved default all behave as before.
- **A shorthand include keeps its redefinition (#363).** `include nextCase :>>
  baseCase;` carries the redefinition in the include's own prefix, which the
  shorthand dropped, so the dump silently re-included the base case. Both the
  shorthand and the long form keep the `:>>` clause.
- **State bodies dump without a space before the semicolon.** The #353 dump
  exposed `entry ;` and `then idle ;`: `EntryActionMember` joined a bare `;`
  child with a space and `EntryTransitionMember` joined its terminator the same
  way, so the emitted text no longer parsed. Both glue the terminator now, and
  `tests/issue_353_test.py` asserts the dump re-loads.

## 0.122.0 (2026-12-30)

**The seven defects from the fifth external report (#343–#349), filed against
v0.121.0.** Three root causes across five files: derived collections and
declared-type lookup in `evaluator.py` (#343–#346), `this.` in the analyzer
(`semantic.py`, #343's control half), the package-level usage visitor
(`antlr_visitor.py` + the loader arms in `definition.py`/`usage.py`, #347–#348),
and root-level comment retention (`definition.py`, #349). Every issue carries a
regression test (`tests/issue_<n>_test.py`, 61 new tests).

- **A derived collection resolves bare, not only through `this.` (#343).**
  `subactions`, `subparts` and `subitems` are derived by no namespace, so the
  member sweep never saw them and `SequenceFunctions::size(subactions)` failed
  with `Unknown name 'subactions'`. `_Evaluator.resolve` now falls back to the
  occurrence's own composite collection, so the bare and `this.`-qualified
  spellings give the same answer.
- **`analyze()` accepts `this.<member>` (#343, analyzer half).**
  `_expression_reference_resolves` had no route for a `this` head, so it
  reported `UNRESOLVED_EXPRESSION_IDENTIFIER` for an expression the evaluator
  resolved. It now finds the owning occurrence (skipping constraint wrappers and
  namespaces) and resolves the tail there; `this.nosuchfeature`, a bare `this`,
  and a package-level `this.` are still reported.
- **A renamed redefinition reports the redefining type (#344).** `:>> reading :
  Integer` over an untyped `attribute raw` chased the alias to the untyped base,
  so the operand read as a structure and the verdict was `EVALUATION_ERROR`.
  The diagnostic now falls through to the redefining declaration, giving
  `MISSING_INPUT "'reading' is an unbound Integer — it has no value in this
  context"`. A valued redefinition still evaluates, and still fails.
- **The declared type path decides which definition answers (#345, #346).**
  `type_name` kept only the last segment, so lookup fell into a first-definition-
  wins table and file order changed verdicts (`part box : B::Box` was `True` with
  `A.sysml` loaded first) and an explicit `private import B::R` was ignored.
  `_declared_type_namespace` now resolves the declared path lexically outwards,
  then through visible imports (membership and namespace, absolute or relative),
  then the uniquified full name, then the bare-name table. Both package orders
  give `False` for #345 and `C::r::right` for #346.
- **`bind a = b` and `first a then b` survive `dump()` in a package (#347,
  #348).** The package-level usage visitor had no case for the connector
  productions, and `Package.load_from_grammar` had no arm for the connector
  classes, so a top-level binding or succession was silently dropped. Both now
  reuse the factories the nested-body path already used, and the loader
  dispatches on the connector instead of descending into its ends.
- **Root-level comments survive `dump()` (#349).** A comment before a package
  was discarded before `Model.grammar` existed, and one after a package was
  stuffed into that package's body grammar, where `_ensure_body` ran out of
  children and broke out. `Model` now mirrors `Package`'s annotation mechanism:
  root comments are recorded with their position and re-emitted in source order.

### Known limitations (unchanged)

- An unqualified, unimported short type name still resolves through the
  model-wide first-definition table; existing models depend on that.
- Root definitions written after a package are still dropped by `dump()` (the
  same `_ensure_body` break that cost #349 its trailing comment, different
  member kind); `perform`/`include` written directly in a package are still
  dropped, as are `perform action : A;` usages.


## 0.121.0 (2026-12-29)

**The nine defects from the fourth external report (#334–#342), filed against
v0.120.0.** Two clusters, one per source file: name resolution and result typing
in `semantic.py`, and value/type collection in `evaluator.py`. Every issue
carries a regression test (`tests/issue_<n>_test.py`, 32 new tests; suite
3654 → 3686 passed).

- **A definition body no longer sees its siblings' members (#334, #338).**
  `_local_member_dict` walked enclosing definition bodies and returned the first
  declaration carrying the written name, so `Other::x` answered for a name
  written in `P` and `Q::Rack::sample` shadowed an imported `Lib::sample`.
  Resolution now walks direct members only along the real lexical chain and
  returns `None` on a miss, so the symbol table and imports decide. `semantic.py`.
- **`analyze()` is idempotent again (#334).** The first pass silently accepted
  the ambiguous `x` and the second reported it, because the checks materialise
  grammar from the model and the wider member table then answered differently.
  With direct-member resolution both passes agree, on `load_files` and `loads`.
  `semantic.py`.
- **An arithmetic result is no longer typed as its operand (#335).** The alias
  fallback harvested reference names from the value expression, so
  `y = s.x + s.x` reported `s` of type `Sensor`. The fallback now applies to a
  bare reference only; an operator expression contributes no type. A
  parenthesised list (`componentsHere = (lm)`) parses as a `SequenceExpression`
  and still counts as bare when every element is bare, so the existing
  calculation-argument diagnostic (#309) is unaffected. `semantic.py`.
- **A feature typed by subsetting is typed by what it subsets (#336, #337).**
  `attribute x :> values` and a calc `return :> values` inherited the owner
  type; `:>` targets are now followed to their type (falling back to the value
  expression), in the member path, the chain segment path and the return path.
  `_member_specialization_names` also matches the grammar's `Subsettings` node,
  which it previously never did. `semantic.py`.
- **A dotted redefinition target keeps every segment (#341).** `:>> rack.sensor`
  recorded the alias `('rack',)` because only the first `QualifiedName` was
  read; every `QualifiedName` under `OwnedRedefinition` is now flattened, and
  the `=` spelling keeps working. `evaluator.py`.
- **A binding connector carries a value (#340).** `bind y = x` was collected as
  nothing, so `y` stayed unbound; a connector pass now gives the unvalued end
  the other end's value, in either order, without touching `:>=` binding or
  collection binding. `evaluator.py`.
- **A collection-valued default on an action is collected (#339).**
  `ref action steps [2] : Step default (a, b)` stored its default in the action
  declaration, not the completion, so `steps` re-resolved to one occurrence;
  the named-container branch now registers that default. `evaluator.py`.
- **A feature typed by `:>` is no longer "a structure, not a value" (#342).**
  `attribute n [1] :> readings` had no `type_name`, so `box.n` was taken for a
  structure; `_subsetting_type_name` joins the `_specialization_type_name` →
  `_redefined_type_name` chain at all three sites, using the existing namespace
  walk. `evaluator.py`.

## 0.120.0 (2026-12-28)

**The 21 defects from the third external report (#313–#333), filed against
v0.119.2.** Six clusters: while-loop emission, calculation-argument diagnostics,
subpart collection, evaluator name resolution, requirement-constraint
inheritance, and metadata application. Every issue carries a regression test
(`tests/issue_<n>_test.py`, 83 new tests; suite 3571 → 3654 passed).

- **A named, empty while loop now round-trips (#331–#333).** `WhileLoopNode.dump()`
  emitted `then while true ;`, which the grammar cannot reparse, and dropped the
  loop's own `action <name>` declaration. The visitor stores the declaration,
  the node dumps it back, and an empty body emits `{}` (the loop body is always a
  braced `actionBodyParameter`). `grammar/classes.py`, `antlr_visitor.py`.
- **`CALC_INCOMPATIBLE_ARGUMENT` types the expression, not the operand written
  first (#313–#316).** A feature chain contributes the type reached at its end
  (`sensor.ok` → `Boolean`, not `Sensor`); operators are typed by their result;
  a body-local member shadowing an import wins the lookup; `in obj :> mass`
  is compared by the type it subsets, not by the name `mass`. `semantic.py`.
- **`CALC_MISSING_ARGUMENTS` no longer flickers on a reused model (#317).** The
  call-site dedupe set was function-scoped, and `get_definition()` rebuilds
  grammar dicts per call, so a freed `id()` could match and suppress a site
  (188/200 call sites seen before, 200/200 after). `semantic.py`.
- **Subpart counts stop lying about undecidable subjects (#318–#320).** A
  subject with a declared type but no value, instance-ref or alias binding
  raises from enumeration and classifies `MISSING_INPUT` instead of returning a
  definite count; a chain that continues past a feature navigates the bound
  occurrence rather than the declared type; and a redefined member
  (`:>> motor`) is counted once. `evaluator.py`.
- **`istype` sees through a reference binding, and quoted name segments work
  (#321, #325).** `_type_name_of` consults the instance-ref binding before the
  declared type (binding wins, as in `_node_for_path`), and the occurrence name
  grammar accepts single-quoted, double-quoted and angle-bracket segments, so
  `'test box'` behaves exactly like `box`. `evaluator.py`.
- **Requirement constraints are inherited per definition, per specialization,
  and keep their enclosing do-action name (#328–#330).** Usages now carry their
  full typing path, so `A::R` no longer inherits from `B::R`, and row order is
  deterministic; a usage typed by a specialization walks transitive supertypes;
  an anonymous `do action run` opens a namespace named from its declaration, so
  `P::S::run::req::check` keeps `run`. `evaluator.py`.
- **Qualified and imported sequence operations agree, and `forAll` is evaluated
  (#324, #327).** The chain splitter consumed only the first identifier after
  `->`, so `xs->ControlFunctions::select` left `::select` unconsumed; it now keeps
  the qualified name and dispatch maps it back to the bare operation.
  `forAll` is a boolean fold (vacuous `True` over an empty sequence, `False` at
  the first falsy element). An unknown operation still reports
  `UNSUPPORTED_EVALUATION`. `evaluator.py`.
- **`subactions` joins the library collection set (#326).** `Actions::Action`
  owns `subactions`, so `size(job.subactions)` resolves through a composite
  action whose kind owns the collection; a name the kind does not own
  (`job.subcomponents`) stays an evaluation error. `evaluator.py`.
- **A metadata application binds `annotatedElement` to the element the
  comment annotates (#322, #323).** The type test resolves the metadata
  definition's `annotatedElement` operand outward from the definition's own
  namespace to the annotated element's target, instead of answering with the
  operand's declared type. A metadata definition with no application keeps its
  row as `MISSING_INPUT` and is not counted as a violation. `evaluator.py`.

## 0.119.2 (2026-12-28)

**#312: `subparts`/`subitems` ignored the value binding of a composite
feature.**

- **A composite feature bound to a collection now composes what it names.**
  `part m : Module[0..*] = (P::lib1, P::lib2);` was counted from the declared
  multiplicity alone, which for a lower bound of zero is nothing, so
  `rack.subparts->size()` reported `0` and a constraint over it failed. The
  bound occurrences now decide: a collection binding contributes one
  occurrence per bound element (`= (lib1, lib2, lib3)` → three) regardless of
  the declared bound, including a binding that reaches into another
  composite's collection (`= tray.t`) and one inherited from a supertype.
- **A binding that names a single occurrence contributes that occurrence.**
  `part m : Module[0..*] = spare;` composes `spare` once, the same occurrence
  under `[0..1]` and `[0..*]`; previously the binding was unevaluable
  (`'P.rack.m' is a structure, not a value`), a rule #294 already applies to
  collection literals.
- **A part reached through a binding is still one part.** When a binding names
  a sibling of the same composite (`part m[0..*] = (a, b); part a; part b;`),
  the collection reports `a` and `b` once each rather than double counting
  them.
- **Unbound features keep the #311 rule**: the declared lower bound decides,
  so `Module[*]`, `Module[0..3]` and `Module[0..*] = null` still contribute
  nothing and a required subpart contributes one. A binding that is not a
  composite value at all (`= 3 + 4`, a scalar, a cycle) falls back to that
  count rather than raising.

## 0.119.1 (2026-12-28)

**Two evaluator defects from @dealmeidavf's second report: a type test that
looked past the sequence lambda's parameter, and a subpart count that ignored
an empty multiplicity.**

- **#310: `istype`/`hastype` resolved the operand through the enclosing
  scopes instead of the binding.** A sequence lambda binds its parameter to
  the current element (`->select { in x : Sensor; x istype Probe }`), but the
  type test asked the model for a feature named `x`. With nothing of that
  name the operand was unevaluable ("Cannot determine the declared type of
  type-test operand 'x'"); with an unrelated `part x` in the model, *that*
  part answered and the constraint returned a wrong verdict instead of
  failing. A bound name now shadows the scope: the operand's declared type is
  the element the lambda iterates over, so the reproducer counts one subpart,
  adding an outer `part x` changes nothing, and a name the lambda does not
  bind still reports its unknown-name diagnostic. `select`, `reject` and
  `collect` share the binding.
- **#311: `subparts`/`subitems` counted a composite usage with lower bound
  zero as one occurrence.** `part modules : Module[*] default null;` reported
  `subparts->size() == 1`; the count honoured a lower bound only when it
  exceeded one, so `Module[*]` (`0..*`), `Module[0..3]` and `Module[0]` all
  contributed one instance. The lower bound is now the count: a collection
  that may be empty contributes nothing, a required subpart still contributes
  one, and `Module[3]` still contributes three.

**Documentation: the occurrence-timing feature now has a tutorial, a how-to
collection, and a checked reference.** No code change; the pages ship in this
release.

- **`docs/temporal-tutorial.md`**: a ten-step walkthrough that builds a
  rover mission, asks a timing question before any data exists, records
  extents, watches `MISSING_INPUT` become `PASS`/`FAIL`, works with an
  open-ended extent, reads `Instant`/duration values from Python, converts
  milliseconds to seconds, and saves/replays a timeline.
- **`docs/temporal-howto.md`**: ten self-contained recipes (folding an
  event log into a timeline, containment boundaries, instant arithmetic,
  millisecond logs, `evaluate_expression`/`collect_values`, diagnosing
  `MISSING_INPUT` from a message table, embedding a timeline in a fixture,
  ambiguous short names, a CI helper that fails on undecided results, and
  interactive inspection).
- **`docs/temporal.md`** keeps the reference material (function table,
  conformance table, `isDuring` extension caveat) and gains complete
  `Timeline`/`Clock`/`Instant`/`Extent` API tables, the recorded JSON
  shape, and the save/load refusal contract.
- **`scripts/check_temporal_docs.py` now covers all three pages** and
  checks documented output: every ` ```python ` block is executed in
  document order, and each `# expect:` comment must appear in that block's
  output. 39 blocks, guarded by
  `tests/temporal_test.py::test_the_documented_examples_still_run`.

## 0.119.0 (2026-12-27)

**Occurrences over time: `TimeOf`, `DurationOf` and `isDuring` now answer
from recorded start/end instants, and report `MISSING_INPUT` when the
timeline cannot decide.** This is the temporal model that #295 (`isDuring`)
and #287 (`Time::TimeOf`) need, built as a first-class module instead of
per-issue special cases.

- **New `sysmlpy.temporal`** (exported from `sysmlpy`): `Clock`,
  `Instant`, `Extent`, `Timeline`, `TemporalError`,
  `MissingTemporalContext`. `Timeline` records extents per qualified
  occurrence name (`set_occurrence`, `end_occurrence`,
  `remove_occurrence`, `extent`, `names`), survives a process boundary
  (`to_dict`/`from_dict`, `save`/`load`), and holds named clocks with
  registered conversions (`add_clock`, `add_conversion`, `convert`). A
  reading is an `Instant(value, clock)`, so cross-clock arithmetic without
  a conversion raises instead of returning a number in the wrong unit.
- **`check_constraints()`, `evaluate_expression()` and `collect_values()`
  take `timeline=`.** The evaluator threads it through
  `_invoke_calc` → `_invoke_temporal`, which dispatches
  `Clocks::TimeOf`, `Clocks::DurationOf`, `Time::TimeOf`, `Time::DurationOf`
  and `OccurrenceFunctions::isDuring`. A model-declared `calc def` of the
  same name still wins; bare names (`TimeOf`, `isDuring`) resolve as well
  as qualified ones.
- **`DurationOf` honours its declared `clock` input** (`Clocks.kerml:109`,
  `Time.sysml:53`). The optional second argument was previously accepted
  and ignored; both ends of the extent are now converted onto the
  requested clock, so a millisecond start can no longer subtract from a
  second end. The clock argument may be a bare name, a qualified name, a
  `Clock`, or a model element (resolved by its trailing segment); an
  unregistered clock or a missing conversion is `MISSING_INPUT`.
- **Undecidable cases are never verdicts.** No timeline, an unrecorded
  occurrence, an ambiguous name, an occurrence that is still running
  (`DurationOf` and containment of it), mixed clocks with no conversion,
  and an unknown clock argument all produce
  `ConstraintResult.MISSING_INPUT` with the reason in `.error`; `value`
  stays `None`. Diagnostics name candidate occurrences rather than
  leaking object reprs. A short name that matches two recorded occurrences
  is reported as a collision (`'scan' matches more than one recorded
  occurrence (A::scan, B::scan) — use a qualified name`), never as a
  missing record.
- **A saved timeline refuses to reload into different answers.**
  `to_dict()` records clock names, units, extents, and only the *names* of
  the registered conversions, never the functions themselves.
  `Timeline.load()` therefore raises `TemporalError` naming the pairs it
  needs (for example `millis->seconds`) instead of quietly returning
  unconverted numbers; the caller supplies
  `conversions={(source, destination): function}`. Exercised end to end by
  `scripts/check_temporal_docs.py` and
  `test_a_saved_timeline_refuses_to_lose_its_conversions`.
- **#256's diagnostic guarantees hold; #255's verdicts moved.** Arity is
  checked before the timeline, because a call the kernel declaration
  rejects is malformed whatever the data situation: `isDuring(p, p, p)`
  reports *"isDuring" takes 1 argument(s) as declared in
  OccurrenceFunctions*. Two operands remain accepted as the documented
  extension, so the #256 arity probe now uses three. With no timeline
  bound, `isDuring` reports `MISSING_INPUT` naming the kernel function
  instead of `UNSUPPORTED_EVALUATION`: the function is implemented and only
  its input is absent. `tests/issue_255_test.py` asserts the stronger
  property — no value, kernel function named, no hijack by a shadowing
  calc.
- **One-argument `isDuring`** (the declared form) resolves the subject to
  the innermost enclosing scope with a recorded extent, so a constraint
  written inside `part scan { … }` is about that scan; when no enclosing
  occurrence has an extent the message lists the candidates it tried.
  The two-argument form `isDuring(subject, container)` is kept as an
  extension for #295 — it is **not** kernel-conformant: the pilot
  reference implementation (`sysml2.intercax.com`) and OpenSysML 0.12.1
  both reject it (`Must correspond to one input parameter of the invoked
  type` / `isDuring takes 1 argument(s), found 2`).
- **Conformance measured, not assumed.** `scripts/crosscheck.py` was run
  against both third-party backends on two fixtures (explicit imports and
  bare names). Both reject bare kernel names without an import, and
  neither diagnoses the dimensionless comparison `DurationOf(scan) > 1.0`
  the way OpenSysML's dimension system does; `sysmlpy` has no dimension
  system, so durations are base-unit `float`s. `docs/temporal.md` states
  these as deviations rather than claiming conformance.
- **Docs + verification.** New `docs/temporal.md` (added to the mkdocs
  nav) with runnable examples; `scripts/check_temporal_docs.py` executes
  every documented block against the real API so the page cannot drift.
  `tests/temporal_test.py` covers extents, clocks and conversions,
  boundary-touching containment, one- and two-argument `isDuring`,
  `MISSING_INPUT` for each undecidable case, JSON round-trip, and the
  evaluator forwarding a model-element clock argument (35 tests).


## 0.118.0 (2026-12-27)

**Wave 4: the four defects from @dealmeidavf's December report — three
evaluator/reference bugs and one new analyzer check.**

- **#306: a calculation local ignored the bound argument in a feature
  chain.** Identity resolution asks whether a path denotes a *single
  occurrence*; it was reusing value selection, so a
  collection-typed link such as `x.sensors.level` over `ref part
  sensors[2]` raised "Feature 'sensors' has multiplicity [2..2] —
  cannot select a single value" instead of reporting "no single node".
  `attribute levels : Integer[2] = x.sensors.level;` in a calculation
  body now initializes from the chain, and `sum(levels)` returns the
  bound argument's total. The value-selection diagnostic is unchanged
  where a single element really is required.
- **#307: a collection initializer resolved sibling names outside its
  declaring scope.** Values collected for a nested feature arrive as
  `("expr", dict)` / `("calc", dict)` entries, never `("lazy", ...)`,
  so `_materialize_in()` skipped the scope substitution and evaluated
  every initializer in the *caller's* scope. A collection literal
  `(a, b)` declared in one definition then resolved against same-named
  parts visible at the call site — reporting `Ambiguous name 'a' —
  defined in ['Demo::Other::a', 'Demo::Rack::a']`. Every collected
  entry is now materialized under its owning instance's scope, with
  the memo key including the owner; already-materialized
  `("value", v)` entries are untouched.
- **#308: constraint evaluation treated an imported value as ambiguous
  with a nested feature.** An import is a member of the namespace that
  declares it, so `import Defaults::*` (or `import Defaults::limitValue`)
  makes the name visible exactly like a local member. The new
  `_imported_member()` lookup runs before the "defined somewhere in the
  model" fallbacks, honours membership, `::*` and `::**` imports, and
  stops an unrelated same-named feature nested under a part usage from
  making the reference ambiguous.
- **#309: static type checking for calculation arguments.** `analyze()`
  gained step 4e (`_check_calc_argument_types()`), which matches every
  positional argument of a calculation invocation against the
  corresponding `in` parameter's declared type, including the elements
  of a collection literal, and reports
  `CALC_INCOMPATIBLE_ARGUMENT`. Specialization is honoured in both
  directions, and the check stays silent whenever either side's type is
  undeterminable, so library typings and untyped inputs cannot produce
  a false positive.

## 0.117.0 (2026-12-27)

**Two enhancements reported by @dealmeidavf: collection-aware navigation
and per-usage requirement satisfaction, each with a documentation page
and a runnable example pair.**

- **#294: a feature chain stopped at a collection.** A chain whose head
  evaluates to a collection of occurrences now applies the remaining
  segments to every element and collects the results in declaration
  order (KerML 1.0 §7.4.9.3). `SequenceFunctions::size(rack.sensors
  .reading)`, `rack.sensors.reading->sum()`, `...#(2)` and
  `->contains(...)` all work over `ref part sensors[2] = (a, b)`, over
  composite `subparts` collections, and over nested collections, which
  flatten one link at a time. Collection literals accept occurrence
  elements, so the `ref part` initializer materializes as occurrences
  instead of failing as a non-value. Chaining into a genuine value
  still raises the original `Cannot chain into value ...` error.
  Docs: `docs/collection-navigation.md`.
- **#286: an inherited `require constraint` was never evaluated per
  requirement usage.** Conditions declared in a requirement definition
  are now reported for every usage of that definition, with the usage's
  redefined inputs bound (SysML 2.0 §7.21)
  (`_inherited_requirement_constraints()`), so
  `requirement good : R { attribute :>> actual = 8; }` reports `True`
  and `requirement bad : R { attribute :>> actual = 2; }` reports
  `False` under `require constraint { actual >= 5 }`. The
  definition-level row is retained as the honest unknown; a feature the
  usage does not redefine is inherited from the definition, so an
  unbound input reports `MISSING_INPUT` for that usage only. Docs:
  `docs/requirement-satisfaction.md`.

## 0.116.0 (2026-12-27)

**Wave 3: four evaluator and reference defects reported by @dealmeidavf.**
A calculation body is a sequence of actions (SysML 2.0 §7.19), so its
statements have to run before the result expression is evaluated; the
evaluator read the body as if only the last expression mattered. Three
of the four issues shared that root cause or its neighbours.

- **#300: a calculation that updates a local variable returned the stale
  initializer.** `for i in (2, 3) { assign n := n + i; }` was skipped, so
  a `calc def Total` that should return 5 returned 0 and
  `check_constraints()` certified `Total() == 0` while refuting
  `Total() == 5`. The body's executable statements now run in source
  order (`assign name := expr`, `for var in <sequence> { ... }`) and the
  result expression sees their effects.
- **#301: a local assignment was taken as the calculation result.** A
  body whose only statement is `assign scratch := 7;` reported 7 as the
  result, so an assertion over it got a definite verdict it could not
  support. Statements are no longer candidates for the result; with no
  result expression or return binding the outcome is undetermined and
  the assertion stays unevaluated. A statement the evaluator cannot
  execute raises `UnsupportedExpressionError` instead of letting a stale
  local reach the result.
- **#302: `xs#(1)` was reported as an unknown name.** The visitor glues
  the postfix index into a single name, so a bound ordered sequence never
  resolved. A depth-0 `#(index)` suffix is now split off the base
  expression and the element selected. The index is one-based; a
  non-positive or out-of-range index, a non-integer index and a
  non-sequence operand each raise `EvaluationError` naming the operator,
  so a broken constraint reads as an error rather than a verdict. The
  check runs before the collection-literal branch, which would otherwise
  read `(1, 2)#(1)` as a three-element literal. The index also had to stay
  a primary expression: the emitter had no arm for the suffix, so the
  whole expression fell back to text and `xs#(1) == 8` arrived as a single
  feature reference named `xs#(1) == 8`, which no scope resolves. The bare
  form looked fixed while every comparison over an index still had no
  verdict.
- **#303: `analyze()` dropped single-quoted identifiers from sequence
  expressions.** The tokenizer treated every quoted span as a string
  literal, but KerML 1.0 reserves single quotes for unrestricted names
  and double quotes for string literals. Quoting therefore deleted part
  of a feature chain: `('my box'.readingQ7, 0)` lost its owner and
  `(box.'absentQ7', 0)` lost the member that does not exist, giving one
  false error and one missed error. Only double-quoted text is a string
  literal now; resolution retries a reference with its quoteable
  segments respelt both ways, so `'box'.readingQ7` finds a plain `box`
  and `box.readingQ7` finds a quoted one. Diagnostics keep the
  reference as written.
- `tests/issue_300_test.py` (6), `issue_301_test.py` (3),
  `issue_302_test.py` (9) and `issue_303_test.py` (5) pin the reproducers
  plus statement order, uninitialized locals, the unexecutable-statement
  error path, one-based and out-of-range indexing, non-sequence operands,
  literal sequences, indexing inside a comparison, and every quoting
  combination; 19 of the 23 fail on 0.115.2.

## 0.115.2 (2026-12-27)

**#305 — `bind x = y;` now reaches `children` and `find()` inside action,
calculation and state bodies.** Only a part definition surfaced the
connector; every other owner kind dropped it from the public tree while
`dump()` kept printing it, so a tool walking the tree reported no
connection between two explicitly bound features.

- `Action.load_from_grammar()` routed `NonOccurrenceUsageMember` to the
  parameter and plain-attribute extractors only; a `BindingConnector` is
  neither, so it was skipped. It now hands the connector to the shared body
  dispatch, which owns the `Binding` arm.
- The calculation and state loaders pass an already-unwrapped
  `BindingConnector` to `_load_body_members()`, which unwrapped it a second
  time (a connector has `children`) into a list, so the `BindingConnector`
  arm never ran. The connector now dispatches on itself.
- `tests/issue_305_test.py` (23 tests) pins the report's table — each of
  the seven owner kinds, parent identity, `find()` agreement, dump
  round-trip, a nested state body, and two bindings in source order;
  20 of them fail on 0.115.1.

## 0.115.1 (2026-12-27)

**#304 — a programmatic edit no longer leaves the evaluator reading a
stale parse tree.** 0.114.0 made `check_constraints()`,
`collect_values()` and `evaluate_expression()` read the model's own
grammar instead of `dump()`-ing and re-parsing it. That is correct only
while the grammar body matches the public object tree: `Attribute.set_value()`
(and every other `set_*`/`add_*`/`remove_*` mutator) updates the edited
element's own `grammar`, but the body the model-level tree hangs from is
rebuilt from `self.children` on `dump()`. So

```python
model = loads("package P { attribute level = 2; assert constraint low { level <= 5 } }")
level, = model.find("level")
level.set_value(9)
check_constraints(model)     # reported True, with value -3 -- the pre-edit tree
```

read `2 - 3`, while the same model serialized and re-loaded read `9 - 4`.
A stale tree can turn a violated constraint into a passing one, which is
the worst failure mode this API has.

- A monotonic edit revision (`sysmlpy._revision`) is bumped by every
  public mutator; a `Model` stamps the revision it was last synchronized
  with (on construction, after `load_from_grammar()`, and after each
  `dump()`), and the evaluator's tree-root helper refuses a tree whose
  stamp is behind. The existing dump/re-parse fallback takes over, so the
  public API and the fast path for unedited models are unchanged.
- `_set_child()` and `_set_name()` count as edits, so a member appended
  straight onto `model.children` (the #250 tree path) is picked up too,
  and the two constraint-count fallbacks no longer run back to back.
- `tests/issue_304_test.py` (7 tests) pins the reported repro plus
  `set_name`/`set_type`/`add`-style edits, a structural edit, and the
  untouched-model fast path; four of them fail on 0.115.0.

## 0.115.0 (2026-12-27)

**Seventeen defects: fifteen from Valmor F. de Almeida's December report,
plus two serializer bugs found while triaging them.** Two clusters: the
text layer (`Model.dump()` round-trip) and the evaluation/analysis layer
(`check_constraints()`, `evaluate_calculation()`, `analyze()`). Every fix
ships with a `tests/issue_NNN_test.py` that fails on 0.114.0 and passes
here.

Serialization and round-trip:

- **#296 — `dump()` dropped the `then` target of an accept transition.**
  `get_definition()` wrote transition members into fixed slots by
  *position*: a trigger and a `then` target landed in slots 1 and 2, the
  second of which is the guard slot, so the emitted text either described
  a different transition or did not parse at all (`mismatched input ';'
  expecting {'do', 'if', 'then'}`; 4 of 211 conformance files affected).
  Members are now keyed by class and an unrecognised member warns instead
  of vanishing. Only the four-member form round-tripped before.
- **#297 — one element yielded both `__anon1::X` and `__anon2::X`.**
  Package-less sources got a second anonymous namespace when merged
  members were appended to a fresh container. One element, one namespace.
- **#298 — `MeasurementReferences::one`** resolves again as the
  dimensionless unit in a quantity literal and as a conversion reference,
  in both the `direct` and `scaled` forms.

Evaluation and analysis:

- **#278 — a secondary failure during diagnostic recovery no longer loses
  the report.** An error inside recovery used to abort the whole call; the
  offending constraint now keeps its own errored result and its siblings
  still run, and a foreign exception is reported as `UNCLASSIFIED` instead
  of escaping.
- **#280, #289 — imported calculations are found,** and a same-named
  built-in no longer shadows them.
- **#281, #282 — `1.2E3 [m]`** no longer reports `E3` as an unresolved
  identifier: the exponent is part of the literal, with or without a unit.
- **#290 — inherited subparts resolve.** The standard library's derived
  composite collections (`subparts`, `subitems`) are honoured, so a
  required `part unitA : Module[1]` is visible through its owner's lineage.
- **#292 — parentheses around a navigation are transparent:**
  `(rack.sensor).reading` binds like `rack.sensor.reading`.
- **#279 — an unrelated same-name action no longer breaks redefinition
  equality.** The collector registered definitions by a fixed parser-node
  name list that missed `ActionDefinition`/`StateDefinition`, so an
  unqualified `:>>` target was recorded as a bare alias and identity fell
  back to a namespace-wide unique-name search — correct only while the
  name happened to be unique.
- **#283, #285 — the declared type is read from the `Typings` member.**
  Taking the first qualified name in the specialization part made
  `part :>> holder : Box` record `holder` as its own type, so `:>>` before
  or after `: Box` changed an `istype` verdict. Declaration wrappers are
  also walked rather than assumed to be one level deep, which is what an
  attribute read through a typed action or a `perform action` needs.
- **#284, #291 — occurrence arguments keep their bindings.** A path headed
  by `this` starts at the enclosing occurrence (with no enclosing
  occurrence it is a clean diagnostic, not the model root), and a feature
  bound to another occurrence (`proxy = rack.sensor`) is followed before
  the feature's own empty or type-only namespace.
- **#288 — `istype` tests conformance, not equality.** The operand's type
  is closed over model supertypes, the implied library base and the
  library's own specialization chain, so `c istype
  KerML::Root::AnnotatingElement` holds for a `Comment`, `b istype A`
  holds when `part def B :> A`, and an unrelated type is still `False`.
- **#293 — redefinition conjoins typings.** `ys : B :>> xs` over `xs : A`
  carries the effective typing of `ys : A, B :>> xs`, so only a
  declaration that drops an inherited type (a proper supertype) is
  reported as `INCOMPATIBLE_REDEFINITION`; unrelated types stay undecided.

Verification: `pytest tests/ -m "not conformance"` on the release tree —
3302 passed, 84 skipped, 123 deselected, 0 failed in 639.63s. Two
pre-existing tests encoded the old defective behaviour and were corrected
with their premises stated: `tests/issue_250_test.py` used the #296-broken
serializer as its fixture, and `tests/issue_278_test.py` pinned a
diagnostic that the #277 multiplicity check now supersedes (bare `this`
still reports "is a structure, not a value", now pinned separately).

## 0.114.0 (2026-12-26)

**#250 constraint evaluation reads the parse tree the model already
holds.** `check_constraints()`, `collect_values()` and
`evaluate_expression()` used to serialize the model with `dump()` and hand
the text back to ANTLR before every collector pass, which cost 90-95% of
the call and grew quadratically with model size. The collector's raw
dictionary is now rebuilt from `model.grammar.get_definition()`:

- Measured on synthetic models (N packages x 40 parts x 6 constraints,
  warmed parser, median of 3): **9.1x / 17.1x / 15.0x faster** at 3,418 B /
  20,513 B / 61,567 B (worst of four runs; the 2.2 s legacy leg varies
  5-10% between runs), with verdict-for-verdict identical reports
  (qualified name, value, reason, error).
- `check_constraints()` now accepts a `Model`, the grammar tree
  (`model.grammar`), a `Package`, or a raw parser dict; a tree input keeps
  its fully qualified constraint names.
- No staleness class was introduced: a member appended to the public tree
  after parsing (until `dump()` merges it into the grammar body) is
  detected by a constraint-count guard, and that call falls back to the
  authoritative `dump()` + re-parse path; programmatic models take the
  same fallback.
- The rebuilt dictionary matches the re-parsed one where the collector
  reads: a `Package`'s members are lifted out of `body`, namespaces merged
  in by `library=` are added back from their own trees (the root grammar
  keeps only the model's own members), and a declared short name registers
  under its bare spelling (`<klen>` ⇒ `klen`), so model-defined unit
  conversions resolve on both paths.
- `scripts/bench_constraints.py` reproduces the table and gates it
  (`--gate`: tree path at least 3x faster on the largest model, verdicts
  identical).
- A model whose `dump()` the grammar cannot re-parse (a state body that
  loses `accept X then y`, for one) used to make `check_constraints()`
  raise `SysMLSyntaxError` although the source parsed cleanly. Reading the
  tree removes that failure mode: the dict is no longer a serialization
  round trip.
- Corpus-wide sweep, 217 `.sysml` files under `tests/`: `collect_values()`
  and every `ConstraintReport` identical on both paths. Two models carry
  anonymous elements the tree keeps and `dump()` drops; that shows up only
  in the "available names" hint of an unresolved-name message, never in a
  verdict.
- Gated by 13 tests in `tests/issue_250_test.py` (path parity on three
  fixtures, no re-parse on a parsed model, every accepted input shape,
  qualified names through a nested package, bindings on the tree path,
  the stale-tree fallback, programmatic models, no mutation of the model,
  merged `library=` namespaces, a short-named unit and an unreparseable
  `dump()`, all on the tree path).

## 0.113.1 (2026-12-26)

**#256 `OccurrenceFunctions::isDuring` is recognized, not misfiled as an
unknown function.** `isDuring` (and the rest of the kernel
`OccurrenceFunctions` package: `create`, `destroy`, `addNew`, `addNewAt`,
`removeOld`, `removeOldAt`) used to fall through to the generic
`Unknown function 'isDuring'` error, contradicting semantic analysis,
which resolves the declaration in the bundled kernel library:

- Both spellings — `isDuring(p)` after `private import
  OccurrenceFunctions::*` and `OccurrenceFunctions::isDuring(p)` — now
  reach one verdict, with a diagnostic that names the containing package.
  A qualified name from any other package (`Other::isDuring(...)`)
  keeps its name-resolution failure instead of being hijacked (#252
  rule).
- Verdict stays `UNSUPPORTED_EVALUATION`: the temporal-containment
  semantics need occurrence start/end times, which constraint evaluation
  does not carry, so the message says so rather than implying a missing
  feature.
- Arity is checked against the declaration (`isDuring` takes one `in
  occ: Occurrence[1]`), so `isDuring(p, p)` reports the declared arity
  instead of silently evaluating.
- A visible model `calc def` of the same name still shadows the kernel
  function on both spellings (#275 rule).
- Gated by 7 tests in `tests/issue_256_test.py` (spelling agreement,
  package-naming diagnostic, arity, sibling functions, foreign-package
  negative control, calc shadowing).

## 0.113.0 (2026-12-26)

**#252 sequence/collection evaluation — function-call spelling.** The
library sequence operations now evaluate when reached as function
calls, not only as `->` operator chains (#263):

- `sum(pair)`, `size(xs)`, `isEmpty(pair)`, `includes(pair, x)`,
  `excludes(pair, x)`, `count(xs)` dispatch into the same #263 operator
  handlers; the qualified spelling works for the real library
  packages (`SequenceFunctions::sum(pair)`,
  `CollectionFunctions::size(...)`).
- Bare names are captured when no visible model calc shadows them
  (#275 rule); unrelated qualified calls (`P::size(...)`) keep their
  name-resolution failure instead of being hijacked by the last
  segment.
- Malformed calls (`sum()`, `sum(xs, 7)`) keep a specific
  UNSUPPORTED_EVALUATION diagnostic naming the operation — never the
  generic "Unknown function" error.
- Gated by 5 tests in `tests/issue_252_test.py` (evaluation in both
  spellings, library forms, arity diagnostics, calc shadowing,
  unknown-name negative control).

## 0.112.1 (2026-12-26)

- **Regenerate the shipped library-facts snapshot.** v0.112.0 tagged
  before `scripts/gen_library_facts.py` ran, so the packaged snapshot
  carried build id `0.111.2+f1` and both snapshot tests failed
  (`test_shipped_snapshot_matches_this_build_and_library`,
  `test_snapshot_is_used_for_the_bundled_library` fell back to the
  ~276 s source build instead of the fast snapshot read).  The
  snapshot is now regenerated for `0.112.1+f1` (same digest
  `a0cf05d…` — library files unchanged; only the build id changed).

## 0.112.0 (2026-12-26)

**#263 sequence and collection evaluation.** Collection literals and
sequence operator chains now evaluate in the constraint evaluator, and
the issue's canonical example evaluates to 10 with the constraint
passing.

- **Collection literals and chains evaluate in scope.** The visitor
  glues collection literals (`(1, 2, 3)`) and sequence-operator chains
  (`xs->select { in x : Integer; x > 1 }`) into single `QualifiedName`
  feature references (#250/#251 glue), so `resolve()` saw the whole
  expression as (at best, since #252) an unsupported-collection
  diagnosis. `_evaluate_glued()` now routes text that starts with a
  collection literal or carries a `->` chain into
  `_Evaluator._eval_sequence_expression()`: the base expression
  evaluates in scope (collection literal, feature reference, or nested
  chain), then each operator applies left-to-right to the item
  sequence (a scalar wraps as a singleton list). Supported operators:
  `select{lambda}`, `reject{lambda}`, `collect{lambda}` (lambda
  bodies: `in` parameter declarations bound to the current element,
  last top-level `;` fragment as the body expression), reductions
  `sum`, `size`/`count` (empty `sum` is 0), `first`/`last`
  (`first` is unreachable through `->` — a lexer keyword; reachable,
  for now, only from programmatic bindings), `isEmpty`, and
  membership tests `contains`/`includes`/`excludes`. The #252
  diagnosis remains for residual forms (e.g. the member-call
  `sum(pair)` spelling). `tests/issue_263_sequence_test.py` (16
  tests) gates literals, filters, maps, chained reductions, scalar
  wrapping, membership, the flagship chain feeding
  `assert constraint c { total == 10 }`, the negative-control
  unknown-operator diagnosis, and direct `evaluate_expression` use;
  `tests/issue_252_test.py` updated so the glued chain now passes
  while the member-call form keeps its diagnosis.

## 0.111.2 (2026-12-25)

**Defect wave for #273–#277: analysis-subject scoping, evaluator identity,
and multiplicity verdicts.** All four reports are from Valmor F. de Almeida
against 0.111.x/0.111.1, each gated by a convention test in `tests/`.

- **#273/#274 sibling analysis subjects resolve independently.** A
  body-less named AnalysisCase (`analysis Test { subject d : Device; … }`)
  kept its grammar-only members out of the namespace it owned, because
  `owns_namespace()` returned False when the loader surfaces no children
  (#253). `_register_grammar_declarations()` then registered both sibling
  analyses' `subject d` in the ONE shared package table, first-wins, so
  `d.ready` resolved or failed depending on declaration order (Test-last
  reported `UNRESOLVED_EXPRESSION_IDENTIFIER`; Other-last passed silently
  against the WRONG `d`). A body-less AnalysisCase now owns a namespace, so
  each case registers its subject, out parameters and expressions in its own
  child symbol table, and the `ExpressionIdentifierCollector` harvest for a
  child-less case resolves from the case's own scope path. A misspelled
  member (`d.typo`) still reports `UNRESOLVED_EXPRESSION_IDENTIFIER` with
  reference `d.typo` in both orderings. `tests/issue_273_test.py` (2 tests)
  covers both declaration orders plus the negative control.

- **#275 a visible model calculation shadows the same-named built-in.**
  `_eval_invocation()` consulted the built-in function table before any
  model lookup, so a model `calc def ln` was evaluated by the built-in
  logarithm under the bare spelling while `P::ln(…)` reached the calc —
  bare and qualified spellings of the same call returned different verdicts
  with no analyze issues (semantic analysis already resolved both to the
  model calc). Built-ins now lose to a model calculation visible in the call
  scope (the #255 visibility discipline), and are used only when no
  competing model calc is visible. Rename control (`bump`) takes the model
  path on both spellings; `tests/issue_275_test.py` gates the pair plus the
  rename control.

- **#276 a `:>>` redefinition implies the identity alias.** Evaluator
  aliases were recorded only for explicit `= y` bindings (#209); a
  `local :>> original` redefinition produced two distinct namespace nodes,
  so `_apply_identity()`'s `left_node is right_node` check failed and
  `local == original` returned **False** with `local != original` **True** —
  a false verdict with no analyze issues (KerML 8.3.4.5: in the domain of
  the redefining feature, the redefining feature IS the redefined one).
  `_redefinition_alias()` records the redefinition chain alongside the
  binding aliases, with the same occurrence-following as #209; when the
  chain cannot be resolved in context the result is unevaluable, not a
  Boolean (#232 rule). `tests/issue_276_test.py` gates `eq`/`ne`/`selfCheck`.

- **#277 unbounded multiplicity bypassed the single-value check.**
  `_check_multiplicity()` rejected multivalued operands only for a finite
  `upper > 1`, so `[2..*]` and `[*]` passed the guard and returned a
  definitive False/True verdict, and the bare-name path entered the feature
  check with no remaining segments and skipped even a finite `[2..3]` bound.
  `upper is None` now counts as multivalued (a `[2..*]` operand can never
  supply one value), an indeterminate `lower <= 1`/`upper None` case is
  unevaluable with a multiplicity diagnostic rather than a silent verdict,
  and the guard also applies on the bare-name path. A `[2..3]` bundle that
  was previously EVALUATION_ERROR-qualified/False-bare is now
  EVALUATION_ERROR in both spellings. `tests/issue_277_test.py` gates the
  three bound shapes on both spellings.

## 0.111.1 (2026-12-24)

**Package-level action binding/default preservation (#271) and a fresh
library-facts snapshot for the shipped wheel (#272).**

- **#271 package-level action bindings and defaults survive load/dump.**
  Action usages declared directly in a package lost their value clauses on
  the first load: `action y = x;` dumped as `action y;` and `action z
  default x;` dumped as `action z;`. The package-level `actionUsage` arm of
  `_visit_usage_element_dict_impl()` hardcoded `"valuepart": None` while the
  ANTLR tree carries the `valuePart?` half of
  `actionUsageDeclaration : usageDeclaration? valuePart?`. The arm now uses
  the same `_value_part_from_action_usage_declaration()` helper the nested
  paths use (#159/#206). The loss happened before any dump, and the
  truncated tree was stable on reload, so dump-to-dump comparison missed
  it. `tests/issue_271_test.py` (6 tests) gates the dump against the source
  text, inspects the parse dict, keeps the nested-owner and clean-model
  controls, and pins that an unresolved binding target still reports
  `UNRESOLVED_EXPRESSION_IDENTIFIER`.

- **#272 regenerate the bundled library-facts snapshot for 0.111.0.** The
  v0.111.0 release shipped `library_facts.json` with the 0.110.0 build id,
  so `_load_snapshot()` rejected it and every fresh environment paid a
  cold ~4-minute rebuild on first semantic analysis. The snapshot is now
  regenerated at the current version (build `0.111.1+f1`, library digest
  unchanged — the fixes are library-neutral). The release checklist
  (facts regen moves with every version bump) is reinforced by the
  standing `test_shipped_snapshot_matches_this_build_and_library` gate,
  which was red on the 0.111.0 tree.

## 0.111.0 (2026-12-24)

**Static calc argument-count checking (#254) plus the view-semantics
catalog and declared-view rendering (#265-#269).**

- **#254 static calc invocation arity.** `analyze()` now harvests
  `InvocationExpression` call sites (same collector + expression-walk
  infrastructure as the #253 identifier check) and compares each call's
  positional argument count with the target calc's bindable parameters,
  following `Evaluator._bind_calc_args` semantics: required = `in`/
  `inout` parameters without a default, defaulted parameters optional,
  `out` and `return` never count (return is excluded via its
  `ReturnParameterMember` wrapper; bare keyword-less body members are
  locals). New diagnostics `CALC_MISSING_ARGUMENTS` /
  `CALC_EXCESS_ARGUMENTS` carry the expected counts, the supplied count
  and missing parameter names. Qualified `Q::g()` targets resolve
  through namespace descent; unresolved targets stay with the
  expression-identifier check. `tests/issue_254_test.py` (8 tests).

- **#265 `expose` accepted in view def bodies.** The shipped grammar
  had dropped the published 2026-05 grammar's `expose` alternative from
  `viewDefinitionBodyItem`, so any view def with an expose body failed
  to parse. `viewDefinitionBodyItem` now carries the alternative, the
  parser is regenerated, and `_visit_view_definition_body_dict`
  mirrors `_visit_view_body_dict`'s expose handling.

- **#266/#267 expose and filter members reach `View.children`.** The
  `Usage.load_from_grammar` body flatten path (already special-casing
  `ViewRenderingMember` since #81) now surfaces `Expose` as
  `ViewExpose` and `ElementFilterMember` as `ViewFilter` model
  children, with typed accessors for membership vs namespace form, the
  qualified name path, the recursive flag, and the filter expression.
  Standalone dump and whole-model round trip verified for membership,
  wildcard `P::*`, recursive `P::**`, and mixed bodies.

- **#268 render member usable.** The #81 render child was a raw
  grammar payload whose `dump()` raised; it is now a proper
  `RenderMember` model wrapper with standalone dump plus
  `rendering_name` / `rendering_path` accessors. The #163
  filter-preserve path no longer duplicates a modeled filter.

- **#269 declared-view rendering.** `as_declared_view_boxes(model,
  view_name)` resolves the view usage through its typing to the view
  def (supertype chain included, so inherited exposes count),
  projects the exposure set (membership expose adds the resolved
  element, `P::*` all members, `P::**` transitively), applies filter
  members, and reads the render member to dispatch on the existing
  walkers (block/tree, state transition, interconnection, action
  flow), with a `ValueError` naming the rendering when none matches.
  `render_declared_view` and the SVG convenience ride alongside; the
  entry points are in the package exports. 42 cases in
  `tests/boxes_view_declared_test.py`.

## 0.110.0 (2026-12-24)

**Fixes #249: round trip drops a prefix metadata feature that carries
assignments (`#Tag { x = 1; }` at package level).**

- **#249 package-level extended usages were silently dropped.** The
  issue's own diagnosis ("the brace form has no `ownedFeatureTyping`")
  was wrong: the parse tree puts `{ x = 1; }` in the *usage body* of the
  member whose `usageExtensionKeyword` carries `#Tag`, and the typing IS
  present. The real drop was in `_visit_usage_element_dict`: its
  `nonOccurrenceUsageElement` branch handled `referenceUsage`,
  `defaultReferenceUsage`, and `attributeUsage` but had no
  `extendedUsage` arm, so every package-level extended usage fell
  through to `None`. The nested-body dispatcher (issue #25) already
  routed `extendedUsage` through `_make_extended_usage_dict`; the
  package-level arm now reuses it. This covers the report's
  assignment-bearing form (`#Tag { x = 1; }` next to a definition,
  reference, attribute, or dependency), plus the typing-only forms
  (`#Tag M1;`, `abstract #M z2;`) the same arm had been dropping.
  Already-working paths (#248's `#Tag dependency A to B;`, #25's
  in-body form) are regression-guarded in `tests/issue_249_test.py`.

## 0.109.1 (2026-12-23)

**Fixes #246, #247, #248 from Valmor F. de Almeida: dependency body
survival, multiplicity flag recovery, prefix metadata on
`dependency`.**

- **#246 dependency members dropped when a definition body had more
  than one member.** `Usage._ensure_body` recovered `Dependency`
  members only when they arrived as the sole item of a definition
  body; any sibling (doc note, usage, or another relationship) evicted
  them. Body items are now captured first and dependency items
  re-emitted into the body afterwards, so the member survives in
  every layout. The doc note named in the report was incidental — the
  trigger is "not the only member of the body".
- **#247 `ordered`/`nonunique` flags dropped on multiplicity parts.**
  `_extract_multiplicity_from_mp` (and its `featureSpecializationPart`
  variant) read the flags only after falling into the bounds chain,
  so `ORDERED`/`NONUNIQUE` keywords silently degraded to `False` and
  vanished on dump whenever no bounds were present. Flags are now read
  before the chain and emitted as a flags-only multiplicity part when
  no bounds exist.
- **#248 prefix metadata lost on `#Tag dependency A to B;`.** The
  dependency rule accepts `prefixMetadataAnnotation*` before the
  keyword, but `_make_dependency_dict` never read them and the grammar
  `Dependency` class had no `prefixMetadata` field, so the tag was
  silently dropped on dump. The visitor now collects each `#`-prefixed
  feature as a `MetadataFeature` (the same shape `_collect_prefix_metadata`
  emits for `#M part def Y;`), `Dependency` gained the field plus
  `#`-prefix rendering before the keyword (mirroring `ReferenceUsage`),
  and `get_definition()` round-trips it. Multi-prefix `#Tag1 #Tag2`
  verified.

Pinned by `tests/issue_246_test.py` (8 tests), `tests/issue_247_test.py`
(6 tests), and `tests/issue_248_test.py` (5 tests); full suite at the
release commit: 3105 passed / 84 skipped.

## 0.109.0 (2026-12-23)

**Enhancement #245 from Valmor F. de Almeida: machine-readable
constraint evaluation reasons (`769f45a`).**

- **#245 structured constraint evaluation reasons.** `ConstraintResult`
  gained an additive `reason` field carrying a stable code on every
  errored (undecidable) constraint and `None` whenever a verdict
  exists (passed/failed): `MISSING_INPUT` (declared feature with no
  bound value — the #232/#243 unbound-feature wording),
  `UNSUPPORTED_EVALUATION` (textual bodies,
  `UnsupportedExpressionError`), `EVALUATION_ERROR` (non-boolean
  results, unknown names, other evaluation failures),
  `NO_RESULT_EXPRESSION` (bodies without a result expression, #227),
  `UNCLASSIFIED` (failure the classifier cannot attribute).
  `check_constraints` now separates `UnsupportedExpressionError` from
  its parent `EvaluationError`, and `ConstraintReport.to_json()`
  carries `reason`. Verdicts and diagnostic messages are unchanged
  (additive-only per the issue contract). Verdict preservation and
  every classification path are pinned in `tests/issue_245_test.py`
  (13 tests, including monkeypatched `UnsupportedExpressionError` and
  foreign-exception failures).

## 0.108.2 (2026-12-23)

**Seven defect reports from Valmor F. de Almeida against 0.108.1 are
fixed (#238–#244), each with a regression test and its negative control
(`3503f03`, `209e6c4`).**

- **#238 false `IMPLICIT_LIBRARY_IMPORT` through a local subtype.**
  `3503f03`. `attribute u : LocalUnit { attribute :>> unitConversion {
  … } }` with `LocalUnit :> MeasurementReferences::DimensionOneUnit`
  warned `('IMPLICIT_LIBRARY_IMPORT', 'conversionFactor')`: the #225
  redefinition chase stopped at the first parent without a same-name
  definition, so the supertype's `conversionFactor` was invisible
  through the local subtype. Fix: the chase in semantic.py now BFSes
  library canonical supertypes (`_library_canonical_supertypes`) with a
  bounded hop budget. Pinned in `tests/issue_238_test.py` (reported
  case + #241 conversion body control).
- **#242 offset-unit comparisons raise TypeError.** `209e6c4`. `value *
  degree_Celsius` (and other offset units: `K`, `dB`) died in
  `_apply_unit` because multiplicative ureg combination of an offset
  unit is invalid; `_apply_unit` now falls back to
  `ureg.Quantity(value, unit)` for real scalars (bool excluded). All
  #228 multiplicative semantics unchanged. Pinned in
  `tests/issue_242_test.py`.
- **#239 quoted unit symbols unfindable.** `209e6c4`. `<'pt'>`
  registered the registry (and its False #231 sentinel) under the
  quoted literal key only, so use-site lookup normalized to `pt` and
  missed it. `_register_unit` now registers every
  `_unit_registry_keys(short_name)` variant (quoted + bare), one
  sentinel per key. #230 normalization untouched. Pinned in
  `tests/issue_239_test.py`.
- **#241 conversion members dropped in one parse form.** `209e6c4`.
  The ANTLR visitor wraps a member from
  `attribute :>> unitConversion { attribute factor = 2.0; }` in an
  AttributeUsage in one form and delivers it bare in the other, so
  `_register_unit` scanned only one shape and the conversion vanished.
  New `_conversion_member_records(usage_node)` walks both shapes;
  `attribute pt[2.0 m] { }` and the plain form now agree (`2.0 meter`).
  Pinned in `tests/issue_241_test.py`.
- **#240 bound occurrence chains.** `209e6c4`. `ref part x : Cell =
  b.c` bound `x` to the occurrence, but `x.n` died "Cannot chain into
  value 'x'". The resolve first-segment branch now follows bindings and
  ns.values bound references, descending the occurrence structure
  through its declared type exactly like the direct chain `b.c.n`.
  Pinned in `tests/issue_240_test.py` (misspelled-member control stays
  flagged).
- **#243 unbound typed attributes called "structures".** `209e6c4`. In
  a `requirement def Check { attribute n : Integer; … }` an unbound `n`
  reported "'n' is a structure, not a value"; it now names the missing
  value: "'n' is an unbound Integer — it has no value in this context"
  (any operator except identity). For one-sided `==` comparisons
  `_apply_identity` reports the same text plus ", so the comparison is
  undecidable" — verdicts unchanged (both-unbound `a == b` stays
  "undecidable"). Binding controls (`bindings={'n': 1}`) pass. Pinned
  in `tests/issue_243_test.py`; `tests/issue_232_test.py` one-sided
  wording follows #243.
- **#244 calc occurrence arguments.** `209e6c4`. `calc def readN { in
  d : Device; return y = d.n; }` with `readN(x)` materialized the part
  argument as a value and failed "'x' is a structure, not a value";
  occurrence-typed `in` parameters now receive the instance (`_Occurrence`)
  and the body navigates `d.n` through it. Pinned in
  `tests/issue_244_test.py` (`readN(x) == 7` and `x.n == 7` both pass).

Also in this release: `library_facts.json` regenerated after the
version bump (`build 0.108.2+f1`, digest a0cf05d3046ab3f1… — same
library content, counts unchanged: 4684 namespaces, 6004 members, 6452
re-exports); README/STATUS version pins refreshed.  Full suite on this
release tree: **3073 passed / 84 skipped / 0 failed.**  Tagged
v0.108.2; published to PyPI.

## 0.108.1 (2026-12-23)

**Issues #236 and #237 are fixed: two scope-chain defects in semantic
resolution.**

- **#236 — mid-chain body scope loses the declared type.** `8620798`.
  `_is_resolved`'s dotted-chain descent stamped only the FIRST segment's
  scope with the usage's declared type (the #213(c) arm), so an
  intermediate usage with its own body (`part assembly : Assembly { part
  display; }`) returned that body scope from `_scope_for_member` — it
  holds `display` but not `Assembly`'s `sensor` and carried no
  `_scope_source_type` — and `satisfy r by device.assembly.sensor` died
  at the `sensor` hop with UNRESOLVED_SATISFY_PART (bodyless control
  resolved clean).  Fix: a body scope reached from a typed segment is
  stamped with the segment's declared type from `found_seg._typed_by_name`
  when unset, mirroring #213(c) — declared-type members stay visible
  alongside the body's own members at every hop.  Pinned in
  `tests/issue_236_test.py` (2-hop + 3-hop body chains, bad-member
  control stays flagged, bodyless control unchanged).
- **#237 — nested redefinition through subsetting loses the enclosing
  scope.** The nested-body walk in `_redefined_declaration_in_enclosing_types`
  consulted only the enclosing usage's DECLARED types
  (`_get_element_types(parent)`). An untyped `snapshot now :> rack`
  declares nothing, so `part :>> pin` inside its body never saw
  `Board::pin` (`UNDEFINED_SYMBOL`), and the same gap let
  `_resolve_feature_by_name` fall back to a same-named import
  (`Lib::board : Other` lent `Other`'s members to a body redefining
  `Rack::slot::board`).  Fix: that branch consults
  `_feature_scope_types(parent, symtab, set(visited), depth + 1)` — the
  helper the body walk uses — with a fresh visited copy (the outer set
  usually marks the parent visited, which would short-circuit the
  helper) and a depth bump; typed parents unchanged.  Pinned in
  `tests/issue_237_test.py` (reported case, import-leak case,
  `snapshot now : Rack :> rack` control, `pxin` misspelling control).
  #215/#216 suites 15/15 still green.

Also in this release: `library_facts.json` regenerated after the version
bump (`build 0.108.1+f1`, digest a0cf05d3046ab3f1…; 4684 namespaces,
6004 members, 6452 re-exports — picks up
`SampledFunctions::interpolateLinear::Linear` and its members);
README/STATUS version pins refreshed.  Full suite on this release tree:
**3051 passed / 84 skipped / 0 failed.**  Tagged v0.108.1; published to
PyPI.

## 0.108.0 (2026-12-23)

**Issue #235 is implemented: the scope of `REQUIREMENT_UNCOVERED`
warnings is now configurable.** `7ca2b71`. `analyze()` /
`SemanticAnalyzer.analyze()` accept `uncovered_scope` (a sequence of
qualified-name prefixes, matched at `::` boundaries — equals-or-nested-
under) and `uncovered_leaf_only` (flag leaf requirements only: no
nested requirement usage beneath them, covered ones included). The
filters touch ONLY the `REQUIREMENT_UNCOVERED` emission — the full
`extract_traceability()` report and the satisfy-or-verify clearing rule
are unchanged, and the default behavior still warns on every
requirement usage. The CLI mirrors the API on `sysmlpy analyze` with
`--uncovered-scope QN` (repeatable, comma-separated values also
accepted) and `--uncovered-leaf-only`. Pinned by hermetic tests in
`tests/issue_235_test.py` (7 tests). Also in this commit: CHANGELOG
gained the missing 0.107.0 / 0.107.1 release entries and STATUS.md was
refreshed (typedby rows name the shipped `Model.resolve_types()`,
header updated to v0.107.1). Full suite on this tree: 3037 passed, 84
skipped, 0 failed. Tagged v0.108.0.

## 0.107.1 (2026-12-23)

**Issue #221 is fixed: a bare leaf reference that matches a library bare
type name no longer short-circuits the inherited-element route.**
`1c275bc`. When a subsetting/typing target's qualified prefix does not
resolve in the model under analysis, `_is_resolved` and
`_check_feature_specialization` now require `_model_prefix_resolves` for
the bare-leaf fallback, so a local attribute hiding an unresolved
qualified target is no longer accepted just because its last segment
coincides with a library type (`find_defining_type_for_feature` must not
treat the LIBRARY bare-name hit as final for the
`annotatedElement.owner` route). Pinned by hermetic regression tests in
`tests/issue_221_test.py`; negative-control reproducers still flag.

Full suite: 3030 passed, 84 skipped, 0 failed on this release tree.
Tagged v0.107.1; published to PyPI.

## 0.107.0 (2026-12-22)

**Sixteen defect reports (#218–#233, `dealmeidavf`) closed with a
regression test per report (hermetic, negative controls preserved), plus
the Goal F6 simulator semantics change from TODO.md.** Four commit
families:

- **#218, #219, #220, #225, #226 (semantic.py, `13fe9e7`):**
  #218 — separate unnamed connections no longer raise false
  DUPLICATE_NAME for their connection ends;
  #219 — quantities re-exported by the ISQ library subset without
  triggering INCOMPATIBLE_SUBSETTING;
  #220 — an imported attribute subsetting target is no longer
  INCOMPATIBLE_SUBSETTING;
  #225 — a reference inside a redefined library feature is no longer a
  false IMPLICIT_LIBRARY_IMPORT;
  #226 — IMPLICIT_LIBRARY_IMPORT suggestions are limited to imports
  that actually parse (the "library type without import" fix).

- **#222, #223, #224 (traceability.py + semantic.py, `2e293a3`):**
  #222 — `satisfy` members nested in requirement bodies are visited, so
  `spec::r` does not come back uncovered just because it was satisfied
  inside its container; #223 — satisfy targets inside requirement bodies
  resolve in scope and are validated; #224 — a part *name* used as a
  satisfy target is resolved to a defined usage before it is counted, so
  it no longer appears in requirement coverage as a fake requirement.

- **#227–#233 (evaluator.py, `fbcdbb7`):**
  #227 — `check_constraints()` evaluates the constraint body again
  instead of taking an attribute initializer as the result;
  #228 — comparisons against inline quantities
  (`x > 3 [StandardConstraintUnitsClasses::s]`) evaluate;
  #229 — values declared on analysis features are honored by
  `check_constraints()`;
  #230 — quoted SI unit names parse and bind;
  #231 — a model-defined unit no longer silently resolves to an
  unrelated Pint unit;
  #232 — equality of two unbound integer attributes is undecidable
  rather than a false False;
  #233 — conditional OR returns True when the left operand is false and
  the right is true (the visitor used a chain shape where And/Equality/
  Relational carry `operation` but Or/Xor/Implies + ConditionalExpression
  carry PAIRED lists; the `??` NullCoalescing text fallback is a known
  open gap, not fixed here).

- **Goal F6 (sim.py, `7ce6d1d`):** event and time-trigger dispatch fans
  out to *every co-active region* of a state machine (per-region event
  copies, first guard-true transition per leaf, guard evaluation before
  the event is consumed, per-region refusals recorded in the StepRecord,
  `_all_active_leaves()` skips leaves that re-read their state) and
  completion transitions are selected per region before event
  transitions.

Each fix is pinned by a hermetic regression test
(`tests/issue_2{18..33}_test.py`, `tests/sim_test.py`); every negative
control the reporter supplied still errors. #221 was closed with this
wave and reopened as still-red during the release run of v0.107.0; it is
fixed in 0.107.1 above. #233 was reported again as #234 (byte-identical
model) and closed as a duplicate of #233.

Tagged v0.107.0; published to PyPI.

## 0.106.34 (2026-12-22)

**Issues 212-217: the five reporter defects from the 0.106.33 wave are
fixed.** (`dealmeidavf`, reports 212-217.) Each fix is pinned by new
hermetic regression tests using the reported model as the case, and every
negative control the reporter supplied still errors: no fix loosened
resolution.

- **#212 (semantic/locale, `ea03b6d`):** ordinary comments preserve their
  locale clauses through load and dump instead of defaulting the language.
  9 regression tests.
- **#213 (semantic.py, `4bc9c0d`):** valid feature chains in `satisfy`
  members (`P::spec`, `P::spec::r`, `device.sensor`) no longer false-flag
  `UNRESOLVED_SATISFY_PART`; `_resolve_in_enclosing_scopes` walks ancestor
  scope paths as longest-first suffix chains instead of consulting bogus
  root-UUID paths, and misspelled or undefined members still flag. 10
  regression tests.
- **#214-#216 (semantic.py, `15c5091`):** members of recursive membership
  imports resolve inside `analyze()` (`isRecursive` no longer ignored in
  `_resolve_membership_import`); types inherited through nested part
  redefinitions resolve, a redefined feature beats a same-named imported
  member, and misspellings still diagnose. 24 regression tests across
  three files.
- **#217 (grammar/classes.py, `f777fb8`):** `dump()` of a model whose
  source contained `private import Lib::**;` now re-emits `Lib::**`
  instead of silently downgrading to `Lib::*` and making the nested member
  disappear on reload; reload keeps the recursive flag (stable
  dump→parse→dump), and the namespace-import form keeps its own
  `Lib::*::**` spelling. 10 regression tests.

Full suite: 2979 passed, 84 skipped, 0 failed on this release tree.

## 0.106.33 (2026-12-22)

**Issues 202-211: eleven reporter reports replicated and fixed.** New
hermetic regression tests pin every fix with the reporting model as the
case (`tests/issue_202_test.py` ... `tests/issue_211_test.py`; #210 is a
byte-identical duplicate of #208).

- **#202-#205 (semantic.py, `f18d487`):** missing member types on
  redefined allocation ends diagnose once instead of twice
  (`ALLOCATION_END_TYPE_UNRESOLVED` deduplicated); part subitems and
  nested view targets resolve through implied library bases
  (`parts::Part`, `views::View::RenderedUsage`); connection participants
  type as `Links::Link` through `Connections::Connection` lineage with
  misspells still `UNDEFINED_SYMBOL`. 11 regression tests.
- **#206 (antlr_visitor.py, `a783fc1`):** action-usage value parts
  (bindings `action x = y;` and defaults `action x default y;`) declared
  inside part definitions keep their assignments — the declaration
  walker previously dropped them from `part def` bodies; dump is
  idempotent and the standalone action-def path is unchanged. 6 tests.
- **#207, #208 (evaluator.py, `a783fc1`):** dotted chains through typed
  features (`feature.nestedAttr`) evaluate in type-test expressions via
  the chain-terminal type walk; `this` resolves inside constraint
  expressions on concrete parts (`this.n`, with `this.missing` still
  unevaluable). 10 tests.
- **#209, #211 (evaluator.py, traceability.py, `1dcffc2`):** equality
  operands under the identity operators (`==`, `!=`, `===`, `!==`) keep
  their occurrence instance node when the plain evaluation raises
  "is a structure, not a value", so two references to the same instance
  compare by identity (reference aliases chased through the model; `===`
  on plain values still unsupported; non-identity operators keep the
  original raise); requirement-typed connection ends (formal ends via
  the `OccurrenceUsagePrefix -> BasicUsagePrefix -> RefPrefix` chain)
  drop out of requirement coverage, while anonymous non-end usages keep
  their synthetic-ordinal attribution from issue #158. 10 tests.

**Session magics (PLAN-gaps phase 2b, gaps 8 and 9, `75d25b2`):**
`%sysml_export` serializes the session model to JSON and `%sysml_eval`
evaluates an expression against the session model, with hermetic tests
covering dump round-trips and evaluation.

**REST client conformance (audit findings 1-7, `840a1de`):** request
shapes of the canonical OMG Systems Modeling API client conform to the
official OpenAPI document (patch semantics, header casing, element/commit
payload envelopes), no behavioral change outside the audited surface.

Full suite at this release: **2926 passed / 84 skipped / 0 failed.**

## 0.106.32 (2026-12-22)

**Issue 187 fix: `get_value()` resolves references defined in `library=`
sources.** Library packages parsed from `library=` roots now merge into
the runtime model namespace at `loads()` time (reusing the issue 198
multi-file merge machinery, flagged `is_library_namespace`), so
evaluation-time name resolution sees library-defined elements instead of
returning the bare reference name. Import validation from issue 185 is
unchanged; `dump()` carries the merged namespace exactly once. 12
hermetic regression tests (reporter case verbatim, constraint
expressions, duplicate-package guard, idempotency). Suite 2848 passed /
82 skipped / 0 failed.

## 0.106.31 (2026-12-22)

**SysML v2 REST API client (PLAN-gaps phase 3a, gap 3).** Canonical OMG
Systems Modeling API & Services v1.0 surface, stdlib-only
(`src/sysmlpy/api.py`): nested `/projects/{p}/{branches,tags,commits,
queries}` topology, commit-scoped elements/roots/relationships/
projectUsage with `DataVersion` changes, POST query-results with criteria,
bearer auth from `SYSML_API_TOKEN`, typed errors, env-var configuration.
Canonical EJSON to interchange bridge (`elements_to_interchange`) so
fetched elements render through `from_interchange`. 34 endpoint tests
against an in-process `127.0.0.1` `http.server` mock, no live network.

**Repository-backed magics (PLAN-gaps phase 3b, gap 6).** Four new line
magics over the REST client via a separate command layer
(`src/sysmlpy/repo_commands.py`, the existing `%%publish` helper is
untouched): `%sysml_publish` resolves-or-creates project and branch then
`commit_elements`; `%sysml_load` chains `get_elements` +
`elements_to_interchange` + `from_interchange` and rebinds the session
model (`-d` derives the qualified name + declared short name only, a
documented limit); `%sysml_projects`; `%sysml_repo` sets/prints the API
base path (`ISYSML_API_BASE_PATH` → `SYSML_API_BASE` → `localhost:9000`,
session-persistent). 53 tests (`tests/gap6_repo_magics_test.py`), all
mock-only. IPython absent in CI: the four magics re-use the existing
import-guard skip pattern.

**XMI interchange, import and export (PLAN-gaps phase 4, gaps 1/2,
umlmeta-first per the pinned directive).** New stdlib-only reader
(`src/sysmlpy/xmi_io.py`) in the style of `umlmeta.xmi21.py`: XMI 2.0
envelope, SysML v2 / KerML 20250201 namespaces, `xmi:id == elementId`,
owning membership, `ownedRelationship` wrappers, declared name/short
name, namespace imports, feature typing, subclassification, cross-file
`href` references (percent-encoded) and local-id references; unresolved
external targets become `ExternalRef` entries. New writer
(`src/sysmlpy/xmi_write.py`): pilot-shaped export from an `XMIModel` or
the object tree, deterministic ids (the element's own `elementId` for
XMI-sourced content, UUIDv5 from qualified name + metaclass for textual
models), `write_xmi_files` keeps resource basenames so hrefs keep
resolving, and `xmi_signature` gives the order-insensitive digest used as
the round-trip gate. Gate (pilot `SysML-v2-Release`, EPL-2.0, files not
committed): imported `Attributes.sysmlx`/`Parts.sysmlx` member and import
signatures equal `loads()` of the textual twins; round-trip
XMI → model → XMI signatures equal on the same pair. Documented
degradations in both module docstrings (skeleton-less kinds, re-emission
of flags/literals, Documentation placement). 36 tests
(`tests/gap4_xmi_import_test.py`, `tests/gap4b_xmi_export_test.py`
fixtures hand-authored, hermetic, no network), suite 2836 passed.

## 0.106.30 (2026-12-22)

**Model evaluation with instance materialization (PLAN-gaps phase 1b, gap 4).**
`evaluate_expression` resolved only constants; feature chains like
`Vehicle::a.m0` raised `UnknownNameError`. A definition-graph to
instance-graph materializer with default bindings now feeds the
evaluator: nested chains, redefined defaults (`:>>` wins over inherited),
multiplicity-1 selection (value when exactly 1, `EvaluationError` on
`[4..4]` and on 0). 24 regression tests (`tests/gap4_evaluation_test.py`),
suite 2672 passed.

**KerML notation travels the Model pipeline (PLAN-gaps phase 1c, gap 7).**
KerML text parsed but `loads()` rejected it before namespace tables,
`analyze()` or evaluation ran. `sysmlpy/kerml/bridge.py` normalizes
declaration heads (class/struct -> part def, datatype -> attribute def,
feature -> attribute) with bodies byte-for-byte intact, applied by
`loads()` only after `SysMLSyntaxError`, so SysML paths are untouched;
KerML classifiers type part usages. 14 regression tests
(`tests/gap7_kerml_pipeline_test.py`). Known limit: direction-keyword-named
KerML features need identifier quoting.

**Standard kerml-namespaced interchange JSON (PLAN-gaps phase 2a, gap 5).**
`to_interchange` now emits the standard shape (`kerml:`-namespaced `@type`,
UUID elementIds, membership-by-reference); `from_interchange` detects the
standard shape and falls back to the private vocabulary, so old documents
still import unchanged and the legacy round-trip tests pass untouched.
`reconcile_ids`, repeat-export byte identity and profile resolution
covered. 21 regression tests (`tests/gap5_interchange_standard_test.py`),
suite 2672 passed before this file, 2714 passed with it.

* **#199: function-body binders scope their own names.** The selection
  body's `in candidateX;` binders were never registered as a scope, the
  keyword itself tokenized as a reference to the enclosing scope, and the
  uses were deduped away with the binder declaration.
  `ExpressionIdentifierCollector` now extracts expression-body binders,
  registers them as scope members and drops declaration occurrences, so
  `ControlFunctions::select` resolves locally, real typos and
  out-of-body leaks are still reported, and the latent
  `in`-as-reference defect is gone.

**Library namespace tables completed for names a model cannot surface, and
inline function-body binders are scoped.** Full suite: 2655 passed, 81
skipped, 0 failed (HEAD baseline, same checkout: 2648 passed, 81 skipped,
4 failed) — the four red tests plus three new ones, no new failures.
Regression tests `tests/issue_199_test.py` (5), `tests/issue_200_test.py` (3),
`tests/issue_201_test.py` (3).

* **#200: `alias X for Y;` members reach the model-backed table.**
  `SymbolTable.build_from_model` emits no symbol for an alias declaration, so
  `ISQSpaceTime` held 112 names against the facts index's 137 and a
  `private import ISQSpaceTime::*;` reported `TimeValue` as an implicit
  library import. `library_namespace_table` now keeps the model-built table
  (it carries real element structure) and completes it from the facts index
  via the new `_supplement_from_facts`, which merges missing declarations,
  short names, and public re-exports without replacing anything the model
  already knows. `SI` goes 512 → 911 names, `ISQSpaceTime` 112 → 137.
* **#201: `KerML::*` exposes what `KerML` re-exports.** `_kerml_table_walk`
  registered a `.kerml` package's own declarations and child packages but
  never followed its `public import` edges, so `KerML` held 3 entries
  (`Core`, `Kernel`, `Root`) and no imported symbols; `Element` and `Feature`
  were reported unresolved even though every library namespace imports them.
  The same completion pass adds the facts index's re-exports to
  `_imported_symbols` with `public` visibility, and it runs on cache hits too,
  so the result no longer depends on which entry point built the table first.
* **#199: predicate input binders are a local scope.**
  `values->ControlFunctions::select { in candidateX; candidateX > 0 }`
  survives the round-trip dump as expression text, and the resolver tokenized
  the binder declaration and its uses as references to the enclosing scope,
  reporting `candidateX` as unresolved. `_expression_reference_names` now
  detects the inline function bodies in that text
  (`_expression_body_binders`), removes their `in`/`out`/`inout` declarations
  before tokenizing (`_without_binder_declarations`, which keeps a declared
  type so `in candidateY : TypoType;` still reports `TypoType`), and discards
  references headed by a body binder, so navigation off a binder
  (`candidateX.mass`) stays local while a name bound in one body is still
  reported outside it. Three new tests pin each edge.

## 0.106.29 (2026-12-21)

**Issue sweep: 42 reporter-confirmed defects fixed across the model loaders,
identity layer, and multi-file project merge.** Full suite: 2627 passed,
81 skipped, rc=0. Per-issue regression tests `tests/issue_154_test.py` …
`tests/issue_198_test.py` (45 new test files, ~150 tests). All fixes below
were commented on their issues; summaries here:

* **#193: `inout` parameters now surface.** `_extract_parameter_from_non_occurrence`
  tested only `isIn`/`isOut`; an `inout` parameter vanished from both lists.
  Inout params now append to BOTH `action_inputs` and `action_outputs`, and a
  new ordered `Action.action_parameters` view lists all params in declaration
  order with their direction.
* **#195: control-flow nodes have `parent`.** `fork`/`join`/`merge`/`decide`/
  `terminate` are grammar views reused as Action children; the extractor now
  grafts `parent = self` and `_ControlFlowNodeView` gained a class-level
  default, so up-walking and `stable_ids()` cover them.
* **#196: `stable_ids()` covers state transitions.** The ID walker visited
  only `children`; it now also enumerates `el._search_extras()` with a
  `transitions:<index>` path segment, so `t.stable_id == ids[t]` and is
  stable across reparses.
* **#197: distinct IDs for same-name unnamed references.** The fallback ID
  hash omitted the same-name-sibling occurrence index that the QN-registry
  branch used; it now appends `|#n`, matching the documented sibling
  handling.
* **#198: `load_files()` merge fixes parentage.** Both package-merge
  branches appended without rewriting `parent`; merged packages and moved
  members now point at the merged model/package.
* **#163, #188–#190, #194: body-member loading gap fixed end-to-end.**
  `view v;` in action/state/verification/calc definition bodies, `action
  run : Test;` in verification definitions, `attribute x;` in state/calc
  definitions, and calc usages in action/part bodies now all land in
  `children` with parents set. Ordered-annotation machinery keeps
  annotations after view-body rebuilds.
* **#154–#171, #173–#184 (dealmeidavf batch):** value-part parsing,
  annotation ordering, definition-body member dispatch, and related loader
  defects; each has a reporter-reproducer regression test.
* **#185–#187 (stefstap batch):** `loads(..., library=)` now threads the
  path to the semantic analyzer (directory → LibrarySymbolIndex scan);
  `require`/`assume` constraints populate `req_constraints`/`assume_constraints`
  and round-trip; `FeatureReferenceExpression.get_value()` resolves
  referenced names against the model, and `LiteralBoolean` yields Python
  `bool`.
* **#157:** now permanently covered by `tests/issue_157_test.py`.

Regenerated LOC history plot (164,243 LOC, 864 commits).

## 0.106.28 (2026-12-21)

**#157: qualified library members of `Items::Item` and `Parts::Part` resolve.**
Parsed `ItemDefinition`/`PartDefinition` visitor dicts store their members under
`definition.body`, but `library_facts._walk_body()` looked only for `body` or
`completion` directly on the container node. The bundled library index therefore
had empty member maps for `Items::Item` and `Parts::Part`, so fully qualified
redefinition targets (`Items::Item::subparts`, `Parts::Part::ownedPorts`,
`Items::Item::subitems`) were reported `UNDEFINED_SYMBOL` even though the bundled
standard library declares each one. `_walk_body()` now follows `definition.body`
when the outer node carries none, and the regenerated `library_facts.json`
indexes those members. Bare-name controls (`badSubparts`/`badOwnedPorts`/
`badSubitems`) still report. Regression: `tests/issue_157_test.py`.

## 0.106.27 (2026-12-21)

**Regression fix for #82/#144 semantics introduced in 0.106.26.** The #152
segment-by-segment dotted resolution let a qualified STANDARD-LIBRARY
reference (`KerML::Root::Namespace`) be answered by a same-leaf user
definition (`item def Namespace`), so `n.typo` against a library-typed
`n` resolved through the local shadow and the misspelling went unreported
(also `t.typo` where a package-level `attribute typo;` shadowed the
receiver's type members). `_lookup_type_definition` now refuses a
qualified model key when the name is a known library element
(`_library_name_in_facts`), and the dotted-resolution loop in `_is_resolved`
looks each segment up in the previous segment's own scope only
(`scope._symbols`, never the parent-walking `lookup()`), falling back to
`_library_type_members`/`_library_member_types` only on scopes tagged with
`_scope_source_type` by `_scope_for_typed_element`. Full suite:
2495 passed, 80 skipped, rc=0.

## 0.106.26 (2026-12-21)

**#148: a definition and a usage may share a name.** `SymbolTable.register`
treated every second registration of a name as a duplicate; KerML
`Membership::isDistinguishableFrom` allows `action def A` next to
`perform action A` because definition and usage metaclasses never conform
to each other. New `_names_distinguishable()` discriminates on the
grammar keyword (`" def"` suffix), and `register` now compares against every
prior occupant so two same-kind members (`action def A;` twice, or two
`perform action A;`) still report `DUPLICATE_NAME`. Regression:
`tests/issue_148_test.py`.

**#149: qualified satisfy/verify references attached to the wrong requirement.**
`extract_traceability` keyed traces by short name, so `A::r` and `B::r`
collided and the reported coverage depended on declaration order. New
`declared_qnames` collects declared requirement qualifications and
`_lookup_trace` prefers an exact qualified match, then the last segment,
then the full reference. `assert satisfy A::r` now lands on `A::r` and
`verify B::r` on `B::r` regardless of order. Regression:
`tests/issue_149_test.py`.

**#150: plain attributes inside `action def` bodies were invisible.** The
`NonOccurrenceUsageMember` dispatch sent `AttributeUsage` to the parameter
extractor, which looked one level too shallow for `usage.declaration`, so
`attribute sampleX : T;` never entered the action's children:
`find("sampleX")` missed it and the model dump dropped it. New
`_extract_plain_attribute_from_non_occurrence()` handles undirected
attribute usages. Regression: `tests/issue_150_test.py`.

**#151: `verify` of a non-requirement was silently accepted.** `verify x;`
where `x` is a part produced no diagnostic and `extract_traceability`
invented a `RequirementTrace` for it. The verify check now requires the
target to resolve to `RequirementDefinition`/`RequirementUsage` and reports
`INVALID_VERIFY_TARGET` otherwise, and pass 3 no longer fabricates traces
for unresolved verify targets. Regression: `tests/issue_151_test.py`.

**#152: dotted feature chains in `assert satisfy ... by` failed to resolve.**
`_is_resolved` handled direct, inherited and `::`-qualified names but not a
dotted chain, so `by d.sensor` reported `UNRESOLVED_SATISFY_PART` even when
`d : Device` declares `part sensor`. The resolver now descends the chain
segment by segment through `_scope_for_member` / `_scope_for_typed_element`.
Regression: `tests/issue_152_test.py`.

**#153: qualified subsetting targets were false-flagged and diagnostics
duplicated.** The subsetting walk visited each definition twice (under both
`P::R` and `R` keys), emitting the same finding twice, and a qualified target
like `Q::sizeX` was reduced to its leaf before lookup, so a valid
package-member reference reported `INCOMPATIBLE_SUBSETTING`. The walk now
dedupes on `id(element)`, and qualified targets resolve through the model
member scopes (new `_model_member`), the definition index at every split
point, and the library member tables before the leaf-only fallback.
Regression: `tests/issue_153_test.py`.

## 0.106.25 (2026-12-20)

**#146: redefinition of an attribute declared by a `requirement def`.**
`RequirementBody` stores its members in `items` (wrapper objects carrying
the member in `child`), not `children`, so `SymbolTable._extract_features()`
returned an empty set for `requirement def R { attribute a; }` and
`requirement r : R { attribute :>> a; }` reported `UNDEFINED_SYMBOL a`.
`_extract_features()` now falls back to `body.items` when `children` is
absent (also covers `CaseBody`/`InterfaceBody`). Regression:
`tests/issue_146_test.py`.

**#147: qualified subsetting target into a standard-library package.**
`attribute x :> ISQBase::length;` tripped
`INCOMPATIBLE_FEATURE_CHAIN` because the chaining check only exempted
prefixes findable via `symtab.lookup`, which misses library namespaces.
New `_qualified_name_targets_library_namespace()` detects ``::`` prefixes
that are library namespaces in `library_facts` (namespace entries carry
`members`/`children`/`reexports`; leaf members have no entry) and exempts
them the same way. Regression: `tests/issue_147_test.py`.

## 0.106.24 (2026-12-20)

**#139/#140 (same defect, reported twice): redefinition of a member shadowed
by a same-named package-level definition.**  In `connection def B :> A {
flow :>> f { ... } }` with `private import P::*`, name lookup for the
redefinition target `f` hit the imported package-level `flow f` instead of
`A::f`, so `end x :>> baseSrc` inside the body reported
`UNDEFINED_SYMBOL baseSrc` (false positive) while `otherDst` from the wrong
flow passed (false negative).  `_feature_scope_members()` now prefers the
supertype-lineage declaration (`_redefined_declaration()`, KerML 7.3.4.5)
over the scope hit for `_redefined_refs`.  Regression: `tests/issue_139_test.py`.
Also regenerated `src/sysmlpy/library_facts.json` for the 0.106.23 version
bump (597 namespaces / 4742 members / 6478 re-exports), which un-breaks
`tests/library_facts_test.py` on CI.

## 0.106.23 (2026-12-20)

**Second issue sweep (#138, #142, #144) from the same external reporter:
nested usages are now real model elements, control-flow nodes are findable by
name, and parenthesised cast chains resolve.**

- **#138 — `find()` and traceability missed usages nested in behaviour
  bodies.**  Two paths dropped them.  `Action._process_nested_usage()` built a
  model element only for grammar members whose class name contained *Action*
  and discarded everything else, so `requirement r1;` inside an action body
  was parsed and never became an element; the dispatch is now an explicit
  `_nested_usage_class()` map covering action, state, calculation, constraint,
  requirement and attribute members.  `State._extract_entry_action()`,
  `_extract_exit_action()` and `_extract_do_action()` parked the grammar node
  in `entry_actions`/`exit_actions`/`do_actions` without building anything, so
  `do action run { requirement r2; }` left `State.children` empty and `run`
  and `r2` were unreachable; they now load the performed action through
  `_attach_performed_action()` and append it to `children`.  The grammar nodes
  stay in their lists, so `dump()` still emits each member once.
- **#142 — control-flow nodes matched neither `find(name)` nor
  `find(sysml_type=...)`.**  `fork f;`, `join j;`, `merge me;` and `decide d;`
  were kept as grammar objects in `Action.children` (so `traverse()` saw them)
  but carried the name in `declared_name` and no `sysml_type` at all;
  `terminate stop;` did not even reach `children` because `TerminateNode` was
  missing from `_extract_nested_action`'s control-flow tuple.  `IfNode`,
  `WhileLoopNode`, `ForLoopNode` and `TerminateNode` now share a
  `_ControlFlowNodeView` base that resolves `name` through the declaration
  chain and reports `sysml_type` from the node keyword.
- **#144 — parenthesised cast chains were not resolved or checked.**  The
  single `_PARENTHESIZED_CHAIN` pattern could not tell an inner cast's `)`
  from the outer chain's, so `((t as Tag) as Tag).code` never resolved and
  `(t as Tag).typo` went unreported.  Replaced by depth-aware
  `_matching_paren()` / `_strip_outer_parens()` / `_top_level_as_split()` with
  a qualified-name-only `_CAST_TYPE_RE`, so conditional and nested casts both
  resolve while real typos still report `UNRESOLVED_EXPRESSION_IDENTIFIER`.

Regressions: `tests/issue_138_test.py`, `tests/issue_142_test.py`,
`tests/issue_144_test.py`.  Full suite: 2451 passed, 80 skipped.

## 0.106.22 (2026-12-20)

**Issue sweep: nine reports (#128–#137) fixed, each with a regression file,
plus a library-resolution rewrite driven by cross-checking against OpenSysML
and the reference implementation.**

- **#128 — `ActionUsage` typing dropped.**  `ReferenceCollector._extract_from_grammar()`
  drilled a fixed grammar path (`usage.declaration.declaration.specialization`)
  that describes an attribute or a part, so an action's typing was invisible and
  the action resolved to no definition.  The drill now falls back to a generic
  `_typing_name_of` walk whenever it yields nothing.
- **#129 — `use case` members lost in three places.**  The visitor had no
  `includeUseCaseUsage` branch, the loader no `UseCaseUsage` branch, and
  `PackageMember` emitted `"prefix": None` where the dumper expected a member
  prefix.  All three are fixed; the member survives a round trip.
- **#130 — requirement attributes vanished.**  `requirement def R { attribute x; }`
  loaded with an empty `children` list, so the member was unreachable and
  `dump()` dropped it.  The loader now populates `children` *and*
  `req_attributes`, and `dump()` prefers `children` so the member appears once.
- **#131 — short package names resolved to the wrong definition.**  `package <A>
  Alpha` declares `A::Box`, but a written `A::Box` fell through to a leaf-name
  match and picked whichever `Box` was registered first.  Five coordinated
  changes: a namespace short-name map, a writer in `_register_element_scope`,
  `_resolve_namespace_alias()`, a qualified-first branch in
  `_lookup_type_definition`, and `resolve_definition_key()` applied to the
  current type before the leaf fallback.
- **#133 — calculation `return` evaluated as a member.**  `calc def C { attribute
  x = 1; return y = 2; }` evaluated to `1`: the `ReturnParameterMember` grammar
  form was dropped, so the evaluator fell back to the last member expression.
  The evaluator now keeps the return member (`_return_reference_name()`), and
  the calculation evaluates to `2` with the `return` written first or last.
- **#134 — two-step access through a library feature stopped after one hop.**
  Library member lookup answered "does this feature exist", not "what is its
  declared type", so `n.ownedMember.owner` had no type to navigate from.
  The tables now carry the declared type.
- **#135 — inherited `annotatedElement` unresolved in a metadata definition.**
  A `metadata def` implicitly specializes `SysML::MetadataItem` (SysML 2.0
  §7.27.2), which reaches `KerML::Metaobject::annotatedElement : Element[1..*]`,
  but no supertype was recorded and library declarations never enter the model
  index, so `annotatedElement.owner` stopped after the first step (and the bare
  name was reported as an implicit library import).  The implicit supertype is
  now indexed, the feature scope of a definition includes the definition itself,
  and a lineage miss falls through to the library's own supertype chain.
- **#136 — `:>> name : Type` lost one of its two facts.**  A reference carries
  the feature it redefines and its declared type independently; the loader
  collapsed them, so `dump()` emitted the member without `:>>`.  Both are kept
  (`_redefined_by_name` / `_typed_by_name`), and `Reference.dump()` serializes
  from the grammar when one is present.
- **#137 — member access on a library type unresolved.**  `in n : KerML::Root::Namespace;
  n.owner` reported an unresolved identifier because the standard library's
  members are not model elements.  Library member/supertype tables now answer
  for them, a local definition still shadows the library one, and typos are
  still reported.
- **Library resolution: re-exports and relative names.**  `library_facts.json`
  is regenerated with `LibraryPackage`/`Namespace` treated as member-bearing,
  imports resolved relative to their enclosing package, and recursive
  re-exports expanded under the *resolved source* namespace.  The analyzer
  canonicalizes a written library name to the namespace that declares it
  (`SysML::ActionDefinition` → `SysML::Systems::ActionDefinition`) and falls
  back to the single declarer of a leaf name, so member and supertype reads
  are keyed on declarations rather than on the spelling a model happens to use.
- **`DUPLICATE_NAME` on redefinitions.**  A metadata definition may give one
  inherited feature two types; scope registration now treats two redefinitions
  of the same inherited name as alternatives rather than a clash.
- **Cross-check harness against independent implementations.**  `scripts/crosscheck.py`
  runs a model through sysmlpy, OpenSysML (`-validate`) and the OMG reference
  implementation's Jupyter kernel, reduces each to one verdict per file and reports
  disagreements; `tests/reference_crosscheck_test.py` pins the measured verdicts in
  `tests/fixtures/reference_crosscheck/expectations.json` so sysmlpy, OpenSysML and
  the reference cannot change their answer unnoticed. Every divergence must carry a
  reason, and an entry whose backends now agree fails as stale. The reference kernel
  is driven head-less (one per case directory, so multi-file resolution is
  exercised) and skips when the kernel, `jupyter_client` or its API service is
  absent. Two divergences are recorded: an action typed by a use case is accepted
  here and rejected by both others (`i129ctl`, a sysmlpy gap), and `return z` over an
  attribute `z` draws a duplicate-member warning from the reference alone (`i133b`).
  See [docs/crosscheck.md](crosscheck.md).
- **Regressions caught before release.**  Three behaviours broke under the new
  reference and library code and are fixed here: `Reference.dump()` no longer
  assumes a grammar (a reference built in code has none), a bare `:>> X`
  without an explicit type keeps the redefined feature as its typing, and an
  enclosing element no longer re-reports the identifiers of a nested member
  that is modeled as its own child (#60) — the single finding is now owned by
  the member that declares the initializer.

## 0.106.21 (2026-12-20)

**Issue sweep: eight reports (#120–#127) fixed, each with a regression file.**

- **#120 — `individual` lost from requirement definitions.**  The visitor read
  `basicDefinitionPrefix` only, but `individual` sits on the enclosing
  `occurrenceDefinitionPrefix` (SysML v2 §7.9.4).  `_get_occurrence_definition_prefix()`
  in `antlr_visitor.py` now also reports `isIndividual`.  The same issue
  exposed a *serializer* defect: `OccurrenceDefinitionPrefix.dump()` hoisted
  the `#M` metadata annotation ahead of `abstract`/`variation`/`individual`,
  and the grammar only accepts `#M` last — every element combining a metadata
  annotation with a keyword prefix re-dumped to text that did not parse.
  `tests/issue_120_test.py` gates the matrix.
- **#121 — `Transition.effect` always `None`.**  `_extract_effect()` in
  `usage.py` tested `hasattr(effect_member.children, "declaration")` on the
  *list* of children, so the branch never fired; it now unwraps the list and
  falls back to the member itself.
- **#122 — `doc` was `None` for state and action bodies while `dump()` kept the
  comment.**  `State.load_from_grammar()` and `Action.load_from_grammar()` hand-roll
  their body dispatch and had no `Documentation`/`CommentSysML` arm; `Action.__init__`
  also never initialised `doc`.  Both arms added, `self.doc = None` set.
- **#123 — `verify` members inside a verification objective were never
  resolved.**  `semantic.py` only scanned `subject`; it now walks the objective
  body for `VerifyRequirementUsage` references.
- **#124 — `verified_requirements` empty for `verify requirement X;`.**  That
  spelling carries its reference in a nested `declaredName`, not in `ors`.  A
  shared `_verify_usage_reference()` walks the declaration instead.
- **#125 — model-level accessors were always empty.**  A `Model`'s only direct
  children are `Package`s, so `model.requirements`, `model.parts`, … filtered
  nothing but packages.  `Model._children_of_type()` now descends one package
  level for non-`package` kinds, and `verifications` exists for the first time.
- **#126 — search and traversal inconsistencies (items 1–3).**  `find_one()`
  accepts `type=` again (with a `DeprecationWarning` pointing at
  `sysml_type=`), `traverse()` rejects a callback of the wrong arity instead
  of failing inside the walk, and `Transition` is now a `Searchable` reachable
  through a new `_search_extras()` hook that `find`, `find_all` and `traverse`
  all honour.  Item 4 (a node's `children` being scalar rather than a list) is
  *not* fixed: the obvious `ChildList` subclass breaks
  `Package.load_from_grammar`'s `children.__class__.__name__` dispatch and
  silently drops model text, so it needs a loader-boundary normalisation pass
  rather than a type alias.
- **#127 — `frame concern` dropped from requirement bodies and dumps.**  The
  visitor had an explicit `# Check for framedConcernMember (skip for now)` arm
  and the grammar module had no `FramedConcernMember` class; both now exist and
  `Requirement.dump()` re-emits the captured `frame concern …;` text.

## 0.106.20 (2026-12-20)

**`actor` and `stakeholder` survive a round trip through requirement bodies
(issue #118).**

- `requirement def R { actor e : Person; ... }` and
  `requirement r : RD { stakeholder boss : Person; ... }` both lost those
  members on load: `_visit_requirement_body_item_dict()` carried
  `# Check for actorMember (skip for now)` arms, so the visitor emitted no
  `RequirementBodyItem` for them.  Issue #105 fixed only the *case*-body
  path (`use case def`), which runs through a different rule.
- The grammar module had no `StakeholderMember` / `StakeholderUsage` classes
  at all, even though `RequirementBodyItem.__init__` already dispatched on
  the name — a stakeholder-bearing body would have raised `NameError` rather
  than dropping the member.  Both classes now exist and mirror the actor
  pair.
- `usage.Stakeholder` is the public model element (`sysml_type =
  'stakeholder'`), the counterpart of `Actor`; it keeps the
  `StakeholderUsage` wrapper in `self.grammar` so `dump()` re-emits the
  `stakeholder` keyword.  Both `Requirement.load_from_grammar()` and the
  shared `_load_body_members()` dispatch now build it.
- `stakeholder` is legal *only* in a requirement body: the SysML v2 pilot
  grammar lists `stakeholderMember` among `requirementBodyItem` and not
  among `caseBodyItem`.  So there is no use-case-side fix to make; a
  `stakeholder` written inside a `use case` body is invalid input that
  ANTLR error-recovery swallows today.
- Still dropped with no diagnostic: `frame concern …` members
  (`framedConcernMember`), which need a recursive `requirementBody` of their
  own.  Documented on the issue as the remaining gap.
- Regression gate: `tests/issue_118_test.py` (6 tests) covers requirement
  definition and usage bodies, the two-round-trip idempotence, the
  `analyze()` silence, and the #105 use-case actor path.

## 0.106.19 (2026-12-20)

**`pip install 'sysmlpy[sim]'` now actually runs a simulation.**

- The `sim` extra installed only `transitions`, but `StateSimulator` reads
  the machine through `sysmlpy.boxes_view`, which hard-requires
  `diagramboxes`.  On a clean machine the documented one-line install
  therefore produced a simulator that died on construction with
  `ImportError: boxes_view requires the 'diagramboxes' package`.  The `sim`
  extra now pulls in `diagramboxes` as well, so the documented install is
  self-sufficient (verified by installing the published wheel into an empty
  venv and driving the FUTURE.md reproducer to `done`).
- `boxes_view`'s `ImportError` pointed at a local checkout
  (`pip install -e ~/boxes`), which is wrong for anyone installing from
  PyPI — `diagramboxes` is published there.  It now says
  `pip install 'sysmlpy[boxes]'` (or `pip install diagramboxes`).
- `docs/index.md` and `docs/sim.md` state that the `sim` extra covers
  rendering as well.
- Regression gate: `tests/extras_test.py` parses `[tool.poetry.extras]` and
  asserts the `sim` extra names every distribution the simulator cannot
  start without, that `boxes` keeps `diagramboxes`, and that neither guard
  message regresses to a checkout path.

## 0.106.18 (2026-12-20)

**`step()` no longer fires signal transitions (FUTURE.md item 1).**

- `StateSimulator.step()` fired *any* enabled transition leaving the
  current state, including ones with an `accept` signal trigger, so a
  simulation could advance on a message no sender ever sent and silently
  "verify" behaviour that never happened.  A step now fires only locally
  generated events: completion transitions first, then time triggers
  (`accept after 30 [s]`).  A signal transition is left for `send()`, and
  the step log names the trigger and points at `send()` instead of
  returning a bare `False`.
- `send()` stays the only path for signal triggers, and never fires a
  completion transition.
- Time triggers were mis-extracted as well: `accept after 30 [s]` surfaced
  as a signal named `s`, the unit name leaking through the generic
  qualified-name fallback.  They now render as `after 30[s]` / `at …`,
  the text the classifier and `send()` accept.
- Regression tests: `tests/sim_test.py::test_step_refuses_signal_transition`,
  `::test_step_fires_time_trigger`, `::test_send_does_not_fire_completion_transition`.
  The mission-sequence and spacecraft-comms showcase drives still advance
  on `step()` (both machines are driven by time triggers).

## 0.106.17 (2026-12-20)

**Thirteen resolver, loader and dump defects (#102-#114, reported by Valmor F.
de Almeida).** Every report was reproduced against 0.106.16 and pinned by a
regression test in `tests/issue_102_114_backlog_test.py`.

### Semantic resolution

- **Member access through an imported library type (#102).** `e.ownedElement`
  on a parameter typed by an imported `KerML::Root::Element` reported every
  navigation as undefined. Type names are now qualified against the enclosing
  scope chain before member lookup (`_qualify_type_name`), and the chain walk
  carries that scope, so the imported definition is found while a genuine typo
  still reports and an unimported name still fails.

- **Cast receivers inside parenthesised chains (#103, #110).** `(b.tag as Tag).code`
  was rejected where `(b.tag).code` resolved, and a null comparison on the same
  receiver was rejected where the bare access was accepted. The chain matcher
  now keeps the trailing navigation segments, the cast is carried explicitly
  (`b.tag|Tag.code`) so the resolver can walk the cast type, and the emitter no
  longer returns `None` for the comparison forms. Negative controls
  (`(b.tag as Tag).nocode`) still report.

- **Inheritance through a declared short name (#104).** `view def B :> bv`
  silently lost the base's members: `_definition_features` is keyed by declared
  name only, so every supertype spelled as a short name was dropped from the
  lineage walk. New `SymbolTable.definition_info()` resolves the written form
  through `resolve_definition_key` against the local and root tables; the three
  lineage/type sites use it. Short names are also harvested from a definition's
  `definition` branch now (they were only read from `usage`/`declaration`), and
  kept in a separate `_definition_short_names` map so a member usage sharing the
  short name cannot shadow the alias.

- **Qualified supertypes are not self-cycles (#109).** `view def <gv> V :>
  StandardViewDefinitions::gv` reported `CYCLIC_SPECIALIZATION`. The short-name
  scan ran on the last segment of a *qualified* reference and matched the
  view's own alias. Qualified references now only match index keys spelling the
  same path; the alias scan applies to bare names. Real cycles (`A :> B`,
  `B :> A`, and `part def <a> A :> a`) still report.

- **Metadata definition bodies (#111).** `attribute x = Missing();` inside
  `metadata def` analysed clean because the metadata loader assigned `grammar`
  directly, leaving `children` empty. Both metadata branches go through the
  shared `load_from_grammar`, as the item and allocation branches already did.

### Bodies, ends and save round-trips

- **Use-case actors (#105).** `actor engineer : Person;` survived `dump()` but
  never reached `children`: the case body builder emitted an `ActorMember`
  that the member dispatch did not recognise, and `UseCase.load_from_grammar`
  never loaded body members at all. Added a public `Actor(Usage)` element, an
  `ActorMember` arm, the pass-through in the loader prologue, and body loading
  in the use-case loader. (Actors written directly in a `requirement` body are
  still dropped by the visitor — a separate pre-existing gap, not addressed
  here.)

- **Plain `end` in flow and connection bodies (#107).** The reference in
  `flow f { end x :>> missingEnd; }` was never checked, and the end feature was
  absent from `children` while `end occurrence x` was not. The reference
  collector now walks `end` declarations at the top of a body, a plain end
  surfaces as a child of the same shape as the occurrence form, and
  `StructureUsageElement` accepts an `EndFeatureUsage` child so the body-loaded
  guard does not trip on it. Note: this aligns `connection` ends with
  occurrence ends, which changes what `Connection.children` carries.

- **Flows in action bodies (#113), flow body loading (#108), succession-flow
  fidelity (#112), `Action.dump()` (#114).** Ordinary and succession flows in an
  action body were dropped on load; `Flow` bypassed the body-loaded guard, so
  re-serialisation lost the body; the abbreviated succession-flow builder
  discarded name, type and multiplicity; and `Action.dump()` emitted from the
  declaration while `children` held body members. All four now preserve the
  body through dump → parse → dump.

## 0.106.16 (2026-12-19)

**Five connection and rendering defects (#95, #96, #97, #98, #99, reported by
Valmor F. de Almeida).** Four concern `connection` usages written directly in a
package body, one concerns the inherited body of a redefined view rendering.

- **Anonymous connections lost their keyword (#95).** `package P { connection; }`
  dumped as `package P { ; }` and then as `package P;`, because `dump()` emitted
  the `connection` keyword only when the declaration named something or
  `connect ... to ...` carried a part. A connection with no connector part can
  only have been written in the `connection` form, so the keyword is now emitted
  whenever `part` is None. Anonymous templates survive as well:
  `connection { end a; end b; }`.

- **Metadata prefixes were dropped on connection usages (#96).**
  `#derivation connection c;` came back as `connection c;` with no annotations.
  Two causes: the visitor's connection builders copied an incoming `prefix`
  argument that is None for a package-level connection instead of reading
  `_get_occurrence_usage_prefix(ctx)`, and the package loader assigned
  `c.grammar` directly, bypassing the loader that attaches the metadata
  features. Both are fixed, for the package-level and the nested builder, so the
  annotation is reachable and survives repeated saves.

- **`end` before `requirement` was dropped (#97).**
  `connection def C { end part p; end requirement r; }` kept the part end and
  returned `requirement r;`. The `end` restoration handled only
  `StructureUsageElement`; a requirement end nests under
  `BehaviorUsageElement`, whose usage carries its own occurrence prefix. Ends of
  behavior usages are marked now, and `OccurrenceUsagePrefix` writes the `end`
  before any prefix metadata, so `end #M requirement r;` keeps its order.

- **`Connection.children` was empty for package-level connections (#98).**
  `connection def C { attribute x; }` at package level kept its text but
  `find_one('C').children` stayed empty, so `model.find('x')` returned nothing.
  The package loader now runs the shared connection loader, so the body members
  exist as objects. Ends the loader does not model (`end a;`) are preserved
  because a connection loaded from grammar keeps its parsed body instead of
  rebuilding one from its children.

- **Inherited members of a redefined rendering were invisible (#99).**
  In `view def B :> A { render rendering grid :>> grid { view cell :> column; } }`
  the nested `cell :> column` reported `UNDEFINED_SYMBOL column`, whether `A`
  declared `grid` inline or referred to it with `render grid;`. Three fixes:
  `RenderMember` now extracts the specialization of its inner rendering usage,
  so `:>> grid` is recorded; a member that redefines a supertype declaration no
  longer shadows the original when the feature scope is computed (redefinition
  lookup starts in the owning type's direct supertypes, KerML 7.3.4.5); and a
  reference rendering is followed to the rendering it names. A genuine typo is
  still reported.

## 0.106.15 (2026-12-19)

**Seven loader and resolution defects (#84, #85, #86, #89, #90, #91, #92,
reported by Valmor F. de Almeida).** Four lost content on the way back out and
three reported `UNDEFINED_SYMBOL` for members that the model does declare.

- **Use case definition bodies were dropped (#89).** A `use case def` carries
  a `caseBody`, but the loader read `definition().definitionBody()`, so every
  member of the body disappeared, and `CaseBody` hardcoded `"item": []`. The
  visitor now builds the case body first and keeps its members. The `include`
  keyword survives too: `include use case visit;` and `include ref1;` were
  parsed as ordinary use case usages with the `include` marker lost, so
  `UseCaseUsage` records whether it was written with `include` (`True`) or as a
  reference (`"ref"`) and reproduces the source form.

- **Multiplicity position around a specialization (#90).**
  `state mode [0..1] :>> ownedStates;` came back as
  `state mode :>> ownedStates [0..1];`. The grammar allows the multiplicity
  either before the specializations or after the first one, and the two
  spellings are not interchangeable. `FeatureSpecializationPart` now records
  which one the source used and dumps in the same order, so
  `part runX : JobX [0..1];` is unchanged.

- **Subject redefinition inside a requirement definition (#91).**
  `requirement def B :> A { subject y :>> x; }` lost the `:>> x` because the
  specialization was rebuilt from the typing context only. It is now built from
  the usage declaration, keeping the redefinition.

- **Requirement usage in an action body (#92).** `requirement r1;` at the top
  of an action body, in a nested action body, and in the `do action` of a state
  definition was dropped. The visitor had arms for `calculationUsage` and
  `constraintUsage` but none for `requirementUsage`, so the member vanished
  instead of being wrapped as a behavior usage member.

- **Feature scope of the enclosing usage (#84, #86).** A body written inside a
  usage sees that usage's type's features, which no symbol table records.
  `part rack :> shelves { part bin :> bins; }` reported `UNDEFINED_SYMBOL bins`
  and `UNDEFINED_SYMBOL shelfCode`, and
  `part box : Box { part :>> lid { attribute :>> color; } }` reported
  `UNDEFINED_SYMBOL color`. Resolution now walks the enclosing usages and
  searches their types, and a redefinition written without a type of its own
  (`part :>> shelves;`) no longer hides the typed declaration in the supertype.

- **Short name of a view definition (#85).** `view def Display :> bv { part :>>
  panel; }` reported `UNDEFINED_SYMBOL panel`. The alias `bv` is registered in
  the package scope, below the point where the specialization lookup starts, so
  the reference did not resolve and the redefined `panel` was treated as an
  unrelated name. Resolution now finds the alias in the child scopes and maps
  it to the declared name `BaseView`.

## 0.106.14 (2026-12-19)

**Two resolution defects in `analyze()` (#82 and #83, reported by Valmor F. de
Almeida).** Both made legal references report `UNRESOLVED_EXPRESSION_IDENTIFIER`
while the misspelled controls kept working, which is the wrong way round.

- **Member access through a standard library type (#82).** A feature typed by
  `KerML::Root::Namespace` or `SysML::Systems::MetadataUsage` had every member
  navigation reported, e.g. `n.ownedMember` on a `namespace` typed parameter.
  `LibrarySymbolIndex._fingerprint_for()` snapshotted `_leaf_fp` even when
  `get_symbols()` had answered from the persisted facts index and never walked
  the sources, so the name-to-file index was cached empty for the rest of the
  process and `model_for_name` could not load any library model. The scan now
  runs whenever the side map is empty, whatever filled the symbol cache. A
  second path indexed only definitions in the model under analysis, so a
  library-typed receiver had no members at all: `_library_type_members()` reads
  them from the library model, and the simple-name fallback is suppressed for a
  qualified library type so an unrelated local definition sharing the leaf name
  cannot lend it features it does not declare, keeping `n.typo` reported.

- **Parenthesized and cast receivers (#83).** `(t).code` and `(t as Tag).code`
  were rejected while `t.code` resolved. The visitor keeps the whole chain as
  one reference name, and the resolver checked the segments as loose
  identifiers. `_parenthesized_chain_references()` now extracts the reference
  chain from a parenthesized receiver, unwrapping repeated parentheses, and
  marks a cast with its cast type so `(t as Tag).code` navigates a `Tag` even
  when `t` itself is untyped. Diagnostics quote the plain reference
  (`t.code`), not the whole expression.

Verified against the reporter's two scripts plus negative controls: a
misspelled member is still reported, a local definition shadowing the library
leaf name does not silence the report, and the resolved reference stays the
bare `receiver.member`. Full suite: 2263 passed, 80 skipped.

## 0.106.13 (2026-12-19)

**One view-body round-trip defect in `render` members (#81, reported by
Valmor F. de Almeida).**

- **A view body keeps its `render` members (#81).**  A view body may hold
  rendering members (SysML 2.0 8.2.2.12.4 `viewRenderingMember`) in two
  forms, an explicit declaration and a reference:

  ```sysml
  view def ReportX {
      render rendering tableX : GridX :>> Views::View::viewRendering {
          view panelX : ColumnX { attribute :>> enabledX default false; }
      }
      render gridX;
  }
  ```

  The explicit form was dropped whole on load: the member, its declared name
  `tableX` and its nested `view panelX` never reached the model, so the saved
  text came back as `view def ReportX { render; }` and `find("panelX")`
  returned nothing.  The grammar node for that form
  (`ViewRenderingMember` -> `ViewRenderingUsage` -> `Usage` ->
  `UsageCompletion` -> `UsageBody` -> `DefinitionBody`) owns none of the
  `DefinitionBodyItem` / `OccurrenceUsageMember` / `DefinitionElement`
  wrappers that the body loader unwraps, so the loader walked into a payload
  class it did not know and silently skipped it.  `RenderMember` now models
  the member, one helper reaches the rendering usage body through either
  payload shape and unwraps the wrapper chain before dispatch, and both the
  view definition and view usage body loaders accept the node.

  Two serializer defects came with it: a rendering usage that already ends
  its own declaration was followed by a second `;` (`rendering tableX : GridX
  { ... };`), and the reference form glued an empty usage body on as
  `render gridX ;`.  Both are fixed; the reference form dumps as
  `render gridX;`.

  Verified over the eight placements the reporter described: the member name
  and its nested view load, the type and the `:>>` redefinition survive a
  save, and a second save is identical to the first.  Negative controls hold:
  `render gridX;` keeps exactly one terminator, a dangling `render nosuchX;`
  is still loaded rather than swallowed, a view nested in a plain
  `part def` body is unaffected, and an `ordinary` rendering usage with a
  view body still round-trips.

## 0.106.12 (2026-12-19)

**One declaration round-trip defect in `perform action` (#79, reported by
Valmor F. de Almeida).**

- **A `perform action` keeps its full declaration (#79).** The reporter's
  matrix is seven declaration forms, each written once with a usage name and
  once without:

  ```sysml
  perform action runX   : JobX [0..*] :>> slotX, otherX;
  perform action        : JobX :>> slotX, otherX;
  ```

  Both branches of `_visit_perform_action_usage_declaration()` re-derived a
  declaration that held only the typing, so redefinitions (`:>>`),
  subsettings (`:>`) and multiplicity were dropped and the usage came back
  short: `perform action runX : JobX [0..*] :>> slotX, otherX;` round-tripped
  as `perform action runX : JobX;`. An unnamed declaration
  (`perform action : JobX;`) lost even the type, because the declaration was
  only built when a name was present, producing a bare `perform action;`. Both
  branches now build the declaration from the whole
  `FeatureSpecializationPart` via `_build_full_specialization_from_ud()`, and
  the declaration is built whether or not a name is present.

  Verified over the reporter's 14 combinations (7 forms x named/unnamed): the
  loaded element carries `_typed_by_names`, `_specializes_names` and
  `_redefined_refs` as written, the saved text reproduces the declaration, and
  a second save is byte-identical to the first. Negative controls still hold:
  `perform action;` stays without a declaration, `perform action runX;` gains
  no specialization, and an unknown type is preserved as written rather than
  dropped. `analyze()` does not currently validate `perform action` typings at
  all (it does not report `action aX : MissingY;` either), so that control is
  a load-level one; typing validation for action usages is a separate gap.

## 0.106.11 (2026-12-19)

**One occurrence portioning defect and two serialization defects (#75, #77,
#78, all reported by Valmor F. de Almeida).**

- **A bare `timeslice`/`snapshot` loads as an occurrence portion (#75).**
  SysML 2.0 7.9.3 lets `timeslice` and `snapshot` stand alone as the shorthand
  of `timeslice occurrence` / `snapshot occurrence`. The grammar already
  carried this correctly: `PortionUsage` with
  `prefix.portionKind.kind = "timeslice"`, but both `_load_body_members()`
  branches built a `Part`, so every shorthand portion was typed as a part and
  `analyze()` reported `INCOMPATIBLE_PART_DEFINITION` against the
  `occurrence def` it was typed by. `PortionUsage` now maps to `Occurrence`,
  which keeps the retained grammar prefix and therefore still serializes as
  `timeslice`/`snapshot` without inventing the `occurrence` keyword. The
  reporter's negative controls still report: `part wrongX : MarkX` and
  `snapshot part wrongX : MarkX` keep loading as `Part` and keep producing
  `INCOMPATIBLE_PART_DEFINITION`. Nested `snapshot :>> startShot : MarkX`
  redefinitions inside the timeslice now load as occurrences too.
- **Package-level `item`/`part`/`port` usages keep their value binding
  (#77).** `_make_usage_dict()` hard-coded `"valuepart": None` in the
  `UsageCompletion` it builds, so `item y = x;` written directly in a package
  body lost the `= x`, and `item y := x;` lost the `:= x`, while the same
  declaration nested inside a `part def` was preserved. The builder now takes
  a `valuepart` argument, the package-level `itemUsage`, `partUsage`,
  `portUsage`, `interactionUsage` and `occurrenceUsage` branches pass
  `_get_usage_value_part(ctx)`, and `valuepart` is no longer hard-coded to
  `None`. Qualified values (`port y = Lib::x`) and initial values (`:=`)
  round-trip through two save/load cycles, and a valueless declaration still
  serializes without a synthesized empty value part.
- **An initial value stays an initial value when serialized (#78).**
  `FeatureValue.dump()` emitted `=` unconditionally whenever the `default`
  keyword was absent, so `attribute c := 0;` came back as `attribute c = 0;`
  on the next save, silently converting an initial value into a binding.
  The non-default branch now emits `:=` when `isInitial` is set and `=` when
  it is not, for every usage kind that carries a completion (`attribute`,
  `item`, `part`, `port`, `ref`). `default = 0` and `default := 0` are
  unchanged, and the `isInitial` / `isEqual` / `isDefault` flags survive a
  reload.

## 0.106.10 (2026-12-19)

**Four typing and feature-scope defects (#70, #71, #72, #73, all reported by
Valmor F. de Almeida).**

- **Multiple typing no longer drops every type but the first (#70).** The
  grammar is `Typings = TypedBy (',' TypedBy)*`, so only the first type is
  wrapped in `TypedBy`; the rest arrive as bare `FeatureTypingContext`
  siblings, and `Typings.typedBy()` returns just that first one. `view testX :
  LeftX, RightX`, `part testX : LeftX, RightX` and the chained
  `part testX : LeftX : RightX` (two separate `Typings` relationships) kept
  only `LeftX`. The `Typings` branch now walks `TypingsContext.children`, and
  `Typings.dump()` joins with `", "` instead of gluing the names together.
  Type names accumulate across *all* specializations of a usage, so both forms
  populate `_typed_by_names`; `_typed_by_name` remains the first name for
  single-type consumers. `_get_element_types()` returns the full list, and
  feature scope resolution follows every entry.
- **A `port def` nested in a usage body stays in the model (#71).** A port
  definition written directly inside a `part` body is not wrapped in
  `StructureDefinitionElement`, so `_load_body_members()` never saw it and the
  body came back empty. `_load_body_members()` now has a `PortDefinition`
  branch beside the existing item and part branches, and the body round-trips
  through `Typings`/`dump()` with its members intact.
- **Conjugated port typing survives parsing (#72).** `part p : ~BusX` and
  `~BusX::inner` produced no typing at all: the `ConjugatedPortTyping` child
  was never read. Conjugations are now read alongside plain typings, the
  `conjugated` flag is set even when the conjugation is one of several
  specializations, and diagnostics report the reference as written, `~BusX`.
  Resolution strips the conjugation operator before symbolic lookup, so `~`
  stays a surface detail rather than a symbol-table concept.
- **Inherited feature scope resolves through the supertype lineage (#73).**
  `_resolve_feature_by_name()` consulted only enclosing symbol tables, so a
  member inherited from a supertype (`DepotX :> StoreX` making `shelvesX`
  visible) was invisible inside the subtype body: `_resolve_inherited()`
  succeeded but `_context_types_for_resolution()` saw direct types only.
  Resolution now walks the enclosing definition's supertype chain depth first,
  so the nearest redefinition wins: `DepotX :> ChilledX` picks up `ChilledX`'s
  `part : ColdShelfX :>> shelvesX` and therefore `ColdShelfX.coldBinsX`.
  Members declared *in the body* of such a redefinition are visible too, which
  is what makes `part :>> shelvesX { part extraBinsX; }` expose `extraBinsX`.
  Anonymous redefinitions count under the name they redefine, and cycles are
  bounded by a visited set.
- Every fix carries its reporter's negative controls in
  `tests/issue_70_73_regressions_test.py` (36 pytest checks, 25 of which fail
  on 0.106.9): a misspelled feature (`missingX`) is still undefined, a sibling
  subtype that does not narrow the feature (`DepotX :> StoreX`) still rejects
  `coldBinsX`, and an unrelated definition still cannot see `shelvesX`. On the
  252-file OMG corpus the `UNDEFINED_SYMBOL` rows drop from 266 to 203 with
  none added, and no other diagnostic code gains a row.

## 0.106.9 (2026-12-18)

**Interface end paths are validated (#67 follow-up, reported by Valmor F. de
Almeida).**

- **An interface end that names a feature its part does not have is now an
  error.** The connector check resolved only `connection` ends, so
  `interface leftX.zzz to rightX.bX`, `interface linkX connect nosuchX.aX to
  rightX.bX` and `end pX ::> leftX.bX;` all loaded silently. The new
  `UNRESOLVED_INTERFACE_END` (error, CI-blocking) covers the three
  declaration forms (anonymous `to`, named `connect`, body `end ::>`), reports
  which of the three failures it is, and follows nested paths
  (`hostX.innerX.qX`) through part and port typings:

  - `'zzz' is not a feature of 'LeftX'`
  - `'nosuchX' is not declared in the enclosing scope`
  - `'bX' is not accessible through 'leftX'; it is a feature of 'RightX'`

  Messages name the interface itself when it has one, `Interface 'linkX' end
  'leftX.zzz': ...`, and fall back to `Interface end 'leftX.zzz': ...` for the
  anonymous form. `_interface_usage_name()` follows the `usage`/`declaration`
  spine, because an `InterfaceUsage` hides its `declaredName` one level deeper
  than a `ConnectionUsage` and the shared bounded search never reached it.
  End paths also resolve through members declared in a part usage body, as in
  `part rearAxle : RearAxle { part leftHalfAxle: HalfAxle; }`, not only through
  the head's type.

  `_interface_end_path()` reads both end grammars (`InterfaceEnd` carries the
  path on one `OwnedFeatureChain`, `DefaultInterfaceEnd` splits it across
  `referencedFeature` and the chain), and `_interface_end_paths()` collects
  them per `InterfaceUsage` without descending into nested interfaces. As with
  connector ends, library-typed containers, unknown head types, untyped
  intermediate members and specializations are skipped rather than guessed at,
  which keeps the code at zero false positives on the standard library.
- Verified against the OMG corpus, not only unit tests: the diagnostic is
  silent on all 56 files of `sysml/src/validation` and fires exactly once on a
  copy of `02-Parts Interconnection/2a-Parts Interconnection.sysml` whose
  `rearAxle.leftHalfAxle.axleToDiffPort` end is renamed to `nosuchPort`.
- Regression test: `tests/interface_end_paths_test.py` (8 tests).

## 0.106.8 (2026-12-18)

**Three reports on nested views and part typing (#52, #53, #54, reported by
Valmor F. de Almeida).**

- **#52 — a `view` usage nested in a `part` or `item` body is no longer
  dropped.** The nested-usage dispatch in `antlr_visitor` had arms for
  rendering, interface and portion usages but none for `viewUsage`, so the
  member was discarded during parse and no `View` element reached the model:
  `dump()` lost the text and `find("panelX")` returned nothing. The occurrence
  and structure chains now build the usage through `_make_view_usage_dict()`,
  and `usage.py` materializes a `ViewUsage` grammar node as a `View` child, so
  a nested view keeps its text, its type and its body. The four
  `PackageMember` unwrapping loops were also collapsed to a single
  `ownedRelatedElement` read; multi-level unwrapping was dead code because
  `StructureUsageElement` is not a generated class.
- **#53 — view definitions and view usages now expose their features,
  supertypes and declared type.** Three places assumed `grammar.definition`
  for definitions and `grammar.usage` for usages, but occurrence definitions
  and usages carry `declaration` and `body` on the grammar object itself.
  `_extract_features()` and `_extract_supertypes()` go through the new
  `_definition_declaration()` / `_definition_body()` helpers, and
  `_get_element_type()` / `_get_element_type_from_grammar()` go through
  `_usage_declaration()`, so `view def Derived :> Base { attribute :>>
  visible default false; }` resolves `visible` and a `view panel : Layout`
  usage resolves its type for feature-chain resolution.
- **#54 — a part usage's type is resolved in the usage's own scope.** The
  check took the last segment of the reference and searched the whole model
  for a definition with that name, so the verdict depended on package order:
  with `package A { requirement def TokenX; }` loaded before `package B {
  part def TokenX; part localX : TokenX; }`, `localX` was reported as
  `INCOMPATIBLE_PART_DEFINITION` against A's requirement. The reference is now
  resolved from the scope enclosing the usage (climbing to the nearest
  namespace that owns a table), honoring imports and qualification, and the
  compatibility test accepts the kinds a part may legally be typed by:
  `PartDefinition` and its `ItemDefinition` and `ViewDefinition`
  specializations (SysML v2.0 7.11.2, 8.4.22.1, 8.4.17.1). A requirement or
  constraint definition is still reported, whether it is qualified or in the
  same scope.
- Regression tests: `tests/issue52_test.py`, `tests/issue53_test.py`,
  `tests/issue54_test.py`.

**Six further round-trip and resolution defects (#62, #63, #64, #65, #66, #67,
from the same reports).**

- **#62 — an `occurrence` usage is a visible child, not parse-only text.**
  `occurrence x;` nested in a part, item or definition body reached the
  grammar tree but nothing below it: the nested-usage dispatch had no
  `occurrenceUsage` arm, so neither `find()` nor `dump()` saw it. Added the
  arm in `antlr_visitor`, a `Occurrence(Usage)` model class with
  `load_from_grammar`, the body-dispatch arm in `usage.py`, and the export in
  `sysmlpy/__init__.py`.
- **#63 — explicit re-exports propagate past one hop.** A package that
  re-exported a name from a nested package left the name unresolved two
  levels up; `_propagate_reexports()` now iterates to a fixpoint instead of
  making a single pass.
- **#64 — an interface's declaration ends are re-emitted once, as part of the
  declaration.** `dump()` re-emitted the `end` members of
  `connect leftX.aX to rightX.bX` a second time from the body loop, with the
  declaration text as the subsetting target, which does not reparse and made
  the ends look double-counted. The declaration form and its ends are captured
  at load (`_declaration_form`, `_declaration_ends`) and the body end loop
  skips them positionally rather than by name.
- **#65 — both paths of an interface connection survive dump and reload.**
  The end paths (`leftX.aX`, `rightX.bX`) are kept as reference subsetting
  targets, for the anonymous `connect a to b` shorthand, for the named form
  and for `model.dump()`; `InterfaceEnd` children are no longer synthesized
  for ends that the declaration already carries. The body end loop now reads
  `ends` through `getattr`, because the generic `Usage.dump()` path is shared
  with `Port`, which has no `ends`.
- **#66 — interfaces with three or more ends keep their n-ary form.** A
  `connect (a, b, c)` part was flattened to a binary one; added
  `NaryInterfacePart` (a `BinaryInterfacePart` subclass), the visitor arm that
  builds it from more than two ends, and an `narypart` branch in
  `get_definition`, with `has_end_members` accepting both classes and `dump()`
  restoring the parentheses.
- **#67 — connector end paths resolve through nested parts and ports.** The
  end check resolved only inside the immediately enclosing scope, so a path
  into a nested part (`leftX.aX`) or port (`leftX.aPX`) produced nothing.
  The declaring `Package` now stays on the scope stack for the connector
  check, and `member_typing` is consulted before `part_typing`: a typo still
  reports `UNRESOLVED_CONNECTOR_END:missingX`, and a sibling part's port that
  is not in scope still reports `UNRESOLVED_CONNECTOR_END:hiddenX`.
- Regression tests: `tests/issue62_test.py`, `tests/issue63_test.py`,
  `tests/issue64_test.py`, `tests/issue65_test.py`, `tests/issue66_test.py`,
  `tests/issue67_test.py`.

## 0.106.7 (2026-12-18)

**Six resolution defects reported by Valmor F. de Almeida (#55, #57, #58, #59, #60, #61).**

- **#55 — an untyped redefining usage now inherits the feature scope of the
  usage it subsets.** `part aisleX { part cartonX : CargoX :> {TARGET}; }`
  resolves `CargoX` for `aisleX :> shelvesX` as well as for an explicit type,
  and `missingX` is still `UNDEFINED_SYMBOL`. `_context_types_for_resolution()`
  takes the symbol table and walks the `:>`/redefines chain with cycle
  detection instead of looking only at the usage's own typing.
- **#57 — `x.metadata` survives the round trip.** The grammar folded
  `primaryExpression DOT METADATA` into a qualified name, so the accessor
  reported the wrong element and `dump()` lost the suffix.
  `MetadataAccessExpression` is now a class of its own, emitted by the visitor
  between the invocation and feature-chain branches, and `x.metadata` resolves
  to the metadata feature of `x`.
- **#58 — free-form expression text is re-tokenized before resolution.**
  Expression bodies that arrive as raw text were offered to the symbol table
  verbatim, which can never resolve; candidate qualified/dotted references are
  now extracted (keyword- and string-filtered) and offered instead, so
  `ATypeX.metadata` resolves while `MissingX.metadata` stays unresolved.
- **#59 — a requirement body is materialized.** `requirement def BoundX {
  attribute lowX : Real; require constraint { lowX <= highX } }` dumped as a
  bare `requirement def BoundX;` because body items arrive wrapped in
  `NonOccurrenceUsageMember`/`DefinitionBodyItem` and were only searched for
  nested requirements and docs, never dispatched to `_load_body_members()`.
  Grammar declarations are also registered in the symbol table now, so
  requirement attributes and calculation inputs resolve
  (`tests/issue59_test.py` diffs the reference set of an intact model against
  one with an undeclared name).
- **#60 — a subject is visible, a performed action keeps its type, and an
  expression is reported once.** Three defects off one model:
  - `subject unitX : MeterX;` was invisible to every expression inside the
    requirement. `_get_element_type()` and `_get_feature_type()` now consult a
    tolerant declared-name walker instead of hard-coding the nesting depth of
    one member kind, and the feature index reads the body of an action,
    calculation or state definition, which lives on the definition grammar
    itself rather than under `definition`.
  - `perform action sampleX : ReadingX;` reported no type: its typing sits
    inside `PerformActionUsageDeclaration`, which has no `declaration` at all.
    Both the element loader and the semantic walker now follow
    `declaration.children[0]` as well, so `unitX.sampleX.amountX` resolves and
    `sampleX` carries `ReadingX`.
  - an outer requirement re-reported every identifier of its children. The
    owned-expression walk stops at a nested usage that declares one of the
    element's own children, so `unitX.missingX` is one finding, owned by
    `innerX` (OpenSysML reports exactly one `unresolved member: missingX` for
    the same model).
- **#61 — a qualified name descends through the typing of a leaf usage.**
  `modeX::warmX` was rejected while `ModeX::warmX` resolved: `modeX` is an
  attribute typed by the enumeration, and a leaf usage owns no scope of its
  own, so the `::` descent found no members and stopped before the last
  segment. The resolver now continues through the element's type when a
  non-final segment yields no child scope, so `modeX::warmX` resolves and
  `modeX::absentX` stays unresolved even when another enumeration declares
  `absentX`. OpenSysML agrees on both.

## 0.106.5 (2026-12-18)

**Wildcard import of a nested package (#50, reported by Valmor F. de Almeida).**

- **#50 — a wildcard import can now target a package another import made
  visible.** With `private import CatalogX::*;` in scope, the name `OptionsX`
  resolves, but `private import OptionsX::*;` still failed with
  `UNRESOLVED_IMPORT` and its members were missing (`UNDEFINED_SYMBOL` for
  `WidgetX`). The single-name branch of `SymbolTable._find_namespace_table()`
  only consulted `from_table._children` and the same lookup on the owner
  table; for an imported namespace the name is visible in the importing scope
  while the members live in the declaring scope's table. It now delegates to
  `_scope_for_member()`, the same path `_resolve_qualified_name()` and the
  qualified branch already used, so `import OptionsX::*` and
  `import CatalogX::OptionsX::*` agree (SysML v2.0 Part 1, 7.5.3).
- Drop the first import and the unqualified spelling still reports
  `UNRESOLVED_IMPORT`/`UNDEFINED_SYMBOL`, which `tests/issue50_test.py` pins.

## 0.106.4 (2026-12-18)

**Four `dump()`/analysis defects reported by Valmor F. de Almeida (#45–#48).**

- **#45 — the `for` header survived the round trip again.** `dump()` emitted
  `{ assign y := i; }` with no `for i in xs`, so the dumped model could not be
  reparsed (`extraneous input 'assign'`).  The for-loop visitor recorded the
  variable and collection but `ForLoopNode.dump()` renders the header from the
  `declaration` node, which was never built; it now synthesizes
  `ForLoopNodeDeclaration` (also initialising its `variable`, `collection`,
  `keyword` and `nodeParameter`) and no longer leaks a stray blank body into
  the joined statement.
- **#46 — named flow ends keep their names.** `end a; end b;` dumped as
  `end ; end ;` because the end-feature builder read the name only from the
  cross-feature prefix, while a plain `end a;` carries it in the direct
  `featureDeclaration` -> `featureIdentification` -> `name()` path.  Added
  that fallback, so flow ends reparse.
- **#47 — same-named definitions in different packages are distinct.** Two
  packages declaring `part def A` both wrote the simple key `A` (last write
  won) and supertypes kept only their last path segment, so `part def A :>
  Base::A;` looked like a self-specialization (`Cyclic specialization: A ->
  A`) and `:>> f` failed with `UNDEFINED_SYMBOL`.  Definitions are now indexed
  under their qualified path (`Base::A`) as well, supertypes keep the full
  path, and the specialization walkers resolve references through a new
  `SymbolTable.resolve_definition_key()`.
- **#48 — semantic checks no longer vanish silently.** Both
  `_check_trigger_payloads()` and `_check_connector_directions()` wrapped
  `load_grammar(model.dump())` in a bare `except Exception: return []`, so any
  serialization defect (including #45/#46) erased every finding from those
  checks while the analysis reported a clean model.  They now read the model's
  already-parsed grammar tree, fall back to the text route for models built
  without one, and report `SEMANTIC_CHECK_SKIPPED` (error) with the underlying
  exception when neither is available — so `strict=True` fails instead of
  passing on an incomplete analysis.

## 0.106.3 (2026-12-11)

**Packaging only — no library behaviour changed.**

- 0.106.2 shipped the packaged `library_facts.json` still stamped with the
  0.106.1 build id, so the CI build-id gate failed on `main` and the wheel
  fell back to a cold facts rebuild (~5 min) on first use. 0.106.3 carries
  the snapshot regenerated against the matching build id.

## 0.106.2 (2026-11-11)

- Boxes views use the official SysML v2 typing notation for part and ref
  labels: `name : Type` with a single usage classifier (`part`/`ref`) instead
  of a second stereotype keyword (`Engine` → type name).

## 0.106.1 (2026-11-14)

**Packaging and presentation only — no library behaviour changed.**

- **PyPI metadata was blank and is now filled.** `pyproject.toml` had
  `description = ""`, so the PyPI project page showed no summary at all, and it
  carried no `keywords` and no `project.urls`. It now has a real summary line,
  11 keywords (sysml, sysml-v2, sysml-v2.1, kerml, mbse, systems-engineering,
  model-based-systems-engineering, antlr4, parser, plantuml, simulation), and
  Homepage / Repository / Documentation / Changelog / Issues URLs all pointing at
  https://github.com/mycr0ft/sysmlpy.
- **The `boxes` extra is now marked `python = ">=3.10"`.** `diagramboxes` requires
  Python >=3.10 while this project declares `>=3.9`, so a fresh dependency resolve
  was unsatisfiable — `poetry lock` could not complete at all. The marker keeps the
  3.9 floor for the library itself and gates only the extra; the wheel now emits
  `diagramboxes ; (python_version >= "3.10") and (extra == "boxes")`.
  `poetry.lock` refreshed with the marker in place: additive only, no pinned
  version changed.
- **README states its target honestly.** The description said "consistent with the
  SysML v2.0 standard"; it now targets SysML v2.1 (Beta 2) / KerML 1.1 on OMG
  release 2026-08, and the `## Conformance` section became `## Standards status`:
  the project aims at the specification and publishes test results (123/123 XPect,
  31 in-house analyzer rules) instead of claiming conformance, because there is no
  accredited conformance-testing authority for SysML v2 tools — OMG's SysML v2
  certification program examines practitioners (Model User exam), not
  implementations.
- **Repository presentation.** Description and 12 topics set; on 2026-11-14 the
  repository was extracted from the `Westfall-io/sysml2py` fork network and is now
  the root of its own network, with its four child forks carried along, and its
  33 issues, 11 pull requests and 141 releases intact.

## 0.106.0 (2026-11-09)

**Issues #43 and #44 closed: allocation endpoints resolve, and concrete
interfaces need two related elements.**  Repro set and report from Jon Fox,
2026-11-09, against a deployed SysML v2 model set on
sysmlpy 0.105.0 / OpenSysML kernel 0.63.1 / SysON v2026.9.0.

- **Allocation endpoints are diagnosed (issue #43).**  `analyze()` never
  looked at `allocate` endpoints — they lived as dump text on
  `grammar.connectorPart` (issue #23) and no pass collected them, so
  `allocate Nope to Target;` was clean.  Endpoints now resolve through the
  same machinery ordinary typings use; failure is an
  `ALLOCATION_ENDPOINT_UNRESOLVED` error, and every form is covered: binary,
  n-ary (`allocate (a, b, c);` — every end checked), chained (`a.p`),
  sibling-package qualified (`Architecture::Source`), and star-imported.
- **Qualified and chained endpoints resolve through the public API.**
  `_resolve_names_to_elements` used to skip any name containing `::` or `.` —
  `allocation.source_elements` was `[]` for the qualified repro.  Paths now
  resolve depth-wise from the root (with the depth-1 retry that mirrors how
  a bare name resolves from an inner scope), unique match kept, ambiguous
  still fails closed.
- **Allocation-definition ends are typed and resolvable.**  The
  `end :>> source : Architecture::Source;` members of an
  `allocation def` are grammar-only (they do not load as children — only
  interface ends do, issue #29), so their typings never reached symbol
  collection: an unresolved end type now reports
  `ALLOCATION_END_TYPE_UNRESOLVED`, and a nested
  `allocate source to target;` resolves `source`/`target` through the end's
  declared type.  The TypedAllocation repro is fully resolvable.
- **Concrete interfaces need two related elements (issue #44).**  Mirrors
  OpenSysML's w10b constraint pass (KerML 1.1 §8.3.3.5 / §8.3.4.7) with the
  message verbatim (`Must have at least two related elements`, code
  `RELATED_ELEMENTS`) so cross-tool runs diff cleanly.  Zero- and one-end
  interface definitions (the deployed `EthernetInterface` shape) are
  errors; abstract and variation declarations are exempt, ends inherited
  through `:>` count.  One-end connect and one-feature bind are grammar
  errors upstream — noted in the test module.  Model-only scope: bundled
  library interfaces are never subjects.
- **Cross-tool portability pins.**  `tests/portability_test.py` +
  `tests/fixtures/report_2026_11/` carry the four repro files verbatim;
  measured against OpenSysML 0.12.1-998-gddc4a547fe (origin/develop):
  qualified allocation rejected (`connector-end-referent` on both ends —
  including the imported form, whose "fixes it" claim in the report does
  not hold on current develop), SingleItemInterface rejected
  (`related-elements`), TypedAllocation accepted.  sysmlpy and OpenSysML
  now agree on all four files.
- 15 pins in `tests/issue43_test.py`, 14 in `tests/issue44_test.py`, 12 in
  `tests/portability_test.py` (4 skip without a built OpenSysML).

## 0.105.0 (2026-11-04)

**Issue #42 closed: metadata bodies survive the dump, and their values are structured.**

- **Applications with a body no longer vanish from `dump()`.** `element.annotations`
  held them (issue #24) but the dump is generated from the grammar tree, which had
  no member for them — so `@M { w = z; }` disappeared on a round trip while
  `@M { w = 1; }` survived.  `_inject_annotations` puts each application back into
  the annotated element's body, de-duplicated against applications the parsed body
  already carries, and skips prefix applications (`#M part def Y;` renders once, in
  the prefix).
- **The notation the author used is the notation dumped back.** `#M` keeps its
  sigil, `metadata app : M { … }` keeps its keyword, `@M` binds to its type
  (`@ M` was the old spacing).  `declaredKeyword` now survives
  `MetadataFeature.get_definition()`, which it previously dropped.
- **Values are structured.** Each metadata body member is captured through the
  same expression path attribute defaults use (`valuePart` → `FeatureValue` →
  `OwnedExpression` → operator tree), exposed as
  `Metadata.value_expressions[name]` alongside the author's `values[name]` text.
  In the interchange graph each body member is a `ReferenceUsage` with
  `declaredName` + `value` and a `FeatureValue`/expression subtree (the OpenSysML
  shape), instead of an opaque `"body": "{w=z;}"` string — and import maps those
  nodes back, so `values` and `value_expressions` survive a graph round trip.
- Pins: `tests/issue42_test.py` (22) — reference, literal, chain, arithmetic and
  empty bodies; `#M`, `metadata app : M`, nested usage bodies, `about` clauses;
  fixed-point round trips; graph structure and graph↔model equality.
- Two pins updated because the old expectations encoded the defect:
  `issue24`'s `@ m1 : M …` and `class_test`'s canonical `@ m1 : MD` both assumed
  the dump normalized a `metadata` declaration to the sigil form.
- Advisory gate unchanged: 1116 errors / 1678 warnings, PASS, 0 parse failures.

## 0.104.2 (2026-11-04)

- **Cold analyze: 190 s → 10.9 s** (0.103.3 was 43.5 s).  The snapshot was only
  consulted when `lib_roots` was None, but `analyze(model, library=[...])` —
  the ordinary path — always passes explicit roots, so a cold analyze rebuilt
  the whole facts index (276 s with no DFA cache).  The snapshot is now tried
  for any roots and accepted only when its digest matches theirs: a custom
  library fails the check and builds; the bundled library answers instantly
  however the caller spelled it.  Measured on a fresh venv with no DFA and no
  facts cache: 190.5 s → 10.9 s, warm <0.1 s.

## 0.104.1 (2026-11-04)

- **Shipped facts snapshot: first run 276 s → 0.02 s.** The library facts index
  is now packaged as `src/sysmlpy/library_facts.json` (564 KiB, generated by
  `scripts/gen_library_facts.py`), validated against build id + library content
  digest like any cache record — a stale snapshot is a *miss*, never wrong
  answers, and custom library roots never use it.  The measured cold build from
  source is 276 s on a machine with no DFA cache (each parse pays DFA
  construction), which is why a snapshot is the difference between a usable first
  run and a four-minute wait.  Same approach as OpenSysML's `stdlib.snapshot`.
- `tests/library_facts_test.py` fails when the snapshot does not match the
  current build id or library digest, so a version bump or a library edit cannot
  silently ship a stale one.
- Pool workers no longer touch the persistent DFA cache
  (`ProcessPoolExecutor(initializer=_worker_init)`): eight workers each loading
  and re-saving a tens-of-MB pickle was serialising the parallel extract.

## 0.104.0 (2026-11-04)

**Issue #34 closed: the library answers as a model, not as a scrape.**

- **Library facts index** (`src/sysmlpy/library_facts.py`, `tests/library_facts_test.py`).
  One library-wide index of namespaces, members, imports and short names, with
  public star-imports expanded to a **fixpoint** — the shape OpenSysML derives in
  `ExpandWildcardImports()` and the OMG ships precomputed as
  `sysml.library.xmi.implied`.  Facade packages now expose what they re-export:
  `ISQ::mass` (declared in `ISQBase`), `ISQ::speed` (`ISQSpaceTime`),
  `ISQ::time` (`alias time for duration`), `SI::time` (chained re-export), and
  short names such as `SI::kg`, `ft`, `Btu_IT` resolve instead of falling back to
  the scraped index.
- **Private imports stay private**: `ISQ::Real` and `SI::Real` are False even
  though both files import `ScalarValues::Real`; only `public import` re-exports.
- **KerML half indexed too**: names come from the visitor dict with quoting
  stripped (`VectorFunctions::+`), and imports are read lexically because the
  KerML dict does not carry them.
- **Persisted facts cache**, keyed on library content digest + set digest + build
  id + format version (`SYSMLPY_LIBRARY_CACHE`, `off` disables).  A stale or
  corrupt record is a miss, never a crash.  Cold build 24.6 s on 8 cores
  (parallel per-file extract, `SYSMLPY_LIBRARY_WORKERS` overrides); warm load
  0.02 s.
- **`get_symbols()` now reads the facts index**: 29.6 s warm / 53.5 s cold →
  0.02 s cached, and 11,225 symbols including re-exported members and short
  names.  A file the parser rejects (a `.kerml` carrying SysML notation) still
  contributes its names through the tolerant lexical harvester, so custom
  libraries keep resolving.
- **`exists_in_loaded_model()` answers name-level truth from facts first**; a
  lookup no longer loads a library model.  `library_namespace_table()` stays
  **model-backed** (real elements, nested scopes) with facts as the fallback —
  that split is what keeps feature access like `isq.L` (through a short-named
  attribute's type) resolving; making the tables facts-only cost 2041 extra
  `UNRESOLVED_EXPRESSION_IDENTIFIER` findings before the ordering was fixed.
- **Advisory gate: 2794 findings (1116 errors / 1678 warnings) from 2853
  (1146/1707)** — every class improved and none moved up:
  `IMPLICIT_LIBRARY_IMPORT 1343 → 1314`, `UNRESOLVED_EXPRESSION_IDENTIFIER
  967 → 946`, `UNRESOLVED_IMPORT 17 → 12`, `UNDEFINED_SYMBOL 46 → 42`.
  0 parse failures, PASS.
- **Benchmarks** (`benchmarks/bench.py`, `docs/benchmarks.md`, see 0.103.4):
  `library.index` 29.62 s → 0.021 s; `library.exists` (8 lookups) 16 ms.

## 0.103.4 (2026-11-04)

- **Benchmark suite** (`benchmarks/bench.py`, `docs/benchmarks.md`). The v0.84.0
  harness measured only parse cold/cached/warm on a synthetic model; this one
  measures every phase a caller pays for, on real corpora: parse, element build,
  `load_files`, `analyze`, `dump`, interchange export/round-trip, the library
  symbol index, per-namespace tables, qualified-name lookups, and the full gate
  scan (opt-in). Results are written to `benchmarks/results/<version>-<mode>.json`
  so releases diff against each other, and `--cold` runs each case in a fresh
  process with a throwaway DFA cache — the cost a first CLI invocation pays.

  Baseline on 0.103.3 (Python 3.13.5, n=1): `parse.library_all` 17.8 s,
  `model.library_all` 18.3 s, `dump.library_all` 7.2 s, `analyze.fixtures` 1.8 s,
  `interchange.export` 0.54 s, and **`library.index` 29.6 s warm / 53.5 s cold**
  — the analyzer's library index, not the parser, is the dominant cost. That is
  the component #34 replaces, which is why its cache design matters more than the
  parser's.

## 0.103.3 (2026-11-03)

- **Issue #41: a succession vanished when its body had other members.**
  `part p { first a then b; }` kept it; add one sibling —
  `part p { attribute x : Real; first a then b; }` — and it disappeared from the
  element tree *and* the dump. The parse tree and the visitor dict both carried
  it, so the loss was in the loader: no child element was built for a
  `Succession`, and `Usage._ensure_body` rebuilds a parsed body from
  `self.children`. Alone, the body had no other member and the grammar body
  survived by accident.

  A succession is now a first-class element, modelled the way `Binding` already
  is (a non-occurrence usage kept in the tree, `DefinitionBodyItem →
  NonOccurrenceUsageMember → NonOccurrenceUsageElement` on the way back), with
  `source` / `target` / `ends` readable from the connector ends:

  ```python
  p.children                     # [Attribute('x'), Succession(None)]
  p.children[1].source, .target  # ('a', 'b')   — chains too: ('a.b', 'c.d')
  ```

  The `succession` keyword is preserved, multiple successions keep their order,
  and any position in the body works (first, middle, last).

- Library sweep stays clean: 58 files, 0 parse failures, 0 non-idempotent, 0 raw
  dicts, 0 stdout noise.

- Pins: `tests/issue41_test.py` (11).

## 0.103.2 (2026-11-03)

- **Issue #40: the last four defects keeping library dumps from round-tripping.**
  With these fixed, **all 58 `.sysml` files in `src/sysmlpy/library` load, dump,
  re-parse to identical text, contain no raw dicts, and print nothing.**
  Measured on the 0.103.1 wheel against the 0.103.2 tree:

  ```
                before   after
  parse failures    1       0      Actions.sysml (reparse returned None)
  not idempotent    2       0      SampledFunctions, VerificationCases
  raw dicts         0       0
  stdout noise      2       0      AnalysisCases, Cases
  ```

  1. **`then perform body;` lost its target** (`Actions.sysml` — the one file
     that failed to re-parse at all). The visitor's behavior-member dispatch had
     no `performActionUsage` branch, so the member vanished and the dump emitted
     a bare `then ;`, which the grammar rejects. The member now loads as
     `BehaviorUsageMember → BehaviorUsageElement → PerformActionUsage`.
  2. **Preserved text collapsed newlines** (`SampledFunctions.sysml`). A
     constraint body with a trailing `//` comment was flattened onto one line, so
     on the next parse the comment swallowed the rest of the expression and the
     body fell back to captured text. `_verbatim_text` now collapses whitespace
     *within* lines and keeps the line breaks.
  3. **Ternary re-spacing was not idempotent** (`VerificationCases.sysml`).
     `_respace_ternary_glue` re-spaced already-spaced text, adding a space per
     round trip (`if  passing  ? …`). It now strips each part before re-joining.
  4. **`case`/`analysis` usages were dropped and printed to stdout**
     (`AnalysisCases.sysml`, `Cases.sysml`). `Package.load_from_grammar` had no
     `CaseUsage`/`AnalysisCaseUsage` branch ("Unknown class … skipping"), and the
     case-family declaration (name + typing) lives in a
     `constraintUsageDeclaration` that the name helper never read — `case c1 :
     CD;` came out as `case;`. Both now load with their names.

- Pins: `tests/issue40_test.py` (9), including the whole-library sweep as the
  acceptance criterion.

## 0.103.1 (2026-11-03)

- **Issue #36: metadata applications now state themselves in the `@graph`.**
  Two shape decisions, both taken against what the implementations actually
  emit — the OMG metamodel generated into `SysML-v2-API-Services`
  (`MetadataUsage extends ItemUsage, MetadataFeature`; `Annotation` carries
  `annotatedElement`/`annotatingElement`), OpenSysML's
  `docs/reference/rdf-mapping.md`, and sysml-toolkit's `INTEROP.md`:
  - **Metaclass (`D'`)**: an annotation node is now typed **`MetadataUsage`**,
    the SysML metaclass, instead of the bare KerML `MetadataFeature`. The two
    are related by inheritance, so a consumer keyed on either finds it.
  - **Link (`B'`)**: the annotation node carries
    `"annotatedElement": [{"@id": <the element it annotates>}]` — the metaclass
    property, on the annotation (not a convenience edge on the anchor, which is
    what I first proposed and then withdrew after checking the tools). For the
    body form the anchor is the element whose body holds the application; for
    the `#M` prefix form, the element being prefixed; for nested elements, the
    nearest one.
  - **Sigil**: `"declaredKeyword": "@" | "#"` records which form the author
    wrote (the visitor now captures it; `metadata m : M;` normalises to `@`,
    which is what its own dump already did).
  - An annotation with an `about` clause keeps its `Annotation` nodes and gets
    **no** derived edge — that clause names its own targets, and the ownership
    edge would state something false.

  Nothing enters the identity space: element ids are byte-identical to 0.103.0
  (95/95 nodes on the probe model), `stable_ids`/`doc_ids`/`reconcile_ids` are
  untouched, `explicit_terms=True` picks the new terms up automatically, and a
  pre-0.103.1 document (typed `MetadataFeature`, no derived edge) still imports
  unchanged.

- Pins: `tests/issue36_test.py` (11).

## 0.103.0 (2026-11-03)

- **Issue #39: binding connectors lost their `binding` keyword and
  multiplicity** — the last blocker for a clean library. Three causes:
  1. the connector's usage-declaration multiplicity (`[1]`) was never read by
     the visitor, so `binding [1] bind …` dumped as `binding  bind …`;
  2. `BindingConnector.dump()` appended the *anonymous* declaration as its own
     token, which is where the double space (and the "the keyword only survives
     by accident" look) came from;
  3. a bare `bind …` was indistinguishable from `binding bind …`, so the dumper
     could invent the keyword. It now travels with the dict
     (`hasBindingKeyword`), and a bare `bind` stays bare.

  The connector's `usageBody` was also hardcoded empty, so members inside
  `binding … { members }` were dropped; they load now.

- **`Succession` had the same two defects** (dumped as `succession  first …`,
  and the optional `succession` keyword was unconditional — `first a then b;`
  came back as `succession first a then b;`). Same fix, same flag. This is what
  made `systems/Flows.sysml` non-idempotent.

- **Library sweep (58 files) after the fix**: 0 raw dicts, and the four
  Quantities/Geometry files plus `systems/Flows.sysml` are clean fixed points.
  Residual stragglers, each its own defect, are filed as **#40**:
  `Actions.sysml` (a succession's `perform` target is dropped → parse error),
  `SampledFunctions.sysml` (an indexed `#(i)` expression emits text the grammar
  rejects), `VerificationCases.sysml` (`if  cond ?` whitespace not normalised),
  and the `CaseUsage`/`AnalysisCaseUsage` skips that print on dump.

- Pins: `tests/issue39_test.py` (21).

## 0.102.9 (2026-11-03)

- **Issue #38: multiple redefinitions lost their comma separator.** `redefines`
  is a comma list, but `Redefinitions.dump()` joined the targets with a plain
  space:

  ```
  attribute :>> ThermodynamicTemperatureUnit::quantityDimension TemperatureDifferenceUnit::quantityDimension {
  ```

  which the grammar rejects. The whole `attribute` line then failed to load, so
  SI.sysml, USCustomaryUnits.sysml and ShapeItems.sysml were never re-parseable —
  even after the last of their raw-dict leaks was removed. Now
  `:>> A::x, B::x`, matching the source.

- **`References` (`::>`) had the mirror-image bug**, one step behind it: that
  operator repeats per target (`::> A ::> B`) and the grammar rejects a comma
  list there, so its dump now repeats the operator instead of joining with a
  space.

- **Library round-trip: 3 of 4 files fixed.** SI.sysml, SIPrefixes.sysml and
  USCustomaryUnits.sysml now dump → parse → dump with no change and no raw
  dicts. ShapeItems.sysml still is not a fixed point, and the remaining diff is
  entirely binding connectors — filed as **#39** (`binding [1] bind …` loses its
  `binding` keyword and multiplicity, a captured-text artifact that only looked
  correct on the first dump).

- Pins: `tests/issue38_test.py` (16).

## 0.102.8 (2026-11-02)

- **Issue #33: grouped exponents were opaque text — calc bodies were
  unevaluable, and unit-expression exponents dumped raw dicts.** A
  parenthesized group had no representation in the expression chain, so the
  emitter fell back to preserving the whole expression as one name:
  `(x^(1/2)+0)` reached the evaluator as the identifier `(x^(1/2)+0)`. It is now
  represented structurally — a `PrimaryExpression` whose base is a
  `SequenceExpression` relationship, the shape `BaseExpression.dump()` already
  renders in parentheses — so the group is *one operand* of whatever encloses
  it:
  - `(x^(1/2)+0)` at `x=9` → **3.0**; `(a+b)^2` → 25.0; `(x*(1+y))^2` → 64.0;
    results stay pint-aware (`x * 2 [m]` → `Quantity(6.0, 'meter')`).
  - The `#31` paren guards are gone: with a real paren node the emitter no
    longer needs a binding-power heuristic, and `tp / (tm * v)`, `-(2 - 5)` and
    `(a or b) and c` all dump as written and are now *structured* rather than
    text.
  - Two dumper defects behind the raw-dict leak:
    `ExponentiationExpression.dump()` converted its right operand as another
    `ExponentiationExpression` (the grammar says `unaryExpression`), so
    `x ^ 2` printed `x ^ {'name': 'UnaryExpression', ...}`; and
    `MultiplicativeExpression.dump()` joined operands with `""`
    (`tp/ (tm* v)`). Both fixed.
  - `const_fold` folds through groups (nested `OwnedExpression`,
    `SequenceExpression`), and the evaluator accepts `^` (SysML spelling) as
    well as `**`.
  - Library effect: the four files that leaked dicts are clean —
    SI.sysml 1085 → 0, USCustomaryUnits 325 → 0, SIPrefixes 35 → 0,
    ShapeItems 104 → 0 — and dump without any stdout output.
  - Pins: `tests/issue33_test.py` (27).

- **Issue #32: keyword-less variant members kept their body at grammar level.**
  `variant 'six cyl' { attribute note : String; }` built the variant element but
  loaded no children, because `Reference.load_from_grammar` returned before the
  shared body dispatch. The dispatch loop in `Usage.load_from_grammar` is now
  `Usage._load_body_members`, and the VariantReference branch unpacks its
  `UsageBody → DefinitionBody` members and loads them through it, so
  `variant.children` really holds the members.
  - Same gap in **action** bodies: `variation action g : A { variant g1; }`
    parsed as `ActionBodyItem → VariantUsageMember`, which neither the visitor
    nor `Action.load_from_grammar` dispatched — the variants existed only in
    the grammar. The visitor now visits `VariantUsageMemberContext`, and the
    action loader routes those members through the shared dispatch with the
    variant chain marked (`is_variant` True). On the OMG corpus this restores
    all four `variant generateTorque*/amplifyTorque*` members.
  - Pins: `tests/issue32_test.py` (9), including the OMG
    VehicleVariabilityModel round-trip.

- **New issue #38 filed** (found here): multiple redefinitions are dumped
  space-joined without repeating `:>>`, which is why SI.sysml / USCustomaryUnits
  / ShapeItems still do not re-parse even with no raw dicts left.

## 0.102.7 (2026-11-02)

- **Issue #31: `assert constraint` bodies dumped glued operators and never
  reached a fixed point.** Three separate defects in the expression emitter —
  only the third was in the report:
  1. **Wrong operand class for the loose boolean layers.**
     `_unwrap_to_layer` handed `OrExpression` the And-layer, `XorExpression`
     the Or-layer and `ImpliesExpression` the tail of a ladder, but each layer's
     grammar class expects the layer immediately BELOW it
     (`orExpression : xorExpression (OR xorExpression)*`). Any expression using
     `or`/`xor`/`implies` therefore put a foreign chain dict into an operand
     slot and the dumper stringified it:
     `a xor b` → `a xor {'name': 'OrExpression', 'operator': [], ...}`.
     Corrected for OR (→ xor), XOR (→ and) and IMPLIES (→ or).
  2. **Parenthesized groups never entered the chain.** `(A and B) xor (C and D)`
     matched no emitter branch, so the *whole* expression collapsed to one
     FeatureReference name. Groups are now unwrapped
     (`_paren_inner_context`, which follows the
     `ownedExpression → primaryExpression → baseExpression → '('
     sequenceExpressionList ')'` wrappers). A group keeps its parens whenever
     its loosest operator binds **no tighter** than the enclosing operator —
     at equal precedence the parens still decide the grouping
     (`tp / (tm * v)` must not become `tp / tm * v`, `-(2 - 5)` must not become
     `-2 - 5`), and a unary prefix over a grouping stays text for the same
     reason.
  3. **The text fallback glued tokens.** `ctx.getText()` concatenates tokens,
     so any preserved expression became unparseable
     (`(a or b) and c` → `(aorb)andc`). The fallback now slices the original
     source (`_verbatim_text`, whitespace-normalised) using the context's
     character interval, so preserved text is the source text.
- **Dumps no longer print on stdout.** `valid_definition` printed the offending
  dict's `name` before raising — on a normal control-flow miss (probing an
  operand against several layer classes). It flooded `sysmlpy ci` with layer
  names; the raise stays, the print is gone.
- Corpus: `VehicleVariabilityModel.sysml` (the reporting file) now reaches a
  fixed point with **no** `language "English"` capture and an operator sequence
  identical to the source (21 operators, `==`/`and`/`xor`).
- Gate: 0 parse failures, **1180** errors (was 1183) / 1706 warnings, PASS —
  the three former text-captured bodies now expose their identifiers to the
  resolver, retiring 5 `UNRESOLVED_EXPRESSION_IDENTIFIER` findings.
- Pins: `tests/issue31_test.py` (11). Known and unchanged: unit-expression
  exponents (`s ^ -1`, `1024 ^ (1/1000)`) still dump their `UnaryExpression`
  dict — a pre-existing leak tracked by issue #33, which the same machinery
  now makes tractable.

## 0.102.6 (2026-11-02)

- **Issue #34 step 7: the `.kerml` half of the library now answers on truth.**
  KerML names were only ever *scraped* — `exists_in_loaded_model` returned
  False for them by design, `library_namespace_table` filtered its candidates
  to `.sysml`, and the regex index carried doc-comment words as names.
  - KerML has no public `Model` loader, but its `parse_to_dict` output is
    already name-shaped (`name` = the declaration KIND, `declaredName` /
    `declaredShortName` = identifiers, `children` = nested members). A symbol
    table is now built directly from that dict
    (`LibrarySymbolIndex._kerml_table_for_file`, process-cached), so
    `VectorFunctions`, `VectorValues`, `ScalarValues`, `Collections` … answer
    with their real members; declarations are represented by a minimal
    `_LibrarySymbol` (name, kind, typed_by, shortname) because there is no
    model element to hand back.
  - `library_namespace_table` accepts `.kerml` candidates, so
    `private import VectorFunctions::*` imports real members; the scraped index
    stays only as the callers' last fallback.
  - `exists_in_loaded_model` consults the KerML table for fingerprinted
    `.kerml` sources (nested members included), so `exists_in_loaded_model(
    "VectorOf")` is True instead of False-with-a-scraped-fallback.
  - The **leaf fingerprint now harvests `.kerml` declarations lexically**
    (`_KERML_DECL_RE`, leading modifiers included: `abstract datatype
    VectorValue`, `in feature v`), so the step-7 path works in a cold process
    that has not built the full symbol index. Before this the kerml leaves
    existed only as a side effect of the index walk, and a step-7 lookup in a
    fresh process silently found no candidates.
  - Gate unchanged by design: 0 parse failures, 1183 errors / 1706 warnings,
    PASS, identical per-code histogram to 0.102.5 — the scraped
    fallback was already resolving these names on the corpus, so step 7 changes
    *how* they resolve (truth, without doc-comment noise), not how many.
  - Pins: `tests/issue34_step7_test.py` (7 — member tables, kernel namespaces,
    the symbol stand-in, `exists_in_loaded_model`, nested members, absence of
    doc-comment words, and an import resolving through the table). Two older
    pins updated to the new truth (`library_model_test`, `issue34_step5_test`).

## 0.102.5 (2026-11-02)

- **Issue #34 step 5: imports resolve against the loaded library model.**
  Phase 1+2 (0.102.0) made the *existence* question answer on truth; this
  release does the same for import **visibility** — a `private import SI::*`
  imports the members the loaded `SI` model really declares, including
  declared **short names** (`attribute <kg> kilogram`), which no scraped name
  list carried.
  - `SymbolTable._walk_element` registers declared short names for every
    element (not just library ones), so `attribute <x> foo : Real;` makes `x`
    a real name in its own namespace too.
  - `SymbolTable.lookup_member`/table descent unchanged; the library table is
    built **shallow** (direct members, no recursive import walk) and cached per
    namespace. A table that resolved its own imports walked the whole library
    closure: **248 s cold** on a two-import model, which is why the earlier
    attempt was deferred. Shallow costs ~1–2 s per namespace (DFA-warm) and
    leaves a facade's re-exported members to
    `exists_in_loaded_model` — they still resolve as references (the residual
    is the import-*suggestion* warning for a re-exported name, documented
    below).
  - Re-entrancy guard (`_namespace_table_building`) so two library files that
    import each other cannot loop; `.kerml`-only namespaces (e.g.
    `VectorFunctions`) keep the scraped fallback unchanged (step 7 will
    model-load them).
  - **Gate delta** (bundled library + fixtures, 99 files): errors **3369 →
    1183**, warnings **2961 → 1706**, PASS, 0 parse failures. Per-code:
    UNRESOLVED_EXPRESSION_IDENTIFIER 3180 → 1006, IMPLICIT_LIBRARY_IMPORT
    2598 → 1343, UNDEFINED_SYMBOL 58 → 46; **every other code unchanged**
    (nothing increased, nothing suppressed).
  - Cost: a cold `analyze` on a library-importing model 28.9 s → 39.5 s (the
    table builds for the imported namespaces); warm analysis unchanged
    (~0.0 s). Persisting tables across processes (step 6) is now a
    cost-optimisation, not a prerequisite.
  - Pins: `tests/issue34_step5_test.py` (7 — unit short names, facade truth
    fallback, short names in the table, element-valued members, the `.kerml`
    fallback, user-model short names, and a namespace no library defines still
    warns).
  - Plan record updated: `docs/v0.102-library-model-resolution.md`.

## 0.102.4 (2026-11-02)

- **Issue #29: interface ends are first-class children and keep their
  typing.** `interface def I { end e1 : PD; end e2 : PD [1..*]; }` built the
  `Interface` with **zero children**, kept the ends only in
  ``Interface.ends`` as ``(name, None, None)``, and dumped ``end e1;`` — the
  declared type, multiplicity and flags were gone from the model *and* the
  text.
  - New public element **`InterfaceEnd`** (also exported as
    ``sysmlpy.InterfaceEnd``): `name`, `typed_by_name`, `multiplicity` (as
    written, e.g. ``[1..*]`` / ``[0..1] ordered nonunique``), `reference`
    (the ``::> a.b`` chain as written), plus ``typed_elements`` /
    ``reference_elements`` lazy resolution (the issue #23 ``*_elements``
    rule: unambiguous names only). Ends appear in ``iface.children``;
    ``iface.ends`` / ``iface.iface_connections`` keep their old shapes, now
    with the type filled in.
  - `Interface.load_from_grammar` reads the ``: T`` typing
    (``Typings → TypedBy``) and the multiplicity part (bounds plus
    ``ordered``/``nonunique``) that it previously dropped.
  - The rebuild that serializes an interface body
    (``Usage._ensure_body``) emits each end through one shared builder
    (``_interface_end_body_item``) in the visitor's own shape
    (``InterfaceBodyItem → InterfaceOccurrenceUsageMember →
    InterfaceOccurrenceUsageElement → DefaultInterfaceEnd → Usage``), with
    the Typings and ``::>`` chain specializations and a rebuilt
    ``MultiplicityPart`` — so the body no longer degrades on every dump and
    ``dump → parse → dump`` is a fixed point. Children take precedence; the
    ``self.ends`` path remains for programmatic ``add_end()``.
  - Dump glue: ``InterfaceUsageDeclaration`` carried a literal newline in
    its ``connect`` keyword, so ``interface ib connect a to b;`` came out as
    ``connect\\n a to b;``.
  - Fixed en route (pre-existing, proved on 0.102.3): a **programmatically
    built** ``Interface`` raised ``AttributeError: 'NoneType' object has no
    attribute 'get_definition'`` from ``Model.dump()`` because
    ``Interface.grammar`` stayed ``None``; ``Interface._get_definition`` now
    synthesizes a body-less grammar object.
  - Pins: `tests/issue29_test.py` (7 — reporter model, typing in the dump,
    multiplicity/flags round trip, ``::>`` chain, usage-with-body, single-line
    ``connect``, programmatic definitions and usages).
  - Gate unchanged: 0 parse failures, 3369 errors / 2961 warnings, PASS.
    Affected suites 713 passed; full suite 1822 passed / 79 skipped.

## 0.102.3 (2026-11-01)

- **Issue #35: the KerML parser shares the persistent DFA cache.** `dfa_cache`
  covered only the SysML parser, so every KerML corpus run and every
  library-index walk re-derived the prediction structures cold
  (`Occurrences.kerml` ~14 s per parse, every process).
  - The cache is now per grammar family: each target has its own key and file,
    derived from its own serialized ATNs (plus ANTLR runtime + version), so a
    SysML grammar change can never invalidate or corrupt the KerML cache and
    vice versa. SysML keeps its historical `dfa-<key>.pkl` name (caches written
    by earlier releases stay valid); KerML writes `dfa-kerml-<key>.pkl`.
  - A target is only loaded/saved when its parser actually ran in the process
    (`used`), so a SysML-only run never imports the KerML classes or touches
    its file.
  - **Exit-time re-save:** the once-per-process save landed after the FIRST
    parse of a run, so a library-index walk persisted 558 of the 1,622 states
    it warmed. `maybe_load`/`maybe_save` now register an `atexit` hook that
    re-saves each used target when its in-process DFA is strictly warmer than
    the file — the multi-file walk converges instead of half-caching.
  - Measured (fresh processes, bundled library): `LibrarySymbolIndex.get_symbols`
    51 s → 26 s; the analysis that follows a warm index 59 s → 1.7 s;
    `Occurrences.kerml` 13.7 s → 3.3 s; full test suite 34m44s → 23m04s.
  - `dfa_cache` API: `cache_key/cache_file/load_dfa_cache/save_dfa_cache/
    maybe_load/maybe_save/stats` take an optional `target` (`"sysml"` default,
    so every existing call and cache stays valid); `targets()` lists the
    families. Cache problems still never break a parse (`maybe_*` swallow).
  - Fixed en route: the generated parsers define `serializedATN()` at MODULE
    level — keying on the class attribute raises `AttributeError`, which the
    new `_serialized_atn()` resolves (module first, class fallback).
  - Docs: README's "Parse Performance and the DFA Cache" now covers both
    grammars and the measured numbers.
  - Pins: `tests/issue35_test.py` (7 — per-target keys/files, save→load, the
    SysML/KerML file isolation, the disable flag, the never-raise contract, and
    a subprocess pin that the exit hook persists the whole corpus walk). The
    `dfa_cache_test` monkeypatch of `cache_file` accepts the new `target`
    keyword.
  - Gate unchanged: 0 parse failures, 3369 errors / 2961 warnings, PASS. Full
    suite 1815 passed / 79 skipped.

## 0.102.2 (2026-11-01)

- **Issue #30 (reported downstream by the CARTA team): allocation usages and
  definitions keep their body members.** `allocate p to q { attribute note :
  String; }` built the `Allocation` element with **zero children** — the body
  member was absent from the model, and the dump kept it only by re-serializing
  the parsed grammar — so a consumer reading allocations (their `repro_01`) saw
  nothing inside them. No exception, no visitor warning.
  - Visitor: `allocationUsage` hardcoded an empty `DefinitionBody` — the same
    defect the connection fix closed in 0.99.5. It now fills the body through
    the shared `usageBody` helper (`_connection_usage_body_items`, whose
    docstring now records that `allocationUsage` has the same shape).
  - Loaders: all three sites assigned `element.grammar` directly instead of
    calling `load_from_grammar`, so nothing was ever flattened — the
    package-level definition and usage (`definition.py`), the nested usage in a
    definition body, and the behavior-body path (`usage.py`). All four now use
    the shared loader.
  - Dump: `AllocationUsage.dump` joined unstripped parts, emitting
    `allocate p to q  {` (double space); it now strips like its base class.
  - Serialization safety: a **parsed** allocation keeps its parsed body
    authoritative (`Allocation._ensure_body` returns early), because rebuilding
    from children loses what no child models — redefinition-carrying ends
    (`end :>> source : Wheel;`, the 0.98.1/PR#18 pin) and inner
    `allocate source.xs to target.y;` statements. Programmatic elements still
    rebuild from children as before.
  - Pins: `tests/issue30_test.py` (6 — usage body, definition body, nested
    usage, visitor-dict body, dump→parse→dump fixed point, empty bodies
    unchanged).
- **LSP subprocess test budget 120 s → 300 s, with the cost documented.** The
  end-to-end test spawns a cold server that pays the scraped library index
  (.kerml parse, ~55 s; #35 caches it) plus the first `SI.sysml` load (~60 s
  when the DFA cache has no entry for that family — the cache file is keyed by
  the sysmlpy version, so the first run after every release is cold). It passed
  at 119.9 s against a 120 s timeout: a latent flake, not a measurement. No
  analysis-cost change.
- Verified: affected suites 527 passed; gate unchanged (0 parse failures, 3369
  errors / 2961 warnings, PASS); full suite 1808 passed / 79 skipped.

## 0.102.1 (2026-10-31)

- **Issue #37 (reported by failys): qualified references into an IMPORTED
  namespace resolve.** `::> type = InterfaceType::required;` — with
  `InterfaceType` visible only through `private import LIB::*` — was
  reported as `UNRESOLVED_EXPRESSION_IDENTIFIER`, twice per use (the
  value-owning `Port` and the redefining `Reference`).
  - Root cause: the qualified-name descent resolved the head name, then
    asked `_find_symbol_owner(head)` — which answers *where the name is
    visible* (the importing scope) — and looked for the namespace in that
    scope's `_children`. An imported namespace's member table belongs to
    its DEFINING package (`LIB::InterfaceType`), so the descent never
    reached `required`.
  - Fix: `SymbolTable` records element → member-table at build time
    (`_element_scopes`, kept on the root table; `_scope_for_member`
    consults it after the existing child/owner lookups), and all three
    descents use it (`_resolve_qualified_name`, `_find_namespace_table`,
    `_is_resolved`). The final segment stays "the resolved element" — no
    child namespace is required for it.
  - Not leniency: a bogus member (`E::nope`) is still reported, and the
    reporter's model validates clean under Open-MBEE's OpenSysML
    (`-validate -strict`), confirming the finding was ours.
  - Pins: `tests/issue37_test.py` (5 — the reporter's model, named-import
    and same-package forms, the negative case, and a symbol-table pin that
    the resolver returns the `EnumeratedValue` member).
  - Gate unchanged: 0 parse failures, 3369 errors / 2961 warnings, PASS
    (identical per-code histogram — the pattern does not occur in the
    bundled corpus). Affected suites 372 passed; full suite 1802 passed /
    79 skipped.

## 0.102.0 (2026-10-31)

- **Issue #34 (phase 1+2): the analyzer's library fallback resolves
  through loaded library MODELS**, not the scraped name index.
  - `LibrarySymbolIndex.exists_in_loaded_model(name)` — a leaf → file
    fingerprint picks the smallest candidate set; each candidate loads
    once per process through the public pipeline and answers on truth:
    re-export facades (`ISQ` → `ISQBase`), star-imported members
    (`import SI::*` + bare `kg` SHORT names, `<Gy> gray`), and unit
    members classify correctly. Doc-scraped false leaves can no longer
    prove existence.
  - The fingerprint is **lexical** (packages, definitions, member usages,
    `<short>` names — one line scan, 0.3 s over the bundled library) and
    is shared with the index walk via `_leaves_on_line`, so the two
    cannot drift. A cold resolver need therefore no longer pays the
    scraped index's .kerml parse: facade-model `analyze` 56 s → 4 s cold,
    LSP diagnostics subprocess 120 s → 66 s (the residual is the .kerml
    index pass, #35), `tests/library_model_test.py` 156 s → 68 s.
  - Wired into both resolver fallbacks and the `UNRESOLVED_IMPORT`
    validators (leaf-level checks).
  - Gate deltas (baseline 7890 errors / 940 warnings → PASS; fresh run
    this release: 0 parse failures, 3369 errors / 2961 warnings):
    UNDEFINED_SYMBOL 2079 → 58, IMPLICIT_LIBRARY_IMPORT 577 → 2598 — the
    2,021 moved findings are unimported library-type uses inside the
    bundled sources, re-classified from error (undefined symbol) to
    intentional-import warning (advisory); UNRESOLVED_EXPRESSION_
    IDENTIFIER 5640 → 3180 (the last 102 are unit SHORT names — `ft`,
    `lb`, `lbf`, `Btu_IT` … — that the shared harvester now fingerprints);
    UNRESOLVED_IMPORT 57 → 17. Every other code unchanged. Nothing
    suppressed; parse failures 0.
  - Only .sysml sources model-load this phase; the .kerml half stays
    index-backed until its DFA cache (#35). **Deferred follow-up
    (documented):** model-resolved import visibility (fresh SymbolTables
    over library files) exploded warm analysis cost (~100 s/analysis
    warm) when wired; deferred until the tables persist across
    processes — `docs/v0.102-library-model-resolution.md` steps 5–7.
  - Pins: `tests/library_model_test.py` (6).

## 0.101.0 (2026-10-31)

- **Issue #27 (decision shipped): deterministic object-model identity.**
  Anonymous members keep `name=None` — the per-parse `uuid4()` name mint
  (17 sites: `Usage`/`Package` defaults, six class overrides, the
  visitor's `Requirement_`/`UseCase_`/`Interface_`/`Case_`/`AnalysisCase_`
  /`VerificationCase_` prefixes) is gone; uuid churn in downstream
  identity maps is over. Durable identity is UUIDv5 in the ID slot:
  - `sysmlpy.stable_ids(model)` → `{element: "sysml:<uuid5>"}`,
    `element.stable_id` convenience; declared elements join through the
    stable export's `#qn_registry` and agree **exactly** with their
    `@id` in `to_interchange(model, stable_ids=True)` — nested members
    and same-name sibling groups included (pinned).
  - Anonymous members derive from the nearest declared ancestor +
    structural path (public-tree `children:<index>` version of the
    exporter's dict-tree path — documented bound:
    `docs/stable-identities.md` §6, option D).
  - The `Model` root keeps its documented per-parse uuid (not a member;
    never serialized as content).
  - Registry defect fixed en route: the `#qn_registry` side table stored
    a literal `...` placeholder for same-name sibling groups' second+
    occurrences, keyed by the raw dict-tree qn; it now keys
    `"<deduped-qn>#<index>"` with the actual node id (the object-model
    mirror relies on that join).
- Pins: `tests/issue27_id_test.py` (no uuid names, no churn across
  parses, export agreement incl. nested members, `stable_id` property,
  distinct ids in name-collision groups, anonymous determinism).

## 0.100.1 (2026-10-31)

- **Issue #25 emission gaps, all fixed** (downstream report):
  1. Keyword-less variant members (`variant automatic;`,
     `variant 'six cyl' { … }` — grammar `VariantUsageElement →
     VariantReference`) dropped from the model. They now build `Reference`
     children of the variation with `is_variant` set and the referenced
     chain on `variant_reference` (naming follows the bare-reference
     convention: the chain makes the member addressable, exactly how the
     OpenSysML oracle resolves them), and re-emit the `variant` keyword.
  2. Enumerated values (`enum def Color { a; enum b; }`, §7.8.2) reached
     the grammar dict but never the model — values are now
     `EnumeratedValue` children of the Enumeration (`keyword` preserved);
     serialization unchanged.
  3. `ref part r : X;` had no `is_reference` — the `BasicUsagePrefix` REF
     token now sets ``Usage.is_reference``; kind-less elements are
     referential by construction (§7.6.4).
  4. Kind-less usages with a prefix chain (`private ref #M z1;`,
     `abstract #M z2;`, `private #M z3;`) dropped. They build Reference
     elements carrying the `#M` metadata annotations, and re-emit
     visibility + `ref`/flags + `#M` in source order (REF-less forms keep
     REF-less dumps; no spurious `ref`).
  5. refPrefix flag tokens (`abstract`/`variation`/`derived`/`constant`)
     dropped from kind-less members on dump (`abstract z2;` → `z2;`).
     Also `constant` re-emits as `constant` — the textual keyword; the
     `isReadOnly` field name is a historical misnomer (`readonly` is not
     in the grammar; the OpenSysML oracle rejects `readonly x;`).
- Member-level visibility rode to the semantic layer for these members
  (`private` on a body member was dropped); body-member visibility
  round-trips now.
- The OMG `Variability Examples/VehicleVariabilityModel.sysml` corpus
  parses with the variant forms emitted (pinned in
  `tests/issue25_test.py`). Pre-existing, out of scope: assert-constraint
  expression bodies still glue on the first dump; whole-file dump
  identity is not asserted there.

## 0.100.0 (2026-10-30)

- **Relationship endpoints are on the object model** (issue #23, downstream
  report from the CARTA team). All four relationship usages parsed with the
  endpoints on the grammar object only; the public elements now carry them.
  1. `Dependency.clients` / `.suppliers` — name lists as written (the grammar
     kept them since issue #4 / PR #7; the loader never read them), plus
     `client_elements` / `supplier_elements` resolving lazily (unambiguous
     names only).
  2. `Allocation.source` / `.target` — first/second end of a binary
     `allocate a to b;`; an n-ary `allocate (a, b, c);` reports all ends as
     `source` (grammar `AllocationUsage.connectorPart`, present since issue
     #5 / PR #6) plus `source_elements` / `target_elements`.
  3. `Requirement.requirement` / `.satisfying` — the `satisfy R by S;`
     endpoints (`ors` / `ssm`) and `is_satisfy` / `satisfy_elements()`. The
     satisfy wrapper is now built through `load_from_grammar` (its endpoints
     were previously unreachable because the loader was bypassed).
  4. `VerificationCase.verified_requirements` and a `Verify` child element
     per `verify R;` member (the only grammatical home for `verify` is the
     objective's requirement body). `traceability.verified_by` is populated
     from the same edges — previously always empty (issue #27 item 3).
- **Metadata applications** (issue #24, same report).
  - `metadata m : M about X, W;` — `Metadata.annotated` (names as written),
    `annotated_elements` (lazy), `type_name`; the grammar carries these since
    the issue #3 work, the public element never read them.
  - `@M { w = 1; }` inside any definition/usage body attaches to the owning
    element via `element.annotations` (list of `Metadata`, each with
    `type_name`, `values`, `value_text`), never uuid-named, never a child.
  - `#M part def Y;` — the `PrefixMetadataMember` is captured on the
    occurrence prefix (`prefixMetadata` on both occurrence prefix grammar
    classes), attached like `@`, and re-emitted as `#M` on dump.
  - Serializer: `@M { w = 1; }` dumped as `@ : M {w=1;};` (not re-parseable
    inside a definition body — the `:` belongs between a declared name and
    its type, and a braced metadata body carries no terminator); `metadata
    m : M about X;` dumped with a double terminator; `#M part def Y;` lost
    the prefix. All three fixed; annotations survive dump → parse → dump.
  - `diff` signatures and `traceability` unaffected except where noted in
    0.99.7.
- Multi-line `doc` comments aligned under their first line gained one indent
  level per dump → parse → dump cycle (CARTA round-trip finding, closing the
  last issue #26 item): `Documentation.dump` now renders continuation lines
  flush at the member indent, like anonymous block comments already did.
  Pinned as `test_issue26_multiline_doc_indent_is_idempotent`.
- New example `examples/metadata_and_endpoints.py` (the acceptance script for
  #23/#24: endpoints, verification, traceability, all three metadata
  notations). `to_interchange` → `from_interchange` round-trips a model
  carrying all of them; annotations are deliberately not exported yet
  (`@graph` shape change deferred to the interop increment, see
  `docs/v0.100-endpoints-and-metadata-plan.md`).

## 0.99.7 (2026-10-30)

- **`flow` usages reach the model** (issue #26, downstream report from the
  CARTA team). A package-level `flow x from p to q;` never became an element:
  `Package.load_from_grammar`'s body navigation only unwrapped a *wrapped*
  usage member (`PackageMember → UsageElement → …`), while a flow member
  arrives bare (`UsageElement → OccurrenceUsageElement → StructureUsageElement
  → FlowConnectionUsage`), so it fell through to `continue`. Three more
  defects came out with it:
  1. `FlowEndSubsetting.dump` appended a literal `.` to the end's qualified
     name, gluing `flow x from p. to q.;` (unparseable); the separator now
     lives in `FlowEnd.dump` and only before a feature-chain part.
  2. Both flow builders hardcoded an empty `DefinitionBody`, so
     `flow x from p to q { attribute note : String; }` lost its members; the
     body is flattened from `ctx.definitionBody()`.
  3. The flow element was built by assigning `grammar` instead of calling
     `load_from_grammar`, which is what loads body members; the identifier is
     now read through `FlowConnectionDeclaration` (one level deeper than a
     plain `UsageDeclaration`), so the element carries its declared name
     instead of a uuid.
  `to_interchange` on a model with a flow now round-trips.
- **`dfa_cache` env var spelling** (issue #27): read `SYSSMLPY_DFA_CACHE`
  (three S) only — a misspelling that never matched the package name.
  `SYSMLPY_DFA_CACHE` is canonical now; the old spelling stays as an alias.
- **`traceability.satisfied_by` carries qualified names** (issue #27): it held
  the reference exactly as written (`['S']`) while `qualified_name` was
  qualified (`P::R`), so equal short names in different packages collided
  downstream. Unambiguous references are recorded qualified; ambiguous ones
  stay as written. `as_traceability_matrix_view(elements=[...])` still accepts
  short names.
- `verified_by` stays empty for `verify` inside an objective — there is no
  Verify element to read yet (issue #23).
- `diff` signatures follow: a trace edge now reads `satisfy:P::T::v`
  (qualified) instead of `satisfy:v`, which makes the signature stable across
  packages with colliding short names.
- Regression: `tests/issue26_test.py` (6), `tests/issue27_test.py` (6); two
  `diff_test` and four `traceability_test` pins updated to the qualified form
  (they documented the old behaviour).

## 0.99.6 (2026-10-30)

- **`DUPLICATE_NAME` no longer fires across namespaces** (issue #22, Shamal
  Faily). A usage's body members were registered in the *enclosing package's*
  scope, so `part aComposite : Composite { :>> description = …; }` next to
  `connection aConnection … { :>> description = …; }` looked like two
  same-named members of ARCH. KerML's `Type` specializes `Namespace`: every
  typing element, usage included, is the namespace of the members it owns.
  A single predicate (`owns_namespace`) now decides this for all six walkers
  (symbol table, reference collector, expression-identifier and
  expression-type collectors, and the duplicate check), so table scopes and
  scope paths cannot drift apart. The finding also names the scope
  (`Duplicate name 'x' in namespace 'P::A'`, previously a bare "in
  namespace").
- The same leak was the single biggest source of analyzer noise on the
  bundled standard library: `sysmlpy ci src/sysmlpy/library tests/fixtures`
  goes from **1018 DUPLICATE_NAME findings to 0**, and
  `UNRESOLVED_EXPRESSION_IDENTIFIER` from 5736 to 5643 (body-local names now
  resolve in their owner's scope instead of by accident). One new
  `UNDEFINED_SYMBOL` appears — `unitConversion` in
  `domain/Quantities and Units/SI.sysml` — which previously resolved to
  *itself* through the leak; it is a member of the library's `Unit` type,
  which the name-indexed library fallback cannot resolve (the known
  model-loading gap, unchanged).
- Cross-checked against Open-MBEE's **OpenSysML** (Go, built from
  `~/proj/third_party/OpenSysML`): `sysml -validate` on the reporter's file
  reports no duplicate-name diagnostic. It does report two genuine issues
  this analyzer does not check yet — a connection usage needs its own two
  ends (`connection c : CD;` is rejected even when `CD` declares ends), and
  a member redeclaring an inherited feature name needs `:>>` — logged for a
  follow-up increment.
- Regression: `tests/issue22_test.py` (5: the reporter's model, same name in
  two usages, duplicate inside one usage body, duplicate in one definition,
  duplicate at package level).

## 0.99.5 (2026-10-30)

- **Connection-usage members no longer drop from the model** (issue #21,
  Shamal Faily). `connection aConnection subsets connectors : Connection {
  :>> description = "…"; ref template = sharedTemplate; }` dumped as bare
  `connection aConnection : Connection;`, and `connection connectors :
  Connector [1..*]` lost its multiplicity. Three independent visitor gaps:
  1. `_make_nested_connection_usage_dict` used `_build_specialization_from_fsp`,
     a duplicate partial builder that understood typings only and hardcoded
     `multiplicity: None`. Both connection builders now use the shared
     `_build_full_specialization_from_fsp` (typings / redefinitions /
     subsettings / references / multiplicity) and the duplicate helper is
     gone — the corpus reaches only one copy, so a second copy is latent
     divergence.
  2. Both connection builders hardcoded an empty `DefinitionBody`. A
     `connectionUsage` hangs its body off `ctx.usageBody()` directly, which
     `_get_usage_body_items` never reaches; `_connection_usage_body_items`
     now flattens it.
  3. `_make_reference_usage_dict` read `usage.valuePart()` although the value
     part rides on `usage.usageCompletion()` — `ref template =
     sharedTemplate;` lost its value everywhere, not just in connections.
  Semantic layer: a connection usage's body items were also dropped from the
  public tree (`UsageBody` nests its items one level down in `body.body`, and
  a usage-shaped member with no `children` was skipped by the body dispatch).
  `Connection` children now carry the body members.
- **Imports are visible inside the importing namespace** (issue #20, same
  reporter). `private import LIB::*;` in package ARCH resolved at package
  level but reported `UNDEFINED_SYMBOL` for a type used inside
  `part def ArchObjt` — `SymbolTable.lookup` hid privately-imported members
  from every child scope. KerML 1.0 (7.2.5.4) restricts a private import's
  visibility *outside* the namespace, not inside its own body
  (`import`-re-export still propagates only public/protected imports, so a
  sibling package still sees nothing). Consequences: the explicit
  `private import ScalarValues::*;` also stops producing bogus
  `IMPLICIT_LIBRARY_IMPORT` warnings.
- **Semantic feature harvesting walks the wrapper chain** instead of a fixed
  three-level descent, and understands usage-shaped members that carry their
  own `declaration` (`ConnectionUsage`, `InterfaceUsage`, …) — `connection
  connectors : Connector;` never entered `Composite`'s feature set, so a
  legitimate `subsets connectors` reference reported UNDEFINED_SYMBOL once
  the visitor stopped hiding it.
- **A context-type member beats the library simple-name fallback**: a user
  feature whose name also exists somewhere in the bundled library (e.g.
  `VectorFunctions::VectorOf::components`) is a model symbol, not an implicit
  standard-library reference. The `IMPLICIT_LIBRARY_IMPORT` message now names
  the real library package (`Connections::Connection`, not
  `ScalarValues::Connection`).
- Dump glue (same family as the 0.99.3 serializer sweep): `Subsettings.dump`
  emits `:> X` (was `:>X`), `SubclassificationPart` no longer doubles the
  space after `:>`, `DefaultReferenceUsage` joins its terminator
  (`= "x";` not `= "x" ;`), and `ReferenceUsage` no longer prefixes every
  `ref …` line with a space from an empty ref prefix.
- Regression: `tests/issue20_test.py` (5) and `tests/issue21_test.py` (6,
  incl. the reporter's full reproducer and a re-parse idempotency check).

## 0.99.4 (2026-10-29)

- **`part def`-body feature-value members no longer drop from the
  model** (issue #19, Shamal Faily). A `:>> feature = value;` member
  sharing its body with a sibling (the ARCH reproducer's
  `:>> description = "ArchObjt";` next to
  `part aTemplate subsets templates : RefinedTemplate;`) parsed but
  vanished from `model.dump()` — the shared body flatten had no
  `DefaultReferenceUsage` dispatch, so the member was not rebuilt
  (bare members survived only by luck of an untouched rebuild). The
  shared body walker now builds a `Reference` child, and
  `Reference.load_from_grammar` handles the `DefaultReferenceUsage`
  shape (name/type from the `:>>` chain, value kept in the grammar
  for byte-faithful re-serialization).
- `Reference._typed_by_name` for a bare redefinition member resolves
  to the redefined feature (`find()` navigation works).
- Regression: `tests/issue19_test.py` (3, incl. the full ARCH
  reproducer and body-order permutations). Full suite 0 failed.

## 0.99.3 (2026-10-29)

- **Annex A dump round-trip (Vehicle Example, issues reported by
  Luciano Kruk — SYSMLPY_099_ANNEX_A_UPSTREAM_ISSUES.md)**: the dump
  of a model whose source parses emitted unparseable text in four
  shapes. Fixed in the grammar-class serializers:
  1. `Usage.dump` / `UsageCompletion.dump` joined the declaration,
     `default` valuepart, and body with no separator —
     `attribute :>> cargoMassdefault 0[kg];` (also the
     expression-valued and the `subject ... default` forms) — joins
     are space-separated now.
  2. `FeatureDeclaration.dump` glued the identification onto the
     specialization (`shankPort:>>`, `I: WheelHubInterface`) — space
     separated.
  3. `InterfaceUsage.dump` dropped the statement terminator for
     body-less usages (`interface I : X` unparseable on reparse).
  4. `InterfaceEnd.dump` emitted connector-end cross multiplicities
     AFTER the feature chain; the grammar
     (`connectorEnd : (ownedCrossMultiplicityMember)? (name (::>)?
     ownedReferenceSubsetting)`) requires them FIRST — now
     `[1] lugNutCompositePort ::> wheel1.lugNutCompositePort`.
  Result: the complete Annex A model parses (no recovery warnings),
  its dump reparses cleanly, and 7 regression tests pin every form
  (`tests/annex_a_roundtrip_test.py`, incl. the withdrawn
  trailing-multiplicity form being rejected deterministically).
  Note: the report's issue 4 misquotes the source — the Annex A
  connect lines (640/642) already use the normative LEADING
  multiplicity form; the trailing form is upstream-withdrawn.
  Residual (cosmetic, not in scope): doc-comment text re-wraps
  whitespace on round trip.

## 0.99.2 (2026-10-29)

- **pyproject: the ``boxes`` extra's constraint broke Poetry/pip
  metadata** — ``boxes = ["diagramboxes (>=0.15.1)"]`` violates
  Poetry's extras pattern (must be a bare name); it also referenced
  a dependency never declared. Fixed:
  ``diagramboxes = { version = ">=0.15.1", optional = true }`` plus
  ``boxes = ["diagramboxes"]`` — the first ``sysmlpy[boxes]``
  install that actually pulls diagramboxes.
- **boxes_view: an actionable error for stale diagramboxes
  environments** (issue #17). The v2 action-flow glyphs
  (``chamfer=`` octagons, ``action_start()`` solid diamonds) need
  diagramboxes >= 0.15.1; the ``boxes`` extra used to be
  unconstrained, so stale environments surfaced 23 raw
  ``TypeError: Diagram.add_node() got an unexpected keyword
  argument 'chamfer'`` failures. ``as_action_flow_view_boxes`` now
  capability-checks ``Diagram.add_node`` and raises an ImportError
  with the upgrade line; the extra is pinned
  ``diagramboxes (>=0.15.1)``. Tests:
  ``boxes_view_test.py::TestDiagramboxesVersionGuard`` (2; the file
  is 71 green with diagramboxes 0.18.5).

## 0.99.0 (2026-10-28)

- **Variation / variant / abstract round-tripping** (the
  SysML-v2-Release Vehicle Example, "SysML v2 Spec Annex A
  SimpleVehicleModel.sysml"): the usage-level ``abstract``/
  ``variation`` ref-prefixes were parsed but dropped (a bare
  ``abstract part family`` produced NO prefix dict at all) and every
  ``variant part/attribute x`` member inside a variation body was
  silently dropped — the same silent-loss shape as the earlier
  message-in-body bug. Fixed end to end: the ref-prefix extractors
  now carry ``isAbstract``/``isVariation`` for both the occurrence
  and usage dict paths; the definition/usage body walkers dispatch
  the ``VARIANT variantUsageElement`` alternative through a new
  ``VariantUsageMember`` wrapper (grammar class + dump emits
  ``variant ``); the semantic model carries ``is_variant`` /
  ``is_variation`` / ``is_abstract`` on Usage elements, and the
  dumps re-emit the keywords so parse -> dump -> reparse is stable.
- **Helper functions**: ``Usage.variants()`` — the variant members
  of a variation; ``Usage.variant_types()`` — the types referenced
  by ``variant part x : T`` members, resolved against the model tree
  (mirrors the corpus' ``variant part
  transmissionAutomatic:TransmissionAutomatic``).
- Known pre-existing (unchanged): the Annex A full-dump reparse
  still fails at 0.98.0 — value parts concatenate
  (``massActualdefault 0[kg]``) and bind connectors serialize as
  ``[1] to ... [1]`` — tracked separately from this change.
- tests/variation_variant_test.py: 9 tests incl. the corpus file.

## 0.98.1 (2026-10-28)

- **Interchange export keeps `:>>` redefinitions/typing on unnamed
  end features** (PR #18): an `allocation def` re-exported through
  `to_interchange`/`dump()` dropped the end redefinition/typing and
  the dump reparse failed; the ANTLR dict builder
  (`_make_end_feature_usage_dict`) now extracts specialization from
  the direct featureDeclaration too (via
  `_build_full_specialization_from_fsp`, the typings/redefinitions/
  subsettings/references builder) and merges in textual order.
  Regression: `tests/interchange_test.py` `TestAllocationEndExport`
  (round-trip, dump content, dump reparse, CLI exit code).
- Includes 0.98.0 (the interaction def/usage grammar fix + the
  message ends/payload carrying).

## 0.98.0 (2026-10-28)

- **Interaction definitions/usages parse (the `interaction def` rule).**
  The generated grammar's `interaction` rule
  (`typePrefix INTERACTION classifierDeclaration typeBody`) rejected
  every `interaction def X { ... }` form (and even a bare
  `interaction T;`) - the rule now follows the part/occurrence shape:
  `interactionDefinition : occurrenceDefinitionPrefix INTERACTION DEF
  definition` + `interactionUsage : occurrenceUsagePrefix INTERACTION
  usage`, dispatched in `definitionElement`/`structureUsageElement`;
  the parser regenerated with the bundled 4.13.2 jar.

## 0.97.1 (2026-10-16)

- **Boxes action-flow view: v2-native glyphs** (with diagramboxes
  0.15.x-0.17.x): action usages/definitions render as chamfered
  octagons and succession starts as the solid v2 start diamond;
  named succession statements (`succession s1 first start then b;`)
  bind their keyword ends (start/done/terminate) to the control
  primitives, parented to the anchor action's owner box. Duplicate
  flow/succession edges from wrapper re-collection are deduped
  (`_edge_once`). Example: `examples/v2_action_flow_poc.py`
  (validated 10/10 against the Intro deck's providePower figure).
- Fixes the stale `__version__` string (shipped 0.96.4 inside the
  0.97.0 wheel).

## 0.97.1 (2026-10-16)

- **Boxes action-flow view: v2-native glyphs** (with diagramboxes
  0.15.x-0.17.x): action usages/definitions render as chamfered
  octagons and succession starts as the solid v2 start diamond;
  named succession statements (`succession s1 first start then b;`)
  bind their keyword ends (start/done/terminate) to the control
  primitives, parented to the anchor action's owner box. Duplicate
  flow/succession edges from wrapper re-collection are deduped
  (`_edge_once`). Example: `examples/v2_action_flow_poc.py`
  (validated 10/10 against the Intro deck's providePower figure).
- Fixes the stale `__version__` string (shipped 0.96.4 inside the
  0.97.0 wheel).

## 0.97.0 (2026-09-30)

- **CI integrations: GitHub Actions, GitLab CI, pre-commit (new
  `sysmlpy ci` subcommand).** One engine (`src/sysmlpy/ci_check.py`)
  behind every integration, one exit-code contract: 0 clean, 1
  findings at/above the failure level (parse failures always block),
  2 operational error.
  - **Parse gate (blocking, always on):** every `.sysml`/`.kerml` file
    must parse (`.kerml` via the KerML grammar). Syntax errors carry
    `file:line:col`.
  - **Semantic gate (advisory by default, `--semantic strict`
    opt-in):** findings are reported and labeled, but never fail the
    check by default — the bundled standard library is symbol-indexed,
    not model-loaded, so re-export facades (`ISQ`) and unit usages
    (`SI::*`, `kg`, `['m/s²']`) are known false-positive classes
    (28/71 valid-corpus files). Promote per-codebase once clean; the
    `known_limitation` flag in JSON output identifies the classes.
  - **GitHub reusable workflow** `.github/workflows/sysml-check.yml`
    (`uses: mycr0ft/sysmlpy/.github/workflows/sysml-check.yml@vX.Y.Z`)
    with DFA-cache restore for fast re-runs; also dogfoods on this
    repo's pushes/PRs (gating the bundled library + showcase fixtures).
  - **GitLab template** `.gitlab/sysml-check.gitlab-ci.yml`
    (`include: project: mycr0ft/sysmlpy, file:
    .gitlab/sysml-check.gitlab-ci.yml`, extend `.sysml-check`).
  - **pre-commit hooks** `.pre-commit-hooks.yaml` (`sysmlpy-ci`,
    `sysmlpy-parse`) — commit-time checks on changed files.
  - Docs: `docs/ci-integration.md` (full options + promote-to-strict
    path); README CI section. Tests: `tests/ci_check_test.py` (25).
- **Visitor fix: named multiplicity bounds** (`[nCauses]`, `[wallNumber]`)
  — two of the three `_make_bound` copies in `antlr_visitor.py` called
  `int()` on the bound text and crashed (`invalid literal for int()`)
  on non-numeric bounds; both now emit a `FeatureReferenceExpression`
  like the third copy. Found by dogfooding the new CI gate on the
  bundled library: `CausationConnections.sysml` and
  `ShapeItems.sysml` now parse (previously crashed at load).

- **`qn_registry()` (P3 Vee-join side table).** Every
  `to_interchange(stable_ids=True)` document now carries
  `"#qn_registry"`: deduped declared-QN path → stable `@id`
  (Identification nodes; doc-carried explicit ids included), readable
  with the new public helper of the same name — downstream consumers
  (pyoslc STEP domain) join SysML elements by qualified name without
  re-deriving hash chains. Empty for position-id exports. The
  registry is stable across export→import→export, survives JSON
  round-trips, and reconcile_ids adoption remaps it alongside the
  graph refs. Pinned by `tests/qn_registry_test.py` (11).

## v0.96.4 (2026-09-30)

- **`doc_ids=True` on `to_interchange` (Phase 2b, L3 explicit
  identity)** — `doc /* @id: … */` comments inside an element's own
  braces fix its interchange `@id` (implies `stable_ids`): never
  re-minted over, surviving any edit (ancestor renames, re-nesting,
  cross-file moves) because the carrier rides the source text.
  Duplicate claims of one id raise at export.  Placement contract
  (inside braces vs sibling-level bubbling) pinned by tests; end-to-end
  verified export → dump → re-parse → export.  Scope record:
  `docs/stable-identities.md` §4 Phase 2b; demo:
  `examples/element_identity.py` section 6.
- **`reconcile_ids` / `to_interchange(reconcile_with=...)`** carry
  forward from v0.96.3 (L3 registry reconciliation).

## v0.96.3 (2026-09-28)

- **Stable element identities across edits (L2 + L3 idempotency).**
  - `to_interchange(stable_ids=True)` / CLI `sysmlpy export
    --stable-ids`: content-addressed `@id`s — named elements hash
    their declared qualified-name path + metaclass type, unnamed
    elements hash the nearest named anchor + structural path.
    Inserting/reordering unrelated elements elsewhere leaves
    untouched ids unchanged.  Default (`stable_ids=False`) stays
    byte-identical to the v0.63.0 position scheme.
  - **`reconcile_ids(document, registry)`** / CLI
    `sysmlpy export --reconcile-with model.json -o model.json`: the
    previous export doubles as an id registry — name-matched
    elements adopt registry ids, so ids survive ancestor renames and
    re-nesting (injective (declaredName, @type) matching keeps
    documents collision-free; nested `{"@id"}` refs are remapped so
    reconciled documents import cleanly; the CLI one-liner is an
    idempotent fixed point after the first export).
- New public exports: `reconcile_ids`,
  `STABLE_NAMESPACE`, `doc_ids=True` (v0.96.4: explicit
  `doc /* @id: … */` ids honored at export).
- New demo: `examples/element_identity.py` — all identity layers
  (parse uuid4, position uuid5, content uuid5, registry reconciliation)
  runnable end to end.
- New docs: `docs/stable-identities.md` (idempotency levels L0-L3,
  options analysis, design decision: declared-path not resolved-QN,
  Phase 1 + Phase 2 implementation records); README section
  "Element Identity: Stable Interchange IDs".
- All gates green: interchange 59/59 (11 stable-id + 10 reconcile
  tests), fast suite 654 passed/1 skipped.  (Grammar 168/168, XPect
  conformance 123/3 optional-dep skips, KerML 5/5 — unchanged from
  v0.96.2, untouched by this release.)

## v0.96.2 (2026-09-28)

- **Grammar upgraded to OMG release 2026-08** — the vendored ANTLR4
  grammar is now daltskin/sysml-v2-grammar **v2026.08.1** (upstream
  `14b0d7a`), replacing the 2026.05.0 base + local patches. Includes
  upstream #11's flat precedence-correct `ownedExpression` cascade and
  upstream #16's required import visibility (bare `import X;` is now a
  `SysMLSyntaxError`; use `private`/`public`/`protected`).
- **Non-normative forms removed** (resolved against the OMG KEBNF and
  the pilot KerMLExpressions.xtext with daltskin): bare qualified
  identification (`subject SystemGateway::System_Driver;` — use the
  typed form `subject : SystemGateway::System_Driver;`) and
  connector-end trailing multiplicity (`connect a[1] to b;` — use the
  normative leading form `connect [1] a to b;`).
- Visitor: structured expression chains re-emitted from the flat
  left-recursive parse tree (revived v0.52.0 splice machinery);
  symbol-form `&`/`|` operators structured; multi-segment
  `FeatureChainMember` (one context, many name segments) fully
  captured so feature-chain type resolution reports the whole chain.
- `ConnectorEnd` preserves the normative leading cross-multiplicity
  and dumps it before the declared name.
- All gates green: grammar 168/168, fast suite 595 passed/1 skipped,
  OMG XPect conformance 123 passed/3 skipped (optional-dep skips),
  KerML batteries 5/5.

- (empty — Phase 2b released in v0.96.4, registry reconciliation in
  v0.96.3)

## v0.96.1 (2026-09-25)

- **doc comments survive everywhere** — `doc /* ... */` on a package,
  on any part/item/port/action/... usage or definition, and inside
  interface bodies is captured as `.doc` on the API object (previously
  silently dropped whenever the comment shared its body with
  siblings; only Requirement carried doc). `dump()`/`classtree()` re-emits
  the doc alongside the other body items, and re-parsing the dumped
  text keeps `.doc` intact. New example `examples/doc_ends_flows.py`
  + 11 tests (doc_ends_flows 5/5).
- **interface ends captured** — `end <name>;` and
  `end <name> ::> part.port;` members of an interface body now parse
  into `Interface.ends` (name/type/multiplicity) and
  `Interface.iface_connections` (the `::>` targets as feature-path
  strings); previously the ends stayed in the grammar layer only and
  `.ends` was always empty. `end ::>` targets are re-emitted through
  the References/OwnedReferenceSubsetting/OwnedFeatureChain
  specialization chain, so they survive a dump round-trip (and
  re-parsing rebuilds `iface_connections`).
- **fix: round-trip of interface usages emitted a spurious `connect`
  keyword** — `InterfaceUsageDeclaration` marked ANY `part1` as the
  CONNECT form, but the visitor also emits an empty `part1` for plain
  ``interface x : T { ... }``; the resulting
  ``interface x: T connect {...}`` dump re-parsed with a syntax error.
  The `connect` keyword is now only set when the binary part actually
  carries the CONNECT-form ends (grammar tests 165/165).
- **flows** — verified end-to-end (already working): `flow a to b;`
  parses into a `Flow` child of the owning part, `dump()` re-emits it,
  and the Interconnection View renders the flow edge.

- **perf: DFA cache supersede** - `save_dfa_cache()` refused to update
  an existing cache file, so DFA states learned after the file was
  written (short-name `<K>` forms, `[1..*] nonunique` multiplicity
  chains, STRING short-names) were re-built by every fresh process:
  the OMG library files SI / ISQSpaceTime / MeasurementReferences /
  ShapeItems and Annex A SimpleVehicleModel took 60-200 s per parse.
  A strictly-warmer in-process cache now atomically replaces the file;
  after one absorbing run per construct family, all six slowest OMG
  files parse in 0.2-8 s per fresh CLI process. 2 new supersede tests
  (dfa_cache 16/16).
- **New loaders for package-less snippets**: `loads_wrapped()` /
  `load_wrapped()` wrap bare top-level SysML (OMG `Simple Tests` /
  training-snippet style, e.g. `part def Camera { ... }` with no
  enclosing package) in a synthetic package and load normally.
  Content already carrying a top-level `package` /
  `standard library package` passes through untouched. `Model.load`'s
  documented strictness ("Base Model must be encapsulated by a
  package") is unchanged. The corpus sweep helper (`parse_one.py`)
  now uses the wrapped loader, eliminating the 3 package-less
  rejections from the OMG release-repo sweep (DecisionTest,
  ControlNodeTest, Camera).

## v0.96.0 (2026-09-23)

**KerML parsing, OMG-corpus hardening, and community contributions
(external PRs #10/#11/#12/#13).**

- **New: KerML parser** (`src/sysmlpy/kerml/`) - ANTLR4 grammar
  generated from the OMG KerML textual-notation KEBNF
  (Systems-Modeling/SysML-v2-Release, 2026-08 checkout) via the
  daltskin generator in KerML-only mode, plus `parse`/`parse_file`/
  `parse_to_dict` and a SysML-shaped visitor-dict layer. 7 documented
  corpus corrections (generator dead-rule reverts, KEBNF-vs-example
  fixes) in `src/sysmlpy/kerml/README.md`. Corpus: **130/130 .kerml
  files parse and extract non-empty structure** (OMG examples 58, OMG
  kernel libraries 36, bundled kernel 36). KerML imports carry no
  visibility keyword (unlike SysML). Tests: `tests/kerml_test.py` (3
  pytest tests over standalone batteries).
- **LibrarySymbolIndex parses .kerml files** (was regex-scraping):
  `.kerml` files now go through `parse_to_dict`; `.sysml` files keep
  the line-regex walk (shared as the parse-failure fallback). Library
  symbols 1,604 to 2,986; all 94 OMG `.kerml` files yield symbols.
  3 regex-only names were false positives (keyword-collision in
  `feature all ...` and a doc-expression line).
- **fix: `connect [N]` with leading multiplicity through interface
  ends** - `_visit_multiplicity` reads through
  `ownedCrossMultiplicity().ownedMultiplicity()`. Found by
  categorizing the OMG corpus-sweep failures; the Annex A
  SimpleVehicleModel now parses fully (241 elements).
- **fix: Port definitions lost `is_definition`** (external PR #10) -
  `Usage.load_from_grammar`'s `__init__()` reset cleared the flag;
  port defs rendered as `<<port>>` instead of `<<port def>>`.
- **IV: boundary ports** (external PR #13) - ports render as PlantUML
  native `port` syntax on the hosting part's boundary, declared and
  inherited.
- **IV: interface-usage connections** (external PR #12) - interface
  usages render as connection edges; top-level `connect`-form and
  body-declared `end ... ::> part.port` ends, nested interfaces scoped
  to their containing part.
- **IV: binding connectors** (external PR #11) - `bind p = A.p;` is
  preserved in the public tree (was silently dropped) and renders as
  a thick binding edge between the referenced features.
- **fix: UseCase missing re-declaration chain fields** - loading any
  model with a use case crashed with `AttributeError`
  (`_specializes_names` uninitialized).

Corpus status: the OMG release-repo sweep (404 files) now has zero
correctness failures; what remains is 5 slow-but-finite large library
files (42-94 s, perf tuning candidate) and 3 package-less snippet
examples rejected by the loader's intentional package-wrapper guard.

**Markdown tables column-align in monospace (`sysmlpy.mdtables`).**

Every markdown table sysmlpy emits now lines up pipe-for-pipe when
viewed in a monospace font:

- new `src/sysmlpy/mdtables.py`: `pretty_markdown_tables(text)`
  post-processes arbitrary markdown (re-pads every pipe table that
  has a GFM separator; everything else passes through untouched) and
  `format_table(header, rows, align)` builds aligned tables
  directly. Widths follow the East Asian Width convention (Wide/
  Fullwidth = 2, combining marks = 0, Ambiguous - including the
  satisfy check mark - = 1) and count escaped characters (`\|`) as
  the single character they render as; GFM alignment colons are
  preserved through re-padding (`:--` left, `--:` right, `:-:`
  center).
- wired into every markdown emitter: all PlantUML grid views
  (tabular, data-value, relationship matrix) via
  `_format_table_rows_markdown`, the traceability report
  (`to_markdown`) and `as_traceability_matrix_view`.
- **fixed a latent matrix-structure bug the alignment work
  surfaced**: `as_relationship_matrix_view` data rows carried the
  row-label element name as the first cell but the header lacked
  the label column, so every row had one cell more than the header
  and GFM renderers silently dropped the last column. The header
  now carries the label column; the matrix CSV gains it too (header
  and rows now have equal field counts).

Honest limits (docstring): alignment cannot hold for cells whose
*rendered* width differs from the measured one - emoji and other
beyond-BMP glyphs (ambiguous across terminal fonts) or cells with
embedded newlines (which GFM tables cannot carry anyway).

Test updates: new `tests/mdtables_test.py` (10 tests); alignment-
sensitive exact-shape asserts in plantuml/traceability/cli/
spreadsheet tests updated to width-tolerant regexes; matrix CSV
test now asserts the label column and equal field counts.

## v0.95.0 (2026-09-18)

**Interactive REPL (`sysmlpy repl`), runtime-showcase fixtures, and four
silent-drop fixes found by them.**

Inspired by Open-MBEE's OpenSysML REPL, built on machinery sysmlpy
already had. See `docs/COMPARISON.md` for the three-way contrast
(sysmlpy vs OpenSysML vs gosysml) that motivated the round.

- **New tool: `sysmlpy repl`** (`src/sysmlpy/repl.py`, 28 tests in
  `tests/repl_test.py`). Declarations accumulate into a session model
  with member-granularity merge (re-declared member replaces the prior
  one, other members kept, `note:` line reports the replacement —
  the semantics `ipython_magic.py` has carried since v0.64.0, now
  shared). Multi-line submissions continue on `...>` while brackets
  stay open; a non-declaration line falls back to expression
  evaluation. 19 `%commands`: `%list/%show/%dump`, `%eval/%set/
  %bindings/%calc/%check/%values` (evaluator, pint-aware),
  `%sim/%send/%step/%state` (simulator session), `%view` (all 8
  views), `%load/%save/%reset/%quit`, `%help`; readline completion
  over commands and element names; UUID names filtered from
  qualified-name display. Session core is I/O-injectable and
  headless-testable (same pattern as `sim.run_tui`).
- **Visitor: `exhibit state` no longer silently dropped.** The grammar
  rule `exhibitStateUsage` had zero visitor handling — both spellings
  (`exhibit state m { ... }` and `exhibit state m : M;`) vanished from
  the visitor dict, the public tree, `Model.dump()`, the boxes view,
  and the simulator. Now emitted as a StateUsage dict with
  `exhibit: True`; `StateUsage` grammar class carries/dumps the
  `exhibit` keyword. Spacecraft-comms' dump went from lossy 1,177
  chars to faithful 5,334.
- **Public-API: `state def` in part/item def bodies no longer dropped**
  (no dispatch arm in the Usage body walk) and **`perform action m : M`
  no longer dropped** (no `_load_behavior_child` branch;
  PerformActionUsageDeclaration keeps name/typing in `.children`,
  now extracted — `perform action mission : LunarMission { in budget =
  Flight::budget; }` round-trips and surfaces as an Action child).
- **Evaluator: KerML math built-ins** `ln`, `exp`, `log`, `log2`,
  `log10` added (pint-aware, dimensionless results) — motivated by the
  showcase's rocket equation; positional calc-arg binding unchanged.
- **New fixtures**: the five OpenSysML runtime-showcase models copied
  to `tests/fixtures/runtime_showcase/` (Apache-2.0, attribution
  README; unchanged model text) with `tests/runtime_showcase_test.py`
  (18 tests). The evaluator reproduces OpenSysML's published showcase
  digits exactly (stage delta-v 3037.6966629706967 / 6432.955324716369
  m/s, margin 70.65198768706614) and both showcase state machines
  build and drive.
- Docs: `README.md` command table + REPL example; `STATUS.md` CLI
  section + test map; `docs/COMPARISON.md`.

Test totals at this release: 1,368 fast + 123 conformance passing
(8 skipped for optional deps not installed).

## v0.94.0 (2026-09-16)

**Relationship Matrix View: verify cells — the Vee's V side.**

`verify <req>;` relationships now land as V cells, closing the
requirements loop in the cross-checking grid: satisfy (check) shows
that a part claims to meet a requirement, verify (V) shows that a
verification case demonstrates it.

- new `_extract_verifies` recovers verify references from both
  placements: surfaced VerifyRequirementUsage wrappers (read
  directly, like satisfy) and members nested anywhere in a
  VerificationCase/Requirement grammar's definition dict (objectives
  included), recovered via an iterative `get_definition()` walk;
  qualified references (`verify P::req;`) resolve to the last
  segment, so usage-level and definition-level verifications both
  reach the requirement's axis name
- vocabulary gains `"verify": "V"`; verify wrappers join satisfy/
  allocation/connection usages in the cells-not-axes exclusion
- 2 new tests (verify-in-definition-objective and
  qualified-ref-in-usage), 13/13 matrix tests, 158/158
  plantuml_test.py

## v0.93.0 (2026-09-16)