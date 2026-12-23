"""The graph as Markdown."""
from __future__ import annotations

import pytest

import episteme as ep
from episteme.controlplane.gateway import RESOURCE_SPECS
from episteme.controlplane.validate import ProjectValidator
from episteme.epistemic.graph import EpistemicGraph
from episteme.views.markdown import MarkdownRenderer, render_block


def pages(graph):
    return {page.name: page.content for page in MarkdownRenderer(ProjectValidator()).render(graph)}


def rows(markdown):
    """The cells of every table row, headers included."""
    return [
        [cell.strip() for cell in line.replace("\\|", "¦").strip("|").split("|")]
        for line in markdown.splitlines() if line.startswith("|") and "---" not in line
    ]


@pytest.fixture
def client():
    return ep.connect(graph=EpistemicGraph(), raise_on_error=True)


def test_every_entity_appears_on_a_page(base_graph):
    text = "\n".join(pages(base_graph).values())
    for spec in RESOURCE_SPECS.values():
        for identifier in getattr(base_graph, spec.collection_attr):
            assert identifier in text


def test_every_kind_of_entity_has_a_block():
    for spec in RESOURCE_SPECS.values():
        assert render_block(EpistemicGraph(), spec.collection_attr) == "None recorded."


def test_entities_are_sorted_by_id(client):
    for identifier in ("A-2", "A-3", "A-1"):
        client.register_assumption(identifier, "a")
    table = rows(render_block(client.gateway.graph, "assumptions"))
    assert [row[0] for row in table] == ["ID", "A-1", "A-2", "A-3"]


def test_an_empty_graph_gives_pages_that_say_so():
    empty = pages(EpistemicGraph())
    assert "None." in empty.pop("summary.md")
    assert all("None recorded." in text for text in empty.values())


@pytest.mark.parametrize("text", [
    "a | b", "a\nb", "a\r\n\r\n| b", "<!-- hidden", "<!-- /episteme -->", "\u2028<!-- /episteme -->",
])
def test_text_cannot_break_out_of_its_cell(client, text):
    client.register_assumption("A-1", text, notes=text)
    client.register_hypothesis("H-1", text, scope=text, assumptions=["A-1"])
    for name in ("assumptions", "hypotheses", "hypothesis H-1"):
        block = render_block(client.gateway.graph, name)
        assert "<!--" not in block
        for table in block.split("\n\n"):
            assert len({len(row) for row in rows(table)}) <= 1
    assert len(rows(render_block(client.gateway.graph, "assumptions"))) == 2


def test_values_carry_their_uncertainties(client):
    client.register_hypothesis("H-1", "h")
    client.register_prediction("P-1", "o", 0.5, predicted_uncertainty=0.1, hypothesis_ids=["H-1"])
    client.register_observation("O-1", "both", 1, "2026-01-02", uncertainty=0.2, systematic_uncertainty=0.3)
    client.register_observation("O-2", "systematic only", 1, "2026-01-02", systematic_uncertainty=0.3)
    graph = client.gateway.graph
    assert "0.5 ± 0.1" in render_block(graph, "predictions")
    assert "0.5 ± 0.1" in render_block(graph, "hypothesis H-1")
    observations = render_block(graph, "observations")
    assert "1 ± 0.2 (stat) ± 0.3 (sys)" in observations
    assert "| 1 ± 0.3 (sys) |" in observations


def test_a_hypothesis_shows_its_evidence(client):
    client.register_parameter("PAR-1", "p", 1)
    client.register_analysis("AN-1", uses_parameters=["PAR-1"])
    client.register_analysis("AN-2")
    client.register_assumption("A-1", "holds")
    client.register_hypothesis("H-1", "h", assumptions=["A-1"], analyses=["AN-1", "AN-2"])
    client.register_prediction("P-1", "o", 1, hypothesis_ids=["H-1"], tests_assumptions=["A-1"])
    client.register_observation("O-1", "seen", 1, "2026-01-02", predictions=["P-1"])
    client.record_analysis_result("AN-1", 42)

    def analyses():
        block = render_block(client.gateway.graph, "hypothesis H-1")
        return [row for row in rows(block) if row[0].startswith("AN-")]

    block = render_block(client.gateway.graph, "hypothesis H-1")
    assert "O-1 (preliminary)" in block
    assert ["A-1", "holds", "moderate", "P-1"] in rows(block)
    assert analyses() == [["AN-1", "42", "yes"], ["AN-2", "", ""]]
    client.set_parameter("PAR-1", value=2)
    assert analyses() == [["AN-1", "42", "no"], ["AN-2", "", ""]]


def test_summary_lists_findings_worst_first(client):
    client.register_assumption("A-1", "a", type="empirical")
    client.register_hypothesis("H-1", "h", assumptions=["A-1"])
    client.transition_assumption("A-1", "falsified")
    report = ProjectValidator().validate(client.gateway.graph)
    severities = [
        row[0] for row in rows(pages(client.gateway.graph)["summary.md"])
        if row[0] in {"CRITICAL", "WARNING", "INFO"}
    ]
    assert len(severities) == len(report)
    assert severities[0] == "CRITICAL"
    assert severities == sorted(severities, key=["CRITICAL", "WARNING", "INFO"].index)


def test_summary_says_what_was_accepted_and_why(client):
    client.register_assumption("A-1", "a", type="empirical")
    client.accept(client.validate()[0], "a matter of definition")
    accepted = pages(client.gateway.graph)["summary.md"].partition("## Accepted findings")[2]
    assert "assumptions/A-1" in accepted and "a matter of definition" in accepted


@pytest.mark.parametrize("name", ["", "prediction", "hypothesis", "hypothesis ", "hypothesis H-9", "_COLUMNS"])
def test_unknown_blocks_are_refused(client, name):
    with pytest.raises(ValueError):
        render_block(client.gateway.graph, name)
