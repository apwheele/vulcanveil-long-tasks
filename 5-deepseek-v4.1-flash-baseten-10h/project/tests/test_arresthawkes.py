"""Fast checks that the pieces agree with each other.

These run in a few seconds on a small synthetic design so that a change to the
model can be checked without waiting for the full demonstration. The full checks,
including parameter recovery from the simulated worlds, live in
``scripts/00_verify.py``.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from arresthawkes import process as pr  # noqa: E402
from arresthawkes import sweep  # noqa: E402


@pytest.fixture(scope="module")
def design() -> pr.Design:
    """A small world with arrests, tightly clustered in time and space."""
    rng = np.random.default_rng(7)
    n = 220
    t = np.sort(rng.uniform(0.0, 120.0, n))
    row = rng.integers(0, 8, n)
    col = rng.integers(0, 8, n)
    cleared = rng.random(n) < 0.4
    arrest_t = np.where(cleared, t + rng.gamma(1.5, 6.0, n), np.inf)
    return pr.Design(t=t, row=row, col=col, arrest_t=arrest_t, nr=8, nc=8, T=120.0)


PROBE = pr.Params(mu=0.02, k=0.4, beta=1 / 10, sigma=1.3)


def test_design_sorts_by_time(design):
    assert np.all(np.diff(design.t) >= 0.0)
    assert design.n == 220
    assert design.n_cells == 64


@pytest.mark.parametrize("model", ["null", "plain", "trunc"])
def test_sweep_matches_pairwise(design, model):
    """The fast pass and the direct O(N^2) sum are the same function."""
    ll_ref = pr.loglik(design, PROBE, model)
    ll_fast = sweep.loglik(design, PROBE, model)
    assert ll_fast == pytest.approx(ll_ref, rel=1e-12, abs=1e-10)


@pytest.mark.parametrize("model", ["plain", "trunc"])
def test_gradient_matches_finite_difference(design, model):
    """The analytic gradient is the gradient of the likelihood."""
    names = pr.MODEL_PARAMS[model]
    _, g = pr.loglik_grad(design, PROBE, model)
    for j, name in enumerate(names):
        h = 1e-6 * max(abs(getattr(PROBE, name)), 1.0)
        up = pr.Params(**{**PROBE.as_dict(), name: getattr(PROBE, name) + h})
        dn = pr.Params(**{**PROBE.as_dict(), name: getattr(PROBE, name) - h})
        fd = (pr.loglik(design, up, model) - pr.loglik(design, dn, model)) / (2.0 * h)
        scale = max(abs(fd), abs(g[j]), 1e-8)
        assert abs(g[j] - fd) / scale < 1e-5


@pytest.mark.parametrize("model", ["plain", "trunc"])
def test_compensator_matches_numerical_integral(design, model):
    """The closed-form compensator is the integral it claims to be."""
    steps = 4000
    ts = (np.arange(steps) + 0.5) * design.T / steps
    gap = ts[:, None] - design.t[None, :]
    live = gap > 0.0
    if model == "trunc":
        live = live & (design.arrest_t[None, :] > ts[:, None])
    exc = np.exp(np.where(live, -PROBE.beta * gap, -np.inf)).sum(axis=1)
    numeric = float(np.mean(PROBE.mu * design.n_cells + PROBE.k * PROBE.beta * exc) * design.T)
    exact = pr._compensator(design, PROBE, model)
    assert abs(exact - numeric) / max(abs(numeric), 1.0) < 5e-3


def test_clearing_the_chain_lowers_the_likelihood_of_excitation(design):
    """Truncation removes excitation, so its compensator is the smaller one."""
    assert pr._compensator(design, PROBE, "trunc") < pr._compensator(design, PROBE, "plain")


def test_descendants_is_continuous_and_bounded():
    """m(0) = 0, m grows to k/(1-k), and m is increasing in the horizon."""
    k, beta = 0.5, 0.1
    assert pr.descendants(0.0, k, beta) == pytest.approx(0.0)
    assert pr.descendants(np.inf, k, beta) == pytest.approx(k / (1.0 - k))
    grid = np.array([0.0, 1.0, 5.0, 20.0, 100.0])
    assert np.all(np.diff(pr.descendants(grid, k, beta)) > 0.0)


def test_prevented_per_arrest_starts_at_the_whole_future_and_decays():
    """An arrest the day of the offence prevents every branch not yet started.

    That is ``k/(1-k)``, the whole expected future of the event, not ``k``: the
    arrest stops the event from producing *any* children, and each child not
    born is the root of a whole subtree. The count then decays at ``beta``, the
    rate children are born, not at ``beta(1-k)``.
    """
    k, beta = 0.5, 0.1
    assert pr.prevented_per_arrest(k, beta, 0.0) == pytest.approx(k / (1.0 - k))
    lags = np.array([0.0, 5.0, 30.0, 200.0])
    vals = pr.prevented_per_arrest(k, beta, lags)
    assert np.all(np.diff(vals) < 0.0)
    assert np.all(vals >= 0.0)
    expected = k / (1.0 - k) * np.exp(-beta * lags)
    assert np.allclose(vals, expected)


def test_prevented_per_arrest_is_never_more_than_the_future_it_removes():
    """One arrest cannot prevent more than the whole tree it truncates."""
    for k in (0.2, 0.5, 0.8):
        vals = pr.prevented_per_arrest(k, 0.1, np.array([0.0, 1.0, 50.0]))
        assert np.all(vals <= k / (1.0 - k) + 1e-12)


def test_prevented_in_window_matches_the_numeric_integral():
    """The in-window count is the subtree integral it claims to be.

    A child arriving at ``s`` heads ``1 + m(H - s)`` expected crimes inside the
    window, so the prevented count is ``int_l^H k beta e^{-beta s} (1 + m(H-s)) ds``.
    """
    for k, beta, lag, H in [(0.4, 0.08, 1.0, 30.0), (0.4, 0.08, 10.0, 60.0),
                            (0.5, 0.2, 0.0, 5.0), (0.6, 0.2, 3.0, 40.0)]:
        s = np.linspace(lag, H, 400001)
        f = k * beta * np.exp(-beta * s) * (1.0 + pr.descendants(H - s, k, beta))
        numeric = float(np.trapezoid(f, s))
        got = float(pr.prevented_per_arrest(k, beta, lag, horizon=H))
        assert abs(got - numeric) / max(numeric, 1e-9) < 2e-4


def test_prevented_per_arrest_horizon_is_conservative():
    """Keeping only in-window descendants never increases the count, and a longer
    window recovers the open-ended one."""
    k, beta = 0.4, 0.08
    lag = np.array([1.0, 10.0])
    open_ended = pr.prevented_per_arrest(k, beta, lag)
    short = pr.prevented_per_arrest(k, beta, lag, horizon=np.array([30.0, 30.0]))
    long = pr.prevented_per_arrest(k, beta, lag, horizon=np.array([5000.0, 5000.0]))
    assert np.all(short <= open_ended + 1e-12)
    assert np.allclose(long, open_ended, rtol=1e-3)


def test_prevented_total_matches_the_sum_of_the_closed_form(design):
    out = pr.prevented_total(design, PROBE)
    per = out["per_arrest"]
    assert out["chain"] == pytest.approx(per.sum())
    assert len(per) == int(design.arrested.sum())


def test_fit_improves_on_the_starting_values(design):
    """A short fit should not come back worse than where it started."""
    start = pr._clipped(pr.Params(mu=0.02, k=0.4, beta=1 / 10, sigma=1.3))
    ll0 = sweep.loglik(design, start, "trunc")
    f = sweep.fit(design, "trunc", start=start, maxiter=60, n_starts=1)
    assert f.loglik >= ll0 - 1e-6
    assert f.n_params == 4
    assert f.aic == pytest.approx(-2.0 * f.loglik + 8.0)
