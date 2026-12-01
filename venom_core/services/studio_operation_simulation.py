"""Persistent executor for one fictional Studio entry."""

import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from uuid import UUID, uuid4

from venom_core.api.schemas.studio_operation_simulation import (
    StudioSimulationAction,
    StudioSimulationCommand,
    StudioSimulationOperation,
    StudioSimulationPreview,
    StudioSimulationResult,
    StudioSimulationState,
)
from venom_core.services.studio_operation_file_pilot import StudioOperationFilePilot

_SCHEMA = """
CREATE TABLE IF NOT EXISTS proposals (
    simulation_id TEXT PRIMARY KEY,
    payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS simulated_writes (
    sequence INTEGER PRIMARY KEY,
    simulation_id TEXT NOT NULL,
    operation_id TEXT UNIQUE NOT NULL,
    revision INTEGER NOT NULL,
    value INTEGER NOT NULL,
    receipt_id TEXT
);
CREATE INDEX IF NOT EXISTS simulated_writes_by_simulation
    ON simulated_writes(simulation_id, sequence DESC);
"""


class StudioOperationSimulation:
    """Bind the simulated executor and its receipt to one SQLite transaction."""

    def __init__(
        self, path: Path, *, pilot: StudioOperationFilePilot | None = None
    ) -> None:
        self._path = path
        self._pilot = pilot

    @contextmanager
    def _transaction(self, *, write: bool) -> Iterator[sqlite3.Connection]:
        self._path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with closing(sqlite3.connect(self._path, timeout=5.0)) as db:
            db.row_factory = sqlite3.Row
            db.executescript(_SCHEMA)
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            with db:
                yield db

    def state(self, simulation: UUID) -> StudioSimulationResult:
        with self._transaction(write=False) as db:
            return StudioSimulationResult(
                state=_snapshot(db, simulation.hex, self._pilot)
            )

    def apply(
        self, simulation: UUID, action: StudioSimulationAction
    ) -> StudioSimulationResult:
        with self._transaction(write=True) as db:
            key = simulation.hex
            current = _snapshot(db, key, self._pilot)
            changed = _apply(db, key, current, action, self._pilot)
            return StudioSimulationResult(
                state=_snapshot(db, key, self._pilot) if changed else current,
                changed=changed,
            )


def _snapshot(
    db: sqlite3.Connection, key: str, pilot: StudioOperationFilePilot | None
) -> StudioSimulationState:
    proposal = db.execute(
        "SELECT payload FROM proposals WHERE simulation_id = ?", (key,)
    ).fetchone()
    operation = (
        StudioSimulationOperation.model_validate_json(proposal["payload"])
        if proposal
        else None
    )
    if pilot is not None:
        entry = pilot.read()
        if entry is None:
            return StudioSimulationState(mode="filePilot", operation=operation)
        if entry.simulation_id.hex == key:
            operation = StudioSimulationOperation(
                id=entry.operation_id,
                revision=entry.revision,
                before=entry.before,
                value=entry.value,
                lose_receipt=False,
                status="confirmed",
                receipt=entry.receipt_id,
            )
        else:
            operation = None
        return StudioSimulationState(
            mode="filePilot", operation=operation, value=entry.value, writes=1
        )
    latest = db.execute(
        """
        SELECT operation_id, revision, value, receipt_id, COUNT(*) OVER () AS writes
        FROM simulated_writes WHERE simulation_id = ?
        ORDER BY sequence DESC LIMIT 1
        """,
        (key,),
    ).fetchone()
    if latest is None:
        return StudioSimulationState(operation=operation)
    if (
        operation is not None
        and operation.id.hex == latest["operation_id"]
        and operation.revision == latest["revision"]
        and operation.value == latest["value"]
    ):
        receipt = UUID(latest["receipt_id"]) if latest["receipt_id"] else None
        operation = operation.model_copy(
            update={
                "status": "confirmed" if receipt else "receiptPending",
                "receipt": receipt,
            }
        )
    return StudioSimulationState(
        value=latest["value"], writes=latest["writes"], operation=operation
    )


def _save_proposal(
    db: sqlite3.Connection, key: str, operation: StudioSimulationOperation
) -> None:
    db.execute(
        """
        INSERT INTO proposals (simulation_id, payload) VALUES (?, ?)
        ON CONFLICT(simulation_id) DO UPDATE SET payload = excluded.payload
        """,
        (key, operation.model_dump_json()),
    )


def _apply(
    db: sqlite3.Connection,
    key: str,
    state: StudioSimulationState,
    action: StudioSimulationAction,
    pilot: StudioOperationFilePilot | None,
) -> bool:
    if pilot is not None and state.writes:
        return False
    operation = state.operation
    expected = action.expected
    if operation is None:
        if expected is not None:
            return False
    elif (
        expected is None
        or operation.id != expected.id
        or operation.revision != expected.revision
    ):
        return False

    if isinstance(action, StudioSimulationPreview):
        if pilot is not None and action.lose_receipt:
            return False
        return _preview(db, key, state, action)
    if operation is None:
        return False
    return _apply_command(db, key, operation, action, pilot)


def _preview(
    db: sqlite3.Connection,
    key: str,
    state: StudioSimulationState,
    action: StudioSimulationPreview,
) -> bool:
    operation = state.operation
    if operation is not None and operation.status != "editing":
        return False
    _save_proposal(
        db,
        key,
        StudioSimulationOperation(
            id=operation.id if operation else uuid4(),
            revision=operation.revision if operation else 1,
            before=state.value,
            value=action.value,
            lose_receipt=action.lose_receipt,
            status="review",
        ),
    )
    return True


def _apply_command(
    db: sqlite3.Connection,
    key: str,
    operation: StudioSimulationOperation,
    action: StudioSimulationCommand,
    pilot: StudioOperationFilePilot | None,
) -> bool:
    match action.kind, operation.status:
        case "edit", "review":
            _save_proposal(
                db,
                key,
                operation.model_copy(
                    update={"revision": operation.revision + 1, "status": "editing"}
                ),
            )
        case "cancel", "editing" | "review":
            _save_proposal(
                db, key, operation.model_copy(update={"status": "cancelled"})
            )
        case "confirm", "review":
            if pilot is not None:
                pilot.execute(UUID(key), operation)
                return True
            db.execute(
                """
                INSERT INTO simulated_writes
                    (simulation_id, operation_id, revision, value, receipt_id)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    key,
                    operation.id.hex,
                    operation.revision,
                    operation.value,
                    None if operation.lose_receipt else uuid4().hex,
                ),
            )
        case "restart", "cancelled" | "confirmed" | "receiptPending":
            db.execute("DELETE FROM proposals WHERE simulation_id = ?", (key,))
        case _:
            return False
    return True
