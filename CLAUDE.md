# Working on Episteme

Episteme keeps the record of a research project: ideas, tests, evidence, conclusions, and how each came about. People and AI agents write to the same record, and it has to be one they can trust.

## Stay in scope

Check every new idea against these before planning it. If it breaks one, say so and ask.

- **It records, it doesn't run.** No running of experiments, scheduling, or tracking of runs in detail. Git keeps the code, an experiment tracker the runs.
- **It doesn't manage agents.** No roles, task lists or orchestration. Whoever uses it decides that.
- **It doesn't judge methods.** It checks that the record is consistent, not that the science is good.
- **It fits any kind of research.** Nothing that only one field or one kind of agent needs.
- **It scales.** Hundreds of thousands of records and thousands of agents, through the storage ports. No feature may need the whole graph for a small change.

A new kind of entry, field, check or tool has to earn its place, since everyone who uses Episteme has to read past it. Ask in this order:

1. Can something that is already there do this, perhaps with a better message or default?
2. Did real use show the need, more than once?
3. What can be removed in return?

## Architecture

The rules are in `TRACKER.md` under "Architecture Rules". Read them before changing anything in `src/`. Imports go only in these directions:

| Layer | May import | What it is for |
|---|---|---|
| `epistemic/` | nothing else in Episteme | The kernel: model, graph, checks, ports. Pure: no files, network or clock |
| `controlplane/` | `epistemic` | The Gateway, the only way to change the record |
| `adapters/` | `epistemic` | Storage and other implementations of the ports |
| `views/` | `epistemic` | Reports. Read only |
| `client/` | `controlplane`, `adapters`, `epistemic` | The Python API. No rules of its own |
| `interfaces/` | all of them | CLI and MCP. They parse, call and format |

- `config.py` may be used by `client/` and `interfaces/` only.
- What two interfaces need goes into a lower layer. What needs a file or a database goes behind a port.
- `epistemic/graph.py` treats every kind of record alike. What holds for one kind only goes into `epistemic/_rules.py`.
- What only reads the graph asks for a `GraphReader`, not an `EpistemicGraphPort`.
- `controlplane/gateway.py` is large already. Put new logic in a module of its own that it calls.

## Changes

- Run `pytest`. The PostgreSQL tests are skipped unless `EPISTEME_TEST_POSTGRES` holds a connection URL. Run them too before a merge to `main` that touches storage.
- A check declares what it reads with `@reads(...)`. If a change alters what the checks find, raise `CHECKS` in `epistemic/overview.py`.
- Records written by a released version must still open, and mean the same. `tests/stored/` holds some, and a field added to a record within a record is marked `IF_GIVEN`.
- A finding is accepted word for word. Changing the text of a WARNING opens it again for everyone who accepted it, so do that only if it says something else.
- The examples in the documentation are run as tests. Update them with the behaviour.
- Docstrings are short and plain. Tests are named after the behaviour they show. No em dashes.
