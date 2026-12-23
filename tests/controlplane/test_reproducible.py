"""The same graph gives the same reports and documents in every process.

Python randomizes the order of sets per process, so anything that iterates over
a set of IDs without sorting would make reports differ from run to run.
"""
from __future__ import annotations

import os
import subprocess
import sys

REPORT = """
import episteme as ep
from episteme.adapters import CsvExporter, JsonExporter
from episteme.controlplane.render import compute_fingerprint
from episteme.controlplane.validate import ProjectValidator
from episteme.epistemic.graph import EpistemicGraph
from episteme.views.markdown import MarkdownRenderer

client = ep.connect(graph=EpistemicGraph(), raise_on_error=True)
some = [str(n) for n in range(6)]
assumptions = [f"A-{n}" for n in some]
hypotheses = [f"H-{n}" for n in some]
predictions = [f"P-{n}" for n in some]
for aid in assumptions:
    client.register_assumption(aid, "a", type="empirical")
client.register_independence_group("IG-1", "g")
for hid in hypotheses:
    client.register_hypothesis(hid, "h", assumptions=assumptions)
for pid in predictions:
    client.register_prediction(pid, "o", 1, hypothesis_ids=hypotheses, independence_group="IG-1")
client.register_parameter("PAR-1", "p", 1)
client.register_analysis("AN-1", uses_parameters=["PAR-1"])
client.set_hypothesis("H-0", analyses=["AN-1"])
client.record_analysis_result("AN-1", 1)
client.set_parameter("PAR-1", value=2)
for hid in hypotheses[:3]:
    client.transition_hypothesis(hid, "deferred")
for hid in hypotheses[3:]:
    client.transition_hypothesis(hid, "retracted")
for prediction in client.gateway.graph.predictions.values():
    prediction.independence_group = None   # as if the file had been edited by hand
for finding in client.validate():
    print(finding.severity.name, finding.source, finding.message)
graph = client.gateway.graph
for exporter in (MarkdownRenderer(ProjectValidator()).render, CsvExporter().export, JsonExporter().export):
    for artifact in exporter(graph):
        print(artifact.to_bytes().decode())
print(compute_fingerprint(graph))
print(client.gateway.register("hypothesis", {"id": "H-9", "statement": "h", "assumptions": some}).message)
"""


def test_reports_do_not_depend_on_set_order():
    running = [
        subprocess.Popen(
            [sys.executable, "-c", REPORT], stdout=subprocess.PIPE, text=True,
            env={**os.environ, "PYTHONHASHSEED": str(seed), "PYTHONPATH": os.pathsep.join(sys.path)},
        )
        for seed in range(1, 6)
    ]
    reports = [process.communicate()[0] for process in running]
    assert all(process.returncode == 0 for process in running)
    assert len(reports[0].splitlines()) > 20
    assert len(set(reports)) == 1
