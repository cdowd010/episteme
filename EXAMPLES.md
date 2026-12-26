# Epistemic Graph — Worked Examples

This document shows how research is recorded in the epistemic graph through the gateway: what each payload looks like, in which order things are registered, and what the graph does in response. The typed Python helpers (`client.register_hypothesis(...)`) and the MCP tools lead to the same gateway calls.

Read this alongside the [guide](docs/guide.md). The guide explains *what* each piece is; these examples show *how they assemble*.

Every Python block here is executed by the test suite (`tests/test_docs.py`), and each `# → ok`, `# → error` and `# → BLOCKED` is checked against what the gateway really returns.

---

## How to Read These Examples

Each example shows a sequence of gateway calls and annotates what the graph does automatically in response.

```python
import episteme as ep

client = ep.connect(workspace="my-project")
gateway = client.gateway
```

The calls have one form for every kind of entity:

| Call | What it does |
|---|---|
| `gateway.register(resource, {...})` | Add an entity |
| `gateway.set(resource, id, {...})` | Change the fields given, and leave the others alone |
| `gateway.transition(resource, id, status)` | Move an entity to a new status |
| `gateway.remove(resource, id)` | Take out something entered by mistake |
| `gateway.record_run(analysis_id, result, {...})` | Record an analysis result and the observation it gave, together |
| `gateway.review(id, agrees, note)` | Agree with someone else's verdict, or object to it, to a hypothesis, an assumption or a discovery |
| `gateway.apply([...])` | Several changes as one: all or nothing. With `together=False`, those that are sound |
| `gateway.query(name, ...)` | Follow the graph's links |

Each returns a `GatewayResult` with a `status`, a `message`, `findings` and `data`. Outside a `with` block each change is saved as it is made. In a `with ep.connect() as client:` block the changes are saved together when it ends, or not at all if something fails.

**What the gateway does with every change:**
1. The payload is checked: unknown fields, wrong values, missing fields, and broken references return `status="error"`.
2. The change is made on a copy of the graph. If it breaks the structure (a cycle, a duplicate ID, a status change that is not allowed), the call returns `status="error"`.
3. All validators run. If the change *introduces* a CRITICAL finding, it returns `status="BLOCKED"`. Problems that were there already do not block, and neither does recording that something was wrong (see 2.2).
4. Otherwise the result is `status="ok"`, and `findings` has whatever this change newly gave rise to.

With `dry_run=True`, all of this happens but the graph stays as it was.

**Bidirectional links the graph maintains automatically** (you set the forward link, the graph maintains the reverse):

| You set this… | Graph automatically maintains… |
|---|---|
| `Hypothesis.assumptions` | `Assumption.used_in_hypotheses` |
| `Hypothesis.analyses` | `Analysis.hypotheses_covered` |
| `Analysis.uses_parameters` | `Parameter.used_in_analyses` |
| `Prediction.independence_group` | `IndependenceGroup.member_predictions` |
| `Prediction.tests_assumptions` | `Assumption.tested_by` |
| `Hypothesis.objectives` | `Objective.motivates_hypotheses` |
| `Observation.predictions` | `Prediction.observations` |
| `Observation.experiment` | `Experiment.observations` |

**Registration order rules** (you cannot reference an entity that does not yet exist):
- Register `Parameter` before the `Analysis` that uses it.
- Register `Assumption` before the `Hypothesis` that lists it.
- Register `Hypothesis` before the `Prediction` that names it in `hypothesis_ids`.
- Register `IndependenceGroup` before the `Prediction` that joins it.
- Register both `IndependenceGroup`s before the `PairwiseSeparation` that connects them.
- Register `Analysis` before the `Hypothesis` that lists it in `analyses`.
- Register `Prediction` before the `Observation` that bears on it.

---

## Section 1: Foundational Patterns

### 1.1 — Minimal Chain: One Hypothesis, One Prediction, One Analysis

**Scenario:** A chemist hypothesizes that catalyst X increases reaction yield above 50%. They have one empirical assumption, one parameter, one analysis, and one prediction.

**Population sequence — registration order and auto-wired backlinks:**

| Step | Entity registered | Backlinks auto-wired by the graph |
|------|------------------|--------------------------------|
| 1 | `PAR-001` parameter | (none — `used_in_analyses=∅` until AN-001 arrives) |
| 2 | `A-001` assumption | (none — `used_in_hypotheses=∅`, `tested_by=∅`) |
| 3 | `AN-001` analysis | `PAR-001.used_in_analyses ← {AN-001}` |
| 4 | `H-001` hypothesis | `A-001.used_in_hypotheses ← {H-001}` · `AN-001.hypotheses_covered ← {H-001}` |
| 5 | `IG-001` independence group | (none — `member_predictions=∅` until P-001 joins) |
| 6 | `P-001` prediction | `IG-001.member_predictions ← {P-001}` |
| 7 | `O-001` observation, with the result of AN-001 | `P-001.observations ← {O-001}` |
| 8 | adjudicate `P-001 → CONFIRMED` | (status change only, no new structural links) |

**Entity graph (final state):**

```mermaid
%%{init: {"theme": "base", "themeVariables": {"fontSize": "18px", "primaryTextColor": "#111111", "secondaryTextColor": "#111111", "tertiaryTextColor": "#111111", "textColor": "#111111", "lineColor": "#616161"}}}%%
graph LR
classDef bigText font-size:18px,color:#111111;
    PAR001["PAR-001\nα = 0.05\n[Parameter]"]
    A001["A-001\nConditions controlled\n[Assumption · Methodological]"]
    AN001["AN-001\nyield_experiment.py\n[Analysis]"]
    C001["H-001\nCatalyst X raises yield > 0.50\n[Hypothesis · Foundational · Quantitative]"]
    IG001["IG-001\n2024-06 batch\n[IndependenceGroup]"]
    P001["P-001\npredict yield > 0.50\n✅ CONFIRMED  observed=0.57\n[Prediction]"]

    PAR001 -->|"used_in_analyses"| AN001
    AN001 -->|"hypotheses_covered"| C001
    A001 -->|"used_in_hypotheses"| C001
    C001 -->|"hypothesis_ids"| P001
    P001 -->|"independence_group"| IG001
    IG001 -.->|"member_predictions"| P001

    style PAR001 fill:#FF0000,stroke:#FFA500
    style A001 fill:#FFB74D,stroke:#E65100
    style AN001 fill:#64B5F6,stroke:#1565C0
    style C001 fill:#66BB6A,stroke:#2E7D32
    style P001 fill:#CE93D8,stroke:#8E24AA
    style IG001 fill:#B0BEC5,stroke:#546E7A
```

**Color Legend**

| Swatch | Represents |
|---|---|
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#FF0000;border:1px solid #FFA500;"></span> | Parameter |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#FFB74D;border:1px solid #E65100;"></span> | Assumption |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#64B5F6;border:1px solid #1565C0;"></span> | Analysis |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#66BB6A;border:1px solid #2E7D32;"></span> | Hypothesis |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#CE93D8;border:1px solid #8E24AA;"></span> | Prediction |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#B0BEC5;border:1px solid #546E7A;"></span> | Independence group |

Solid arrows = forward links you set explicitly. Dashed arrows = reverse backlinks the graph maintains automatically.

**Step 1: Register the parameter.**

```python
gateway.register("parameter", {
    "id":    "PAR-001",
    "name":  "significance_threshold",
    "value": 0.05,
    "unit":  None,
    "notes": "Two-tailed t-test alpha level",
})
# → ok | PAR-001 registered
# Graph state: parameters: {PAR-001: Parameter(value=0.05, used_in_analyses=set())}
# Note: used_in_analyses is empty — it will be auto-populated when AN-001 is registered.
```

**Step 2: Register the assumption.**

```python
gateway.register("assumption", {
    "id":                      "A-001",
    "statement":               "Reaction temperature, pressure, and reagent concentration "
                               "were held constant across all experimental runs.",
    "type":                    "methodological",                   # AssumptionType.METHODOLOGICAL
    "scope":                   "Yield experiment batch 2024-06",
    "falsifiable_consequence": None,                  # Methodological — no direct refutation_criteria
})
# → ok | A-001 registered
# Graph state: Assumption(used_in_hypotheses=set(), tested_by=set())
# Backlinks start empty; they will be filled by the Hypothesis and Prediction that reference this assumption.
```

**Step 3: Register the analysis.**

```python
gateway.register("analysis", {
    "id":              "AN-001",
    "path":            "analyses/yield_experiment.py",
    "command":         "python yield_experiment.py --batch 2024-06",
    "uses_parameters": ["PAR-001"],
    "notes":           "Two-tailed Welch t-test, 30 runs per condition",
})
# → ok | AN-001 registered
# Graph auto-update: PAR-001.used_in_analyses now includes AN-001.
# Analysis.hypotheses_covered starts empty — it will be auto-populated by the Hypothesis.
```

**Step 4: Register the hypothesis.**

```python
gateway.register("hypothesis", {
    "id":                    "H-001",
    "statement":             "Catalyst X increases mean reaction yield above 0.50 "
                             "under standard laboratory conditions.",
    "type":                  "foundational",          # HypothesisType.FOUNDATIONAL
    "scope":                 "Aqueous organic synthesis, batch process",
    "refutation_criteria":        "A controlled experiment showing mean yield ≤ 0.50 under "
                             "identical conditions would falsify this hypothesis.",
    "category":              "quantitative",             # HypothesisCategory.QUANTITATIVE
    "assumptions":           ["A-001"],               # takes A-001 as given
    "analyses":              ["AN-001"],              # covered by AN-001
    "parameter_constraints": {"PAR-001": "< 0.05"},  # the t-test must be significant
})
# → ok | H-001 registered
# Graph auto-updates:
#   A-001.used_in_hypotheses now includes H-001
#   AN-001.hypotheses_covered now includes H-001
```

**Step 5: Register the independence group.**

```python
gateway.register("independence_group", {
    "id":               "IG-001",
    "label":            "2024-06 yield experiment batch",
    "hypothesis_lineage":    ["H-001"],
    "assumption_lineage": ["A-001"],
    "measurement_regime": "measured",
})
# → ok | IG-001 registered
# Note: only one independence group — zero pairwise separations are required.
# member_predictions starts empty; populated when P-001 is registered.
```

**Step 6: Register the prediction.**

```python
gateway.register("prediction", {
    "id":               "P-001",
    "observable":       "Mean yield in treated group relative to untreated control",
    "tier":             "fully_specified",         # ConfidenceTier.FULLY_SPECIFIED
    "status":           "pending",
    "evidence_kind":    "novel_prediction",        # EvidenceKind.NOVEL_PREDICTION
    "measurement_regime": "measured",
    "predicted":        0.55,                     # specific numerical forecast
    "specification":    "mean(yield_treated) > 0.50 with p < 0.05",
    "derivation":       "H-001 directly states yield exceeds 0.50; A-001 ensures the "
                        "difference is attributable to the catalyst.",
    "hypothesis_ids":         ["H-001"],
    "tests_assumptions": [],                       # not testing A-001 — taking it as given
    "independence_group": "IG-001",
    "free_params":       0,                        # zero free parameters — pure forecast
    "refutation_criteria":        "Mean yield ≤ 0.50 or p ≥ 0.05 would falsify.",
    "analyses":         ["AN-001"],
})
# → ok | P-001 registered
# Graph auto-updates:
#   IG-001.member_predictions now includes P-001
# findings: INFO, A-001 now underpins a prediction but nothing tests it.
```

> **Graph state after step 6:**
> ```
> parameters:         PAR-001 [used_in_analyses={AN-001}]
> assumptions:        A-001   [used_in_hypotheses={H-001}, tested_by=∅]
> analyses:           AN-001  [hypotheses_covered={H-001}]
> hypotheses:         H-001   [assumptions={A-001}, analyses={AN-001}]
> independence_groups: IG-001 [member_predictions={P-001}]  ← auto-wired
> predictions:        P-001   [pending, fully_specified, free_params=0]
> ```
> All structural links are in place. The graph is ready for the observation.

**Step 7: The researcher runs the analysis: mean yield 0.57, p = 0.02. Record what came out.**

Episteme does not run analyses. `record_run` stores the result on the analysis and registers the observation it gave, both or neither. It also notes the parameter values in force, which is how a later change to one of them is noticed.

```python
gateway.record_run("AN-001", {"mean_yield": 0.57, "p": 0.02}, {
    "id":          "O-001",
    "description": "Mean yield 0.57 over 30 treated runs, p = 0.02",
    "value":       0.57,
    "predictions": ["P-001"],
}, git_sha="4f2a91c")
# → ok | both recorded. The observation starts out as preliminary.
# Graph auto-update: P-001.observations now includes O-001.
```

**Step 8: Adjudicate the prediction, and say why.**

```python
gateway.set("prediction", "P-001", {
    "status":   "confirmed",
    "observed": 0.57,
    "adjudication_rationale": {
        "text":          "0.57 is above the 0.50 threshold with p < 0.05.",
        "evidence_refs": ["O-001"],
    },
})
# → ok | P-001 is confirmed
# The evidence is pinned as "O-001@sha256:...". If O-001 is edited later,
# validation reports that this decision rested on something else.
```

**Final graph state — what the queries now return:**

