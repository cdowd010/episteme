"""Which version of a script gave a result, and whether it is still that one.

A result is only as good as the code that gave it. So its version is noted
along with it, and checking the record later says where the code has changed.
"""
from __future__ import annotations

from dataclasses import replace

from ._gateway_results import Mutation
from ..epistemic.ports import FileVersions, GraphReader
from ..epistemic.types import Finding, Severity

_HASHED = "sha256:"


def versioned(
    graph: GraphReader, mutation: Mutation, files: FileVersions
) -> tuple[Mutation, str | None]:
    """Add to a result which version of its script gave it, if that was left out.

    Args:
        graph: The graph holding the analysis.
        mutation: What records the result.
        files: Where the script is.

    Returns:
        tuple[Mutation, str | None]: The mutation with a ``git_sha``, and what
            to tell the caller if there is no file at the path.
    """
    analysis = graph.analyses.get(mutation.identifier)
    if analysis is None or not analysis.path or mutation.payload.get("git_sha"):
        return mutation, None
    version = files.version_of(analysis.path)
    if version is None:
        return mutation, (
            f"there is no file at {analysis.path!r}, seen from the folder that holds "
            f"episteme.toml, so the version of the code is not on record. Before the next run, "
            f"correct the `path` of {analysis.id}, or give `git_sha` with it"
        )
    return replace(mutation, payload={**mutation.payload, "git_sha": version}), None


class ScriptValidator:
    """``GraphValidator`` that says which scripts have changed since they gave their result.

    A result whose version is a git commit is left alone: that can be looked up.

    Args:
        files: Where the scripts are.
    """

    def __init__(self, files: FileVersions) -> None:
        self._files = files

    def validate(self, graph: GraphReader) -> list[Finding]:
        """Compare the scripts with those that gave the results on record.

        Severity: WARNING if one has changed. INFO if it is gone.

        Args:
            graph: The graph holding the analyses.

        Returns:
            list[Finding]: At most one per analysis.
        """
        findings = []
        for analysis in graph.analyses.values():
            then = analysis.last_result_sha
            if not analysis.path or not then or not then.startswith(_HASHED):
                continue
            now = self._files.version_of(analysis.path)
            if now == then:
                continue
            if now is None:
                severity, said = Severity.INFO, "gave the result, and is no longer there"
            else:
                severity, said = Severity.WARNING, (
                    f"has changed since it gave the result ({then} then, {now} now): run it "
                    f"again and record what comes out, or put it back as it was"
                )
            findings.append(Finding(
                severity, f"analyses/{analysis.id}", f"The script {analysis.path!r} {said}",
            ))
        return findings


__all__ = ["ScriptValidator", "versioned"]
