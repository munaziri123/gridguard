# GRIDGUARD AI — PROJECT_STATE.md

> Single source of truth for project status. Update it at the end of every work session.
> Paste or upload this file at the start of every new Claude conversation.
> If this file and a conversation disagree, the repository and this file win.

Last updated: 2026-11-10
Updated by: Claude (handoff from Antigravity)

---

## 1. Mission (short)

National power-grid intelligence and decision-support platform for Rwanda (REG/EUCL).
Read-only, decision-support only. Runs beside SCADA, never inside it.
No control of breakers, relays, generators or any grid asset.

Core rules:
- Real, simulated, estimated and inferred data must always stay distinguishable.
- Bad data is never silently turned into good data.
- Synthetic data is never presented as real Rwanda grid data.
- Never hardcode fabricated national grid measurements.
- Audit failures and processing failures are never silently swallowed.
- Never claim a feature exists unless it is implemented and tested.

The full vision and roadmap are in `readme.txt`.

---

## 2. Environment

- Repo: https://github.com/munaziri123/gridguard.git
- Local path: `D:\ongoing projects\gridguard`
- Branch: `main`
- Python: 3.13 (README says "3.13.17", probably a typo; `requires-python >=3.11`)
- Interpreter (PowerShell blocks venv activation, so call it directly): `.\.venv\Scripts\python.exe`
- Stack: Pydantic v2, pytest, Ruff, standard-library HTTP server, vanilla JS UI (Leaflet, Chart.js)

