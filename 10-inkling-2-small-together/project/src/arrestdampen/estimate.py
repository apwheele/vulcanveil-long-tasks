"""Penalized-likelihood estimation of the arrest-dampened Hawkes model.

Model (log link):

    eta_it    = b0 + b1*x1_i + b2*x2_i + alpha*E_it - rho*S_it
    lambda_it = exp(eta_it)

with E, S built from the decay kernels in ``simulate``. The spatial
bandwidths (ell_exc, ell_sup) are held fixed at the values used to simulate;
in practice they are tuning parameters, and the analyst should check
sensitivity. Estimation is by L-BFGS-B on the negative Poisson log-likelihood
(dropping the log(n!) constant). Analytic gradients are used for the
coefficients and alpha/rho; the two log-decay parameters use finite
differences. Standard errors come from a numerical Hessian at the optimum.

The arrest effect is tested against the nested rho = 0 model with a
one-degree-of-freedom likelihood ratio test.
"""

from __future__ import annotations

from dataclasses import dataclass, asdict

import numpy as np
from scipy.optimize import minimize
from scipy.stats import chi2

from .simulate import histories, kernel_matrix  # noqa: F401  (re-exported for convenience)


@dataclass
class FitResult:
    params: dict
    ses: dict
    loglike: float
    loglike_null: float
    lrt_rho: float
    lrt_p: float
    averted: float          # model-based expected crimes averted by arrests
    averted_pct: float      # averted as a fraction of the no-arrest counterfactual
    n_events: int
    converged: bool
    grid: int
    days: int

    def to_dict(self):
        d = asdict(self)
        return d


def _prepare(sim):
    counts = sim["counts"]
    days, n = counts.shape
    grid = sim["grid"]
    events_by_day = [np.nonzero(row)[0] for row in counts]
    arr_days = {}
    for _, cell, a in sim["arrests"]:
        a = int(a)
        if 0 <= a < days:
            arr_days.setdefault(a, []).append(int(cell))
    return counts, events_by_day, arr_days, grid, days


def _objective_factory(counts, events_by_day, arr_days, x1, x2, grid, days,
                        ell_exc, ell_sup, burn_in, fit_rho):
    sl = slice(burn_in, days)

    def unpack(theta):
        if fit_rho:
            b0, b1, b2, alpha, rho = theta[:5]
            log_te, log_ts = theta[5], theta[6]
        else:
            b0, b1, b2, alpha = theta[:4]
            rho = 0.0
            log_te, log_ts = theta[4], theta[5]
        return b0, b1, b2, alpha, rho, float(np.exp(log_te)), float(np.exp(log_ts))

    def nll(theta):
        b0, b1, b2, alpha, rho, tau_exc, tau_sup = unpack(theta)
        E, S = histories(events_by_day, arr_days, grid, days, tau_exc, tau_sup, ell_exc, ell_sup)
        E, S = E[sl], S[sl]
        base = b0 + b1 * x1 + b2 * x2
        eta = base[None, :] + alpha * E - rho * S
        eta = np.clip(eta, -30, 30)
        lam = np.exp(eta)
        n = counts[sl].astype(float)
        return float((lam - n * eta).sum())

    return nll


def _grad_linear(theta, counts, events_by_day, arr_days, x1, x2, grid, days,
                 ell_exc, ell_sup, burn_in, fit_rho):
    """Analytic gradient wrt the linear parameters; NaN for the tau slots."""
    sl = slice(burn_in, days)
    if fit_rho:
        b0, b1, b2, alpha, rho = theta[:5]
        tau_exc, tau_sup = np.exp(theta[5]), np.exp(theta[6])
    else:
        b0, b1, b2, alpha = theta[:4]
        rho = 0.0
        tau_exc, tau_sup = np.exp(theta[4]), np.exp(theta[5])
    E, S = histories(events_by_day, arr_days, grid, days, tau_exc, tau_sup, ell_exc, ell_sup)
    E, S = E[sl], S[sl]
    base = b0 + b1 * x1 + b2 * x2
    eta = np.clip(base[None, :] + alpha * E - rho * S, -30, 30)
    resid = counts[sl].astype(float) - np.exp(eta)   # d loglik / d eta
    g = [-resid.sum(),
         -(resid * x1[None, :]).sum(),
         -(resid * x2[None, :]).sum(),
         -(resid * E).sum()]
    if fit_rho:
        g.append((resid * S).sum())   # d nll / d rho = -sum(resid * (-S))
    return np.array(g)


