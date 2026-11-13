"""Poisson estimation and the counterfactual it implies.

The estimator is a discrete-time Poisson pseudo-likelihood. For crime type
``k``, cell ``g`` and day ``d`` the count is Poisson with mean

    mu_k(d, g) * exp(beta_e * Phi_k(d, g) - beta_a * Psi_k(d, g)),

a log-link Poisson regression on four blocks of features: a spatial
intercept for each cell, day of week, and the two space-time histories.
The kernel shapes (rates and spatial decays) are held fixed and the two
amplitudes are regression coefficients, so they can be read as the
log-multiplier carried by one unit of kernel-weighted history.

Why a regression rather than a full multivariate Hawkes likelihood: the
Hawkes likelihood needs the arrest process to be jointly modelled with the
crime process, which forces assumptions about how arrests are generated.
The regression keeps the arrest process as data, so the coefficient is a
reduced-form summary of everything an arrest does to nearby crime. The
price is that the estimate is not a causal effect of an arrest.

The counterfactual in :func:`counterfactual` re-predicts every cell-day with
the arrest history set to zero and the realized crime history held fixed,
and subtracts. That answers "how many crimes would have happened here
without the arrests that happened here". :func:`cascade_counterfactual`
does the harder version, where the crimes the arrests prevented also do
not trigger further crimes.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd
from scipy.special import gammaln
from scipy.stats import norm

from .model import EventData, TypeParams, histories, kernel_mass
from .simulate import simulate_process


@dataclass
class GlmFit:
    """A fitted Poisson regression, on the scale of the design matrix."""

    beta: np.ndarray
    se: np.ndarray
    names: list
    n_obs: int
    loglik: float
    deviance: float
    pearson_chi2: float
    df_resid: int
    n_iter: int
    converged: bool
    ridge_pen: float

    def coef(self, name: str) -> float:
        return float(self.beta[self.names.index(name)])

    def coef_se(self, name: str) -> float:
        return float(self.se[self.names.index(name)])

    def conf(self, name: str, level: float = 0.95):
        b, s = self.coef(name), self.coef_se(name)
        z = norm.ppf(0.5 + level / 2.0)
        return b - z * s, b + z * s


@dataclass
class TypeModel:
    """A fitted model for one crime type."""

    crime_type: str
    variant: str
    fit: GlmFit
    X: np.ndarray
    y: np.ndarray
    names: list
    phi: np.ndarray
    psi: np.ndarray
    scale: dict
    params: TypeParams

    def _raw(self, name: str, value: float) -> float:
        if name == "exc":
            return value / self.scale["exc"]
        if name == "arr":
            return value / self.scale["arr"]
        return value

    def coef(self, name: str) -> float:
        """A coefficient on the original (unstandardized) feature scale."""
        return self._raw(name, self.fit.coef(name))

    def coef_se(self, name: str) -> float:
        return self._raw(name, self.fit.coef_se(name))

    def conf(self, name: str, level: float = 0.95):
        b, s = self.coef(name), self.coef_se(name)
        z = norm.ppf(0.5 + level / 2.0)
        return b - z * s, b + z * s

    def _X(self, use_arrests: bool = True) -> np.ndarray:
        if use_arrests:
            return self.X
        X = self.X.copy()
        X[:, -1] = 0.0
        return X

    def predict(self, use_arrests: bool = True) -> np.ndarray:
        """Predicted counts as a (cells, days) array."""
        mu = np.exp(np.clip(self._X(use_arrests) @ self.fit.beta, -30.0, 30.0))
        return mu.reshape(self.phi.shape)

    def background(self) -> np.ndarray:
        """The fitted background rate, without either history, as (cells, days)."""
        keep = [i for i, n in enumerate(self.names) if n not in ("exc", "arr")]
        mu = np.exp(np.clip(self.X[:, keep] @ self.fit.beta[keep], -30.0, 30.0))
        return mu.reshape(self.phi.shape)

    def observed(self) -> np.ndarray:
        return self.y.reshape(self.phi.shape)


def _loglik(X, y, beta):
    eta = np.clip(X @ beta, -30.0, 30.0)
    mu = np.exp(eta)
    return float(np.sum(y * eta - mu - gammaln(y + 1.0)))


def poisson_irls(X, y, ridge_cols=None, ridge_pen: float = 0.0,
                 max_iter: int = 100, tol: float = 1e-8) -> GlmFit:
    """Fit a Poisson log-link regression by iteratively reweighted least squares.

    ``ridge_cols`` selects the columns that get a ridge penalty, which is
    how the per-cell intercepts are shrunk toward the global mean. The
    penalty makes this a penalized likelihood, so the standard errors read
    off the penalized information matrix are approximate.
    """
    X = np.asarray(X, dtype=float)
    y = np.asarray(y, dtype=float)
    p = X.shape[1]
    beta = np.zeros(p)
    ll = _loglik(X, y, beta)
    prev = ll
    converged = False
    it = 0
    for it in range(1, max_iter + 1):
        eta = np.clip(X @ beta, -30.0, 30.0)
        mu = np.exp(eta)
        w = np.maximum(mu, 1e-10)
        z = eta + (y - mu) / w
        XtWX = X.T @ (X * w[:, None])
        XtWz = X.T @ (w * z)
        if ridge_cols is not None and ridge_pen > 0:
            XtWX[ridge_cols, ridge_cols] += ridge_pen
        try:
            new = np.linalg.solve(XtWX, XtWz)
        except np.linalg.LinAlgError:
            new = np.linalg.lstsq(XtWX, XtWz, rcond=None)[0]
        step = 1.0
        cand, cand_ll = beta, ll
        for _ in range(30):
            cand = beta + step * (new - beta)
            cand_ll = _loglik(X, y, cand)
            if cand_ll >= ll - 1e-10:
                break
            step *= 0.5
        beta, ll = cand, cand_ll
        if abs(ll - prev) <= tol * (abs(prev) + 1.0):
            converged = True
            break
        prev = ll
    mu = np.exp(np.clip(X @ beta, -30.0, 30.0))
    XtWX = X.T @ (X * mu[:, None])
    if ridge_cols is not None and ridge_pen > 0:
        XtWX[ridge_cols, ridge_cols] += ridge_pen
    cov = np.linalg.pinv(XtWX)
    se = np.sqrt(np.clip(np.diag(cov), 0.0, None))
    with np.errstate(divide="ignore", invalid="ignore"):
        term = np.where(y > 0, y * np.log(np.where(y > 0, mu, 1.0) / np.where(y > 0, y, 1.0)), 0.0)
    dev = float(2.0 * np.sum(term - (y - mu)))
    pchi = float(np.sum((y - mu) ** 2 / np.maximum(mu, 1e-10)))
    return GlmFit(beta=beta, se=se, names=[], n_obs=int(y.size), loglik=ll, deviance=dev,
                  pearson_chi2=pchi, df_resid=int(y.size - p), n_iter=it, converged=converged,
                  ridge_pen=float(ridge_pen))


def build_type_design(ev: EventData, k: int, params: list, variant: str = "deferred"):
    """Build the design matrix for one crime type.

    Columns: a global intercept, one intercept per grid cell (ridge
    penalized), six day-of-week dummies, the self-excitation history and the
    arrest history. The two history columns are standardized for the fit and
    ``scale`` records the factors, so the coefficients can be reported on
    the original scale.
    """
    phi_all, psi_all = histories(ev, params, variant=variant)
    phi, psi = phi_all[k], psi_all[k]
    G, D = phi.shape
    y = ev.counts[k].ravel()
    dow = ev.days.dayofweek.to_numpy() if ev.days is not None else (np.arange(D) % 7)

    n_col = 1 + G + 6 + 2
    X = np.zeros((G * D, n_col))
    X[:, 0] = 1.0
    X[:, 1:1 + G] = np.repeat(np.arange(G, dtype=float)[:, None], D, axis=1)
    day_id = np.tile(np.arange(D), G)
    for j in range(1, 7):
        X[:, 1 + G - 1 + j] = (dow[day_id] == j).astype(float)

    s_exc = float(phi.std()) or 1.0
    s_arr = float(psi.std()) or 1.0
    X[:, -2] = phi.ravel() / s_exc
    X[:, -1] = psi.ravel() / s_arr
    names = (["intercept"] + [f"cell_{i}" for i in range(G)]
             + [f"dow_{j}" for j in range(1, 7)] + ["exc", "arr"])
    ridge_cols = np.arange(1, 1 + G)
    return X, y, names, ridge_cols, phi, psi, {"exc": s_exc, "arr": s_arr}


def fit_type(ev: EventData, k: int, params: list, variant: str = "deferred",
             ridge_pen: float = 1.0) -> TypeModel:
    """Fit one crime type with the given kernel shapes."""
    X, y, names, ridge_cols, phi, psi, scale = build_type_design(ev, k, params, variant)
    raw = poisson_irls(X, y, ridge_cols=ridge_cols, ridge_pen=ridge_pen)
    fit = GlmFit(beta=raw.beta, se=raw.se, names=names, n_obs=raw.n_obs, loglik=raw.loglik,
                 deviance=raw.deviance, pearson_chi2=raw.pearson_chi2, df_resid=raw.df_resid,
                 n_iter=raw.n_iter, converged=raw.converged, ridge_pen=raw.ridge_pen)
    return TypeModel(crime_type=ev.type_names[k], variant=variant, fit=fit, X=X, y=y,
                     names=names, phi=phi, psi=psi, scale=scale, params=params[k])


def fit_all(ev: EventData, params: list, variant: str = "deferred",
            ridge_pen: float = 1.0) -> list:
    """Fit every crime type in the data."""
    return [fit_type(ev, k, params, variant=variant, ridge_pen=ridge_pen)
            for k in range(ev.n_types)]


def summarize_fit(grid: np.ndarray, model: TypeModel) -> dict:
    """Interpretable summaries of a fit, in crime and arrest units."""
    p = model.params
    b_e = model.coef("exc")
    b_a = model.coef("arr")
    km_e = kernel_mass(grid, p.exc_gamma, p.exc_rate)
    km_a = kernel_mass(grid, p.arr_gamma, p.arr_rate)
    return {
        "crime_type": model.crime_type,
        "variant": model.variant,
        "beta_exc": b_e,
        "se_exc": model.coef_se("exc"),
        "beta_arr": b_a,
        "se_arr": model.coef_se("arr"),
        "branching_ratio": b_e * km_e,
        "crimes_per_arrest": b_a * km_a,
        "mult_one_crime": float(np.exp(b_e * np.exp(-p.exc_rate))),
        "mult_one_arrest": float(np.exp(-b_a * np.exp(-p.arr_rate))),
        "loglik": model.fit.loglik,
        "converged": model.fit.converged,
        "n_iter": model.fit.n_iter,
    }


def shape_search(ev: EventData, k: int, grid: np.ndarray, shapes: list,
                 variant: str = "deferred", ridge_pen: float = 1.0) -> pd.DataFrame:
    """Fit over a list of kernel shapes and rank them by log-likelihood.

    ``shapes`` is a list of ``(exc_rate, exc_gamma, arr_rate, arr_gamma)``
    tuples. The kernel shapes are not estimated by the regression, so they
    have to be chosen some other way; a likelihood search is the obvious
    one.
    """
    rows = []
    for (er, eg, ar, ag) in shapes:
        p = TypeParams(exc_amp=1.0, exc_rate=er, exc_gamma=eg, arr_amp=1.0,
                       arr_rate=ar, arr_gamma=ag)
        params = [p for _ in range(ev.n_types)]
        model = fit_type(ev, k, params, variant=variant, ridge_pen=ridge_pen)
        rows.append({"exc_rate": er, "exc_gamma": eg, "arr_rate": ar, "arr_gamma": ag,
                     "loglik": model.fit.loglik, "beta_exc": model.coef("exc"),
                     "beta_arr": model.coef("arr")})
    out = pd.DataFrame(rows).sort_values("loglik", ascending=False).reset_index(drop=True)
    return out


def counterfactual(model: TypeModel) -> dict:
    """Crimes prevented by the arrests, holding the crime history fixed.

    The realized crime history is held at its observed values and the arrest
    history is set to zero, so the difference is what the model says the
    arrests removed given everything else that happened. It is a
    descriptive attribution, not a causal estimate.
    """
    with_arrests = model.predict(use_arrests=True)
    without = model.predict(use_arrests=False)
    prevented = without - with_arrests
    return {
        "crime_type": model.crime_type,
        "variant": model.variant,
        "prevented_total": float(prevented.sum()),
        "prevented_per_day": prevented.sum(axis=0),
        "prevented_grid": prevented,
        "observed_total": float(model.y.sum()),
        "predicted_with_arrests": float(with_arrests.sum()),
    }


def cascade_counterfactual(model: TypeModel, ev: EventData, k: int,
                           n_rep: int = 40, seed: int = 20260101) -> dict:
    """Crimes prevented when the crimes the arrests prevented do not happen either.

    The fitted background rate is held fixed and the arrest schedule is
    held fixed, and the crime process is simulated twice: once with the
    arrests damping it and once without. The difference in average totals is
    the prevented crime count that also accounts for the cascade, since the
    crimes that do not happen do not trigger further crimes.
    """
    rng = np.random.default_rng(seed)
    p = model.params
    bg = model.background()
    sel = (ev.typ == k) & ev.arrested
    ok = sel & (ev.arrest_day >= 0) & (ev.arrest_day < ev.n_days)
    ac = ev.cell[ok]
    ad = ev.arrest_day[ok]
    b_e = model.coef("exc")
    b_a = model.coef("arr")
    totals_a, totals_n