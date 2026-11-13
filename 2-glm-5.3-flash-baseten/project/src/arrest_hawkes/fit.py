"""Estimate the arrest-dampened Hawkes model by profiled maximum likelihood.

The background rates ``mu`` are nuisance parameters: for fixed ``(alpha,
beta, kappa, sigma)`` their conditional MLE is found with a few EM
iterations (each event is split into a background and a triggered part,
Mohler et al. 2011; Mohler 2014), and the outer parameters are optimized
numerically over this profile. The arrest hazard ``delta`` has a closed
form MLE given the exposure (total crime-days at risk), so it is profiled
out too: only four outer parameters are optimized.

Two practical guards against a degenerate corner of the likelihood are
built in. With ``kappa`` near one the model can explain any clustering as a
burst inside each crime's pre-arrest window, provided ``alpha`` grows to
compensate, so ``kappa`` is capped at ``KAPPA_MAX`` and ``alpha`` at
``ALPHA_MAX``. The optimizer also starts from several points and keeps the
best likelihood. Both bounds are wide relative to published crime
estimates, and the paper reports what the cap rules out.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.optimize import minimize

from .process import (
    Events,
    Params,
    _G,
    active_time,
    kernel_matrix,
    trigger_weights,
)

KAPPA_MAX = 0.95
ALPHA_MAX = 4.0


@dataclass
class FitResult:
    """A fitted model: parameters, profile log likelihood, and standard errors."""

    params: Params
    delta: float           # arrest hazard (MLE given exposure)
    ll: float              # profile log likelihood at the optimum
    se: dict               # standard errors for the outer parameters
    naive: bool            # True when kappa was fixed at 0 (plain Hawkes)

    def r(self):
        """Expected offspring per crime under the fitted arrest dampening."""
        return self.params.r(self.delta)


def _sigmoid(z):
    return 1.0 / (1.0 + np.exp(-z))


def _profile(events, T, centroids, alpha, beta, kappa, sigma, iters=25, tol=1e-6):
    """Conditional MLE of ``mu`` by EM, and the profile log likelihood."""
    K = kernel_matrix(centroids, sigma)
    C = K.shape[0]
    p = Params(np.ones(C), alpha, beta, kappa, sigma)
    w = trigger_weights(events, p, K, T)
    g = _G(events, p, T)
    nar = int((events.arrest <= T).sum())
    a_exp = active_time(events, T)
    delta = nar / a_exp if nar else 1.0 / T
    extra = -g
    if nar and kappa > 0:
        extra += nar * np.log(delta) - delta * a_exp

    cell = events.cell
    n_c = np.bincount(cell, minlength=C).astype(float)
    mu = np.maximum(n_c / T * 0.5, 1e-4)
    for _ in range(iters):
        lam = np.maximum(mu[cell] + w, 1e-12)
        mu_new = np.maximum(
            np.bincount(cell, weights=mu[cell] / lam, minlength=C) / T, 1e-6
        )
        d = np.max(np.abs(mu_new - mu)) / max(mu_new.mean(), 1e-9)
        mu = mu_new
        if d < tol:
            break
    lam = np.maximum(mu[cell] + w, 1e-12)
    ll = float(np.log(lam).sum() - T * mu.sum() + extra)
    return mu, ll, delta


def _neg_ll(theta, events, T, centroids, naive):
    alpha, beta = np.exp(theta[0]), np.exp(theta[1])
    sigma = np.exp(theta[2])
    kappa = 0.0 if naive else KAPPA_MAX * _sigmoid(theta[3])
    _, ll, _ = _profile(events, T, centroids, alpha, beta, kappa, sigma)
    return -ll


_LOG_A0, _LOG_A1 = np.log(0.02), np.log(ALPHA_MAX)
_BOUNDS = [(_LOG_A0, _LOG_A1), (-6.0, 4.0), (-2.0, 4.0), (-9.0, 9.0)]


def _starts():
    """Starting points: a mid range one and a low-excitation one."""
    z_half = np.log((0.5 / KAPPA_MAX) / (1 - 0.5 / KAPPA_MAX))
    z_low = np.log((0.3 / KAPPA_MAX) / (1 - 0.3 / KAPPA_MAX))
    return [
        np.array([np.log(1.0), np.log(0.5), np.log(1.5), z_half]),
        np.array([np.log(0.3), np.log(0.3), np.log(1.5), z_low]),
    ]


def fit(events, T, centroids, naive=False, maxiter=60, seed=None):
    """Fit by profiled maximum likelihood, multi-start.

    With ``naive=True`` the arrest term is dropped (``kappa`` fixed at 0 and
    the arrest likelihood removed), giving the ordinary Hawkes fit of
    Mohler et al. (2011) on the same events. ``seed`` is accepted for
    interface compatibility and ignored.
    """
    best = None
    for th0 in _starts():
        th0 = th0 if not naive else th0[:3]
        res = minimize(
            _neg_ll, th0, args=(events, T, centroids, naive),
            method="L-BFGS-B", bounds=_BOUNDS[: len(th0)],
            options={"maxiter": maxiter},
        )
        if best is None or res.fun < best.fun:
            best = res
    res = best
    alpha, beta, sigma = np.exp(res.x[0]), np.exp(res.x[1]), np.exp(res.x[2])
    kappa = 0.0 if naive else float(KAPPA_MAX * _sigmoid(res.x[3]))
    mu, ll, delta = _profile(events, T, centroids, alpha, beta, kappa, sigma)
    p = Params(mu, float(alpha), float(beta), kappa, float(sigma))

    se = {}
    if not naive:
        h = _hessian(lambda z: _neg_ll(z, events, T, centroids, False), res.x)
        try:
            cov = np.linalg.inv(h)
            ses = np.sqrt(np.clip(np.diag(cov), 0, None))
            s = _sigmoid(res.x[3])
            se = {
                "alpha": float(alpha * ses[0]),
                "beta": float(beta * ses[1]),
                "sigma": float(sigma * ses[2]),
                "kappa": float(KAPPA_MAX * s * (1 - s) * ses[3]),
            }
        except np.linalg.LinAlgError:
            pass
    return FitResult(p, float(delta), ll, se, naive)


def naive_fit(events, T, centroids, maxiter=60, seed=None):
    """The ordinary Hawkes fit (``kappa = 0``, no arrest term) on the same events."""
    return fit(events, T, centroids, naive=True, maxiter=maxiter)


def _hessian(f, x, h=1e-3):
    """Central-difference Hessian of ``f`` at ``x``."""
    n = len(x)
    hh = np.full(n, h)
    out = np.zeros((n, n))
    for i in range(n):
        for j in range(i, n):
            ei, ej = np.zeros(n), np.zeros(n)
            ei[i], ej[j] = hh[i], hh[j]
            v = (f(x + ei + ej) - f(x + ei - ej) - f(x - ei + ej) + f(x - ei - ej))
            out[i, j] = out[j, i] = v / (4 * hh[i] * hh[j])
    return out