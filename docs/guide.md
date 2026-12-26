# Guide

How to work with Episteme, and everything it does. If you are new here, start with the [README](../README.md). If you know preregistration, this is the same idea at the scale of a single experiment.

- [The research loop](#the-research-loop)
- [What is in the record](#what-is-in-the-record)
- [What is checked](#what-is-checked)
- [From Python](#from-python)
- [From the command line](#from-the-command-line)
- [History, and git branches](#history-and-git-branches)
- [Pages and tables for your documents](#pages-and-tables-for-your-documents)
- [How it is built](#how-it-is-built)

## The research loop

1. **Predict.** Register a prediction before you run anything, with what would count as a result.
2. **Run** the analysis with your own tools.
3. **Record** every run, whether it came out well or not. When one run measures several things, give each its own observation and predictions.
4. **Decide.** Set the prediction's status, with a reason that cites the evidence. Episteme takes the numbers from there, and compares them with the claim.
5. **Review.** A verdict waits for someone else to look at it. `episteme review` goes through them: you agree, or you object and say why.

Here is one round, with a name on it, so that the record knows who did what:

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

```text
WARNING confirmed prediction, but observed 0.041 ± 0.002 is outside the predicted < 0.03
```

### Writing a prediction down

Write it as `"< 0.03"`, `"between 0.1 and 0.2"`, `"0.15 ± 0.01"`, or `True`. Text like that is read into a form that can be checked, and the reply says how it was read. Anything else is kept as you wrote it, but Episteme cannot compare it with an outcome.

Once a prediction has evidence, what it claims should stay as it is. To change your mind, register a new prediction that `supersedes` it. The old one keeps its verdict.

### Verdicts

| | When |
|---|---|
| `confirmed` | It came out as predicted |
| `refuted` | It did not |
| `inconclusive` | There is evidence, and it cannot tell: too close to call, or the test was not a fair one. More evidence can settle it |
| `stressed` | There is real tension, short of a refutation. Say beforehand in `stress_criteria` what would count as that |

A range is met only if it holds the value together with its uncertainty. So make the uncertainty as wide as you want to be sure: one standard error, or half of a 95% interval.

Say in `evidence_kind` what was known when you wrote the prediction down: nothing (`novel_prediction`), the outcome (`retrodiction`), or data that the model was fitted to (`fit_consistency`).

### Reviews and objections

You can agree with someone else's verdict, or object to it. You can also object to a hypothesis, an assumption or a discovery. Each review is kept, with the reply to it. An objection stays open until whoever raised it withdraws it, or what it is about changes:

```bash
episteme review P-001 --by ben --agree
episteme review P-001 --by ben --disagree --note "The seeds share their data"
episteme review R-P-001 --by ada --reply "They do not: see OBS-002"
episteme review R-P-001 --by ben --withdraw
```

`episteme list reviews` says where each objection stands: open, answered, settled or withdrawn. If you checked a result yourself, for example by running the code again, say what you got with `--found 0.029`. Episteme points it out when that is not the value the verdict goes by, even if you agree.

### What a paper says

That is an observation too, with the paper as its `source`. Say in `source_read` how far you have read it: `full`, `part`, `abstract`, or `secondhand` if you only know it from others. If the paper gives no number, leave `value` out instead of making one up:

```python
with ep.connect(agent_id="ada") as client:
    client.register_observation(
        "OBS-guo-2017", "Modern networks are overconfident, and one parameter corrects most of it",
        source="arXiv:1706.04599", source_read="abstract",
    )
```

### IDs

An ID should say what it stands for, as in `H-runoff-feeds-algae`. Leave it out, or give `None` in Python, and it is made from the entry's own words. If that name is taken, four random characters are added. IDs like `H-001` work too, and are what the examples here use to stay short.

## What is in the record

| Entity | What it is |
|---|---|
| **Hypothesis** | A claim that could turn out false. Hypotheses can depend on others |
| **Assumption** | What is taken as given. Empirical ones should say what would show them wrong |
| **Prediction** | What follows from hypotheses, and what would count as a result |
| **Observation** | What was measured, with its uncertainties, or what a paper says, and who recorded it |
| **Analysis** | Your code, with its latest result, the commit it ran at, and the parameters it used |
| **Experiment** | A planned or completed experiment, and the observations it produced |
| **Parameter** | A value analyses use. Changing it makes their results stale |
| **Objective** | Why the work is done: to explain, to reach a goal, or to explore |
| **Discovery**, **Dead end** | What was found along the way, and what was tried and failed |
| **Independence group**, **Pairwise separation** | Which predictions share a derivation, and why two groups are independent |
| **Review** | What someone else makes of a verdict, a hypothesis, an assumption or a discovery, and the reply |
| **Acceptance** | A finding accepted as it is, by whom, and why |

You need very little of this to start: a hypothesis, a prediction and an observation. Statuses change through allowed transitions only, and links are kept in both directions. Queries follow them, for example to what would fall if a prediction were refuted. [EXAMPLES.md](../EXAMPLES.md) shows complete projects.

## What is checked

Every change is checked as it is made. `INFO` is a suggestion, `WARNING` a question to settle, and `CRITICAL` a contradiction in the record. A change that would bring a new `CRITICAL` finding is blocked, unless it records bad news.

| What happened | What Episteme does |
|---|---|
| A verdict that its own claim contradicts | WARNING that shows the claim and the outcome. Refused for agents |
| A verdict that one of the observations speaks against | WARNING that names it, whether the verdict cites it or not |
| A verdict with other numbers than its evidence | WARNING that shows both. Refused for agents |
| A verdict that nobody else has looked at | `status` counts and lists it, first those by whoever recorded all of the evidence. Nobody can review their own |
| An objection that nobody has settled | WARNING with the objection and the reply |
| A reviewer who agrees, but got another value | INFO that shows both, or WARNING if the verdict would not hold for theirs |
| A prediction reworded after its evidence came in, or a hypothesis after it was tested | WARNING with the old wording. Refused for agents |
| An observation left out of a verdict, or taken away | WARNING that names it. Refused for agents |
| A run logged without its outcome | Refused for agents: `record_run` records the result and what was observed together |
| A refutation after which nothing was given up | WARNING until a hypothesis is revised, an assumption questioned, or the verdict says that the `fault` lies with the derivation or the test |
| A hypothesis worded anew after a verdict on it | WARNING until a new prediction from it has been tested |
| A conclusion that hangs on an assumption nobody has tested | WARNING on the assumption if it is `load_bearing`, and the conclusion says so wherever it is shown |
| A conclusion resting on something retracted or falsified | CRITICAL, for everything downstream |
| A script that has changed since it gave a result | WARNING with both versions |
| A result computed with a parameter that has changed since | WARNING that the analysis is stale, and which predictions it affects |
| The same evidence counted twice | Blocked, unless you say why the lines of evidence are independent |
| The log or the graph edited outside Episteme | CRITICAL, naming the entry |

Recording bad news is never blocked: retracting a hypothesis or falsifying an assumption always goes through, and is followed by findings for everything that still rests on it.

A warning that is all right as it is can be accepted with a reason, which stays on record: `episteme accept CODE --reason "..."`. `CRITICAL` findings cannot be accepted, and agents cannot accept anything. [AGENT_PATTERNS.md](../AGENT_PATTERNS.md#what-an-agent-cannot-do) lists what agents are refused, and what they can do instead.

## From Python

`ep.connect()` opens the project in the current folder. In a `with` block, the changes are saved together when it ends, and not at all if it ends with an exception. Outside one, each change is saved as it is made.

Each call returns a result with the entity in `data`, and in `findings` what the change newly gave rise to. A call that fails or is refused raises `EpistemeClientError` and says why. With `ep.connect(raise_on_error=False)` it returns a result with that `status` and `message` instead, which suits notebooks.

To make several changes at once, give them to `client.apply([...])`. They are saved together or not at all, and one can refer to another that comes before it.

Give `None` as the ID to have one made from the text; the entity in `data` has it. In a script that you run more than once, name your entities, so that a second run is told they exist rather than adding them again.

## From the command line

```bash
episteme status              # where the project stands, and what is waiting
episteme status --by ada --since 2026-12-01   # what concerns ada first, and what changed since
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

## History, and git branches

Every saved change goes into a log next to the graph, with the old and the new value of each field, the time, and who made it. The entries are chained by hashes, and together they add up to the graph, so `validate` notices an altered log as well as a graph that was edited by hand. Text that you change or remove can still be read in the log: do not put anything into the record that must not stay there.

When two git branches both changed the record, `episteme merge` combines them after `git merge`. It merges what the changes mean, not lines of text, and asks only about a field that both branches set differently.

## Pages and tables for your documents

`episteme render` writes Markdown pages: a summary that tells where the project stands, with a diagram of hypotheses, predictions and verdicts, and pages of hypotheses with their evidence. Unchanged research gives unchanged files.

`episteme prose` keeps tables in your own documents, such as a paper draft, in step with the record, between marks like `<!-- episteme: predictions -->` and `<!-- /episteme -->`. `episteme export` writes CSV or JSON.

## How it is built

A pure kernel holds the entities, the graph and its checks, with no dependencies beyond the standard library. Every change goes through a single gateway, which checks it and writes it to the log. Storage plugs in underneath, as [files or a database](storage.md). The Python client, the command line and the MCP server are thin layers over the gateway, so people and agents go through the same checks. Read-only views (status, evidence, review, Markdown) depend only on the kernel.
