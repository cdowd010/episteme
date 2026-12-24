"""Many agents at work on one large record at once, and how long each waits.

    python benchmarks/many_agents.py postgresql://user:password@host/database

fills an empty database with a record of about 300,000 entries, unless it has
one already, and then lets 2,000 simulated agents work on it for half a
minute. Each does what an agent on the MCP server does: it connects, makes one
change or asks one question, and thinks before the next. Whatever it registers
is compared with what is there already, as the server does. At the end it checks
that everything that was reported as saved is there, exactly once.

The agents are threads in a few processes on this computer, so their own work
counts against it as well. Python runs one thread of a process at a time, so
searches and reports, which take longer, are left to other processes: every
real agent has its own. With many agents, ``--processes 30`` keeps them from
holding each other up. Use a database that holds nothing else you need.
"""
from __future__ import annotations

import argparse
from collections import Counter
import datetime
import json
import multiprocessing
import os
from pathlib import Path
import random
import sys
import threading
import time

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

import episteme as ep
from episteme.adapters.storage import open_storage
from episteme.adapters.transaction_log import chained, made_entry
from episteme.controlplane.similar import similar
from episteme.epistemic.codec import entity_to_dict
from episteme.epistemic.graph import EpistemicGraph
from episteme.epistemic.history import GENESIS, graph_state
from episteme.epistemic.model import (
    Analysis, Assumption, Hypothesis, Objective, Observation, Parameter, Prediction,
)
from episteme.epistemic.types import AssumptionType, ObjectiveKind
from episteme.views.brief import brief

SHARES = {
    "parameter": 0.01, "assumption": 0.05, "analysis": 0.02, "objective": 0.003,
    "hypothesis": 0.133, "prediction": 0.284, "observation": 0.5,
}


WORDS = (
    "yield catalyst pressure solvent anneal lattice spacing threshold cooling rate humidity "
    "surface tension grain boundary drift noise sensor substrate coating thickness"
).split()

CHANGES = ("register", "edit")
READERS = 3
ATTEMPTS = 10


def storage(url: str):
    return open_storage(url, Path("."), Path("."))


def records_in(head) -> int:
    """Count the records, leaving out the to-do lists counted along with them."""
    return sum(number for name, number in head.counts.items() if not name.startswith("~"))


# ── A large record ────────────────────────────────────────────────


def large_graph(size: int) -> EpistemicGraph:
    """Make a graph in which a few assumptions and parameters are used by thousands."""
    chance = random.Random(1)
    count = {resource: max(4, int(size * share)) for resource, share in SHARES.items()}
    day = datetime.date(2026, 1, 1)

    def much_used(resource: str, below: int | None = None) -> int:
        return int((below or count[resource]) * chance.random() ** 3)

    def any_of(resource: str) -> int:
        return chance.randrange(count[resource])

    parameters = {
        f"PAR-{i}": Parameter(f"PAR-{i}", f"parameter {i}", i) for i in range(count["parameter"])
    }
    assumptions = {f"A-{i}": Assumption(
        f"A-{i}", f"assumption {i} about the instrument", AssumptionType.EMPIRICAL,
        falsifiable_consequence="a calibration run would show it",
        depends_on={f"A-{much_used('assumption', i)}"} if i % 3 == 2 else set(),
    ) for i in range(count["assumption"])}
    objectives = {
        f"OB-{i}": Objective(f"OB-{i}", f"goal {i}", ObjectiveKind.GOAL)
        for i in range(count["objective"])
    }
    analyses, hypotheses, predictions, observations = {}, {}, {}, {}
    for i in range(count["analysis"]):
        uses = {f"PAR-{much_used('parameter')}", f"PAR-{any_of('parameter')}"}
        analyses[f"AN-{i}"] = Analysis(f"AN-{i}", path=f"fit_{i}.py", uses_parameters=uses)
        for each in uses:
            parameters[each].used_in_analyses.add(f"AN-{i}")
    for i in range(count["hypothesis"]):
        uses = {f"A-{much_used('assumption')}", f"A-{any_of('assumption')}"}
        covered = {f"AN-{any_of('analysis')}"} if i % 4 == 0 else set()
        goals = {f"OB-{any_of('objective')}"}
        hypotheses[f"H-{i}"] = Hypothesis(
            f"H-{i}", f"hypothesis {i}: the effect is larger than expected",
            assumptions=uses, analyses=covered, objectives=goals,
            depends_on={f"H-{chance.randrange(max(0, i - 200), i)}"} if i % 5 else set(),
        )
        for each in uses:
            assumptions[each].used_in_hypotheses.add(f"H-{i}")
        for each in covered:
            analyses[each].hypotheses_covered.add(f"H-{i}")
        for each in goals:
            objectives[each].motivates_hypotheses.add(f"H-{i}")
    for i in range(count["prediction"]):
        tests = {f"A-{any_of('assumption')}"} if i % 3 == 0 else set()
        predictions[f"P-{i}"] = Prediction(
            f"P-{i}", f"yield {i}", 1.0, hypothesis_ids={f"H-{any_of('hypothesis')}"},
            tests_assumptions=tests, sequence=i + 1, created=day, predicted_uncertainty=0.1,
        )
        for each in tests:
            assumptions[each].tested_by.add(f"P-{i}")
    for i in range(count["observation"]):
        on = f"P-{any_of('prediction')}"
        observations[f"O-{i}"] = Observation(
            f"O-{i}", f"run {i}", 1.0, day, predictions={on}, sequence=len(predictions) + i + 1,
        )
        predictions[on].observations.add(f"O-{i}")
    return EpistemicGraph(
        version=1, parameters=parameters, assumptions=assumptions, objectives=objectives,
        analyses=analyses, hypotheses=hypotheses, predictions=predictions,
        observations=observations,
    )


