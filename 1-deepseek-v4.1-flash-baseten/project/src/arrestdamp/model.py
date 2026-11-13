"""Arrests as a dampening term in a self-exciting point process model of crime.

A crime raises the hazard of further crime nearby, as in the self-exciting
models of Mohler et al. (2011).  An arrest is the one thing in the record that
says the raised hazard should stop: the offender who would have repeated the
offence is no longer on the street.  The conditional intensity for unit ``v`` at
time ``t`` is therefore

    lam_v(t) = mu * off_v
               + sum_{i: t_i < t} alpha * w(u_i, v) * exp(-beta * (t - t_i))
                                  * (1 - rho * 1[t >= a_i])

where ``a_i`` is the date the arrest for incident ``i`` was made (``inf`` when
the incident was never cleared), ``w(u, v)`` is the share of an incident in unit
``u``'s excitation that lands in unit ``v`` (an exponential kernel in distance,
normalised to sum to one over the study units), ``alpha / beta`` is the
branching ratio ``n`` -- the expected number of events one incident would
trigger if it were never cleared -- and ``rho`` is the share of that triggered
crime an arrest removes.

``rho = 1`` is full chain breaking: an arrest stops every later offence the
cleared incident would have triggered.  ``rho = 0`` is the plain self-exciting
model, which is what the literature has fitted, because arrest dates are rarely
in the data.  ``rho < 0`` is the retaliation case, where an arrest raises the
hazard instead of lowering it.

Because the temporal kernel is exponential, all excitation decays at the same
rate, so the state is one vector over units that decays between actions, jumps
at each event and falls at each arrest.  The likelihood is a single pass over the
merged crime/arrest timeline rather than a sum over all pairs of events.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd
from scipy import optimize

# Blocks of actions are cut so that beta * (block span) stays below this, which
# keeps the rescaling factor inside float64 however long the gaps between events.
_SPAN = 12.0


@dataclass
class Params:
    """Model parameters on their natural scale.

    ``mu`` is the background rate per day for the whole study area, split across
    units by ``CrimeData.offset``.  ``alpha`` is the jump in the hazard after an
    event, ``beta`` the rate at which that jump decays in 1/days, ``phi`` the
    distance (in the units of ``xy``) at which an event's spatial kernel falls to
    e^-1, and ``rho`` the share of the triggered crime that an arrest removes.
    """

    mu: float
    alpha: float
    beta: float
    rho: float
    phi: float

    @property
    def n(self) -> float:
        """Branching ratio: events triggered per event, if nothing were cleared."""
        return self.alpha / self.beta

    @property
    def mean_delay(self) -> float:
        """Mean days from an incident to the offences it triggers."""
        return 1.0 / self.beta

    def as_array(self) -> np.ndarray:
        return np.array([self.mu, self.alpha, self.beta, self.rho, self.phi], dtype=float)


def distances(xy: np.ndarray) -> np.ndarray:
    """Pairwise distances between unit centres."""
    x = np.asarray(xy, dtype=float)
    return np.hypot(x[:, 0][:, None] - x[:, 0][None, :], x[:, 1][:, None] - x[:, 1][None, :])


def spatial_weights(phi: float, xy: np.ndarray, d: np.ndarray | None = None) -> np.ndarray:
    """Row-normalised exponential kernel ``w[u, v]`` over the study units.

    Each row sums to one, so ``w[u, v]`` is the probability that an offence
    triggered by an incident in unit ``u`` lands in unit ``v``.  Normalising
    keeps the branching ratio equal to ``alpha / beta`` however the study area is
    carved up and however small ``phi`` is.
    """
    d = distances(xy) if d is None else d
    w = np.exp(-np.asarray(d, dtype=float) / phi)
    w /= w.sum(axis=1, keepdims=True)
    return w


@dataclass
class CrimeData:
    """Incidents with the date of the arrest that cleared each one.

    ``t`` and ``a`` are in days from the start of the series; ``a`` is ``inf``
    where the incident was never cleared by arrest.  ``unit`` indexes the rows of
    ``xy`` and ``offset``; ``T`` is the length of the observation window in days.
    """

    t: np.ndarray
    unit: np.ndarray
    a: np.ndarray
    xy: np.ndarray
    T: float
    offset: np.ndarray
    label: str = ""
    _cache: dict = field(default_factory=dict, repr=False, compare=False)

    def __post_init__(self) -> None:
        self.t = np.asarray(self.t, dtype=float)
        self.unit = np.asarray(self.unit, dtype=int)
        self.a = np.asarray(self.a, dtype=float)
        self.xy = np.asarray(self.xy, dtype=float)
        self.offset = np.asarray(self.offset, dtype=float)
        if np.any(self.a < self.t):
            raise ValueError("an arrest cannot precede the incident that produced it")

    # ------------------------------------------------------------------ basics
    @property
    def n_events(self) -> int:
        return len(self.t)

    @property
    def n_units(self) -> int:
        return len(self.offset)

    @property
    def cleared(self) -> np.ndarray:
        """Mask of incidents cleared by an arrest inside the window."""
        return np.isfinite(self.a) & (self.a <= self.T)

    @property
    def n_arrests(self) -> int:
        return int(self.cleared.sum())

    @property
    def clearance(self) -> float:
        return self.n_arrests / max(self.n_events, 1)

    def lags(self) -> np.ndarray:
        """Days from incident to arrest, for the incidents that were cleared."""
        return self.a[self.cleared] - self.t[self.cleared]

    def daily_counts(self, step: float = 7.0) -> pd.DataFrame:
        """Observed counts per period, with the arrests made in the same period."""
        edges = np.arange(0.0, self.T + step, step)
        which = np.digitize(self.t, edges) - 1
        n = np.bincount(which[which >= 0], minlength=len(edges) - 1)[: len(edges) - 1]
        cl = self.cleared
        aw = np.digitize(self.a[cl], edges) - 1
        m = np.bincount(aw[aw >= 0], minlength=len(edges) - 1)[: len(edges) - 1]
        return pd.DataFrame({"start": edges[:-1], "count": n, "arrests": m})

    # ------------------------------------------------------------------ copies
    def with_lags(self, lag: float | np.ndarray | None) -> "CrimeData":
        """Copy with every arrest moved to a fixed lag, or to the given lags."""
        out = self.a.copy()
        m = self.cleared
        if lag is None:
            return self._copy(out)
        if np.isscalar(lag):
            out[m] = self.t[m] + float(lag)
        else:
            out[m] = self.t[m] + np.asarray(lag, dtype=float)[: m.sum()]
        return self._copy(out)

    def with_shift(self, days: float) -> "CrimeData":
        """Copy with every arrest moved later (or earlier) by ``days``."""
        out = self.a.copy()
        m = self.cleared
        out[m] = out[m] + days
        out[out > self.T] = np.inf
        return self._copy(out)

    def permute_arrests(self, rng: np.random.Generator) -> "CrimeData":
        """Copy with the arrest lags dealt at random to the cleared incidents.

        Keeps the lag distribution and which incidents are cleared, but breaks the
        link between an incident and the arrest that ended its chain, so a model
        that is picking up the dampening should find ``rho`` near zero.
        """
        out = self.a.copy()
        m = self.cleared
        out[m] = self.t[m] + rng.permutation(out[m] - self.t[m])
        return self._copy(out)

    def _copy(self, a: np.ndarray) -> "CrimeData":
        return CrimeData(t=self.t.copy(), unit=self.unit.copy(), a=a, xy=self.xy, T=self.T,
                         offset=self.offset, label=self.label)

    def subset_window(self, start: float, stop: float) -> "CrimeData":
        """Incidents in ``[start, stop)``, with the window re-based to zero."""
        keep = (self.t >= start) & (self.t < stop)
        a = self.a[keep] - start
        a[~np.isfinite(self.a[keep])] = np.inf
        return CrimeData(t=self.t[keep] - start, unit=self.unit[keep], a=a, xy=self.xy,
                         T=float(stop - start), offset=self.offset, label=self.label)

    # --------------------------------------------------------------- timeline
    def prep(self) -> dict:
        """The merged action timeline, which does not depend on the parameters."""
        if self._cache:
            return self._cache
        n = len(self.t)
        cl = np.flatnonzero(self.cleared)
        act_t = np.concatenate([self.t, self.a[cl]])
        act_ev = np.concatenate([np.arange(n), cl])
        act_arr = np.concatenate([np.zeros(n, bool), np.ones(len(cl), bool)])
        # by time; on a tie the crime comes first, so an arrest never damps the
        # jump of a crime recorded at the same instant
        order = np.lexsort((act_arr.astype(np.int8), act_t))
        act_t, act_ev, act_arr = act_t[order], act_ev[order], act_arr[order]
        self._cache = {
            "d": distances(self.xy),
            "act_t": act_t,
            "act_unit": self.unit[act_ev],
            "act_arr": act_arr,
            "act_lag": np.where(act_arr, act_t - self.t[act_ev], 0.0),
            "n_act": len(act_t),
        }
        return self._cache

    @classmethod
    def from_frame(cls, df: pd.DataFrame, xy: np.ndarray, T: float, day: str = "day",
                   unit: str = "unit", arrest: str = "arrest_day", label: str = "") -> "CrimeData":
        """Build from a frame with a day, a unit index and an arrest day (NaN if none)."""
        a = df[arrest].to_numpy(dtype=float).copy()
        a[~np.isfinite(a)] = np.inf
        K = len(xy)
        counts = np.bincount(df[unit].to_numpy(dtype=int), minlength=K).astype(float)
        share = (counts + 1.0) / (counts.sum() + K)  # baseline exposure, floored, sums to one
        return cls(t=df[day].to_numpy(dtype=float), unit=df[unit].to_numpy(dtype=int), a=a, xy=xy,
                   T=float(T), offset=share, label=label)


# ---------------------------------------------------------------------------
# Likelihood


def _blocks(at: np.ndarray, beta: float) -> list[tuple[int, int]]:
    """Cut the action timeline so the rescaling factor stays inside float64."""
    n = len(at)
    out, c0, lim = [], 0, _SPAN / beta
    for k in range(1, n + 1):
        if k == n or at[k] - at[c0] > lim:
            out.append((c0, k))
            c0 = k
    return out


def _pass(p: Params, data: CrimeData) -> tuple[np.ndarray, float]:
    """Conditional intensity at each event, and the integrated intensity.

    One sweep over the merged crime/arrest timeline.  The state is a vector over
    units that decays at rate ``beta`` between actions, jumps by
    ``alpha * w[u, :]`` at an event in unit ``u``, and falls by ``rho`` times that
    event's remaining excitation at its arrest.  Within a block of actions the
    state just before action ``k`` is the decayed sum of the block's earlier
    jumps, so each block is one cumulative sum.
    """
    prep = data.prep()
    at, unit = prep["act_t"], prep["act_unit"]
    arr, lag = prep["act_arr"], prep["act_lag"]
    K = data.n_units
    W = spatial_weights(p.phi, data.xy, prep["d"])
    mu_vec = p.mu * data.offset
    alpha, beta, rho = p.alpha, p.beta, p.rho

    lam_act = np.zeros(len(at))
    state = np.zeros(K)
    for c0, c1 in _blocks(at, beta):
        span = at[c0:c1] - at[c0]
        m = c1 - c0
        J = alpha * W[unit[c0:c1]].T          # (K, m) jump at each action
        ai = np.flatnonzero(arr[c0:c1])
        if ai.size:
            J[:, ai] *= -(rho * np.exp(-beta * lag[c0:c1][ai]))
        J *= np.exp(beta * span)              # rescale to the block's first action
        np.cumsum(J, axis=1, out=J)
        prior = np.empty_like(J)              # everything strictly before each action
        prior[:, 0] = 0.0
        prior[:, 1:] = J[:, :-1]
        before = np.exp(-beta * span) * (state[:, None] + prior)
        ci = np.flatnonzero(~arr[c0:c1])
        if ci.size:
            lam_act[c0 + ci] = mu_vec[unit[c0 + ci]] + before[unit[c0 + ci], ci]
        state = np.exp(-beta * span[-1]) * (state + J[:, -1])

    lam = lam_act[~arr]
    if not np.all(np.isfinite(lam)) or np.any(lam <= 0):
        return lam, np.inf

    # Integrated intensity.  Row-normalised weights give every incident spatial
    # mass one, so only the temporal part is left: full strength from the
    # incident to its arrest, then a (1 - rho) share to the end of the window.
    m = data.cleared
    tail = np.empty(data.n_events)
    L = data.a[m] - data.t[m]
    tail[m] = (1.0 - rho * np.exp(-beta * L)
               - (1.0 - rho) * np.exp(-beta * (data.T - data.a[m])))
    tail[~m] = 1.0 - np.exp(-beta * (data.T - data.t[~m]))
    integral = p.mu * data.T * float(data.offset.sum()) + (alpha / beta) * float(tail.sum())
    return lam, integral


def loglik(p: Params, data: CrimeData) -> float:
    """Log-likelihood of the event times, with the arrest dates taken as observed."""
    if not (p.mu > 0 and p.alpha > 0 and p.beta > 0 and p.phi > 0 and p.rho < 1):
        return -np.inf
    lam, integral = _pass(p, data)
    if not np.isfinite(integral):
        return -np.inf
    return float(np.sum(np.log(lam)) - integral)


# ---------------------------------------------------------------------------
# Fitting

MODES = ("full", "naive")
_NAMES = ("mu", "alpha", "beta", "phi", "rho")
_RHO_MAX = 0.98


def _unpack(theta: np.ndarray, mode: str) -> Params:
    q = np.clip(theta, -30.0, 30.0)          # keeps exp() finite in a wild search step
    rho = 0.0 if mode == "naive" else float(_RHO_MAX * np.tanh(q[4]))
    return Params(mu=float(np.exp(q[0])), alpha=float(np.exp(q[1])),
                  beta=float(np.exp(q[2])), phi=float(np.exp(q[3])), rho=rho)


def _pack(p: Params) -> np.ndarray:
    rho = float(np.clip(p.rho, -_RHO_MAX, _RHO_MAX))
    return np.array([np.log(p.mu), np.log(p.alpha), np.log(p.beta), np.log(p.phi),
                     np.arctanh(rho / _RHO_MAX)])


def _neg_loglik(theta: np.ndarray, data: CrimeData, mode: str) -> float:
    ll = loglik(_unpack(theta, mode), data)
    return -ll if np.isfinite(ll) else 1e10


def _starts(data: CrimeData, mode: str) -> list[np.ndarray]:
    """Starting values; the surface is not always unimodal in ``phi``."""
    rate = data.n_events / data.T
    span = float(np.ptp(data.xy[:, 0])) or 1.0
    out = []
    for share, n0, delay, phi0 in ((0.60, 0.50, 10.0, span / 12.0),
                                   (0.85, 0.35, 35.0, span / 35.0)):
        beta0 = 1.0 / delay
        p = Params(mu=share * rate, alpha=n0 / beta0, beta=beta0, rho=0.3, phi=phi0)
        out.append(_pack(p)[: 4 if mode == "naive" else 5])
    return out


@dataclass
class Fit:
    """A fitted model, with standard errors and the quantities the paper reports."""

    p: Params
    loglik: float
    mode: str
    se: dict
    data: CrimeData
    n_params: int
    cov: np.ndarray | None = None
    seconds: float = 0.0
    n_evals: int = 0

    # ------------------------------------------------------------------ model
    @property
    def n(self) -> float:
        """Branching ratio with no arrest acting."""
        return self.p.n

    @property
    def aic(self) -> float:
        return 2 * self.n_params - 2 * self.loglik

    def retention(self) -> float:
        """Mean share of an incident's excitation still live when its arrest comes.

        ``exp(-beta L)`` with ``L`` the days from the incident to its arrest, and
        zero for an incident never cleared (no arrest ever damps it).  So
        ``rho * retention`` is the share of the theoretical offspring that the
        arrests remove, on average over the incidents in the data.
        """
        if self.data.n_events == 0:
            return 0.0
        return float(np.exp(-self.p.beta * self.data.lags()).sum()) / self.data.n_events

    def dampening_share(self) -> float:
        """Share of the theoretical offspring removed by arrests, ``rho * retention``."""
        return self.p.rho * self.retention()

    def r_eff(self) -> float:
        """Reproduction number with arrests in place, ``n * (1 - rho * retention)``."""
        return self.n * (1.0 - self.dampening_share())

    def prevented_per_arrest(self, lag: float | np.ndarray) -> np.ndarray:
        """Repeat crimes one arrest prevents, when made ``lag`` days after the incident.

        The arrest removes the ``rho`` share of the offences the incident would
        still have triggered, ``rho * n * exp(-beta * lag)`` of them, and each of
        those would have headed a chain of expected size ``1 / (1 - n)``, so

            p(lag) = rho * n * exp(-beta * lag) / (1 - n).

        ``nan`` when the process is not subcritical (``n >= 1``), where the chain
        has no finite expected size.  Negative when ``rho < 0``, the retaliation
        case, where an arrest adds repeat crime instead of preventing it.
        """
        lag = np.asarray(lag, dtype=float)
        if self.n >= 1:
            return np.full(lag.shape, np.nan)
        return self.p.rho * self.n * np.exp(-self.p.beta * lag) / (1.0 - self.n)

    def prevented_attributable(self) -> float:
        """Sum of :meth:`prevented_per_arrest` over the arrests in the data.

        An attribution, not a counterfactual: where two cleared incidents sit in
        the same chain, the crimes they would jointly have prevented are counted
        twice, so this overstates the process-level total below.
        """
        lags = self.data.lags()
        if len(lags) == 0:
            return np.nan
        return float(np.nansum(self.prevented_per_arrest(lags)))

    def prevented_total(self) -> float:
        """Repeat crimes the arrests removed from the whole window.

        Without arrests the process holds ``mu T / (1 - n)`` events; with them,
        ``mu T / (1 - R)``.  The difference is the number of events that never
        happened, so a positive value is crime prevented and a negative value is
        crime added (the retaliation case).  It uses the mean retention, so it
        treats cleared and uncleared incidents as producing offspring alike.
        """
        n, R = self.n, self.r_eff()
        if n >= 1 or R >= 1:
            return np.nan
        return float(self.p.mu * self.data.T * (1.0 / (1.0 - n) - 1.0 / (1.0 - R)))

    def summary(self) -> dict:
        lags = self.data.lags()
        out = {
            "mode": self.mode, "n_events": self.data.n_events, "n_arrests": self.data.n_arrests,
            "clearance": self.data.clearance, "mu": self.p.mu, "alpha": self.p.alpha,
            "beta": self.p.beta, "mean_delay": self.p.mean_delay, "phi": self.p.phi,
            "rho": self.p.rho, "n": self.n, "retention": self.retention(),
            "dampening": self.dampening_share(), "R_eff": self.r_eff(),
            "prevented_per_arrest": float(np.nanmean(self.prevented_per_arrest(lags)))
            if len(lags) else np.nan,
            "prevented_attributable": self.prevented_attributable(),
            "prevented_total": self.prevented_total(),
            "median_lag": float(np.median(lags)) if len(lags) else np.nan,
            "loglik": self.loglik, "aic": self.aic, "n_params": self.n_params,
            "seconds": self.seconds, "n_evals": self.n_evals,
        }
        out.update({f"se_{k}": v for k, v in self.se.items()})
        return out


def fit(data: CrimeData, mode: str = "full", starts: list[np.ndarray] | None = None,
        maxiter: int = 500, nm_iter: int = 200) -> Fit:
    """Maximum likelihood fit.

    ``mode="full"`` estimates ``rho`` with the other four parameters;
    ``mode="naive"`` holds ``rho`` at zero, which is the plain self-exciting
    model that ignores the arrests and so treats the dampened record as if the
    excitation were simply weaker.

    The surface is flat in places (``n`` and ``phi`` trade off against the
    background rate), so a short Nelder-Mead run from each start picks the basin
    and L-BFGS-B polishes the best two.
    """
    import time

    if mode not in MODES:
        raise ValueError(f"mode must be one of {MODES}")
    k = 4 if mode == "naive" else 5
    t0 = time.perf_counter()
    counter = [0]

    def f(theta):
        counter[0] += 1
        return _neg_loglik(theta, data, mode)

    scored = []
    for theta in (starts if starts is not None else _starts(data, mode)):
        theta = np.asarray(theta, dtype=float)[:k]
        if len(theta) < k:
            theta = np.append(theta, 0.0)
        o = optimize.minimize(f, theta, method="Nelder-Mead",
                              options={"maxiter": nm_iter, "xatol": 1e-2, "fatol": 1e-2})
        scored.append((float(o.fun), o.x))
    scored.sort(key=lambda t: t[0])

    best = None
    for _, x in scored[:2]:
        o = optimize.minimize(f, x, method="L-BFGS-B",
                              options={"maxiter": maxiter, "ftol": 1e-11, "gtol": 1e-6})
        if best is None or o.fun < best.fun:
            best = o
    theta = best.x

    cov_theta = _numerical_cov(theta, data, mode, counter)
    se, cov_nat = _delta(theta, cov_theta, mode)
    return Fit(p=_unpack(theta, mode), loglik=-float(best.fun), mode=mode, se=se, data=data,
               n_params=k, cov=cov_nat, seconds=time.perf_counter() - t0, n_evals=counter[0])


def _numerical_cov(theta: np.ndarray, data: CrimeData, mode: str, counter=None,
                   h: float = 1e-3) -> np.ndarray:
    """Inverse Hessian of the negative log-likelihood, by central differences."""
    k = len(theta)
    H = np.zeros((k, k))
    f0 = _neg_loglik(theta, data, mode)

    def f(x):
        if counter is not None:
            counter[0] += 1
        return _neg_loglik(x, data, mode)

    for i in range(k):
        for j in range(i, k):
            ei, ej = np.zeros(k), np.zeros(k)
            ei[i], ej[j] = h, h
            if i == j:
                H[i, j] = (f(theta + ei) - 2 * f0 + f(theta - ei)) / h**2
            else:
                H[i, j] = (f(theta + ei + ej) - f(theta + ei - ej) - f(theta - ei + ej)
                           + f(theta - ei - ej)) / (4 * h**2)
            H[j, i] = H[i, j]
    try:
        cov = np.linalg.inv(H)
    except np.linalg.LinAlgError:  # pragma: no cover - only for badly behaved fits
        return np.full((k, k), np.nan)
    if not np.all(np.isfinite(cov)) or np.any(np.diag(cov) < 0):
        return np.full((k, k), np.nan)  # flat or non-convex direction: no usable curvature
    return cov


def _grad(theta: np.ndarray, mode: str) -> np.ndarray:
    """Derivative of the natural-scale parameters with respect to ``theta``."""
    q = np.clip(theta, -30.0, 30.0)
    g = np.array([np.exp(q[0]), np.exp(q[1]), np.exp(q[2]), np.exp(q[3]), 0.0])
    if mode != "naive":
        g[4] = _RHO_MAX * (1.0 - np.tanh(q[4]) ** 2)
    return g


def _delta(theta: np.ndarray, cov_theta: np.ndarray, mode: str) -> tuple[dict, np.ndarray | None]:
    """Standard errors by the delta method, and the covariance on the natural scale."""
    k = len(theta)
    names = _NAMES[:k]
    if not np.all(np.isfinite(cov_theta)):
        se = {nm: np.nan for nm in names}
        se["n"] = se["R_eff"] = np.nan
        return se, None
    p = _unpack(theta, mode)
    g = _grad(theta, mode)
    se = {nm: float(np.sqrt(max(cov_theta[i, i] * g[i] ** 2, 0.0))) for i, nm in enumerate(names)}
    d = np.zeros(k)
    d[1], d[2] = 1.0 / p.beta, -p.alpha / p.beta**2
    se["n"] = float(np.sqrt(max(d @ cov_theta @ d, 0.0)))
    dR = np.zeros(k)
    dR[1], dR[2] = (1.0 - p.rho) / p.beta, -p.alpha * (1.0 - p.rho) / p.beta**2
    if k > 4:
        dR[4] = -p.alpha
    se["R_eff"] = float(np.sqrt(max(dR @ cov_theta @ dR, 0.0)))
    return se, np.diag(g) @ cov_theta @ np.diag(g)


def wald_draws(fit_: Fit, n_draws: int = 4000, seed: int = 0) -> pd.DataFrame:
    """Parameter draws from the fitted asymptotic normal, for interval estimates.

    Refitting on resampled data is the more honest interval, but the derived
    quantities here (``R_eff``, the prevented counts) are functions of all five
    parameters, so the delta method on each is laborious; draws are the same
    first-order approximation and are easier to read.
    """
    if fit_.cov is None or not np.all(np.isfinite(fit_.cov)):
        return pd.DataFrame()
    rng = np.random.default_rng(seed)
    vals = rng.multivariate_normal(fit_.p.as_array(), fit_.cov, size=n_draws)
    lags = fit_.data.lags()
    rows = []
    for mu, alpha, beta, rho, phi in vals:
        if not (mu > 0 and alpha > 0 and beta > 0 and phi > 0 and -1 < rho < 1):
            continue
        p = Params(mu=mu, alpha=alpha, beta=beta, rho=rho, phi=phi)
        f = Fit(p=p, loglik=np.nan, mode=fit_.mode, se={}, data=fit_.data, n_params=fit_.n_params)
        rows.append({
            "n": p.n, "rho": rho, "beta": beta, "mean_delay": 1 / beta, "phi": phi,
            "R_eff": f.r_eff(), "dampening": f.dampening_share(), "retention": f.retention(),
            "prevented_per_arrest": float(np.nanmean(f.prevented_per_arrest(lags)))
            if len(lags) else np.nan,
            "prevented_total": f.prevented_total(),
        })
    return pd.DataFrame(rows)


def lr_test(full: Fit, naive: Fit) -> dict:
    """Likelihood ratio test of ``rho = 0``.

    ``rho = 0`` is an interior point of the parameter space (the model allows
    retaliation, ``rho < 0``), so the statistic is chi-squared with one degree of
    freedom.  These fits are weakly identified in short samples, so treat a
    marginal p-value with care.
    """
    from scipy import stats

    stat = 2.0 * (full.loglik - naive.loglik)
    return {"lr": float(stat), "df": 1, "p": float(stats.chi2.sf(max(stat, 0.0), 1))}


# ---------------------------------------------------------------------------
# Intensity path, for the figures


def intensity_path(p: Params, data: CrimeData, start: float = 0.0, stop: float | None = None,
                   step: float = 0.25) -> pd.DataFrame:
    """The fitted conditional intensity over the whole study area, split up.

    One row per grid point: the background rate, the excitation from incidents
    whose arrest has not yet happened (``open``), the excitation still live after
    their arrest (``closed``), the total, and ``without_arrests``, what the
    intensity would have been had no arrest ever come.
    """
    stop = data.T if stop is None else stop
    grid = np.arange(start, stop + step, step)
    D = grid[None, :] - data.t[:, None]
    E = np.exp(-p.beta * np.maximum(D, 0.0))
    E[D <= 0] = 0.0
    E *= p.alpha
    after = data.cleared[:, None] & (grid[None, :] >= data.a[:, None])
    closed_raw = np.where(after, E, 0.0).sum(axis=0)
    open_ = E.sum(axis=0) - closed_raw
    out = pd.DataFrame({
        "t": grid,
        "background": p.mu,
        "open": open_,
        "closed": (1.0 - p.rho) * closed_raw,
        "without_arrests": p.mu + open_ + closed_raw,
    })
    out["excitation"] = out["open"] + out["closed"]
    out["total"] = out["background"] + out["excitation"]
    return out
