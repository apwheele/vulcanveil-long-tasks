"""The same likelihood as ``process.py``, computed by a recursive sweep.

``process.py`` builds the kernel sums one block of events at a time, which is
easy to check by hand but costs O(N^2). Here the exponential waiting time is
used: the excitation reaching day ``t`` is the excitation reaching the previous
event time, decayed by ``exp(-beta * dt)``, plus whatever the events in between
added, minus whatever the arrests in between removed. Maintaining two grids of
that state (weighted by ``1`` and by ``t - t_j``) gives every kernel sum in
O(N * cells) after the first pass, and the derivative with respect to ``beta``
falls out of the second grid.

The two implementations are required to agree to floating-point tolerance; the
test suite and ``scripts/00_verify.py`` check that.
"""

from __future__ import annotations

import time
from dataclasses import replace

import numpy as np
from scipy.optimize import minimize

from .process import BOUNDS, FLOOR, MODEL_PARAMS, Design, Fit, Kernels, Params


def _cell_tables(kern: Kernels, nr: int, nc: int):
    """For every cell, the excitation kernel laid out by source cell.

    ``W[r, c, a, b] = kern.W[(r - a) mod nr, (c - b) mod nc]``, so the kernel sum
    at cell ``(r, c)`` is ``sum(S * W[r, c])``.
    """
    W = np.empty((nr, nc, nr, nc))
    dW = np.empty_like(W)
    ar = np.arange(nr)
    ac = np.arange(nc)
    for r in range(nr):
        ir = (r - ar) % nr
        for c in range(nc):
            ic = (c - ac) % nc
            W[r, c] = kern.W[np.ix_(ir, ic)]
            dW[r, c] = kern.dW[np.ix_(ir, ic)]
    return W, dW


def sweep(d: Design, p: Params, model: str = "trunc", kern: Kernels | None = None,
          tables=None):
    """Kernel sums at every event: ``E``, ``dt * E`` and the ``sigma`` derivative.

    Returns ``(E, E_dt, E_ds)`` where

        E_i    = sum_{j < i, still triggering} exp(-beta (t_i - t_j)) W(r_i - r_j, c_i - c_j)
        E_dt_i = sum_j (t_i - t_j) exp(-beta (t_i - t_j)) W(...)
        E_ds_i = sum_j exp(-beta (t_i - t_j)) dW/dsigma(...)
    """
    n = d.n
    if n == 0:
        return np.zeros(0), np.zeros(0), np.zeros(0)
    nr, nc = d.nr, d.nc
    kern = kern or Kernels.build(nr, nc, p.sigma, p.rho)
    Wt, dWt = tables if tables is not None else _cell_tables(kern, nr, nc)

    S = np.zeros((nr, nc))  # sum_j exp(-beta (t - t_j)) over events still triggering
    S2 = np.zeros((nr, nc))  # the same, weighted by (t - t_j)
    E = np.zeros(n)
    E_dt = np.zeros(n)
    E_ds = np.zeros(n)

    if model == "trunc":
        fin = np.isfinite(d.arrest_t) & (d.arrest_t <= d.T)
        ue = d.arrest_t[fin]
        re = d.row[fin]
        ce = d.col[fin]
        te = d.t[fin]
        o = np.argsort(ue, kind="stable")
        ue, re, ce, te = ue[o], re[o], ce[o], te[o]
    else:
        ue = re = ce = te = np.zeros(0)

    ptr = 0
    t_prev = d.t[0]
    i = 0
    while i < n:
        j = i
        while j + 1 < n and d.t[j + 1] == d.t[i]:
            j += 1  # events sharing a day must not excite each other
        tau = d.t[i]
        dt = tau - t_prev
        if dt > 0.0:
            dec = np.exp(-p.beta * dt)
            S *= dec
            S2 *= dec
            while ptr < ue.size and ue[ptr] <= tau:
                age = tau - te[ptr]
                de = np.exp(-p.beta * age)
                S[re[ptr], ce[ptr]] -= de
                S2[re[ptr], ce[ptr]] -= age * de
                ptr += 1
        for m in range(i, j + 1):
            r, c = d.row[m], d.col[m]
            w = Wt[r, c]
            E[m] = float(np.sum(S * w))
            E_dt[m] = float(np.sum(S2 * w))
            E_ds[m] = float(np.sum(S * dWt[r, c]))
        for m in range(i, j + 1):
            S[d.row[m], d.col[m]] += 1.0
        t_prev = tau
        i = j + 1
    return E, E_dt, E_ds


def _comp(d: Design, p: Params, model: str) -> tuple[float, dict]:
    """Compensator and its gradient."""
    h = (d.T - d.t) if model == "plain" else np.clip(np.minimum(d.arrest_t, d.T) - d.t, 0.0, None)
    e_h = np.exp(-p.beta * h)
    value = p.mu * d.n_cells * d.T + p.k * float(np.sum(1.0 - e_h))
    grad = dict(mu=d.n_cells * d.T, k=float(np.sum(1.0 - e_h)),
                beta=p.k * float(np.sum(h * e_h)), sigma=0.0)
    return float(value), grad


