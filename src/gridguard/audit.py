"""Tamper-evident audit primitives for GRIDGUARD AI.

This module provides canonical event serialization and an in-memory hash chain.
It is NOT durable storage, an authenticated identity provider, or a guarantee of
immutability against an attacker who can rewrite the entire chain. Production
use requires an independently protected persistence/signer boundary.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

AUDIT_SCHEMA_VERSION = "1.0.0"
_GENESIS_HASH = "0" * 64
_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")
_MAX_PAYLOAD_BYTES = 65_536


class AuditValidationError(ValueError):
    """An audit event could not be safely validated or serialized."""


class AuditIntegrityError(RuntimeError):
    """An audit chain failed integrity verification."""


def _identifier(value: str, field_name: str) -> str:
    if not isinstance(value, str) or not _ID_PATTERN.fullmatch(value):
        raise AuditValidationError(f"{field_name} must be a valid 1-128 character identifier.")
    return value


def _utc(value: datetime) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise AuditValidationError("occurred_at must be a timezone-aware datetime.")
    return value.astimezone(UTC)


def _reject_non_json(value: Any, path: str = "payload") -> None:
    """Reject values JSON would coerce, omit, or serialize non-portably."""
    if value is None or isinstance(value, (str, bool, int)):
        if isinstance(value, str) and any(ord(ch) < 32 and ch not in "\t\n\r" for ch in value):
            raise AuditValidationError(f"{path} contains unsupported control characters.")
        return
    if isinstance(value, float):
        if not math.isfinite(value):
            raise AuditValidationError(f"{path} contains a non-finite number.")
        return
    if isinstance(value, list):
        for index, item in enumerate(value):
            _reject_non_json(item, f"{path}[{index}]")
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise AuditValidationError(f"{path} object keys must be strings.")
            _reject_non_json(key, f"{path}.<key>")
            _reject_non_json(item, f"{path}.{key}")
        return
    raise AuditValidationError(f"{path} contains an unsupported value type.")


def canonical_payload(payload: Mapping[str, Any]) -> str:
    """Return bounded, deterministic JSON for a JSON-compatible mapping."""
    if not isinstance(payload, Mapping):
        raise AuditValidationError("payload must be a mapping.")
    try:
        copied = dict(payload)
        _reject_non_json(copied)
        encoded = json.dumps(
            copied,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        )
    except AuditValidationError:
        raise
    except Exception as exc:
        raise AuditValidationError("payload could not be safely serialized.") from exc
    if len(encoded.encode("utf-8")) > _MAX_PAYLOAD_BYTES:
        raise AuditValidationError("payload exceeds the configured audit payload limit.")
    return encoded


@dataclass(frozen=True, slots=True)
class AuditEvent:
    """One normalized event in a hash-linked audit sequence."""

    sequence: int
    event_id: str
    occurred_at: datetime
    event_type: str
    actor_id: str
    correlation_id: str
    subject_type: str
    subject_id: str
    payload_json: str
    previous_hash: str
    event_hash: str
    schema_version: str = AUDIT_SCHEMA_VERSION

    def hash_material(self) -> bytes:
        material = {
            "schema_version": self.schema_version,
            "sequence": self.sequence,
            "event_id": self.event_id,
            "occurred_at": self.occurred_at.astimezone(UTC).isoformat(timespec="microseconds"),
            "event_type": self.event_type,
            "actor_id": self.actor_id,
            "correlation_id": self.correlation_id,
            "subject_type": self.subject_type,
            "subject_id": self.subject_id,
            "payload_json": self.payload_json,
            "previous_hash": self.previous_hash,
        }
        return json.dumps(
            material, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")


@dataclass(slots=True)
class InMemoryAuditLedger:
    """Single-process audit chain for development and tests, not production storage."""

    _events: list[AuditEvent] = field(default_factory=list, repr=False)

    @property
    def events(self) -> tuple[AuditEvent, ...]:
        """Return an immutable snapshot of the event sequence."""
        return tuple(self._events)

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
        timestamp = _utc(occurred_at)
        normalized_event_type = _identifier(event_type, "event_type")
        normalized_actor = _identifier(actor_id, "actor_id")
        normalized_correlation = _identifier(correlation_id, "correlation_id")
        normalized_subject_type = _identifier(subject_type, "subject_type")
        normalized_subject_id = _identifier(subject_id, "subject_id")
        normalized_event_id = _identifier(event_id or str(uuid4()), "event_id")
        payload_json = canonical_payload(payload)
        previous_hash = self._events[-1].event_hash if self._events else _GENESIS_HASH

        provisional = AuditEvent(
            sequence=len(self._events) + 1,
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
        )
        self._events.append(event)
        return event

    def verify(self) -> bool:
        """Verify sequence continuity, links, payload canonicality, and event hashes."""
        previous_hash = _GENESIS_HASH
        for expected_sequence, event in enumerate(self._events, start=1):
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
