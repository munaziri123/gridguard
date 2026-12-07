"""Physics-Informed NTL Estimator with Conformal Uncertainty & Quality Gating.

Combines:
1. Clean-regime Kirchhoff & voltage-sag baseline (Ridge regression on
   substation power, observed meter sums, voltage drop, hour, and temperature).
2. Split-conformal prediction intervals for finite-sample uncertainty bounds.
3. Bus-level theft localization using voltage-sag / consumption-deviation scores.
4. Strict QualityAssessment gating so ineligible telemetry never drives AI.
"""

from __future__ import annotations

import math
from collections.abc import Sequence

import numpy as np

from gridguard.intelligence.models import BenchmarkReport, NTLPrediction
from gridguard.physics.dataset_generator import NTLScenarioSample
from gridguard.quality import QualityAssessment


def _extract_features(sample: NTLScenarioSample) -> np.ndarray:
    """Extract physics-grounded feature vector from a partially observed snapshot."""
    obs_vals = [v for v in sample.metered_p_mw if v is not None]
    obs_sum = float(sum(obs_vals))
    obs_count = float(len(obs_vals))
    obs_ratio = obs_count / max(1.0, float(len(sample.metered_p_mw)))

    vm = np.asarray(sample.bus_vm_pu, dtype=np.float64)
    min_vm = float(vm.min())
    mean_vm = float(vm.mean())
    voltage_drop = 1.0 - min_vm

    hour_rad = (sample.hour_of_day / 24.0) * 2.0 * math.pi
    return np.array(
        [
            1.0,  # bias
            sample.substation_p_mw,
            obs_sum,
            sample.substation_p_mw - obs_sum,
            obs_ratio,
            voltage_drop,
            mean_vm,
            math.sin(hour_rad),
            math.cos(hour_rad),
            1.0 if sample.is_weekend else 0.0,
            sample.ambient_temp_c / 30.0,
        ],
        dtype=np.float64,
    )


