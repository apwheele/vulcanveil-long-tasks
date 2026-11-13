"""Self-exciting point process models of crime, with an arrest-dampening term.

Events are indexed by ``i``, occurring on day ``t_i`` in grid cell
``(r_i, c_i)``, and each carries an arrest time ``u_i``: the day the case was
cleared, or infinity if it never was. The conditional intensity of a crime in a
cell at day ``t`` is

    lam(t, r, c) = mu
                   + k * beta * sum_{i : t_i < t and u_i > t}
                         exp(-beta * (t - t_i)) * W(r - r_i, c - c_i)

where ``W`` is a discrete Gaussian on the grid of cell offsets,

    W(a, b) = exp(-(a^2 + b^2) / (2 sigma^2)) / Z,   Z = sum over offsets,

so ``W`` sums to one and ``sigma`` is the spread of one crime's influence in
cell widths. ``k`` is the branching ratio: the expected number of crimes an
event triggers if nothing interrupts it.

The ``u_i > t`` condition is the dampening. An event stops triggering crimes
once it is cleared, so its arrest subtracts everything it would have triggered
afterwards, and the same expression reads as a self-exciting term plus an equal
and opposite self-correcting one:

    k * beta * sum_i [ exp(-beta (t - t_i)) - 1{u_i < t} exp(-beta (t - u_i)) ]
                 * W(r - r_i, c - c_i).

That is a self-correcting point process in the sense of Isham and Westcott
(1979), except that the correction date is observed rather than latent. It costs
no parameters, because the arrest dates are data: the term is identified by
construction rather than estimated, and the model that ignores arrests is nested
inside it, so a likelihood ratio tests whether arrests break chains.

Why the dampening is not a separate fitted intensity term
--------------------------------------------------------

A natural alternative is to add a second, negative kernel at each arrest,

    lam(t) = mu + k beta sum_{i: t_i < t} g(t - t_i) - delta sum_{j: u_j < t} h(t - u_j),

with the strength ``delta`` estimated. Two problems make it a worse tool here.
The intensity must stay positive, which turns a linear subtraction into a
constrained fit at the edge of the parameter space, and the constraint bites
exactly where the question is interesting (large ``delta``). And ``delta`` is
not identified separately from ``k``: withdrawing an event's future offspring
and adding a negative term at the same date are two descriptions of one
mechanism, and the data can fit either. The truncation above puts the mechanism
where it belongs, in the life of the triggering event, and leaves no free
parameter to trade off against the branching ratio.

Compensator
-----------

``W`` sums to one over the grid, so the exciting term integrates in closed form
over the window ``[0, T]``. A cleared event's expected offspring are
``k * (1 - exp(-beta * h_i))`` with ``h_i = min(u_i, T) - t_i`` the time it keeps
triggering inside the window. The log-likelihood is therefore exact, with no
numerical integration:

    sum_i log lam(t_i, r_i, c_i) - mu * |R| * T - k * sum_i (1 - exp(-beta * h_i)).

Models fitted here:

- ``null``: a homogeneous Poisson process, one rate for the region.
- ``plain``: self-exciting, arrests ignored (every ``u_i`` set to infinity).
- ``trunc``: self-exciting with chain breaking, the term above.

Distances wrap at the edges of the region (a torus). That is the right choice
for a region cut out of a larger city: the influence one crime has that leaves
the east edge comes back in the west, as it would if the surrounding city were
in the data.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field, replace

import numpy as np
from scipy.optimize import minimize

BLOCK = 128  # events per row block of the pairwise kernel
FLOOR = 1e-12


@dataclass(frozen=True)
class Params:
    """Model parameters on their natural scale."""

    mu: float = 4e-4  # background crimes per cell per day
    k: float = 0.45  # branching ratio
    beta: float = 1 / 12  # excitation decay, per day
    sigma: float = 1.2  # excitation spread, in cell widths

    def as_dict(self) -> dict:
        return dict(mu=self.mu, k=self.k, beta=self.beta, sigma=self.sigma)


MODEL_PARAMS = {
    "null": ("mu",),
    "plain": ("mu", "k", "beta", "sigma"),
    "trunc": ("mu", "k", "beta", "sigma"),
}

MODEL_LABEL = {
    "null": "Homogeneous Poisson",
    "plain": "Self-exciting, arrests ignored",
    "trunc": "Self-exciting + chain breaking",
}

MODEL_NOTE = {
    "null": "one rate for the whole region",
    "plain": "a crime keeps triggering crimes forever",
    "trunc": "a crime stops triggering crimes once it is cleared",
}

# Box bounds on the natural scale. beta and sigma are bounded well away from the
# spike that a Hawkes likelihood on discrete event times would otherwise prefer.
BOUNDS = {
    "mu": (1e-7, 0.5),
    "k": (1e-4, 0.98),
    "beta": (1 / 3650, 2.0),
    "sigma": (0.3, 12.0),
}


@dataclass
class Design:
    """Observed events, their arrest times, and the grid they occurred on."""

    t: np.ndarray  # (N,) event times, days from the start of the window
    row: np.ndarray  # (N,) integer row of the cell, 0 .. nr-1
    col: np.ndarray  # (N,) integer column of the cell, 0 .. nc-1
    arrest_t: np.ndarray  # (N,) arrest time, inf if never cleared
    nr: int
    nc: int
    T: float  # end of the observation window, in days
    _sorted: bool = field(default=False, repr=False, compare=False)

    def __post_init__(self):
        t = np.asarray(self.t, dtype=float)
        row = np.asarray(self.row, dtype=np.int64)
        col = np.asarray(self.col, dtype=np.int64)
        arr = np.asarray(self.arrest_t, dtype=float)
        if not self._sorted:
            order = np.argsort(t, kind="stable")
            t, row, col, arr = t[order], row[order], col[order], arr[order]
        self.t, self.row, self.col, self.arrest_t = t, row, col, arr
        self.nr, self.nc = int(self.nr), int(self.nc)
        self.T = float(self.T)
        self._sorted = True

    @property
    def n(self) -> int:
        return len(self.t)

    @property
    def n_cells(self) -> int:
        return self.nr * self.nc

    @property
    def arrested(self) -> np.ndarray:
        return np.isfinite(self.arrest_t)

    @property
    def lags(self) -> np.ndarray:
        """Crime-to-arrest lag, in days, for the cleared events."""
        a = self.arrested
        return self.arrest_t[a] - self.t[a]

    def subset(self, mask) -> "Design":
        return Design(t=self.t[mask], row=self.row[mask], col=self.col[mask],
                      arrest_t=self.arrest_t[mask], nr=self.nr, nc=self.nc, T=self.T)

    @classmethod
    def from_events(cls, ev, nr: int, nc: int, T: float) -> "Design":
        """Build from a table with ``t``, ``row``, ``col`` and (optionally) ``arrest_t``."""
        arr = (ev["arrest_t"].to_numpy(dtype=float) if "arrest_t" in ev
               else np.full(len(ev), np.inf))
        return cls(t=ev["t"].to_numpy(dtype=float), row=ev["row"].to_numpy(dtype=np.int64),
                   col=ev["col"].to_numpy(dtype=np.int64), arrest_t=arr,
                   nr=nr, nc=nc, T=float(T))

    def block(self, s0: int, s1: int) -> dict:
        """Gaps, wrapped offsets, and liveness for events ``s0:s1`` against all events."""
        ti = self.t[s0:s1][:, None]
        dt = ti - self.t[None, :]  # t_i - t_j
        dr = np.mod(self.row[s0:s1][:, None] - self.row[None, :], self.nr)
        dc = np.mod(self.col[s0:s1][:, None] - self.col[None, :], self.nc)
        live = self.arrest_t[None, :] > ti  # event j still triggering at t_i
        return {"dt": dt, "dr": dr, "dc": dc, "live": live}


# ---------------------------------------------------------------------------
# The discrete Gaussian kernel, with its derivative in sigma


@dataclass
class Kernel:
    """``W`` on the grid of offsets, and ``dW/dsigma``."""

    W: np.ndarray
    dW: np.ndarray

    @classmethod
    def build(cls, nr: int, nc: int, sigma: float) -> "Kernel":
        rows = np.arange(nr)
        cols = np.arange(nc)
        a = np.minimum(rows, nr - rows)[:, None].astype(float)
        b = np.minimum(cols, nc - cols)[None, :].astype(float)
        d2 = a * a + b * b
        e = np.exp(-0.5 * d2 / sigma**2)
        z = e.sum()
        de = e * d2 / sigma**3
        dz = de.sum()
        return cls(W=e / z, dW=(de * z - e * dz) / z**2)  # quotient rule


# ---------------------------------------------------------------------------
# Log-likelihood and its gradient


def _terms(kern: Kernel, b: dict, p: Params, model: str) -> dict:
    """Kernel sums at one block of events, with the derivatives needed below."""
    keep = b["dt"] > 0.0
    if model == "trunc":
        keep = keep & b["live"]
    decay = np.exp(-p.beta * np.where(keep, b["dt"], 0.0))
    W = kern.W[b["dr"], b["dc"]]
    w = np.where(keep, decay * W, 0.0)
    return {
        "E": w.sum(axis=1),
        "E_dt": np.where(keep, b["dt"] * decay * W, 0.0).sum(axis=1),
        "E_ds": np.where(keep, decay * kern.dW[b["dr"], b["dc"]], 0.0).sum(axis=1),
    }


def _intensity(t: dict, p: Params, model: str):
    """Intensity at the block's events, and d(lambda)/d(theta) for every parameter."""
    lam = p.mu + p.k * p.beta * t["E"]
    return lam, {
        "mu": np.ones_like(lam),
        "k": p.beta * t["E"],
        "beta": p.k * (t["E"] - p.beta * t["E_dt"]),
        "sigma": p.k * p.beta * t["E_ds"],
    }


