# Working with AI Agents

An agent uses the same gateway, invariants and lifecycle rules as a person. This guide shows how to connect one, and three patterns for when more than one party is involved: a reviewer, competing investigators, and an agent that is stuck.

Episteme supplies the operations and the checks. Which of them to use, and when, is the agent's policy.

---

## Connecting an Agent

```bash
pip install "episteme-research[mcp] @ git+https://github.com/cdowd010/episteme"
episteme-mcp --workspace path/to/project --agent-id researcher-1
```

`episteme-mcp` speaks MCP over stdio, so it is started by the agent's own client. For most clients the configuration looks like this:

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

| Tools for reading | Tools for writing |
|---|---|
| `describe`, `get`, `list`, `search`, `query`, `evidence`, `history`, `status`, `validate` | `register`, `record_run`, `set`, `transition`, `remove`, `apply` |

Each call opens the graph, does one thing, and saves. Agents and people can work on the same project at the same time: changes to different things are combined, and changes to the same thing come back as a `conflict`, with nothing saved.

Replies are kept short, because an agent has to read all of them. Fields without a value are left out, `list` says in short what each entity is about, and long lists come in parts. An entity registered without an `id` gets the next free one.

### What an agent cannot do

An agent's account of its own work should not have to be taken on trust. Where a person gets a warning, an agent is refused, and told what to do instead.

| Refused | What to do instead |
|---|---|
| Confirm, stress or refute a prediction without a reason and an observation to rest it on | `set` the status together with an `adjudication_rationale` whose `evidence_refs` name an observation of that prediction |
| Change what a prediction claims, or its criteria, once it has evidence | Register a new prediction with `supersedes`. The old one keeps its verdict |
| Reopen a refuted prediction | Record new evidence on it first |
| Edit, unlink or remove an observation that bears on a prediction | `transition` it to `retracted` or `disputed`, and register a corrected one |
| Log a run without its outcome | `record_run`, which records the result and its observation together |
| Remove an analysis that has been run | Nothing: it stays on record |
| Declare its own observation `validated` from the start | It starts out as `preliminary` |
| Accept a finding as it is | Give its `code` and a reason to a person, who can run `episteme accept` |
| Sign with another name, or backdate a prediction | `recorded_by`, `authored_by` and `created` are filled in. Give every agent its own ID |

An agent that works through Python instead of MCP is held to the same rules with `ep.connect(agent_id="researcher-1", agent_rules=True)`.

What remains possible is not to mention a run at all. Episteme cannot see that. It can show an analysis that has no result, which is a good question for a reviewer to ask.

---

## Pattern 1: An Independent Reviewer

One agent does the research. Another has read-only access, and looks for what the first one has missed.

```bash
episteme-mcp --workspace path/to/project --read-only
```

A read-only server does not have the writing tools at all. What the reviewer should look for:

| Question | Where the answer is |
|---|---|
| Does any conclusion rest on something retracted or falsified? | `validate`, CRITICAL findings |
| Was a prediction adjudicated by whoever recorded the evidence? | `validate`: "an independent reviewer should confirm the adjudication" |
| Does a verdict contradict the numbers? | `validate`: "combined uncertainties apart", if uncertainties were recorded |
| Was a prediction reworded, or made, once the outcome was known? | `validate`: "Changed after its evidence was in", "registered after" |
| Was some of the evidence left out? | `validate`: "does not mention other evidence", "Evidence was taken away" |
| Was a refutation followed up? | `validate`: "everything it follows from is still upheld" |
| Has the evidence changed since the decision? | `validate`: evidence differs from what the rationale cites |
| Which results are stale? | `validate`: "Analysis result is stale" |
| Which analyses were never reported on? | `list` with `resource: "analysis"` and `only: ["id", "last_result"]` |
| What would fall if this prediction were refuted? | `query` with `refutation_impact` |
| What did this say before, and who changed it? | `history` with the entity's ID |
| Has the record been altered? | `validate`, findings whose source is `transactions.jsonl` or `graph.json` |

To settle a self-attested adjudication, a second party with write access and its own ID records a rationale of its own:

```python
import episteme as ep

with ep.connect(agent_id="researcher-1") as researcher:
    researcher.register_hypothesis("H-001", "Catalyst X increases yield")
    researcher.register_prediction(
        "P-001", "yield", 0.15, predicted_uncertainty=0.01, hypothesis_ids=["H-001"],
        refutation_criteria="More than 3 combined uncertainties away",
    )
    researcher.register_analysis("AN-001", path="fit.py")
    researcher.record_run(
        "AN-001", 0.148, observation_id="O-001", git_sha="4f1c2ab",
        description="Yield over 30 runs", uncertainty=0.004, predictions=["P-001"],
    )
    result = researcher.set_prediction(
        "P-001", status="confirmed", observed=0.148, observed_uncertainty=0.004,
        adjudication_rationale={"text": "Within error", "evidence_refs": ["O-001"]},
    )
    assert any("independent reviewer" in f.message for f in result.findings)

with ep.connect(agent_id="reviewer-1") as reviewer:
    reviewer.set_prediction("P-001", adjudication_rationale={
        "text": "Recomputed from the raw data, and I agree", "evidence_refs": ["O-001"],
    })
    assert not any("independent reviewer" in f.message for f in reviewer.validate())
```

Where there is no second party, a person can accept the finding and say so: `episteme accept CODE --reason "..."`. Which findings were accepted, and why, is itself something to review: `list` with `resource: "acceptance"`.

