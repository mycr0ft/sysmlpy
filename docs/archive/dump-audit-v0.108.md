# F10 — grammar-class `dump()` coverage audit (reflection + round-trip)

Repo snapshot: `/tmp/sysmlpy-f5` @ `7ca2b71` (working copy of `/home/jfox/proj/sysmlpy` @ v0.107.1-era
dev). Audit-only: no production code changed, nothing committed.

## 1. Enumeration method

1. **Class inventory.** Reflection over `src/sysmlpy/grammar/classes.py`: 379 `^class` matches,
   377 module-level grammar classes after filtering imports/helpers (`f10_enum.py`,
   `class_inventory.json`).
2. **Corpus.** 523 `.sysml` sources parsed once each: 155 under `tests/`, 58 bundled library,
   310 from the ANTLR-example cache (`f10_corpus.py`, lists in `corpus_tests.txt`,
   `corpus_lib.txt`, `corpus_cache.txt`). 4 files fail to load at HEAD even *before* any dump
   (pre-existing parser issues, excluded from round-trip but noted below); 519/523 produce a
   `Model`.
3. **Population.** For every model, walk the grammar object tree (`Model.grammar` →
   `el.children` DFS, `f10_populate.py`), and for every node record
   `(file, grammar_cls, source text, dump() text)`. 63 straggler files were re-run in fresh
   processes (`f10_stragglers.py`); result: **523/523 corpus files fully walked**
   (`instances.jsonl`, ~everything reachable).
4. **Per-class checks.**
   * (a) *silently-empty dump*: an instance is *populated* if it is reachable with children /
     slot data in the grammar tree; it FAILS if `dump()` returns `''` for it.
   * (b) *round-trip*: file-level `loads(src).dump()` → `loads(d1)` → `dump()` compared
     byte-wise, with first-divergence signature recorded (`rt_file_results.jsonl`,
     `f10_aggregate.py` → `aggregate.json`).
5. **Minimal reproduction.** Every corpus-level failure cluster was reduced to a minimal
   snippet (`f10_repro.py`, `f10_probe_*.py`, `f10_dict_probe.py`) before being reported here.

## 2. Headline numbers

| check | result |
|---|---|
| corpus files walked | 523/523 |
| round-trip OK (`d1`==`d2`, reparse OK) | 489 |
| byte-unstable (`d1`!=`d2`) | 13 |
| second dump fails to reparse | 17 occurrences / 14 distinct files |
| grammar classes reached & populated | 313 (incl. 53 root classes) |
| grammar classes **not reached** by the corpus | 64 |
| classes that dump **empty while populated** | 8 (1 confirmed bug, 7 benign wrappers) |

## 3. Ranked list of suspected silent dumpers / round-trip breakers

### R1 — `TargetTransitionUsage.get_definition()` re-keys children **by position** (confirmed bug)

*File:* `src/sysmlpy/grammar/classes.py` ~L2481 (class `TargetTransitionUsage`).

`__init__` reads children **by slot and class name** — `ownedRelationship2` must be a
`GuardExpressionMember`, and the transition succession is only accepted at slot
`ownedRelationship4`. `get_definition()`, however, re-emits `self.children[0..3]`
**positionally** into `ownedRelationship1..4`. When the ctor skipped an empty guard slot
(a `[trigger, then-succession]` parse has 2 children), the succession is re-keyed into the
guard slot and the next-generation ctor drops it silently.

Minimal repro (parsed `package` `part def C` `state def S` with):
```
state off;
accept VehicleStartSignal
    then starting;
state starting;
```
First dump: `accept VehicleStartSignal;` — **`then starting` silently lost**, and the second
dump no longer re-parses (a bare `accept` in a state body is ungrammatical). Attribution chain
(probes in `/tmp/f10_scratch/`): visitor dict fully populated → `_ensure_body("definition")`
rebuild → lossy dict re-keys `TransitionSuccessionMember` into `ownedRelationship2`
(`f10_dict_probe.py` output) → `TargetTransitionUsage.__init__` drops it
(`f10_ctor_probe.py`: first ctor sees `r4`; later ctors see `r4=None`).