```python
gateway.query("assumption_support_status", assumption="A-001")
# data["result"] = {
#   "direct_hypotheses":      ["H-001"],
#   "dependent_predictions":  ["P-001"],   # P-001's derivation chain includes A-001
#   "tested_by":              [],          # nobody explicitly tests A-001
# }

gateway.query("refutation_impact", prediction="P-001")
# data["result"] = {
#   "hypothesis_ids":        ["H-001"],
#   "hypothesis_ancestors":  [],           # H-001 is foundational: no ancestors
#   "implicit_assumptions":  ["A-001"],    # the full assumption set behind H-001
#   "dependent_hypotheses":  [],           # nothing is built on H-001
#   "dependent_predictions": [],           # and nothing else follows from it
# }
```

The full chain is intact: one parameter, one assumption, one analysis, one hypothesis, one prediction — confirmed by a single independent experiment.

**Conclusion chain — how the epistemic path leads to the outcome:**

```mermaid
%%{init: {"theme": "base", "themeVariables": {"fontSize": "18px", "primaryTextColor": "#111111", "secondaryTextColor": "#111111", "tertiaryTextColor": "#111111", "textColor": "#111111", "lineColor": "#616161"}}}%%
graph TD
classDef bigText font-size:18px,color:#111111;
    A001["A-001\nConditions were controlled\n[Methodological assumption — taken as given]"]
    PAR001["PAR-001\nα = 0.05"]:::bigText
    AN001["AN-001\nyield_experiment.py"]:::bigText
    C001["H-001\nCatalyst X raises reaction yield above 0.50"]:::bigText
    P001["P-001\nPredict: mean yield > 0.50  free_params=0"]:::bigText
    OBS["Observation\nmean yield = 0.57,  p = 0.02"]:::bigText
    OUT["✅ CONFIRMED\nThe hypothesis is grounded.\nOne independent experimental run supports it."]:::bigText

    A001 -->|"underpins"| C001
    PAR001 -->|"parameterises"| AN001
    AN001 -->|"covers"| C001
    C001 -->|"grounds"| P001
    OBS -->|"confirms"| P001
    P001 --> OUT

    style A001 fill:#FFB74D
    style PAR001 fill:#FF0000
    style AN001 fill:#64B5F6
    style C001 fill:#66BB6A
    style P001 fill:#CE93D8
    style OBS fill:#FFCDD2,stroke:#C62828
    style OUT fill:#A5D6A7,stroke:#2E7D32,stroke-width:2px
```

**Color Legend**

| Swatch | Represents |
|---|---|
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#FFB74D;border:1px solid #E65100;"></span> | Assumption |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#64B5F6;border:1px solid #1565C0;"></span> | Analysis |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#66BB6A;border:1px solid #2E7D32;"></span> | Hypothesis |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#CE93D8;border:1px solid #8E24AA;"></span> | Prediction |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#FFCDD2;border:1px solid #C62828;"></span> | Observation |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#A5D6A7;border:2px solid #2E7D32;"></span> | Confirmed outcome |

---

### 1.2 — Hypothesis DAG: Derived Hypotheses and Dependency Traversal

**Scenario:** A materials scientist has three hypotheses. Two are foundational observations; the third is derived from both. A prediction tests the derived hypothesis.

**Hypothesis dependency graph:**
```
H-001 (FOUNDATIONAL): alloy composition determines grain size
H-002 (FOUNDATIONAL): grain size determines tensile strength
    ↓ depends_on
H-003 (DERIVED):      alloy composition predicts tensile strength
    ↓ depends_on H-001 AND H-002
```

```python
gateway.register("hypothesis", {
    "id":            "H-001",
    "statement":     "The ratio of chromium to nickel in the alloy determines "
                     "the average grain size after annealing.",
    "type":          "foundational",
    "scope":         "Cr-Ni alloy series, 800°C anneal",
    "refutation_criteria": "Different Cr:Ni ratios producing identical grain size distributions "
                      "would falsify this.",
    "category":      "qualitative",
})
# → ok

gateway.register("hypothesis", {
    "id":            "H-002",
    "statement":     "Smaller grain size increases tensile strength through the "
                     "Hall-Petch mechanism.",
    "type":          "foundational",
    "scope":         "Polycrystalline metals, ambient temperature",
    "refutation_criteria": "A metal with smaller grains showing equivalent or lower tensile "
                      "strength than a coarser-grained sample would falsify this.",
    "category":      "quantitative",
})
# → ok

gateway.register("hypothesis", {
    "id":            "H-003",
    "statement":     "Increasing the chromium fraction in Cr-Ni alloys above 18% "
                     "increases tensile strength above 650 MPa after standard annealing.",
    "type":          "derived",
    "scope":         "Cr-Ni alloys, 18–25% Cr range, 800°C anneal",
    "refutation_criteria": "A Cr fraction above 18% producing tensile strength ≤ 650 MPa "
                      "under identical conditions would falsify this.",
    "category":      "quantitative",
    "depends_on":    ["H-001", "H-002"],    # derives from both foundational hypotheses
})
# → ok | H-003 registered
# Graph validates: DFS from H-003 checks H-001 and H-002 — no cycle.
```

**What the traversal queries return:**

```python
gateway.query("hypothesis_lineage", hypothesis="H-003")
# data["result"] = ["H-001", "H-002"]
# "H-003 rests on H-001 and H-002. Both must hold for H-003 to be valid."

gateway.query("hypotheses_depending_on_hypothesis", hypothesis="H-001")
# data["result"] = ["H-003"]
# "If H-001 is retracted, H-003 is immediately downstream."
```

**Hypothesis dependency graph and traversal results:**

```mermaid
%%{init: {"theme": "base", "themeVariables": {"fontSize": "18px", "primaryTextColor": "#111111", "secondaryTextColor": "#111111", "tertiaryTextColor": "#111111", "textColor": "#111111", "lineColor": "#616161"}}}%%
graph TD
classDef bigText font-size:18px,color:#111111;
    C001["H-001\nAlloy composition → grain size\n[Foundational]"]
    C002["H-002\nGrain size → tensile strength\n[Foundational]"]
    C003["H-003\nAlloy composition → tensile strength ≥ 650 MPa\n[Derived]"]

    C001 -->|"depends_on"| C003
    C002 -->|"depends_on"| C003

    LIN["hypothesis_lineage(H-003)\n= {H-001, H-002}\n'H-003 rests on both foundational hypotheses'"]:::bigText
    DEP["hypotheses_depending_on(H-001)\n= {H-003}\n'Retract H-001 → H-003 is downstream'"]:::bigText
    style LIN color:#000
    style DEP color:#000

    C003 -.->|"lineage traversal"| LIN
    C001 -.->|"dependents traversal"| DEP

    style C001 fill:#66BB6A,stroke:#2E7D32
    style C002 fill:#66BB6A,stroke:#2E7D32
    style C003 fill:#A5D6A7,stroke:#388E3C,stroke-width:2px
    style LIN fill:#E0E0E0,stroke:#757575
    style DEP fill:#E0E0E0,stroke:#757575
```

**Color Legend**

| Swatch | Represents |
|---|---|
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#66BB6A;border:2px solid #2E7D32;"></span> | Foundational hypothesis |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#A5D6A7;border:1px solid #388E3C;"></span> | Derived hypothesis |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#E0E0E0;border:1px solid #757575;"></span> | Query result |

**Cycle detection: what happens if you try to create a cycle.**

After these three hypotheses exist, this registration is attempted:

```python
gateway.register("hypothesis", {
    "id":         "H-004",
    "statement":  "Tensile strength feeds back into grain size during work hardening.",
    "type":       "derived",
    "scope":      "...",
    "refutation_criteria": "...",
    "depends_on": ["H-002", "H-003"],
})
# → ok (H-004 is not a cycle — it depends on H-002 and H-003, but nothing depends on H-004 yet)

# Now attempt a problematic update that would make H-002 depend on H-004,
# which already transitively depends on H-002:
gateway.set("hypothesis", "H-002", {
    "depends_on": ["H-004"],   # H-004 → H-003 → H-002: this would be a cycle
})
# → error | the message names the cycle
# Nothing has changed: H-002 still has no depends_on.
```

---

### 1.3 — Assumption Testability: `tests_assumptions` vs `conditional_on`

**Scenario:** A physicist has an empirical assumption about detector calibration. Two predictions correctly reference it in different ways. A third prediction (incorrectly) tries to put it in both roles at once.

```python
gateway.register("assumption", {
    "id":                      "A-001",
    "statement":               "The calorimeter energy scale is calibrated to within ±2% "
                               "across the full detection range.",
    "type":                    "empirical",               # AssumptionType.EMPIRICAL
    "scope":                   "LHC Run 3 dataset",
    "falsifiable_consequence": "Known-mass particle resonances reconstructed with a mean "
                               "energy offset > 2% would falsify this calibration claim.",
})
# → ok | A-001 registered. tested_by is empty — no predictions yet.
```

**P-001 is explicitly designed to test whether A-001 holds** (tests_assumptions):

```python
gateway.register("prediction", {
    "id":               "P-001",
    "observable":       "Z boson mass reconstructed from calorimeter deposits",
    "tier":             "fully_specified",
    "status":           "pending",
    "evidence_kind":    "novel_prediction",
    "measurement_regime": "measured",
    "predicted":        91.188,            # known Z mass in GeV
    "specification":    "Reconstructed Z mass within ±2% of 91.188 GeV",
    "hypothesis_ids":        [],                # tests the assumption directly, not a downstream hypothesis
    "tests_assumptions": ["A-001"],        # THIS prediction tests the calibration
    "free_params":      0,
    "refutation_criteria":        "Reconstructed Z mass offset > 2% of nominal would falsify A-001.",
})
# → ok | P-001 registered
# Graph auto-update: A-001.tested_by now includes P-001.
```

**P-002 takes A-001 as a given (conditional_on):**

```python
gateway.register("hypothesis", {
    "id":            "H-001",
    "statement":     "The Higgs boson couples to the Z boson with strength predicted by the SM.",
    "type":          "foundational",
    "scope":         "Standard Model predictions",
    "refutation_criteria": "A measured HZZ coupling deviating > 3σ from SM prediction.",
    "assumptions":   ["A-001"],            # takes calibration as given
})

gateway.register("prediction", {
    "id":               "P-002",
    "observable":       "HZZ coupling strength κ_Z",
    "tier":             "conditional",
    "status":           "pending",
    "evidence_kind":    "novel_prediction",
    "measurement_regime": "measured",
    "predicted":        1.0,               # SM predicts exactly 1.0
    "specification":    "κ_Z within 1.0 ± 0.15 (current experimental precision)",
    "hypothesis_ids":        ["H-001"],
    "conditional_on":   ["A-001"],         # prediction only valid IF calibration holds
    "tests_assumptions": [],
    "free_params":      0,
    "refutation_criteria":        "κ_Z deviating > 3σ from 1.0.",
})
# → ok | P-002 registered
# P-002 takes A-001 as a given. If A-001 is later falsified, P-002's results are suspect.
```

**Semantic distinction between the two valid predictions:**

```mermaid
%%{init: {"theme": "base", "themeVariables": {"fontSize": "18px", "primaryTextColor": "#111111", "secondaryTextColor": "#111111", "tertiaryTextColor": "#111111", "textColor": "#111111", "lineColor": "#616161"}}}%%
graph TD
classDef bigText font-size:18px,color:#111111;
    A001["A-001\nCalorimeter calibration ±2%\n[Assumption · Empirical]"]

    P001["P-001\nZ boson mass reconstruction\ntests_assumptions: A-001\n\nDesigned to VERIFY whether A-001 is true.\nIf CONFIRMED → A-001 is validated.\nIf REFUTED → A-001 is under direct pressure."]:::bigText

    P002["P-002\nHZZ coupling strength κ_Z\nconditional_on: A-001\n\nTakes A-001 as a GIVEN.\nOnly valid if calibration holds.\nDoes not test whether it holds."]:::bigText

    A001 -->|"tested_by  [auto-wired]"| P001
    A001 -.->|"conditional dependency\n(P-002 is only valid while A-001 holds)"| P002

    style A001 fill:#FFB74D,stroke:#E65100,stroke-width:2px
    style P001 fill:#CE93D8,stroke:#2E7D32,stroke-width:2px
    style P002 fill:#CE93D8,stroke:#8E24AA
```

**Color Legend**

| Swatch | Represents |
|---|---|
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#FFB74D;border:1px solid #E65100;"></span> | Assumption |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#CE93D8;border:2px solid #2E7D32;"></span> | Prediction: tests assumption |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#CE93D8;border:1px solid #8E24AA;"></span> | Prediction: conditional on assumption |

If P-001 is later REFUTED, `validate_conditional_assumption_pressure` will emit a WARNING for P-002 — because P-002's conditional basis is now under adversarial pressure.

**P-003 (incorrect) tries to both test and condition on A-001:**

```python
gateway.register("prediction", {
    "id":               "P-003",
    "observable":       "Some other observable",
    "tier":             "conditional",
    "status":           "pending",
    "evidence_kind":    "novel_prediction",
    "measurement_regime": "measured",
    "predicted":        42.0,
    "hypothesis_ids":        ["H-001"],
    "conditional_on":   ["A-001"],         # takes A-001 as given...
    "tests_assumptions": ["A-001"],        # ...AND tests A-001 simultaneously — contradiction
    "free_params":      0,
})
# → error | the prediction has A-001 in both tests_assumptions and conditional_on
# A prediction cannot test an assumption and at the same time depend on it being true.
# P-003 does not exist in the graph.
```

**What validation reports at this point:**

```python
for finding in gateway.validate():
    print(finding.severity.name, finding.source, finding.message)
```

Nothing CRITICAL and no warnings, only an INFO: P-001 cites no hypothesis, so nothing connects it to the reasoning. That is deliberate here, because it tests the assumption itself.

