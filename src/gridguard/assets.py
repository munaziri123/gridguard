"""Power grid asset models and registry for GRIDGUARD AI digital twin.

Stage 2: Grid Data and Digital-Twin Foundation.
Provides immutable, strongly typed representations of power system assets
and an in-memory asset registry with versioning and validation.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import (
    AwareDatetime,
    Field,
    StrictBool,
    StrictFloat,
    StrictStr,
    field_validator,
)

from gridguard.contracts import (
    CanonicalIdentifier,
    ContractModel,
    _normalize_utc,
    _validate_identifier,
    _validate_nonempty_text,
)


class AssetKind(StrEnum):
    """Categorization of power system assets."""

    SUBSTATION = "substation"
    BUS = "bus"
    TRANSFORMER = "transformer"
    TRANSMISSION_LINE = "transmission_line"
    FEEDER = "feeder"
    BREAKER = "breaker"
    SWITCH = "switch"
    GENERATOR = "generator"
    RENEWABLE_GENERATOR = "renewable_generator"


class VoltageLevel(StrEnum):
    """Standardized transmission and distribution voltage classes in Rwanda/regional grid."""

    HV_220KV = "220kV"
    HV_110KV = "110kV"
    MV_30KV = "30kV"
    MV_15KV = "15kV"
    LV_0_4KV = "0.4kV"
    UNKNOWN = "unknown"


class OperationalState(StrEnum):
    """Equipment operational status."""

    IN_SERVICE = "in_service"
    OUT_OF_SERVICE = "out_of_service"
    MAINTENANCE = "maintenance"
    DECOMMISSIONED = "decommissioned"


class RenewableType(StrEnum):
    """Primary energy source for renewable generators."""

    HYDRO = "hydro"
    SOLAR = "solar"
    METHANE_GAS = "methane_gas"
    BIOMASS = "biomass"
    PEAT = "peat"
    OTHER = "other"


PositiveFloat = Annotated[StrictFloat, Field(gt=0, allow_inf_nan=False)]
NonNegativeFloat = Annotated[StrictFloat, Field(ge=0, allow_inf_nan=False)]


class BaseGridAsset(ContractModel):
    """Common foundational properties for all electrical grid physical assets."""

    asset_id: CanonicalIdentifier
    name: Annotated[StrictStr, Field(min_length=1, max_length=256)]
    network_id: CanonicalIdentifier
    kind: AssetKind
    operational_state: OperationalState = OperationalState.IN_SERVICE
    substation_id: CanonicalIdentifier | None = None
    created_at: AwareDatetime
    effective_from: AwareDatetime
    effective_until: AwareDatetime | None = None

    @field_validator("asset_id", "network_id", "substation_id")
    @classmethod
    def validate_canonical_ids(cls, value: str | None) -> str | None:
        return _validate_identifier(value) if value is not None else None

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        return _validate_nonempty_text(value)

    @field_validator("created_at", "effective_from", "effective_until")
    @classmethod
    def normalize_dates(cls, value: datetime | None) -> datetime | None:
        return _normalize_utc(value) if value is not None else None


class SubstationAsset(BaseGridAsset):
    """High-voltage or medium-voltage transmission/distribution substation."""

    kind: Literal[AssetKind.SUBSTATION] = AssetKind.SUBSTATION
    nominal_voltage_kv: PositiveFloat
    latitude: StrictFloat | None = None
    longitude: StrictFloat | None = None

    @field_validator("latitude")
    @classmethod
    def validate_lat(cls, val: float | None) -> float | None:
        if val is not None and not (-90.0 <= val <= 90.0):
            raise ValueError("Latitude must be between -90 and 90 degrees.")
        return val

    @field_validator("longitude")
    @classmethod
    def validate_lon(cls, val: float | None) -> float | None:
        if val is not None and not (-180.0 <= val <= 180.0):
            raise ValueError("Longitude must be between -180 and 180 degrees.")
        return val


class BusAsset(BaseGridAsset):
    """Substation electrical node / busbar."""

    kind: Literal[AssetKind.BUS] = AssetKind.BUS
    substation_id: CanonicalIdentifier
    nominal_voltage_kv: PositiveFloat
    voltage_level: VoltageLevel = VoltageLevel.UNKNOWN


class TransformerAsset(BaseGridAsset):
    """Power or distribution transformer connecting two voltage nodes."""

    kind: Literal[AssetKind.TRANSFORMER] = AssetKind.TRANSFORMER
    substation_id: CanonicalIdentifier
    from_bus_id: CanonicalIdentifier
    to_bus_id: CanonicalIdentifier
    rated_mva: PositiveFloat
    primary_voltage_kv: PositiveFloat
    secondary_voltage_kv: PositiveFloat
    reactance_pu: PositiveFloat = 0.1
    resistance_pu: NonNegativeFloat = 0.01

    @field_validator("from_bus_id", "to_bus_id")
    @classmethod
    def validate_terminal_ids(cls, value: str) -> str:
        return _validate_identifier(value)


class TransmissionLineAsset(BaseGridAsset):
    """High-voltage transmission branch linking substations or buses."""

    kind: Literal[AssetKind.TRANSMISSION_LINE] = AssetKind.TRANSMISSION_LINE
    from_substation_id: CanonicalIdentifier
    to_substation_id: CanonicalIdentifier
    from_bus_id: CanonicalIdentifier
    to_bus_id: CanonicalIdentifier
    voltage_kv: PositiveFloat
    length_km: PositiveFloat
    thermal_rating_mva: PositiveFloat
    resistance_ohm_per_km: NonNegativeFloat = 0.05
    reactance_ohm_per_km: PositiveFloat = 0.3

    @field_validator("from_substation_id", "to_substation_id", "from_bus_id", "to_bus_id")
    @classmethod
    def validate_endpoints(cls, value: str) -> str:
        return _validate_identifier(value)


class FeederAsset(BaseGridAsset):
    """Medium-voltage radial or ring distribution feeder."""

    kind: Literal[AssetKind.FEEDER] = AssetKind.FEEDER
    substation_id: CanonicalIdentifier
    from_bus_id: CanonicalIdentifier
    voltage_kv: PositiveFloat
    rated_current_amps: PositiveFloat

    @field_validator("from_bus_id")
    @classmethod
    def validate_feeder_bus(cls, value: str) -> str:
        return _validate_identifier(value)


class SwitchingDeviceAsset(BaseGridAsset):
    """Circuit breaker, disconnector, or load-break switch."""

    kind: Literal[AssetKind.BREAKER, AssetKind.SWITCH]
    substation_id: CanonicalIdentifier
    bus_id: CanonicalIdentifier
    is_closed: StrictBool = True
    rated_current_amps: PositiveFloat
    breaking_capacity_ka: PositiveFloat | None = None

    @field_validator("bus_id")
    @classmethod
    def validate_switch_bus(cls, value: str) -> str:
        return _validate_identifier(value)


class GeneratorAsset(BaseGridAsset):
    """Conventional power plant generation unit (e.g. thermal, hydro)."""

    kind: Literal[AssetKind.GENERATOR] = AssetKind.GENERATOR
    substation_id: CanonicalIdentifier
    bus_id: CanonicalIdentifier
    rated_mw: PositiveFloat
    min_mw: NonNegativeFloat = 0.0
    max_mvar: StrictFloat
    min_mvar: StrictFloat

    @field_validator("bus_id")
    @classmethod
    def validate_gen_bus(cls, value: str) -> str:
        return _validate_identifier(value)


class RenewableGeneratorAsset(BaseGridAsset):
    """Renewable generator (e.g. Solar PV, Hydro, Lake Kivu Methane extraction)."""

    kind: Literal[AssetKind.RENEWABLE_GENERATOR] = AssetKind.RENEWABLE_GENERATOR
    substation_id: CanonicalIdentifier
    bus_id: CanonicalIdentifier
    source_type: RenewableType
    installed_capacity_mw: PositiveFloat
    is_dispatchable: StrictBool = False

    @field_validator("bus_id")
    @classmethod
    def validate_renewable_bus(cls, value: str) -> str:
        return _validate_identifier(value)


GridAsset = (
    SubstationAsset
    | BusAsset
    | TransformerAsset
    | TransmissionLineAsset
    | FeederAsset
    | SwitchingDeviceAsset
    | GeneratorAsset
    | RenewableGeneratorAsset
)


class AssetRegistry:
    """Thread-safe, validated in-memory repository of physical power grid assets."""

    def __init__(self) -> None:
        self._assets: dict[str, GridAsset] = {}

    def register(self, asset: GridAsset) -> None:
        """Register or update an asset in the registry."""
        if not isinstance(asset, BaseGridAsset):
            raise TypeError("asset must be an instance of BaseGridAsset")
        if asset.asset_id in self._assets:
            raise ValueError(f"Asset with id '{asset.asset_id}' is already registered.")
        self._assets[asset.asset_id] = asset

    def get(self, asset_id: str) -> GridAsset | None:
        """Retrieve an asset by unique identifier."""
        return self._assets.get(asset_id)

    def get_by_kind(self, kind: AssetKind) -> tuple[GridAsset, ...]:
        """Query assets by kind (e.g. all substations or all lines)."""
        return tuple(a for a in self._assets.values() if a.kind == kind)

    def get_by_substation(self, substation_id: str) -> tuple[GridAsset, ...]:
        """Query all equipment belonging to (or representing) a specific substation."""
        return tuple(
            a
            for a in self._assets.values()
            if a.asset_id == substation_id or getattr(a, "substation_id", None) == substation_id
        )

    def all_assets(self) -> tuple[GridAsset, ...]:
        """Return an immutable snapshot of all registered assets."""
        return tuple(self._assets.values())

    def count(self) -> int:
        """Total number of registered assets."""
        return len(self._assets)