*Impact:* every state-transition round-trip in the corpus that used `accept … then …;`
(12 of 17 reparse failures + `AssignmentTest`) breaks; `12 × silent content loss` per corpus.

### R2 — `SourceSuccessionMember` dumps `''` for a populated instance (confirmed bug)

`get_definition()` for `SourceSuccessionMember` guards on `self.child` but the loader leaves
leading successions in a shape the ctor accepts while the dump path never re-reads, so
populated instances return `''` (6 populated instances in `AssignmentTest.sysml`, the only
corpus file with leading `then` successions).

Minimal repro (from `AssignmentTest.sysml`):
```
state def Counting {
  entry assign counter.count := 0;
  then state wait;        // → dumps as: state wait;   ("then" lost)
  accept Incr then increment; ...
}
```

### R3 — empty-body usage members collapse brace form (`{…}` → `;`) on rebuild (form drift, 4 files)

`part flashlight.onOffCmdPort {
}` → `part flashlight.onOffCmdPort;` on first
re-dump (`Flashlight Example.sysml`; also `2a-Parts Interconnection`,
`SysML v2 Spec Annex A SimpleVehicleModel`, `AHFSequences` — empty body braces dropped,
`}`-balance shifted). Parse-equivalent but **not byte-stable**, and it moves the divergence
to different grammar classes depending on usage kind (the emitter collapses any usage whose
body members are all absent).

### R4 — benign populated-empty wrappers (7 classes, PASS with note)

`FeatureDirection`, `RefPrefix`, `DefinitionPrefix`, `DefinitionExtensionKeyword`,
`PrefixMetadataMember`, `InterfacePart`, `BinaryInterfacePart` dump `''` only when their one
optional child is absent (correct: there is genuinely nothing to emit). PASS.

### R5 — cosmetic whitespace instabilities (not silent-loss, but non-byte-stable)

* comment reflow inside `/* … */`: continuation-indent shift
  (`TextualRepresentationTest`×2, `Turbojet Stage Analysis`, `Comment Example`,
  `Opaque Action Example`);
* `	` → spaces after `;` for ` port def` (`AHFCoreLib`, `AHFNorwayTopics`);
* double-space collapse `message  from b to c` → `message from b to c`
  (`FlowConnectionUsage_Invalid`).

9 of 13 divergences; parse-equivalent, byte-unstable only.

### R6 — cluster C (`references`-qualified connect ends) NOT reproduced

The minimal fixture round-trips clean; the corpus failures originally tagged C
(`CauseAndEffectExample`) map to R1's cluster once re-run individually. Downgraded: no silent
dumper confirmed for this shape at HEAD.

## 4. Corpus evidence

### 4.1 Second-dump reparse failures (17 occurrences, 14 distinct files, cluster-tagged)

| file | cluster | first parse error |
|---|---|---|
| `5-State-based Behavior-2.sysml` | A1 (state transition) | `Syntax error at 45:38: mismatched input ';' expecting {'do', 'if', 'then'}", "Syntax err` |
| `AssignmentTest.sysml` | A1 (state transition) | `Syntax error at 18:17: mismatched input ';' expecting {'do', 'if', 'then'}", "Syntax err` |
| `CauseAndEffectExample.sysml` | B (connect) | `Syntax error at 17:112: mismatched input 'to' expecting {';', '{'}` |
| `Change and Time Triggers.sysml` | A1 (state transition) | `Syntax error at 22:39: mismatched input ';' expecting {'do', 'if', 'then'}", "Syntax err` |
| `ConnectionTest.sysml` | B (connect) | `Syntax error at 32:39: mismatched input 'to' expecting {';', '{'}` |
| `Local Clock Example.sysml` | A1 (state transition) | `Syntax error at 12:37: mismatched input ';' expecting {'do', 'if', 'then'}", "Syntax err` |
| `State Actions.sysml` | A1 (state transition) | `Syntax error at 16:31: mismatched input ';' expecting {'do', 'if', 'then'}` |
| `State Decomposition-1.sysml` | A1 (state transition) | `Syntax error at 9:31: mismatched input ';' expecting {'do', 'if', 'then'}` |
| `State Decomposition-2.sysml` | A1 (state transition) | `Syntax error at 10:34: mismatched input ';' expecting {'do', 'if', 'then'}` |
| `State Definition Example-2.sysml` | A1 (state transition) | `Syntax error at 8:31: mismatched input ';' expecting {'do', 'if', 'then'}` |
| `StateTest.sysml` | A1 (state transition) | `Syntax error at 13:19: no viable alternative at input 's:Sig;'` |
| `StateUsage.sysml` | A1 (state transition) | `Syntax error at 10:31: mismatched input ';' expecting {'do', 'if', 'then'}` |
| `Time Constraints.sysml` | A1 (state transition) | `Syntax error at 20:39: mismatched input ';' expecting {'do', 'if', 'then'}` |
| `Transition Actions.sysml` | A1 (state transition) | `Syntax error at 19:31: mismatched input ';' expecting {'do', 'if', 'then'}` |

