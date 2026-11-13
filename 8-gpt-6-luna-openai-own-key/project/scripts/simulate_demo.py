"""Synthetic arrest-augmented crime point-process demonstration.

All incidents and arrests are generated; this is not fitted to police data.
"""
from __future__ import annotations

from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from scipy.ndimage import convolve
from scipy.optimize import minimize

SEED = 20261112
START = pd.Timestamp("2022-01-01")
N_DAYS = 730
GRID = 8
SCENARIOS = {
    "shooting": {"baseline": 0.025, "excitation": 0.40, "arrest": 0.55,
                 "p_arrest": 0.22, "delay": (2, 21), "tau_exc": 10.0, "tau_arrest": 45.0},
    "vehicle_break_in": {"baseline": 0.060, "excitation": 0.28, "arrest": 0.35,
                          "p_arrest": 0.12, "delay": (2, 15), "tau_exc": 5.0, "tau_arrest": 30.0},
}


def spatial_kernel():
    """Symmetric, unnormalized distance-decay kernel for the cell grid."""
    xy = np.arange(-3, 4)
    xx, yy = np.meshgrid(xy, xy)
    return np.exp(-np.sqrt(xx**2 + yy**2) / 1.25)


def simulate_one(name: str, pars: dict, rng: np.random.Generator):
    """Simulate cell-day counts and one incident row per synthetic offense."""
    kernel = spatial_kernel()
    cell_effect = rng.normal(0, 0.32, size=(GRID, GRID))
    exc_state = np.zeros((GRID, GRID), dtype=float)
    arrest_state = np.zeros((GRID, GRID), dtype=float)
    arrests_due: dict[int, list[tuple[int, int]]] = {}
    rows, daily = [], []
    incident_n = 0

    for day in range(N_DAYS):
        date = START + pd.Timedelta(days=day)
        exc_state *= np.exp(-1 / pars["tau_exc"])
        arrest_state *= np.exp(-1 / pars["tau_arrest"])
        # Daily data cannot establish within-day order; arrest exposure begins
        # the day after the recorded arrest date.
        today_arrests = arrests_due.get(day, [])
        if today_arrests:
            arrest_counts = np.zeros((GRID, GRID), dtype=float)
            for r, c in today_arrests:
                arrest_counts[r, c] += 1
            arrest_state += convolve(arrest_counts, kernel, mode="constant", cval=0.0)

        seasonal = (0.16 * np.sin(2 * np.pi * day / 365.25)
                    + 0.08 * np.cos(2 * np.pi * day / 7))
        excitation = np.log1p(exc_state)
        arrest_exposure = np.log1p(arrest_state)
        log_rate = (np.log(pars["baseline"]) + cell_effect + seasonal
                    + pars["excitation"] * excitation
                    - pars["arrest"] * arrest_exposure)
        counts = rng.poisson(np.exp(np.clip(log_rate, -12, 4)))
        daily.append(pd.DataFrame({
            "date": date,
            "cell": [f"{r:02d}_{c:02d}" for r in range(GRID) for c in range(GRID)],
            "count": counts.ravel(),
            "excitation": excitation.ravel(),
            "arrest_exposure": arrest_exposure.ravel(),
            "crime_type": name,
        }))

        for r, c in zip(*np.where(counts > 0)):
            for _ in range(int(counts[r, c])):
                incident_n += 1
                incident_id = f"{name[:3].upper()}-{incident_n:06d}"
                arrest_date = pd.NaT
                if rng.random() < pars["p_arrest"]:
                    lo, hi = pars["delay"]
                    arrest_day = day + int(rng.integers(lo, hi + 1))
                    # Arrests beyond the simulated observation window are not
                    # observed in this synthetic incident table.
                    if arrest_day < N_DAYS:
                        arrest_date = START + pd.Timedelta(days=arrest_day)
                        effective_day = arrest_day + 1
                        if effective_day < N_DAYS:
                            arrests_due.setdefault(effective_day, []).append((r, c))
                rows.append({
                    "incident_id": incident_id, "crime_type": name,
                    "offense_date": date, "cell": f"{r:02d}_{c:02d}",
                    "arrest_date": arrest_date,
                    "arrest_linked": pd.notna(arrest_date),
                })
        exc_state += convolve(counts.astype(float), kernel, mode="constant", cval=0.0)

    return pd.DataFrame(rows), pd.concat(daily, ignore_index=True)


def design_matrix(frame: pd.DataFrame, cells: list[str]):
    """Cell effects, trend/calendar terms, and simulated history exposures."""
    cell_code = pd.Categorical(frame["cell"], categories=cells).codes
    x = np.zeros((len(frame), 1 + len(cells) - 1 + 5), dtype=float)
    x[:, 0] = 1.0
    for j in range(1, len(cells)):
        x[:, j] = cell_code == j
    days = (pd.to_datetime(frame["date"]) - START).dt.days.to_numpy()
    offset = 1 + len(cells) - 1
    x[:, offset] = days / N_DAYS
    x[:, offset + 1] = np.sin(2 * np.pi * days / 365.25)
    x[:, offset + 2] = np.cos(2 * np.pi * days / 365.25)
    x[:, offset + 3] = np.sin(2 * np.pi * days / 7)
    x[:, offset + 4] = np.cos(2 * np.pi * days / 7)
    return np.column_stack([x, frame["excitation"].to_numpy(),
                            frame["arrest_exposure"].to_numpy()])