def log_of(graph: EpistemicGraph):
    """Yield the lines of a log in which each record was registered once."""
    previous = GENESIS
    for key, fields in graph_state(graph).items():
        resource, _, identifier = key.partition("/")
        entry = chained(made_entry(
            f"register_{resource}", identifier, resource, agent_id="seed",
            changes={key: [None, fields]},
        ), previous)
        previous = entry["entry_hash"]
        yield json.dumps(entry)


# ── The agents ────────────────────────────────────────────────────


class Agent:
    """One simulated agent, with a hypothesis of its own to work on."""

    def __init__(self, repo, name: str, sizes: dict[str, int], seed: int) -> None:
        self.repo = repo
        self.name = name
        self.chance = random.Random(seed)
        self.hypothesis = f"H-{self.chance.randrange(sizes['hypothesis'])}"
        self.prediction = f"P-{self.chance.randrange(sizes['prediction'])}"
        self.shared = int(sizes["assumption"] * self.chance.random() ** 3)
        self.made = 0

    def step(self) -> str:
        """Do one thing, and return what it was.

        As on the MCP server, it is done again if someone else was given the
        same ID at the same moment.
        """
        chance = self.chance.getstate()
        for _ in range(ATTEMPTS - 1):
            try:
                return self.attempt()
            except ep.SaveConflictError as exc:
                if not exc.name_taken:
                    raise
                self.chance.setstate(chance)
        return self.attempt()

    def attempt(self) -> str:
        client = ep.connect(repo=self.repo, agent_id=self.name)
        move, self.made = self.chance.random(), self.made + 1
        about = " ".join(self.chance.sample(WORDS, 3))
        if move < 0.40:
            client.register_observation(
                None, f"{about}, run {self.made}", 1.0, predictions=[self.prediction],
                date="2026-02-01",
            )
            return "register an observation"
        if move < 0.60:
            made = client.register_prediction(
                None, about, 1.0, hypothesis_ids=[self.hypothesis], predicted_uncertainty=0.1,
                evidence_kind="novel_prediction",
            ).data
            self.prediction = made.id
            similar(client.gateway.graph, "prediction", entity_to_dict(made))
            return "register a prediction"
        if move < 0.70:
            made = client.register_hypothesis(
                None, f"a refinement of {about}", assumptions=[f"A-{self.shared}"],
                depends_on=[self.hypothesis],
            ).data
            self.hypothesis = made.id
            similar(client.gateway.graph, "hypothesis", entity_to_dict(made))
            return "register a hypothesis"
        if move < 0.80:
            client.set_hypothesis(self.hypothesis, notes=f"{self.name}, step {self.made}")
            return "edit a hypothesis"
        client.get_prediction(self.prediction)
        client.get_hypothesis(self.hypothesis)
        return "look something up"


def look_around(url, seed, every, start, stop, results) -> None:
    """Search, and now and then ask where things stand, for many agents in turn."""
    repo, chance, waited = storage(url), random.Random(seed), []
    time.sleep(max(0, start - time.time()))
    while (began := time.time()) < stop:
        client = ep.connect(repo=repo)
        if chance.random() < 2 / 3:
            client.search(f"hypothesis {chance.randrange(1000)}")
            waited.append(("search", time.time() - began))
        else:
            brief(client.gateway.graph, client.validate(), client.history(limit=5).data)
            waited.append(("ask where things stand", time.time() - began))
        time.sleep(max(0, min(chance.expovariate(1 / every), stop - time.time())))
    results.put((waited, Counter(), 0, 0))