Cluster A1 = R1 (state-transition re-key), B = n-ary connect → `to`-chain degradation
(`connection bus : C connect (p1, p2, q1, q2);` re-emits as `connect p1 to p2 to q1 to q2`
which changes the semantics: it asserts extra pairwise connections). B affects
`ConnectionTest.sysml` (×2 corpus copies) and `CauseAndEffectExample.sysml`.

### 4.2 Byte-unstable round-trips (13 files, bucketed)

| file | bucket | first-divergence pos |
|---|---|---|
| `TextualRepresentationTest.sysml` | comment reflow | pos=321 |
| `FlowConnectionUsage_Invalid.sysml` | space collapse | pos=265 |
| `Turbojet Stage Analysis.sysml` | comment reflow | pos=1783 |
| `AHFCoreLib.sysml` | space collapse | pos=144 |
| `AHFNorwayTopics.sysml` | space collapse | pos=237 |
| `AHFSequences.sysml` | empty-body collapse | pos=1181 |
| `Flashlight Example.sysml` | empty-body collapse | pos=482 |
| `Comment Example.sysml` | comment reflow | pos=273 |
| `Opaque Action Example.sysml` | comment reflow | pos=198 |
| `2a-Parts Interconnection.sysml` | empty-body collapse | pos=2755 |
| `3a-Function-based Behavior-3.sysml` | space collapse | pos=2257 |
| `TextualRepresentationTest.sysml` | comment reflow (2nd div) | pos=322 |
| `SysML v2 Spec Annex A SimpleVehicleModel.sysml` | empty-body collapse | pos=38096 |

Buckets: *comment-reflow* (R5), *space-collapse* (R5), *empty-body collapse* (R3).

## 5. Per-class results

### 5.1 Reached & populated classes (313)

`PASS` = every populated instance dumped non-empty and the class is not implicated in a failing
cluster; `FAIL` = populated instances dumped `''`; `PASS*` = passes the per-class empty-dump
check but is implicated by name in a failing cluster (see R1).

