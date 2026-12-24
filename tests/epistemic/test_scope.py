"""Checking only what a change can reach finds what checking everything does."""
from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from dataclasses import astuple, fields
import random

import pytest

from episteme.epistemic import evidence, links
from episteme.epistemic.codec import COLLECTIONS, content_hash, reference_fields
from episteme.epistemic.graph import EpistemicGraph
from episteme.epistemic.history import changes_between
from episteme.epistemic.invariants import VALIDATORS, check_change, validate_all
from episteme.epistemic.overview import CHECKS, LISTS, differences, notes
from episteme.epistemic.links import BACKLINKS, ids_in, outgoing, parse, reverse, walk
from episteme.epistemic.scope import affected, changed

from ._graphs import changes_to, random_change, random_graph

ALL = (*VALIDATORS, *LISTS.values())
GRAPHS = range(24)
CHANGES = range(120)


def _everything(graph) -> dict[str, set[str]]:
    return {resource: set(getattr(graph, attr)) for resource, attr in COLLECTIONS.items()}


def _counted(findings) -> Counter:
    return Counter(astuple(finding) for finding in findings)


def _name(check) -> str:
    return check.__name__.removeprefix("validate_")


@pytest.fixture(scope="module")
def graphs():
    return {seed: random_graph(seed) for seed in GRAPHS}


def test_the_number_of_the_checks_goes_up_when_they_find_something_else(graphs):
    """If this fails, raise ``overview.CHECKS`` and put it here with the new digest.

    Databases then have their notes made anew by the new version.
    """
    found = [sorted(map(astuple, notes(graph))) for graph in graphs.values()]
    assert (CHECKS, content_hash(found)[:12]) == (1, "987924b32e4a")


@pytest.mark.parametrize("seed", CHANGES[:40])
def test_notes_kept_up_to_date_are_those_made_anew(graphs, seed):
    before = graphs[seed % len(GRAPHS)]
    after = random_change(before, seed)
    gone, new = differences(before, after)
    assert notes(before) - gone | new == notes(after)


def test_every_check_says_what_it_reads():
    for check in ALL:
        assert hasattr(check, "reads"), _name(check)
        for resource, paths in check.reads.items():
            assert resource in COLLECTIONS, (_name(check), resource)
            for path in paths:
                parse(path)


def test_the_random_graphs_give_every_check_something_to_find(graphs):
    quiet = {_name(check) for check in ALL}
    for graph in graphs.values():
        quiet -= {_name(check) for check in ALL if check(graph)}
    assert not quiet


def test_the_random_graphs_keep_links_in_step_at_both_ends(graphs):
    for seed, graph in graphs.items():
        for changed_graph in (graph, random_change(graph, seed)):
            for owner, forward, target, backward in BACKLINKS:
                owners = getattr(changed_graph, COLLECTIONS[owner])
                targets = getattr(changed_graph, COLLECTIONS[target])
                there = {(o, t) for o, e in owners.items() for t in ids_in(getattr(e, forward)) if t in targets}
                back = {(o, t) for t, e in targets.items() for o in ids_in(getattr(e, backward)) if o in owners}
                assert there == back, (seed, forward, backward)


@pytest.mark.parametrize("seed", GRAPHS)
def test_a_check_given_every_record_finds_what_it_finds_unscoped(graphs, seed):
    graph = graphs[seed]
    everything = _everything(graph)
    for check in ALL:
        assert _counted(check(graph, everything)) == _counted(check(graph)), _name(check)


@pytest.mark.parametrize("seed", GRAPHS)
def test_findings_on_records_checked_apart_add_up(graphs, seed):
    graph = graphs[seed]
    chance = random.Random(seed)
    one: dict[str, set[str]] = {}
    other: dict[str, set[str]] = {}
    for resource, ids in _everything(graph).items():
        for identifier in ids:
            (one if chance.random() < 0.5 else other).setdefault(resource, set()).add(identifier)
    both = _everything(graph)
    for check in ALL:
        assert _counted(check(graph, one)) + _counted(check(graph, other)) == _counted(check(graph, both)), \
            _name(check)


def test_records_out_of_the_graph_are_skipped(graphs):
    graph = graphs[0]
    assert validate_all(graph, {"prediction": {"P-nowhere"}, "hypothesis": {"H-nowhere"}}) == []


@pytest.mark.parametrize("seed", CHANGES)
def test_a_change_alters_findings_only_where_it_reaches(graphs, seed):
    before = graphs[seed % len(GRAPHS)]
    after = random_change(before, seed)
    records = changed(before, after)
    walked: dict = {}
    for check in ALL:
        scope = affected(check, before, after, records, walked)
        assert _counted(check(after)) + _counted(check(before, scope)) \
            == _counted(check(before)) + _counted(check(after, scope)), _name(check)


def _near(graph, ref) -> set:
    """Return the records one link away from a record, in either direction."""
    resource, identifier = ref
    found = {(owner, owner_id) for owner, owner_id, _ in graph.referrers(resource, identifier)}
    entity = getattr(graph, COLLECTIONS[resource]).get(identifier)
    if entity is not None:
        for name, target in reference_fields(resource).items():
            found |= {(target, other) for other in ids_in(getattr(entity, name))}
        found |= {(kind, other) for _, kind, other in outgoing(resource, entity)}
    return found


