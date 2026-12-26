"""What the gateway promises callers beyond the basic verbs."""
from __future__ import annotations

from datetime import date
from enum import Enum
import re

import pytest

from episteme.adapters import SchemaPayloadValidator
from episteme.controlplane.factory import build_gateway
from episteme.controlplane.gateway import RESOURCE_SPECS, Gateway, Mutation
from episteme.epistemic import types
from episteme.epistemic.codec import ENTITY_TYPES
from episteme.epistemic.evidence import evidence_ref
from episteme.epistemic.graph import EpistemicGraph
from episteme.epistemic.model import Hypothesis, Prediction
from episteme.epistemic.types import TRANSITIONS, HypothesisStatus, Severity


def make(graph: EpistemicGraph | None = None, **options) -> Gateway:
    return build_gateway(
        graph or EpistemicGraph(), payload_validator=SchemaPayloadValidator(), **options
    )


@pytest.fixture
def gw() -> Gateway:
    gateway = make()
    ok(gateway.register("hypothesis", {"id": "H-1", "statement": "x"}))
    ok(gateway.register("prediction", {
        "id": "P-1", "observable": "y", "predicted": 1, "hypothesis_ids": ["H-1"],
    }))
    return gateway


def ok(result):
    assert result.status == "ok", result.message
    return result


# ── Nothing is dropped or corrupted silently ──────────────────────


@pytest.mark.parametrize("payload, message", [
    ({"hypothesis_id": ["H-1"]}, "did you mean 'hypothesis_ids'"),
    ({"observations": ["GHOST"]}, "maintained by the graph"),
    ({"observable": "  "}, "cannot be blank"),
    ({"observable": None}, "cannot be empty"),
    ({"predicted": 1 + 2j}, "cannot be stored"),
])
def test_unusable_payload_is_refused_on_register_and_set(gw, payload, message):
    base = {"id": "P-2", "observable": "y", "predicted": 1}
    for result in (gw.register("prediction", {**base, **payload}), gw.set("prediction", "P-1", payload)):
        assert result.status == "error"
        assert message in result.message
        assert result.changed is False


def test_set_cannot_change_an_id(gw):
    ok(gw.register("hypothesis", {"id": "H-2", "statement": "other"}))
    result = gw.set("hypothesis", "H-1", {"id": "H-2"})
    assert result.status == "error"
    assert gw.graph.hypotheses["H-2"].statement == "other"


def test_set_none_clears_a_field(gw):
    ok(gw.set("hypothesis", "H-1", {"notes": "n", "tags": ["t"]}))
    ok(gw.set("hypothesis", "H-1", {"notes": None, "tags": None}))
    hypothesis = gw.graph.hypotheses["H-1"]
    assert (hypothesis.notes, hypothesis.tags) == (None, set())


def test_set_status_obeys_the_transition_table(gw):
    ok(gw.transition("hypothesis", "H-1", "retracted"))
    result = gw.set("hypothesis", "H-1", {"status": "active"})
    assert result.status == "error"
    assert "retracted to active" in result.message


# ── Which findings block, and which are reported ──────────────────


def broken_graph() -> EpistemicGraph:
    """Two predictions citing a retracted hypothesis: two CRITICAL findings."""
    graph = EpistemicGraph().register(Hypothesis("H-1", "x"))
    graph = graph.register(Hypothesis("H-2", "y"))
    for pid in ("P-1", "P-2"):
        graph = graph.register(Prediction(pid, "y", 1, hypothesis_ids={"H-1"}))
    return graph.transition("hypothesis", "H-1", HypothesisStatus.RETRACTED)


def test_existing_problems_do_not_freeze_the_graph():
    gw = make(broken_graph())
    ok(gw.register("parameter", {"id": "PAR-1", "name": "n", "value": 1}))
    ok(gw.set("prediction", "P-1", {"hypothesis_ids": ["H-2"]}))   # fixes one of the two
    ok(gw.set("prediction", "P-2", {"hypothesis_ids": ["H-2"]}))
    assert not [f for f in gw.validate() if f.severity == Severity.CRITICAL]


