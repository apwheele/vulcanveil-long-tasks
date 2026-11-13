"""A fast, exact evaluation of the same log-likelihood, by one pass over time.

``process.py`` states the model in the most direct form: for every event, sum the
kernel over every earlier event. That is O(N^2) in memory and time, which is fine
for a few thousand events and painful beyond that.

Because the temporal kernel is exponential, the same sums can be carried forward
instead of recomputed. Sweeping the events and the arrests in time order, keep
three accumulators on the grid of cells. For a time ``t`` they hold, over the
events already seen and not yet cleared,

    S[c]  = sum_i exp(-beta (t - t_i))
    T[c]  = sum_i (t - t_i) exp(-beta (t - t_i))
    D[c]  = sum_i exp(-beta (t - t_i))   against the kernel's derivative in sigma

Advancing the clock by ``d`` days is

    T <- (T + d S) exp(-beta d),   S <- S exp(-beta d),   D <- D exp(-beta d),

a crime adds one to ``S`` and ``D`` in its cell, and a clearance withdraws the
contribution the cleared event still owns, ``exp(-beta (u_i - t_i))``. Reading
the kernel off the grid of offsets then gives the intensity at an event in
O(cells), so a whole pass costs O(N * cells) instead of O(N^2).

``scripts/00_verify.py`` checks this module against ``process.py`` to machine
precision on both demonstration worlds, so the two can be used interchangeably:
``process`` to read, ``sweep`` to run.
"""

from __future__ import annotations

import time
from dataclasses import replace

import numpy as np
from scipy.optimize import minimize

from .process import (BOUNDS, FLOOR, MODEL_PARAMS, Design, Fit, Kernel, Params,
                      _clipped, _compensator, _with)


def _setup(d: Design) -> dict:
    """Cell indices and, for each event, the kernel offsets to every cell."""
    nr, nc = d.nr, d.nc
    cells_r = np.repeat(np.arange(nr), nc)
    cells_c = np.tile(np.arange(nc), nr)
    dr = (d.row[:, None] - cells_r[None, :]) % nr
    dc = (d.col[:, None] - cells_c[None, :]) % nc
    return {"cid": (d.row * nc + d.col).astype(np.int64),
            "idx": (dr * nc + dc).astype(np.int64)}


def _accumulate(d: Design, p: Params, model: str, setup: dict):
    """One pass over a merged timeline of events and arrests.

    The clock stops at every event and every arrest, so a clearance always acts
    at its own instant: it withdraws the excitation the cleared event still owns,
    ``exp(-beta (u_i - t_i))``, not a value decayed past it.
    """
    nr, nc = d.nr, d.nc
    kern = Kernel.build(nr, nc, p.sigma)
    Wf = kern.W.ravel()
    dWf = kern.dW.ravel()
    cid, idx = setup["cid"], setup["idx"]
    t, u = d.t, d.arrest_t
    n = d.n
    beta = p.beta

    S = np.zeros(nr * nc)
    T = np.zeros(nr * nc)
    D = np.zeros(nr * nc)
    E = np.empty(n)
    Edt = np.empty(n)
    Eds = np.empty(n)

    if model == "trunc":
        fin = np.flatnonzero(np.isfinite(u) & (u <= d.T))
        fin = fin[np.argsort(u[fin], kind="stable")]
        at = u[fin]
        acid = cid[fin]
        alag = u[fin] - t[fin]  # age of the event when it is cleared
    else:
        at = np.zeros(0)
        acid = np.zeros(0, dtype=np.int64)
        alag = np.zeros(0)

    now = 0.0
    j = 0  # pointer into the arrests
    k = 0  # pointer into the events
    while k < n or j < at.size:
        te = t[k] if k < n else np.inf
        ta = at[j] if j < at.size else np.inf
        when = te if te <= ta else ta
        if when > now:
            dd = when - now
            decay = np.exp(-beta * dd)
            T += dd * S          # dT/dt = S - beta T  ->  T <- (T + d S) exp(-beta d)
            T *= decay
            S *= decay
            D *= decay
            now = when

        # A clearance at this instant stops the event triggering anything at or
        # after it, so it is withdrawn before any event at the same instant.
        while j < at.size and at[j] == when:
            c = acid[j]
            w = np.exp(-beta * alag[j])
            S[c] -= w
            T[c] -= alag[j] * w
            D[c] -= w
            j += 1

        # All events at this instant see the same state, then all join it.
        if k < n and t[k] == when:
            k2 = k + 1
            while k2 < n and t[k2] == when:
                k2 += 1
            for ii in range(k, k2):
                wv = Wf[idx[ii]]
                E[ii] = S @ wv
                Edt[ii] = T @ wv
                Eds[ii] = D @ dWf[idx[ii]]
            for ii in range(k, k2):
                c = cid[ii]
                S[c] += 1.0
                D[c] += 1.0
            k = k2
    return E, Edt, Eds


