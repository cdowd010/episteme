# Where the record is kept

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

Use these rather than change the setting by hand, which leaves the record behind. Episteme then says so instead of starting an empty one.

`${NAME}` is read from an environment variable, so that no password ends up in git. Everything else stays as it is: the client, the command line and the MCP server do the same on each of them, down to the checks and the log. The files or the database you moved from stay where they are, and are no longer used. A record on a PostgreSQL server is no longer part of what you commit, so back up that database as you would any other.

In a database, a save writes only what changed, and checks only what the change can affect. Agents that work on different things do not get in each other's way. Those that change the same thing at the same time are told so, and nothing is lost. The findings are kept up to date with each save, so `status` and `client.validate()` read them instead of going through everything. `episteme validate` does go through everything, the log included, as does `client.validate(thorough=True)`.

## How far it goes

Measured with simulated agents on a record of 300,000 entries. Each did something every ten seconds or so: four in five times a change, otherwise a lookup, a search or a status report. An M3 Pro laptop ran both the agents and the database.

| Time taken, half of them within (99 in 100 within) | PostgreSQL, 2,000 agents, version 0.3 | SQLite, 1,000 agents, version 0.4 |
|---|---|---|
| Record an observation | 7 ms (27 ms) | 2 ms (23 ms) |
| Register a prediction | 19 ms (54 ms) | 41 ms (101 ms) |
| Register a hypothesis | 21 ms (53 ms) | 27 ms (71 ms) |
| Look up an entity | 1 ms (8 ms) | 1 ms (19 ms) |
| Search everything | 32 ms (223 ms) | 51 ms (178 ms) |
| Ask for the status | 212 ms (269 ms) | 197 ms (257 ms) |

Since version 0.4, a new prediction or hypothesis is also compared with what is there already, so that the agent hears of entries that are much alike. In SQLite, that is a little over half of the time shown for them. PostgreSQL has not been measured again since.

There were about 180 saves a second in PostgreSQL. With 5,000 agents and 280 saves a second, half of the saves still took under 30 ms, and 95 in 100 under a quarter of a second. That is close to what one laptop can do when it runs the agents as well. Every run ended with a check that all that was reported as saved was there, exactly once. To measure your own server, run [`benchmarks/many_agents.py`](../benchmarks/many_agents.py).

## Other databases

Storage is an adapter behind a small interface, `GraphRepository`. A package can offer one of its own as an entry point in the group `episteme.storage`; `storage = "NAME:..."` then uses it.