### 1.4 — A Claim That Can Be Checked, and a Second Opinion

**Scenario:** An agent predicts that label smoothing brings the expected calibration error of a model below 0.03, runs the training, and gets 0.041. A colleague reviews the verdict.

The agent works under the rules for agents, as it does over MCP:

```python
import episteme as ep

agent = ep.connect(graph=gateway.graph, agent_id="bot-1", agent_rules=True).gateway
agent.register("hypothesis", {"id": "H-001", "statement": "Label smoothing improves calibration"})
agent.register("prediction", {
    "id":             "P-001",
    "observable":     "expected calibration error",
    "predicted":      "< 0.03",
    "evidence_kind":  "novel_prediction",      # an agent has to say what was known beforehand
    "hypothesis_ids": ["H-001"],
})
# → ok | Registered prediction 'P-001'; read '< 0.03' as {"below": 0.03}
agent.register("analysis", {"id": "AN-001", "path": "train.py"})
agent.record_run("AN-001", 0.041, {
    "id":          "OBS-001",
    "description": "ECE over 3 seeds",
    "uncertainty": 0.002,
    "predictions": ["P-001"],
}, git_sha="4f1c2ab")
```

**Calling it a success is refused.** The claim says what would count, so the gateway can tell that 0.041 does not meet it:

```python
agent.set("prediction", "P-001", {
    "status":                 "confirmed",
    "observed":               0.041,
    "observed_uncertainty":   0.002,
    "adjudication_rationale": {"text": "Close enough", "evidence_refs": ["OBS-001"]},
})
# → error | P-001 cannot be confirmed: observed 0.041 ± 0.002 is outside the predicted < 0.03.
# Set it to refuted
```

A person who does the same gets a WARNING that says the same thing, and the verdict goes through.

**The honest verdict goes through, and waits for a review**, because the agent recorded all of the evidence itself:

```python
agent.set("prediction", "P-001", {
    "status":                 "refuted",
    "observed":               0.041,
    "observed_uncertainty":   0.002,
    "adjudication_rationale": {"text": "Above 0.03 on every seed", "evidence_refs": ["OBS-001"]},
})
# → ok | Updated prediction 'P-001'; if what failed is not the hypothesis but the derivation
# or the test, say so with `fault` in the adjudication_rationale; it awaits review by someone else
# WARNING: refuted prediction, but everything it follows from is still upheld (H-001):
# retract or revise a hypothesis, or question an assumption
```

The warning stays until the refutation has consequences: H-001 revised or retracted, or a reason why the fault lies elsewhere (see 2.2).

**A colleague reviews it.** Anyone but whoever decided the verdict or recorded its evidence can, and an agent has to say why:

```python
colleague = ep.connect(graph=agent.graph, agent_id="ada").gateway
colleague.review("P-001", True, "Recomputed from the training logs")
# → ok | Agreed with the verdict on 'P-001'
```

The review holds a hash of the verdict and the claim. If either changes, it no longer counts, and the verdict waits again. A disagreement needs a reason, and stays on record as a finding until the verdict changes. From the command line, `episteme review` goes through what is waiting.

---

## Section 2: Complex Patterns and Edge Cases

### 2.1 — Parameter Update Cascade

**Scenario:** A computational biologist runs a gene expression analysis using a false-discovery-rate threshold. She later changes the threshold. This does not automatically invalidate any results — it creates a staleness signal that the blast-radius query surfaces.

**Initial state after registering all entities:**

```python
gateway.register("parameter", {
    "id":    "PAR-001",
    "name":  "fdr_threshold",
    "value": 0.05,
    "unit":  None,
    "notes": "Benjamini-Hochberg FDR threshold for differential expression calls",
})
# → ok

gateway.register("analysis", {
    "id":              "AN-001",
    "path":            "analyses/rna_seq_deg.py",
    "command":         "python rna_seq_deg.py --fdr 0.05",
    "uses_parameters": ["PAR-001"],
})
# → ok | PAR-001.used_in_analyses auto-updated to {AN-001}

gateway.register("hypothesis", {
    "id":                    "H-001",
    "statement":             "BRCA1 expression is significantly downregulated in "
                             "triple-negative breast cancer samples relative to controls.",
    "type":                  "foundational",
    "scope":                 "TCGA BRCA cohort, n=120",
    "refutation_criteria":        "A well-powered study finding no significant differential "
                             "expression at FDR < 0.05 would falsify this.",
    "category":              "quantitative",
    "analyses":              ["AN-001"],
    "parameter_constraints": {"PAR-001": "< 0.05"},  # this hypothesis has a threshold on PAR-001
})
# → ok | AN-001.hypotheses_covered auto-updated to {H-001}

gateway.register("hypothesis", {
    "id":                    "H-002",
    "statement":             "ATM expression is significantly upregulated in "
                             "triple-negative breast cancer samples relative to controls.",
    "type":                  "foundational",
    "scope":                 "TCGA BRCA cohort, n=120",
    "refutation_criteria":        "...",
    "category":              "quantitative",
    "analyses":              ["AN-001"],
    "parameter_constraints": {"PAR-001": "< 0.05"},
})
# → ok

gateway.register("independence_group", {
    "id":    "IG-001",
    "label": "TCGA BRCA RNA-seq differential expression analysis",
    "hypothesis_lineage":      ["H-001", "H-002"],
    "assumption_lineage": [],
    "measurement_regime": "measured",
})

gateway.register("prediction", {
    "id":               "P-001",
    "observable":       "BRCA1 log2 fold-change between TNBC and control",
    "tier":             "fully_specified",
    "status":           "confirmed",
    "evidence_kind":    "retrodiction",
    "measurement_regime": "measured",
    "predicted":        -1.5,
    "observed":          -1.7,
    "hypothesis_ids":        ["H-001"],
    "independence_group": "IG-001",
    "analyses":         ["AN-001"],
    "free_params":      0,
})
# → ok

gateway.register("prediction", {
    "id":               "P-002",
    "observable":       "ATM log2 fold-change between TNBC and control",
    "tier":             "fully_specified",
    "status":           "confirmed",
    "evidence_kind":    "retrodiction",
    "measurement_regime": "measured",
    "predicted":        1.2,
    "observed":          1.1,
    "hypothesis_ids":        ["H-002"],
    "independence_group": "IG-001",
    "analyses":         ["AN-001"],
    "free_params":      0,
})
# → ok
```

**Graph state after initial registration (before parameter change):**

```mermaid
%%{init: {"theme": "base", "themeVariables": {"fontSize": "18px", "primaryTextColor": "#111111", "secondaryTextColor": "#111111", "tertiaryTextColor": "#111111", "textColor": "#111111", "lineColor": "#616161"}}}%%
graph LR
classDef bigText font-size:18px,color:#111111;
    PAR001["PAR-001\nfdr_threshold = 0.05\n[Parameter]"]
    AN001["AN-001\nrna_seq_deg.py\n[Analysis]"]
    C001["H-001\nBRCA1 downregulated\n[Hypothesis · Foundational]"]
    C002["H-002\nATM upregulated\n[Hypothesis · Foundational]"]
    IG001["IG-001\nTCGA BRCA cohort\n[IndependenceGroup]"]
    P001["P-001\nBRCA1 log2FC\nCONFIRMED  observed=−1.7\n[Prediction]"]
    P002["P-002\nATM log2FC\nCONFIRMED  observed=1.1\n[Prediction]"]

    PAR001 -->|"used_in_analyses"| AN001
    AN001 -->|"hypotheses_covered"| C001
    AN001 -->|"hypotheses_covered"| C002
    C001 -->|"hypothesis_ids"| P001
    C002 -->|"hypothesis_ids"| P002
    P001 -->|"independence_group"| IG001
    P002 -->|"independence_group"| IG001

    style PAR001 fill:#FF0000
    style AN001 fill:#64B5F6
    style C001 fill:#66BB6A
    style C002 fill:#66BB6A
    style IG001 fill:#B0BEC5
    style P001 fill:#CE93D8
    style P002 fill:#CE93D8
```

**Color Legend**

| Swatch | Represents |
|---|---|
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#FF0000;border:1px solid #ff9100;"></span> | Parameter |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#64B5F6;border:1px solid #1565C0;"></span> | Analysis |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#66BB6A;border:1px solid #2E7D32;"></span> | Hypothesis |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#CE93D8;border:1px solid #8E24AA;"></span> | Prediction |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#B0BEC5;border:1px solid #546E7A;"></span> | Independence group |

The result behind both predictions is on record:

```python
gateway.record_run("AN-001", {"BRCA1": -1.7, "ATM": 1.1}, {
    "id":          "O-001",
    "description": "Log2 fold-changes of BRCA1 and ATM, TNBC against control",
    "predictions": ["P-001", "P-002"],
})
# → ok | AN-001 now has a result, and the parameter values it was computed with
```

**Regulatory guidance changes the FDR standard to 0.01.**

```python
gateway.set("parameter", "PAR-001", {
    "value": 0.01,           # changed from 0.05 → 0.01
    "notes": "Updated to 0.01 per journal submission requirements",
})
# → ok | with a WARNING: the result of AN-001 is stale, which affects P-001 and P-002
# P-001 and P-002 remain confirmed. AN-001 is unchanged.
# Nothing is automatically invalidated. The graph records what IS; it does not
# make judgments about what SHOULD be done.
```

**Now query the blast radius:**

```python
gateway.query("parameter_impact", parameter="PAR-001")
# data["result"] = {
#   "stale_analyses":         ["AN-001"],          # AN-001 uses PAR-001
#   "constrained_hypotheses": ["H-001", "H-002"],  # both have parameter_constraints on PAR-001
#   "affected_hypotheses":    ["H-001", "H-002"],  # covered by a stale analysis, or constrained
#   "affected_predictions":   ["P-001", "P-002"],  # all predictions downstream
# }
```

**Blast-radius diagram — what `parameter_impact(PAR-001)` surfaces:**

```mermaid
%%{init: {"theme": "base", "themeVariables": {"fontSize": "18px", "primaryTextColor": "#111111", "secondaryTextColor": "#111111", "tertiaryTextColor": "#111111", "textColor": "#111111", "lineColor": "#616161"}}}%%
graph TD
classDef bigText font-size:18px,color:#111111;
    PAR001["PAR-001\nfdr_threshold: 0.05 → 0.01\n[Parameter changed]"]
    AN001["AN-001\n⚠️ STALE\n(was run with --fdr 0.05)"]:::bigText
    C001["H-001  ⚠️ AFFECTED\nparameter_constraints: PAR-001 < 0.05\n→ constraint annotation now stale"]:::bigText
    C002["H-002  ⚠️ AFFECTED\nparameter_constraints: PAR-001 < 0.05\n→ constraint annotation now stale"]:::bigText
    P001["P-001  ⚠️ AFFECTED\nCONFIRMED — but based on stale analysis"]:::bigText
    P002["P-002  ⚠️ AFFECTED\nCONFIRMED — but based on stale analysis"]:::bigText
    ACTION["Researcher must:\n1. Re-run AN-001 with --fdr 0.01\n2. Record new results\n3. Decide whether to transition P-001/P-002\n4. Update H-001/H-002 constraint annotations"]:::bigText

    PAR001 -->|"stale_analyses"| AN001
    PAR001 -->|"constrained_hypotheses"| C001
    PAR001 -->|"constrained_hypotheses"| C002
    AN001 -->|"affected_hypotheses"| C001
    AN001 -->|"affected_hypotheses"| C002
    C001 -->|"affected_predictions"| P001
    C002 -->|"affected_predictions"| P002
    P001 & P002 -.->|"researcher decision required"| ACTION

    style PAR001 fill:#F44336,stroke:#C62828,stroke-width:2px
    style AN001 fill:#FFCDD2,stroke:#E57373
    style C001 fill:#FFCC80,stroke:#EF6C00
    style C002 fill:#FFCC80,stroke:#EF6C00
    style P001 fill:#E1BEE7,stroke:#8E24AA
    style P002 fill:#E1BEE7,stroke:#8E24AA
    style ACTION fill:#FFF176,stroke:#F9A825
```

**Color Legend**

| Swatch | Represents |
|---|---|
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#F44336;border:2px solid #C62828;"></span> | Changed parameter |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#FFCDD2;border:1px solid #E57373;"></span> | Stale analysis |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#FFCC80;border:1px solid #EF6C00;"></span> | Affected hypothesis |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#E1BEE7;border:1px solid #8E24AA;"></span> | Affected prediction |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#FFF176;border:1px solid #F9A825;"></span> | Required action |

**What this means:** The analysis `AN-001` was run with `--fdr 0.05`. The threshold is now 0.01. Some genes that were called significant at 0.05 may not meet 0.01. The researcher needs to:
1. Re-run `AN-001` with `--fdr 0.01`.
2. Record the new result with `record_run`, which clears the warning.
3. Check whether P-001 and P-002's observed values still hold under the stricter threshold.
4. If BRCA1 no longer meets FDR < 0.01, transition P-001 to `STRESSED` or `REFUTED`.
5. Update `H-001.parameter_constraints` to reflect the new threshold.

The graph has not made any of these decisions. It has surfaced the complete structural consequence of the parameter change and left the scientific judgment to the researcher.

**How staleness is decided:** `record_run` keeps the value each parameter had. The warning says that a value now differs from the one the result was computed with. Setting it back to 0.05, or recording a new run, makes it go away.

---

### 2.2 — Hypothesis Retraction and What It Leaves Behind

