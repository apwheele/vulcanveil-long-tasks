"""Discrete-time, grid-based Hawkes process with an arrest-dampening term.

The log intensity for cell ``i`` on day ``t`` is

    eta_it = b0 + b1 * x1_i + b2 * x2_i + alpha * E_it - rho * S_it
    lambda_it = exp(eta_it)

E (excitation) accumulates spatial kernel mass from past *crimes*; S
(suppression) accumulates kernel mass from past *arrests*, with the arrest
taking effect ``1 + Geometric(mean_delay)`` days after the crime that produced
it (an arrest happens *after* the event). Both kernels are normalised to unit
mass over the window and carry a geometric time decay, so ``alpha`` and
``rho`` are interpretable as branching ratios: ``alpha`` is the expected
number of follow-on crimes an event generates, ``rho * (mass actually
delivered during the window)`` is the suppression per arrest.

This is the model of the paper: a self-exciting point process (Mohler et
al. 2011) with an additional inhibitory mark, the sign and rough size of
which motivate from Wheeler, Riddell & Haberman (2021), who found arrests
reduce the probability of a near-repeat crime by 20-40%.
"""

from __future__ import annotations

from dataclasses import dataclass, asdict

import numpy as np
from scipy import sparse
from scipy.ndimage import gaussian_filter
from scipy.spatial import cKDTree


@dataclass
class SimParams:
    grid: int = 24              # grid is grid x grid cells
    days: int = 240             # length of the series (including burn-in)
    burn_in: int = 60           # days discarded from the analysis window
    b0: float = -3.0            # log baseline rate per cell-day
    b1: float = 0.9             # coefficient on x1 (e.g. retail density)
    b2: float = -0.7            # coefficient on x2 (e.g. vacancy)
    alpha: float = 0.35         # excitation branching ratio (expected offspring per crime)
    rho: float = 0.5            # suppression branching ratio per arrest
    tau_exc: float = 6.0        # days, excitation time decay
    tau_sup: float = 12.0       # days, suppression time decay
    ell_exc: float = 1.4        # cells, excitation spatial bandwidth (Gaussian sigma)
    ell_sup: float = 1.4        # cells, suppression spatial bandwidth
    p_arrest: float = 0.22      # probability a crime leads to an arrest
    mean_delay: float = 4.0     # mean days from crime to arrest (geometric, >= 1)
    seed: int = 20240613


TRUE = SimParams()  # calibration used in the paper's simulation study


def smooth_covariate(rng: np.random.Generator, grid: int, smooth: float = 2.0) -> np.ndarray:
    """Spatially smooth standard-normal covariate field over the grid."""
    field = gaussian_filter(rng.normal(size=(grid, grid)), smooth)
    field = field - field.mean()
    return (field / (field.std() + 1e-12)).ravel()


def kernel_matrix(grid: int, ell: float, cutoff: float = 3.0):
    """Sparse K with K[i, j] = unit spatial mass spread from cell j onto cell i.

    Columns sum to 1 (mass is conserving), truncated Gaussian at ``cutoff * ell``.
    """
    coords = np.array(np.meshgrid(np.arange(grid), np.arange(grid), indexing="ij")).reshape(2, -1).T
    tree = cKDTree(coords)
    pairs = tree.query_pairs(cutoff * ell, output_type="ndarray")
    diag = np.arange(grid * grid)
    if pairs.size:
        rows = np.concatenate([pairs[:, 0], pairs[:, 1], diag])
        cols = np.concatenate([pairs[:, 1], pairs[:, 0], diag])
    else:
        rows = cols = diag
    d = np.sqrt(((coords[rows] - coords[cols]) ** 2).sum(axis=1))
    vals = np.exp(-(d**2) / (2 * ell**2))
    K = sparse.csc_matrix((vals, (rows, cols)), shape=(grid * grid, grid * grid))
    K = K.multiply(1.0 / np.asarray(K.sum(axis=0)).ravel())  # column-normalise
    return K.tocsr()


def _daily_weights(tau: float):
    """Return (w0, d) such that the day-k weight is d**k and sums to w0/(1-d) == 1."""
    d = np.exp(-1.0 / tau)
    return 1.0 - d, d