The same check without an agent, in continuous integration or a scheduled job:

```bash
episteme validate --json   # exit code 1 if anything is CRITICAL
```

---

## Pattern 2: Competing Investigators

Several agents defend rival hypotheses in one graph. Each has its own ID and registers its own hypotheses, predictions and runs. The graph is the referee for one question in particular: when several results support a hypothesis, are they really separate evidence?

Predictions that share a derivation or a data source belong to one independence group. As soon as predictions from two groups bear on the same hypothesis, a pairwise separation has to say why the groups are independent. Without it, the write is blocked.

```python
import episteme as ep

with ep.connect(agent_id="particle") as particle:
    particle.register_hypothesis("H-P", "Light is a particle", refutation_criteria="No threshold")
    particle.register_independence_group("IG-P", "Photoelectric effect")
    particle.register_prediction(
        "P-P", "Threshold frequency", True, hypothesis_ids=["H-P"], independence_group="IG-P",
    )

with ep.connect(agent_id="wave", raise_on_error=False) as wave:
    wave.register_hypothesis("H-W", "Light is a wave", refutation_criteria="No interference")
    wave.register_independence_group("IG-W1", "Double slit, sodium lamp")
    wave.register_independence_group("IG-W2", "Opaque disc, sunlight")
    wave.register_prediction(
        "P-W1", "Fringes behind two slits", True,
        hypothesis_ids=["H-W"], independence_group="IG-W1",
    )
    claim = {
        "id": "P-W2", "observable": "Bright spot behind the disc", "predicted": True,
        "hypothesis_ids": ["H-W"], "independence_group": "IG-W2",
    }
    assert wave.register("prediction", **claim).status == "BLOCKED"

    result = wave.apply([
        {"verb": "register", "resource": "prediction", "payload": claim},
        {"verb": "register", "resource": "pairwise_separation", "payload": {
            "id": "PS-1", "group_a": "IG-W1", "group_b": "IG-W2",
            "basis": "Different light source, geometry and detector",
        }},
    ])
    assert result.status == "ok"
```

An arbiter, human or agent, compares the `evidence` of the rival hypotheses. It keeps apart what is easily added up:

| | |
|---|---|
| `own` and `inherited` | Predictions made from the hypothesis itself, and those of hypotheses that depend on it |
| `confirmed` and `fitted` | Tests that were passed, and agreement with data that the model was tuned to |
| `independent_lines` | The confirmed predictions, divided into groups that are independent of each other. Groups that rest on the same observation count as one |

Episteme does not pick a winner: two contradicting hypotheses can both have valid evidence, and that is a scientific question.

---

## Pattern 3: When an Agent Is Stuck

An agent that meets a CRITICAL finding it cannot resolve needs a way to give up in good order. There are four:

| | When | How | What the graph then says |
|---|---|---|---|
| **Retract** | The hypothesis is wrong | `transition` the hypothesis to `retracted` | CRITICAL for everything that still rests on it, until that has been dealt with too |
| **Dead end** | The approach failed, and others should not repeat it | `register` a `dead_end` saying what was tried and why it failed | The record remains, linked to the hypotheses and predictions concerned |
| **Supersede** | A better version exists | `register` a prediction with `supersedes` set to the old one | The old one moves to `superseded`, unless it was refuted: that verdict stands. The chain stays traceable |
| **Escalate** | The decision is not the agent's to make | Leave the graph as it is, and report the finding to a person | It keeps being reported, and `episteme validate` keeps exiting with 1 |

Recording bad news is never blocked by the CRITICAL findings it causes downstream. Building on what has been retracted is.

A policy might read: *supersede when the prediction was badly specified; retract when two independent groups refute it; file a dead end after three failed attempts at the same approach; escalate everything that touches a load-bearing assumption.* That is for whoever deploys the agent to decide.

`remove` is not on this list. It is for entries made by mistake, it is refused while anything depends on the entity, and it appears in the transaction log.

---

## What the Record Guarantees

| Attempt | What shows it |
|---|---|
| Changing an entity | The log keeps the old and the new value, the time, and who did it. `history` shows them |
| Editing or deleting an entry in the transaction log | The hash chain breaks, and `validate` names the line |
| Editing the graph file directly, or cutting entries off the end of the log | The two no longer agree, and `validate` names each difference |
| Editing evidence after a decision was based on it | The rationale holds a hash of the evidence as it was |
| Confirming your own results | WARNING that asks for an independent reviewer |
| Confirming what the numbers contradict | WARNING with the distance in combined uncertainties |
| Rewording a prediction to fit its evidence | WARNING with the old and new wording. Refused for agents |
| Dropping an inconvenient observation | WARNING that names it. Refused for agents |
| Waving a finding through | The acceptance keeps the reason and who gave it. CRITICAL findings cannot be accepted. Refused for agents |
| Counting the same evidence twice | Blocked, unless a pairwise separation gives a reason that others can judge. WARNING if both sides rest on the same observation |
| Passing off a fit as a successful prediction | `evidence` lists it under `fitted`, not `confirmed` |

One thing is beyond the reach of these checks: someone who rewrites both the log, from the altered entry on, and the graph to match. Keeping the latest entry's hash somewhere else closes that gap. Committing the project's data folder to git does it in passing.

An agent with access to the files could go around the gateway and edit them. That is noticed, but not prevented. To prevent it, run the agent where it reaches only the MCP server.

An agent cannot settle such a difference, or merge branches, over MCP: `episteme reconcile` and `episteme merge` are commands for a person.