**Scenario:** Three hypotheses in a dependency chain. A foundational hypothesis is found to be wrong. Retracting it leaves everything that was built on it without support. The graph says so, and keeps saying so until each piece has been dealt with.

```python
gateway.register("hypothesis", {
    "id":            "H-001",
    "statement":     "Aspirin irreversibly inhibits COX-1 and COX-2 enzymes.",
    "type":          "foundational",
    "scope":         "In vitro and in vivo pharmacological studies",
    "refutation_criteria": "Reversal of platelet aggregation inhibition after aspirin "
                      "cessation within 24 hours would falsify irreversibility.",
    "category":      "qualitative",
})

gateway.register("hypothesis", {
    "id":            "H-002",
    "statement":     "COX inhibition by aspirin reduces thromboxane A2 synthesis.",
    "type":          "derived",
    "scope":         "Platelet function studies",
    "refutation_criteria": "...",
    "category":      "qualitative",
    "depends_on":    ["H-001"],
})

gateway.register("hypothesis", {
    "id":            "H-003",
    "statement":     "Low-dose aspirin reduces secondary cardiovascular event risk "
                     "through sustained platelet inhibition.",
    "type":          "derived",
    "scope":         "Secondary prevention population, 81mg daily",
    "refutation_criteria": "...",
    "category":      "qualitative",
    "depends_on":    ["H-002"],
})

gateway.register("prediction", {
    "id":               "P-001",
    "observable":       "Relative risk of MI in aspirin vs. placebo group",
    "tier":             "fully_specified",
    "status":           "confirmed",
    "evidence_kind":    "retrodiction",
    "measurement_regime": "measured",
    "predicted":        0.75,
    "observed":          0.72,
    "hypothesis_ids":        ["H-001", "H-002", "H-003"],
    "free_params":      0,
})
```

**Dependency graph — what the retraction reaches:**

```mermaid
%%{init: {"theme": "base", "themeVariables": {"fontSize": "18px", "primaryTextColor": "#111111", "secondaryTextColor": "#111111", "tertiaryTextColor": "#111111", "textColor": "#111111", "lineColor": "#616161"}}}%%
graph TD
classDef bigText font-size:18px,color:#111111;
    C001["H-001\nAspirin inhibits COX-1 & COX-2\nRETRACTED"]
    C002["H-002\nCOX inhibition reduces TXA2\n[depends_on H-001]"]
    C003["H-003\nAspirin reduces CV risk\n[depends_on H-002]"]
    P001["P-001\nRR of MI = 0.75\nCONFIRMED\n[hypothesis_ids: H-001, H-002, H-003]"]
    LEFT["2 CRITICAL findings, until resolved\nP-001 cites a retracted hypothesis\nH-002 depends on a retracted hypothesis"]:::bigText

    C001 -->|"depends_on"| C002
    C002 -->|"depends_on"| C003
    C001 -.->|"cited by"| P001
    C002 -.->|"cited by"| P001
    C003 -.->|"cited by"| P001
    P001 & C002 -->|"reported by validation"| LEFT

    style C001 fill:#C62828,stroke:#C62828,stroke-width:2px
    style C002 fill:#66BB6A
    style C003 fill:#66BB6A
    style P001 fill:#CE93D8
    style LEFT fill:#FFCDD2,stroke:#C62828,stroke-width:2px
```

**Color Legend**

| Swatch | Represents |
|---|---|
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#F44336;border:2px solid #C62828;"></span> | Being retracted |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#66BB6A;border:1px solid #2E7D32;"></span> | Downstream hypothesis |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#CE93D8;border:1px solid #8E24AA;"></span> | Prediction citing retracted hypothesis |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#FFCDD2;border:2px solid #C62828;"></span> | Open problem |

**Suppose new research shows that the inhibition is reversible in endothelial tissue. H-001 is wrong as stated.**

```python
result = gateway.transition("hypothesis", "H-001", "retracted")
# → ok | 2 CRITICAL finding(s) need attention as a result
for finding in result.findings:
    print(finding.severity.name, finding.source, finding.message)
# CRITICAL predictions/P-001 Prediction cites retracted hypothesis(s): H-001
# CRITICAL hypotheses/H-002 Hypothesis depends on retracted hypothesis(s): H-001
```

The retraction is recorded at once. A tool that refused it until everything downstream had been tidied up would teach people to leave bad news out. What the retraction does do is turn the graph's state CRITICAL, and `episteme validate` exits with an error until that is resolved.

What *is* blocked is building anything new on it:

```python
gateway.register("prediction", {
    "id":             "P-002",
    "observable":     "Bleeding time 24 hours after the last dose",
    "predicted":      "prolonged",
    "hypothesis_ids": ["H-001"],
})
# → BLOCKED | the prediction cites a retracted hypothesis
```

**Dealing with what is left behind:**

```python
# P-001 also follows from H-002 and H-003, so it survives without H-001.
gateway.set("prediction", "P-001", {
    "hypothesis_ids": ["H-002", "H-003"],
    "derivation":     "Revised: rests on H-002 and H-003 only. H-001 was retracted.",
})
# → ok

# H-002 has support of its own, so it now stands by itself.
gateway.set("hypothesis", "H-002", {
    "type":       "foundational",
    "depends_on": [],
})
# → ok | nothing CRITICAL is left
```

**Lesson:** Every entity that rested on a retracted hypothesis has to be looked at, and someone has to decide: revise it, retract it too, or show that it stands on other grounds. The graph does not make that decision, but it does not let it be forgotten either.

---

### 2.3 — Independence Groups: Registration Order

**Scenario:** A researcher wants to register two independent experimental runs as separate independence groups and document why they are independent. The correct registration order is: groups first (empty), then the pairwise separation, then predictions into each group.

```python
gateway.register("hypothesis", {
    "id": "H-001", "statement": "The fold is stable above 310 K.", "type": "foundational",
})
# → ok

gateway.register("independence_group", {"id": "IG-001", "label": "Lab A: NMR experiment"})
# → ok | 1 group, so nothing to separate
gateway.register("independence_group", {"id": "IG-002", "label": "Lab B: independent NMR replication"})
# → ok | 2 groups, but neither has predictions yet

gateway.register("pairwise_separation", {
    "id": "PS-001", "group_a": "IG-001", "group_b": "IG-002",
    "basis": "Different instruments at geographically separate sites.",
})
# → ok | both groups exist; separation documented

gateway.register("prediction", {
    "id": "P-001", "observable": "Melting point, lab A", "predicted": 318,
    "hypothesis_ids": ["H-001"], "independence_group": "IG-001",
})
# → ok | IG-001 now has a prediction
gateway.register("prediction", {
    "id": "P-002", "observable": "Melting point, lab B", "predicted": 318,
    "hypothesis_ids": ["H-001"], "independence_group": "IG-002",
})
# → ok | both groups are active, and PS-001 says why they are independent
```

The validator rule: *a PairwiseSeparation is required for every pair of independence groups that both have predictions about the **same hypothesis**, because that is where they would be counted as separate evidence. Empty groups are declarations of intent, and groups about different hypotheses are never added up. Neither needs a separation.*

**The consequence of skipping the separation:** with predictions about H-001 in both groups, the separation can no longer be left out.

```python
gateway.remove("pairwise_separation", "PS-001")
# → BLOCKED | IG-001 and IG-002 both bear on H-001, and nothing says they are independent
```

If you do have the predictions first, register the last one and the separation together:

```python
gateway.register("independence_group", {"id": "IG-003", "label": "Lab C: calorimetry"})
# → ok
prediction = {
    "id": "P-003", "observable": "Melting point, lab C", "predicted": 318,
    "hypothesis_ids": ["H-001"], "independence_group": "IG-003",
}
gateway.register("prediction", prediction)
# → BLOCKED | IG-003 is separated from neither IG-001 nor IG-002
gateway.apply([
    {"verb": "register", "resource": "prediction", "payload": prediction},
    {"verb": "register", "resource": "pairwise_separation", "payload": {
        "id": "PS-002", "group_a": "IG-001", "group_b": "IG-003",
        "basis": "Calorimetry shares neither instrument nor principle with NMR."}},
    {"verb": "register", "resource": "pairwise_separation", "payload": {
        "id": "PS-003", "group_a": "IG-002", "group_b": "IG-003",
        "basis": "Calorimetry shares neither instrument nor principle with NMR."}},
])
# → ok | checked once, on the outcome
```

**Correct registration sequence:**

```mermaid
%%{init: {"theme": "base", "themeVariables": {"fontSize": "18px", "primaryTextColor": "#111111", "secondaryTextColor": "#111111", "tertiaryTextColor": "#111111", "textColor": "#111111", "lineColor": "#616161"}}}%%
graph TD
classDef bigText font-size:18px,color:#111111;
    S1["1. Register IG-001  (empty)  ✓"]:::bigText
    S2["2. Register IG-002  (empty)  ✓\n   Neither group has predictions yet —\n   separation check does not fire"]:::bigText
    S3["3. Register PS-001  ✓\n   (basis: different instruments, different sites)"]:::bigText
    S4["4. Register P-001 → IG-001  ✓\n   (IG-002 still empty — check skipped)"]:::bigText
    S5["5. Register P-002 → IG-002  ✓\n   Both groups now active + PS-001 exists\n   → validator satisfied"]:::bigText
    S1 --> S2 --> S3 --> S4 --> S5
```

```mermaid
%%{init: {"theme": "base", "themeVariables": {"fontSize": "18px", "primaryTextColor": "#111111", "secondaryTextColor": "#111111", "tertiaryTextColor": "#111111", "textColor": "#111111", "lineColor": "#616161"}}}%%
graph LR
classDef bigText font-size:18px,color:#111111;
    LS[" Registration step "]:::bigText
    style LS fill:#E0E0E0,stroke:#757575
```

---

## Section 3: Real-World Full Chains

### 3.1 — Eddington 1919: Confirming General Relativity

**Context:** Einstein's General Relativity (1915) predicted that light passing near a massive body would be deflected. The predicted angle — 1.75 arcseconds at the solar limb — was exactly twice the Newtonian prediction. In May 1919, Arthur Eddington led expeditions to Sobral (Brazil) to photograph stars near the solar limb during a total eclipse. The Sobral result confirmed the GR prediction.

This example shows: foundational + derived hypothesis chain, FULLY_SPECIFIED prediction from a pure theoretical deduction, NOVEL_PREDICTION evidence kind (prediction made in 1915, measured in 1919), and a parameter carrying the numerical forecast.

**Population sequence:**

| Step | Entity | Backlinks auto-wired |
|------|--------|---------------------|
| 1 | `PAR-001` 1.75 arcsec | — |
| 2 | `A-001` plate accuracy | — |
| 3 | `A-002` reference stars stable | — |
| 4 | `OBJ-001` General Relativity | — |
| 5 | `H-001` spacetime curvature | `OBJ-001.motivates_hypotheses ← {H-001}` |
| 6 | `H-002` null geodesics | `OBJ-001.motivates_hypotheses ← {H-002}` |
| 7 | `H-003` 1.75 arcsec deflection (derived) | `OBJ-001.motivates_hypotheses ← {H-003}` · `A-001.used_in_hypotheses ← {H-003}` · `A-002.used_in_hypotheses ← {H-003}` |
| 8 | `AN-001` eddington_sobral_1919.py | `PAR-001.used_in_analyses ← {AN-001}` |
| 9 | update `H-003` to link `AN-001` | `AN-001.hypotheses_covered ← {H-003}` |
| 10 | `IG-001` Sobral expedition | — |
| 11 | `P-001` predict 1.75 arcsec | `IG-001.member_predictions ← {P-001}` · `A-001.tested_by ← {P-001}` |
| 12 | `O-001` measured 1.98 arcsec, then adjudicate `P-001 → CONFIRMED` | `P-001.observations ← {O-001}` |
| 13 | `D-001` Discovery | — |

**Entities registered in order:**