def _horizon(d: Design, model: str) -> np.ndarray:
    """Time each event keeps triggering crimes inside the window."""
    if model == "trunc":
        return np.clip(np.minimum(d.arrest_t, d.T) - d.t, 0.0, None)
    return d.T - d.t


def _compensator(d: Design, p: Params, model: str = "trunc", grad: bool = False):
    """Expected number of events under the model over the window.

    ``mu |R| T`` for the background plus ``k (1 - exp(-beta h_i))`` per event for
    its offspring, where ``h_i`` is the time it keeps triggering.
    """
    if model == "null":
        value = float(p.mu * d.n_cells * d.T)
        return (value, {"mu": d.n_cells * d.T}) if grad else value

    h = _horizon(d, model)
    e_h = np.exp(-p.beta * h)
    sum_h = float(np.sum(1.0 - e_h))
    value = p.mu * d.n_cells * d.T + p.k * sum_h
    out = dict(mu=d.n_cells * d.T, k=sum_h, beta=p.k * float(np.sum(h * e_h)), sigma=0.0)
    return (value, out) if grad else value


def loglik(d: Design, p: Params, model: str = "trunc") -> float:
    """Log-likelihood of the observed events."""
    if model == "null":
        return float(d.n * np.log(p.mu) - p.mu * d.n_cells * d.T)
    kern = Kernel.build(d.nr, d.nc, p.sigma)
    total = 0.0
    for s0 in range(0, d.n, BLOCK):
        s1 = min(s0 + BLOCK, d.n)
        t = _terms(kern, d.block(s0, s1), p, model)
        lam, _ = _intensity(t, p, model)
        if not np.all(np.isfinite(lam)) or np.any(lam <= FLOOR):
            return -np.inf
        total += float(np.sum(np.log(lam)))
    return total - _compensator(d, p, model)


