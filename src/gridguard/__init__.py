"""GRIDGUARD AI: National Power Grid Intelligence Platform.

Root package exports for the operational processing foundation.
"""

from __future__ import annotations

from gridguard.assets import (
    AssetKind,
    AssetRegistry,
    BaseGridAsset,
    BusAsset,
    FeederAsset,
    GeneratorAsset,
    GridAsset,
    OperationalState,
    RenewableGeneratorAsset,
    RenewableType,
    SubstationAsset,
    SwitchingDeviceAsset,
    TransformerAsset,
    TransmissionLineAsset,
    VoltageLevel,
)
from gridguard.audit import (
    AUDIT_SCHEMA_VERSION,
    AuditEvent,
    AuditIntegrityError,
    AuditValidationError,
    InMemoryAuditLedger,
    canonical_payload,
)
from gridguard.audit_checkpoint import (
    AuditCheckpoint,
    CheckpointConfigurationError,
    CheckpointError,
    CheckpointIntegrityError,
    CheckpointSigner,
    CheckpointStore,
    HMACCheckpointSigner,
    InMemoryCheckpointStore,
    create_checkpoint,
    verify_checkpoint,
)
from gridguard.audit_storage import SQLiteAuditLedger
from gridguard.contracts import (
    CONTRACT_SCHEMA_VERSION,
    AssetReference,
    ContractModel,
    DataQuality,
    EventLifecycle,
    EventRecord,
    EventSeverity,
    MeasurementRecord,
    MeasurementUnit,
    TopologyReference,
    TrustLevel,
)
from gridguard.correlation import (
    CorrelationConfig,
    CorrelationGroup,
    CorrelationLink,
    CorrelationResult,
    CorrelationRule,
    correlate_events,
)
from gridguard.dataset import (
    ConfidentialityLevel,
    DataOrigin,
    DataQualityAuditor,
    DatasetManifest,
    DatasetQualityReport,
    DataSourceRegistry,
    SCADALoader,
    SignalQualitySummary,
    TimeSeriesAlignmentEngine,
    TimeSeriesPoint,
    calculate_sha256,
    generate_rwanda_diurnal_dataset,
)
from gridguard.ingestion import (
    IngestionError,
    IngestionErrorCode,
    IngestionResult,
    IngestionStatus,
    TelemetryIngestionBoundary,
)
from gridguard.pipeline import (
    AuditLedger,
    EventProcessingResult,
    ProcessingPipeline,
    ProcessingStatus,
    TelemetryProcessingResult,
)
from gridguard.quality import (
    AssessmentStatus,
    MeasurementQualityPolicy,
    QualityAssessment,
    QualityFinding,
    QualityPolicyConfig,
)
from gridguard.topology import (
    NetworkGraph,
    TopologySnapshot,
    TopologyValidationError,
)

__all__ = [
    # Contracts
    "CONTRACT_SCHEMA_VERSION",
    "AssetReference",
    "ContractModel",
    "DataQuality",
    "EventLifecycle",
    "EventRecord",
    "EventSeverity",
    "MeasurementRecord",
    "MeasurementUnit",
    "TopologyReference",
    "TrustLevel",
    # Quality
    "AssessmentStatus",
    "MeasurementQualityPolicy",
    "QualityAssessment",
    "QualityFinding",
    "QualityPolicyConfig",
    # Ingestion
    "IngestionError",
    "IngestionErrorCode",
    "IngestionResult",
    "IngestionStatus",
    "TelemetryIngestionBoundary",
    # Correlation
    "CorrelationConfig",
    "CorrelationGroup",
    "CorrelationLink",
    "CorrelationResult",
    "CorrelationRule",
    "correlate_events",
    # Audit Primitives
    "AUDIT_SCHEMA_VERSION",
    "AuditEvent",
    "AuditIntegrityError",
    "AuditValidationError",
    "InMemoryAuditLedger",
    "canonical_payload",
    # Audit Checkpoints
    "AuditCheckpoint",
    "CheckpointConfigurationError",
    "CheckpointError",
    "CheckpointIntegrityError",
    "CheckpointSigner",
    "CheckpointStore",
    "HMACCheckpointSigner",
    "InMemoryCheckpointStore",
    "create_checkpoint",
    "verify_checkpoint",
    # Audit Storage
    "SQLiteAuditLedger",
    # Pipeline Orchestration
    "AuditLedger",
    "EventProcessingResult",
    "ProcessingPipeline",
    "ProcessingStatus",
    "TelemetryProcessingResult",
    # Grid Assets (Stage 2)
    "AssetKind",
    "AssetRegistry",
    "BaseGridAsset",
    "BusAsset",
    "FeederAsset",
    "GeneratorAsset",
    "GridAsset",
    "OperationalState",
    "RenewableGeneratorAsset",
    "RenewableType",
    "SubstationAsset",
    "SwitchingDeviceAsset",
    "TransformerAsset",
    "TransmissionLineAsset",
    "VoltageLevel",
    # Digital-Twin Topology (Stage 2)
    "NetworkGraph",
    "TopologySnapshot",
    "TopologyValidationError",
    # National Grid Data Engineering (Stage 3)
    "ConfidentialityLevel",
    "DataOrigin",
    "DataQualityAuditor",
    "DatasetManifest",
    "DatasetQualityReport",
    "DataSourceRegistry",
    "SCADALoader",
    "SignalQualitySummary",
    "TimeSeriesAlignmentEngine",
    "TimeSeriesPoint",
    "calculate_sha256",
    "generate_rwanda_diurnal_dataset",
]