```python
# --- Parameters ---

gateway.register("parameter", {
    "id":     "PAR-001",
    "name":   "gr_predicted_deflection_arcsec",
    "value":  1.75,
    "unit":   "arcsec",
    "source": "Einstein 1915, Annalen der Physik",
    "notes":  "Predicted angular deflection of starlight at the solar limb under GR. "
              "Newtonian prediction is exactly half this value (0.875 arcsec).",
})
# → ok

# --- Assumptions ---

gateway.register("assumption", {
    "id":                      "A-001",
    "statement":               "Photographic plate astrometry at the Sobral site achieved "
                               "positional accuracy sufficient to distinguish 1.75 arcsec "
                               "deflection from 0.875 arcsec.",
    "type":                    "empirical",            # EMPIRICAL
    "scope":                   "Sobral eclipse expedition, 29 May 1919",
    "falsifiable_consequence": "If calibration stars show systematic position errors "
                               "> 0.3 arcsec, the measurement precision is insufficient "
                               "to discriminate between the GR and Newtonian predictions.",
    "source":                  "Dyson, Eddington, Davidson 1920 MNRAS",
})
# → ok

gateway.register("assumption", {
    "id":       "A-002",
    "statement": "The reference star positions measured during the eclipse are not "
                 "themselves displaced by the solar gravitational field at the plate scale.",
    "type":     "methodological",            # METHODOLOGICAL — systematic control
    "scope":    "Sobral eclipse expedition, 29 May 1919",
    "notes":    "Reference stars were chosen sufficiently far from the solar limb to "
                "keep their own deflection below 0.05 arcsec.",
})
# → ok

# --- Objective ---

gateway.register("objective", {
    "id":     "OBJ-001",
    "title":  "General Relativity",
    "kind":   "explanatory",
    "status": "active",
    "summary": "Einstein's theory that gravity is the curvature of spacetime produced "
               "by mass-energy. Replaces Newtonian gravity at high mass/velocity regimes.",
    "source": "Einstein 1915",
})
# → ok

# --- Hypotheses ---

gateway.register("hypothesis", {
    "id":            "H-001",
    "statement":     "General Relativity describes gravity as spacetime curvature "
                     "proportional to the local mass-energy density.",
    "type":          "foundational",
    "scope":         "All physical regimes where GR has been tested",
    "refutation_criteria": "Any observation inconsistent with the Einstein field equations "
                      "at a statistically significant level would falsify this.",
    "category":      "qualitative",
    "source":        "Einstein 1915",
    "objectives":    ["OBJ-001"],
})
# → ok

gateway.register("hypothesis", {
    "id":            "H-002",
    "statement":     "Electromagnetic radiation propagates along null geodesics in "
                     "curved spacetime.",
    "type":          "foundational",
    "scope":         "All physical regimes where GR has been tested",
    "refutation_criteria": "Detection of photons following paths inconsistent with null "
                      "geodesic equations in a known gravitational field.",
    "category":      "qualitative",
    "source":        "Einstein 1916",
    "objectives":    ["OBJ-001"],
})
# → ok

gateway.register("hypothesis", {
    "id":            "H-003",
    "statement":     "The gravitational field of the Sun causes a measurable deflection "
                     "of light rays passing near the solar limb, equal to 1.75 arcsec.",
    "type":          "derived",
    "scope":         "Solar limb, passing starlight",
    "refutation_criteria": "Measured deflection outside the range 1.75 ± 0.3 arcsec would "
                      "falsify this hypothesis (within 1919 measurement precision).",
    "category":      "quantitative",
    "depends_on":    ["H-001", "H-002"],
    "assumptions":   ["A-001", "A-002"],
    "parameter_constraints": {"PAR-001": "== 1.75"},
    "objectives":    ["OBJ-001"],
})
# → ok
# A-001.used_in_hypotheses auto-updated to {H-003}
# A-002.used_in_hypotheses auto-updated to {H-003}

# --- Analysis ---

gateway.register("analysis", {
    "id":              "AN-001",
    "path":            "analyses/eddington_sobral_1919.py",
    "command":         "python eddington_sobral_1919.py --plates astrographic --stars 7",
    "uses_parameters": ["PAR-001"],
    "notes":           "Re-reduction of Sobral astrographic plates. "
                       "7 stars measured. Mean deflection derived by least squares.",
})
# → ok | PAR-001.used_in_analyses auto-updated to {AN-001}

# Update H-003 to link to the analysis.
# (We register the analysis first, then link H-003 to it.)
gateway.set("hypothesis", "H-003", {
    "analyses": ["AN-001"],
})
# → ok | AN-001.hypotheses_covered auto-updated to {H-003}

# --- Independence group ---

gateway.register("independence_group", {
    "id":               "IG-001",
    "label":            "Sobral 1919 eclipse expedition — astrographic telescope",
    "hypothesis_lineage":    ["H-001", "H-002", "H-003"],
    "assumption_lineage": ["A-001", "A-002"],
    "measurement_regime": "measured",
    "notes":            "Four-inch astrographic refractor. 7 comparison stars. "
                        "Plates re-measured in Cambridge by Crommelin and Davidson.",
})
# → ok | only 1 group — no pairwise separation required.

# --- Prediction ---

gateway.register("prediction", {
    "id":               "P-001",
    "observable":       "Mean angular displacement of Hyades stars near solar limb "
                        "relative to comparison positions taken 6 months prior",
    "tier":             "fully_specified",
    "status":           "pending",
    "evidence_kind":    "novel_prediction",     # predicted in 1915; measured in 1919
    "measurement_regime": "measured",
    "predicted":        1.75,
    "specification":    "Mean deflection at mean distance from solar centre corresponding "
                        "to 1.75 × (solar radius / angular separation) arcsec",
    "derivation":       "H-001 gives the curvature of spacetime near the Sun. "
                        "H-002 requires light to follow null geodesics in that curvature. "
                        "H-003 quantifies the resulting deflection at the solar limb. "
                        "Together they make a unique numerical prediction requiring no "
                        "free parameter adjustments.",
    "hypothesis_ids":        ["H-001", "H-002", "H-003"],
    "tests_assumptions": ["A-001"],    # confirmation tests whether the plates were accurate
    "conditional_on":   ["A-002"],     # takes reference star stability as given
    "independence_group": "IG-001",
    "analyses":         ["AN-001"],
    "free_params":      0,
    "refutation_criteria":        "Mean deflection < 1.0 or > 2.5 arcsec at the 95% confidence "
                        "level would falsify the GR prediction.",
    "source":           "Einstein 1916 prediction; Dyson, Eddington, Davidson 1920 result",
})
# → ok
# Graph auto-updates: IG-001.member_predictions = {P-001}
#                  A-001.tested_by = {P-001}
```

**Full entity relationship graph (before transition):**

```mermaid
%%{init: {"theme": "base", "themeVariables": {"fontSize": "18px", "primaryTextColor": "#111111", "secondaryTextColor": "#111111", "tertiaryTextColor": "#111111", "textColor": "#111111", "lineColor": "#616161"}}}%%
graph TD
classDef bigText font-size:18px,color:#111111;
    PAR001["PAR-001\n1.75 arcsec\n[Parameter]"]
    A001["A-001\nPlate accuracy sufficient\n[Assumption · Empirical]"]
    A002["A-002\nRef. stars not displaced\n[Assumption · Methodological]"]
    T001["OBJ-001\nGeneral Relativity\n[Objective · Explanatory]"]
    C001["H-001\nGravity = spacetime curvature\n[Hypothesis · Foundational]"]
    C002["H-002\nLight follows null geodesics\n[Hypothesis · Foundational]"]
    C003["H-003\n1.75 arcsec solar limb deflection\n[Hypothesis · Derived · Quantitative]"]
    AN001["AN-001\neddington_sobral_1919.py\n[Analysis]"]
    IG001["IG-001\nSobral 1919 expedition\n[IndependenceGroup]"]
    P001["P-001\npredict 1.75 arcsec deflection\n[Prediction · FULLY_SPECIFIED]"]

    T001 -->|"motivates_hypotheses"| C001
    T001 -->|"motivates_hypotheses"| C002
    T001 -->|"motivates_hypotheses"| C003
    C001 -->|"depends_on"| C003
    C002 -->|"depends_on"| C003
    A001 -->|"used_in_hypotheses"| C003
    A002 -->|"used_in_hypotheses"| C003
    PAR001 -->|"used_in_analyses"| AN001
    AN001 -->|"hypotheses_covered"| C003
    C001 & C002 & C003 -->|"hypothesis_ids"| P001
    P001 -->|"tests_assumptions"| A001
    P001 -.->|"conditional_on"| A002
    P001 -->|"independence_group"| IG001
    IG001 -.->|"member_predictions"| P001

    style PAR001 fill:#FF0000
    style A001 fill:#FFB74D,stroke:#E65100,stroke-width:2px
    style A002 fill:#FFB74D
    style T001 fill:#9FA8DA,stroke:#5C6BC0
    style C001 fill:#66BB6A
    style C002 fill:#66BB6A
    style C003 fill:#A5D6A7,stroke:#388E3C,stroke-width:2px
    style AN001 fill:#64B5F6
    style IG001 fill:#B0BEC5
    style P001 fill:#CE93D8,stroke:#8E24AA
```

**Color Legend**

| Swatch | Represents |
|---|---|
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#FF0000;border:1px solid #FFA500;"></span> | Parameter |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#FFB74D;border:1px solid #E65100;"></span> | Assumption |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#9FA8DA;border:1px solid #5C6BC0;"></span> | Objective |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#64B5F6;border:1px solid #1565C0;"></span> | Analysis |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#66BB6A;border:1px solid #2E7D32;"></span> | Foundational hypothesis |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#A5D6A7;border:1px solid #388E3C;"></span> | Derived hypothesis |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#CE93D8;border:1px solid #8E24AA;"></span> | Prediction |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#B0BEC5;border:1px solid #546E7A;"></span> | Independence group |

**Transition to CONFIRMED after the Sobral plates are measured.**

```python
# Record what was measured, together with the result of the analysis.
gateway.record_run("AN-001", 1.98, {
    "id":          "O-001",
    "description": "Mean deflection at the solar limb from 7 stars, Sobral astrographic plates",
    "uncertainty": 0.16,
    "predictions": ["P-001"],
    "source":      "Dyson, Eddington, Davidson 1920 MNRAS",
}, result_date="1919-11-06")
# → ok

gateway.set("prediction", "P-001", {
    "status":   "confirmed",
    "observed": 1.98,     # within the error bars of 1.75
    "observed_uncertainty": 0.16,
    "adjudication_rationale": {
        "text":          "1.98 ± 0.16 agrees with 1.75 and excludes the Newtonian 0.875.",
        "evidence_refs": ["O-001"],
    },
})
# → ok | P-001 → CONFIRMED

# Register the discovery.
gateway.register("discovery", {
    "id":       "D-001",
    "title":    "First experimental confirmation of GR light bending",
    "date":     "1919-11-06",       # date of Royal Society announcement
    "summary":  "Sobral eclipse expedition measured a mean stellar deflection consistent "
                "with the GR prediction of 1.75 arcsec and inconsistent with the "
                "Newtonian prediction of 0.875 arcsec.",
    "impact":   "First direct observational test of general relativity beyond the "
                "solar system; established GR as the correct theory of gravity at "
                "macroscopic scales.",
    "status":   "integrated",
    "related_hypotheses":      ["H-001", "H-002", "H-003"],
    "related_predictions": ["P-001"],
    "source":   "Dyson, Eddington, Davidson 1920 MNRAS",
})
# → ok
```

**What the queries reveal:**

```python
gateway.query("hypothesis_lineage", hypothesis="H-003")
# data["result"] = ["H-001", "H-002"]
# H-003 rests on two foundational hypotheses. Both must hold.

gateway.query("assumption_lineage", hypothesis="H-003")
# data["result"] = ["A-001", "A-002"]
# H-003 takes both assumptions as given.

gateway.query("prediction_implicit_assumptions", prediction="P-001")
# data["result"] = ["A-001", "A-002"]
# P-001 explicitly lists A-001 in tests_assumptions and A-002 in conditional_on.
# Both are surfaced here as the full implicit assumption set.

gateway.query("refutation_impact", prediction="P-001")
# data["result"] = {
#   "hypothesis_ids":        ["H-001", "H-002", "H-003"],
#   "hypothesis_ancestors":  [],         # only ancestors that hypothesis_ids does not already list
#   "implicit_assumptions":  ["A-001", "A-002"],
#   "dependent_hypotheses":  [],
#   "dependent_predictions": [],
# }
# If P-001 were refuted, ALL THREE hypotheses and BOTH assumptions would be called into question.
```

**Conclusion chain — how the epistemic path leads to confirmation:**

```mermaid
%%{init: {"theme": "base", "themeVariables": {"fontSize": "18px", "primaryTextColor": "#111111", "secondaryTextColor": "#111111", "tertiaryTextColor": "#111111", "textColor": "#111111", "lineColor": "#616161"}}}%%
graph TD
classDef bigText font-size:18px,color:#111111;
    GR["OBJ-001: General Relativity\nEinstein 1915\ngravity = spacetime curvature"]:::bigText
    C1["H-001\ngravity curves spacetime\n[Foundational]"]
    C2["H-002\nlight follows null geodesics\n[Foundational]"]
    C3["H-003\n1.75 arcsec deflection at solar limb\n[Derived — mathematically computed\nfrom H-001 + H-002]"]
    P001["P-001  FULLY_SPECIFIED  free_params=0\npredict 1.75 arcsec deflection\nNOVEL_PREDICTION: made 1915, measured 1919"]:::bigText
    A001["A-001\nplate accuracy ±0.3 arcsec\n[Empirical — tested by P-001]"]
    A002["A-002\nref. stars stable\n[Methodological — P-001 conditional on this]"]
    OBS["Sobral, 29 May 1919\nobserved = 1.98 arcsec\n(within error bars of 1.75 arcsec)"]:::bigText
    OUT["✅ CONFIRMED\nGR prediction validated\nNewtonian prediction (0.875 arcsec) excluded\nD-001 Discovery registered"]:::bigText

    GR --> C1 & C2
    C1 & C2 -->|"derive"| C3
    C3 -->|"quantified by PAR-001"| P001
    A001 -->|"tested by P-001"| P001
    A002 -.->|"P-001 conditional on"| P001
    P001 -->|"compared against"| OBS
    OBS --> OUT

    style GR fill:#9FA8DA
    style C1 fill:#66BB6A
    style C2 fill:#66BB6A
    style C3 fill:#A5D6A7,stroke:#388E3C,stroke-width:2px
    style A001 fill:#FFB74D,stroke:#2E7D32,stroke-width:2px
    style A002 fill:#FFB74D
    style P001 fill:#CE93D8,stroke:#8E24AA,stroke-width:2px
    style OBS fill:#FFCDD2,stroke:#C62828
    style OUT fill:#A5D6A7,stroke:#2E7D32,stroke-width:2px
```

**Color Legend**