def loglik_grad(d: Design, p: Params, model: str = "trunc"):
    """Log-likelihood and its gradient with respect to the natural parameters."""
    names = MODEL_PARAMS[model]
    if model == "null":
        return (float(d.n * np.log(p.mu) - p.mu * d.n_cells * d.T),
                np.array([d.n / p.mu - d.n_cells * d.T]))

    kern = Kernel.build(d.nr, d.nc, p.sigma)
    ll = 0.0
    grad = dict.fromkeys(names, 0.0)
    for s0 in range(0, d.n, BLOCK):
        s1 = min(s0 + BLOCK, d.n)
        t = _terms(kern, d.block(s0, s1), p, model)
        lam, deriv = _intensity(t, p, model)
        if not np.all(np.isfinite(lam)) or np.any(lam <= FLOOR):
            return -np.inf, np.full(len(names), np.nan)
        ll += float(np.sum(np.log(lam)))
        for name in names:
            grad[name] += float(np.sum(deriv[name] / lam))

    comp, dcomp = _compensator(d, p, model, grad=True)
    for name in names:
        grad[name] -= dcomp[name]
    return ll - comp, np.array([grad[nm] for nm in names])


@dataclass
class Fit:
    """One fitted model."""

    model: str
    params: Params
    loglik: float
    n_params: int
    converged: bool
    n_events: int
    seconds: float = 0.0

    @property
    def aic(self) -> float:
        return -2.0 * self.loglik + 2.0 * self.n_params

    @property
    def bic(self) -> float:
        return -2.0 * self.loglik + self.n_params * np.log(max(self.n_events, 2))

    def line(self) -> str:
        p = self.params
        if self.model == "null":
            return (f"{MODEL_LABEL[self.model]}: mu={p.mu:.5f} ll={self.loglik:,.1f} "
                    f"AIC={self.aic:,.1f} ({self.seconds:.1f}s)")
        return (f"{MODEL_LABEL[self.model]}: k={p.k:.3f} beta=1/{1 / p.beta:.1f}d "
                f"sigma={p.sigma:.2f} ll={self.loglik:,.1f} AIC={self.aic:,.1f} "
                f"({self.seconds:.1f}s)")