### Standard verification commands (run all three, report all output)

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m ruff check src tests
.\.venv\Scripts\python.exe -m ruff format --check src tests
```

Run the app:

```powershell
.\.venv\Scripts\python.exe -m gridguard 8080
```

---

## 3. Verified baseline

Verified by Claude on 2026-11-10 in a Linux sandbox from the uploaded zip (fresh dependency install).
Re-verify on the Windows machine and update the numbers below.

| Check | Result |
|---|---|
| `pytest -q` | **184 passed** |
| `ruff check src tests` | **All checks passed** |
| `ruff format --check src tests` | **FAIL**: `src/gridguard/server.py` would be reformatted |

The older "16 failed, 140 passed" state in `readme.txt` is out of date.

Git state: about 30 modified files plus untracked `data/`, `readme.txt`, `src/gridguard/__main__.py`.
Most of the diff is CRLF/LF line-ending churn (about 5,600 raw changed lines vs about 460 ignoring CR).
Last commit: `1b7f7c8 feat(ui): build modular SCADA operator console ...`

---

## 4. What exists (verified by reading the code)

### Stage 1: Processing core (built)
| Module | Responsibility |
|---|---|
| `contracts.py` | Versioned (1.0.0) strict immutable Pydantic models: `MeasurementRecord`, `EventRecord`, `AssetReference`, `TopologyReference`, enums for quality, trust, severity, lifecycle, units. Real units are `MW`=`MeasurementUnit.MEGAWATT`, `kV`=`KILOVOLT`, `Hz`=`HERTZ`, etc. There is NO `MeasurementUnit.MW`. |
| `quality.py` | `MeasurementQualityPolicy.assess(measurement, evaluated_at=...)` returns `QualityAssessment` with findings, status (ACCEPTABLE/DEGRADED/REJECTED) and analytics/operational eligibility. |
| `ingestion.py` | `TelemetryIngestionBoundary.ingest_mapping/ingest_json(..., received_at=...)`. Size, depth and duplicate-key limits. Strict UTF-8. Returns `IngestionResult`. Never echoes source values. |
| `correlation.py` | `correlate_events(events, config=...)`: deterministic grouping by same-asset time window and shared evidence. `root_cause` is always `None`. |
| `audit.py` | `AuditEvent`, `InMemoryAuditLedger`: SHA-256 hash chain, canonical JSON payloads, `verify()`. |
| `audit_storage.py` | `SQLiteAuditLedger` (durable). |
| `audit_checkpoint.py` | HMAC-signed checkpoints, `CheckpointStore` protocol, `InMemoryCheckpointStore` (tests only, not durable). |
| `pipeline.py` | `ProcessingPipeline.process_telemetry(payload, received_at=, correlation_id=)` and `process_events(events, completed_at=, correlation_id=)`. Audits successes and failures; reuses ingestion assessment; fails closed on malformed results. |

### Stage 2: Digital twin (built)
| Module | Responsibility |
|---|---|
| `assets.py` | 8 asset kinds (substation, bus, transformer, line, feeder, breaker/switch, generator, renewable), `AssetRegistry`. |
| `topology.py` | `TopologySnapshot` (versioned, effective-time, terminal and voltage-consistency validation), `NetworkGraph` (adjacency, connected components, energized-only mode). |

### Stage 3: Data engineering (built, needs fixes, see section 5)
`dataset/`: `provenance.py` (manifests, SHA-256, `DataOrigin`), `scada_loader.py`, `timeseries.py`, `quality_report.py`, `sample_data.py` (calibrated Rwanda diurnal benchmark generator).

### Stage 4: Operator UI (prototype, built)
`server.py` (about 1,400 lines, standard-library HTTP + JSON API: overview, topology, telemetry, alarms, audit, assets, substation, contingency simulation), `__main__.py`, `ui/` (SPA with 5 screens, GIS map, charts, SLD drawer).

### Stages 5–7: not started.

---

## 5. Known defects and risks (priority order)

| # | Severity | Issue | Where |
|---|---|---|---|
| 1 | High | **Server bypasses the trusted core.** It does not use `ProcessingPipeline` or `TelemetryIngestionBoundary`. Data reaches operators without ingestion, quality assessment or audit. | `server.py` |
| 2 | High | **Synthetic data labelled as utility data.** Generated rows use `source_id = "reg-eucl-scada-archive"`. This contradicts the "never present synthetic as real" rule even though the manifest says calibrated simulation. | `dataset/sample_data.py` (about lines 99–181), CSV in `data/scada_cache/` |
| 3 | High | **Hardcoded generation mix** (e.g. hydro 115.4 MW / 53.8%) in `/api/overview`. Fabricated figures shown as live KPIs. | `server.py` (about line 931 onward) |
| 4 | Medium | `/api/audit` reports `calibrated_synthetic_pct: 0.0` for an entirely simulated dataset. Misleading. | `server.py` (about line 1153) |
| 5 | Medium | No authentication or authorization on the HTTP server (acceptable on 127.0.0.1 for dev; blocking for any live use). | `server.py` |
| 6 | Medium | Stage 1 closure items not done: no module-guarantee docs, no SQLite/checkpoint recovery review, no full pipeline integration tests, formatting failing. | repo-wide |
| 7 | Medium | `server.py` is a single 1,400-line file; hard to test and review. | `server.py` |
| 8 | Low | `pyproject.toml` lists pandapower/scipy as core deps; Pydantic is only in the `api` extra but the core needs it. | `pyproject.toml` |
| 9 | Low | `AssetRegistry` docstring says "thread-safe" and "register or update", but it has no lock and rejects duplicates. | `assets.py` |
| 10 | Low | `NetworkGraph.connected_components` uses `queue.pop(0)` (O(n²)); use `collections.deque`. | `topology.py` |
| 11 | Low | Repo clutter: `100`, `rc tests`, `gridguard-audit-review.zip`, `.coverage`, `__pycache__`, `.pytest_cache`. Inconsistent line endings. | repo root |

---

## 6. Plan (do in order; do not skip stages)

### Phase A: Close Stage 1 properly
1. Repo hygiene: delete/ignore clutter, add `.gitattributes` (normalize line endings), fix `.gitignore`, run `ruff format`, commit.
2. Fix `pyproject.toml` dependencies.
3. Stage 1 Technical Assessment document (`docs/STAGE1_ASSESSMENT.md`).
4. Pipeline integration tests (telemetry end-to-end, audit-failure paths, event path, SQLite-backed ledger, checkpoint recovery).
5. SQLite audit and checkpoint review (tamper, rollback, concurrency, recovery).
6. Module guarantee docs (`docs/MODULES.md`).

### Phase B: Make the UI honest
7. Fix data labelling: change synthetic `source_id` to an explicit simulation source and add an origin field the UI can display.
8. Remove hardcoded generation mix (derive from data or show "not available").
9. Route all server telemetry/events through `ProcessingPipeline`; surface quality and trust in the API.
10. Split `server.py` into routes/services; add server tests.

### Phase C: Security before live data
11. Authentication, role-based access, audit of operator actions (alarm acknowledgement etc.).

### Phase D: Resume roadmap
12. Stage 3 real-data path (data-source registry, historical ingestion, versioning, time alignment).
13. Stage 5 models only after real data exists, with baselines, evaluation and drift monitoring.
14. Stages 6–7 per `readme.txt`.

---

## 7. Next action

**Phase A, step 1: repo hygiene and formatting.** Not started.

---

## 8. Decisions log

| Date | Decision |
|---|---|
| 2026-11-10 | Project continues with Claude. Workflow: Claude writes complete files; the user pastes them into VS Code, runs the three verification commands, and pastes the full output back. |
| 2026-11-10 | `PROJECT_STATE.md` is the handoff record between sessions. |

---

## 9. Working rules for Claude sessions

- Read the actual file contents before changing anything. Never guess APIs, enum members or parameters.
- Always give complete updated files, never fragments.
- After every change the user runs pytest, ruff check and ruff format --check and pastes the full output.
- Never delete or weaken tests or validation to get a green run.
- Do not add any control capability.
- Update section 3, 5, 7 and 8 of this file at the end of each session.
- State plainly what was verified and what was not.

---

## 10. Session log

| Date | Summary | Baseline after |
|---|---|---|
| 2026-11-10 | Handoff review of the whole repository; created this file. No code changed. | 184 passed, lint OK, format FAIL (`server.py`) |