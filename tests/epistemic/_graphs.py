"""Random graphs with a little of everything, and random changes to them.

For tests that have to hold for any graph: each kind of record, link and
status turns up, in combinations nobody would think to write by hand.
"""
from __future__ import annotations

from collections.abc import Iterator
from dataclasses import fields, replace
from datetime import date
from enum import Enum
import random
from typing import get_type_hints

from episteme.epistemic.codec import COLLECTIONS, reference_fields
from episteme.epistemic.errors import EpistemicError
from episteme.epistemic.evidence import pin_evidence
from episteme.epistemic.graph import EpistemicGraph
from episteme.epistemic.links import BACKLINKS
from episteme.epistemic.model import (
    AdjudicationRationale, Analysis, Assumption, DeadEnd, Discovery, Experiment, Hypothesis,
    IndependenceGroup, Objective, Observation, PairwiseSeparation, Parameter, Prediction, Review,
)
from episteme.epistemic.types import (
    AssumptionStatus, AssumptionType, ConfidenceTier, Criticality, DeadEndStatus, DiscoveryStatus,
    EvidenceKind, ExperimentStatus, HypothesisCategory, HypothesisStatus, HypothesisType,
    MeasurementRegime, ObjectiveKind, ObjectiveStatus, ObservationStatus, PredictionStatus,
)

PEOPLE = ("ana", "bot-1", "bot-2")


