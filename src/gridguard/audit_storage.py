"""Transactional SQLite audit ledger with optional external checkpoints.

Without checkpoint configuration, this provides a durable SHA-256 hash chain.
With checkpoint configuration, the trusted checkpoint store and signer must be
independently protected from the SQLite database.

An uncheckpointed tail is rejected on startup. Recovery must be explicit;
the ledger never silently promotes untrusted events to a trusted checkpoint.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import sqlite3
import threading
import time
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from .audit import (
    _GENESIS_HASH,
    AUDIT_SCHEMA_VERSION,
    AuditEvent,
    AuditIntegrityError,
    AuditValidationError,
    _identifier,
    _utc,
    canonical_payload,
)
from .audit_checkpoint import (
    CheckpointError,
    CheckpointIntegrityError,
    CheckpointSigner,
    CheckpointStore,
    create_checkpoint,
    verify_checkpoint,
)


class SQLiteAuditLedger:
    """Durable audit ledger with optional independently trusted checkpoints."""

    def __init__(
        self,
        database_path: str | Path,
        *,
        busy_timeout_ms: int = 5_000,
        checkpoint_store: CheckpointStore | None = None,
        checkpoint_signer: CheckpointSigner | None = None,
        ledger_id: str | None = None,
    ) -> None:
        if (
            isinstance(busy_timeout_ms, bool)
            or not isinstance(busy_timeout_ms, int)
            or busy_timeout_ms < 1
        ):
            raise ValueError("busy_timeout_ms must be a positive integer.")

        raw_path = str(database_path)
        if not raw_path.strip():
            raise ValueError("database_path must not be empty.")

        if (checkpoint_store is None) != (checkpoint_signer is None):
            raise ValueError("checkpoint_store and checkpoint_signer must be configured together.")

        if checkpoint_store is not None:
            if not isinstance(ledger_id, str) or not ledger_id.strip():
                raise ValueError("A non-empty ledger_id is required when checkpoints are enabled.")
            self._ledger_id = ledger_id
        else:
            if ledger_id is not None:
                raise ValueError("ledger_id can only be supplied when checkpoints are enabled.")
            self._ledger_id = None

        self._checkpoint_store = checkpoint_store
        self._checkpoint_signer = checkpoint_signer
        self._lock = threading.RLock()
        self._closed = False

        if raw_path != ":memory:":
            Path(raw_path).parent.mkdir(parents=True, exist_ok=True)

        self._connection = sqlite3.connect(
            raw_path,
            timeout=busy_timeout_ms / 1000,
            isolation_level=None,
            check_same_thread=False,
        )
        self._connection.row_factory = sqlite3.Row

        try:
            self._connection.execute(f"PRAGMA busy_timeout = {busy_timeout_ms}")
            self._connection.execute("PRAGMA foreign_keys = ON")
            self._connection.execute("PRAGMA synchronous = FULL")

            if raw_path != ":memory:":
                # Concurrent connections may contend while SQLite changes the
                # journal mode. Retry only lock errors, bounded by the same
                # timeout configured for ordinary database operations.
                deadline = time.monotonic() + busy_timeout_ms / 1000
                while True:
                    try:
                        self._connection.execute("PRAGMA journal_mode = WAL")
                        break
                    except sqlite3.OperationalError as exc:
                        if "locked" not in str(exc).lower() or time.monotonic() >= deadline:
                            raise
                        time.sleep(0.05)

            self._create_schema()
            self.verify()

            if self._checkpoint_store is not None:
                # In checkpointed mode, verify head against external anchor
                self._verify_or_initialize_checkpoint()
        except Exception:
            self._connection.close()
            self._closed = True
            raise

    def _ensure_open(self) -> None:
        if self._closed:
            raise RuntimeError("The audit ledger is closed.")

    def _create_schema(self) -> None:
        with self._lock:
            self._connection.execute(
                """
                CREATE TABLE IF NOT EXISTS audit_events (
                    sequence INTEGER PRIMARY KEY,
                    event_id TEXT NOT NULL UNIQUE,
                    occurred_at TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    actor_id TEXT NOT NULL,
                    correlation_id TEXT NOT NULL,
                    subject_type TEXT NOT NULL,
                    subject_id TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    previous_hash TEXT NOT NULL,
                    event_hash TEXT NOT NULL,
                    schema_version TEXT NOT NULL
                )
                """
            )
            self._connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_audit_correlation_id "
                "ON audit_events(correlation_id)"
            )

    @staticmethod
    def _row_to_event(row: sqlite3.Row) -> AuditEvent:
        try:
            return AuditEvent(
                sequence=row["sequence"],
                event_id=row["event_id"],
                occurred_at=datetime.fromisoformat(row["occurred_at"]),
                event_type=row["event_type"],
                actor_id=row["actor_id"],
                correlation_id=row["correlation_id"],
                subject_type=row["subject_type"],
                subject_id=row["subject_id"],
                payload_json=row["payload_json"],
                previous_hash=row["previous_hash"],
                event_hash=row["event_hash"],
                schema_version=row["schema_version"],
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise AuditIntegrityError("An audit database row contains invalid event data.") from exc

    @staticmethod
    def _verify_rows(rows: list[sqlite3.Row]) -> bool:
        previous_hash = _GENESIS_HASH

        for expected_sequence, row in enumerate(rows, start=1):
            event = SQLiteAuditLedger._row_to_event(row)

            if event.sequence != expected_sequence or event.previous_hash != previous_hash:
                raise AuditIntegrityError(
                    f"Audit chain link/sequence failure at event {expected_sequence}."
                )

            try:
                payload = json.loads(event.payload_json)
                if (
                    not isinstance(payload, dict)
                    or canonical_payload(payload) != event.payload_json
                ):
                    raise AuditIntegrityError(
                        f"Non-canonical audit payload at event {expected_sequence}."
                    )
            except (json.JSONDecodeError, AuditValidationError) as exc:
                raise AuditIntegrityError(
                    f"Invalid audit payload at event {expected_sequence}."
                ) from exc

            expected_hash = hashlib.sha256(event.hash_material()).hexdigest()
            if not hmac.compare_digest(expected_hash, event.event_hash):
                raise AuditIntegrityError(f"Audit hash mismatch at event {expected_sequence}.")

            previous_hash = event.event_hash

        return True

    def _read_rows(self) -> list[sqlite3.Row]:
        return self._connection.execute("SELECT * FROM audit_events ORDER BY sequence").fetchall()

    def _read_last_row(self) -> sqlite3.Row | None:
        return self._connection.execute(
            "SELECT * FROM audit_events ORDER BY sequence DESC LIMIT 1"
        ).fetchone()

    @staticmethod
    def _verify_row(row: sqlite3.Row) -> AuditEvent:
        """Verify the integrity of a single audit row."""
        event = SQLiteAuditLedger._row_to_event(row)
        try:
            payload = json.loads(event.payload_json)
            if not isinstance(payload, dict) or canonical_payload(payload) != event.payload_json:
                raise AuditIntegrityError(f"Non-canonical audit payload at event {event.sequence}.")
        except (json.JSONDecodeError, AuditValidationError) as exc:
            raise AuditIntegrityError(f"Invalid audit payload at event {event.sequence}.") from exc

        expected_hash = hashlib.sha256(event.hash_material()).hexdigest()
        if not hmac.compare_digest(expected_hash, event.event_hash):
            raise AuditIntegrityError(f"Audit hash mismatch at event {event.sequence}.")
        return event

    @staticmethod
    def _head_from_rows(rows: list[sqlite3.Row]) -> tuple[int, str]:

        if not rows:
            return 0, _GENESIS_HASH
        return int(rows[-1]["sequence"]), str(rows[-1]["event_hash"])

    def _verify_or_initialize_checkpoint(self) -> None:
        """Validate external trust state; initialize only a genuinely empty ledger."""
        assert self._checkpoint_store is not None
        assert self._checkpoint_signer is not None
        assert self._ledger_id is not None

        with self._lock:
            last = self._read_last_row()
            current_sequence, current_hash = (
                (0, _GENESIS_HASH)
                if last is None
                else (int(last["sequence"]), str(last["event_hash"]))
            )
            checkpoint = self._checkpoint_store.load(self._ledger_id)

            if checkpoint is None:
                if last is not None:
                    raise CheckpointIntegrityError(
                        "No trusted checkpoint exists for this non-empty ledger. "
                        "Refusing to trust existing events automatically."
                    )

                genesis = create_checkpoint(
                    ledger_id=self._ledger_id,
                    sequence=0,
                    head_hash=_GENESIS_HASH,
                    signer=self._checkpoint_signer,
                )
                self._checkpoint_store.compare_and_set(self._ledger_id, None, genesis)
                return

            verify_checkpoint(
                checkpoint,
                expected_ledger_id=self._ledger_id,
                signer=self._checkpoint_signer,
            )

            if current_sequence < checkpoint.sequence:
                raise CheckpointIntegrityError(
                    "Audit database rollback detected: database is behind the trusted checkpoint."
                )

            if current_sequence == checkpoint.sequence:
                if current_hash != checkpoint.head_hash:
                    raise CheckpointIntegrityError(
                        "Audit database head conflicts with the trusted checkpoint."
                    )
                return

            raise CheckpointIntegrityError(
                "Audit database contains events beyond the trusted checkpoint. "
                "Explicit recovery is required; automatic promotion is forbidden."
            )

    def _publish_checkpoint(self, event: AuditEvent) -> None:
        """Advance the trusted external checkpoint using compare-and-set."""
        if self._checkpoint_store is None:
            return

        assert self._checkpoint_signer is not None
        assert self._ledger_id is not None

        previous = self._checkpoint_store.load(self._ledger_id)
        if previous is None:
            raise CheckpointIntegrityError("Trusted checkpoint disappeared during append.")

        verify_checkpoint(
            previous,
            expected_ledger_id=self._ledger_id,
            signer=self._checkpoint_signer,
        )

        if previous.sequence != event.sequence - 1 or previous.head_hash != event.previous_hash:
            raise CheckpointIntegrityError(
                "Trusted checkpoint changed or is inconsistent with the new event."
            )

        replacement = create_checkpoint(
            ledger_id=self._ledger_id,
            sequence=event.sequence,
            head_hash=event.event_hash,
            signer=self._checkpoint_signer,
        )
        self._checkpoint_store.compare_and_set(self._ledger_id, previous, replacement)

    @property
    def events(self) -> tuple[AuditEvent, ...]:
        """Return a sequence-ordered snapshot of persisted events."""
        with self._lock:
            self._ensure_open()
            rows = self._read_rows()
            return tuple(self._row_to_event(row) for row in rows)

    def append(
        self,
        *,
        occurred_at: datetime,
        event_type: str,
        actor_id: str,
        correlation_id: str,
        subject_type: str,
        subject_id: str,
        payload: Mapping[str, Any],
        event_id: str | None = None,
    ) -> AuditEvent:
        """Validate, verify, and append one event atomically."""
        timestamp = _utc(occurred_at)
        normalized_event_type = _identifier(event_type, "event_type")
        normalized_actor = _identifier(actor_id, "actor_id")
        normalized_correlation = _identifier(correlation_id, "correlation_id")
        normalized_subject_type = _identifier(subject_type, "subject_type")
        normalized_subject_id = _identifier(subject_id, "subject_id")
        normalized_event_id = _identifier(event_id or str(uuid4()), "event_id")
        payload_json = canonical_payload(payload)

        with self._lock:
            self._ensure_open()

            try:
                self._connection.execute("BEGIN IMMEDIATE")
                last = self._read_last_row()

                if last is not None:
                    # Verify the immediate preceding head to guarantee chain continuity in O(1)
                    self._verify_row(last)

                if self._checkpoint_store is not None:
                    # Ensure no pre-existing uncheckpointed tail is extended.
                    self._verify_or_initialize_checkpoint()

                sequence = 1 if last is None else int(last["sequence"]) + 1
                previous_hash = _GENESIS_HASH if last is None else str(last["event_hash"])

                provisional = AuditEvent(
                    sequence=sequence,
                    event_id=normalized_event_id,
                    occurred_at=timestamp,
                    event_type=normalized_event_type,
                    actor_id=normalized_actor,
                    correlation_id=normalized_correlation,
                    subject_type=normalized_subject_type,
                    subject_id=normalized_subject_id,
                    payload_json=payload_json,
                    previous_hash=previous_hash,
                    event_hash="",
                    schema_version=AUDIT_SCHEMA_VERSION,
                )
                event_hash = hashlib.sha256(provisional.hash_material()).hexdigest()

                event = AuditEvent(
                    sequence=provisional.sequence,
                    event_id=provisional.event_id,
                    occurred_at=provisional.occurred_at,
                    event_type=provisional.event_type,
                    actor_id=provisional.actor_id,
                    correlation_id=provisional.correlation_id,
                    subject_type=provisional.subject_type,
                    subject_id=provisional.subject_id,
                    payload_json=provisional.payload_json,
                    previous_hash=provisional.previous_hash,
                    event_hash=event_hash,
                    schema_version=provisional.schema_version,
                )

                self._connection.execute(
                    """
                    INSERT INTO audit_events (
                        sequence, event_id, occurred_at, event_type, actor_id,
                        correlation_id, subject_type, subject_id, payload_json,
                        previous_hash, event_hash, schema_version
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        event.sequence,
                        event.event_id,
                        event.occurred_at.isoformat(timespec="microseconds"),
                        event.event_type,
                        event.actor_id,
                        event.correlation_id,
                        event.subject_type,
                        event.subject_id,
                        event.payload_json,
                        event.previous_hash,
                        event.event_hash,
                        event.schema_version,
                    ),
                )
                self._connection.execute("COMMIT")

            except sqlite3.IntegrityError as exc:
                if self._connection.in_transaction:
                    self._connection.execute("ROLLBACK")

                message = str(exc).lower()
                if "event_id" in message or "unique" in message:
                    raise AuditValidationError(
                        "event_id already exists in the audit ledger."
                    ) from exc

                raise AuditIntegrityError(
                    "Audit event could not be committed due to a storage constraint."
                ) from exc

            except Exception:
                if self._connection.in_transaction:
                    self._connection.execute("ROLLBACK")
                raise

            # The database commit has happened. If the external checkpoint
            # update fails, fail closed: do not report a successful append.
            # Startup will reject the uncheckpointed tail until explicitly
            # reconciled by a trusted operational recovery procedure.
            try:
                self._publish_checkpoint(event)
            except CheckpointError:
                raise
            except Exception as exc:
                raise CheckpointIntegrityError(
                    "Event committed, but publishing its trusted checkpoint failed. "
                    "Ledger requires explicit recovery."
                ) from exc

            return event

    def verify(self) -> bool:
        """Verify sequence continuity, payloads, links, and event hashes."""
        with self._lock:
            self._ensure_open()
            rows = self._read_rows()
            return self._verify_rows(rows)

    def close(self) -> None:
        """Close this ledger's database connection."""
        with self._lock:
            if not self._closed:
                self._connection.close()
                self._closed = True

    def __enter__(self) -> SQLiteAuditLedger:
        self._ensure_open()
        return self

    def __exit__(
        self,
        exc_type: object,
        exc: object,
        traceback: object,
    ) -> None:
        self.close()
