"""Simulated crime trees with arrests, and the exact counterfactual without them.

The world is the branching process behind ``process.py``. Immigrants arrive as a
Poisson process at rate ``mu`` per cell per day. Every event independently
produces ``Poisson(k)`` offspring, each after an exponential(``beta``) wait and
displaced by a draw from the same discrete Gaussian ``W(sigma)`` the model fits,
so the generative process and the fitted model agree. Cell offsets wrap at the
edges, as in the model.

An arrest attaches to an event at random: with probability ``p_clear`` the case
is cleared, at a lag drawn from a gamma distribution. An arrested event stops
triggering at its arrest time, so the offspring it would have produced after the
arrest never happen, and neither do theirs.

The full tree is generated first, with no arrests applied, from random draws
that depend only on each node's own index. Existence is then resolved in time
order, and the counterfactual is the same tree with every node kept. The truth
is therefore counted rather than estimated: the two worlds differ only in what
the arrests removed.
"""

from __future__ import annotations

import heapq
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from .process import Kernel, Params, prevented_per_arrest


def _rng(seed: int, *codes: int) -> np.random.Generator:
    """A generator that depends only on the seed and the integer codes."""
    return np.random.default_rng(
        np.random.SeedSequence(entropy=(int(seed),) + tuple(int(c) for c in codes))
    )


@dataclass(frozen=True)
class SimConfig:
    """One synthetic city, crime type, and arrest process."""

    name: str = "shooting"
    nr: int = 20
    nc: int = 20
    days: float = 730.0  # length of the analysed window
    burn: float = 90.0  # unanalysed warm-up before day 0
    params: Params = field(default_factory=lambda: Params(mu=0.0030, k=0.45, beta=1 / 12, sigma=1.2))
    p_clear: float = 0.35  # probability a case is ever cleared by arrest
    lag_shape: float = 1.5  # gamma shape of the crime-to-arrest lag
    lag_scale: float = 7.0  # gamma scale, in days
    seed: int = 20261010

    @property
    def cells(self) -> int:
        return self.nr * self.nc


def _offsets(rng: np.random.Generator, n: int, cfg: SimConfig):
    """Cell offsets drawn from the discrete Gaussian the model fits."""
    W = Kernel.build(cfg.nr, cfg.nc, cfg.params.sigma).W
    flat = W.ravel() / W.ravel().sum()
    pick = rng.choice(flat.size, size=n, p=flat)
    return np.divmod(pick, cfg.nc)


def grow(cfg: SimConfig) -> pd.DataFrame:
    """The full tree, in time order, with parent ids and no arrests applied."""
    p = cfg.params
    t_end = cfg.days
    t_start = -cfg.burn
    rec: list[tuple] = []
    heap: list[tuple] = []  # (time, tiebreak, parent, row, col)

    for di in range(int(np.ceil(t_end - t_start))):
        g = _rng(cfg.seed, 1, di)
        for _ in range(int(g.poisson(p.mu * cfg.cells))):
            tt = t_start + di + float(g.random())
            if tt < t_end:
                heapq.heappush(heap, (tt, 0, -1, int(g.integers(cfg.nr)), int(g.integers(cfg.nc))))

    tie = 1
    while heap:
        tt, _, parent, r, c = heapq.heappop(heap)
        nid = len(rec)
        rec.append((nid, tt, r, c, parent))
        if tt >= t_end:
            continue
        g = _rng(cfg.seed, 2, nid)
        n_child = int(g.poisson(min(p.k, 0.98)))
        if not n_child:
            continue
        wait = g.exponential(1.0 / p.beta, n_child)
        dr, dc = _offsets(_rng(cfg.seed, 5, nid), n_child, cfg)
        for m in range(n_child):
            tc = tt + float(wait[m])
            if tc >= t_end:
                continue
            heapq.heappush(heap, (tc, tie, nid, int((r + dr[m]) % cfg.nr),
                                  int((c + dc[m]) % cfg.nc)))
            tie += 1
    return pd.DataFrame(rec, columns=["id", "t", "row", "col", "parent"])