| grammar class | verdict | evidence |
|---|---|---|
| AcceptNode | PASS | 6 populated |
| AcceptNodeDeclaration | PASS | 6 populated |
| AcceptParameterPart | PASS | 6 populated |
| ActionBody | PASS | 6 populated |
| ActionBodyItem | PASS | 6 populated |
| ActionDefinition | PASS | 4 populated |
| ActionNode | PASS | 6 populated |
| ActionNodeMember | PASS | 6 populated |
| ActionNodeUsageDeclaration | PASS | 6 populated |
| ActionTargetSuccessionMember | PASS | 6 populated |
| ActionUsage | PASS | 5 populated |
| ActionUsageDeclaration | PASS | 6 populated |
| ActorMember | PASS | 6 populated |
| ActorUsage | PASS | 6 populated |
| AdditiveExpression | PASS | 6 populated |
| AdditiveOperand | PASS | 6 populated |
| AliasMember | PASS | 6 populated |
| AllocationDefinition | PASS | 4 populated |
| AllocationUsage | PASS | 4 populated |
| AnalysisCaseDefinition | PASS | 3 populated |
| AnalysisCaseUsage | PASS | 4 populated |
| AndExpression | PASS | 6 populated |
| AndOperand | PASS | 6 populated |
| AnnotatingElement | PASS | 6 populated |
| AnnotatingMember | PASS | 6 populated |
| Annotation | PASS | 6 populated |
| Argument | PASS | 6 populated |
| ArgumentList | PASS | 6 populated |
| ArgumentMember | PASS | 6 populated |
| ArgumentValue | PASS | 6 populated |
| AssertConstraintUsage | PASS | 6 populated |
| AssignmentNode | PASS | 6 populated |
| AssignmentNodeDeclaration | PASS | 6 populated |
| AttributeDefinition | PASS | 4 populated |
| AttributeUsage | PASS | 5 populated |
| BaseExpression | PASS | 6 populated |
| BasicDefinitionPrefix | PASS | 6 populated |
| BasicUsagePrefix | PASS | 6 populated |
| BehaviorUsageElement | PASS | 6 populated |
| BehaviorUsageMember | PASS | 6 populated |
| BinaryConnectorPart | PASS | 6 populated |
| BinaryInterfacePart | FAIL | 1 populated instances dumped empty |
| BindingConnector | PASS | 6 populated |
| CalculationBody | PASS | 6 populated |
| CalculationBodyItem | PASS | 6 populated |
| CalculationBodyPart | PASS | 6 populated |
| CalculationDefinition | PASS | 3 populated |
| CalculationUsage | PASS | 6 populated |
| CalculationUsageDeclaration | PASS | 6 populated |
| CaseBody | PASS | 6 populated |
| CaseBodyItem | PASS | 6 populated |
| CaseDefinition | PASS | 4 populated |
| CaseUsage | PASS | 4 populated |
| ClassificationExpression | PASS | 6 populated |
| CommentSysML | PASS | 6 populated |
| ConcernDefinition | PASS | 3 populated |
| ConcernUsage | PASS | 4 populated |
| ConditionalExpression | PASS | 6 populated |
| ConjugatedPortTyping | PASS | 6 populated |
| ConnectionDefinition | PASS | 3 populated |
| ConnectionUsage | PASS | 4 populated |
| ConnectorEnd | PASS | 6 populated |
| ConnectorEndMember | PASS | 6 populated |
| ConnectorPart | PASS | 6 populated |
| ConstraintDefinition | PASS | 3 populated |
| ConstraintUsage | PASS | 3 populated |
| ControlNode | PASS | 6 populated |
| DefaultInterfaceEnd | PASS | 6 populated |
| DefaultReferenceUsage | PASS | 6 populated |
| Definition | PASS | 6 populated |
| DefinitionBody | PASS | 6 populated |
| DefinitionBodyItem | PASS | 6 populated |
| DefinitionDeclaration | PASS | 6 populated |
| DefinitionElement | PASS | 6 populated |
| DefinitionExtensionKeyword | FAIL | 6 populated instances dumped empty |
| DefinitionMember | PASS | 6 populated |
| DefinitionPrefix | FAIL | 6 populated instances dumped empty |
| Dependency | PASS | 3 populated |
| DoActionMember | PASS | 6 populated |
| Documentation | PASS | 6 populated |
| EffectBehaviorMember | PASS | 6 populated |
| EffectBehaviorUsage | PASS | 6 populated |
| ElementFilterMember | PASS | 6 populated |
| EmptySuccession | PASS | 6 populated |
| EmptySuccessionMember | PASS | 6 populated |
| EndFeatureUsage | PASS | 6 populated |
| EndUsagePrefix | PASS | 6 populated |
| EntryActionMember | PASS | 6 populated |
| EntryTransitionMember | PASS | 6 populated |
| EnumeratedValue | PASS | 6 populated |
| EnumerationBody | PASS | 6 populated |
| EnumerationDefinition | PASS | 4 populated |
| EnumerationUsageMember | PASS | 6 populated |
| EqualityExpression | PASS | 6 populated |
| EqualityExpressionMember | PASS | 6 populated |
| EqualityExpressionReference | PASS | 6 populated |
| EqualityOperand | PASS | 6 populated |
| ExitActionMember | PASS | 6 populated |
| ExponentiationExpression | PASS | 6 populated |
| Expose | PASS | 6 populated |
| ExtentExpression | PASS | 6 populated |
| FeatureBinding | PASS | 6 populated |
| FeatureChain | PASS | 6 populated |
| FeatureChainMember | PASS | 6 populated |
| FeatureDeclaration | PASS | 6 populated |
| FeatureDirection | FAIL | 4 populated instances dumped empty |
| FeatureReferenceExpression | PASS | 6 populated |
| FeatureReferenceMember | PASS | 6 populated |
| FeatureSpecialization | PASS | 6 populated |
| FeatureSpecializationPart | PASS | 6 populated |
| FeatureType | PASS | 6 populated |
| FeatureTyping | PASS | 6 populated |
| FeatureValue | PASS | 6 populated |
| FlowConnectionDeclaration | PASS | 6 populated |
| FlowConnectionDefinition | PASS | 5 populated |
| FlowConnectionUsage | PASS | 4 populated |
| FlowEnd | PASS | 6 populated |
| FlowEndMember | PASS | 6 populated |
| FlowEndSubsetting | PASS | 6 populated |
| FlowFeature | PASS | 6 populated |
| FlowFeatureMember | PASS | 6 populated |
| FlowRedefinition | PASS | 6 populated |
| ForLoopNode | PASS | 6 populated |
| ForLoopNodeDeclaration | PASS | 6 populated |
| FramedConcernMember | PASS | 2 populated |
| FramedConcernUsage | PASS | 2 populated |
| GuardExpressionMember | PASS | 6 populated |
| GuardedSuccessionMember | PASS | 4 populated |
| Identification | PASS | 6 populated |
| IfNode | PASS | 6 populated |
| ImpliesExpression | PASS | 6 populated |
| Import | PASS | 6 populated |
| ImportPrefix | PASS | 6 populated |
| ImportedMembership | PASS | 6 populated |
| ImportedNamespace | PASS | 6 populated |
| IndividualDefinition | PASS | 5 populated |
| IndividualUsageSimple | PASS | 3 populated |
| InitialNodeMember | PASS | 6 populated |
| InterfaceBody | PASS | 6 populated |
| InterfaceBodyItem | PASS | 6 populated |
| InterfaceDefinition | PASS | 4 populated |
| InterfaceEnd | PASS | 6 populated |
| InterfaceEndMember | PASS | 6 populated |
| InterfaceOccurrenceUsageElement | PASS | 6 populated |
| InterfaceOccurrenceUsageMember | PASS | 6 populated |
| InterfacePart | FAIL | 1 populated instances dumped empty |
| InterfaceUsage | PASS | 5 populated |
| InterfaceUsageDeclaration | PASS | 6 populated |
| InvocationExpression | PASS | 6 populated |
| ItemDefinition | PASS | 4 populated |
| ItemFeature | PASS | 6 populated |
| ItemFeatureMember | PASS | 6 populated |
| ItemUsage | PASS | 4 populated |
| LiteralBoolean | PASS | 6 populated |
| LiteralInfinity | PASS | 6 populated |
| LiteralInteger | PASS | 6 populated |
| LiteralReal | PASS | 6 populated |
| LiteralString | PASS | 6 populated |
| MemberPrefix | PASS | 6 populated |
| MembershipExpose | PASS | 5 populated |
| MembershipImport | PASS | 6 populated |
| Message | PASS | 5 populated |
| MessageDeclaration | PASS | 6 populated |
| MessageEvent | PASS | 6 populated |
| MessageEventMember | PASS | 6 populated |
| MetadataDefinition | PASS | 4 populated |
| MetadataFeature | PASS | 6 populated |
| MultiplicativeExpression | PASS | 6 populated |
| MultiplicativeOperand | PASS | 6 populated |
| MultiplicityExpressionMember | PASS | 6 populated |
| MultiplicityPart | PASS | 6 populated |
| MultiplicityRange | PASS | 6 populated |
| MultiplicityRelatedElement | PASS | 6 populated |
| NamespaceExpose | PASS | 3 populated |
| NamespaceImport | PASS | 6 populated |
| NaryConnectorPart | PASS | 4 populated |
| NaryInterfacePart | PASS | 3 populated |
| NodeParameter | PASS | 6 populated |
| NodeParameterMember | PASS | 6 populated |
| NonOccurrenceUsageElement | PASS | 6 populated |
| NonOccurrenceUsageMember | PASS | 6 populated |
| NullCoalescingExpression | PASS | 6 populated |
| ObjectiveMember | PASS | 6 populated |
| ObjectiveRequirementUsage | PASS | 6 populated |
| OccurrenceDefinition | PASS | 3 populated |
| OccurrenceDefinitionPrefix | PASS | 6 populated |
| OccurrenceUsage | PASS | 6 populated |
| OccurrenceUsageElement | PASS | 6 populated |
| OccurrenceUsageMember | PASS | 6 populated |
| OccurrenceUsagePrefix | PASS | 6 populated |
| OrExpression | PASS | 6 populated |
| OwnedAnnotation | PASS | 6 populated |
| OwnedExpression | PASS | 6 populated |
| OwnedExpressionMember | PASS | 6 populated |
| OwnedFeatureChain | PASS | 6 populated |
| OwnedFeatureChaining | PASS | 6 populated |
| OwnedFeatureTyping | PASS | 6 populated |
| OwnedMultiplicity | PASS | 6 populated |
| OwnedRedefinition | PASS | 6 populated |
| OwnedReferenceSubsetting | PASS | 6 populated |
| OwnedSubclassification | PASS | 6 populated |
| OwnedSubsetting | PASS | 6 populated |
| Package | PASS | 0 populated |
| PackageBody | PASS | 6 populated |
| PackageDeclaration | PASS | 6 populated |
| PackageMember | PASS | 6 populated |
| PartDefinition | PASS | 3 populated |
| PartUsage | PASS | 4 populated |
| PayloadFeature | PASS | 6 populated |
| PayloadFeatureSpecializationPart | PASS | 6 populated |
| PayloadParameter | PASS | 6 populated |
| PayloadParameterMember | PASS | 6 populated |
| PerformActionUsage | PASS | 5 populated |
| PerformActionUsageDeclaration | PASS | 6 populated |
| PerformedActionUsage | PASS | 6 populated |
| PortDefinition | PASS | 3 populated |
| PortUsage | PASS | 6 populated |
| PortionKind | PASS | 6 populated |
| PortionUsage | PASS | 5 populated |
| PositionalArgumentList | PASS | 6 populated |
| PrefixMetadataMember | FAIL | 6 populated instances dumped empty |
| PrimaryExpression | PASS | 6 populated |
| QualifiedName | PASS | 6 populated |
| RangeExpression | PASS | 6 populated |
| Redefinitions | PASS | 6 populated |
| RefPrefix | FAIL | 4 populated instances dumped empty |
| ReferenceUsage | PASS | 4 populated |
| References | PASS | 6 populated |
| RelationalExpression | PASS | 6 populated |
| RelationalOperand | PASS | 6 populated |
| RelationshipBody | PASS | 6 populated |
| RenderingDefinition | PASS | 5 populated |
| RenderingUsage | PASS | 5 populated |
| RequirementBody | PASS | 6 populated |
| RequirementBodyItem | PASS | 6 populated |
| RequirementConstraintKind | PASS | 6 populated |
| RequirementConstraintMember | PASS | 6 populated |
| RequirementConstraintUsage | PASS | 6 populated |
| RequirementDefinition | PASS | 3 populated |
| RequirementUsage | PASS | 5 populated |
| RequirementVerificationMember | PASS | 6 populated |
| ResultExpressionMember | PASS | 6 populated |
| ReturnParameterMember | PASS | 6 populated |
| SatisfactionFeatureValue | PASS | 6 populated |
| SatisfactionParameter | PASS | 6 populated |
| SatisfactionReferenceExpression | PASS | 6 populated |
| SatisfactionSubjectMember | PASS | 6 populated |
| SatisfyRequirementUsage | PASS | 5 populated |
| SendNode | PASS | 6 populated |
| SendNodeDeclaration | PASS | 6 populated |
| SenderReceiverPart | PASS | 6 populated |
| SequenceExpression | PASS | 6 populated |
| SourceSuccessionMember | FAIL | 6 populated instances dumped empty |
| StateActionUsage | PASS | 6 populated |
| StateAssignmentActionUsage | PASS | 6 populated |
| StateBodyItem | PASS | 6 populated |
| StateBodyPart | PASS | 6 populated |
| StateDefBody | PASS | 6 populated |
| StateDefinition | PASS | 3 populated |
| StateSendActionUsage | PASS | 6 populated |
| StateUsage | PASS | 6 populated |
| StateUsageBody | PASS | 6 populated |
| StructureUsageElement | PASS | 6 populated |
| SubclassificationPart | PASS | 6 populated |
| SubjectMember | PASS | 6 populated |
| SubjectUsage | PASS | 6 populated |
| Subsettings | PASS | 6 populated |
| Succession | PASS | 6 populated |
| SuccessionFlowConnectionUsage | PASS | 5 populated |
| TargetTransitionUsage | PASS* | 6 populated |
| TargetTransitionUsageMember | PASS* | 6 populated |
| TerminateNode | PASS | 6 populated |
| TextualRepresentation | PASS | 6 populated |
| TimeTriggerKind | PASS | 6 populated |
| TransitionSourceMember | PASS | 6 populated |
| TransitionSuccession | PASS | 6 populated |
| TransitionSuccessionMember | PASS | 6 populated |
| TransitionUsage | PASS | 6 populated |
| TransitionUsageMember | PASS | 6 populated |
| TriggerAction | PASS | 6 populated |
| TriggerActionMember | PASS | 6 populated |
| TriggerExpression | PASS | 6 populated |
| TriggerFeatureValue | PASS | 6 populated |
| TriggerValuePart | PASS | 6 populated |
| TypedBy | PASS | 6 populated |
| Typings | PASS | 6 populated |
| UnaryExpression | PASS | 6 populated |
| Usage | PASS | 6 populated |
| UsageBody | PASS | 6 populated |
| UsageCompletion | PASS | 6 populated |
| UsageDeclaration | PASS | 6 populated |
| UsageElement | PASS | 6 populated |
| UsageExtensionKeyword | PASS | 6 populated |
| UsagePrefix | PASS | 6 populated |
| UseCaseDefinition | PASS | 4 populated |
| UseCaseUsage | PASS | 4 populated |
| ValuePart | PASS | 6 populated |
| VariantReference | PASS | 5 populated |
| VariantUsageMember | PASS | 6 populated |
| VerificationCaseDefinition | PASS | 3 populated |
| VerificationCaseUsage | PASS | 5 populated |
| VerifyRequirementUsage | PASS | 6 populated |
| ViewBody | PASS | 6 populated |
| ViewDefinition | PASS | 4 populated |
| ViewDefinitionBody | PASS | 6 populated |
| ViewRenderingMember | PASS | 6 populated |
| ViewRenderingUsage | PASS | 6 populated |
| ViewUsage | PASS | 3 populated |
| ViewpointDefinition | PASS | 3 populated |
| ViewpointUsage | PASS | 4 populated |
| VisibilityIndicator | PASS | 6 populated |
| WhileLoopNode | PASS | 6 populated |
| XorExpression | PASS | 6 populated |