def _with(base: Params, names, x) -> Params:
    """A copy of ``base`` with the named parameters taken from the vector ``x``."""
    vals = base.as_dict()
    for name, v in zip(names, x):
        vals[name] = float(v)
    return Params(**vals)


def _clipped(p: Params) -> Params:
    vals = {}
    for name, v in p.as_dict().items():
        lo, hi = BOUNDS[name]
        vals[name] = float(min(max(v, lo * 1.0000001), hi * 0.9999999))
    return Params(**vals)


def fit(d: Design, model: str = "trunc", start: Params | None = None, maxiter: int = 400,
        n_starts: int = 3) -> Fit:
    """Maximum likelihood fit with box bounds, from a few starting values.

    The optimizer works on the parameters themselves, so the analytic gradient
    is used exactly as derived.
    """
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
    best: Fit | None = None
    t0 = time.perf_counter()
    for s in starts:
        x0 = np.array([getattr(s, nm) for nm in names], dtype=float)

        def fun(x, _names=names, _model=model):
            ll, g = loglik_grad(d, _with(Params(), _names, x), _model)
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
    """Likelihood ratio test of the nested model ``nested`` against ``full``."""
    from scipy.stats import chi2

    stat = 2.0 * (full.loglik - nested.loglik)
    dof = max(full.n_params - nested.n_params, 1)
    return {"chi2": float(stat), "df": int(dof), "p_value": float(chi2.sf(stat, dof))}


# ---------------------------------------------------------------------------
# What an arrest prevents


def descendants(h, k: float, beta: float):
    """Expected descendants of an event born within ``h`` days of it.

    In a subcritical branching process whose offspring arrive after
    exponential(``beta``) waits, ``m(h)``, the expected number of descendants
    born inside ``h`` days counting every generation, solves the renewal equation

        m(h) = k F(h) + k * int_0^h m(h - s) dF(s),

    with ``F`` the exponential waiting law. In Laplace transforms, writing
    ``f(s) = beta exp(-beta s)`` for its density,

        m^ = k f^ / (s (1 - k f^))
           = k beta / (s (s + beta (1 - k))),

    which inverts to

        m(h) = k / (1 - k) * (1 - exp(-beta (1 - k) h)).

    A lineage grows at ``beta (1 - k)``, slower than the near-repeat rate
    ``beta``, because each generation is smaller than the one before it.
    """
    h = np.asarray(h, dtype=float)
    if k >= 1.0:
        return np.full(h.shape, np.inf)
    return k / (1.0 - k) * (1.0 - np.exp(-beta * (1.0 - k) * h))


