# GRIDGUARD AI — Stage 1 Technical Assessment

Date: 2026-11-10
Scope: Stage 1 (operational processing foundation): `contracts`, `quality`, `ingestion`,
`correlation`, `audit`, `audit_storage`, `audit_checkpoint`, `pipeline`.
Method: every module and test file was read; behavior claims below were checked by running
the code. Items marked **measured** were observed; items marked **reasoned** come from reading
the code and were not executed.

---

## 1. Actual repository state

- Branch `main`, working tree clean, pushed to `origin/main` at commit `b0fbdeb` (before this document).
- Third-party runtime dependency: `pydantic` only (verified by clean-venv install).
- Stages 1–4 contain code. Stages 5–7 do not exist yet.
- Stage 1 was not formally closed before Stages 2–4 were built.

## 2. Modules and responsibilities

| Module | Responsibility |
|---|---|
| `contracts.py` | Strict, immutable, versioned (1.0.0) measurement and event contracts; UTC normalization. |
| `quality.py` | Policy-based findings; analytics and operational eligibility; self-consistent assessment model. |
| `ingestion.py` | Bounded JSON/mapping validation (size, depth, duplicate keys, strict UTF-8); sanitized errors; one assessment per measurement. |
| `correlation.py` | Deterministic grouping by same-asset time window and shared evidence; never asserts root cause. |
| `audit.py` | Canonical payloads; SHA-256 hash-chained events; in-memory ledger. |
| `audit_storage.py` | Durable SQLite ledger; atomic append; startup verification; optional signed checkpoint anchoring. |
| `audit_checkpoint.py` | HMAC-signed checkpoints; store and signer protocols; compare-and-set store. |
| `pipeline.py` | Orchestrates ingestion, correlation, and auditing; fails closed on malformed ingestion results. |

## 3. Test results

| Date | Suite | Result |
|---|---|---|
| Baseline, user's machine | `pytest -q` | 184 passed |
| After this session's new tests | `pytest -q` (verified in a Linux copy) | **208 passed** (184 + 24 new) |

New files: `tests/test_pipeline_integration.py` (13 tests), `tests/test_audit_tamper_recovery.py` (11 tests).
Each new safety property was mutation-checked: deliberately breaking the code (leaking a raw value
into audit payloads, auto-promoting an uncheckpointed tail, swallowing a checkpoint-publish failure)
made the relevant tests fail.

## 4. Lint and formatting

- `ruff check src tests`: passes.
- `ruff format --check src tests`: passes on the user's machine (31 files before the new tests).
  Re-run after adding the two new test files.

## 5. Architectural strengths

1. Strict, immutable contracts with `extra="forbid"`; bad data cannot silently become good data.
2. Ingestion never echoes source values in errors and bounds size, depth, and item count.
3. Quality assessment is computed once at ingestion and reused; eligibility rules are defined in one place.
4. The pipeline validates ingestion results and fails closed on malformed ones.
5. Audit payloads carry metadata only. Verified end to end that raw values do not reach any audit record.
6. SQLite ledger: atomic `BEGIN IMMEDIATE` append, full chain verification on startup, unique event IDs.
7. Checkpoint design refuses rollback, forged signatures, head conflicts, missing checkpoints, and
   uncheckpointed tails, and never promotes untrusted events automatically (verified by tests).
8. Correlation is deterministic and independent of input order (verified by test).

## 6. Defects and risks found