### 5.2 Unreached grammar classes (64)

Corpus never constructs these at HEAD (abstract bases, deep-optional contexts, rarely-used
keyword members). They are untestable via corpus-driven reflection alone and are natural
follow-up targets for hand-built fixtures.

- ActionBodyItemTarget
- Association
- AssociationStructure
- Behavior
- BodyExpression
- ChangeExpression
- ChangeExpressionMember
- ChangeResultExpressionMember
- Class
- Classifier
- Conjugation
- ControlNodeDeclaration
- DataType
- EmptyParameterMember
- ExpressionBody
- ExpressionBodyMember
- FeatureChainPrefix
- FeatureInverting
- FlowDefinition
- FlowUsageSimple
- Function
- GuardedTargetSuccession
- IfNodeDeclaration
- IndividualUsage
- Interaction
- InteractionDefinition
- InteractionUsage
- Invariant
- LibraryPackage
- LifeClassMembership
- Metaclass
- MetadataAccessExpression
- MetadataUsage
- MultiplicitySourceEnd
- MultiplicitySourceEndMember
- NamedArgument
- NamedArgumentList
- NamedArgumentMember
- OccurrenceUsageBody
- ParameterRedefinition
- Predicate
- Redefinition
- ReferenceTyping
- RenderStateMember
- RootNamespace
- SequenceOperand
- SourceEndMember
- SourceSuccession
- Specialization
- StakeholderMember
- StakeholderUsage
- StateAcceptActionUsage
- Structure
- StructureUsageMember
- Subsetting
- Type
- TypeFeaturing
- WhileLoopNodeDeclaration
- _ControlFlowNodeView
- _DeclaredDefinitionBase
- _PrefixedDefinitionBase
- _PrefixedUsageBase
- _RelationshipDefinitionBase
- _TypeDefinitionBase