def intensity_at_events(d: Design, p: Params, model: str = "trunc",
                        setup: dict | None = None) -> np.ndarray:
    """The conditional intensity at each observed event."""
    if model == "null":
        return np.full(d.n, p.mu)
    setup = setup or _setup(d)
    E, _, _ = _accumulate(d, p, model, setup)
    return np.maximum(p.mu + p.k * p.beta * E, FLOOR)


def loglik(d: Design, p: Params, model: str = "trunc", setup: dict | None = None) -> float:
    """Log-likelihood in one pass over the events."""
    if model == "null":
        return float(d.n * np.log(p.mu) - p.mu * d.n_cells * d.T)
    setup = setup or _setup(d)
    E, _, _ = _accumulate(d, p, model, setup)
    lam = p.mu + p.k * p.beta * E
    if not np.all(np.isfinite(lam)) or np.any(lam <= FLOOR):
        return -np.inf
    return float(np.sum(np.log(lam))) - _compensator(d, p, model)


def loglik_grad(d: Design, p: Params, model: str = "trunc", setup: dict | None = None):
    """Log-likelihood and its gradient with respect to the natural parameters."""
    names = MODEL_PARAMS[model]
    if model == "null":
        return (float(d.n * np.log(p.mu) - p.mu * d.n_cells * d.T),
                np.array([d.n / p.mu - d.n_cells * d.T]))
    setup = setup or _setup(d)
    E, Edt, Eds = _accumulate(d, p, model, setup)
    lam = p.mu + p.k * p.beta * E
    if not np.all(np.isfinite(lam)) or np.any(lam <= FLOOR):
        return -np.inf, np.full(len(names), np.nan)

    deriv = {
        "mu": np.ones_like(lam),
        "k": p.beta * E,
        "beta": p.k * (E - p.beta * Edt),
        "sigma": p.k * p.beta * Eds,
    }
    g = np.array([float(np.sum(deriv[nm] / lam)) for nm in names])
    comp, dcomp = _compensator(d, p, model, grad=True)
    for idx, nm in enumerate(names):
        g[idx] -= dcomp[nm]
    return float(np.sum(np.log(lam))) - comp, g


def fit(d: Design, model: str = "trunc", start: Params | None = None, maxiter: int = 400,
        n_starts: int = 3) -> Fit:
    """Maximum likelihood fit with box bounds, from a few starting values."""
    names = MODEL_PARAMS[model]
    start = _clipped(start or Params())
    starts = [start]
    for j in range(1, n_starts):
        starts.append(_clipped(replace(
            start,
            k=float(np.clip(start.k * np.exp(1.1 * j - 0.7), 0.03, 0.9)),
            beta=float(np.clip(start.beta * np.exp(1.2 * (j - 1)), 1 / 3000, 1.5)),
            sigma=float(np.clip(start.sigma * np.exp(0.9 * (j - 1)), 0.4, 10.0)))))
    bounds = [BOUNDS[nm] for nm in names]
    setup = None if model == "null" else _setup(d)
    best: Fit | None = None
    t0 = time.perf_counter()
    for s in starts:
        x0 = np.array([getattr(s, nm) for nm in names], dtype=float)

        def fun(x, _names=names, _model=model, _setup=setup):
            ll, g = loglik_grad(d, _with(Params(), _names, x), _model, setup=_setup)
            return -ll, -g

        res = minimize(fun, x0, jac=True, method="L-BFGS-B", bounds=bounds,
                       options=dict(maxiter=maxiter, ftol=1e-12, gtol=1e-9))
        f = Fit(model=model, params=_with(s, names, res.x), loglik=float(-res.fun),
                n_params=len(names), converged=bool(res.success), n_events=d.n)
        if best is None or f.loglik > best.loglik:
            best = f
    best.seconds = time.perf_counter() - t0
    return best


def fit_all(d: Design, models=("null", "plain", "trunc"), **kw) -> dict:
    """Fit several models in order, each warm-started from the previous."""
    out: dict[str, Fit] = {}
    for m in models:
        start = None
        if m in ("trunc", "plain") and "null" in out:
            start = replace(Params(), mu=out["null"].params.mu)
        if m == "trunc" and "plain" in out:
            start = out["plain"].params
        out[m] = fit(d, m, start=start, **kw)
    return out


def likelihood_ratio(nested: Fit, full: Fit) -> dict:
    """Likelihood ratio test of ``nested`` against ``full``."""
    from scipy.stats import chi2

    stat = 2.0 * (full.loglik - nested.loglik)
    dof = max(full.n_params - nested.n_params, 1)
    return {"chi2": float(stat), "df": int(dof), "p_value": float(chi2.sf(stat, dof))}
