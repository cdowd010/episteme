# Episteme

**Tracks what you predicted, what you ran and what you concluded, and tells you when they don't add up.**

[![PyPI](https://img.shields.io/pypi/v/episteme-research.svg)](https://pypi.org/project/episteme-research/)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/)
[![License: Apache 2.0](https://img.shields.io/badge/license-Apache%202.0-blue.svg)](https://github.com/cdowd010/episteme/blob/main/LICENSE)

<!-- mcp-name: io.github.cdowd010/episteme -->

![Before the experiment: a hypothesis, and the prediction that test accuracy will be above 0.92. After it: the result, 0.914, and the verdict "confirmed", because it was close enough. A red line joins verdict and prediction: observed 0.914 is outside the predicted > 0.92.](https://raw.githubusercontent.com/cdowd010/episteme/main/docs/images/record.svg)

Episteme is a research record that lives next to your code. You write down what you expect before an experiment, then what came out, then what you make of it. Episteme links these together, checks every change, and keeps a log of all of them.

It is made for people and AI agents working on the same questions. If you confirm a prediction that your own numbers contradict, you get a warning. An agent that tries it is turned down:

```text
P-1 cannot be confirmed: observed 0.914 is outside the predicted > 0.92.
Set it to refuted, or stressed if it is in tension rather than wrong
```

You run your experiments the way you do now. An experiment tracker keeps what each run produced, and git keeps the code. Episteme keeps the reasoning around them. If you know preregistration, this is the same idea at the scale of a single experiment.

## Try it

```bash
pip install "episteme-research[cli]"
episteme init
```

`init` sets up a record in the current folder. Then tell it what you expect, before you run anything:

```python
import episteme as ep

with ep.connect() as record:
    record.register_hypothesis("H-1", "Data augmentation helps the model generalise")
    record.register_prediction("P-1", "test accuracy", "> 0.92", hypothesis_ids=["H-1"])
```

Run your experiment. Afterwards, add what came out and what you make of it:

```python
with ep.connect() as record:
    record.register_observation("O-1", "Mean of 3 seeds", 0.914, predictions=["P-1"])
    record.set_prediction(
        "P-1", status="confirmed", observed=0.914, adjudication_rationale="Close enough",
    )
```

`episteme status` shows where you stand:

```text
my-project  WARNINGS
1 hypothesis; 1 prediction: 1 confirmed.

Hypotheses
H-1    Data augmentation helps the model generalise    1 confirmed

Problems
WARNING    confirmed prediction, but observed 0.914 is outside the predicted > 0.92    P-1
```

Set P-1 to `refuted` instead, and the next question follows: the hypothesis behind it is still upheld, so should you revise it, or question an assumption?

The package is called `episteme-research`. On PyPI, plain `episteme` is a different project.

## Use it with an agent

In **Claude Code**, install the plugin (it needs [uv](https://docs.astral.sh/uv/)):

```bash
claude plugin marketplace add cdowd010/episteme
claude plugin install episteme@episteme
```

Then ask your question in the project, as you would anyway:

> Does data augmentation help our model generalise? Keep an Episteme record of it.

The plugin teaches Claude to write down its predictions before it runs anything, to record every run, good or bad, and to leave its verdicts for you. `episteme review` shows you each one next to its evidence, and you agree or disagree.

**Any other agent** that speaks MCP can use the same record:

```bash
pip install "episteme-research[mcp]"
episteme-mcp --workspace path/to/project --agent-id researcher-1
```

[Working with AI agents](https://github.com/cdowd010/episteme/blob/main/AGENT_PATTERNS.md) covers the setup, what agents are not allowed to do, and how to have one agent review another.

## Questions it can answer

| Question | Command |
|---|---|
| Where does this project stand? | `episteme status` |
| What did we predict, and was it changed later? | `episteme log P-1` |
| What rests on this assumption? | `episteme show A-1` |
| Did someone try this already? | `episteme search mixup` |
| Which conclusions has nobody else looked at? | `episteme review` |
| Does anything rest on an idea we have dropped? | `episteme validate` |
| Can I have that as pages to read, with a diagram? | `episteme render` |

Agents ask the same things through their own tools.

## What it notices

- A verdict that the numbers contradict, or that leaves out some of the evidence
- A prediction that was reworded after its result came in
- A conclusion that rests on a hypothesis or an assumption that no longer holds
- A result that was computed with a parameter that has changed since
- The same evidence counted twice
- A verdict that only its author has looked at
- A record or a log that someone edited by hand

A person can answer a warning, or accept it with a reason that stays on record. Bad news always goes through: dropping a hypothesis is never blocked, and what rested on it is pointed out.

## What it can't do

- **It only knows what it is told.** A run that nobody mentions leaves no trace.
- **It doesn't judge your methods.** Whether 0.92 was a sensible bar is up to you. It holds you to the bar you set.
- **It shows tampering, but doesn't prevent it.** Someone with access to the files can edit them. `episteme validate` then says so, unless they rewrote the whole log to match.
- **It is young.** What is described here works and is tested, but the file format and the interfaces may still change before 1.0.

## As a project grows

A record starts as a few files that you commit along with your code. If it becomes large or busy, `episteme move sqlite` puts it into a database, and `episteme move 'postgresql://...'` onto a server that agents on many machines can share. You work with it just as before.

In a test on one laptop, 2,000 simulated agents worked on a record of 300,000 entries at once. A save typically took 7 to 21 ms. [Where the record is kept](https://github.com/cdowd010/episteme/blob/main/docs/storage.md) has the details.

## Read on

- [Guide](https://github.com/cdowd010/episteme/blob/main/docs/guide.md): the research loop, everything that is checked, Python, the command line, git branches, and tables for your papers
- [Working with AI agents](https://github.com/cdowd010/episteme/blob/main/AGENT_PATTERNS.md): setting them up, reviewers, rival hypotheses, thousands at once
- [Worked examples](https://github.com/cdowd010/episteme/blob/main/EXAMPLES.md): from a single prediction to Eddington's eclipse of 1919
- [Where the record is kept](https://github.com/cdowd010/episteme/blob/main/docs/storage.md): files, SQLite, PostgreSQL, and how far each goes
- [Tracker](https://github.com/cdowd010/episteme/blob/main/TRACKER.md): what is done, and what is planned

Questions, bugs and ideas are welcome in the [issues](https://github.com/cdowd010/episteme/issues). To work on Episteme itself:

```bash
git clone https://github.com/cdowd010/episteme
cd episteme
pip install -e ".[dev]"
pytest
```

Licensed under [Apache 2.0](https://github.com/cdowd010/episteme/blob/main/LICENSE).