| ID | Severity | Finding | Evidence |
|---|---|---|---|
| D1 | **High** | **Correlation memory and time grow quadratically.** Every pair of same-asset events inside the window becomes a link object. An event storm on one asset (typical of a real fault) can exhaust memory. Shared-evidence buckets are also pairwise. Default `max_events` is 10,000. | **Measured** (Linux sandbox): 1,000 events on one asset produced 499,500 links in about 5.5 s using about 516 MB; 2,000 produced about 2 million links in about 22 s using about 2.1 GB; 3,000 and above were killed by the operating system. Growth is quadratic; absolute numbers depend on hardware. |
| D2 | Medium | **Correlation-ID validation mismatch.** The pipeline accepts any non-empty string, but the audit ledger accepts only `[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}`. A value such as `has space` passes the pipeline, is processed, then fails at audit time, leaving no audit record. This contradicts the module docstring's claim that failures are audited. | **Measured**: `AuditValidationError`, 0 audit records. |
| D3 | Medium | **No recovery procedure after a checkpoint failure.** Failing closed is correct, but once the checkpoint store fails during an append, the ledger refuses all further appends and refuses to start, until someone edits the checkpoint store by hand. The code says "explicit recovery is required" but no recovery operation exists. | **Measured** (and now pinned by tests). |
| D4 | Medium | **Audit outage loses telemetry.** If the ledger fails, `process_telemetry` raises and the measurement is not stored anywhere (no durable measurement store, no retry buffer or dead-letter path). | **Reasoned** from `pipeline.py`. |
| D5 | Medium | **Event-batch audit payload is unbounded in practice.** The completion record lists every event ID in every group, and `group_id` concatenates all member IDs. The ledger limit is 65,536 bytes. | **Measured**: 2,000 events produced a 26,024-byte payload. About 5,000 events would exceed the limit (**extrapolated**; unreachable today because of D1). |
| D6 | Low | **Weak existing test.** `test_checkpoint_rejects_uncheckpointed_database_tail` inserts a row with a broken hash, so it fails on chain verification and never exercises the checkpoint check it is named for. | **Measured** (raises `AuditIntegrityError` "hash mismatch"). The new test `test_valid_uncheckpointed_tail_is_refused_not_promoted` covers the real path. The old test is left in place. |
| D7 | Low | **API inconsistency.** `process_events` accepts `completed_at`; `process_telemetry` does not and always uses the wall clock, making its audit timestamps non-injectable in tests. | **Reasoned**. |
| D8 | Low | **No replay or cross-batch duplicate detection.** Duplicate event IDs are rejected only inside one batch; the same measurement can be ingested repeatedly. `ingestion.py` documents the replay limitation. | **Reasoned**. |
| D9 | Low | **Docstring overstates guarantees.** The `pipeline.py` header says every failure is audited; D2 and D5 are counterexamples, as is an audit-ledger outage (which the text does allow for). | **Measured** (D2). |

Non-Stage-1 findings already recorded in `PROJECT_STATE.md` (server bypassing the pipeline, synthetic data
labelled as a REG/EUCL source, hard-coded generation mix, no authentication) remain open and belong to Phase B/C.

## 7. Missing Stage 1 capabilities

- Documented module guarantees and interfaces (`docs/MODULES.md`).
- A bounded correlation algorithm (D1) and bounded event audit payloads (D5).
- Up-front correlation-ID validation (D2).
- An explicit, audited, authorized checkpoint recovery operation (D3).
- A policy for telemetry during audit outage (D4).
- Accurate pipeline docstring (D9).

## 8. Prioritized implementation plan

1. **D1 bound correlation.** Needs a design decision (see section 9).
2. **D2 validate correlation IDs** with the same rule as the audit ledger, before any processing.
3. **D5 bound the event audit payload** (record counts and group sizes plus a digest of member IDs, not every ID).
4. **D3 design the recovery operation** (verify chain, require operator identity, audit the recovery itself).
5. **D7 allow `completed_at` in `process_telemetry`.**
6. **Docs:** `docs/MODULES.md`; correct the `pipeline.py` guarantees (D9); record D4 and D8 as known limitations.
7. Re-run the full verification and update `PROJECT_STATE.md`.

## 9. Open design decision (needs the project owner)

D1 can be fixed in two ways, and they differ in what `CorrelationGroup.links` contains:

- **A. Sparse linking.** Link each event only to the next event on the same asset (a chain) and to the first
  event for each shared evidence ID (a star). The resulting **groups are identical** to today's, because
  connected components do not change. But `links` would no longer list every pair, which changes the
  explainability output and tests that count links.
- **B. Keep all pairs, cap them.** Reject a batch whose pair count would exceed a configured limit
  (fail closed with an audited error). Output is unchanged for accepted batches, but a real event storm
  would be rejected rather than correlated.

Recommendation: A, because a correlation engine that refuses work during a fault storm fails exactly when it
is needed. This is a behavior change and should be approved before implementation.

## 10. Files to modify (when implementing section 8)

| File | Change |
|---|---|
| `src/gridguard/correlation.py` | D1 (sparse linking or pair cap) |
| `src/gridguard/pipeline.py` | D2, D5, D7, D9 |
| `src/gridguard/audit_storage.py` | D3 (recovery operation) |
| `tests/test_correlation.py`, `tests/test_pipeline.py` | regression tests for the above |
| `docs/MODULES.md` (new) | documented guarantees |

## 11. Stage 1 acceptance criteria and current status

| Criterion | Status |
|---|---|
| All tests pass | Met (184 on the user's machine; 208 once the new tests are added) |
| Ruff lint passes | Met |
| Ruff format check passes | Met |
| Processing outcomes explicit and consistent | Mostly met (D2, D7) |
| Audit integrity verifiable | Met |
| Error handling tested | Mostly met (gaps D1, D2, D5) |
| No silent failure paths | Not fully met: D2 and D5 fail loudly but leave no audit record |
| Interfaces documented | Not met |
| No test depends on nonexistent APIs | Met |
| Bounded resource use under event storms | **Not met (D1)** |

Stage 1 is **not yet complete.** The remaining work is items 1–6 in section 8.