def fit_poisson(frame: pd.DataFrame, cells: list[str], include_arrest: bool = True):
    """Fit a Poisson log-linear model; constrain excitation >= 0 and arrest <= 0."""
    x_full = design_matrix(frame, cells)
    x = x_full if include_arrest else x_full[:, :-1]
    y = frame["count"].to_numpy(dtype=float)

    def objective(beta):
        eta = np.clip(x @ beta, -25, 20)
        mu = np.exp(eta)
        return float(np.sum(mu - y * eta)), x.T @ (mu - y)

    initial = np.zeros(x.shape[1])
    initial[0] = np.log(max(y.mean(), 1e-4))
    bounds = [(None, None)] * x.shape[1]
    bounds[-1 if include_arrest else -1] = (None, 0.0) if include_arrest else (0.0, None)
    # With no arrest predictor, the final predictor is excitation and must be
    # nonnegative. With arrest included, constrain the last two separately.
    if include_arrest:
        bounds[-2] = (0.0, None)
    result = minimize(objective, initial, jac=True, method="L-BFGS-B", bounds=bounds,
                      options={"maxiter": 500, "ftol": 1e-10})
    if not result.success:
        raise RuntimeError(f"Poisson optimization failed: {result.message}")
    return result.x, x_full


def fit_poisson_nll(frame, cells, beta, include_arrest):
    """Negative Poisson log likelihood, omitting the common factorial term."""
    x_full = design_matrix(frame, cells)
    x = x_full if include_arrest else x_full[:, :-1]
    y = frame["count"].to_numpy(dtype=float)
    eta = np.clip(x @ beta, -25, 20)
    return float(np.sum(np.exp(eta) - y * eta))


def run_demo(data_dir: str | Path = "data", results_dir: str | Path = "results"):
    """Run both synthetic examples and write data, estimates, and a plot."""
    data_dir, results_dir = Path(data_dir), Path(results_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    results_dir.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(SEED)
    all_incidents, all_daily, summary = [], [], []
    cells = [f"{r:02d}_{c:02d}" for r in range(GRID) for c in range(GRID)]

    for crime_type, pars in SCENARIOS.items():
        incidents, daily = simulate_one(crime_type, pars, rng)
        all_incidents.append(incidents)
        all_daily.append(daily)
        beta, x_full = fit_poisson(daily, cells, include_arrest=True)
        beta_no_arrest, _ = fit_poisson(daily, cells, include_arrest=False)
        arrest_coef, exc_coef = float(beta[-1]), float(beta[-2])
        mu_with = np.exp(np.clip(x_full @ beta, -25, 20))
        # Fixed-history conditional contrast only; not a counterfactual path.
        x_zero_arrest = x_full.copy()
        x_zero_arrest[:, -1] = 0.0
        mu_zero = np.exp(np.clip(x_zero_arrest @ beta, -25, 20))
        nll_no_arrest = fit_poisson_nll(daily, cells, beta_no_arrest, False)
        nll_arrest = fit_poisson_nll(daily, cells, beta, True)
        summary.append({
            "crime_type": crime_type, "incidents": len(incidents),
            "linked_arrests": int(incidents["arrest_linked"].sum()),
            "true_excitation_coef": pars["excitation"],
            "estimated_excitation_coef": exc_coef,
            "true_arrest_log_slope": -pars["arrest"],
            "estimated_arrest_log_slope": arrest_coef,
            "estimated_arrest_rate_ratio_per_exposure_unit": float(np.exp(arrest_coef)),
            "conditional_count_with_observed_arrests": float(mu_with.sum()),
            "conditional_count_if_arrest_exposure_set_to_zero": float(mu_zero.sum()),
            "conditional_difference_not_causal": float(mu_zero.sum() - mu_with.sum()),
            "no_arrest_negative_loglik_without_constant": nll_no_arrest,
            "arrest_negative_loglik_without_constant": nll_arrest,
            "negative_loglik_improvement": nll_no_arrest - nll_arrest,
        })

    incidents = pd.concat(all_incidents, ignore_index=True)
    daily = pd.concat(all_daily, ignore_index=True)
    summary = pd.DataFrame(summary)
    incidents.to_csv(data_dir / "simulated_incidents.csv", index=False, date_format="%Y-%m-%d")
    daily.to_csv(results_dir / "simulated_cell_day.csv", index=False, date_format="%Y-%m-%d")
    summary.to_csv(results_dir / "model_summary.csv", index=False)
    totals = daily.groupby(["date", "crime_type"], as_index=False)["count"].sum()
    totals.to_csv(results_dir / "daily_totals.csv", index=False, date_format="%Y-%m-%d")

    fig, axes = plt.subplots(2, 1, figsize=(10, 6), sharex=True)
    for ax, crime_type in zip(axes, SCENARIOS):
        part = totals[totals["crime_type"] == crime_type].copy()
        part["smooth"] = part["count"].rolling(14, min_periods=1).mean()
        ax.plot(part["date"], part["count"], color="#b8c2cc", linewidth=0.6,
                label="Daily incidents")
        ax.plot(part["date"], part["smooth"], color="#1f4e79", linewidth=1.5,
                label="14-day average")
        ax.set_title(crime_type.replace("_", " ").title())
        ax.set_ylabel("Incidents")
        ax.legend(frameon=False, loc="upper right")
    axes[-1].set_xlabel("Date")
    fig.tight_layout()
    fig.savefig(results_dir / "demo_series.png", dpi=160)
    plt.close(fig)
    return incidents, daily, summary


if __name__ == "__main__":
    _, _, result = run_demo()
    print(result.to_string(index=False, float_format=lambda x: f"{x:.3f}"))
    print("Wrote data/simulated_incidents.csv, results/simulated_cell_day.csv,")
    print("results/daily_totals.csv, results/model_summary.csv, and results/demo_series.png")
