"""Independent trust-boundary primitives for GRIDGUARD AI audit checkpoints.

A checkpoint records the latest trusted audit sequence and hash. Its signing
key and checkpoint store must be protected independently of the audit database.

The included HMAC signer and in-memory store are building blocks for testing
and integration. The in-memory store is NOT durable and is NOT suitable for
production rollback protection.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
from dataclasses import dataclass
from typing import Protocol

_CHECKPOINT_VERSION = 1
_HASH_PATTERN = re.compile(r"^[0-9a-f]{64}$")


class CheckpointError(RuntimeError):
    """Base error for checkpoint creation, validation, or trust failures."""


class CheckpointIntegrityError(CheckpointError):
    """A checkpoint is invalid, unauthenticated, stale, or inconsistent."""


class CheckpointConfigurationError(CheckpointError):
    """Checkpoint configuration is incomplete or unsafe."""


@dataclass(frozen=True, slots=True)
class AuditCheckpoint:
    """Signed claim about the trusted head of an audit ledger."""

    ledger_id: str
    sequence: int
    head_hash: str
    signature: str
    version: int = _CHECKPOINT_VERSION

    def unsigned_material(self) -> bytes:
        """Return deterministic bytes covered by the signature."""
        payload = {
            "version": self.version,
            "ledger_id": self.ledger_id,
            "sequence": self.sequence,
            "head_hash": self.head_hash,
        }
        return json.dumps(
            payload,
            ensure_ascii=True,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")


class CheckpointSigner(Protocol):
    """Interface for a separately protected checkpoint signing mechanism."""

    def sign(self, material: bytes) -> str:
        """Authenticate checkpoint material."""

    def verify(self, material: bytes, signature: str) -> bool:
        """Verify checkpoint authenticity."""


class CheckpointStore(Protocol):
    """Interface for storage independent of the audit SQLite database."""

    def load(self, ledger_id: str) -> AuditCheckpoint | None:
        """Load the current trusted checkpoint, if one exists."""

    def compare_and_set(
        self,
        ledger_id: str,
        expected: AuditCheckpoint | None,
        replacement: AuditCheckpoint,
    ) -> None:
        """Atomically replace a checkpoint only if its prior value matches."""


class HMACCheckpointSigner:
    """HMAC-SHA256 signer for controlled environments and integration tests.

    In production, load the key from a secret manager or use a KMS-backed
    signer. Do not store the key alongside the audit database or checkpoint.
    """

    def __init__(self, key: bytes) -> None:
        if not isinstance(key, bytes) or len(key) < 32:
            raise CheckpointConfigurationError(
                "The checkpoint HMAC key must contain at least 32 bytes."
            )
        self._key = bytes(key)

    def sign(self, material: bytes) -> str:
        if not isinstance(material, bytes):
            raise TypeError("material must be bytes.")
        return hmac.new(self._key, material, hashlib.sha256).hexdigest()

    def verify(self, material: bytes, signature: str) -> bool:
        if not isinstance(signature, str) or not _HASH_PATTERN.fullmatch(signature):
            return False
        expected = self.sign(material)
        return hmac.compare_digest(expected, signature)


def create_checkpoint(
    *,
    ledger_id: str,
    sequence: int,
    head_hash: str,
    signer: CheckpointSigner,
) -> AuditCheckpoint:
    """Create a signed checkpoint for a verified ledger head."""
    if not isinstance(ledger_id, str) or not ledger_id.strip():
        raise CheckpointConfigurationError("ledger_id must not be empty.")

    if isinstance(sequence, bool) or not isinstance(sequence, int) or sequence < 0:
        raise CheckpointIntegrityError("Checkpoint sequence must be a non-negative integer.")

    if not isinstance(head_hash, str) or not _HASH_PATTERN.fullmatch(head_hash):
        raise CheckpointIntegrityError("head_hash must be a lowercase SHA-256 digest.")

    unsigned = AuditCheckpoint(
        ledger_id=ledger_id,
        sequence=sequence,
        head_hash=head_hash,
        signature="",
    )
    signature = signer.sign(unsigned.unsigned_material())

    return AuditCheckpoint(
        ledger_id=unsigned.ledger_id,
        sequence=unsigned.sequence,
        head_hash=unsigned.head_hash,
        signature=signature,
        version=unsigned.version,
    )


def verify_checkpoint(
    checkpoint: AuditCheckpoint,
    *,
    expected_ledger_id: str,
    signer: CheckpointSigner,
) -> bool:
    """Validate checkpoint fields and verify its signature."""
    if not isinstance(checkpoint, AuditCheckpoint):
        raise CheckpointIntegrityError("Checkpoint has an unsupported type.")

    if checkpoint.version != _CHECKPOINT_VERSION:
        raise CheckpointIntegrityError("Unsupported checkpoint version.")

    if checkpoint.ledger_id != expected_ledger_id:
        raise CheckpointIntegrityError("Checkpoint belongs to a different ledger.")

    if (
        isinstance(checkpoint.sequence, bool)
        or not isinstance(checkpoint.sequence, int)
        or checkpoint.sequence < 0
    ):
        raise CheckpointIntegrityError("Invalid checkpoint sequence.")

    if not isinstance(checkpoint.head_hash, str) or not _HASH_PATTERN.fullmatch(
        checkpoint.head_hash
    ):
        raise CheckpointIntegrityError("Invalid checkpoint head hash.")

    if not signer.verify(checkpoint.unsigned_material(), checkpoint.signature):
        raise CheckpointIntegrityError("Checkpoint signature verification failed.")

    return True


class InMemoryCheckpointStore:
    """Thread-safe checkpoint store for tests only; it is not durable."""

    def __init__(self) -> None:
        import threading

        self._lock = threading.RLock()
        self._checkpoints: dict[str, AuditCheckpoint] = {}

    def load(self, ledger_id: str) -> AuditCheckpoint | None:
        with self._lock:
            return self._checkpoints.get(ledger_id)

    def compare_and_set(
        self,
        ledger_id: str,
        expected: AuditCheckpoint | None,
        replacement: AuditCheckpoint,
    ) -> None:
        with self._lock:
            current = self._checkpoints.get(ledger_id)
            if current != expected:
                raise CheckpointIntegrityError(
                    "Checkpoint changed concurrently or expected head is stale."
                )
            if replacement.ledger_id != ledger_id:
                raise CheckpointIntegrityError("Replacement checkpoint ledger ID does not match.")
            self._checkpoints[ledger_id] = replacement
