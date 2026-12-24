# Episteme

*A research record that checks itself: say what would count as a result before you run anything, and keep the verdicts honest.*

[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/)
[![PyPI](https://img.shields.io/pypi/v/episteme-research.svg)](https://pypi.org/project/episteme-research/)
[![License: Apache 2.0](https://img.shields.io/badge/license-Apache%202.0-blue.svg)](https://github.com/cdowd010/episteme/blob/main/LICENSE)

<!-- mcp-name: io.github.cdowd010/episteme -->

Most research goes wrong quietly. A threshold is chosen after the results are in. A run that came out badly is never mentioned. A prediction is reworded until it fits. A conclusion still rests on an assumption that was dropped months ago. Nothing records the order in which things happened, so nobody can tell.

Episteme keeps that record. You write down hypotheses, the predictions that follow from them and what would count as a result, then the runs and what they showed. Episteme checks every change. It says when a verdict contradicts the claim it was about, when a prediction changed after its evidence came in, when evidence was left out, and when a result rests on something that no longer holds. Every change goes into a tamper-evident log.

It matters most when an AI agent does the research. An agent's account of its own work should not have to be taken on trust, and under Episteme it does not: what is a warning for a person is refused for an agent, and an agent's verdicts wait for someone else to review them.

Episteme never runs your analyses. You use your own tools, and record what came out.

> **Early development.** Everything described here works and is tested. The file format and the interfaces may still change before 1.0.

---

## A first look

```python
import episteme as ep

with ep.connect(agent_id="ada") as client:
    client.register_hypothesis("H-001", "Label smoothing improves calibration")

    # Say what would count as a result, before running anything
    client.register_prediction(
        "P-001", "expected calibration error", "< 0.03", hypothesis_ids=["H-001"],
    )

    # Run the analysis with your own tools, then record every run
    client.register_analysis("AN-001", path="train.py")
    client.record_run(
        "AN-001", 0.041, observation_id="OBS-001", description="ECE over 3 seeds",
        uncertainty=0.002, predictions=["P-001"], git_sha="4f1c2ab",
    )

    # Decide what it means, and on what grounds
    result = client.set_prediction(
        "P-001", status="confirmed", observed=0.041, observed_uncertainty=0.002,
        adjudication_rationale={"text": "Close enough", "evidence_refs": ["OBS-001"]},
    )
    for finding in result.findings:
        print(finding.severity.name, finding.message)
```

```
WARNING Decided by 'ada', who also recorded all of the evidence: awaits review by someone else
WARNING confirmed prediction, but observed 0.041 ± 0.002 is outside the predicted < 0.03
```

The claim was written as `"< 0.03"`, so Episteme can tell that 0.041 does not meet it. A person gets a warning. An agent is refused, and told to give the verdict that the numbers support.

`episteme status` then says where the project stands:

```
my-project  WARNINGS
1 hypothesis; 1 prediction: 1 confirmed; 1 verdict awaits review.

Hypotheses
H-001    Label smoothing improves calibration    1 confirmed

Awaiting review
P-001    confirmed by ada    expected calibration error: < 0.03, observed 0.041 ± 0.002

Problems
WARNING  Decided by 'ada', who also recorded all of the evidence: awaits review by someone else   P-001
WARNING  confirmed prediction, but observed 0.041 ± 0.002 is outside the predicted < 0.03        P-001
```

---

## Getting started

```bash
pip install "episteme-research[cli,mcp]"
episteme init
```

`init` writes `episteme.toml` and makes `project/`, where the record is kept. Commit both to git with your code.

The package is called `episteme-research`, and in Python you `import episteme`. Do not `pip install episteme`: on PyPI that name belongs to a different project. The library itself has no dependencies; `cli` and `mcp` add what the command line and the agent server need.

### With Claude Code

Install the plugin. It starts the server, and teaches Claude the research loop:

```bash
claude plugin marketplace add cdowd010/episteme
claude plugin install episteme@episteme
```

Or set it up for one project, in a `.mcp.json` that everyone who clones it gets:

```bash
episteme init --claude
```

Claude then starts each session with `status`, registers predictions before it runs anything, records every run, and leaves its verdicts for you to review with `episteme review`.

### With any other agent

```bash
episteme-mcp --workspace path/to/project --agent-id researcher-1
```

This serves the record over MCP (stdio), under the same rules that people work under. Give each agent its own ID: it is recorded on everything the agent writes. Add `--read-only` for an agent that should only look. [AGENT_PATTERNS.md](https://github.com/cdowd010/episteme/blob/main/AGENT_PATTERNS.md) shows a researcher with a reviewer, competing investigators, and what to do when an agent is stuck.

---

## The research loop

1. **Predict.** Register a prediction before you run anything, with what would count as a result: `"< 0.03"`, `"between 0.1 and 0.2"`, `"0.15 ± 0.01"`, or `True`. Text like that is read into a form that can be checked, and the reply says how it was read.
2. **Run** the analysis with your own tools.
3. **Record** every run with `record_run`, whether it came out well or not. When one run measures several things, give each its own observation and predictions.
4. **Decide.** Set the prediction's status with a rationale that cites the evidence. Episteme compares the outcome with the claim.
5. **Review.** A verdict given on evidence that only its author recorded waits for someone else. `episteme review` goes through them: you agree, or you disagree and say why.

Once a prediction has evidence, what it claims cannot be changed. To change your mind, register a new prediction that `supersedes` it; the old one keeps its verdict.

## What Episteme notices

| What happened | What Episteme does |
|---|---|
| A verdict that its own claim contradicts | WARNING that shows the claim and the outcome. Refused for agents |
| A verdict by whoever recorded all of its evidence | WARNING until someone else reviews it. Nobody can review their own |
| A prediction reworded after its evidence came in | WARNING with the old and new wording. Refused for agents |
| An observation left out of a verdict, or taken away | WARNING that names it. Refused for agents |
| A run logged without its outcome | Refused for agents: `record_run` records the result and what was observed together |
| A refutation after which nothing was given up | WARNING until a hypothesis is revised or an assumption questioned |
| A conclusion resting on something retracted or falsified | CRITICAL, for everything downstream |
| A result computed with a parameter that has changed since | WARNING that the analysis is stale, and which predictions it affects |
| The same evidence counted twice | Blocked, unless you say why the lines of evidence are independent |
| The log or the graph edited outside Episteme | CRITICAL, naming the entry |

Recording bad news is never blocked: retracting a hypothesis or falsifying an assumption always goes through, and is followed by findings for everything that still rests on it. A warning that is all right as it is can be accepted with a reason, which stays on record.

---

## From Python

`ep.connect()` opens the project in the current folder. In a `with` block, the changes are saved together when it ends, and not at all if it ends with an exception. Outside one, each change is saved as it is made.

Each call returns a result with the entity in `data`, and in `findings` what the change newly gave rise to. A call that fails or is refused raises `EpistemeClientError` and says why. With `ep.connect(raise_on_error=False)` it returns a result with that `status` and `message` instead, which suits notebooks.

Give `None` as the ID to have the next free one assigned. In a script that you run more than once, name your entities, so that a second run is told they exist rather than adding them again.

[EXAMPLES.md](https://github.com/cdowd010/episteme/blob/main/EXAMPLES.md) has complete worked examples, from a first hypothesis to evidence from independent groups.

## From the command line

```bash
episteme status              # where the project stands, and what is waiting
episteme review              # go through the verdicts that await review
episteme validate            # every finding, with a code for each
episteme show H-001          # one entity: its fields, links, evidence and findings
episteme list hypotheses     # one kind of entity
episteme search calibration  # everything that mentions a word
episteme log H-001           # how a hypothesis came to say what it says
episteme accept 3f9a1c07 --reason "..."   # a finding that is all right as it is
episteme render              # Markdown pages, with a diagram of the reasoning
```

Every command takes `--json` and `--workspace PATH`. `health` and `validate` exit with 1 if anything is CRITICAL, so they can guard a commit or a pipeline.

### History and branches

Every saved change goes into a log next to the graph, with the old and the new value of each field, the time, and who made it. The entries are chained by hashes, and together they add up to the graph, so `validate` notices an altered log as well as a graph that was edited by hand. Text that you change or remove can still be read in the log: do not put anything into the record that must not stay there.

When two git branches both changed the record, `episteme merge` combines them after `git merge`. It merges what the changes mean, not lines of text, and asks only about a field that both branches set differently.

### Documents

`episteme render` writes Markdown pages: a summary that tells where the project stands, with a diagram of hypotheses, predictions and verdicts, and pages of hypotheses with their evidence. Unchanged research gives unchanged files. `episteme prose` keeps tables in your own documents, such as a paper draft, in step with the record, between marks like `<!-- episteme: predictions -->` and `<!-- /episteme -->`. `episteme export` writes CSV or JSON.

---

## Where the record is kept

In JSON files, unless `episteme.toml` names something else. Files go into git along with your code, and suit most projects. Every save writes them anew, though, which takes 0.04 seconds with 1,000 entries and over a second with 20,000. For a large record, or many agents at once, use a database:

| `storage =` | Good for | Needs |
|---|---|---|
| `"files"` | One project in git, with a few people or agents | Nothing |
| `"sqlite"` | Large records, and up to about a thousand agents on one computer | Nothing |
| `"postgresql://user:${EPISTEME_PASSWORD}@host/database"` | Thousands of agents, on any number of computers | `pip install "episteme-research[postgres]"` |

```bash
episteme move sqlite    # move the record there, with its log, and change the setting
episteme move files     # and back
```

`${NAME}` is read from an environment variable, so that no password ends up in git. Everything else stays as it is: the client, the command line and the MCP server do the same on each of them, down to the checks and the log.

In a database, a save writes only what changed, and checks only what the change can affect. Agents that work on different things do not get in each other's way. Those that change the same thing at the same time are told so, and nothing is lost. The findings are kept up to date with each save, so `status` and `client.validate()` read them instead of going through everything. `episteme validate` does go through everything, the log included, as does `client.validate(thorough=True)`.

### How far it goes

Measured with simulated agents on a record of 300,000 entries. Each did something every ten seconds or so: four in five times a change, otherwise a lookup, a search or a status report. An M3 Pro laptop ran both the agents and the database.

| Time taken, half of them within (99 in 100 within) | PostgreSQL, 2,000 agents | SQLite, 1,000 agents |
|---|---|---|
| Record an observation | 7 ms (27 ms) | 3 ms (9 ms) |
| Register a prediction | 19 ms (54 ms) | 12 ms (31 ms) |
| Register a hypothesis | 21 ms (53 ms) | 13 ms (34 ms) |
| Look up an entity | 1 ms (8 ms) | 1 ms (2 ms) |
| Search everything | 32 ms (223 ms) | 56 ms (171 ms) |
| Ask for the status | 212 ms (269 ms) | 198 ms (236 ms) |

That was about 180 saves a second in PostgreSQL. With 5,000 agents and 280 saves a second, half of the saves still took under 30 ms, and 95 in 100 under a quarter of a second. That is close to what one laptop can do when it runs the agents as well. Every run ended with a check that all that was reported as saved was there, exactly once. To measure your own server, run [`benchmarks/many_agents.py`](https://github.com/cdowd010/episteme/blob/main/benchmarks/many_agents.py).

### Other databases

Storage is an adapter behind a small interface, `GraphRepository`. A package can offer one of its own as an entry point in the group `episteme.storage`; `storage = "NAME:..."` then uses it.

---

## What is in the record

| Entity | What it is |
|---|---|
| **Hypothesis** | A claim that could turn out false. Hypotheses can depend on others |
| **Assumption** | What is taken as given. Empirical ones should say what would show them wrong |
| **Prediction** | What follows from hypotheses, and what would count as a result |
| **Observation** | What was measured, with its uncertainties, and who recorded it |
| **Analysis** | Your code, with its latest result, the commit it ran at, and the parameters it used |
| **Experiment** | A planned or completed experiment, and the observations it produced |
| **Parameter** | A value analyses use. Changing it makes their results stale |
| **Objective** | Why the work is done: to explain, to reach a goal, or to explore |
| **Discovery**, **Dead end** | What was found along the way, and what was tried and failed |
| **Independence group**, **Pairwise separation** | Which predictions share a derivation, and why two groups are independent |
| **Acceptance** | A finding accepted as it is, by whom, and why |

Statuses change through allowed transitions only, and links are kept in both directions. Typed queries answer questions such as what would fall if a prediction were refuted.

## How it is built

A pure kernel holds the entities, the graph and its checks, with no dependencies beyond the standard library. Every change goes through a single gateway, which checks it and writes it to the log. Storage plugs in underneath, as files or a database. The Python client, the command line and the MCP server are thin layers over the gateway, so people and agents are held to the same rules. Read-only views (status, evidence, review, Markdown) depend only on the kernel.

```bash
git clone https://github.com/cdowd010/episteme
cd episteme
pip install -e ".[dev]"
pytest
```

What is done and what is planned is in [TRACKER.md](https://github.com/cdowd010/episteme/blob/main/TRACKER.md).

## License

Apache License 2.0. See [LICENSE](https://github.com/cdowd010/episteme/blob/main/LICENSE).
