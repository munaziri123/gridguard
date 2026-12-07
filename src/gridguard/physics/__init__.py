"""Electrical physics and AC power-flow solver package for GRIDGUARD AI."""

from gridguard.physics.dataset_generator import (
    NTLAttackMode,
    NTLDatasetConfig,
    NTLScenarioSample,
    generate_ieee33_ntl_dataset,
    load_normalized_profiles_csv,
)
from gridguard.physics.powerflow import (
    BranchFlowResult,
    FeederLossResidual,
    PowerFlowResult,
    compute_feeder_loss_residual,
    solve_ieee33_powerflow,
    solve_topology_contingency,
)
from gridguard.physics.prepaid_ntl import (
    CustomerBypassAlert,
    PrepaidPurchaseEvent,
    TransformerEnergyReading,
    TransformerNTLAssessment,
    assess_transformer_prepaid_ntl,
)
from gridguard.physics.topology_discovery import (
    TopologyAuditResult,
    TopologyMismatchAlert,
    detect_topology_mismatches,
)
from gridguard.physics.transformer_thermal import (
    TransformerThermalParams,
    TransformerThermalState,
    simulate_transformer_thermal_aging,
)

__all__ = [
    "BranchFlowResult",
    "CustomerBypassAlert",
    "FeederLossResidual",
    "NTLAttackMode",
    "NTLDatasetConfig",
    "NTLScenarioSample",
    "PowerFlowResult",
    "PrepaidPurchaseEvent",
    "TopologyAuditResult",
    "TopologyMismatchAlert",
    "TransformerEnergyReading",
    "TransformerNTLAssessment",
    "TransformerThermalParams",
    "TransformerThermalState",
    "assess_transformer_prepaid_ntl",
    "compute_feeder_loss_residual",
    "detect_topology_mismatches",
    "generate_ieee33_ntl_dataset",
    "load_normalized_profiles_csv",
    "simulate_transformer_thermal_aging",
    "solve_ieee33_powerflow",
    "solve_topology_contingency",
]
