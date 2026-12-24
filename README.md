# Episteme

*Versioned, invariant-enforced tracking for the epistemic structure of research.*

[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/)
[![License: Apache 2.0](https://img.shields.io/badge/license-Apache%202.0-blue.svg)](https://github.com/cdowd010/episteme/blob/main/LICENSE)
[![Status: Early Development](https://img.shields.io/badge/status-early%20development-orange.svg)](https://github.com/cdowd010/episteme/blob/main/TRACKER.md)

> **Early development.** The Python API, persistence, command line, and MCP
> server work and are tested. Interfaces and the file format may still change.
> See [TRACKER.md](https://github.com/cdowd010/episteme/blob/main/TRACKER.md) for what is done and what is planned.

---

## What It Is

The scientific method has a structure: you make **hypotheses**, ground them in
**assumptions**, derive **predictions**, run **analyses** to test those
predictions, record **observations**, and evaluate what the evidence shows.
That structure exists in every research project, but it almost never gets
tracked. It lives in documents, email threads, and researcher memory, and it
breaks silently.

A refuted prediction does not update the hypotheses that depend on it. A
revised assumption does not propagate to its consequences. Predictions
accumulate that still cite retracted hypotheses. Assumptions go untested
because nobody can see they are load-bearing. Six months later, nobody can
trace why a conclusion was drawn or whether the underlying support was ever
intact. There is no standard tooling for this. Version control, lab notebooks,
and project management software all sidestep it.

Episteme fills that gap. It is a versioned, graph-structured registry of your
**epistemic chain**: every hypothesis, assumption, prediction, observation,
experiment, analysis, parameter, objective, discovery, and dead end. Hard invariants keep
the graph consistent as research evolves. Validators surface structural facts
about the graph (missing links, untested assumptions, stale analyses,
compromised observation bases, supersession inconsistencies) so you can act on
them.

Episteme is an **audit scaffold**, not a reasoning engine. It makes the
reasoning visible and keeps it honest. The researcher (or an AI agent)
decides what to do about what it finds.

---

## Vision

Episteme is a standalone tool. You use it directly, from Python, from a CLI,
or from a notebook, to track the epistemic structure of your research. That is
the primary product, and it works without any AI involvement.

But the architecture is designed from day one for a second mode of operation:
**AI-assisted and AI-autonomous research**.

### Agent Interaction Modes

| Mode | Who drives | What it does |
|------|-----------|-------------|
| **Manual** | Human researcher | Episteme is a library. Register entities, run validators, query the graph. No AI required. |
| **Assistant** | Human, AI helps | The AI acts as an epistemic bookkeeper: registers hypotheses, surfaces validator findings as a Socratic checklist, and raises what would create cycles or orphan evidence. |
| **Hybrid** | Human sets scope, AI executes | Human defines objectives and assumptions, AI runs N analysis cycles autonomously. Human returns to a fully versioned, queryable graph showing every reasoning step. |
| **Autonomous** | AI agent, human supervises | AI is given an `Objective` and runs the full research cycle. The invariant logic gate prevents it from advancing its state without valid epistemic reasoning. |
| **Inductive** | AI, data-driven | Mines existing observations for patterns and surfaces candidate hypotheses. For domains where data precedes theory. |
| **Adversarial** | AI critic | Red-teams the current graph by finding weak assumptions, thin test coverage, and disputed evidence bases. The validators are a built-in red-team toolkit. |
| **Archivist** | AI, retrospective | Constructs an epistemic graph from existing research (papers, logs, reports), formalizing reasoning chains that were never recorded. |
| **Peer Reviewer** | AI, read-only | Produces a structured audit report from a completed graph. Analogous to journal peer review. |

### Why the architecture supports this

**Structural constraint as a form of AI safety.** Most AI safety work operates
at the output layer: RLHF, output filtering, guardrails on responses.
Episteme operates at the *reasoning* layer. The gateway checks its
invariants on every write. An agent using Episteme as its world model cannot
silently hallucinate progress; it must register a hypothesis, derive a
prediction, obtain an observation, and feed it back through the Gateway.
The Gateway blocks circular reasoning, references to things that do not
exist, invalid transitions, and self-contradictory evidence claims. An agent
cannot reword a prediction once its evidence is in, drop an observation it does
not like, or confirm anything without citing evidence. This
constrains what gets recorded as the agent's *internal state*, not just what it
outputs.

**Queryable long-term memory.** A large research graph (200 hypotheses, 800
predictions, 2000 observations) does not fit in a context window. But the
agent does not need to load the whole graph. It queries the Gateway: *"What is
the blast radius of refuting Assumption A-01?"* and gets a precise,
invariant-enforced traversal, not a fuzzy similarity search. This is how
Episteme solves the context-window problem for long-running research.

**Multi-agent coordination.** The single-gateway mutation boundary, copy-on-write
semantics, and transaction log provide the coordination substrate for research
swarms: a primary researcher agent, a QC agent running validators against the
primary's graph (structural peer review), and domain-specialized agents
querying specific graph slices, all sharing one source of truth.

[AGENT_PATTERNS.md](https://github.com/cdowd010/episteme/blob/main/AGENT_PATTERNS.md) shows how to set these up.

---

## Quick Start

```bash
pip install "episteme-research[cli,mcp]"
```

The package is called `episteme-research`, and in Python you `import episteme`.
Do not run a plain `pip install episteme`: on PyPI that name belongs to a
different project, and the two cannot be used in the same environment.

The library itself has no dependencies. `cli` and `mcp` add what the command
line and the MCP server need; leave out what you do not use.

Set up a project in the folder of your research:

```bash
episteme init
```

It writes `episteme.toml` with the settings, and makes `project/`, where the
record is kept. Then record what you are working on:

```python
import episteme as ep

with ep.connect() as client:
    # Define what you're trying to explain
    client.register_objective(
        id="OBJ-001",
        title="Catalysis Framework",
        kind="explanatory",
        status="active",
    )

    # State what you're taking as given
    client.register_assumption(
        id="A-001",
        statement="Detector is calibrated",
        type="empirical",
        falsifiable_consequence="Calibration check fails",
    )

    # Make a claim
    client.register_hypothesis(
        id="H-001",
        statement="Catalyst X increases yield by 15%",
        type="foundational",
        refutation_criteria="Replicated null result",
        assumptions=["A-001"],
        objectives=["OBJ-001"],
    )

    # Derive a testable consequence
    client.register_prediction(
        id="P-001",
        observable="yield",
        predicted=0.15,
        hypothesis_ids=["H-001"],
        tier="fully_specified",
        evidence_kind="novel_prediction",
        measurement_regime="measured",
        refutation_criteria="Yield increase < 5%",
    )

    # Run the analysis with your own tools, then record what came out
    client.register_analysis(id="AN-001", path="analyses/yield.py")
    client.record_run(
        "AN-001",
        0.148,
        observation_id="OBS-001",
        description="Yield increase over 30 controlled runs",
        uncertainty=0.012,
        predictions=["P-001"],
    )

    # Decide what it means, and on what grounds
    client.set_prediction(
        "P-001",
        status="confirmed",
        observed=0.148,
        adjudication_rationale={
            "text": "Within one standard error of the predicted 0.15",
            "evidence_refs": ["OBS-001"],
        },
    )

    # Check for structural problems
    findings = client.validate()
    for f in findings:
        print(f"{f.severity.name}: [{f.source}] {f.message}")
```

The changes in a `with` block are saved together when it ends, and not at all
if it ends with an exception. Outside one, each change is saved as it is made,
so nothing is lost to a forgotten `save()`. Each call returns a result with the entity in `data`, and in `findings` what the change
newly gave rise to. A call that fails or is refused raises `EpistemeClientError`
and says why. With `ep.connect(raise_on_error=False)` it returns a result with
that `status` and `message` instead, which suits some notebooks.

Give `None` as the ID to have the next free one assigned:
`client.register_hypothesis(None, "Heat does it").data.id` is `"H-002"`. In a
script that you run more than once, name your entities as above. Then a second
run is told that they exist, rather than adding them again.

[EXAMPLES.md](https://github.com/cdowd010/episteme/blob/main/EXAMPLES.md) has complete worked examples.

### From the Command Line

```bash
episteme status              # what the graph holds, and where evidence is missing
episteme list hypotheses     # one kind of entity
episteme search catalyst     # everything that mentions a word
episteme show H-001          # one entity: its fields, links, evidence, and findings
episteme health              # the overall verdict
episteme validate            # every finding
episteme snapshot save phase-1
episteme snapshot load phase-1
episteme log H-001           # how a hypothesis came to say what it says
```

These commands take `--json` and `--workspace PATH`. `health` and `validate`
exit with 1 if anything is CRITICAL, so they can guard a commit or a pipeline.

**Findings that are all right as they are.** Not every warning calls for a
change. `validate` shows a code with each finding, and with that you can accept
it and say why:

```bash
episteme accept 3f9a1c07 --reason "One lab only: no second party to review it"
episteme list acceptances    # what was accepted, why, and by whom
episteme reopen AC-001       # it counts as open again
```

An accepted finding no longer counts, for as long as the check says the same
about the same entity. If, say, a number in it changes, it is open again.
CRITICAL findings cannot be accepted, and agents cannot accept any.

### History

Every saved change goes into a log next to the graph, with the old and the new
value of each field, the time, and who made it. `episteme log` shows it, and so
does `client.history()`:

```
2026-03-02 14:10 update hypothesis H-001 by ada
    statement: Catalyst X increases yield by 15% → Catalyst X increases yield by 10-20%
```

The entries are chained by hashes, and all of them together add up to the
graph. `episteme validate` checks both, so it notices an altered log as well as
a graph file that was edited by hand. `episteme reconcile` then accepts the
edit, with a reason, or undoes it.

Text that you change or remove can still be read in the log. Do not put
anything into the graph that must not stay there, such as names of patients.

**Branches.** Commit `project/data/` to git along with your code. When two
branches both changed the graph, git reports a conflict in these files, and one
command combines them:

```bash
git merge other-branch
episteme merge
git add project/data && git commit
```

It merges what the changes mean, not lines of text. It asks only about a field
that both branches gave a different value, keeps both of two entities that were
given the same ID, and logs the result.

### Documents

```bash
episteme render                   # Markdown pages, in project/views/
episteme export out/              # one CSV table per kind of entity
episteme export out/ --format json
episteme prose                    # update the blocks in your own documents
```

`render` writes a summary with the open findings, a page of hypotheses with
their evidence, and tables of everything else. Only pages that differ are
written, and unchanged research gives unchanged files, so they can be kept in
version control.

`prose` is for documents you write yourself, such as a paper draft or a lab
notebook. List them in `episteme.toml`:

```toml
[episteme]
prose = ["paper.md", "notes/*.md"]
```

Then mark where a table should go. Everything between the marks is replaced,
and nothing else is touched:

```markdown
<!-- episteme: predictions -->
<!-- /episteme -->

<!-- episteme: hypothesis H-001 -->
<!-- /episteme -->
```

A block can be `summary`, `hypothesis <ID>`, or a kind of entity in the plural,
such as `assumptions` or `dead_ends`. `episteme prose --check` changes nothing
and exits with 1 if a block is out of date.

### From an AI Agent

```bash
episteme-mcp --workspace path/to/project --agent-id researcher-1
```

This serves the gateway over MCP (stdio), under the same rules that people work
under. Add `--read-only` for an agent that reviews the work of others.

### Running Tests

```bash
git clone https://github.com/cdowd010/episteme
cd episteme
pip install -e ".[dev]"
pytest
pytest --cov     # with coverage
```

---

## Core Capabilities

- **Register** hypotheses, assumptions, predictions, observations, experiments,
  analyses, parameters, objectives, discoveries, independence groups, pairwise
  separations, and dead ends in a typed, versioned graph
- **Find** entities by the words in them, and see one with everything it is
  linked to
- **Enforce** referential integrity, DAG acyclicity, bidirectional backlinks,
  tier constraints, and field-level consistency at write time
- **Validate** the full epistemic graph on demand against semantic
  invariant validators covering retracted citations, circular reasoning,
  tier consistency, evidence independence, coverage gaps, staleness,
  supersession integrity, and more
- **Check the verdicts**: confirmed although the numbers disagree, reworded or
  made after the evidence was in, observations left out or taken away, and
  refutations after which nothing was given up
- **Count evidence fairly**: a hypothesis's own evidence apart from that of
  hypotheses derived from it, passed tests apart from models that were fitted to
  the data, and several confirmations apart from several independent ones
- **Classify predictions** on three orthogonal axes: tier (`FULLY_SPECIFIED`,
  `CONDITIONAL`, `FIT_CHECK`), evidence kind, and measurement regime
- **Detect staleness** when a parameter no longer has the value a result was
  computed with, and name the predictions that affects
- **Trace blast radius** with typed queries: `refutation_impact`,
  `assumption_support_status`, `parameter_impact`
- **Lifecycle management** with guarded status transitions for eight entity
  types, each with an explicit transition table and terminal states
- **Supersession chains** across predictions, hypotheses, and objectives with
  automatic predecessor transition and cycle detection
- **Record bad news without friction.** Retracting a hypothesis or falsifying an
  assumption always goes through, and is followed by a CRITICAL finding for
  everything that still rests on it
- **Accept a finding** that is all right as it is, with a reason that stays on
  record, so that the list of open findings stays worth reading
- **Verifiable adjudication**: a decision keeps a hash of the evidence it was
  based on and the name of who made it, so later edits and self-attestation show
- **Shared use**: changes from several sessions are combined when they touch
  different things, and refused when they conflict
- **Tamper-evident history**: who changed what and when, with old and new values,
  in a hash-chained log. Edits that went around Episteme are noticed
- **Branches**: combine two versions of a graph after a git merge
- **Snapshots**: keep a named copy of the graph and go back to it
- **Documents**: generated Markdown pages, tables inside your own documents that
  stay in step with the graph, and exports to CSV and JSON

Episteme never executes analyses. Researchers run their own tools (Python, R,
SageMath, Jupyter) and record outcomes. Episteme records provenance, enforces
structure, and tracks what changed.

---

## The Epistemic Graph

The `EpistemicGraph` is the aggregate root. All mutations return a new
immutable graph instance (copy-on-write). The old instance is never modified,
so a change that fails a check leaves nothing behind.

### Entities (13 types)

| Entity | Role |
|--------|------|
| **Hypothesis** | Falsifiable assertion. Forms a DAG via `depends_on`. `FOUNDATIONAL` or `DERIVED`, `QUANTITATIVE` or `QUALITATIVE`. |
| **Assumption** | Premise taken as given. `EMPIRICAL` or `METHODOLOGICAL`. Criticality from `LOW` to `LOAD_BEARING`. |
| **Prediction** | Testable consequence of hypotheses. Three orthogonal axes: confidence tier, evidence kind, measurement regime. |
| **Observation** | Raw empirical data. Tracks statistical and systematic uncertainty separately. |
| **Experiment** | A planned or completed experiment, linking the design to the observations it produced. |
| **Analysis** | Provenance pointer to researcher-run code. Keeps the latest result with its code version and the parameter values it was computed with. |
| **Parameter** | Physical or mathematical constant. Changes propagate to dependent analyses. |
| **Objective** | Research motivation. `EXPLANATORY`, `GOAL`, or `EXPLORATORY`. Hub entity linking hypotheses, predictions, and discoveries. |
| **Discovery** | Significant finding. Soft links to hypotheses and predictions. |
| **Dead End** | Failed approach that constrains the hypothesis space. |
| **Independence Group** | Predictions sharing a common derivation chain. |
| **Pairwise Separation** | Documents why two independence groups provide genuinely separate evidence. |
| **Acceptance** | Records that a finding was accepted as it is, by whom, and why. |

Every entity type with a status field has an explicit transition table with
terminal states enforced at mutation time. The graph automatically maintains
bidirectional backlinks (e.g., registering a prediction with
`tests_assumptions=["A-001"]` adds it to that assumption's `tested_by`).

---

## Architecture

Episteme is built around a pure **epistemic kernel** with zero external
dependencies. Dependencies form a directed acyclic graph with the kernel at
the center:

```
+---------------------------------------------------------+
|  Interface Layer                                        |
|  cli, humans & scripts    mcp, AI agents                |
+-------------+------------------+------------------------+
              |                  |
+-------------v-----------+  +--v--------------------------+
|  Client                 |  |  View Services              |
|  EpistemeClient,        |  |  health . status . metrics  |
|  Workspace, persistence,|  |  evidence . markdown        |
|  typed helpers          |  |  (read-only, kernel only)   |
+-------------+-----------+  +--+--------------------------+
              |                  |
+-------------v-----------+     |
|  Control Plane          |     |
|  gateway . validate .   |     |
|  check . merge .        |     |
|  export . prose . render|     |
+-------------+-----------+     |
              |                 |
+-------------v-----------------v---------+
|  Epistemic Kernel -- pure Python, no I/O                |
|  types . model . graph . invariants . errors . ports    |
+---------------------------------------------------------+
```

All mutations route through a single **Gateway**. The kernel depends on
nothing outside the standard library. Views depend only on kernel protocols with
zero control-plane imports. Protocol-based ports (`EpistemicGraphPort`,
`GraphRepository`, `GraphValidator`) provide dependency inversion so any layer
can be swapped without touching the domain logic.

---

## Supported Workflows

Episteme supports any STEM research or engineering methodology:

- **Hypothetico-deductive** (classical): Hypothesis → Prediction → Observation → Adjudicate
- **Inductive / exploratory**: Observation → Objective(EXPLORATORY) → Hypothesis
- **Engineering / goal-directed**: Objective(GOAL) with success criteria → Hypothesis → Prediction → iterate via `supersedes`
- **Iterative refinement**: Supersession chains on predictions, hypotheses, and objectives
- **Paradigm shifts**: Objective(EXPLANATORY) → SUPERSEDED, validators flag orphaned motivations
- **Negative results**: DeadEnd entity captures what was tried and why it failed
- **Multi-investigator**: Independence groups and pairwise separations track evidence independence

---

## Development Status

| Scope | Status |
|-------|--------|
| Epistemic kernel: entity model, aggregate root, validators, typed queries | **Complete** |
| Gateway, persistence, transaction log, snapshots | **Complete** |
| Python API: `connect()` and typed helpers for every entity | **Complete** |
| Views: health, status, metrics, evidence per hypothesis | **Complete** |
| Interfaces: command line and MCP server | **Complete** |
| AI agency foundations: structured adjudication, provenance, atomic tooling, concurrent writes | **Complete** |
| Documents: Markdown pages, managed blocks, CSV and JSON export | **Complete** |

Details are in [TRACKER.md](https://github.com/cdowd010/episteme/blob/main/TRACKER.md).

---

## License

Apache License 2.0. See [LICENSE](https://github.com/cdowd010/episteme/blob/main/LICENSE).
