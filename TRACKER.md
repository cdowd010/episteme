# Episteme -- Tracker

Status: `[ ]` pending · `[~]` in progress · `[x]` done

**Target:** a researcher can `episteme.connect()` from a Python script or
notebook, register and update all entity types, record analysis results, run
queries, validate the graph, and get a health report -- all without touching
raw dicts or JSON files. AI agents are first-class users through the same
Gateway and invariant system.

The target is met, and so are the milestones that followed it: interfaces,
agency, documents, in 0.2 claims that can be checked, reviews and a brief, and
in 0.3 a record of hundreds of thousands of entries in a database, with
thousands of agents writing to it at once, in 0.4 verdicts and objections
that hold up among them, and in 0.5 what long projects by several agents
showed to be missing. What is left after that is under [Deferred](#deferred).

---

## Architecture Rules

These are execution constraints. Work that violates them should be rejected.

- All writes flow through `controlplane/gateway.py`. No second mutation path.
- The client changes calling conventions only. No business logic, no invariant bypass.
- `EpistemicGraph` is the kernel mutation surface. The Gateway orchestrates around it.
- `controlplane/` depends on abstractions from `epistemic/ports.py`. Concrete wiring stays in `factory.py`.
- What only reads the graph asks for a `GraphReader`: the checks, the views, the exporters. Only the Gateway and its steps, and the storage they save to, know `EpistemicGraphPort`, which can change it.
- Views depend only on kernel protocols (`GraphReader`, `GraphValidator`). No imports from controlplane or client.
- `EpistemicGraph` treats every kind of record alike, from the tables in `links.py` and `types.py`. What one kind has of its own is in `epistemic/_rules.py`.
- Payload validation stays behind the `PayloadValidator` port. No inline validation in the Gateway.
- Fail fast: schema errors, broken references, and invariant failures surface before persistence.
- Interfaces parse, call and format. Logic that two of them need goes into a lower layer.
- YAGNI: nothing under Deferred until the need is proven.

---

## Milestone 1: Epistemic Kernel -- COMPLETE

> 14 entity types, 46 validators, 9 transition tables.

- [x] `types.py` -- 14 typed IDs, 20 enums, 9 transition tables, Finding, 3 typed query dataclasses (RefutationImpact, AssumptionSupportStatus, ParameterImpact)
- [x] `model.py` -- 14 entity dataclasses: Hypothesis, Assumption, Prediction, Observation, Experiment, Analysis, Parameter, Objective, Discovery, DeadEnd, IndependenceGroup, PairwiseSeparation, Review, Acceptance
- [x] `graph.py` -- EpistemicGraph aggregate root, copy-on-write, queries, and the same `register`, `update`, `transition` and `remove` for every kind of record, bidirectional backlink maintenance included
- [x] `_rules.py` -- what holds for one kind of record only, when it is registered or changed
- [x] `invariants.py`, `_invariants_adjudication.py` -- 46 pure validator functions + validate_all
- [x] `errors.py` -- EpistemicError, DuplicateIdError, BrokenReferenceError, CycleError, InvariantViolation, TransactionConflictError
- [x] `codec.py` -- introspection-based serialization, strict about unknown fields and wrong values
- [x] `evidence.py` -- content hashes of cited evidence, parameter values a result was computed with
- [x] `ports.py` -- Protocol re-exports
- [x] `_ports_graph.py` -- GraphReader, EpistemicGraphPort
- [x] `_ports_storage.py` -- GraphRepository, RepositoryTransaction, SnapshotStore
- [x] `_ports_services.py` -- GraphValidator, ChangeValidator, TransactionLog, PayloadValidator, FileVersions
- [x] `_ports_artifacts.py` -- Artifact, GraphRenderer

### Tests (Milestone 1)

- [x] `tests/epistemic/test_graph.py` -- register/update/remove round-trips for all entity types, transitions, backlinks, cycle detection, broken refs, duplicate IDs
- [x] `tests/epistemic/test_invariants.py` -- one or more tests for each validator
- [x] `tests/epistemic/test_codec.py`, `test_evidence.py`, `test_graph_integrity.py`

---

## Milestone 2: Evidence View -- COMPLETE

- [x] `views/evidence.py` -- `evidence_summary()` builds EvidenceSummary per hypothesis with ObservationDetail, PredictionDetail, AssumptionDetail, AnalysisDetail, ObjectiveDetail
- [x] `tests/views/test_evidence.py`

> Remaining views (health, status, metrics) tracked in Milestone 7.

---

## Milestone 3: Gateway -- COMPLETE

> requires: Epistemic Kernel

- [x] Gateway metadata: `_gateway_catalog.py` (RESOURCE_SPECS, QUERY_SPECS), `_gateway_results.py` (GatewayResult)
- [x] `controlplane/validate.py` -- `DomainValidator.validate()` delegates to `validate_all`
- [x] `Gateway.__init__` -- store graph, validator, payload_validator
- [x] `Gateway.graph` property -- return current in-memory graph
- [x] `Gateway.resolve_resource` -- validate and return canonical resource key
- [x] `Gateway._resource_spec` -- look up ResourceSpec by resource key
- [x] One path for every change: `_step` (validate payload, build entity, call kernel) → `_check` (what does this newly break?) → `_commit` (log, swap the graph)
- [x] `Gateway.register / set / transition / remove` -- all with `dry_run`
- [x] `Gateway.record_analysis_result / record_run` -- the latter with its observation, atomically
- [x] `Gateway.apply` -- several mutations, all or none
- [x] `Gateway.get / list / query / describe / validate`
- [x] `Gateway.adopt / rebase / restore` -- for the persistence layer
- [x] `controlplane/schema.py` -- descriptions of resources, derived from the model
- [x] `controlplane/check.py` -- `check_refs()`: every link leads somewhere, both ends of it are on record, and nothing rests on itself
- [x] `validate_project()` -- link integrity, all invariants, and any extra validators
- [x] `build_gateway(graph, *, payload_validator, transaction_log, agent_id)` -- instantiate `DomainValidator`, construct and return `Gateway`

### Tests (Milestone 3)

- [x] `tests/controlplane/test_gateway_contract.py` -- what callers can rely on: what blocks and what does not, batches, runs, attribution, rebasing
- [x] `tests/controlplane/test_reproducible.py` -- reports do not depend on set order
- [x] `tests/controlplane/test_gateway.py` -- register/get/list/set/transition/query round-trips; CRITICAL blocks; dry_run; broken refs; duplicate IDs; payload validation; filter matching

---

## Milestone 4: Adapters -- COMPLETE

> requires: Epistemic Kernel, ports.py protocols

- [x] `adapters/json_repository.py` -- load/save EpistemicGraph to JSON via `GraphRepository` protocol
- [x] `adapters/transaction_log.py` -- append-only JSONL mutation journal via `TransactionLog` protocol, hash-chained, written when the changes are saved
- [x] `adapters/snapshots.py` -- named copies of the graph via `SnapshotStore` protocol
- [x] `adapters/_locking.py` -- exclusive lock between processes
- [x] `adapters/payload_validator.py` -- schema validation against payload specs via `PayloadValidator` protocol

### Tests (Milestone 4)

- [x] `tests/adapters/test_json_repository.py`
- [x] `tests/adapters/test_payload_validator.py`
- [x] `tests/adapters/test_transaction_log.py`, `test_log_integrity.py`
- [x] `tests/adapters/test_snapshots.py`

---

## Milestone 5: Config -- COMPLETE

- [x] Config dataclasses: `EpistemeConfig`, `ProjectPaths`, `ProjectContext`
- [x] `load_config(workspace: Path) -> EpistemeConfig` -- parse `episteme.toml`; return defaults if absent, name the file if it is wrong
- [x] `build_context(workspace: Path, config: EpistemeConfig) -> ProjectContext` -- derive all paths
- [x] `validate_workspace(context: ProjectContext) -> list[Finding]` -- sanity-check workspace paths

---

## Milestone 6: Client -- COMPLETE

> requires: Gateway, Adapters, Config

- [x] `_EpistemeClientCore.__init__(gateway, *, repo)` -- store gateway and repo
- [x] `_EpistemeClientCore.gateway` property
- [x] `save()` -- only when there are changes; changes from another session are combined, or raise `SaveConflictError`
- [x] `refresh()`, `save_snapshot()`, `load_snapshot()`, `list_snapshots()`
- [x] Context manager -- saves on exit, unless the block raised
- [x] `register / get / list / set / transition / remove / query / apply` -- generic verbs returning `ClientResult`
- [x] `record_analysis_result()`, `record_run()`
- [x] `validate(*, extra_validators)` -> `list[Finding]` -- includes the integrity of the transaction log
- [x] `connect(*, repo, graph, workspace, agent_id, raise_on_error)` -- build gateway from graph, repo, or workspace config; return `EpistemeClient`
- [x] `_hypothesis.py`, `_structure.py`, `_registry.py` -- typed register/get/list/set/remove, and transition where there is a lifecycle, for all 13 entity types and every writable field

### Tests (Milestone 6)

- [x] `tests/client/test_client.py` -- connect() branches, lifecycle, generic verbs, error handling, dry_run
- [x] `tests/client/test_helpers.py` -- every typed helper against the model
- [x] `tests/client/test_sessions.py` -- saving, concurrent sessions, conflicts, snapshots

---

## Milestone 7: Views -- COMPLETE

> requires: Epistemic Kernel, DomainValidator (from M3 validate.py)

These views depend only on kernel protocols. They can be built anytime after
the kernel, but health in particular is needed for the target.

### Health

- [x] `summarize_findings(findings)`, `format_health_dict(report)` -- shared by the interfaces
- [x] `run_health_check(graph, validator)` in `views/health.py` -- run validator, compute overall status, return `HealthReport`
- [x] Test: returns HEALTHY on a clean graph
- [x] Test: returns WARNING / CRITICAL on a graph with violations

### Status

- [x] `get_status(graph)` in `views/status.py` -- entity counts, coverage statistics, overall project state → `ProjectStatus`
- [x] `format_status_dict(status)` -- serialize for display
- [x] Tests: counts match registered entities; coverage stats correct

### Metrics

- [x] `compute_metrics(graph)` in `views/metrics.py` -- prediction outcomes, coverage ratios → `PredictionMetrics`, `GraphMetrics`
- [x] Tests: metrics correct for known graph states

---

## Milestone 8: Interfaces -- COMPLETE

> requires: Client, Views
> Each is an optional extra: `episteme-research[cli]`, `episteme-research[mcp]`. The core has no dependencies.

### CLI

- [x] Click-based command group: `episteme health`, `episteme validate`, `episteme status`
- [x] `--json` flag on all commands for machine-readable output
- [x] Rich terminal formatting for human-readable output
- [x] `episteme snapshot save <label>` / `episteme snapshot load <label>` / `list` -- named graph snapshots for phase branching and historical browsing
- [x] Exit codes: 1 for CRITICAL findings, 2 when the command could not run
- [x] Tests: `tests/interfaces/test_cli.py`

### MCP Server

- [x] Expose Gateway verbs (register, get, list, set, transition, query, remove, apply) as MCP tools, plus `describe`, `evidence`, `status`, `validate`
- [x] AI agents operate under the same invariant rules and lifecycle constraints as human users
- [x] No reduced or simulated interface -- agents are full participants
- [x] Attribution comes from the server's `--agent-id`, not from the agent
- [x] Tests: `tests/interfaces/test_mcp.py`, in process and over stdio

---

## Milestone 9: AI Agency Foundations -- COMPLETE

> requires: Gateway, Adapters, Client, Interfaces

These items enable AI agents to use Episteme as a research world model. The
kernel and architecture already support this; these are additive extensions.

### Structured Adjudication

- [x] Define `AdjudicationRationale` type: `text`, `evidence_refs` (content-addressed hashes), `authored_by`
- [x] Replace `Prediction.adjudication_rationale: str | None` with `AdjudicationRationale | None`
- [x] Update `validate_adjudication_rationale` to check structured fields
- [x] `validate_independence_of_adjudication` -- WARNING when `authored_by` on a high-stakes transition matches the agent that registered the evidence

### Transaction Log Provenance

- [x] Extend `TransactionLog.append` protocol to include timestamp, payload hash, and agent_id
- [x] Merkle-linked log adapter for tamper-evident history (swarm use case)

### Atomic Tooling (MCP layer)

- [x] `record_run` -- records the result of an analysis and registers its observation as `preliminary`, both or neither. Episteme still never executes the analysis itself
- [x] No separate "run then optionally register" path exists for agents: a result alone is refused

### Concurrent Write Coordination

- [x] `GraphRepository.save_if_version(graph, expected_version)` -- CAS-style save using existing `EpistemicGraph.version` field (replaced by `transaction` in Milestone 13)
- [x] Gateway-level merge on version conflict: unsaved changes are replayed on the newer graph, and refused if both sides changed the same thing

### Agent Interaction Patterns

- [x] Documented, with tested examples, in [AGENT_PATTERNS.md](AGENT_PATTERNS.md)
- [x] QC agent pattern: read-only graph access + validator suite as a standalone tool (`episteme-mcp --read-only`)
- [x] Debater pattern: multiple agents writing to the same graph with independence group mediation
- [x] Degradation strategy primitives: retract, dead-end, supersede, escalate documented as agent policy building blocks

---

## Milestone 10: Documents -- COMPLETE

> requires: Views, Adapters, CLI

- [x] `views/markdown.py` -- `MarkdownRenderer` (six pages) and `render_block` (one piece); pure, and the same graph always gives the same text
- [x] `adapters/pages.py` -- `render_all()` writes only what differs, and restores pages that were edited or deleted
- [x] `adapters/exporters.py` -- `CsvExporter`, `JsonExporter`, `DirectorySink`
- [x] `adapters/prose.py` -- managed blocks in handwritten Markdown; a problem in any document leaves all of them unchanged
- [x] `prose` setting in `episteme.toml`
- [x] CLI: `episteme render`, `episteme export`, `episteme prose [--check]`

### Tests (Milestone 10)

- [x] `tests/views/test_markdown.py`, `tests/adapters/test_pages.py`
- [x] `tests/adapters/test_exporters.py`, `tests/adapters/test_prose.py`
- [x] `tests/interfaces/test_cli.py`, `tests/test_config.py`

---

## Milestone 11: A Record That Adds Up -- COMPLETE

> requires: everything above. From a review of what the record can be relied on for.

### Verdicts and Evidence

- [x] `_invariants_adjudication.py` -- verdicts that contradict the numbers, claims changed or made after the evidence was in, evidence left out or taken away, refutations without consequences
- [x] `controlplane/agent_rules.py` -- what is a warning for people is refused for agents: `connect(agent_rules=True)`, and always over MCP
- [x] Tests: `tests/epistemic/test_adjudication_invariants.py`, `tests/controlplane/test_agent_rules.py`

### Counting

- [x] `views/evidence.py` -- own and inherited evidence, passed tests and fits, and independent lines of evidence are kept apart
- [x] A pairwise separation is required only where two groups bear on the same hypothesis, and questioned if they share an observation
- [x] Tests: `tests/views/test_evidence.py`, `tests/epistemic/test_independence.py`

### History

- [x] `epistemic/history.py` -- complete changes with old and new values, and the graph they add up to
- [x] Transaction log keeps the changes, and starts with the whole graph if it starts late
- [x] `client/workspace.py` -- `Workspace.check()` compares graph and log, `reconcile()` settles a difference
- [x] `controlplane/merge.py`, `Workspace.merge()` -- three-way merge after a git merge
- [x] `client.history()`, CLI `log`, `reconcile`, `merge`, MCP `history`
- [x] Results and decisions stay tied to the parameter values and evidence they were based on when sessions are combined
- [x] Tests: `tests/epistemic/test_history.py`, `tests/controlplane/test_merge.py`, `tests/client/test_workspace.py`

### Daily Use

- [x] `Workspace.create()`, CLI `init` -- settings, folders, and what git needs to know
- [x] `controlplane/naming.py` -- the next free ID for an entity registered without one
- [x] `controlplane/search.py`, `client.search()`, CLI `search`, MCP `search`
- [x] CLI `list` and `show`
- [x] `Acceptance`, `client.accept()`, CLI `accept` and `reopen` -- a finding that is all right as it is, with a reason. Not for CRITICAL findings, and not by agents
- [x] One finding per untested assumption, instead of up to three
- [x] MCP replies leave out what is empty, and long lists come in parts
- [x] Tests: `tests/controlplane/test_naming.py`, `test_search.py`, `test_acceptance.py`, and additions for the client and interfaces

---

## Milestone 12: Toward 0.2 -- COMPLETE

> requires: everything above. From a review of what would make the record matter more.

### Claims That Can Be Checked

- [x] `epistemic/criteria.py` -- a prediction can be a range, a number with its uncertainty, or true or false. Text such as `"< 0.03"` is read into that form, and the reply says how
- [x] Whether an outcome meets its claim. A verdict against it is a WARNING for people and refused for agents, and so is an observed value its observations contradict
- [x] A claim that says by itself what refutes it needs no `refutation_criteria`
- [x] Tests: `tests/epistemic/test_criteria.py`, `tests/controlplane/test_claims.py`

### Reviews

- [x] `Prediction.review`, `Gateway.review`, `client.review()`, CLI `review`, MCP `review` -- someone other than the author agrees with a verdict, or disagrees and says why. The review lapses when the verdict changes
- [x] `views/review.py` -- the verdicts that await review, with what a reviewer needs to judge each
- [x] Findings that say the same thing are shown once, with where they are
- [x] Tests: `tests/controlplane/test_reviews.py`, additions for the CLI and MCP

### Daily Use

- [x] `views/brief.py`, CLI `status`, MCP `status` -- where the project stands, in what someone arriving needs first
- [x] Outside a `with` block each change is saved as it is made
- [x] `record_run` with several observations, each on its own predictions
- [x] Observation and discovery dates are today unless given. A lone ID is read as a list of one
- [x] The summary page tells the same story as `status`, with a Mermaid diagram, and pages leave out what is empty
- [x] Tests: `tests/views/test_brief.py`, `tests/views/test_markdown.py`, additions for the client

### Adoption

- [x] README for newcomers
- [x] `episteme init --claude` -- `.mcp.json` for Claude Code
- [x] Claude Code plugin in `plugins/episteme`, listed in `.claude-plugin/marketplace.json`, with a skill that teaches the research loop
- [x] `server.json` for the MCP registry, published by the release workflow
- [x] The MCP server works in the project Claude Code names, and refuses to work where there is no project
- [x] Tests: `tests/test_distribution.py`, additions for the CLI and MCP

---

## Milestone 13: Very Large Records and Many Agents (0.3) -- COMPLETE

> requires: everything above. A record of hundreds of thousands of entries in a
> database, through the existing ports, with thousands of agents writing at once.

### A Write Costs What It Touches

- [x] `epistemic/links.py` -- how records link, and paths along those links. `EpistemicGraphPort.referrers`: the records that link to one
- [x] `epistemic/_layers.py` -- each collection is its changes over the one it started from. A mutation copies what it changes, not every collection, and the records that link to one are looked up in an index
- [x] `epistemic/scope.py` -- each check says what it reads, as paths from the records it reports on, and checks only the records it is given
- [x] `check_change`, `ChangeValidator.validate_change` -- the gateway checks only the records a write can reach. A write takes about a millisecond whether the record holds 1,500 entries or 300,000; checking everything takes 2.3 seconds at 300,000
- [x] What a write changed, for the log, comes from the changes alone
- [x] One `BACKLINKS`, in `epistemic/links.py`
- [x] Tests: `tests/epistemic/test_layers.py`, `tests/epistemic/test_scope.py` (on random graphs: checking what a change reaches finds what checking everything does), additions for the gateway

### Storage Named in Settings

- [x] A save is a transaction on the store: it starts from what is stored by then, replays the session's changes, checks what they reach, and stores the graph and the log entries together or not at all (`GraphRepository.transaction`, replacing `save_if_version`)
- [x] `storage = "..."` in `episteme.toml`, for `connect()`, the CLI and the MCP server, with `${NAME}` read from the environment. Adapters plug in by name, as entry points in the group `episteme.storage` (`adapters/storage.py`)
- [x] `episteme move STORAGE` -- takes the record along with its log, and changes the setting
- [x] JSON files keep working as before, and stay the default

### Databases (`adapters/_sql.py`, `sqlite.py`, `postgres.py`)

- [x] Records are kept by version. A session reads the record as of the version it started from, without holding a transaction or a connection open
- [x] Records are fetched when something asks for them. What is about to be read is announced (`graph.expect`), so that a step fetches everything it needs in one trip
- [x] `touched` lists what each version changed. A save looks up whether anything it has read is among what others changed since. If not, it stores its rows; if so, the session's changes are replayed on the newer record. After three times it waits its turn first, so that nobody starves
- [x] Saves take turns, for the time it takes to look that up and to store the rows. PostgreSQL's serializable transactions were ruled out: they lock whole tables once a transaction has read a few dozen rows
- [x] A save is reported once it is on disk. Many saves share one write to the disk
- [x] IDs are handed out by a counter in the database, never twice. Links back are derived
- [x] A check names the fields it reads (`:status`), and looks again only when one of them has changed
- [x] `epistemic/overview.py` -- the findings and the lists of what is waiting are kept as notes, brought up to date by each save. `status` and `client.validate()` read them; `validate(thorough=True)` and `episteme validate` go through the record and the log. `CHECKS` goes up when a check changes, and a test says when that is due
- [x] `list`, `search` and `history` look up what they show. Over MCP, long lists are cut and say so
- [x] A PostgreSQL adapter, as `episteme-research[postgres]`, with connections held only while in use
- [x] Tests: the same random sessions on files, SQLite and PostgreSQL have the same outcomes, notes and answers. CI runs everything on PostgreSQL 15 and 18
- [x] `benchmarks/many_agents.py` -- a load test: thousands of simulated agents on 300,000 entries, with the numbers in `docs/storage.md`. It checks that everything reported as saved is there exactly once
- [ ] Try it through a pooler (PgBouncer). It is written to work with one, since nothing depends on getting the same connection again

---

## Milestone 14: Conclusions That Hold Up Among Many (0.4) -- COMPLETE

> requires: everything above. From two trials of 0.3: six agents examining a
> paper, and four small research projects through MCP.

### Verdicts

- [x] `inconclusive`, for evidence that cannot tell; `stressed` only for tension that was described beforehand
- [x] A verdict takes what was observed, with its uncertainty, from the observation it cites; other numbers are refused for agents and pointed out to people
- [x] More ways to write a range are read (`criteria.py`), and what looks like one and cannot be read is refused for agents
- [x] Agents say whether a prediction was made before the outcome was known (`evidence_kind`)
- [x] A tested hypothesis keeps its wording, and what it rested on (`Prediction.grounds`)

### Agents Among Each Other

- [x] `Review` as an entity (`epistemic/reviews.py`): every review is kept, hypotheses and assumptions can be objected to, objections can be answered and stay open until settled
- [x] `controlplane/seen.py` -- an agent does not replace what it has not been shown
- [x] `controlplane/similar.py` -- whoever registers something is shown what says much the same, also in a record of 300,000 entries
- [x] `epistemic/naming.py` -- IDs from an entry's own words

### Finding One's Way

- [x] `status`: discoveries, what was dropped and why, open objections, what is inconclusive; sources and time zones; every hypothesis and prediction is counted
- [x] An honest retraction no longer leaves warnings that nobody can settle
- [x] `refutation_impact` looks both ways; `describe` says what each resource and query is for; `history` is short unless asked for in full
- [x] One `pairwise_separation` for many groups; replies show the first ten kinds of finding
- [x] `init --claude` writes a command that starts from anywhere
- [x] Tests: `tests/interfaces/test_an_agents_verdicts.py`, `tests/controlplane/test_reviews.py`, `test_similar.py`, `test_naming.py`, additions throughout

---

## Milestone 15: What Long Projects by Several Agents Need (0.5) -- COMPLETE

> requires: everything above. From three trials of 0.4, two of them with six or
> seven agents over eight or nine sessions.

### Verdicts Go by All of the Evidence

- [x] A verdict is held against each observation, cited or not. With evidence on both sides, `inconclusive` is right
- [x] `controlplane/scripts.py`, port `FileVersions` -- a result is noted with the version of its script, whichever way it is recorded, and a script that has changed since is flagged. In a database, `episteme validate` looks for that
- [x] A hypothesis that took the place of a tested one has to be tested itself. `evidence` keeps the verdicts on earlier wordings apart
- [x] `AdjudicationRationale.fault` -- a refutation can be put down to the derivation or the test, for others to judge
- [x] What would refute a hypothesis is fixed once it was tested
- [x] An untested load-bearing assumption warns, and is named with every conclusion that rests on it

### Working Together

- [x] `Gateway.apply(together=False)`, the default over MCP -- saves what is sound, and says what was left out and why, so that an expectation is on record before its test
- [x] Discoveries can be objected to. An objection is open, answered, settled or withdrawn, worked out and not set, and is shown with the `evidence`
- [x] `Review.found` -- what a reviewer got on checking for themselves. It is pointed out if the verdict goes by another value
- [x] A verdict that awaits review is counted and listed, no longer a warning
- [x] A storage setting that was changed by hand is refused if it leaves a record behind, instead of showing an empty project
- [x] Everyone's Claude can have a name of its own, so that one can review the work of another
- [x] What a newer version wrote is refused with a hint to update. An unknown kind of entry used to be lost on the next save

### Less to Read

- [x] `status` starts with what concerns the reader, and says what changed since a time. `list` has all of a section it cuts short
- [x] `Observation.source_read`, and no `value` needed for what a paper says without a number
- [x] `describe` takes several kinds, and only names the fields that few entities need
- [x] `evidence` lays out verdicts for a reviewer over MCP, several at once, as `episteme review` does for a person
- [x] A reply to a batch says what several entries have in common once. What a record holds is never cut
- [x] What `describe` says of each field is written for whoever fills it in, with values spelled the way they are accepted
- [x] Over MCP, long replies come in parts that fit any client, `offset` goes on from there, and a misspelled parameter is refused
- [x] A read-only server explains only what it offers
- [x] Lists and search results fit a terminal of 80 columns
- [x] `tests/test_architecture.py` -- who may import whom, as a test. `tests/stored/` -- a record written by 0.4, which has to open unchanged

---

## Possible Future Work: Dataset Entity

> Evaluate whether Dataset is needed or if recording analysis provenance (script path, SHA, date) is sufficient.

- [ ] `DatasetId` NewType, `DatasetStatus` enum (`ACTIVE`, `DEPRECATED`, `SUPERSEDED`) -- `types.py`
- [ ] `Dataset` dataclass (`id`, `name`, `version`, `description`, `path`, `used_in_analyses`) -- `model.py`
- [ ] `Analysis.uses_datasets: set[DatasetId]` field -- `model.py`
- [ ] `Analysis.uses_datasets` <-> `Dataset.used_in_analyses` in `BACKLINKS` -- `links.py`, and an entry in `ENTITY_TYPES`, `COLLECTIONS`, `TRANSITIONS` and `RESOURCE_SPECS`
- [ ] `validate_deprecated_dataset_usage` -- WARNING: analysis using a DEPRECATED or SUPERSEDED dataset -- `invariants.py`
- [ ] Client helpers: `register_dataset`, `get_dataset`, `list_datasets`, `set_dataset`

---

## Exit Criteria (Python API Target) -- MET

Every item below is true and covered by automated tests.

- [x] `client = episteme.connect()` works from a Python script in a real workspace directory
- [x] All 13 entity types can be registered through typed keyword-argument helpers
- [x] All 13 entity types can be updated through typed `set_*` helpers
- [x] All status-bearing entities can be transitioned through typed helpers
- [x] Analysis results can be recorded programmatically via `record_analysis_result`
- [x] All named queries return structured `ClientResult` objects suitable for notebooks
- [x] `client.validate()` runs the full invariant suite and returns findings
- [x] `run_health_check` returns a `HealthReport` with correct overall status
- [x] Graph persists to JSON and loads back without data loss
- [x] Validation failures (schema errors, broken refs, newly introduced CRITICAL invariants) fail fast without writing
- [x] dry_run=True validates and returns findings without mutating the graph
- [x] All of the above is covered by automated tests

---

## Decisions That Changed the Original Design

Made in the December 2026 review, and since carried over to the architecture book.

- **Retracting a hypothesis and falsifying an assumption are never blocked** by the
  CRITICAL findings they cause. The original design had everything downstream
  cleared first, which meant that the graph refused bad news. The findings appear
  all the same, and stay until they are resolved.
- **Only CRITICAL findings that a change introduces can block it.** Before, a single
  existing one froze the graph, including against the change that would have fixed it.
- **An untested load-bearing assumption is a WARNING**, and is named with every
  conclusion that rests on it. Until 0.5 it was CRITICAL once a prediction rested on it,
  which taught agents to call it less important than it was.
- **`set` follows the lifecycle tables**, like `transition`. It used to be a way around them.
- **Unknown fields are errors**, not silently dropped.
- **The transaction log is written on save**, so it holds no changes that were
  abandoned.
- **Failed calls raise by default.** A script that ignored the result used to go on as
  if nothing had happened. `connect(raise_on_error=False)` returns the result instead.
- **What a prediction claimed stays as it was once its evidence is in.** An agent that
  tries to change it is refused, and has to register a replacement. For a person it
  goes through, with a WARNING that shows the old and the new wording.
- **Everything that changes is in the log with its old and new value**, so the graph
  can be compared with its own history. Text that was removed can still be read there.
- `Prediction.adjudication_rationale` is an `AdjudicationRationale`. A plain string is
  still accepted, and files that hold one still load.
- **The package is called `episteme-research` on PyPI**, because `episteme` belongs to a
  different project there. The import and the commands keep the name `episteme`.
- **A prediction's claim can be checked**, and an agent's verdict has to agree with it.
  Text is read into a range or a number with its uncertainty, and the reply says how.
- **A verdict decided alone waits for a review**, instead of only being flagged. Anyone
  but whoever decided it or recorded its evidence may give one. An agent always has
  to say why.
- **Outside a `with` block, every change is saved at once.** A forgotten `save()` used
  to lose work without a word.
- **The MCP server does nothing in a folder without a project.** It used to start one
  on the first write, which a plugin enabled everywhere would have done anywhere.
- **`status` is a brief, not a table of counts.** The counts are still there with
  `episteme status --counts`.
- **A write is checked only where it can make a difference.** Each check declares
  what it reads, and a write is checked on the records from which a check can reach
  what changed. Tests on random graphs hold every check to finding the same as
  checking everything. This relies on links agreeing at both ends, as the graph
  keeps them; `episteme validate` reports a hand-edited file where they do not.
- **Each STRESSED prediction is a finding of its own**, instead of one finding that
  lists them all, so that each can be accepted on its own.

- **IDs say what they stand for**, and are made from the text when left out. They were
  numbered, which needed a counter that everyone shared, told a reader nothing, and gave
  two branches of a record the same number for different things. A bare UUID would have
  been as unique, but nobody can read, remember or cite one without copying it. A name
  that is taken gets four random characters.
- **A verdict takes its numbers from the evidence it cites.** An agent that gives others
  is refused.
- **`inconclusive` is a verdict**, for evidence that cannot tell. Version 0.3 cannot read
  a record that uses it, or one with reviews of their own.
- **Reviews are entries of their own.** One used to take the place of the last, objections
  included. An objection is closed by whoever raised it, or by a person, never by whoever
  it is about.
- **An agent does not replace what it has not seen.** The MCP server remembers what it has
  shown an agent, and answers `conflict` otherwise.
- **`status` starts with what was found**, and says what was dropped and why. The outcome
  of a project is as often in what it gave up.
- **Entries are compared by the words they share**, weighted by how rare these are. It
  needs no model and no service, and finds what says the same in much the same words, not
  what says it in others.

---

## Deferred

Not needed for the targets above. Each slots into a future milestone when the
need is proven. No stubs for them exist in the codebase.

- `episteme run -- command`: running an analysis and recording its result in one step.
  It would change the rule that Episteme never runs anything
- `episteme audit`: a report on a project's whole record, for a reviewer or a journal
- Importing runs from MLflow and similar trackers
- Entries that say the same, linked and counted once, instead of removing one of them
- A place for agents to say what they are working on
- Several runs of one analysis, each with its own version. That may be a job for an experiment tracker
- A kind of its own for papers, if `source` and `source_read` turn out not to be enough
- Marking an observation as a limit, or as not converged
- Less repetition in the per-entity helpers
- Event sourcing: storing only the log, and deriving the graph from it
- Rich interactive CLI (completions, dashboards)
- REST API
