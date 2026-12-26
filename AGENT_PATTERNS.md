# Working with AI Agents

An agent uses the same gateway, invariants and lifecycle rules as a person. This guide shows how to connect one, and three patterns for when more than one party is involved: a reviewer, competing investigators, and an agent that is stuck.

Episteme supplies the operations and the checks. Which of them to use, and when, is the agent's policy.

---

## Connecting an Agent

In Claude Code, install the plugin, which also teaches Claude the research loop, or run `episteme init --claude` in the project to set up its `.mcp.json`:

```bash
claude plugin marketplace add cdowd010/episteme
claude plugin install episteme@episteme
```

Use one of the two: with both, Claude has every tool twice. Either way, what Claude writes is signed `claude`. If others work on the same record with their own Claude, give each its own name, because nobody can review their own work, and the same name counts as the same agent. The plugin takes the name when you install it (`--config agent_id=claude-lab-2`) or later with `/plugin configure episteme@episteme`. With a shared `.mcp.json`, set up your own with `claude mcp add --scope local episteme -- ...`, which takes its place on your computer. Keep a name once you have started: a new one counts as someone else.

Any other client starts the server itself:

```bash
pip install "episteme-research[mcp]"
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
| `describe`, `get`, `list`, `search`, `query`, `evidence`, `history`, `status`, `validate` | `register`, `record_run`, `review`, `set`, `transition`, `remove`, `apply` |

An agent should start each session with `status`. First comes what concerns the agent itself (`for_you`): objections to its work, replies to its own, and what others did to what it has worked on since its last change. Then come what was found, the hypotheses and how their evidence stands, those that were dropped and why, open objections, what awaits evidence, a verdict or a review, the problems and the latest changes. `list` with that `section` has all of a list that `status` cuts short, and `since` tells everything that changed from a date or time on. A call that was refused is marked as an error, and so is one with a parameter that the tool does not have. In a folder without a project, every tool but `describe` says so, and nothing is written. Whether to start one there is for a person to decide, and `episteme init` does it.

Each call opens the graph, does one thing, and saves. Agents and people can work on the same project at the same time: changes to different things are combined, and changes to the same thing come back as a `conflict`, with nothing saved. So does a change that would replace something the agent has not seen, such as a note that a colleague wrote in the meantime. The reply shows what is there now, and the agent can decide again.

`apply` takes several changes in one call. It saves those that are sound and says in `left_out` what was not, and why, so that one mistake does not hold up the rest: what an agent expects should be on record before it sees the result. With `together`, it saves all of them or none.

Replies are kept short, because an agent has to read all of them. Fields without a value are left out, `list` says in short what each entity is about, and long lists come in parts. A reply also ends before it gets too long for a client to show, and says which `offset` goes on from there. Nothing is out of reach: `get` has all that a record holds, word for word. `describe` takes several kinds at once, and only names the fields that few entities need.

### IDs

An ID should say what it stands for: `H-runoff-feeds-algae` rather than `H-12`. Agents that cite it get it right more often, and people can follow along. Registered without an `id`, an entity gets one made from its own words, and the reply says which. If someone has taken that name already, four random characters are added, as in `H-runoff-feeds-algae-4hb9`. So agents never have to agree on a number, and two branches of a record don't hand out the same one.

When something is registered that says much the same as what is there already, the reply lists it under `similar`. The agent can then remove its own entry, and go on with the other.

### What an agent cannot do

An agent's account of its own work should not have to be taken on trust. Where a person gets a warning, an agent is refused, and told what to do instead.

| Refused | What to do instead |
|---|---|
| Confirm, stress or refute a prediction without a reason and an observation to rest it on | `set` the status together with an `adjudication_rationale` whose `evidence_refs` name an observation of that prediction |
| Give a verdict that its prediction's own criterion contradicts, such as confirming "< 0.03" with 0.041 | Give the verdict the numbers support: `inconclusive` if the evidence cannot tell, and `stressed` only if the prediction said beforehand what would count as tension |
| Give other numbers than the evidence does, such as a wider uncertainty | Leave out `observed`: it is taken from the observation the verdict cites. If that holds several values, say in `observed` which one is meant |
| Predict without saying whether the outcome was known | Give `evidence_kind`: `novel_prediction`, `retrodiction` or `fit_consistency` |
| Reword a hypothesis that has been tested, or change what would refute it | Register the new wording as a hypothesis of its own, and set the old one to `revised` with `superseded_by` |
| Close or change someone else's objection | Answer it with `reply`. Whoever raised it can withdraw it, and so can a person |
| Review a verdict it gave, or one that rests on evidence it recorded, or review without saying why | Leave the review to another agent or a person. A review always comes with a `note` |
| Change what a prediction claims, or its criteria, once it has evidence | Register a new prediction with `supersedes`. The old one keeps its verdict |
| Decide a refuted prediction otherwise | Record new evidence on it first |
| Edit, unlink or remove an observation that bears on a prediction | `transition` it to `retracted` or `disputed`, and register a corrected one |
| Log a run without its outcome | `record_run`, which records the result and its observation together |
| Remove an analysis that has been run | Nothing: it stays on record |
| Declare its own observation `validated` from the start | It starts out as `preliminary` |
| Accept a finding as it is | Give its `code` and a reason to a person, who can run `episteme accept` |
| Sign with another name, or backdate a prediction | `recorded_by`, `authored_by` and `created` are filled in. Give every agent its own ID |

An agent that works through Python instead of MCP is held to the same rules with `ep.connect(agent_id="researcher-1", agent_rules=True)`.

What remains possible is not to mention a run at all. Episteme cannot see that. It can show an analysis that has no result, which is a good question for a reviewer to ask.

### Many agents at once

A few agents can share a project that is kept in files. For hundreds or thousands, keep the record in a database: `episteme move sqlite` if they all run on one computer, `episteme move 'postgresql://...'` if they do not. [Where the record is kept](docs/storage.md) says how far each goes. Nothing changes for the agents. What to know when you deploy them:

- **One server for each agent, each with its own `--agent-id`.** The servers share nothing but the database, so they can run anywhere that reaches it.
- **Let IDs be made from the words**, or let agents choose telling ones. Two entries never get the same one.
- **Most collisions sort themselves out.** If someone else saved in the meantime, the change is checked again on top of theirs and then saved. Only a change to the very thing that someone else has just changed comes back as a `conflict`. The agent should read it again, and decide whether it still wants the change.
- **Let agents `search` before they register**, and look at what is `similar` afterwards. With so many at work, someone may have had the same idea. Dead ends turn up there too.
- **Allow enough connections.** A server holds one only while it reads or saves, and for half a second after. With PostgreSQL, set `max_connections` to about a tenth of the number of agents if each does something every ten seconds, and never below 100. If they run out, calls wait up to a minute for a free one.

Episteme does not start agents, or tell them what to work on. That is up to you, or to whatever runs them.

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
| Which verdicts has nobody else looked at? | `status`, awaiting review |
| What does a verdict rest on? | `evidence` for the prediction, or for several at once |
| Does a verdict contradict the numbers? | `validate`: "outside the predicted", "combined uncertainties apart", or "says otherwise" |
| Does someone object to a verdict, or to anything else? | `status`, open objections, and `evidence` for one hypothesis |
| Did someone who checked a verdict get another value? | `validate`: "but found" |
| Was a hypothesis reworded after it was tested? | `validate`: "Reworded after", or "has not been tested since" for one that took its place |
| What is taken on trust? | `evidence`: "load-bearing, and untested" |
| Was a prediction reworded, or made, once the outcome was known? | `validate`: "Changed after its evidence was in", "registered after" |
| Was some of the evidence left out? | `validate`: "does not mention other evidence", "Evidence was taken away" |
| Was a refutation followed up? | `validate`: "everything it follows from is still upheld" |
| Has the evidence changed since the decision? | `validate`: evidence differs from what the rationale cites |
| Which results are stale? | `validate`: "Analysis result is stale", or "has changed since it gave the result" |
| Which analyses were never reported on? | `list` with `resource: "analysis"` and `only: ["id", "last_result"]` |
| What would fall if this prediction were refuted? | `query` with `refutation_impact` |
| What did this say before, and who changed it? | `history` with the entity's ID |
| Has the record been altered? | `validate`, findings whose source is `transactions.jsonl` or `graph.json` |

A verdict waits for someone else to look at it, unless it is `inconclusive`. Those given by whoever recorded all of the evidence come first. A second party with its own ID reviews it: they agree, or they object and say why.

```python
import episteme as ep