def histories(counts_by_day, arrest_days, grid, days, tau_exc, tau_sup, ell_exc, ell_sup):
    """Return E_hist, S_hist of shape (days, grid*grid).

    ``counts_by_day`` : list of length ``days``; entry t is a (n,) vector of cell counts.
    ``arrest_days``   : dict day -> array of cell indices whose originating crime's
                        arrest takes effect that day.
    E[t] / S[t] are the excitation/suppression entering the intensity on day t,
    i.e. built from events strictly before day t.
    """
    n = grid * grid
    K_exc, K_sup = kernel_matrix(grid, ell_exc), kernel_matrix(grid, ell_sup)
    w_e, dE = _daily_weights(tau_exc)
    w_s, dS = _daily_weights(tau_sup)
    E = np.zeros(n)
    S = np.zeros(n)
    E_hist = np.empty((days, n))
    S_hist = np.empty((days, n))
    for t in range(days):
        if t in arrest_days:
            add = np.bincount(np.asarray(arrest_days[t], dtype=int), minlength=n).astype(float)
            if add.sum():
                S = dS * S + w_s * (K_sup @ add)
            else:
                S = dS * S
        else:
            S = dS * S
        E_hist[t] = E
        S_hist[t] = S
        add = np.bincount(counts_by_day[t], minlength=n).astype(float) if len(counts_by_day[t]) else None
        if add is not None and add.sum():
            E = dE * E + w_e * (K_exc @ add)
        else:
            E = dE * E
    return E_hist, S_hist


def simulate(params: SimParams = TRUE):
    """Simulate one world. Returns a dict with events, arrests, covariates, counts."""
    p = params
    rng = np.random.default_rng(p.seed)
    grid, n = p.grid, p.grid * p.grid
    x1 = smooth_covariate(rng, grid, 2.0)
    x2 = smooth_covariate(rng, grid, 2.0)
    K_exc, K_sup = kernel_matrix(grid, p.ell_exc), kernel_matrix(grid, p.ell_sup)
    w_e, dE = _daily_weights(p.tau_exc)
    w_s, dS = _daily_weights(p.tau_sup)

    base = p.b0 + p.b1 * x1 + p.b2 * x2
    E = np.zeros(n)
    S = np.zeros(n)
    arrest_schedule: dict[int, list[int]] = {}
    counts = np.zeros((p.days, n), dtype=np.int64)
    arrests: list[tuple[int, int, int]] = []  # (event_day, cell, arrest_day)

    for t in range(p.days):
        if t in arrest_schedule:
            add = np.bincount(arrest_schedule.pop(t), minlength=n).astype(float)
            S = dS * S + w_s * (K_sup @ add)
        else:
            S = dS * S
        eta = base + p.alpha * E - p.rho * S
        lam = np.exp(np.clip(eta, -30, 30))
        c = rng.poisson(lam)
        counts[t] = c
        if c.sum() > 0:
            todays = np.repeat(np.arange(n), c)
            E = dE * E + w_e * (K_exc @ np.bincount(todays, minlength=n).astype(float))
            hit = rng.random(todays.size) < p.p_arrest
            for cell, arrested in zip(todays[hit], hit[hit]):
                delay = 1 + rng.geometric(1.0 / p.mean_delay)
                a_day = t + int(delay)
                arrests.append((t, int(cell), a_day))
                arrest_schedule.setdefault(a_day, []).append(int(cell))
        else:
            E = dE * E

    ev_idx = np.nonzero(counts.ravel())[0]
    ev_days = ev_idx // n
    ev_cells = ev_idx % n
    keep = ev_days >= p.burn_in
    arrests_arr = np.array(arrests, dtype=int).reshape(-1, 3) if arrests else np.empty((0, 3), dtype=int)
    keep_arrest = arrests_arr[:, 0] >= p.burn_in
    return {
        "grid": grid,
        "days": p.days,
        "burn_in": p.burn_in,
        "x1": x1,
        "x2": x2,
        "events": np.column_stack([ev_days[keep], ev_cells[keep]]),
        "arrests": arrests_arr[keep_arrest],
        "counts": counts,
        "params": asdict(p),
        "n_events": int(keep.sum()),
        "n_arrests": int(keep_arrest.sum()),
    }


def arrest_days_dict(sim) -> dict[int, list[int]]:
    """Map arrest_day -> list of cells where the originating crime happened."""
    out: dict[int, list[int]] = {}
    for _, cell, a in sim["arrests"]:
        a = int(a)
        if 0 <= a < sim["days"]:
            out.setdefault(a, []).append(int(cell))
    return out


def counts_by_day_from(sim) -> list[np.ndarray]:
    return [np.nonzero(row)[0] for row in sim["counts"]]
