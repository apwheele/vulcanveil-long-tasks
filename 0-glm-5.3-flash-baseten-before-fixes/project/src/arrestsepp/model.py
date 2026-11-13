"""A self-exciting point process for crime with arrest-driven inhibition.

Crimes follow a self-exciting point process in space and time (Mohler et al.
2011) with a multiplicative arrest-dampening term on the log intensity:

    lambda(t, x) = mu * exp( kappa * S(t, x) - theta * A(t, x) ),

where S sums the excitation of past crimes and A the inhibition of past
arrests,

    S(t, x) = sum_j g(t - t_j) phi(x - x_j),     g(s) = exp(-s/tau)/tau,
    A(t, x) = sum_j h(t - a_j) phi(x - x_j),     h(s) = exp(-s/tau_a)/tau_a,

and phi is a Gaussian spatial kernel with scale sigma. The exponential link
keeps the intensity positive and makes inhibition multiplicative: an arrest
cuts the log intensity in its space-time footprint by theta h psi, so an
arrest in a hot area prevents more crimes in absolute terms. theta times the
expected crimes in an arrest's space-time footprint estimates the number of
crimes that arrest prevents.

Everything is discretized to cells and days; the same discretization is used
to simulate and to fit, and day lags are strictly positive so events do not
excite their own day. Because arrests happen where and shortly after crimes
happen, the arrest field is close to a delayed copy of the excitation field,
so the likelihood has a ridge on which excitation and dampening trade off.
`fit` therefore optimizes in stages, excitation first with dampening off,
then the arrest parameters from several starting values, and keeps the best
solution found.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

import numpy as np
from scipy.optimize import minimize
from scipy.signal import fftconvolve

CLIP = 50.0  # cap on the log intensity exponent

# Fit bounds on the log-scale parameters.
BOUNDS = {
    "mu": (1e-6, 1.0),
    "kappa": (1e-3, 3.0),
    "tau": (0.3, 60.0),
    "theta": (1e-3, 10.0),
    "tau_a": (0.5, 120.0),
}

# Starting values for the arrest stage (theta, tau_a). The likelihood is
# multimodal, so a few starts spanning short-and-strong to long-and-weak
# dampening are tried and the best log likelihood is kept.
ARREST_STARTS = [(1.0, 30.0), (2.0, 10.0), (6.0, 15.0)]


@dataclass
class Params:
    mu: float  # background rate per cell-day
    kappa: float  # excitation multiplier on the log intensity
    tau: float  # decay of the crime excitation kernel (days)
    sigma: float  # spatial kernel scale (cells), fixed in fitting
    theta: float  # arrest dampening (log scale, integrated over the kernel)
    tau_a: float  # decay of the arrest inhibition kernel (days)
    p_arrest: float = 0.0  # probability a crime leads to an arrest (simulation)
    delay_mean: float = 0.0  # mean crime-to-arrest delay (days, simulation)


def spatial_matrix(nside: int, sigma: float) -> np.ndarray:
    """Gaussian kernel phi between each pair of cells."""
    rr, cc = np.divmod(np.arange(nside * nside), nside)
    d2 = (rr[:, None] - rr[None, :]) ** 2 + (cc[:, None] - cc[None, :]) ** 2
    return np.exp(-d2 / (2 * sigma * sigma)) / (2 * np.pi * sigma * sigma)


def temporal_kernel(tau: float, L: int) -> np.ndarray:
    """Discrete exp kernel, lags s = 1..L (strictly past)."""
    s = np.arange(1, L + 1)
    return np.exp(-s / tau) / tau


def _lag_grid(counts: np.ndarray, tau: float, L: int) -> np.ndarray:
    """G[c, t] = sum_{s=1..L} g(s) * counts[c, t-s]; counts is (cells, T)."""
    L = int(min(L, counts.shape[1] - 1))
    ker = np.zeros(L + 1)
    ker[1:] = temporal_kernel(tau, L)
    out = fftconvolve(counts, ker[None, :], mode="full")[:, : counts.shape[1]]
    return out


def bin_counts(events: np.ndarray, ncells: int, T: int, col_day=0, col_cell=1) -> np.ndarray:
    """Counts per cell and day from an (day, cell) array."""
    out = np.zeros((ncells, T))
    if len(events):
        np.add.at(out, (events[:, col_cell].astype(int), events[:, col_day].astype(int)), 1.0)
    return out


def intensity(events: np.ndarray, arrests: np.ndarray, p: Params, nside: int, T: int,
              Phi: np.ndarray | None = None) -> np.ndarray:
    """Intensity matrix (cells, T). events and arrests are (day, cell) arrays."""
    ncells = nside * nside
    Phi = spatial_matrix(nside, p.sigma) if Phi is None else Phi
    L = int(min(np.ceil(8 * p.tau), T - 1))
    E = bin_counts(events, ncells, T)
    S = Phi @ _lag_grid(E, p.tau, L)
    loglam = np.log(p.mu) + np.clip(p.kappa * S, -30, CLIP)
    if p.theta > 0:
        L_a = int(min(np.ceil(8 * p.tau_a), T - 1))
        A = bin_counts(arrests, ncells, T)
        loglam = loglam - np.clip(p.theta * (Phi @ _lag_grid(A, p.tau_a, L_a)), 0, 2 * CLIP)
    return np.exp(np.clip(loglam, -30, CLIP))


def loglik(events: np.ndarray, arrests: np.ndarray, p: Params, nside: int, T: int) -> float:
    """Poisson log likelihood of the daily cell counts under the model (up to a constant)."""
    lam = intensity(events, arrests, p, nside, T)
    n = bin_counts(events, nside * nside, T)
    return float(np.sum(n * np.log(np.maximum(lam, 1e-300))) - lam.sum())


def simulate(rng: np.random.Generator, p: Params, nside: int, T: int) -> tuple[np.ndarray, np.ndarray]:
    """Simulate crimes and arrests on an nside x nside grid for T days.

    Euler simulation of the same discretized model the likelihood assumes:
    each day the intensity is computed from events and arrests strictly
    before the day, and Poisson counts are drawn per cell. A crime arrests
    with probability ``p_arrest`` after an exponential ``delay_mean`` delay,
    and the arrest dampens days after the arrest date. Returns (events,
    arrests), both (day, cell) arrays.
    """
    ncells = nside * nside
    Phi = spatial_matrix(nside, p.sigma)
    L = int(min(np.ceil(8 * p.tau), T - 1))
    L_a = int(min(np.ceil(8 * p.tau_a), T - 1))
    K_ev = temporal_kernel(p.tau, L)
    K_ar = temporal_kernel(p.tau_a, L_a)
    S = np.zeros((ncells, T))  # accumulated excitation, per future day
    A = np.zeros((ncells, T))  # accumulated inhibition
    ev: list[tuple[int, int]] = []
    ar: list[tuple[int, int]] = []
    pending: list[tuple[int, int]] = []  # (arrest day, cell)
    for d in range(T):
        due = [a for a in pending if a[0] == d]
        for _, a_cell in due:
            A[:, d:d + L_a] += K_ar[None, : min(L_a, T - d)] * Phi[:, [a_cell]]
            ar.append((d, a_cell))
        pending = [a for a in pending if a[0] > d]
        loglam = np.log(p.mu) + np.clip(p.kappa * S[:, d] - p.theta * A[:, d], -30, CLIP)
        n_new = rng.poisson(np.exp(np.clip(loglam, -30, CLIP)))
        for cell in np.nonzero(n_new)[0]:
            for _ in range(int(n_new[cell])):
                ev.append((d, int(cell)))
                if d + 1 < T:
                    S[:, d + 1:d + 1 + L] += K_ev[None, : min(L, T - d - 1)] * Phi[:, [int(cell)]]
                if p.p_arrest and rng.random() < p.p_arrest:
                    a_day = d + max(1, int(round(rng.exponential(p.delay_mean))))
                    if a_day < T:
                        pending.append((a_day, int(cell)))
    events = np.array(ev, dtype=float).reshape(-1, 2)
    arrests = np.array(ar, dtype=float).reshape(-1, 2)
    return events, arrests


def _fit_params(events, arrests, p0: Params, nside: int, T: int, with_arrests: bool, free: list[str]):
    names = ["mu", "kappa", "tau", "theta", "tau_a"]
    fit_names = [n for n in names if n in free]
    start = {"mu": p0.mu, "kappa": p0.kappa, "tau": p0.tau,
             "theta": max(p0.theta, 0.5), "tau_a": p0.tau_a}

    def unpack(v):
        d = {n: np.exp(x) for n, x in zip(fit_names, v)}
        return replace(p0, **d)

    def obj(v):
        p = unpack(v)
        if not with_arrests:
            p = replace(p, theta=0.0)
        return -loglik(events, arrests, p, nside, T)

    lo = np.log([BOUNDS[n][0] for n in fit_names])
    hi = np.log([BOUNDS[n][1] for n in fit_names])
    v0 = np.clip(np.log([start[n] for n in fit_names]), lo, hi)
    res = minimize(obj, v0, method="L-BFGS-B", bounds=list(zip(lo, hi)),
                   options={"maxiter": 150, "maxfun": 4000})
    p_hat = unpack(res.x)
    if not with_arrests:
        p_hat = replace(p_hat, theta=0.0)
    return p_hat, float(-res.fun), res


def fit(events: np.ndarray, arrests: np.ndarray, nside: int, T: int, start: Params | None = None,
        with_arrests: bool = True) -> dict:
    """Maximum likelihood fit by staged optimization with restarts.

    ``start`` gives the spatial scale and initial values. The excitation
    parameters (mu, kappa, tau) are fit first with dampening off; the arrest
    parameters (theta, tau_a) are then fit on top of that solution from each
    starting value in ``ARREST_STARTS``; the best arrest stage is re-optimized
    with all five parameters together; and the better of the joint and the
    two-parameter stage by log likelihood is kept. Returns a dict with the
    parameters, log likelihood, parameter count, AIC, convergence flag, and,
    for the with-arrests fit, the expected crimes prevented per arrest.
    """
    p0 = start or Params(mu=0.01, kappa=0.3, tau=5.0, sigma=1.5, theta=1.0, tau_a=30.0)
    p1, ll1, res1 = _fit_params(events, arrests, p0, nside, T, False, ["mu", "kappa", "tau"])
    if not with_arrests:
        return {"params": p1, "loglik": ll1, "n_par": 3, "aic": 6 - 2 * ll1,
                "converged": bool(res1.success), "with_arrests": False}
    best = None
    for th0, ta0 in ARREST_STARTS:
        p2, ll2, _ = _fit_params(events, arrests, replace(p1, theta=th0, tau_a=ta0),
                                 nside, T, True, ["theta", "tau_a"])
        if best is None or ll2 > best[1]:
            best = (p2, ll2)
    p2, ll2 = best
    p3, ll3, res3 = _fit_params(events, arrests, p2, nside, T, True,
                                ["mu", "kappa", "tau", "theta", "tau_a"])
    p_hat, ll, res = (p3, ll3, res3) if ll3 > ll2 else (p2, ll2, None)
    out = {"params": p_hat, "loglik": ll, "n_par": 5, "aic": 10 - 2 * ll,
           "converged": bool(res.success) if res is not None else True, "with_arrests": True}
    out["prevented_per_arrest"] = float(prevented_per_arrest(events, arrests, p_hat, nside, T))
    return out


def prevented_per_arrest(events: np.ndarray, arrests: np.ndarray, p: Params, nside: int, T: int,
                         counterfactual: bool = True) -> float:
    """Expected crimes prevented per arrest under the model.

    An arrest at day a_j, cell c_j multiplies the intensity in its space-time
    footprint by exp(-theta h(t - a_j) phi(x - c_j)); a first-order expansion
    gives theta times the expected crimes in that footprint as the expected
    number prevented. By default the footprint's expected crimes are computed
    under the counterfactual intensity with all arrest dampening switched off,
    which is closer to the first-order expansion's baseline than the fitted
    intensity is.
    """
    lam = intensity(events, arrests, replace(p, theta=0.0) if counterfactual else p, nside, T)
    L_a = int(min(np.ceil(8 * p.tau_a), T - 1))
    K_ar = temporal_kernel(p.tau_a, L_a)
    Phi = spatial_matrix(nside, p.sigma)
    M = Phi.T @ lam  # M[c, t] = sum_c' phi(c' - c) lam[c', t]
    total = 0.0
    for a_day, a_cell in arrests:
        d, c = int(a_day), int(a_cell)
        top = min(d + L_a, T)
        if d + 1 >= top:
            continue
        total += float(np.dot(K_ar[: top - d - 1], M[c, d + 1: top]))
    return p.theta * total / max(len(arrests), 1)