def _missed(check, before, chance) -> tuple | None:
    """Change records near some a check reports on; return one whose change it missed.

    Records one link away are changed first, then some two links away. Which
    are near is found by following every link, whatever the check declares.
    """
    found = _counted(check(before))
    flagged = {str(part).rpartition("/")[2] for finding in found for part in finding}
    starts = []
    for resource in check.reads:
        records = sorted(getattr(before, COLLECTIONS[resource]))
        starts += [(resource, r) for r in records if r in flagged][:3]
        starts += [(resource, r) for r in chance.sample(records, min(2, len(records)))]
    close = set(starts) | {other for ref in starts for other in _near(before, ref)}
    further = {other for ref in close for other in _near(before, ref)} - close
    picked = chance.sample(sorted(close), min(16, len(close))) + chance.sample(sorted(further), min(8, len(further)))
    for ref in picked:
        for after in changes_to(before, ref, chance):
            scope = affected(check, before, after, changed(before, after))
            if _counted(check(after)) + _counted(check(before, scope)) != found + _counted(check(after, scope)):
                return ref, after
    return None


@pytest.fixture(scope="module")
def small_graphs():
    return [random_graph(seed, size=4) for seed in range(8)]


@pytest.mark.parametrize("check", ALL, ids=_name)
def test_a_change_to_anything_near_a_finding_is_checked_again(small_graphs, check):
    chance = random.Random(_name(check))
    for before in small_graphs:
        assert _missed(check, before, chance) is None


@pytest.mark.parametrize("seed", CHANGES[:40])
def test_findings_of_a_change_are_what_it_alters(graphs, seed):
    before = graphs[seed % len(GRAPHS)]
    after = random_change(before, seed)
    was, now = check_change(before, after)
    assert _counted(validate_all(after)) + _counted(was) == _counted(validate_all(before)) + _counted(now)


class _Watched(Mapping):
    """A collection whose records note which of their fields are read."""

    def __init__(self, resource, records, read):
        self._resource, self._records, self._read = resource, records, read

    def __getitem__(self, key):
        entity = self._records[key]
        noted, names = self._read.setdefault((self._resource, key), set()), {f.name for f in fields(entity)}

        class Noting(type(entity)):
            def __getattribute__(self, name):
                if name in names:
                    noted.add(name)
                return super().__getattribute__(name)

        # What of a piece of evidence is hashed is looked up by its type.
        if type(entity) in evidence._EVIDENTIAL_FIELDS:
            evidence._EVIDENTIAL_FIELDS[Noting] = evidence._EVIDENTIAL_FIELDS[type(entity)]
        copied = object.__new__(Noting)
        copied.__dict__.update(entity.__dict__)
        return copied

    def __iter__(self):
        raise AssertionError("A check given records to look at went through a whole collection")

    def __len__(self):
        return len(self._records)

    def next_id(self, prefix, taken):
        raise NotImplementedError

    def likely(self, pieces):
        raise NotImplementedError

    def saying(self, words):
        raise NotImplementedError

    def expect(self, identifier):
        pass

    def referrers(self, target):
        return self._records.referrers(target)


@pytest.mark.parametrize("seed", GRAPHS)
def test_a_check_reads_only_what_it_says(graphs, seed, monkeypatch):
    graph, read = graphs[seed], {}

    def noting(graph, ref, step):
        found = follow(graph, ref, step)
        for other in found if step.backward else ():
            read.setdefault(other, set()).add(step.field)
        return found

    follow = links.follow
    monkeypatch.setattr(links, "follow", noting)
    monkeypatch.setattr(evidence, "_EVIDENTIAL_FIELDS", dict(evidence._EVIDENTIAL_FIELDS))
    watched = EpistemicGraph(**{
        attr: _Watched(resource, getattr(graph, attr), read) for resource, attr in COLLECTIONS.items()
    })
    for check in ALL:
        for resource, paths in check.reads.items():
            for identifier in getattr(graph, COLLECTIONS[resource]):
                read.clear()
                check(watched, {resource: {identifier}})
                noted = {ref: set(names) for ref, names in read.items()}
                for ref, names in _undeclared(graph, (resource, identifier), paths, noted):
                    pytest.fail(f"{_name(check)} on {identifier} reads {sorted(names)} of {ref}")


def _undeclared(graph, start, paths, read):
    """Yield what was read of which records, past what the paths from a record say."""
    for path in ("", *paths) if not any(p.startswith(":") for p in paths) else paths:
        steps = parse(path)
        for number, point in enumerate(reverse(path, start[0])):
            for ref in walk(graph, (start,), steps[:number]):
                if ref in read:
                    read[ref] = set() if point.fields is None else read[ref] - point.fields
    yield from ((ref, names - {"id"}) for ref, names in read.items() if names - {"id"})


def test_nothing_changed_needs_no_checking(graphs):
    graph = graphs[1]
    assert changed(graph, graph) == set()
    assert check_change(graph, graph) == ([], [])


@pytest.mark.parametrize("seed", CHANGES[:40])
def test_the_records_found_changed_are_those_that_differ(graphs, seed):
    before = graphs[seed % len(GRAPHS)]
    after = random_change(before, seed)
    differ = {
        (resource, identifier)
        for resource, attr in COLLECTIONS.items()
        for identifier in {*getattr(before, attr), *getattr(after, attr)}
        if getattr(before, attr).get(identifier) != getattr(after, attr).get(identifier)
    }
    assert differ <= changed(before, after)
    reloaded = EpistemicGraph(**{attr: dict(getattr(before, attr)) for attr in COLLECTIONS.values()})
    assert {ref for ref in changed(reloaded, after)} >= differ


@pytest.mark.parametrize("seed", CHANGES[:40])
def test_the_changes_between_graphs_do_not_depend_on_what_they_share(graphs, seed):
    before = graphs[seed % len(GRAPHS)]
    after = random_change(before, seed)
    rebuilt = EpistemicGraph(**{attr: dict(getattr(before, attr)) for attr in COLLECTIONS.values()})
    assert changes_between(before, after) == changes_between(rebuilt, after)