def prevented_per_arrest(k: float, beta: float, lag, horizon=None):
    """Expected crimes one arrest prevents by breaking the chain.

    The arrest stops the cleared event itself; its children already born keep
    breeding. So the count is not ``m(inf) - m(lag)``. Count the subtrees
    instead: an event never cleared leaves ``k / (1 - k)`` descendants in total,
    and one cleared ``l`` days after the offence produces children only up to
    ``l``, an expected ``k (1 - exp(-beta l))`` of them, each heading a subtree
    of expected size ``1 / (1 - k)``. The difference is

        k / (1 - k) - k (1 - exp(-beta l)) / (1 - k)
          = k / (1 - k) * exp(-beta l),

    which starts at the whole ``k / (1 - k)`` for an arrest the same day and
    decays at the near-repeat rate ``beta``, not at ``beta (1 - k)``: the arrest
    removes the branches that had not yet started, and those are born at the
    parent's rate.

    ``horizon`` (days from the crime to the end of the window) keeps only the
    descendants that would have fallen inside the window, which is what a
    counterfactual in the same window counts. A child arriving at ``s`` heads a
    subtree of expected size ``1 + m(H - s)`` inside the window, so

        int_l^H k beta exp(-beta s) (1 + m(H - s)) ds
          = k (1 + c) (exp(-beta l) - exp(-beta H))
            - c exp(-gamma H) (exp(-beta k l) - exp(-beta k H)),

    with ``c = k / (1 - k)`` and ``gamma = beta (1 - k)``, which tends to
    ``c exp(-beta l)`` as ``H`` grows. Without ``horizon`` the count is the
    crimes prevented over all future time.
    """
    lag = np.asarray(lag, dtype=float)
    if k >= 1.0:
        return np.full(lag.shape, np.inf)
    c = k / (1.0 - k)
    gamma = beta * (1.0 - k)
    if horizon is None:
        return np.clip(c * np.exp(-beta * lag), 0.0, None)
    H = np.asarray(horizon, dtype=float)
    # Only the branches that had not started are lost. Integrating the expected
    # size of a subtree born at s, k beta exp(-beta s) (1 + m(H - s)), over the
    # children arriving after the arrest, gives this in closed form.
    out = (k * (1.0 + c) * (np.exp(-beta * lag) - np.exp(-beta * H))
           - c * np.exp(-gamma * H)
           * (np.exp(-beta * k * lag) - np.exp(-beta * k * H)))
    return np.clip(out, 0.0, None)


def prevented_chain(d: Design, p: Params):
    """Expected crimes the observed arrests prevented, inside the window."""
    a = d.arrested
    if not a.any():
        return 0.0, np.zeros(0)
    per = prevented_per_arrest(p.k, p.beta, d.arrest_t[a] - d.t[a], horizon=d.T - d.t[a])
    return float(per.sum()), per


def prevented_chain_open(d: Design, p: Params):
    """The same count with no window horizon: every future crime prevented."""
    a = d.arrested
    if not a.any():
        return 0.0, np.zeros(0)
    per = prevented_per_arrest(p.k, p.beta, d.arrest_t[a] - d.t[a])
    return float(per.sum()), per


def prevented_total(d: Design, p: Params) -> dict:
    """Model-based crimes prevented over the window, and per arrest."""
    chain, per = prevented_chain(d, p)
    open_chain, _ = prevented_chain_open(d, p)
    return {"chain": chain, "total": chain, "chain_open": open_chain, "per_arrest": per}


def intensity_grid(d: Design, p: Params, model: str = "trunc", step: float = 1.0):
    """Modelled crimes per day for the region, with the arrests and without them.

    The counterfactual switches the arrest term off: no event stops triggering.
    It is the crime the region would have had if no case had been cleared.
    """
    grid = np.arange(0.0, d.T + step, step)
    gap = grid[:, None] - d.t[None, :]
    live = gap > 0.0
    exc = np.exp(np.where(live, -p.beta * gap, -np.inf)).sum(axis=1)
    if model == "trunc":
        kept = live & (d.arrest_t[None, :] > grid[:, None])
        exc_cut = np.exp(np.where(kept, -p.beta * gap, -np.inf)).sum(axis=1)
    else:
        exc_cut = exc
    back = p.mu * d.n_cells
    return grid, back + p.k * p.beta * exc_cut, back + p.k * p.beta * exc