with ep.connect(agent_id="researcher-1") as researcher:
    researcher.register_hypothesis("H-001", "Catalyst X increases yield")
    researcher.register_prediction(
        "P-001", "yield", "between 0.12 and 0.18", hypothesis_ids=["H-001"],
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
    assert "awaits review" in result.message

with ep.connect(agent_id="reviewer-1") as reviewer:
    reviewer.review("P-001", agree=True, note="Recomputed from the raw data, and I agree")
    assert [review.agrees for review in reviewer.list_reviews().data] == [True]
```

Each review is kept as an entry of its own, so a later one never takes the place of an earlier one. An objection stays open, and shows in `status`, until whoever raised it withdraws it, or the verdict changes. Whoever it concerns can answer it, but not close it. Hypotheses, assumptions and discoveries can be objected to as well. `get` and `list` give the `state` of each: open, answered, settled or withdrawn.

```python
with ep.connect(agent_id="reviewer-1") as reviewer:
    reviewer.review("H-001", agree=False, note="Yield of what? Say which product is meant")

with ep.connect(agent_id="researcher-1") as researcher:
    researcher.reply_to_review("R-H-001", "Of the ester. The hypothesis is only about that one")

with ep.connect(agent_id="reviewer-1") as reviewer:
    reviewer.withdraw_review("R-H-001")
```

A person goes through the verdicts that are waiting with `episteme review`, which shows each claim next to what was observed, the reason given and the evidence behind it. Over MCP, `list` with `section: "awaiting_review"` has their IDs, `evidence` shows the same for as many of them as it is given, and `review` says what the reviewer makes of one. To send many reviews at once, `apply` takes `review` as a verb. The reviewer needs a server with the writing tools.

A reviewer who has checked the result gives the value they got as `found`. If it is not the one the verdict goes by, `validate` points it out, even if they agree: a doubt in the note of an agreement is easily overlooked.

A review belongs to the verdict as it was. If the verdict, the claim or the evidence changes afterwards, the review no longer counts. Where there is no second party, a person can accept the finding and say so: `episteme accept CODE --reason "..."`. Which findings were accepted, and why, is itself something to review: `list` with `resource: "acceptance"`.

The same check without an agent, in continuous integration or a scheduled job:

```bash
episteme validate --json   # exit code 1 if anything is CRITICAL
```

---

## Pattern 2: Competing Investigators

Several agents defend rival hypotheses in one graph. Each has its own ID and registers its own hypotheses, predictions and runs. The graph is the referee for one question in particular: when several results support a hypothesis, are they really separate evidence?

Predictions that share a derivation or a data source belong to one independence group. As soon as predictions from two groups bear on the same hypothesis, a pairwise separation has to say why the groups are independent. Without it, the write is blocked. If the same reason holds for more groups, one separation covers them all: name them in `others`.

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
| **Supersede** | A better version exists | `register` a prediction with `supersedes` set to the old one. For a hypothesis, register the new one and set the old one to `revised`, with `superseded_by` | The old prediction moves to `superseded`, unless it was refuted: that verdict stands. The chain stays traceable |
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
| Confirming your own results | `status` lists the verdict as awaiting review until someone else has looked at it. Nobody can review their own |
| Ignoring an objection | It stays open in `status` and `validate` until whoever raised it withdraws it, or what it is about changes |
| Confirming what the numbers contradict | WARNING that shows the claim and what was observed. Refused for agents |
| Rewording a prediction to fit its evidence, or a hypothesis once it was tested | WARNING with the old wording. Refused for agents |
| Dropping an inconvenient observation | WARNING that names it. Refused for agents |
| Waving a finding through | The acceptance keeps the reason and who gave it. CRITICAL findings cannot be accepted. Refused for agents |
| Counting the same evidence twice | Blocked, unless a pairwise separation gives a reason that others can judge. WARNING if both sides rest on the same observation |
| Passing off a fit as a successful prediction | `evidence` lists it under `fitted`, not `confirmed` |

One thing is beyond the reach of these checks: someone who rewrites both the log, from the altered entry on, and the graph to match. Keeping the latest entry's hash somewhere else closes that gap. Committing the project's data folder to git does it in passing.

An agent with access to the files, or to the database's password, could go around the gateway and edit the record. That is noticed, but not prevented. To prevent it, run the agent where it reaches only the MCP server. With a database, `validate` over MCP reads the findings that were saved along with the record; `episteme validate` is what goes through the record and its log, so run that from time to time.

An agent cannot settle such a difference, or merge branches, over MCP: `episteme reconcile` and `episteme merge` are commands for a person.