def test_adding_to_existing_problems_is_still_blocked():
    gw = make(broken_graph())
    result = gw.register("prediction", {
        "id": "P-3", "observable": "y", "predicted": 1, "hypothesis_ids": ["H-1"],
    })
    assert result.status == "BLOCKED"
    assert "P-3" in result.message and "P-1" not in result.message
    assert "P-3" not in gw.graph.predictions


def test_result_reports_only_what_the_operation_gave_rise_to():
    gw = make(broken_graph())
    assert gw.register("parameter", {"id": "PAR-1", "name": "n", "value": 1}).findings == []
    assert len(gw.validate()) >= 2


def test_bad_news_can_always_be_recorded(gw):
    """Retracting something others rely on is the case the tool exists for."""
    result = ok(gw.transition("hypothesis", "H-1", "retracted"))
    assert "1 CRITICAL finding(s) need attention" in result.message
    assert [f.source for f in result.findings if f.severity == Severity.CRITICAL] == ["predictions/P-1"]


@pytest.mark.parametrize("how", ["transition", "set"])
def test_assumption_in_use_can_be_falsified(gw, how):
    ok(gw.register("assumption", {"id": "A-1", "statement": "s", "type": "empirical"}))
    ok(gw.set("hypothesis", "H-1", {"assumptions": ["A-1"]}))
    if how == "transition":
        ok(gw.transition("assumption", "A-1", "falsified"))
    else:
        ok(gw.set("assumption", "A-1", {"status": "falsified"}))
    assert gw.graph.assumptions["A-1"].status.value == "falsified"


def test_retraction_does_not_excuse_an_unrelated_problem_in_the_same_batch(gw):
    result = gw.apply([
        Mutation("transition", "hypothesis", "H-1", {"status": "retracted"}),
        Mutation("register", "prediction", payload={
            "id": "P-2", "observable": "y", "predicted": 1, "hypothesis_ids": ["H-1"],
        }),
    ])
    assert result.status == "BLOCKED"
    assert gw.graph.hypotheses["H-1"].status == HypothesisStatus.ACTIVE


# ── Reads ─────────────────────────────────────────────────────────


def test_list_rejects_unknown_filter_and_accepts_enums(gw):
    assert gw.list("hypothesis", state="active").status == "error"
    assert gw.list("hypothesis", status=HypothesisStatus.ACTIVE).data["count"] == 1
    assert gw.list("prediction", hypothesis_ids=["H-1"]).data["count"] == 1
    assert gw.list("prediction", hypothesis_ids=["H-1", "H-2"]).data["count"] == 0


@pytest.mark.parametrize("params", [{}, {"pid": "H-1"}, {"cid": "H-1", "x": 1}, {"cid": "H-9"}, {"cid": 3}])
def test_query_reports_bad_parameters(gw, params):
    result = gw.query("hypothesis_lineage", **params)
    assert result.status == "error"
    assert result.data is None


def test_queries_that_had_no_route_through_the_gateway(gw):
    ok(gw.register("hypothesis", {"id": "H-2", "statement": "y", "depends_on": ["H-1"]}))
    downstream = ok(gw.query("hypotheses_depending_on_hypothesis", cid="H-1"))
    assert downstream.data["result"] == ["H-2"]
    ok(gw.register("assumption", {"id": "A-1", "statement": "s", "type": "empirical"}))
    assert ok(gw.query("hypotheses_using_assumption", aid="A-1")).data["result"] == []


# ── remove ────────────────────────────────────────────────────────


def test_remove_returns_what_was_removed(gw):
    result = ok(gw.remove("prediction", "P-1"))
    assert result.data["resource"]["observable"] == "y"
    assert "P-1" not in gw.graph.predictions


def test_remove_is_refused_while_depended_on(gw):
    result = gw.remove("hypothesis", "H-1")
    assert result.status == "error"
    assert "P-1" in result.message


def test_every_resource_is_in_the_catalog():
    assert set(RESOURCE_SPECS) == set(ENTITY_TYPES)


# ── apply, results, runs ──────────────────────────────────────────


def test_apply_is_all_or_nothing(gw):
    before = gw.graph
    result = gw.apply([
        {"verb": "register", "resource": "parameter", "payload": {"id": "PAR-1", "name": "n", "value": 1}},
        {"verb": "register", "resource": "hypothesis", "payload": {"id": "H-1", "statement": "dup"}},
    ])
    assert result.status == "error"
    assert "Mutation 2 (register hypothesis 'H-1')" in result.message
    assert gw.graph is before