def simulate(cfg: SimConfig) -> dict:
    """Generate one world: the crimes an analyst would see, and the truth.

    Returns ``observed`` (one row per crime in the window, with ``t``, ``row``,
    ``col`` and ``arrest_t``), ``tree`` (the counterfactual tree with ``exists``,
    ``blocked_by`` and ``subtree`` columns), ``per_arrest`` (the crimes each
    arrest prevented) and ``truth`` (counts).
    """
    tree = grow(cfg)
    n = len(tree)
    t = tree["t"].to_numpy()
    parent = tree["parent"].to_numpy()

    # Arrests, drawn once per node before any pruning.
    g3 = _rng(cfg.seed, 3)
    arrested = g3.random(n) < cfg.p_clear
    lag = g3.gamma(cfg.lag_shape, cfg.lag_scale, n)
    arrest_t = np.where(arrested, t + lag, np.inf)

    # Existence in time order: a child happens only if its parent happened and
    # the parent was still uncleared when the child arrived.
    exists = np.zeros(n, dtype=bool)
    blocked = np.full(n, -1, dtype=int)  # parent id of the blocking arrest
    for i in range(n):
        par = parent[i]
        if par < 0:
            exists[i] = True
        elif not exists[par]:
            blocked[i] = blocked[par]
        elif t[i] < arrest_t[par]:
            exists[i] = True
        else:
            blocked[i] = par

    # Counterfactual subtree sizes inside the window, for exact attribution.
    in_win = (t >= 0.0) & (t <= cfg.days)
    size = in_win.astype(np.int64).copy()
    for i in range(n - 1, -1, -1):
        par = parent[i]
        if par >= 0:
            size[par] += size[i]

    # Nodes that did not happen although their parent did: the roots of loss.
    roots = (~exists) & ((parent < 0) | exists[np.clip(parent, 0, None)])
    cut = roots & (blocked >= 0)

    tree["exists"] = exists
    tree["blocked_by"] = blocked
    tree["subtree"] = size
    tree["arrest_t"] = arrest_t
    tree["arrest_lag"] = np.where(arrested, arrest_t - t, np.inf)

    obs = tree[exists & in_win]
    observed = pd.DataFrame({
        "t": obs["t"].to_numpy(dtype=float),
        "row": obs["row"].to_numpy(dtype=np.int64),
        "col": obs["col"].to_numpy(dtype=np.int64),
        "arrest_t": np.where(obs["arrest_t"].to_numpy() <= cfg.days, obs["arrest_t"].to_numpy(),
                             np.inf),
    }).sort_values("t").reset_index(drop=True)

    per_arrest = (pd.DataFrame({"id": np.flatnonzero(cut), "prevented": size[cut]})
                  .assign(killer=lambda dd: blocked[cut])
                  .groupby("killer", as_index=False)["prevented"].sum()
                  .rename(columns={"killer": "id"}))
    keeper = tree.loc[per_arrest["id"], ["t", "arrest_t"]].reset_index(drop=True)
    per_arrest["lag"] = keeper["arrest_t"].to_numpy() - keeper["t"].to_numpy()

    lag_obs = observed["arrest_t"] - observed["t"]
    lag_obs = lag_obs[np.isfinite(lag_obs)]
    n_obs = int(len(observed))
    truth = {
        "n_crimes": n_obs,
        "n_counterfactual": int(size[parent < 0].sum()),
        "prevented": int(size[parent < 0].sum()) - n_obs,
        "prevented_chain": int(size[cut].sum()),
        "n_arrests": int(np.isfinite(observed["arrest_t"]).sum()),
        "p_clear": float(np.isfinite(observed["arrest_t"]).mean()) if n_obs else float("nan"),
        "mean_lag": float(lag_obs.mean()) if len(lag_obs) else float("nan"),
        "median_lag": float(lag_obs.median()) if len(lag_obs) else float("nan"),
        "share_triggered": float(np.mean(parent[in_win] >= 0)) if n_obs else float("nan"),
    }
    return {"observed": observed, "tree": tree, "per_arrest": per_arrest, "truth": truth,
            "config": cfg}


def formula_per_arrest(params: Params, observed: pd.DataFrame) -> np.ndarray:
    """Formula-based crimes prevented by each observed arrest, chain breaking only."""
    a = observed["arrest_t"].to_numpy(dtype=float)
    ok = np.isfinite(a)
    if not ok.any():
        return np.zeros(0)
    return prevented_per_arrest(params.k, params.beta, a[ok] - observed["t"].to_numpy(float)[ok])


# ---------------------------------------------------------------------------
# The two demonstration worlds
#
# Shootings look like the near-repeat literature describes: a modest number of
# events concentrated in a few cells, chains that run a few weeks, and a
# clearance rate around a third, so arrests arrive in time to matter.
#
# Vehicle break-ins are the spree crime: many more events, chains that run for
# days over a wider area, and a low clearance rate. An arrest is rare, and when
# it comes it is usually soon after the offence, because the offender is caught
# in the act; that combination is what makes each one worth so much.

SHOOTING = SimConfig(
    name="shooting",
    nr=20, nc=20, days=730.0, burn=90.0,
    params=Params(mu=0.0030, k=0.45, beta=1 / 12, sigma=1.2),
    p_clear=0.35, lag_shape=1.5, lag_scale=7.0, seed=20261010,
)

VEHICLE = SimConfig(
    name="vehicle",
    nr=20, nc=20, days=730.0, burn=90.0,
    params=Params(mu=0.0075, k=0.62, beta=1 / 5, sigma=2.6),
    p_clear=0.08, lag_shape=1.2, lag_scale=3.0, seed=20261111,
)

SCENARIOS = {"shooting": SHOOTING, "vehicle": VEHICLE}