class _Maker:
    def __init__(self, seed: int, size: int) -> None:
        self.chance = random.Random(seed)
        self.size = size
        self.graph = EpistemicGraph()
        self.calm = seed % 3 == 0

    def some(self, attr: str, most: int = 3, *, extra: tuple[str, ...] = ()) -> set[str]:
        pool = [*getattr(self.graph, attr), *extra]
        return set(self.chance.sample(pool, self.chance.randint(0, min(most, len(pool))))) if pool else set()

    def one(self, attr: str, none: float = 0.4):
        pool = list(getattr(self.graph, attr))
        return None if not pool or self.chance.random() < none else self.chance.choice(pool)

    def pick(self, enum):
        members = list(enum)
        if self.calm and "status" in enum.__name__.lower() and self.chance.random() < 0.8:
            return members[0] if enum is not PredictionStatus else PredictionStatus.PENDING
        return self.chance.choice(members)

    def maybe(self, value, chance: float = 0.5):
        return value if self.chance.random() < chance else None

    def add(self, method: str, entity) -> None:
        try:
            self.graph = getattr(self.graph, method)(entity)
        except (EpistemicError, ValueError, TypeError, KeyError):
            pass

    # ── Records ───────────────────────────────────────────────────

    def parameter(self, i: int | str) -> None:
        self.add("register_parameter", Parameter(
            id=f"PAR-{i}", name=f"p{i}", value=self.chance.random(),
            last_modified=self.maybe(date(2026, 1, self.chance.randint(1, 28))),
        ))

    def analysis(self, i: int | str) -> None:
        result = self.maybe(self.chance.random())
        self.add("register_analysis", Analysis(
            id=f"AN-{i}", uses_parameters=self.some("parameters", 2),
            last_result=result, last_result_sha=self.maybe("abc123") if result is not None else None,
            last_result_date=date(2026, 1, self.chance.randint(1, 28)) if result is not None else None,
        ))

    def assumption(self, i: int | str) -> None:
        self.add("register_assumption", Assumption(
            id=f"A-{i}", statement="a", type=self.pick(AssumptionType),
            criticality=self.pick(Criticality), status=self.pick(AssumptionStatus),
            falsifiable_consequence=self.maybe("would show"), depends_on=self.some("assumptions", 2),
        ))

    def objective(self, i: int | str) -> None:
        self.add("register_objective", Objective(
            id=f"OB-{i}", title="o", kind=self.pick(ObjectiveKind), status=self.pick(ObjectiveStatus),
            success_criteria=self.maybe("done when"),
            superseded_by=self.maybe(f"OB-{self.chance.randint(0, self.size)}", 0.2),
        ))

    def hypothesis(self, i: int | str) -> None:
        self.add("register_hypothesis", Hypothesis(
            id=f"H-{i}", statement="h", type=self.pick(HypothesisType),
            status=self.pick(HypothesisStatus), category=self.pick(HypothesisCategory),
            assumptions=self.some("assumptions"), depends_on=self.some("hypotheses", 2),
            analyses=self.some("analyses", 1), objectives=self.some("objectives", 2),
            refutation_criteria=self.maybe("refuted if"),
            superseded_by=self.maybe(f"H-{self.chance.randint(0, self.size)}", 0.2),
        ))

    def group(self, i: int | str) -> None:
        self.add("register_independence_group", IndependenceGroup(id=f"IG-{i}", label="g"))

    def separation(self, i: int | str) -> None:
        groups = list(self.graph.independence_groups)
        if len(groups) >= 2:
            a, b = self.chance.sample(groups, 2)
            self.add("add_pairwise_separation", PairwiseSeparation(
                id=f"PS-{i}", group_a=a, group_b=b, basis="different data",
                others=set(random.Random(f"others {i}").choices(groups, k=2)) if self.calm else set(),
            ))

    def prediction(self, i: int | str) -> None:
        predicted = self.chance.choice([1.0, "< 0.03", True, "between 0.1 and 0.2", 0.5])
        self.add("register_prediction", Prediction(
            id=f"P-{i}", observable="o", predicted=predicted,
            tier=self.pick(ConfidenceTier), evidence_kind=self.pick(EvidenceKind),
            measurement_regime=self.pick(MeasurementRegime),
            hypothesis_ids=self.some("hypotheses", 2), tests_assumptions=self.some("assumptions", 1),
            conditional_on=self.some("assumptions", 2), analyses=self.some("analyses", 1),
            independence_group=self.one("independence_groups"),
            supersedes=self.one("predictions", 0.8),
            free_params=self.chance.choice([0, 0, 1]),
            predicted_uncertainty=self.maybe(0.1),
            stress_criteria=self.maybe("stressed if"), refutation_criteria=self.maybe("refuted if"),
            created=self.maybe(date(2026, 1, self.chance.randint(1, 28))),
        ))

    def observation(self, i: int | str) -> None:
        self.add("register_observation", Observation(
            id=f"O-{i}", description="d", value=self.chance.choice([0.02, 0.5, 1.0, True]),
            date=date(2026, 1, self.chance.randint(1, 28)), status=self.pick(ObservationStatus),
            predictions=self.some("predictions", 2), related_hypotheses=self.some("hypotheses", 1),
            experiment=self.one("experiments", 0.6), recorded_by=self.chance.choice(PEOPLE),
            uncertainty=self.maybe(0.05),
        ))

    def experiment(self, i: int | str) -> None:
        self.add("register_experiment", Experiment(
            id=f"EX-{i}", title="e", status=self.pick(ExperimentStatus),
            predictions_tested=self.some("predictions", 2),
            replicate_of=self.one("experiments", 0.6),
        ))

    def discovery(self, i: int | str) -> None:
        self.add("register_discovery", Discovery(
            id=f"D-{i}", title="d", date=date(2026, 1, 2), summary="s", impact="i",
            status=self.pick(DiscoveryStatus), related_hypotheses=self.some("hypotheses", 1),
            related_predictions=self.some("predictions", 1),
        ))

    def dead_end(self, i: int | str) -> None:
        self.add("register_dead_end", DeadEnd(
            id=f"DE-{i}", title="t", description="d", status=self.pick(DeadEndStatus),
            related_hypotheses=self.some("hypotheses", 1), related_predictions=self.some("predictions", 1),
        ))

    def scene(self, i: int | str) -> None:
        """Refute a prediction while all it rests on still stands, and lean on what it tested."""
        aid, hid = f"A-s{i}", f"H-s{i}"
        self.add("register_assumption", Assumption(
            id=aid, statement="a", type=AssumptionType.EMPIRICAL, criticality=Criticality.HIGH,
            status=AssumptionStatus.ACTIVE, falsifiable_consequence="would show",
        ))
        self.add("register_hypothesis", Hypothesis(
            id=hid, statement="h", type=HypothesisType.FOUNDATIONAL, status=HypothesisStatus.ACTIVE,
            category=HypothesisCategory.QUANTITATIVE, assumptions={aid}, refutation_criteria="refuted if",
        ))
        for suffix, depends in (("d", set()), ("c", {f"A-s{i}d"})):
            self.add("register_assumption", Assumption(
                id=f"A-s{i}{suffix}", statement="a", type=AssumptionType.EMPIRICAL,
                criticality=Criticality.LOAD_BEARING, status=AssumptionStatus.ACTIVE, depends_on=depends,
            ))
        roles = {"t": {"tests_assumptions": {aid}}, "h": {"hypothesis_ids": {hid}},
                 "c": {"conditional_on": {aid}, "hypothesis_ids": {hid}},
                 "k": {"conditional_on": {f"A-s{i}c"}, "hypothesis_ids": {hid}}}
        for role, links in roles.items():
            self.add("register_prediction", Prediction(
                id=f"P-s{i}{role}", observable="o", predicted=1.0, tier=ConfidenceTier.CONDITIONAL,
                evidence_kind=EvidenceKind.NOVEL_PREDICTION, measurement_regime=MeasurementRegime.MEASURED,
                refutation_criteria="refuted if", **links,
            ))
        for role, status in (("t", PredictionStatus.REFUTED), ("h", PredictionStatus.REFUTED),
                             ("c", PredictionStatus.CONFIRMED), ("k", PredictionStatus.REFUTED)):
            pid = f"P-s{i}{role}"
            if pid in self.graph.predictions:
                self.add("update_prediction", replace(self.graph.predictions[pid], status=status, observed=0.5))

    def verdict(self, pid: str) -> None:
        """Judge a prediction, as someone might, citing some of its evidence."""
        pred = self.graph.predictions[pid]
        status = self.chance.choice([
            PredictionStatus.CONFIRMED, PredictionStatus.REFUTED, PredictionStatus.STRESSED,
            PredictionStatus.SUPERSEDED, PredictionStatus.NOT_YET_TESTABLE,
            PredictionStatus.INCONCLUSIVE,
        ])
        cited = sorted(self.chance.sample(sorted(pred.observations), len(pred.observations) // 2 + 1)) \
            if pred.observations else []
        rationale = self.maybe(AdjudicationRationale(
            text="because", evidence_refs=cited, authored_by=self.chance.choice(PEOPLE),
        ), 0.8)
        judged = replace(
            pred, status=status, observed=self.maybe(self.chance.choice([0.02, 0.5, 1.0])),
            observed_uncertainty=self.maybe(0.05),
            adjudication_rationale=pin_evidence(self.graph, rationale),
        )
        self.add("update_prediction", judged)
        if self.chance.random() < 0.4:
            self.review(self.chance.randint(0, 99), prediction=pid)

    def review(self, i: int, **about) -> None:
        """Say something about a verdict, or object to something else."""
        if not about:
            name, attr = self.chance.choice([
                ("prediction", "predictions"), ("hypothesis", "hypotheses"), ("assumption", "assumptions"),
                ("discovery", "discoveries"),
            ])
            about = {name: self.one(attr, 0)}
        found = self.maybe(self.chance.choice([0.02, 0.5]), 0.5) if "prediction" in about else None
        self.add("register_review", Review(
            f"R-{i}", agrees="prediction" in about and self.chance.random() < 0.5, note="looked",
            by=self.chance.choice(PEOPLE), date=date(2026, 2, 1), reply=self.maybe("no", 0.3),
            found=found, **about,
        ))


def random_graph(seed: int, size: int = 6) -> EpistemicGraph:
    """Build a graph of a few records of every kind, linked at random.

    Args:
        seed: Which graph.
        size: About how many records of each kind.
    """
    maker = _Maker(seed, size)
    for i in range(size):
        maker.parameter(i)
    for i in range(size):
        maker.analysis(i)
        maker.assumption(i)
        maker.objective(i)
    for i in range(size * 2):
        maker.hypothesis(i)
    for i in range(max(2, size // 2)):
        maker.group(i)
    for i in range(size // 2):
        maker.separation(i)
    for i in range(size * 3):
        maker.prediction(i)
    for i in range(size):
        maker.experiment(i)
    for i in range(size * 3):
        maker.observation(i)
    for pid in maker.chance.sample(sorted(maker.graph.predictions), len(maker.graph.predictions) // 2):
        maker.verdict(pid)
    for i in range(size // 2):
        maker.discovery(i)
        maker.dead_end(i)
        maker.review(100 + i)
    if maker.chance.random() < 0.3:
        maker.scene(0)
    for pid in maker.chance.sample(sorted(maker.graph.predictions), len(maker.graph.predictions) // 5):
        pred = maker.graph.predictions[pid]
        if pred.status == PredictionStatus.PENDING and maker.chance.random() < 0.5:
            maker.add("update_prediction", replace(pred, observed=0.5))
        else:
            maker.add("update_prediction", replace(pred, predicted=2.0, refutation_criteria="moved"))
    for oid in maker.chance.sample(sorted(maker.graph.observations), len(maker.graph.observations) // 8):
        maker.add("remove_observation", oid)
    for hid in maker.chance.sample(sorted(maker.graph.hypotheses), len(maker.graph.hypotheses) // 4):
        held = maker.graph.hypotheses[hid]
        maker.add("update_hypothesis", replace(held, statement="moved", assumptions=set()))
    return hand_edited(maker.graph, maker.chance) if maker.chance.random() < 0.5 else maker.graph


def hand_edited(graph: EpistemicGraph, chance: random.Random) -> EpistemicGraph:
    """Change records the way editing the stored file would, past the graph's guards.

    Links still agree at both ends where the graph keeps them so (see
    ``links.BACKLINKS``): a stored graph where they do not is reported by
    ``check_refs``, and nothing else is expected of it.
    """
    edited = graph._copy()
    for _ in range(chance.randint(1, 3)):
        if not edited.predictions:
            break
        pid = chance.choice(list(edited.predictions))
        pred = edited.predictions[pid]
        move = chance.random()
        conditional = [p for p, held in edited.predictions.items() if held.conditional_on]
        if 0.5 <= move < 0.7 and conditional:
            pid = chance.choice(conditional)
            pred = edited.predictions[pid]
        if move < 0.1:
            resource = chance.choice([r for r, attr in COLLECTIONS.items() if getattr(edited, attr)])
            _cut(edited, resource, chance.choice(list(getattr(edited, COLLECTIONS[resource]))))
        elif move < 0.2:
            for attr, name in (("predictions", "supersedes"), ("hypotheses", "superseded_by"),
                               ("objectives", "superseded_by")):
                collection = getattr(edited, attr)
                if len(collection) > 1:
                    one, other = chance.sample(list(collection), 2)
                    collection[one] = replace(collection[one], **{name: other})
        elif move < 0.3:
            edited.predictions[pid] = replace(pred, tier=ConfidenceTier.FIT_CHECK,
                                              evidence_kind=chance.choice(list(EvidenceKind)))
        elif move < 0.5:
            edited.predictions[pid] = replace(pred, tier=ConfidenceTier.FULLY_SPECIFIED, free_params=2)
        elif move < 0.7 and pred.conditional_on:
            for aid in pred.tests_assumptions - pred.conditional_on:
                if aid in edited.assumptions:
                    held = edited.assumptions[aid]
                    edited.assumptions[aid] = replace(held, tested_by=held.tested_by - {pid})
            for aid in pred.conditional_on:
                if aid in edited.assumptions:
                    held = edited.assumptions[aid]
                    edited.assumptions[aid] = replace(held, tested_by=held.tested_by | {pid})
            edited.predictions[pid] = replace(pred, tests_assumptions=set(pred.conditional_on))
        else:
            edited.predictions[pid] = replace(pred, status=chance.choice(list(PredictionStatus)))
    return edited


def _cut(graph: EpistemicGraph, resource: str, identifier: str) -> None:
    """Delete a record and the backlinks to it, leaving links from others dangling."""
    entity = getattr(graph, COLLECTIONS[resource]).pop(identifier)
    for owner, forward, target, backward in BACKLINKS:
        if owner != resource:
            continue
        linked = getattr(entity, forward)
        collection = getattr(graph, COLLECTIONS[target])
        for other in [linked] if isinstance(linked, str) else linked or ():
            if other in collection:
                held = getattr(collection[other], backward)
                collection[other] = replace(collection[other], **{backward: held - {identifier}})


def random_change(graph: EpistemicGraph, seed: int) -> EpistemicGraph:
    """Make one change, of any kind, to any record; the graph as it is if none applies.

    Args:
        graph: The graph to change.
        seed: Which change.
    """
    maker = _Maker(seed, 8)
    maker.graph = graph
    chance = maker.chance
    for _ in range(20):
        move = chance.random()
        resource = chance.choice([r for r, attr in COLLECTIONS.items() if getattr(graph, attr)] or ["prediction"])
        attr = COLLECTIONS[resource]
        if move < 0.15:
            getattr(maker, resource if resource != "independence_group" else "group",
                    maker.prediction)(chance.randint(0, 20) if chance.random() < 0.5 else chance.randint(100, 999))
        elif move < 0.25 and getattr(graph, attr):
            identifier = chance.choice(list(getattr(graph, attr)))
            try:
                maker.graph = getattr(graph, f"remove_{resource}")(identifier)
            except (EpistemicError, ValueError, KeyError, AttributeError, TypeError):
                pass
        elif move < 0.4 and graph.predictions:
            maker.verdict(chance.choice(list(graph.predictions)))
        elif move < 0.45:
            maker.graph = hand_edited(graph, chance)
        elif move < 0.65 and getattr(graph, attr) and hasattr(next(iter(getattr(graph, attr).values())), "status"):
            entity = chance.choice(list(getattr(graph, attr).values()))
            status = chance.choice(list(type(entity.status)))
            maker.graph = _with(maker, resource, replace(entity, status=status), force=True)
        elif getattr(graph, attr):
            entity = chance.choice(list(getattr(graph, attr).values()))
            maker.graph = _edited(maker, resource, entity)
        if maker.graph is not graph:
            return maker.graph
    return graph


def _edited(maker: _Maker, resource: str, entity) -> EpistemicGraph:
    """Change one field of a record to another value of its kind."""
    chance = maker.chance
    candidates = [f.name for f in fields(entity) if f.name not in (
        "id", "observations", "used_in_hypotheses", "tested_by", "hypotheses_covered",
        "motivates_hypotheses", "used_in_analyses", "member_predictions", "terms_at_evidence",
        "withdrawn_observations", "grounds", "sequence", "review", "last_result_parameters",
    )]
    name = chance.choice(candidates)
    current = getattr(entity, name)
    pools = {
        "hypothesis_ids": "hypotheses", "depends_on": COLLECTIONS[resource], "assumptions": "assumptions",
        "tests_assumptions": "assumptions", "conditional_on": "assumptions", "analyses": "analyses",
        "objectives": "objectives", "predictions": "predictions", "related_hypotheses": "hypotheses",
        "related_predictions": "predictions", "predictions_tested": "predictions",
        "uses_parameters": "parameters", "related_assumptions": "assumptions",
        "assumptions_tested": "assumptions",
    }
    if name in pools:
        value = maker.some(pools[name], 2)
    elif name in ("independence_group",):
        value = maker.one("independence_groups")
    elif name in ("supersedes",):
        value = maker.one("predictions", 0.5)
    elif name in ("superseded_by",):
        value = maker.one(COLLECTIONS[resource], 0.5)
    elif name in ("replicate_of", "experiment"):
        value = maker.one("experiments", 0.5)
    elif hasattr(current, "__class__") and current.__class__.__mro__[1].__name__ == "Enum":
        value = maker.pick(type(current))
    elif isinstance(current, bool):
        value = not current
    elif isinstance(current, (int, float)) and not isinstance(current, bool):
        value = chance.choice([0, 1, 0.02, 0.5])
    elif isinstance(current, date) or "date" in str(get_type_hints(type(entity))[name]):
        value = date(2026, 1, chance.randint(1, 28))
    elif name == "adjudication_rationale":
        value = None if current else AdjudicationRationale(text="t", evidence_refs=[], authored_by="ana")
    else:
        value = chance.choice([None, "changed", "something else"]) if not isinstance(current, (set, list, dict)) else type(current)()
    return _with(maker, resource, replace(entity, **{name: value}))


def _with(maker: _Maker, resource: str, entity, *, force: bool = False) -> EpistemicGraph:
    """Put a changed record in the graph, as an update would.

    If the update is refused, the graph as it is; or, with ``force``, now and
    then the record anyway, as editing the stored file could leave it.
    """
    method = getattr(maker.graph, f"update_{resource}", None)
    if method is None:
        return maker.graph
    try:
        return method(entity)
    except (EpistemicError, ValueError, TypeError, KeyError, AttributeError):
        if not force or maker.chance.random() < 0.5:
            return maker.graph
        edited = maker.graph._copy()
        getattr(edited, COLLECTIONS[resource])[entity.id] = entity
        return edited


def changes_to(graph: EpistemicGraph, ref: tuple[str, str], chance: random.Random) -> Iterator[EpistemicGraph]:
    """Yield the graph with one record changed in each of the ways it can be.

    Each field is given another value of its kind: another member of an
    enum, fewer or other links, another author, date or number. Where the
    graph refuses a change, it is made anyway, as editing the stored file
    could, except to the links the graph keeps at both ends. The record is
    also removed, by hand if the graph refuses; or, if it is named but
    missing, added.

    Args:
        graph: The graph.
        ref: The record to change, as resource and ID.
        chance: For the values to change to.
    """
    resource, identifier = ref
    attr = COLLECTIONS[resource]
    entity = getattr(graph, attr).get(identifier)
    if entity is None:
        maker = _Maker(chance.randrange(1 << 30), 6)
        maker.graph = graph
        make = getattr(maker, {"independence_group": "group", "pairwise_separation": "separation"}.get(resource, resource), None)
        if make is not None and "-" in identifier:
            make(identifier.split("-", 1)[1])
            if maker.graph.__getattribute__(attr).get(identifier) is not None:
                yield maker.graph
        return
    targets = reference_fields(resource)
    kept = {backward for _, _, target, backward in BACKLINKS if target == resource}
    for f in fields(entity):
        if f.name in ("id", *kept):
            continue
        current = getattr(entity, f.name)
        options: list = []
        if isinstance(current, Enum):
            options = [member for member in type(current) if member != current]
        elif f.name in targets:
            pool = sorted(getattr(graph, COLLECTIONS[targets[f.name]]))
            other = chance.choice(pool) if pool else None
            if isinstance(current, (set, frozenset, list)):
                options = [type(current)(), type(current)([*current][:1])] if current else []
                if other is not None and other not in current:
                    options.append(type(current)([*current, other]))
            else:
                options = [None, other] if current is not None else [other]
        elif f.name in ("recorded_by", "authored_by"):
            options = [person for person in PEOPLE if person != current]
        elif f.name == "adjudication_rationale" and current is not None:
            options = [replace(current, evidence_refs=current.evidence_refs[:1]),
                       replace(current, authored_by=chance.choice(PEOPLE))]
        elif isinstance(current, date):
            options = [date(2025, 12, 1), date(2026, 3, 1)]
        elif isinstance(current, (int, float)) and not isinstance(current, bool):
            options = [current + 1, 0]
        elif isinstance(current, str) and current:
            options = [current + " again"]
        for value in options:
            changed = replace(entity, **{f.name: value})
            try:
                yield getattr(graph, f"update_{resource}")(changed)
            except (EpistemicError, ValueError, TypeError, KeyError, AttributeError):
                if f.name in targets and (resource, f.name) in _MIRRORED_FORWARD:
                    continue
                forced = graph._copy()
                getattr(forced, attr)[identifier] = changed
                yield forced
    try:
        yield getattr(graph, f"remove_{resource}")(identifier)
    except (EpistemicError, ValueError, TypeError, KeyError, AttributeError):
        cut = graph._copy()
        _cut(cut, resource, identifier)
        yield cut


_MIRRORED_FORWARD = {(owner, forward) for owner, forward, _, _ in BACKLINKS}