def test_apply_accepts_what_is_only_valid_together():
    gw = make()
    group = lambda n: {"verb": "register", "resource": "independence_group", "payload": {"id": n, "label": n}}
    member = lambda p, g: {"verb": "register", "resource": "prediction", "payload": {
        "id": p, "observable": "y", "predicted": 1, "independence_group": g,
        "hypothesis_ids": ["H-1"]}}
    ok(gw.register("hypothesis", {"id": "H-1", "statement": "h"}))
    steps = [group("G-1"), group("G-2"), member("P-1", "G-1"), member("P-2", "G-2")]
    assert gw.apply(steps).status == "BLOCKED"
    separation = {"verb": "register", "resource": "pairwise_separation", "payload": {
        "id": "S-1", "group_a": "G-1", "group_b": "G-2", "basis": "different labs"}}
    result = ok(gw.apply([*steps, separation]))
    assert [item["resource_type"] for item in result.data["items"]][-1] == "pairwise_separation"


def test_one_separation_can_cover_every_group_and_a_refusal_stays_short():
    gw = make()
    ok(gw.register("hypothesis", {"id": "H-1", "statement": "h"}))
    groups = [f"G-{number}" for number in range(10)]
    steps = [
        {"verb": "register", "resource": "independence_group", "payload": {"id": gid, "label": gid}}
        for gid in groups
    ] + [
        {"verb": "register", "resource": "prediction", "payload": {
            "id": f"P-{gid}", "observable": "y", "predicted": 1, "independence_group": gid,
            "hypothesis_ids": ["H-1"]}}
        for gid in groups
    ]
    refused = gw.apply(steps)
    assert refused.status == "BLOCKED" and "and 42 more" in refused.message
    assert len(refused.message) < 1000 and "'others'" in refused.message
    first, second, *others = groups
    separation = {"verb": "register", "resource": "pairwise_separation", "payload": {
        "id": "S-1", "group_a": first, "group_b": second, "others": others, "basis": "ten labs"}}
    ok(gw.apply([*steps, separation]))


def test_a_dry_run_says_that_nothing_was_saved(gw):
    one = gw.register("hypothesis", {"statement": "z"}, dry_run=True)
    several = gw.apply([
        {"verb": "register", "resource": "hypothesis", "payload": {"statement": "z"}},
    ], dry_run=True)
    for result in (one, several):
        assert result.status == "ok" and not result.changed
        assert result.message.startswith("Dry run, nothing was saved: ")


@pytest.mark.parametrize("status, says", [
    ("pending", "P-1 was pending and is superseded now"),
    ("refuted", "P-1 stays refuted: that verdict is final"),
])
def test_what_is_superseded_is_told(gw, status, says):
    if status != "pending":
        ok(gw.set("prediction", "P-1", {"status": status, "observed": 3}))
    result = ok(gw.register("prediction", {
        "id": "P-2", "observable": "y", "predicted": 2, "hypothesis_ids": ["H-1"],
        "supersedes": "P-1",
    }))
    assert says in result.message


def test_a_refusal_to_remove_names_only_what_is_in_the_way(gw):
    result = gw.remove("hypothesis", "H-1")
    assert "still referenced by predictions P-1." in result.message
    assert "[]" not in result.message and "hypotheses" not in result.message


def test_a_refutation_reaches_what_else_rests_on_the_hypothesis(gw):
    ok(gw.register("hypothesis", {"id": "H-0", "statement": "deeper"}))
    ok(gw.set("hypothesis", "H-1", {"depends_on": ["H-0"]}))
    ok(gw.register("hypothesis", {"id": "H-2", "statement": "built on it", "depends_on": ["H-1"]}))
    for pid, hid in (("P-2", "H-1"), ("P-3", "H-2"), ("P-0", "H-0")):
        ok(gw.register("prediction", {
            "id": pid, "observable": "y", "predicted": 1, "hypothesis_ids": [hid],
        }))
    impact = ok(gw.query("refutation_impact", prediction="P-1")).data["result"]
    assert impact["hypothesis_ids"] == ["H-1"] and impact["hypothesis_ancestors"] == ["H-0"]
    assert impact["dependent_hypotheses"] == ["H-2"]
    assert impact["dependent_predictions"] == ["P-2", "P-3"]