def work(url, numbers, sizes, every, start, stop, results) -> None:
    """Run some of the agents in this process, each in a thread."""
    from episteme.controlplane.gateway import Gateway

    replays, rebase = [], Gateway.rebase
    Gateway.rebase = lambda self, graph: replays.append(1) or rebase(self, graph)
    waited, failed = [], Counter()
    repo = storage(url)

    def live(number: int) -> None:
        agent = Agent(repo, f"agent-{number}", sizes, number)
        time.sleep(max(0, start - time.time()) + agent.chance.uniform(0, every))
        while (began := time.time()) < stop:
            try:
                waited.append((agent.step(), time.time() - began))
            except Exception as exc:
                failed[f"{type(exc).__name__}: {str(exc)[:160]}"] += 1
            pause = agent.chance.expovariate(1 / every) if every else 0
            time.sleep(max(0, min(pause, stop - time.time())))

    threads = [threading.Thread(target=live, args=(number,), daemon=True) for number in numbers]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(max(0, stop + 60 - time.time()))
    results.put((waited, failed, len(replays), sum(thread.is_alive() for thread in threads)))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.partition("\n")[0])
    parser.add_argument("url", help="the storage setting, such as postgresql://...")
    parser.add_argument("--records", type=int, default=300_000)
    parser.add_argument("--agents", type=int, default=2_000)
    parser.add_argument("--every", type=float, default=10, help="seconds an agent thinks, on average")
    parser.add_argument("--seconds", type=float, default=30)
    parser.add_argument("--processes", type=int, default=max(2, (os.cpu_count() or 4) - 3))
    given = parser.parse_args()

    repo = storage(given.url)
    if not len(repo.load().hypotheses):
        graph = large_graph(given.records)
        repo.fill(graph, log_of(graph))
    before = repo.head()
    sizes = {resource: max(4, int(given.records * share)) for resource, share in SHARES.items()}
    print(f"{records_in(before):,} records, {given.agents:,} agents, "
          f"one step every {given.every:g} s each")

    start = time.time() + 2 + given.agents / 2000
    results = multiprocessing.Queue()
    processes = [multiprocessing.Process(target=work, args=(
        given.url, range(n, given.agents, given.processes), sizes, given.every,
        start, start + given.seconds, results,
    )) for n in range(given.processes)] + [multiprocessing.Process(target=look_around, args=(
        # Three steps in a hundred, on top of the others.
        given.url, n, READERS * max(given.every, 0.01) / given.agents / 0.03,
        start, start + given.seconds, results,
    )) for n in range(READERS)]
    for process in processes:
        process.start()
    waited, failed, replays, stuck = [], Counter(), 0, 0
    for _ in processes:
        some, errors, again, alive = results.get()
        waited += some
        failed += errors
        replays += again
        stuck += alive
    for process in processes:
        process.join()

    after = repo.head()
    saves = [(what, seconds) for what, seconds in waited if what.startswith(CHANGES)]
    print(f"{len(waited) / given.seconds:,.0f} steps and {len(saves) / given.seconds:,.0f} saves "
          f"a second; {replays} had to start over, {sum(failed.values())} failed, {stuck} stuck")
    for reason, times in failed.most_common(5):
        print(f"  {times} x {reason}")
    print(f"{'':26}{'steps':>7}{'median':>10}{'95 %':>10}{'99 %':>10}{'worst':>10}")
    for what in sorted({what for what, _ in waited}):
        seconds = sorted(s for each, s in waited if each == what)
        marks = [seconds[int(len(seconds) * share)] for share in (0.5, 0.95, 0.99)] + [seconds[-1]]
        print(f"{what:26}{len(seconds):>7}" + "".join(f"{s * 1000:>7.0f} ms" for s in marks))

    registered = sum(what.startswith("register") for what, _ in waited)
    there = records_in(after) - records_in(before)
    logged = after.logged - before.logged
    complete = there == registered and logged == len(saves)
    print(f"reported as registered: {registered}, stored: {there}; "
          f"saves: {len(saves)}, in the log: {logged}: {'complete' if complete else 'NOT COMPLETE'}")


if __name__ == "__main__":
    main()