def loglik(d: Design, p: Params, model: str = "trunc") -> float:
    """Log-likelihood of the observed events."""
    if model == "null":
        return float(d.n * np.log(p.mu) - p.mu * d.n_cells * d.T)
    E, _, _ = sweep(d, p, model)
    lam = p.mu + p.k * p.beta * E
    if not np.all(np.isfinite(lam)) or np.any(lam <= 0.0):
        return -np.inf
    comp, _ = _comp(d, p, model)
    return float(np.sum(np.log(lam)) - comp)


def loglik_grad(d: Design, p: Params, model: str = "trunc"):
    """Log-likelihood and its gradient with respect to ``mu``, ``k``, ``beta``, ``sigma``."""
    names = MODEL_PARAMS[model]
    if model == "null":
        return (float(d.n * np.log(p.mu) - p.mu * d.n_cells * d.T),
                np.array([d.n / p.mu - d.n_cells * d.T]))
    E, E_dt, E_ds = sweep(d, p, model)
    lam = p.mu + p.k * p.beta * E
    if not np.all(np.isfinite(lam)) or np.any(lam <= 0.0):
        return -np.inf, np.full(len(names), np.nan)
    comp, dcomp = _comp(d, p, model)
    out = {"mu": float(np.sum(1.0 / lam)) - dcomp["mu"],
           "k": float(np.sum(p.beta * E / lam)) - dcomp["k"],
           "beta": float(np.sum(p.k * (E - p.beta * E_dt) / lam)) - dcomp["beta"],
           "sigma": float(np.sum(p.k * p.beta * E_ds / lam))}
    return float(np.sum(np.log(lam)) - comp), np.array([out[nm] for nm in names])


def fit(d: Design, model: str = "trunc", start: Params | None = None, maxiter: int = 400,
        n_starts: int = 2) -> Fit:
    """Maximum likelihood fit on the natural scale, with box bounds."""
    names = MODEL_PARAMS[model]
    start = start or Params()
    vals = {nm: float(np.clip(getattr(start, nm), BOUNDS[nm][0] * (1 + 1e-9),
                              BOUNDS[nm][1] * (1 - 1e-9))) if nm in BOUNDS else getattr(start, nm)
            for nm in Params.__dataclass_fields__}
    start = Params(**vals)
    starts = [start]
    for j in range(1, n_starts):
        starts.append(replace(
            start,
            k=float(np.clip(start.k * np.exp(0.9 * j - 0.6), 0.02, 0.9)),
            beta=float(np.clip(start.beta * np.exp(1.0 * (j - 1)), BOUNDS["beta"][0], BOUNDS["beta"][1])),
            sigma=float(np.clip(start.sigma * np.exp(0.5 * (j - 1)), 0.3, 12.0))))
    bounds = [BOUNDS[nm] for nm in names]
    best = None
    t0 = time.perf_counter()
    for s in starts:
        x0 = np.array([getattr(s, nm) for nm in names], dtype=float)

        def fun(x, _names=names, _model=model):
            pr = _vals(s, _names, x)
            ll, g = loglik_grad(d, pr, _model)
            return -ll, -g

        res = minimize(fun, x0, jac=True, method="L-BFGS-B", bounds=bounds,
                       options=dict(maxiter=maxiter, ftol=1e-12, gtol=1e-9))
        f = Fit(model=model, params=_vals(s, names, res.x), loglik=float(-res.fun),
                n_params=len(names), converged=bool(res.success), n_events=d.n)
        if best is None or f.loglik > best.loglik:
            best = f
    best.seconds = time.perf_counter() - t0
    return best


def _vals(base: Params, names, x) -> Params:
    d = base.as_dict()
    for nm, v in zip(names, x):
        d[nm] = float(v)
    return Params(**d)


def fit_all(d: Design, models=("null", "plain", "trunc"), **kw) -> dict:
    """Fit several models, each warm-started from the simplest one."""
    out: dict[str, Fit] = {}
    for m in models:
        start = None
        if m in ("trunc", "suppress") and "plain" in out:
            start = out["plain"].params
        elif m == "plain" and "null" in out:
            start = replace(Params(), mu=out["null"].params.mu)
        out[m] = fit(d, m, start=start, **kw)
    return out


def lr_test(small: Fit, big: Fit) -> tuple[float, float, int]:
    """Likelihood ratio statistic, its p-value, and the degrees of freedom."""
    from scipy.stats import chi2

    stat = 2.0 * (big.loglik - small.loglik)
    dof = max(big.n_params - small.n_params, 0)
    p = float(chi2.sf(stat, dof)) if dof else float("nan")
    return float(stat), p, dof
