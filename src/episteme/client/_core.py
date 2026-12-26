"""Core client orchestration surface.

This module holds the shared client lifecycle, generic gateway verbs,
and internal result-handling helpers.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import date, datetime, timezone
import random
import time
from typing import Any, NoReturn

from ._types import ClientResult, EpistemeClientError, SaveConflictError
from ..adapters.transaction_log import BufferedTransactionLog
from ..controlplane.gateway import Gateway, GatewayResult, Mutation
from ..epistemic.codec import deserialize_entity
from ..epistemic.errors import EpistemicError, TransactionConflictError
from ..epistemic.model import Acceptance, Analysis, Review
from ..epistemic.ports import (
    EpistemicGraphPort,
    GraphRepository,
    GraphValidator,
    SnapshotStore,
)
from ..epistemic.types import Finding

# A failed attempt means that some other session got its save in, so a save only
# runs out of attempts under sustained heavy contention.
_SAVE_ATTEMPTS = 50


class _EpistemeClientCore:
    """Shared client lifecycle and generic gateway orchestration.

    Owns the ``Gateway`` reference and the optional ``GraphRepository``
    used for persistence. Provides the generic verbs (``register``, ``get``,
    ``list``, ``set``, ``transition``, ``remove``, ``query``) that typed
    helper methods delegate to.

    These return a ``ClientResult``, and raise ``EpistemeClientError`` if the
    operation fails or is blocked. With ``raise_on_error=False`` they return a
    result whatever the outcome.

    Outside a ``with`` block, each change is saved as soon as it is made. In
    one, the changes are saved together when it ends, or not at all.

    Args:
        gateway: The gateway holding the graph.
        repo: Where to save. Without one, the graph lives only in memory.
        transaction_log: Holds the log entries for changes not yet saved.
        snapshots: Where named snapshots are kept.
        raise_on_error: Whether failed operations raise.
    """

    def __init__(
        self,
        gateway: Gateway,
        *,
        repo: GraphRepository | None = None,
        transaction_log: BufferedTransactionLog | None = None,
        snapshots: SnapshotStore | None = None,
        raise_on_error: bool = True,
    ) -> None:
        self._gateway = gateway
        self._repo = repo
        self._transaction_log = transaction_log
        self._snapshots = snapshots
        self._raise_on_error = raise_on_error
        self._stored = gateway.graph
        self._blocks = 0

    @property
    def gateway(self) -> Gateway:
        """The ``Gateway`` instance backing this client."""
        return self._gateway

    # ── Persistence ───────────────────────────────────────────────

    def save(self) -> None:
        """Persist this session's changes through the repository.

        A no-op when there are none, or no repository. Called automatically
        when a ``with`` block ends without an exception, and after each change
        made outside one.

        If another session has saved since this one loaded, the two sets of
        changes are combined, provided that they do not touch the same
        things and are valid together.

        Raises:
            SaveConflictError: If the changes cannot be combined. Nothing is
                written.
        """
        if self._repo is None or not self._gateway.unsaved:
            return
        for attempt in range(_SAVE_ATTEMPTS):
            try:
                with self._repo.transaction(self._stored) as stored:
                    if stored.graph is not self._stored:
                        self._catch_up_with(stored.graph)
                    stored.write(self._gateway.graph, self._held_entries())
            except TransactionConflictError:
                # Whoever got in the way is done by now. Waiting a little, and
                # not all for equally long, keeps sessions that collided from
                # colliding again.
                time.sleep(random.uniform(0, min(0.002 * 2 ** attempt, 0.25)))
            else:
                self._hold(stored.graph)
                return
        raise SaveConflictError(
            f"Could not save: other sessions got in the way {_SAVE_ATTEMPTS} times in a row"
        )

    def _catch_up_with(self, latest: EpistemicGraphPort) -> None:
        """Move this session's changes on top of what others have saved."""
        combined = self._gateway.rebase(latest)
        if combined.status != "ok":
            raise SaveConflictError(
                combined.message, combined.findings,
                name_taken="name_taken" in (combined.data or {}),
            )
        if self._transaction_log is not None:
            self._transaction_log.amend(self._gateway.unsaved_changes)

    def _held_entries(self) -> list[dict[str, object]]:
        return self._transaction_log.held if self._transaction_log is not None else []

    def _hold(self, stored: EpistemicGraphPort) -> None:
        """Go on from what is stored, with nothing left to save or log."""
        self._gateway.adopt(stored)
        self._stored = stored
        if self._transaction_log is not None:
            self._transaction_log.discard()

    def refresh(self) -> None:
        """Reload the stored graph, dropping changes that were not saved."""
        if self._repo is None:
            return
        self._hold(self._repo.load())

    def __enter__(self):
        self._blocks += 1
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        self._blocks -= 1
        if exc_type is None:
            self.save()
        elif self._repo is not None and not self._blocks:
            # Half a set of changes is worse than none, and the script can
            # simply be run again. Dropping them keeps a later change outside
            # the block from saving them along with it.
            self._hold(self._stored)

    def _save_now(self, result: GatewayResult) -> GatewayResult:
        """Outside a ``with`` block, save a change as soon as it is made."""
        if self._blocks or self._repo is None or not self._gateway.unsaved:
            return result
        try:
            self.save()
        except SaveConflictError as exc:
            self.refresh()
            message = f"{exc.message}. Nothing was saved: this session now holds what is stored"
            if self._raise_on_error:
                raise SaveConflictError(
                    message, exc.findings, name_taken=exc.name_taken
                ) from None
            return GatewayResult(
                status="conflict", changed=False, message=message, findings=exc.findings,
            )
        return result

    # ── Snapshots ─────────────────────────────────────────────────

    def save_snapshot(self, label: str, *, overwrite: bool = False) -> None:
        """Keep a named copy of the current graph to come back to.

        Args:
            label: Name for the snapshot, e.g. ``"phase-1"``.
            overwrite: Whether to replace a snapshot of the same name.

        Raises:
            ValueError: If the label is not usable as a name.
            FileExistsError: If the label is taken and ``overwrite`` is not set.
        """
        self._require_snapshots().save(label, self._gateway.graph, overwrite=overwrite)

    def load_snapshot(self, label: str) -> str:
        """Replace the current graph with a named snapshot.

        The graph being replaced is itself kept as a snapshot first, so this
        can be undone. As with any other change, in a ``with`` block it is
        stored when the block ends.

        Args:
            label: Name of the snapshot to load.

        Returns:
            str: Label of the snapshot holding the graph that was replaced.

        Raises:
            FileNotFoundError: If there is no such snapshot.
        """
        store = self._require_snapshots()
        graph = store.load(label)
        backup = f"before-{label}-{datetime.now(timezone.utc):%Y%m%dT%H%M%S%f}"
        store.save(backup, self._gateway.graph)
        self._gateway.restore(graph, label)
        saved = self._save_now(GatewayResult(status="ok", changed=True, message=""))
        if saved.status != "ok":
            raise SaveConflictError(saved.message, saved.findings)
        return backup

    def list_snapshots(self) -> list[str]:
        """Return the labels of all snapshots, oldest first."""
        return self._require_snapshots().labels()

    def _require_snapshots(self) -> SnapshotStore:
        if self._snapshots is None:
            raise ValueError("Snapshots need a workspace: use connect(workspace=...)")
        return self._snapshots

    # ── Generic verbs ─────────────────────────────────────────────

    def register(
        self,
        resource: str,
        *,
        dry_run: bool = False,
        **payload: object,
    ) -> ClientResult[Any]:
        """Register a new resource entity using keyword arguments.

        Fields given as ``None`` are treated as not given. Without an ``id``,
        the next free one is assigned: read it from ``data.id``. A script that
        runs more than once should name its entities, or each run adds more.
        """
        clean = {k: v for k, v in payload.items() if v is not None}
        result = self._invoke_gateway(self._gateway.register, resource, clean, dry_run=dry_run)
        return self._handle_resource_result(resource, result)

    def get(self, resource: str, identifier: str) -> ClientResult[Any]:
        """Retrieve a single resource entity by ID."""
        result = self._invoke_gateway(self._gateway.get, resource, identifier)
        return self._handle_resource_result(resource, result)

    def list(self, resource: str, **filters: object) -> ClientResult[list[Any]]:
        """List all entities of a resource type, optionally filtered."""
        result = self._invoke_gateway(self._gateway.list, resource, **filters)
        items = None
        if result.status == "ok":
            items = [deserialize_entity(resource, item) for item in result.data["items"]]
        return self._client_result(result, items)

    def set(
        self,
        resource: str,
        identifier: str,
        *,
        dry_run: bool = False,
        **payload: object,
    ) -> ClientResult[Any]:
        """Update fields on an existing resource entity.

        Fields not given are left alone. ``None`` clears a field back to its
        default.
        """
        result = self._invoke_gateway(
            self._gateway.set, resource, identifier, payload, dry_run=dry_run
        )
        return self._handle_resource_result(resource, result)

    def transition(
        self,
        resource: str,
        identifier: str,
        new_status: object,
        *,
        dry_run: bool = False,
    ) -> ClientResult[Any]:
        """Transition a status-bearing resource entity to a new lifecycle state."""
        result = self._invoke_gateway(
            self._gateway.transition, resource, identifier, new_status, dry_run=dry_run
        )
        return self._handle_resource_result(resource, result)

    def remove(
        self, resource: str, identifier: str, *, dry_run: bool = False
    ) -> ClientResult[Any]:
        """Remove an entity that was recorded by mistake.

        Refused while anything structurally depends on it. For something that
        turned out to be wrong, use ``transition``, which keeps the history.
        ``data`` is the entity as it was.
        """
        result = self._invoke_gateway(self._gateway.remove, resource, identifier, dry_run=dry_run)
        return self._handle_resource_result(resource, result)

    def search(
        self, text: str, *, resource: str | None = None
    ) -> ClientResult[list[dict[str, Any]]]:
        """Find entities that contain every word of a text.

        ``data`` has an item per match, with its ``resource``, ``id`` and
        ``status``, and the ``field`` and ``text`` where it was found.
        """
        result = self._invoke_gateway(self._gateway.search, text, resource)
        return self._client_result(result, result.data and result.data["items"])

    def query(self, query_type: str, **params: object) -> ClientResult[Any]:
        """Run a named read-only gateway query."""
        result = self._invoke_gateway(self._gateway.query, query_type, **params)
        return self._client_result(result, result.data)

    def history(
        self,
        identifier: str | None = None,
        *,
        resource: str | None = None,
        agent_id: str | None = None,
        since: date | str | None = None,
        limit: int | None = None,
    ) -> ClientResult[list[dict[str, Any]]]:
        """Show what was changed, when, and by whom, latest first.

        Give an ID to follow one entity. ``data`` has an item per change, with
        ``when``, ``who``, ``operation``, ``resource``, ``id``, and ``changes``:
        the old and new value of each field. Includes changes not saved yet.
        """
        result = self._invoke_gateway(
            self._gateway.history, identifier,
            resource=resource, agent_id=agent_id, since=since, limit=limit,
        )
        return self._client_result(result, result.data and result.data["items"])

    def apply(
        self,
        mutations: Iterable[Mutation | Mapping[str, object]],
        *,
        dry_run: bool = False,
    ) -> ClientResult[list[Any]]:
        """Apply several mutations as one: all of them, or none.

        Useful for entities that are only valid together. ``data`` has the
        resulting entity for each mutation, in order.
        """
        result = self._invoke_gateway(self._gateway.apply, mutations, dry_run=dry_run)
        return self._handle_batch_result(result)

    def record_analysis_result(
        self,
        identifier: str,
        result: object,
        *,
        git_sha: str | None = None,
        result_date: date | str | None = None,
        dry_run: bool = False,
    ) -> ClientResult[Analysis]:
        """Record the output of an analysis you have run.

        ``result_date`` defaults to today. If a parameter the analysis uses
        changes later on, validation reports the result as stale.
        """
        outcome = self._invoke_gateway(
            self._gateway.record_analysis_result, identifier, result,
            git_sha=git_sha, result_date=result_date, dry_run=dry_run,
        )
        return self._handle_resource_result("analysis", outcome)

    def record_run(
        self,
        analysis_id: str,
        result: object,
        *,
        observation_id: str | None = None,
        description: str | None = None,
        observations: Iterable[Mapping[str, object]] | None = None,
        git_sha: str | None = None,
        result_date: date | str | None = None,
        dry_run: bool = False,
        **observation: object,
    ) -> ClientResult[list[Any]]:
        """Record an analysis result and the observations it yields, together.

        Either all are recorded or none is. For one observation, give its
        ``description``, and any further fields, such as ``predictions`` or
        ``uncertainty``, as keywords. Its ``value`` defaults to ``result``.
        When the run measured several things, give ``observations`` instead:
        one mapping of fields each, with its own ``value``. ``data`` is the
        analysis followed by the observations.
        """
        if observations is not None:
            if description is not None or observation_id is not None or observation:
                raise TypeError("Give observations, or the fields of one observation, not both")
            fields: object = [dict(item) for item in observations]
        elif description is None:
            raise TypeError("Say what was observed: give a description, or observations")
        else:
            fields = {"id": observation_id, "description": description, **observation}
        outcome = self._invoke_gateway(
            self._gateway.record_run, analysis_id, result, fields,
            git_sha=git_sha, result_date=result_date, dry_run=dry_run,
        )
        return self._handle_batch_result(outcome)

    def validate(
        self, *, extra_validators: Iterable[GraphValidator] = (), include_accepted: bool = False,
        thorough: bool = False,
    ) -> list[Finding]:
        """Run full validation against the current graph.

        In a workspace, also checks that the transaction log has not been
        tampered with, and that the stored graph is what the log leads to.

        A database keeps the findings up to date with each save, so they are
        only read from there. That is quick for a record of any size, but
        takes the stored record at its word.

        Args:
            extra_validators: Additional ``GraphValidator`` instances to run
                alongside the built-in ones.
            include_accepted: Whether to return findings that were accepted
                with ``accept`` as well. Their ``accepted`` says why.
            thorough: Whether to go through a database as well, the graph and
                the log, and the scripts of the analyses. Always so for files.

        Returns:
            list[Finding]: Broken links, domain findings, scripts that have
                changed, storage problems, and any extras.
        """
        thorough = thorough or self._gateway.graph.overview is None
        findings = self._gateway.validate(extra_validators, thorough=thorough)
        if self._repo is not None and thorough:
            findings.extend(self._repo.check())
        return findings if include_accepted else [f for f in findings if f.accepted is None]

    def review(
        self,
        identifier: str,
        *,
        agree: bool,
        note: str | None = None,
        found: object = None,
        resource: str | None = None,
        dry_run: bool = False,
    ) -> ClientResult[Review]:
        """Say what you make of someone else's verdict, or object to something else.

        Needs the session's ``agent_id``, which must not be that of whoever
        decided the verdict or recorded the evidence it cites. A note is
        required to disagree, and for agents also to agree. If you checked it
        yourself, give the value you ``found``. A review of a verdict no longer
        counts once that changes. Hypotheses, assumptions and discoveries can
        only be objected to. ``resource`` is only needed if the ID stands for
        two things.
        """
        result = self._invoke_gateway(
            self._gateway.review, identifier, agree, note, found=found, resource=resource,
            dry_run=dry_run,
        )
        return self._handle_resource_result("review", result)

    def accept(
        self, finding: Finding | str, reason: str, *, dry_run: bool = False
    ) -> ClientResult[Acceptance]:
        """Accept a finding as it is, so that ``validate`` no longer returns it.

        Takes a finding from ``validate()``, or its ``code``. It is open again
        once the check says something else, such as another number, or after
        ``remove_acceptance``. A CRITICAL finding has to be resolved.
        """
        code = finding if isinstance(finding, str) else finding.code
        result = self._invoke_gateway(self._gateway.accept, code, reason, dry_run=dry_run)
        return self._handle_resource_result("acceptance", result)

    # ── Private helpers ───────────────────────────────────────────

    def _invoke_gateway(self, func, *args, **kwargs) -> GatewayResult:
        """Call a gateway callable, wrapping unexpected exceptions."""
        try:
            result = func(*args, **kwargs)
        except EpistemicError as exc:
            result = GatewayResult(status="error", changed=False, message=str(exc))
        except Exception as exc:  # noqa: BLE001
            if self._raise_on_error:
                raise
            result = GatewayResult(
                status="error",
                changed=False,
                message=f"Unexpected {type(exc).__name__}: {exc}",
            )
        if result.status == "ok":
            result = self._save_now(result)
        if self._raise_on_error and result.status != "ok":
            self._raise(result)
        return result

    @staticmethod
    def _raise(result: GatewayResult) -> NoReturn:
        raise EpistemeClientError(result.status, result.message, result.findings)

    def _handle_resource_result(
        self,
        resource: str,
        result: GatewayResult,
    ) -> ClientResult[Any]:
        """Convert a gateway result into a typed ``ClientResult``."""
        entity = None
        if result.status == "ok" and result.data is not None:
            entity = deserialize_entity(resource, result.data["resource"])
        return self._client_result(result, entity)

    def _handle_batch_result(self, result: GatewayResult) -> ClientResult[list[Any]]:
        """Convert the result of several mutations into typed entities."""
        entities = None
        if result.status == "ok" and result.data is not None:
            entities = [
                deserialize_entity(item["resource_type"], item["resource"])
                for item in result.data["items"]
            ]
        return self._client_result(result, entities)

    @staticmethod
    def _client_result(result: GatewayResult, data: Any) -> ClientResult[Any]:
        return ClientResult(
            status=result.status,
            changed=result.changed,
            message=result.message,
            findings=result.findings,
            transaction_id=result.transaction_id,
            data=data,
        )


__all__ = ["_EpistemeClientCore"]
