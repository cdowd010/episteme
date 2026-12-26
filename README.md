# Episteme

**Infrastructure for tracking research, from the first question to the evidence behind each conclusion.**

[![PyPI](https://img.shields.io/pypi/v/episteme-research.svg)](https://pypi.org/project/episteme-research/)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/)
[![License: Apache 2.0](https://img.shields.io/badge/license-Apache%202.0-blue.svg)](https://github.com/cdowd010/episteme/blob/main/LICENSE)

<!-- mcp-name: io.github.cdowd010/episteme -->

Git keeps track of your code, and an experiment tracker of your runs. Episteme keeps track of the research itself: what you want to find out, which explanations you are considering and what they assume, what you tested, what came out, and what didn't work. It runs nothing itself: you keep your own tools, and record what came out of them.

![A research project as Episteme keeps it. The question: why are fish disappearing from the lake? Three hypotheses, each with a prediction and what was found. A new species is eating the eggs: nobody has looked yet. The water gets too warm in summer: refuted. Farm runoff feeds algae that use up the oxygen: confirmed, assuming that the sensor is accurate.](https://raw.githubusercontent.com/cdowd010/episteme/main/docs/images/record.svg)

It is all linked, so you can ask what a conclusion rests on, or what falls with an assumption that turns out to be wrong. Every change is checked, and stays in the history.

People and AI agents work on the same record. Research is written down from Python, or by agents over MCP, and the command line is for reading, checking and reviewing it. The record starts as a few files in your git repository, and can grow into a database with hundreds of thousands of entries that thousands of agents work on at once.

## Try it

```bash
pip install "episteme-research[cli]"
episteme init
```

That sets up a record in the current folder. Write down your ideas, and what you expect to see if they are right:

```python
import episteme as ep

with ep.connect() as record:
    record.register_hypothesis("H-1", "Farm runoff feeds algae that use up the oxygen")
    record.register_prediction("P-1", "oxygen in the water, mg/L", "< 5", hypothesis_ids=["H-1"])

    record.register_hypothesis("H-2", "A new species is eating the eggs")
    record.register_prediction("P-2", "fish eggs in its stomach", True, hypothesis_ids=["H-2"])
```

Once you have measured something, add what came out and what you make of it:

```python
with ep.connect() as record:
    record.register_observation("O-1", "Mean of 12 samples in August", 3.1, predictions=["P-1"])
    record.set_prediction(
        "P-1", status="confirmed",
        adjudication_rationale={"text": "The mean is well below 5", "evidence_refs": ["O-1"]},
    )
```

`episteme status` tells you, or whoever picks this up next, where things stand:

```text
lake  HEALTHY
2 hypotheses; 2 predictions: 1 confirmed, 1 pending.

Hypotheses
H-1    Farm runoff feeds algae that use up the oxygen    1 confirmed
H-2    A new species is eating the eggs                  1 open

Awaiting evidence
P-2    fish eggs in its stomach: True    H-2
```

The package is called `episteme-research`. On PyPI, plain `episteme` is a different project.

## What it keeps

- **Ideas:** the questions behind the work, hypotheses, and the assumptions under them
- **Tests:** predictions, planned experiments, and analyses with the code version and the parameters they used
- **Evidence:** every observation, with its uncertainty and who recorded it
- **Conclusions:** the verdict on each prediction, the reasons for it, and what others made of it
- **Dead ends:** what was tried and didn't work, so that nobody has to find out twice
- **History:** every change, with the old and the new value, when, and by whom

## What you can ask it

| Question | Command |
|---|---|
| Where does the project stand? | `episteme status` |
| What rests on this assumption? | `episteme show A-1` |
| Did someone try this already? | `episteme search algae` |
| What did we expect, and was that changed later? | `episteme log P-1` |
| Does anything rest on an idea we have dropped? | `episteme validate` |
| Which conclusions still need a second pair of eyes? | `episteme review` |
| Can I have it as pages to read, with a diagram? | `episteme render` |

The same goes for Python and for agents, which can also follow the links, for example to everything that depends on one parameter.

## With AI agents

Agents forget between sessions, and don't know what other agents have found. In the record, they can look it up. In **Claude Code**, install the plugin (it needs [uv](https://docs.astral.sh/uv/)):

```bash
claude plugin marketplace add cdowd010/episteme
claude plugin install episteme@episteme
```

Then ask your question in the project:

> Find out why fish are disappearing from the lake, using the data in `samples/`. Keep an Episteme record as you go.

The plugin teaches Claude to look at the record first, to write down what it expects before it runs anything, to record every run, good or bad, and to leave its conclusions for you to review.

**Any other agent** that speaks MCP can use the same record. Install the server:

```bash
pip install "episteme-research[mcp]"
```

Then add it to the settings of your MCP client, which starts it when it needs it. If you installed into a virtual environment, give the command's full path.

```json
{
  "mcpServers": {
    "episteme": {
      "command": "episteme-mcp",
      "args": ["--workspace", "/path/to/project", "--agent-id", "researcher-1"]
    }
  }
}
```

[Working with AI agents](https://github.com/cdowd010/episteme/blob/main/AGENT_PATTERNS.md) covers the setup, reviewers, rival hypotheses, and thousands of agents at once.

## It checks as you go

A record is only useful if it can be trusted, so Episteme looks for what doesn't fit:

- a conclusion that rests on a hypothesis or an assumption that no longer holds
- a verdict that the numbers contradict, or that leaves out some of the evidence
- a prediction that was reworded after its result came in
- a result that was computed with a parameter, or a script, that has changed since
- the same evidence counted twice
- a record that someone edited by hand

People get a warning, which they can answer or accept with a reason. Agents are held to more. One that wants to confirm the warm water after all gets this back:

```text
P-3 cannot be confirmed: observed 17.8 is outside the predicted > 20.
Set it to refuted
```

## From a notebook to thousands of agents

A new record is a few files that you commit along with your code. When it becomes large or busy, `episteme move sqlite` puts it into a database, and `episteme move 'postgresql://...'` onto a server that many machines can share. You work with it just as before.

In a test on one laptop, 1,000 simulated agents worked at once on a record of 300,000 entries in SQLite. A typical save took 2 to 41 ms, depending on what was saved, and nothing was lost. [Where the record is kept](https://github.com/cdowd010/episteme/blob/main/docs/storage.md) has the full figures, and earlier runs with more agents on PostgreSQL.

## What it doesn't do

- **It doesn't run anything.** You use your own tools, and tell it what came out. A run that nobody mentions leaves no trace.
- **It doesn't judge your methods.** Whether 5 mg/L is the right limit is up to you.
- **It isn't finished.** What is described here works and is tested, but the file format and the interfaces may still change before 1.0.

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
