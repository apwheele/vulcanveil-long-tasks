"""Figures for the demonstration.

Each function saves a PNG and returns its path, so the paper can include the
file rather than an inline figure. Journal-ish defaults: no top or right spine,
small type, a muted palette that survives greyscale printing.
"""

from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

INK = "#1b1b1b"
ACCENT = "#1f4e79"
WARM = "#b3541e"
MUTED = "#7a7a7a"
GRID = "#d9d9d9"

FIGS = Path("paper_files") / "figure-commonmark"


def _style() -> None:
    plt.rcParams.update({
        "figure.dpi": 150,
        "savefig.dpi": 150,
        "font.size": 9,
        "axes.titlesize": 10,
        "axes.labelsize": 9,
        "axes.edgecolor": INK,
        "axes.labelcolor": INK,
        "text.color": INK,
        "xtick.color": INK,
        "ytick.color": INK,
        "axes.spines.top": False,
        "axes.spines.right": False,
        "axes.grid": True,
        "grid.color": GRID,
        "grid.linewidth": 0.6,
        "legend.frameon": False,
    })


def _save(fig, name: str) -> str:
    FIGS.mkdir(parents=True, exist_ok=True)
    path = FIGS / name
    fig.tight_layout()
    fig.savefig(path, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return str(path)


def figure_series(name: str, grid, with_arrests, without) -> str:
    """Daily modelled crime, with and without the arrests."""
    _style()
    fig, ax = plt.subplots(figsize=(6.4, 2.7))
    ax.plot(grid, without, color=MUTED, lw=1.2, ls="--", label="No arrests (counterfactual)")
    ax.plot(grid, with_arrests, color=ACCENT, lw=1.4, label="With observed arrests")
    ax.fill_between(grid, with_arrests, without, color=WARM, alpha=0.18, lw=0,
                    label="Crimes prevented")
    ax.set_xlabel("Days from the start of the window")
    ax.set_ylabel("Crimes per day in the region")
    ax.set_xlim(grid[0], grid[-1])
    ax.legend(loc="upper left", ncol=1)
    ax.set_title(f"{name}: modelled crime with and without the arrest term", loc="left")
    return _save(fig, f"fig-{name}-series-output-1.png")


def figure_prevented_by_lag(name: str, lags, prevented, k: float, beta: float) -> str:
    """Crimes prevented against the crime-to-arrest lag, points and fitted curve."""
    from .process import prevented_per_arrest

    _style()
    fig, ax = plt.subplots(figsize=(6.4, 2.9))
    if len(lags):
        ax.scatter(lags, prevented, s=18, color=MUTED, alpha=0.65, lw=0,
                   label="Crimes prevented by one arrest (simulated)")
    xx = np.linspace(0.0, max(30.0, float(np.max(lags)) if len(lags) else 30.0), 200)
    ax.plot(xx, prevented_per_arrest(k, beta, xx), color=ACCENT, lw=1.6,
            label=r"$\frac{k}{1-k}\,e^{-\beta l}$")
    ax.set_xlabel("Days from the crime to the arrest, $l$")
    ax.set_ylabel("Crimes prevented")
    ax.set_ylim(bottom=0)
    ax.legend(loc="upper right")
    ax.set_title(f"{name}: what one arrest is worth, by how quickly it comes", loc="left")
    return _save(fig, f"fig-{name}-prevented-output-1.png")


def figure_map(name: str, observed, nr: int, nc: int) -> str:
    """Event counts by cell."""
    _style()
    counts = np.zeros((nr, nc))
    np.add.at(counts, (observed["row"].to_numpy(), observed["col"].to_numpy()), 1)
    fig, ax = plt.subplots(figsize=(4.2, 3.6))
    im = ax.imshow(counts, origin="lower", cmap="Blues", interpolation="nearest")
    ax.set_xticks([])
    ax.set_yticks([])
    ax.grid(False)
    for side in ax.spines.values():
        side.set_visible(True)
        side.set_color(INK)
    cb = fig.colorbar(im, ax=ax, fraction=0.046, pad=0.02)
    cb.set_label("Crimes in the cell")
    cb.outline.set_visible(False)
    ax.set_title(f"{name}: crime counts by cell", loc="left")
    return _save(fig, f"fig-{name}-map-output-1.png")


def figure_recovery(name: str, truth: float, estimates, labels, xlabel: str,
                    truth_label: str = "generative value") -> str:
    """Dot plot of estimates against the generative value."""
    _style()
    fig, ax = plt.subplots(figsize=(5.2, 0.6 + 0.42 * len(estimates)))
    ys = np.arange(len(estimates))[::-1]
    ax.axvline(truth, color=WARM, lw=1.4, ls="--", label=truth_label)
    ax.scatter(estimates, ys, s=42, color=ACCENT, zorder=3, label="maximum likelihood")
    ax.set_yticks(ys)
    ax.set_yticklabels(labels)
    ax.set_xlabel(xlabel)
    ax.set_ylim(-0.7, len(estimates) - 0.3)
    ax.grid(axis="y", visible=False)
    ax.legend(loc="lower right")
    ax.set_title(f"{name}: estimates against the generative value", loc="left")
    return _save(fig, f"fig-{name}-recovery-output-1.png")