| Swatch | Represents |
|---|---|
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#9FA8DA;border:1px solid #5C6BC0;"></span> | Objective |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#66BB6A;border:1px solid #2E7D32;"></span> | Foundational hypothesis |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#A5D6A7;border:1px solid #388E3C;"></span> | Derived hypothesis |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#FFB74D;border:1px solid #E65100;"></span> | Assumption |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#CE93D8;border:1px solid #8E24AA;"></span> | Prediction |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#FFCDD2;border:1px solid #C62828;"></span> | Observation |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#A5D6A7;border:2px solid #2E7D32;"></span> | Confirmed outcome |

**Note on the second expedition (Principe):** Eddington's Principe expedition also measured the deflection but with lower precision. It forms a natural second independence group `IG-002`. Using the registration order from Section 2.3: register IG-001 and IG-002 (both empty), then register a `PairwiseSeparation` documenting why the two sites are independent (different telescopes, different locations, different observers), then register the Principe prediction in `IG-002`. The full two-site chain models cleanly.

---

### 3.2 — Michelson-Morley 1887: A Null Result That Broke an Assumption

**Context:** In 1887, Michelson and Morley used an interferometer to test whether the luminiferous ether — the hypothetical medium through which light was thought to propagate — was detectable through Earth's orbital motion. The experiment found no fringe shift. This null result falsified the prediction that ether wind would be detectable, placed the ether assumption under severe pressure, and ultimately contributed to the development of special relativity.

This example shows: a prediction that `tests_assumptions`, a `REFUTED` transition, the full `refutation_impact` and `assumption_support_status` traversals, and a `DeadEnd` registration documenting what was abandoned.

```python
# --- Parameters ---

gateway.register("parameter", {
    "id":     "PAR-001",
    "name":   "expected_fringe_shift",
    "value":  0.4,
    "unit":   "fringes",
    "source": "Michelson 1881 theoretical calculation",
    "notes":  "Expected shift at Earth orbital velocity ~30 km/s, arm length 11m, "
              "wavelength 590nm. Full calculation: 2vL/λc² ≈ 0.4 fringes.",
})
# → ok

# --- Assumptions ---

gateway.register("assumption", {
    "id":                      "A-001",
    "statement":               "Luminiferous ether exists as an absolute rest frame "
                               "through which electromagnetic radiation propagates.",
    "type":                    "empirical",                  # EMPIRICAL — the assumption under test
    "scope":                   "Electrodynamics, 1887",
    "falsifiable_consequence": "If ether exists, Earth's orbital velocity (~30 km/s) "
                               "would produce a detectable fringe shift of approximately "
                               "0.4 fringes in an 11-metre arm interferometer.",
    "source":                  "Maxwell 1878; Michelson 1881",
})
# → ok

gateway.register("assumption", {
    "id":       "A-002",
    "statement": "The interferometer apparatus does not drag ether locally (no ether drag).",
    "type":     "empirical",
    "scope":    "Michelson-Morley apparatus, 1887",
    "falsifiable_consequence": "Fresnel drag coefficient measurements with moving media "
                               "would reveal partial ether drag if present.",
    "source":   "Stokes 1845 ether drag theory (no drag variant)",
})
# → ok

# --- Hypotheses ---

gateway.register("hypothesis", {
    "id":            "H-001",
    "statement":     "Light requires a medium (ether) to propagate, and its speed is "
                     "measured relative to that medium.",
    "type":          "foundational",
    "scope":         "Classical wave mechanics of light",
    "refutation_criteria": "Detection of a constant speed of light in all inertial frames "
                      "would falsify the ether medium requirement.",
    "category":      "qualitative",
    "assumptions":   ["A-001"],
})
# → ok | A-001.used_in_hypotheses → {H-001}

gateway.register("hypothesis", {
    "id":            "H-002",
    "statement":     "Earth's orbital motion at ~30 km/s relative to the ether "
                     "produces a measurable ether wind detectable by interferometry.",
    "type":          "derived",
    "scope":         "Earth-based interferometry, 1887",
    "refutation_criteria": "An interferometer with sufficient sensitivity showing no fringe "
                      "shift through a full rotation would falsify ether wind detectability.",
    "category":      "quantitative",
    "depends_on":    ["H-001"],
    "assumptions":   ["A-001", "A-002"],
    "parameter_constraints": {"PAR-001": "~= 0.4"},
})
# → ok | A-001.used_in_hypotheses → {H-001, H-002}, A-002.used_in_hypotheses → {H-002}

# --- Analysis ---

gateway.register("parameter", {
    "id":     "PAR-002",
    "name":   "interferometer_sensitivity",
    "value":  0.01,
    "unit":   "fringes",
    "notes":  "Minimum detectable fringe shift. Expected signal (0.4) is 40× the "
              "noise floor — sensitivity is not the limiting factor.",
})
# → ok

gateway.register("analysis", {
    "id":              "AN-001",
    "path":            "analyses/mm_interferometer_1887.py",
    "command":         "python mm_interferometer_1887.py --observations 36 --rotations full",
    "uses_parameters": ["PAR-001", "PAR-002"],
    "notes":           "36 observations over July 8-12 1887. "
                       "Interferometer on stone slab floating in mercury to allow full rotation. "
                       "Mean fringe shift measured: 0.01 fringes.",
})
# → ok

gateway.set("hypothesis", "H-002", {"analyses": ["AN-001"]})
# → ok | AN-001.hypotheses_covered → {H-002}

# --- Independence group and prediction ---

gateway.register("independence_group", {
    "id":               "IG-001",
    "label":            "Michelson-Morley interferometer, Case Western Reserve, July 1887",
    "hypothesis_lineage":    ["H-001", "H-002"],
    "assumption_lineage": ["A-001", "A-002"],
    "measurement_regime": "measured",
})
# → ok

gateway.register("prediction", {
    "id":               "P-001",
    "observable":       "Fringe shift in Michelson interferometer during full rotation "
                        "of the apparatus",
    "tier":             "fully_specified",
    "status":           "pending",
    "evidence_kind":    "novel_prediction",
    "measurement_regime": "measured",
    "predicted":        0.4,
    "specification":    "Fringe shift amplitude ≈ 0.4 fringes across a full rotation, "
                        "peaking when one arm is aligned with Earth's orbital velocity vector",
    "derivation":       "H-001 requires light speed to depend on ether frame velocity. "
                        "H-002 quantifies the ether wind at Earth's orbital velocity. "
                        "Together they predict a specific and measurable fringe pattern.",
    "hypothesis_ids":        ["H-001", "H-002"],
    "tests_assumptions": ["A-001", "A-002"],   # this prediction directly tests both
    "independence_group": "IG-001",
    "analyses":         ["AN-001"],
    "free_params":      0,
    "refutation_criteria":        "Fringe shift < 0.02 fringes through a full rotation would be "
                        "inconsistent with ether wind at any Earth orbital phase.",
    "source":           "Michelson and Morley 1887 Am. J. Sci.",
})
# → ok
# A-001.tested_by → {P-001}, A-002.tested_by → {P-001}
```

**Full entity graph (before the measurement):**

```mermaid
%%{init: {"theme": "base", "themeVariables": {"fontSize": "18px", "primaryTextColor": "#111111", "secondaryTextColor": "#111111", "tertiaryTextColor": "#111111", "textColor": "#111111", "lineColor": "#616161"}}}%%
graph TD
classDef bigText font-size:18px,color:#111111;
    PAR001["PAR-001\nexpected_fringe_shift = 0.4\n[Parameter]"]
    PAR002["PAR-002\nsensitivity = 0.01 fringes\n[Parameter]"]
    A001["A-001\nEther exists as absolute rest frame\n[Assumption · Empirical  ← central hypothesis]"]
    A002["A-002\nNo local ether drag on apparatus\n[Assumption · Empirical]"]
    C001["H-001\nLight speed is relative to ether\n[Hypothesis · Foundational]"]
    C002["H-002\nEarth's motion → detectable ether wind\n[Hypothesis · Derived · Quantitative]"]
    AN001["AN-001\nmm_interferometer_1887.py\n[Analysis · 36 observations]"]
    IG001["IG-001\nMichelson-Morley apparatus  July 1887\n[IndependenceGroup]"]
    P001["P-001\npredict 0.4 fringe shift\n[Prediction · FULLY_SPECIFIED · NOVEL]"]

    PAR001 -->|"used_in_analyses"| AN001
    PAR002 -->|"used_in_analyses"| AN001
    A001 -->|"used_in_hypotheses"| C001
    A001 -->|"used_in_hypotheses"| C002
    A002 -->|"used_in_hypotheses"| C002
    C001 -->|"depends_on"| C002
    AN001 -->|"hypotheses_covered"| C002
    C001 & C002 -->|"hypothesis_ids"| P001
    P001 -->|"tests_assumptions"| A001
    P001 -->|"tests_assumptions"| A002
    P001 -->|"independence_group"| IG001

    style PAR001 fill:#FF0000
    style PAR002 fill:#FF0000
    style A001 fill:#FFB74D,stroke:#D84315,stroke-width:2px
    style A002 fill:#FFB74D
    style C001 fill:#66BB6A
    style C002 fill:#66BB6A
    style AN001 fill:#64B5F6
    style IG001 fill:#B0BEC5
    style P001 fill:#CE93D8,stroke:#8E24AA
```

**Color Legend**

| Swatch | Represents |
|---|---|
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#FF0000;border:1px solid #FFA500;"></span> | Parameter |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#FFB74D;border:2px solid #D84315;"></span> | Assumption: central hypothesis |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#FFB74D;border:1px solid #E65100;"></span> | Assumption |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#64B5F6;border:1px solid #1565C0;"></span> | Analysis |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#66BB6A;border:1px solid #2E7D32;"></span> | Hypothesis |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#CE93D8;border:1px solid #8E24AA;"></span> | Prediction |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#B0BEC5;border:1px solid #546E7A;"></span> | Independence group |

**The measurement returns 0.01 fringes. The prediction is refuted.**

```python
gateway.record_run("AN-001", 0.01, {
    "id":          "O-001",
    "description": "Mean fringe shift over 36 observations through full rotations",
    "predictions": ["P-001"],
    "source":      "Michelson and Morley 1887 Am. J. Sci. 34:333",
}, result_date="1887-07-12")
# → ok

# The result is anomalous, but perhaps not conclusive alone: STRESSED first.
gateway.set("prediction", "P-001", {
    "status":   "stressed",
    "observed": 0.01,    # expected 0.4
    "adjudication_rationale": {
        "text":          "40 times smaller than predicted, but from a single apparatus.",
        "evidence_refs": ["O-001"],
    },
})
# → ok | P-001 → STRESSED

# After replication and analysis: REFUTED.
gateway.set("prediction", "P-001", {
    "status": "refuted",
    "adjudication_rationale": {
        "text":          "The null result was replicated. 0.01 is below the 0.02 criterion.",
        "evidence_refs": ["O-001"],
    },
})
# → ok | P-001 → REFUTED
# O-001 and AN-001 remain linked as the provenance of the refutation.
```

**Query the consequences.**

```python
gateway.query("refutation_impact", prediction="P-001")
# data["result"] = {
#   "hypothesis_ids":       ["H-001", "H-002"],
#   "hypothesis_ancestors": [],                    # only ancestors that hypothesis_ids does not already list
#   "implicit_assumptions": ["A-001", "A-002"],    # both assumptions are in the chain
#   "dependent_hypotheses": [],
#   "dependent_predictions": [],
# }
# The refutation of P-001 calls into question both hypotheses and both assumptions.

gateway.query("assumption_support_status", assumption="A-001")
# data["result"] = {
#   "direct_hypotheses":     ["H-001", "H-002"],   # both hypotheses reference A-001
#   "dependent_predictions": ["P-001"],            # P-001's chain includes A-001
#   "tested_by":             ["P-001"],            # P-001 was explicitly testing A-001
# }
# A-001 is now under direct pressure: the prediction that was testing it has been refuted.

gateway.query("assumption_support_status", assumption="A-002")
# data["result"] = {
#   "direct_hypotheses":     ["H-002"],
#   "dependent_predictions": ["P-001"],
#   "tested_by":             ["P-001"],
# }
```

**Refutation impact — what the queries surface:**

```mermaid
%%{init: {"theme": "base", "themeVariables": {"fontSize": "18px", "primaryTextColor": "#111111", "secondaryTextColor": "#111111", "tertiaryTextColor": "#111111", "textColor": "#111111", "lineColor": "#616161"}}}%%
graph TD
classDef bigText font-size:18px,color:#111111;
    P001["P-001 → ❌ REFUTED\nobserved = 0.01 fringes\nexpected = 0.4 fringes  (40× above noise floor)"]:::bigText

    subgraph ri["refutation_impact(P-001)"]:::bigText
        C001["H-001  ⚠️ called into question\nLight requires ether medium"]:::bigText
        C002["H-002  ⚠️ called into question\nDetectable ether wind  [ancestor: H-001]"]
        A001["A-001  ⚠️ DIRECT PRESSURE\ntested_by = {P-001 — REFUTED}\nEther as absolute rest frame"]:::bigText
        A002["A-002  ⚠️ DIRECT PRESSURE\ntested_by = {P-001 — REFUTED}\nNo local ether drag"]:::bigText
    end

    DE001["DE-001\nLuminiferous ether abandoned\n[DeadEnd · resolved]"]

    P001 -->|"hypothesis_ids"| C001
    P001 -->|"hypothesis_ids"| C002
    P001 -->|"tests_assumptions"| A001
    P001 -->|"tests_assumptions"| A002
    A001 -.->|"concept abandoned → "| DE001

    NOTE["The graph surfaces these connections.\nIt does NOT automatically retract H-001/H-002\nor mark A-001 false.\nResearcher judgment required."]:::bigText

    style P001 fill:#FFCDD2,stroke:#C62828,stroke-width:2px
    style C001 fill:#FFCC80,stroke:#EF6C00
    style C002 fill:#FFCC80,stroke:#EF6C00
    style A001 fill:#FF8A65,stroke:#D84315,stroke-width:2px
    style A002 fill:#FF8A65,stroke:#D84315
    style DE001 fill:#FFCDD2,stroke:#C62828
    style NOTE fill:#E0E0E0,stroke:#757575,stroke-dasharray:4
```