def test_queries_take_an_id_by_its_resource_or_by_its_old_name(gw):
    for name in ("prediction", "pid"):
        assert ok(gw.query("refutation_impact", **{name: "P-1"})).data["result"]
    refused = gw.query("refutation_impact", hypothesis="H-1")
    assert refused.status == "error" and "takes prediction=<prediction ID>" in refused.message


@pytest.mark.parametrize("mutations", [[], [{"verb": "register"}], [{"verb": "explode", "resource": "hypothesis"}]])
def test_apply_reports_malformed_input(gw, mutations):
    assert gw.apply(mutations).status == "error"


def test_record_analysis_result_defaults_to_today(gw):
    ok(gw.register("analysis", {"id": "AN-1"}))
    ok(gw.record_analysis_result("AN-1", 42, git_sha="abc"))
    analysis = gw.graph.analyses["AN-1"]
    assert (analysis.last_result, analysis.last_result_sha, analysis.last_result_date) == (42, "abc", date.today())
    assert gw.record_analysis_result("AN-1", None).status == "error"
    assert gw.record_analysis_result("AN-9", 1).status == "error"


def test_record_run_records_both_or_neither(gw):
    ok(gw.register("analysis", {"id": "AN-1"}))
    refused = gw.record_run("AN-1", 42, {"id": "OBS-1"})   # no description
    assert refused.status == "error"
    assert gw.graph.analyses["AN-1"].last_result is None

    ok(gw.record_run("AN-1", 42, {"id": "OBS-1", "description": "d", "predictions": ["P-1"]},
                     git_sha="abc", result_date="2026-05-01"))
    observation = gw.graph.observations["OBS-1"]
    assert (observation.value, observation.date, observation.source) == (42, date(2026, 5, 1), "analysis:AN-1@abc")
    assert observation.status.value == "preliminary"
    assert gw.graph.analyses["AN-1"].last_result == 42


def test_changing_a_parameter_value_dates_the_change(gw):
    ok(gw.register("parameter", {"id": "PAR-1", "name": "n", "value": 1}))
    ok(gw.set("parameter", "PAR-1", {"notes": "x", "value": 1}))
    assert gw.graph.parameters["PAR-1"].last_modified is None
    ok(gw.set("parameter", "PAR-1", {"value": 2}))
    assert gw.graph.parameters["PAR-1"].last_modified == date.today()
    ok(gw.set("parameter", "PAR-1", {"value": 3, "last_modified": "2026-01-01"}))
    assert gw.graph.parameters["PAR-1"].last_modified == date(2026, 1, 1)


# ── Identity ──────────────────────────────────────────────────────


def test_agent_identity_is_recorded_on_what_the_agent_writes():
    gw = make(agent_id="agent-a")
    ok(gw.register("prediction", {"id": "P-1", "observable": "y", "predicted": 1}))
    ok(gw.register("observation", {
        "id": "OBS-1", "description": "d", "value": 1, "date": "2026-05-01", "predictions": ["P-1"]}))
    result = ok(gw.set("prediction", "P-1", {
        "observed": 1, "status": "confirmed",
        "adjudication_rationale": {"text": "fits", "evidence_refs": ["OBS-1"]}}))
    rationale = gw.graph.predictions["P-1"].adjudication_rationale
    assert gw.graph.observations["OBS-1"].recorded_by == rationale.authored_by == "agent-a"
    assert rationale.evidence_refs == [evidence_ref(gw.graph.observations["OBS-1"])]
    assert "it awaits review by someone else" in result.message


def test_editing_a_prediction_does_not_claim_its_rationale():
    author = make()
    ok(author.register("prediction", {
        "id": "P-1", "observable": "y", "predicted": 1, "adjudication_rationale": "by a person"}))
    editor = make(author.graph, agent_id="agent-b")
    ok(editor.set("prediction", "P-1", {"notes": "tidied"}))
    assert editor.graph.predictions["P-1"].adjudication_rationale.authored_by is None


