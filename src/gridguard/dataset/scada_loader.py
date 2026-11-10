"""SCADA time-series archive loaders for GRIDGUARD AI.

Stage 3: National Grid Data Engineering.
Parses CSV and JSON Lines SCADA archives into validated MeasurementRecords.
"""

from __future__ import annotations

import csv
import json
from datetime import UTC, datetime
from pathlib import Path

from gridguard.contracts import (
    AssetReference,
    DataQuality,
    MeasurementRecord,
    MeasurementUnit,
    TrustLevel,
)


class SCADALoader:
    """Production parser for standard utility SCADA CSV and JSON telemetry exports."""

    @staticmethod
    def load_csv(
        file_path: str | Path,
        *,
        default_trust: TrustLevel = TrustLevel.TRUSTED,
    ) -> list[MeasurementRecord]:
        """Parse a SCADA CSV export into validated MeasurementRecord contracts.

        Expected CSV columns:
        measurement_id, asset_id, asset_type, network_id, signal_id, value,
        unit, event_time, ingested_at, source_id, quality
        """
        path = Path(file_path)
        if not path.is_file():
            raise FileNotFoundError(f"SCADA file not found: {file_path}")

        records: list[MeasurementRecord] = []
        with open(path, encoding="utf-8") as f:
            reader = csv.DictReader(f)
            for row in reader:
                val_str = row.get("value")
                val = float(val_str) if val_str not in (None, "", "null") else None

                unit_str = row.get("unit", "1")
                unit = MeasurementUnit(unit_str)

                quality_str = row.get("quality", "valid")
                quality = DataQuality(quality_str)

                event_time = datetime.fromisoformat(row["event_time"])
                if event_time.tzinfo is None:
                    event_time = event_time.replace(tzinfo=UTC)

                ingested_at = datetime.fromisoformat(row.get("ingested_at", row["event_time"]))
                if ingested_at.tzinfo is None:
                    ingested_at = ingested_at.replace(tzinfo=UTC)

                quality_reason = row.get("quality_reason")
                if quality_reason in ("", "null", "None"):
                    quality_reason = None

                record = MeasurementRecord(
                    measurement_id=row["measurement_id"],
                    asset=AssetReference(
                        asset_id=row["asset_id"],
                        asset_type=row["asset_type"],
                        network_id=row.get("network_id", "rwanda-national-grid"),
                    ),
                    signal_id=row["signal_id"],
                    value=val,
                    unit=unit,
                    event_time=event_time,
                    ingested_at=ingested_at,
                    source_id=row.get("source_id", "scada-system"),
                    quality=quality,
                    trust=default_trust,
                    quality_reason=quality_reason,
                )
                records.append(record)

        return records

    @staticmethod
    def load_json_lines(
        file_path: str | Path,
        *,
        default_trust: TrustLevel = TrustLevel.TRUSTED,
    ) -> list[MeasurementRecord]:
        """Parse newline-delimited JSON (JSONL) SCADA telemetry stream."""
        path = Path(file_path)
        if not path.is_file():
            raise FileNotFoundError(f"SCADA file not found: {file_path}")

        records: list[MeasurementRecord] = []
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                data = json.loads(line)
                record = MeasurementRecord.model_validate(data)
                records.append(record)

        return records