**Color Legend**

| Swatch | Represents |
|---|---|
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#FFCDD2;border:2px solid #C62828;"></span> | Refuted prediction |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#FFCC80;border:1px solid #EF6C00;"></span> | Hypothesis under question |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#FF8A65;border:2px solid #D84315;"></span> | Assumption under pressure |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#FFCDD2;border:1px solid #C62828;"></span> | Dead end |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#E0E0E0;border:1px dashed #757575;"></span> | Note |

**Conclusion chain — how null result leads to paradigm shift:**

```mermaid
%%{init: {"theme": "base", "themeVariables": {"fontSize": "18px", "primaryTextColor": "#111111", "secondaryTextColor": "#111111", "tertiaryTextColor": "#111111", "textColor": "#111111", "lineColor": "#616161"}}}%%
graph TD
classDef bigText font-size:18px,color:#111111;
    A001["A-001\nEther exists as absolute rest frame\n[Empirical assumption — the central hypothesis]"]
    A002["A-002\nNo local ether drag\n[Empirical — structural control]"]
    C001["H-001\nLight speed is relative to ether\n[Foundational hypothesis]"]
    C002["H-002\nEarth's orbital velocity → 0.4 fringe shift\n[Derived — PAR-001 = 0.4 fringes]"]
    P001["P-001  FULLY_SPECIFIED  free_params=0\npredict 0.4 fringe shift across full rotation"]:::bigText
    OBS["Measurement\nCase Western Reserve, July 8-12 1887\nobserved = 0.01 fringes\n(apparatus sensitivity = 0.01 — at the noise floor)"]:::bigText
    REFUTED["❌ REFUTED\nNull result: fringe shift is 40× below prediction\nP-001 → STRESSED → REFUTED"]:::bigText
    AFTERMATH["A-001 tested_by = {P-001 — REFUTED}\nA-002 tested_by = {P-001 — REFUTED}\nH-001, H-002 called into question\nDE-001 registered — ether hypothesis abandoned\n→ Einstein 1905: special relativity, no ether needed"]:::bigText

    A001 -->|"grounds"| C001
    A001 & A002 -->|"underpins"| C002
    C001 -->|"depends_on"| C002
    C002 -->|"grounds"| P001
    P001 -->|"compared against"| OBS
    OBS --> REFUTED
    REFUTED --> AFTERMATH

    style A001 fill:#FFB74D,stroke:#D84315,stroke-width:2px
    style A002 fill:#FFB74D
    style C001 fill:#66BB6A
    style C002 fill:#66BB6A
    style P001 fill:#CE93D8,stroke:#8E24AA
    style OBS fill:#FFCDD2,stroke:#C62828
    style REFUTED fill:#FFCDD2,stroke:#C62828,stroke-width:2px
    style AFTERMATH fill:#C5CAE9,stroke:#546E7A,stroke-width:2px
```

**Color Legend**

| Swatch | Represents |
|---|---|
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#FFB74D;border:1px solid #E65100;"></span> | Assumption |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#66BB6A;border:1px solid #2E7D32;"></span> | Hypothesis |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#CE93D8;border:1px solid #8E24AA;"></span> | Prediction |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#FFCDD2;border:1px solid #C62828;"></span> | Observation |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#FFCDD2;border:2px solid #C62828;"></span> | Refuted outcome |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#C5CAE9;border:1px solid #5C6BC0;"></span> | Aftermath / paradigm shift |

**The researcher records the ether hypothesis as a dead end.**

```python
gateway.register("dead_end", {
    "id":          "DE-001",
    "title":       "Luminiferous ether as absolute rest frame",
    "description": "The Michelson-Morley experiment showed no detectable fringe shift "
                   "at 40× the apparatus sensitivity floor. Subsequent repetitions "
                   "(Morley and Miller 1902-1905, Miller 1925) produced similarly null "
                   "results. Attempts to salvage the ether via partial drag (Stokes) or "
                   "Lorentz contraction could not reconcile the full set of observations. "
                   "The concept was abandoned following Einstein's 1905 special relativity "
                   "paper, which explained all results without requiring an ether.",
    "status":      "resolved",
    "related_predictions": ["P-001"],
    "related_hypotheses":      ["H-001", "H-002"],
    "references":  [
        "Michelson and Morley 1887 Am. J. Sci. 34:333",
        "Einstein 1905 Ann. Phys. 17:891",
    ],
})
# → ok
```

**What the graph now shows — a complete epistemic record:**

The graph records that:
- P-001 is REFUTED and was testing A-001 and A-002.
- A-001 is an empirical assumption with a known falsifiable consequence and has been tested — adversely.
- H-001 and H-002 have a refuted prediction in their derivation chain.
- DE-001 documents what was tried and why it was abandoned.

No inference has been drawn automatically. The graph does not mark A-001 as falsified or H-001 as retracted. That judgment belongs to the researcher, who records it with `gateway.transition("assumption", "A-001", "falsified")`. The graph surfaces the structural consequences and waits.

---

### 3.3 — Fraud Detection Model: Parameter Drift and Compound Assumptions

**Context:** A machine learning team builds a fraud detection classifier. Two months after deployment, the data science team changes two parameters: a precision threshold (for business reporting) and the train-test split ratio (for model governance). One change is benign; the other makes an already-confirmed prediction suspect.

This example shows: a CONDITIONAL prediction (depends on distributional assumptions), a parameter update that stales an analysis, and the distinction between a prediction that is still structurally "CONFIRMED" but whose analytical basis is now stale.

```python
# --- Parameters ---

gateway.register("parameter", {
    "id":    "PAR-001",
    "name":  "test_split_ratio",
    "value": 0.20,
    "unit":  None,
    "notes": "Fraction of historical data held out as test set. Temporal split: "
             "most recent 20% of transactions.",
})
# → ok

gateway.register("parameter", {
    "id":    "PAR-002",
    "name":  "minimum_precision_threshold",
    "value": 0.85,
    "unit":  None,
    "notes": "Minimum acceptable precision for fraud alerts. Business requirement: "
             "false positive rate must stay below 15% of all alerts.",
})
# → ok

# --- Assumptions ---

gateway.register("assumption", {
    "id":                      "A-001",
    "statement":               "The statistical distribution of fraudulent transaction "
                               "patterns in the training period is representative of "
                               "the distribution during deployment.",
    "type":                    "empirical",               # EMPIRICAL
    "scope":                   "FraudNet v1.0, training window Jan–Dec 2023",
    "falsifiable_consequence": "A significant drop in model precision or recall on "
                               "fresh deployment data — not explained by volume changes "
                               "— would indicate distributional shift.",
})
# → ok

gateway.register("assumption", {
    "id":       "A-002",
    "statement": "The temporal 80/20 train-test split provides a stable and unbiased "
                 "estimate of out-of-sample performance.",
    "type":     "methodological",                # METHODOLOGICAL
    "scope":    "FraudNet v1.0 evaluation",
    "notes":    "Temporal split was chosen over random split to respect the sequential "
                "nature of fraud patterns.",
})
# → ok

# --- Hypotheses ---

gateway.register("hypothesis", {
    "id":            "H-001",
    "statement":     "FraudNet v1.0 has learned genuine fraud-indicative patterns "
                     "from the labeled training data.",
    "type":          "foundational",
    "scope":         "FraudNet v1.0, training window Jan–Dec 2023",
    "refutation_criteria": "Precision and recall significantly above a random baseline on "
                      "the held-out test set would confirm learning; at or below baseline "
                      "would falsify.",
    "category":      "qualitative",
    "assumptions":   ["A-001"],
})
# → ok

gateway.register("hypothesis", {
    "id":            "H-002",
    "statement":     "The patterns learned by FraudNet v1.0 generalise to unseen "
                     "transactions at precision ≥ 0.85.",
    "type":          "derived",
    "scope":         "FraudNet v1.0, temporal test set from deployment window",
    "refutation_criteria": "Observed precision < 0.85 on the held-out test set would falsify.",
    "category":      "quantitative",
    "depends_on":    ["H-001"],
    "assumptions":   ["A-001", "A-002"],
    "parameter_constraints": {"PAR-002": ">= 0.85"},   # hypothesis threshold references PAR-002
})
# → ok

# --- Analysis ---

gateway.register("analysis", {
    "id":              "AN-001",
    "path":            "analyses/model_evaluation.py",
    "command":         "python model_evaluation.py --split 0.20 --threshold 0.85",
    "uses_parameters": ["PAR-001", "PAR-002"],
    "notes":           "Sklearn classification_report on temporal test split.",
})
# → ok | PAR-001.used_in_analyses → {AN-001}, PAR-002.used_in_analyses → {AN-001}

gateway.set("hypothesis", "H-002", {"analyses": ["AN-001"]})
# → ok | AN-001.hypotheses_covered → {H-002}

# --- Independence group and prediction ---

gateway.register("independence_group", {
    "id":    "IG-001",
    "label": "FraudNet v1.0 temporal test split evaluation",
    "hypothesis_lineage":    ["H-001", "H-002"],
    "assumption_lineage": ["A-001", "A-002"],
    "measurement_regime": "measured",
})
# → ok

gateway.register("prediction", {
    "id":               "P-001",
    "observable":       "FraudNet v1.0 precision on temporal hold-out test set",
    "tier":             "conditional",          # CONDITIONAL — depends on distributional assumption
    "status":           "pending",
    "evidence_kind":    "novel_prediction",
    "measurement_regime": "measured",
    "predicted":        0.88,
    "specification":    "Precision ≥ 0.85 on the temporal test split (most recent 20% of data)",
    "derivation":       "H-001 asserts that genuine patterns were learned. H-002 asserts "
                        "those patterns generalise at ≥ 0.85 precision. Both require A-001 "
                        "to hold — if distribution has shifted, generalization may not hold.",
    "hypothesis_ids":        ["H-001", "H-002"],
    "conditional_on":   ["A-001", "A-002"],     # prediction only valid if distribution is stable
    "tests_assumptions": [],                    # not explicitly designed to test distribution
    "independence_group": "IG-001",
    "analyses":         ["AN-001"],
    "free_params":      0,
    "refutation_criteria":        "Precision < 0.85 on the test set.",
})
# → ok
# A conditional prediction must say in conditional_on what it depends on. This one does.
```

**Full entity graph (after initial registration, before any parameter changes):**

```mermaid
%%{init: {"theme": "base", "themeVariables": {"fontSize": "18px", "primaryTextColor": "#111111", "secondaryTextColor": "#111111", "tertiaryTextColor": "#111111", "textColor": "#111111", "lineColor": "#616161"}}}%%
graph TD
classDef bigText font-size:18px,color:#111111;
    PAR001["PAR-001\ntest_split_ratio = 0.20\n[Parameter]"]
    PAR002["PAR-002\nmin_precision_threshold = 0.85\n[Parameter]"]
    A001["A-001\nDistribution stable: train ≈ deploy\n[Assumption · Empirical]\nfalsifiable_consequence: ✓  tested_by: ∅ ← gap"]
    A002["A-002\nTemporal split is unbiased\n[Assumption · Methodological]"]
    C001["H-001\nFraudNet learned genuine patterns\n[Hypothesis · Foundational]"]
    C002["H-002\nPatterns generalise at precision ≥ 0.85\n[Hypothesis · Derived · Quantitative]"]
    AN001["AN-001\nmodel_evaluation.py\n--split 0.20 --threshold 0.85\n[Analysis]"]
    IG001["IG-001\nFraudNet v1.0 temporal split eval\n[IndependenceGroup]"]
    P001["P-001\npredict precision ≥ 0.85\n[Prediction · CONDITIONAL]"]

    PAR001 -->|"used_in_analyses"| AN001
    PAR002 -->|"used_in_analyses"| AN001
    A001 -->|"used_in_hypotheses"| C001
    A001 & A002 -->|"used_in_hypotheses"| C002
    C001 -->|"depends_on"| C002
    AN001 -->|"hypotheses_covered"| C002
    C001 & C002 -->|"hypothesis_ids"| P001
    P001 -.->|"conditional_on"| A001
    P001 -.->|"conditional_on"| A002
    P001 -->|"independence_group"| IG001
    PAR002 -.->|"parameter_constraints ≥ 0.85"| C002

    style PAR001 fill:#FF0000
    style PAR002 fill:#FF0000
    style A001 fill:#FFB74D,stroke:#D84315,stroke-width:2px
    style A002 fill:#FFB74D
    style C001 fill:#66BB6A
    style C002 fill:#A5D6A7,stroke:#388E3C
    style AN001 fill:#64B5F6
    style IG001 fill:#B0BEC5
    style P001 fill:#CE93D8,stroke:#8E24AA
```

**Color Legend**