# ── describe ──────────────────────────────────────────────────────


def test_describe_covers_every_resource_and_query(gw):
    overview = gw.describe().data
    assert set(overview["resources"]) == set(ENTITY_TYPES)
    assert all(overview["resources"].values())
    impact = overview["queries"]["parameter_impact"]
    assert impact["takes"] == "parameter" and "affects" in impact["answers"]
    for resource, cls in ENTITY_TYPES.items():
        described = gw.describe(resource).data
        assert set(described["fields"]) == set(cls.__dataclass_fields__)
        has_status = "status" in cls.__dataclass_fields__
        assert ("transitions" in described) is has_status
    assert gw.describe("theory").status == "error"


def test_a_short_description_only_names_what_is_rarely_needed(gw):
    for resource, spec in RESOURCE_SPECS.items():
        described = gw.describe(resource, full=False).data
        rare, kept = described.get("rarely_needed", []), described.get("filled_in_for_you", [])
        assert set(rare) == set(spec.rare)
        fields = gw.describe(resource).data["fields"]
        assert sorted([*described["fields"], *rare, *kept]) == sorted(fields)
        assert not [name for name in rare if "required" in fields[name]]


def test_every_field_is_explained(gw):
    """Agents have nothing but this to go by."""
    def unexplained(fields, path):
        for name, info in fields.items():
            if not info["description"]:
                yield f"{path}.{name}"
            yield from unexplained(info.get("fields", {}), f"{path}.{name}")

    for resource in gw.describe().data["resources"]:
        described = gw.describe(resource).data
        assert described["summary"]
        assert list(unexplained(described["fields"], resource)) == []


def test_descriptions_name_values_the_way_they_are_written(gw):
    """``ACTIVE`` is what Python calls it. Written like that, it is refused."""
    names = {member.name for kind in vars(types).values() if isinstance(kind, type)
             and issubclass(kind, Enum) for member in kind}

    def texts(fields):
        for info in fields.values():
            yield info["description"]
            yield from texts(info.get("fields", {}))

    for resource in gw.describe().data["resources"]:
        described = gw.describe(resource).data
        for text in (described["summary"], *texts(described["fields"])):
            assert not names & set(re.findall(r"\w+", text)), text
            assert "$" not in text and "``" not in text


def test_an_agent_is_told_which_defaults_it_may_not_rely_on(gw):
    agents = make(agent_id="ann", agent_rules=True)
    kind = agents.describe("prediction").data["fields"]["evidence_kind"]
    assert kind["required"] and "default" not in kind
    assert gw.describe("prediction").data["fields"]["evidence_kind"]["default"]


def test_described_choices_are_accepted(gw):
    fields = gw.describe("prediction").data["fields"]
    assert fields["observable"]["required"] and "required" not in fields["notes"]
    assert "required" not in fields["id"] and "made from" in fields["id"]["default"]
    assert "managed_by" in fields["observations"]
    assert fields["hypothesis_ids"]["refers_to"] == "hypothesis"
    for tier in fields["tier"]["choices"]:
        ok(gw.list("prediction", tier=tier))


def test_statuses_named_in_the_catalog_exist():
    from episteme.epistemic.codec import status_enum_type
    for resource, spec in RESOURCE_SPECS.items():
        assert (resource in TRANSITIONS) == (status_enum_type(resource) is not None)
        for status in spec.invalidating_statuses:
            assert isinstance(status_enum_type(resource)(status), Enum)


# ── Dates filled in ───────────────────────────────────────────────


@pytest.mark.parametrize("resource, fields", [
    ("hypothesis", {"statement": "s"}),
    ("assumption", {"statement": "s", "type": "empirical"}),
    ("prediction", {"observable": "o", "predicted": 1}),
    ("objective", {"title": "t", "kind": "goal"}),
    ("dead_end", {"title": "t", "description": "d"}),
])
def test_when_something_was_first_recorded_is_filled_in(resource, fields):
    gateway = make()
    gateway.register(resource, {"id": "X-1", **fields})
    gateway.register(resource, {"id": "X-2", **fields, "created": "2020-01-01"})
    created = [item["created"] for item in gateway.list(resource).data["items"]]
    assert created == [date.today().isoformat(), "2020-01-01"]