## 6. Caveats

* The audited tree is `7ca2b71` **plus two pre-existing uncommitted F5 patches**
  (`src/sysmlpy/antlr_visitor.py`, `src/sysmlpy/usage.py` — nested state-definition support,
  mtime 2026-12-23 07:43, predating all audit runs). `src/sysmlpy/grammar/classes.py` — where
  R1 lives — is byte-identical to `7ca2b71`; no code was changed for this audit.
* Reach is corpus-limited: 377 inventory classes, 313 reached. Unreached classes were not
  exercised by any fixture, so "PASS" cannot be claimed for them.
* Round-trip stability is file-level; class-level blame for R1/R3 was established by targeted
  probes (`f10_ctor_probe.py`, `f10_tb_probe.py`, `f10_dict_probe.py`, `f10_repro.py`), not by
  the file-level metric.
* 4 pre-existing load failures are out of F10 scope (they fail before any dump).
* `FeatureDirection`-family "empty dump" verdicts are fixture-unproven; judged from the
  emitter source and instance evidence only.

## 7. TODO.md-ready F10 findings block

```
- [ ] **F10 — grammar-class `dump()` coverage audit** — v0.89.0
  - DONE: 523-file corpus (155 tests, 58 library, 310 cache), 377 grammar classes enumerated by
    reflection; 313 reached & populated; per-class tables in dump_audit_report.md.
  - CONFIRMED silent dumper #1 (12 corpus reparse failures + AssignmentTest): `TargetTransitionUsage.get_definition()`
    (classes.py ~2481) re-keys children into ownedRelationship1..4 by POSITION while `__init__`
    name-gates r2 to GuardExpressionMember and reads successions only at r4 — a
    [trigger, then-succession] parse re-emits the succession at r2 and the next ctor drops it:
    `accept X then Y;` dumps as `accept X;`. Fix: key get_definition() children by NAME, mirroring `__init__`.
  - CONFIRMED silent dumper #2: `SourceSuccessionMember` populated instances dump '' → leading
    `then state W;` loses `then` (AssignmentTest.sysml only corpus evidence).
  - CONFIRMED degrader: n-ary `connect (a, b, c, d)` re-emits as a binary `to`-chain (extra pairwise connections).
  - Byte-unstable but not silent loss: empty-body usage `{ }` collapses to `;` (4 files); comment/whitespace
    reflow (9 files, cosmetic). Other 7 populated-empty classes are correct optional wrappers.
  - 64 grammar classes unreached by the corpus — no PASS claim for them; candidate pool for hand-built fixtures.
  - Evidence: /tmp/sysmlpy-f5/dump_audit_report.md and /tmp/f10_scratch/.
```