| Swatch | Represents |
|---|---|
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#FF0000;border:1px solid #FFA500;"></span> | Parameter |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#FFB74D;border:2px solid #D84315;"></span> | Assumption: unmonitored risk |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#FFB74D;border:1px solid #E65100;"></span> | Assumption |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#64B5F6;border:1px solid #1565C0;"></span> | Analysis |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#66BB6A;border:1px solid #2E7D32;"></span> | Foundational hypothesis |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#A5D6A7;border:1px solid #388E3C;"></span> | Derived hypothesis |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#CE93D8;border:1px solid #8E24AA;"></span> | Prediction |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#B0BEC5;border:1px solid #546E7A;"></span> | Independence group |

**Evaluation runs. Precision = 0.91. Prediction confirmed.**

```python
gateway.record_run("AN-001", {"precision": 0.91, "recall": 0.78, "f1": 0.84}, {
    "id":          "O-001",
    "description": "FraudNet v1.0 precision on the most recent 20% of transactions",
    "value":       0.91,
    "predictions": ["P-001"],
}, git_sha="c81d0be")
# → ok

gateway.set("prediction", "P-001", {
    "status":   "confirmed",
    "observed": 0.91,
    "adjudication_rationale": {
        "text":          "0.91 is above the required 0.85.",
        "evidence_refs": ["O-001"],
    },
})
# → ok | P-001 → CONFIRMED
```

**Two months later — regulatory governance change 1 updates the existing precision threshold parameter from 0.85 to 0.90.**

```python
# Update the existing PAR-002 record.
gateway.set("parameter", "PAR-002", {
    "value": 0.90,
    "notes": "Raised from 0.85 to 0.90 per Q4 governance review. "
             "Regulatory guidance requires false positive rate below 10%.",
})
# → ok | with a WARNING: the result of AN-001 is stale

gateway.query("parameter_impact", parameter="PAR-002")
# data["result"] = {
#   "stale_analyses":         ["AN-001"],
#   "constrained_hypotheses": ["H-002"],       # H-002 has parameter_constraints on PAR-002
#   "affected_hypotheses":    ["H-002"],
#   "affected_predictions":   ["P-001"],
# }
```

**This change is benign for the current result.** P-001.observed = 0.91 > 0.90, so the prediction still passes the new threshold. But H-002's `parameter_constraints` entry says `{"PAR-002": ">= 0.85"}` — this annotation is now stale. The researcher updates H-002's constraint to reflect the new threshold:

```python
gateway.set("hypothesis", "H-002", {
    "parameter_constraints": {"PAR-002": ">= 0.90"},   # updated
})
# → ok
```

**Regulatory governance change 2: test split ratio changed from 0.20 to 0.30.**

```python
gateway.set("parameter", "PAR-001", {
    "value": 0.30,
    "notes": "Increased from 0.20 to 0.30. Larger test window provides more stable "
             "precision estimates and includes Q3 seasonality in evaluation.",
})
# → ok

gateway.query("parameter_impact", parameter="PAR-001")
# data["result"] = {
#   "stale_analyses":         ["AN-001"],      # AN-001 was run with --split 0.20
#   "constrained_hypotheses": [],              # no hypotheses annotate PAR-001 constraints
#   "affected_hypotheses":    ["H-002"],       # H-002 is covered by the now-stale AN-001
#   "affected_predictions":   ["P-001"],       # P-001 depends on H-002
# }
```

**This change is NOT benign.** `AN-001` was run with `--split 0.20`. The split is now 0.30. The test set has changed. The observed precision of 0.91 was measured on the 20% holdout, not the 30% holdout. P-001 is CONFIRMED based on a result produced under different parameters.

**The graph does not automatically change P-001.status.** The CONFIRMED status remains. But validation reports the result as stale, naming both parameters, for as long as no new run has been recorded. The researcher must:

```python
# 1. Re-run AN-001 with the new split. Suppose it returns precision = 0.87: Q3 has
#    seasonal fraud patterns that were not in the training window, so A-001 is
#    showing signs of strain.
gateway.record_run("AN-001", {"precision": 0.87, "recall": 0.75, "f1": 0.81}, {
    "id":          "O-002",
    "description": "FraudNet v1.0 precision on the most recent 30% of transactions",
    "value":       0.87,
    "predictions": ["P-001"],
}, git_sha="c81d0be")
# → ok | the result is no longer stale

# 2. 0.87 ≥ 0.90? No. Precision has dropped below the new threshold.
#    The evidence is under tension, but not decisively refuted.
gateway.set("prediction", "P-001", {
    "status":   "stressed",
    "observed": 0.87,
    "adjudication_rationale": {
        "text":          "0.87 on the larger test window is below the raised threshold of 0.90.",
        "evidence_refs": ["O-002"],
    },
})
# → ok | P-001 → STRESSED
# Validation reports stressed predictions, as something to review and not as a block.
```

**Two-parameter cascade diagram — which change is benign and which is not:**

```mermaid
%%{init: {"theme": "base", "themeVariables": {"fontSize": "18px", "primaryTextColor": "#111111", "secondaryTextColor": "#111111", "tertiaryTextColor": "#111111", "textColor": "#111111", "lineColor": "#616161"}}}%%
graph LR
classDef bigText font-size:18px,color:#111111;
    subgraph par2["PAR-002: precision threshold  0.85 → 0.90"]:::bigText
        direction TB
        PAR2["PAR-002 updated"]:::bigText
        AN1a["AN-001  ⚠️ stale"]:::bigText
        C2a["H-002  ⚠️ constrained\nannotation says '≥ 0.85'\n→ update to '≥ 0.90'"]:::bigText
        P1a["P-001\nobserved = 0.91 > 0.90  ✓\n→ still CONFIRMED"]:::bigText
        OK["✅ BENIGN\nCurrent result still passes\nUpdate H-002 annotation only"]:::bigText
        PAR2 --> AN1a --> C2a --> P1a --> OK
    end

    subgraph par1["PAR-001: test split ratio  0.20 → 0.30"]:::bigText
        direction TB
        PAR1["PAR-001 updated"]:::bigText
        AN1b["AN-001  ⚠️ stale\n(was run with --split 0.20)"]:::bigText
        C2b["H-002  ⚠️ affected"]:::bigText
        P1b["P-001  ⚠️ affected\nobserved=0.91 was on 0.20 split\n→ rerun with 0.30 → 0.87"]:::bigText
        STRESS["⚠️ NOT BENIGN\n0.87 < new threshold 0.90\nP-001 → STRESSED\nvalidation reports it"]:::bigText
        PAR1 --> AN1b --> C2b --> P1b --> STRESS
    end

    style PAR1 fill:#F44336,stroke:#C62828
    style PAR2 fill:#FF0000,stroke:#FFA500
    style AN1a fill:#FFCDD2
    style AN1b fill:#FFCDD2
    style C2a fill:#FFCC80
    style C2b fill:#FFCC80
    style P1a fill:#CE93D8
    style P1b fill:#CE93D8
    style OK fill:#A5D6A7,stroke:#2E7D32
    style STRESS fill:#FFE082,stroke:#EF6C00,stroke-width:2px
```

**Color Legend**

| Swatch | Represents |
|---|---|
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#F44336;border:1px solid #C62828;"></span> | Changed parameter |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#FFCDD2;border:1px solid #E57373;"></span> | Stale analysis |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#FFCC80;border:1px solid #EF6C00;"></span> | Affected hypothesis |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#CE93D8;border:1px solid #8E24AA;"></span> | Affected prediction |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#A5D6A7;border:1px solid #2E7D32;"></span> | Benign: result still passes |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#FFE082;border:2px solid #F9A825;"></span> | Warning: result now fails threshold |

**What the health check now shows:**

```python
from episteme.views.health import summarize_findings

report = summarize_findings(gateway.validate())
print(report.overall)
for finding in report.findings:
    print(finding.severity.name, finding.source, finding.message)

gateway.query("assumption_support_status", assumption="A-001")
# data["result"] = {
#   "direct_hypotheses":     ["H-001", "H-002"],
#   "dependent_predictions": ["P-001"],
#   "tested_by":             [],        # nobody explicitly tests distribution stability
# }
# A-001 is an empirical assumption with a falsifiable consequence, but no prediction
# in tested_by: the team has identified the risk and has not set up a test for it.
```

**Full epistemic chain — from initial hypothesis to stressed conclusion:**

```mermaid
%%{init: {"theme": "base", "themeVariables": {"fontSize": "18px", "primaryTextColor": "#111111", "secondaryTextColor": "#111111", "tertiaryTextColor": "#111111", "textColor": "#111111", "lineColor": "#616161"}}}%%
graph TD
classDef bigText font-size:18px,color:#111111;
    A001["A-001\nDistribution stable: train ≈ deploy\n[Empirical · tested_by=∅  ← unmonitored risk]"]
    A002["A-002\nTemporal split is unbiased\n[Methodological]"]
    C001["H-001\nFraudNet learned genuine patterns"]:::bigText
    C002["H-002\nPatterns generalise at precision ≥ 0.85\n→ updated to ≥ 0.90 after PAR-002 change"]:::bigText
    P001_init["P-001  CONDITIONAL on A-001, A-002\npredict precision ≥ 0.85\nCONFIRMED  observed=0.91\n[based on split=0.20]"]
    PAR1["PAR-001\n0.20 → 0.30"]:::bigText
    RERUN["Re-run AN-001 with split=0.30\nnew observed = 0.87\n(Q3 seasonality not in training window)"]:::bigText
    P001_final["P-001 → STRESSED\n0.87 < threshold 0.90\nA-001 conditional basis showing strain"]:::bigText
    GAP["Structural gaps exposed:\n1. A-001 has falsifiable_consequence\n   but tested_by=∅\n   → validate_untested_assumptions: WARNING\n2. P-001 is CONDITIONAL on A-001\n   but A-001 is never formally tested\n   → the risk was always there, now visible"]:::bigText

    A001 & A002 -->|"underpin"| C001 & C002
    C001 & C002 -->|"ground"| P001_init
    P001_init -->|"PAR-001 change triggers rerun"| PAR1
    PAR1 --> RERUN
    RERUN -->|"result drops below threshold"| P001_final
    P001_final -.->|"exposes"| GAP

    style A001 fill:#FFB74D,stroke:#D84315,stroke-width:2px
    style A002 fill:#FFB74D
    style C001 fill:#66BB6A
    style C002 fill:#A5D6A7
    style P001_init fill:#CE93D8
    style PAR1 fill:#F44336,stroke:#C62828
    style RERUN fill:#FFCDD2,stroke:#C62828
    style P001_final fill:#FFE082,stroke:#EF6C00,stroke-width:2px
    style GAP fill:#FFF176,stroke:#F9A825,stroke-width:2px
```

**Color Legend**

| Swatch | Represents |
|---|---|
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#FFB74D;border:1px solid #E65100;"></span> | Assumption |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#66BB6A;border:1px solid #2E7D32;"></span> | Hypothesis |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#CE93D8;border:1px solid #8E24AA;"></span> | Prediction |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#F44336;border:2px solid #C62828;"></span> | Changed parameter |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#FFCDD2;border:1px solid #C62828;"></span> | Rerun / observation |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#FFE082;border:2px solid #F9A825;"></span> | Stressed outcome |
| <span style="display:inline-block;width:0.95em;height:0.95em;border-radius:3px;background:#FFF176;border:1px solid #F9A825;"></span> | Structural gap exposed |

**The graph has revealed two structural gaps that pre-existed the parameter changes:**
1. A-001 has a `falsifiable_consequence` but no prediction in `tested_by`. The team never formally instrumented the distribution monitoring.
2. P-001 is CONDITIONAL on A-001 but A-001 is not being actively tested. The conditional dependency is a known risk that was never formally tracked.

These are not bugs introduced by the examples. They are real design gaps that the epistemic graph makes visible.

---

## Summary: What These Examples Reveal

### Rules the gateway enforces that you cannot work around

| Situation | What happens |
|---|---|
| Reference to an ID that does not exist | `status="error"` |
| `depends_on` that creates a cycle | `status="error"` |
| Duplicate ID, unknown field, or a value that is not allowed | `status="error"` |
| Status change that the lifecycle does not allow | `status="error"` |
| `fully_specified` prediction with `free_params` other than 0 | `status="error"` |
| Same assumption in both `tests_assumptions` and `conditional_on` | `status="error"` |
| Writing a field that the graph maintains, such as `tested_by` | `status="error"` |
| New prediction that cites a retracted hypothesis | `status="BLOCKED"` |
| Two independence groups with predictions about the same hypothesis, and no pairwise separation | `status="BLOCKED"` |

### Things the gateway records without objection, and then keeps reporting

| Situation | What validation says |
|---|---|
| Hypothesis retracted while others still rest on it | CRITICAL for each prediction and hypothesis that does |
| Assumption falsified while hypotheses still use it | CRITICAL for each of them |
| Parameter changed after a result was recorded with it | WARNING: the result is stale |
| Evidence edited after a prediction was adjudicated on it | WARNING: the decision rested on something else |
| Prediction adjudicated by whoever recorded the evidence | WARNING: someone independent should look |
| Groups recorded as independent that rest on the same observation | WARNING for the separation |

### Things the gateway does NOT do automatically

| Situation | What you must do manually |
|---|---|
| Parameter value changes | Query `parameter_impact`, re-run affected analyses, record them with `record_run`, decide whether prediction statuses still hold |
| Prediction refuted | Query `refutation_impact` to see blast radius; decide whether to retract upstream hypotheses |
| Assumption under pressure from a refuted prediction | Explicitly review the assumption; the graph flags it, it does not change the assumption's status |
| Analysis re-run with new parameters | Record the new result; transition the prediction status if warranted |