def _fit_once(counts, events_by_day, arr_days, x1, x2, grid, days,
              ell_exc, ell_sup, burn_in, fit_rho=True, maxiter=300):
    nll = _objective_factory(counts, events_by_day, arr_days, x1, x2, grid, days,
                             ell_exc, ell_sup, burn_in, fit_rho)
    p0 = max(counts[burn_in:].mean(), 1e-3)
    if fit_rho:
        theta0 = np.array([np.log(p0), 0.0, 0.0, 0.3, 0.4, np.log(6.0), np.log(12.0)])
        bounds = [(-9, 3), (-3, 3), (-3, 3), (0.0, 3.0), (0.0, 4.0),
                  (np.log(1.0), np.log(60.0)), (np.log(1.0), np.log(90.0))]
    else:
        theta0 = np.array([np.log(p0), 0.0, 0.0, 0.3, np.log(6.0), np.log(12.0)])
        bounds = [(-9, 3), (-3, 3), (-3, 3), (0.0, 3.0),
                  (np.log(1.0), np.log(60.0)), (np.log(1.0), np.log(90.0))]

    n_lin = len(theta0) - 2  # last two are log-taus, handled by finite differences

    def fun(theta):
        val = nll(theta)
        g_lin = _grad_linear(theta, counts, events_by_day, arr_days, x1, x2, grid, days,
                             ell_exc, ell_sup, burn_in, fit_rho)
        grad = np.empty_like(theta)
        grad[:n_lin] = g_lin
        for i in range(n_lin, len(theta)):
            h = 1e-4 * max(1.0, abs(theta[i]))
            tp, tm = theta.copy(), theta.copy()
            tp[i] += h; tm[i] -= h
            grad[i] = (nll(tp) - nll(tm)) / (2 * h)
        return val, grad

    res = minimize(fun, theta0, method="L-BFGS-B", jac=True, bounds=bounds,
                   options={"maxiter": maxiter, "ftol": 1e-7, "gtol": 1e-5})
    return res, nll


def _hessian_se(nll, theta, eps=1e-4):
    n = len(theta)
    H = np.empty((n, n))
    f0 = nll(theta)
    for i in range(n):
        for j in range(i, n):
            if i == j:
                h = eps * max(1.0, abs(theta[i]))
                tp, tm = theta.copy(), theta.copy()
                tp[i] += h; tm[i] -= h
                H[i, i] = (nll(tp) - 2 * f0 + nll(tm)) / h**2
            else:
                hi = eps * max(1.0, abs(theta[i]))
                hj = eps * max(1.0, abs(theta[j]))
                tpp, tpm = theta.copy(), theta.copy()
                tmp, tmm = theta.copy(), theta.copy()
                tpp[i] += hi; tpp[j] += hj
                tpm[i] += hi; tpm[j] -= hj
                tmp[i] -= hi; tmp[j] += hj
                tmm[i] -= hi; tmm[j] -= hj
                H[i, j] = H[j, i] = (nll(tpp) - nll(tpm) - nll(tmp) + nll(tmm)) / (4 * hi * hj)
    try:
        cov = np.linalg.inv(H)
        se = np.sqrt(np.diag(cov))
    except np.linalg.LinAlgError:
        se = np.full(n, np.nan)
    return se


def fit(sim, ell_exc=None, ell_sup=None, burn_in=None):
    """Fit the model to a simulated (or real) dataset; returns a FitResult."""
    p = sim["params"] if isinstance(sim["params"], dict) else {}
    grid = sim["grid"]; days = sim["days"]
    ell_exc = float(p.get("ell_exc", 1.4)) if ell_exc is None else ell_exc
    ell_sup = float(p.get("ell_sup", 1.4)) if ell_sup is None else ell_sup
    burn_in = int(p.get("burn_in", 0)) if burn_in is None else burn_in

    counts, events_by_day, arr_days, grid, days = _prepare(sim)
    x1, x2 = sim["x1"], sim["x2"]

    res_full, nll_full = _fit_once(counts, events_by_day, arr_days, x1, x2, grid, days,
                                   ell_exc, ell_sup, burn_in, fit_rho=True)
    res_null, nll_null = _fit_once(counts, events_by_day, arr_days, x1, x2, grid, days,
                                   ell_exc, ell_sup, burn_in, fit_rho=False)

    theta = res_full.x
    se = _hessian_se(nll_full, theta)
    names = ["b0", "b1", "b2", "alpha", "rho", "log_tau_exc", "log_tau_sup"]
    params = {k: float(v) for k, v in zip(names, theta)}
    params["tau_exc"] = float(np.exp(theta[5]))
    params["tau_sup"] = float(np.exp(theta[6]))
    ses = {k: float(v) for k, v in zip(names, se)}
    ses["tau_exc"] = float(np.exp(theta[5]) * se[5])
    ses["tau_sup"] = float(np.exp(theta[6]) * se[6])

    # implied averted crimes: expected counts with rho set to zero vs fitted
    sl = slice(burn_in, days)
    E, S = histories(events_by_day, arr_days, grid, days,
                     params["tau_exc"], params["tau_sup"], ell_exc, ell_sup)
    E, S = E[sl], S[sl]
    base = params["b0"] + params["b1"] * x1 + params["b2"] * x2
    lam_fit = np.exp(np.clip(base[None, :] + params["alpha"] * E - params["rho"] * S, -30, 30))
    lam_cf = np.exp(np.clip(base[None, :] + params["alpha"] * E, -30, 30))
    averted = float((lam_cf - lam_fit).sum())
    averted_pct = float(averted / lam_cf.sum()) if lam_cf.sum() > 0 else float("nan")

    lrt = 2.0 * (nll_null(res_null.x) - nll_full(res_full.x))
    lrt = max(lrt, 0.0)
    lrt_p = float(chi2.sf(lrt, df=1))

    return FitResult(
        params=params,
        ses=ses,
        loglike=float(-nll_full(theta)),
        loglike_null=float(-nll_null(res_null.x)),
        lrt_rho=float(lrt),
        lrt_p=lrt_p,
        averted=averted,
        averted_pct=averted_pct,
        n_events=int(counts[sl].sum()),
        converged=bool(res_full.success),
        grid=grid,
        days=days,
    )