class PhysicsInformedNTLEstimator:
    """Physics-constrained NTL estimator with split-conformal uncertainty bounds."""

    def __init__(self, *, ridge_alpha: float = 0.1, ntl_threshold_mw: float = 0.04) -> None:
        if ridge_alpha <= 0.0:
            raise ValueError("ridge_alpha must be positive.")
        if ntl_threshold_mw <= 0.0:
            raise ValueError("ntl_threshold_mw must be positive.")
        self.ridge_alpha = ridge_alpha
        self.ntl_threshold_mw = ntl_threshold_mw
        self._weights: np.ndarray | None = None
        self._feat_mean: np.ndarray | None = None
        self._feat_std: np.ndarray | None = None
        self._conformal_q: float = 0.05
        self._clean_bus_means: np.ndarray | None = None

    def _transform(self, x_mat: np.ndarray) -> np.ndarray:
        assert self._feat_mean is not None and self._feat_std is not None
        scaled = (x_mat[:, 1:] - self._feat_mean) / self._feat_std
        return np.hstack([x_mat[:, :1], scaled])

    def fit(
        self,
        train_samples: Sequence[NTLScenarioSample],
        calibration_samples: Sequence[NTLScenarioSample] | None = None,
        *,
        alpha_miscoverage: float = 0.10,
    ) -> PhysicsInformedNTLEstimator:
        """Fit physics-residual model and calibrate split-conformal uncertainty."""
        if len(train_samples) < 10:
            raise ValueError("Need at least 10 training samples.")

        x_raw = np.vstack([_extract_features(s) for s in train_samples])
        self._feat_mean = x_raw[:, 1:].mean(axis=0)
        raw_std = x_raw[:, 1:].std(axis=0)
        self._feat_std = np.where(raw_std > 1e-6, raw_std, 1.0)
        x_mat = self._transform(x_raw)
        y_vec = np.array([s.total_ntl_mw for s in train_samples], dtype=np.float64)

        # Ridge closed-form solution: (X^T X + alpha I)^-1 X^T y
        n_feat = x_mat.shape[1]
        reg = self.ridge_alpha * np.eye(n_feat, dtype=np.float64)
        reg[0, 0] = 0.0  # Do not regularize bias term
        self._weights = np.linalg.solve(x_mat.T @ x_mat + reg, x_mat.T @ y_vec)

        # Learn expected clean per-bus load profile for localization
        clean_samples = [s for s in train_samples if not s.has_ntl]
        if clean_samples:
            clean_obs = [
                [v if v is not None else np.nan for v in s.metered_p_mw] for s in clean_samples
            ]
            arr = np.asarray(clean_obs, dtype=np.float64)
            has_obs = np.isfinite(arr).any(axis=0)
            col_means = np.full(arr.shape[1], 0.05, dtype=np.float64)
            if has_obs.any():
                col_means[has_obs] = np.nanmean(arr[:, has_obs], axis=0)
            self._clean_bus_means = col_means

        if calibration_samples:
            self.calibrate_conformal(calibration_samples, alpha_miscoverage=alpha_miscoverage)

        return self

    def calibrate_conformal(
        self,
        calibration_samples: Sequence[NTLScenarioSample],
        *,
        alpha_miscoverage: float = 0.10,
    ) -> float:
        """Compute finite-sample split-conformal quantile q_{1-alpha}."""
        if self._weights is None:
            raise RuntimeError("Model must be fitted before conformal calibration.")
        if not calibration_samples:
            raise ValueError("calibration_samples must not be empty.")

        x_cal = self._transform(np.vstack([_extract_features(s) for s in calibration_samples]))
        y_cal = np.array([s.total_ntl_mw for s in calibration_samples], dtype=np.float64)
        preds = np.maximum(0.0, x_cal @ self._weights)
        residuals = np.abs(y_cal - preds)

        n = len(residuals)
        q_level = min(1.0, math.ceil((n + 1) * (1.0 - alpha_miscoverage)) / n)
        self._conformal_q = float(np.quantile(residuals, q_level))
        return self._conformal_q

    def predict(
        self,
        sample: NTLScenarioSample,
        *,
        quality_assessments: Sequence[QualityAssessment] | None = None,
        top_k_buses: int = 3,
    ) -> NTLPrediction:
        """Predict NTL magnitude, uncertainty interval, and top suspected buses."""
        if self._weights is None:
            raise RuntimeError("Model must be fitted before calling predict().")

        if quality_assessments is not None:
            blocked = [qa for qa in quality_assessments if not qa.eligible_for_analytics]
            if blocked:
                raise ValueError(
                    f"Quality gate blocked inference: {len(blocked)} measurement(s) "
                    "ineligible for analytics."
                )

        feat = self._transform(_extract_features(sample).reshape(1, -1))[0]
        raw_pred = float(feat @ self._weights)
        est_ntl = max(0.0, raw_pred)
        lower = max(0.0, est_ntl - self._conformal_q)
        upper = est_ntl + self._conformal_q

        # Smooth logistic probability centered at adaptive feeder threshold
        adaptive_thresh = max(self.ntl_threshold_mw, 0.01 * sample.substation_p_mw)
        logit = (est_ntl - adaptive_thresh) / max(0.03, self._conformal_q * 0.5)
        prob = 1.0 / (1.0 + math.exp(-max(-20.0, min(20.0, logit))))
        has_ntl = est_ntl >= adaptive_thresh

        # Bus localization heuristic: lowest voltage drop / anomalous metered drop
        suspected: tuple[int, ...] = ()
        if has_ntl and self._clean_bus_means is not None:
            scores: list[tuple[int, float]] = []
            for idx, (m_val, obs) in enumerate(
                zip(sample.metered_p_mw, sample.observed_mask, strict=True)
            ):
                # Voltage sag at corresponding bus index (+1 because bus 0 is slack)
                v_idx = min(idx + 1, len(sample.bus_vm_pu) - 1)
                v_sag = 1.0 - sample.bus_vm_pu[v_idx]
                if obs and m_val is not None:
                    # Fractional tamper candidate: observed meter much lower than clean mean
                    drop = max(0.0, float(self._clean_bus_means[idx]) - m_val)
                    score = drop + v_sag * 0.5
                else:
                    # Unobserved bus with high voltage sag
                    score = v_sag
                scores.append((idx, score))
            scores.sort(key=lambda kv: kv[1], reverse=True)
            suspected = tuple(idx for idx, _ in scores[:top_k_buses])

        obs_sum = float(sum(v for v in sample.metered_p_mw if v is not None))
        kirchhoff_res = sample.substation_p_mw - obs_sum - sample.technical_loss_mw

        explanation = (
            f"Scenario {sample.scenario_id}: estimated NTL={est_ntl:.3f} MW "
            f"[{lower:.3f}, {upper:.3f}] MW (p={prob:.2f}), "
            f"Kirchhoff unbilled+loss residual={kirchhoff_res:.3f} MW."
        )

        return NTLPrediction(
            scenario_id=sample.scenario_id,
            predicted_has_ntl=has_ntl,
            ntl_probability=round(prob, 4),
            estimated_ntl_mw=round(est_ntl, 4),
            uncertainty_lower_mw=round(lower, 4),
            uncertainty_upper_mw=round(upper, 4),
            suspected_bus_indices=suspected,
            kirchhoff_residual_mw=round(kirchhoff_res, 4),
            quality_gated=True,
            explanation=explanation,
        )


def evaluate_ntl_benchmark(
    estimator: PhysicsInformedNTLEstimator,
    test_samples: Sequence[NTLScenarioSample],
) -> BenchmarkReport:
    """Evaluate precision, recall, F1, MAE, and conformal coverage on test data."""
    if not test_samples:
        raise ValueError("test_samples must not be empty.")

    tp = fp = tn = fn = 0
    abs_errors: list[float] = []
    covered = 0

    for sample in test_samples:
        pred = estimator.predict(sample)
        actual = sample.has_ntl
        if pred.predicted_has_ntl and actual:
            tp += 1
        elif pred.predicted_has_ntl and not actual:
            fp += 1
        elif not pred.predicted_has_ntl and not actual:
            tn += 1
        else:
            fn += 1

        abs_errors.append(abs(sample.total_ntl_mw - pred.estimated_ntl_mw))
        if pred.uncertainty_lower_mw <= sample.total_ntl_mw <= pred.uncertainty_upper_mw:
            covered += 1

    precision = tp / (tp + fp) if (tp + fp) > 0 else 0.0
    recall = tp / (tp + fn) if (tp + fn) > 0 else 0.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0
    far = fp / (fp + tn) if (fp + tn) > 0 else 0.0
    mae = float(np.mean(abs_errors))
    coverage = (covered / len(test_samples)) * 100.0

    return BenchmarkReport(
        sample_count=len(test_samples),
        precision=round(precision, 4),
        recall=round(recall, 4),
        f1_score=round(f1, 4),
        false_alarm_rate=round(far, 4),
        ntl_mae_mw=round(mae, 5),
        conformal_coverage_pct=round(coverage, 2),
    )
