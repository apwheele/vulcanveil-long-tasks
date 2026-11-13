"""Figure helpers: the theme, the palettes and the paper's four figures."""

from __future__ import annotations

import matplotlib
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.lines import Line2D
from matplotlib.patches import Patch

THEME = {
    "axes.grid": True,
    "grid.linestyle": "--",
    "grid.color": "#d9d8d4",
    "legend.framealpha": 1,
    "legend.facecolor": "white",
    "legend.shadow": True,
    "legend.fontsize": 8.5,
    "legend.title_fontsize": 9,
    "xtick.labelsize": 9,
    "ytick.labelsize": 9,
    "axes.labelsize": 10,
    "axes.titlesize": 10.5,
    "axes.titlelocation": "left",
    "figure.dpi": 150,
    "lines.linewidth": 1.8,
}

INK = "#0b0b0b"
SECONDARY = "#52514e"
MUTED = "#8a8985"
FAINT = "#e4e3df"
BLUE, ORANGE, AQUA = "#2a78d6", "#eb6834", "#1baf7a"
PURPLE = "#7a5bbd"

CRIME_COLOR = {"vehicle": BLUE, "shooting": ORANGE}
CRIME_LABEL = {"vehicle": "Vehicle break-ins", "shooting": "Shootings"}


def use_theme() -> None:
    matplotlib.rcParams.update(THEME)


def intensity_panel(ax, path: pd.DataFrame, data, truth, title=None, window=None) -> None:
    """Background, open-chain and post-arrest excitation over the study window."""
    p = path if window is None else path[(path["t"] >= window[0]) & (path["t"] <= window[1])]
    ax.fill_between(p["t"], 0, p["background"], color=FAINT, lw=0, label="Background")
    ax.fill_between(p["t"], p["background"], p["background"] + p["open"], color=BLUE, alpha=0.55, lw=0,
                    label="Excitation, chain still open")
    ax.fill_between(p["t"], p["background"] + p["open"], p["total"], color=ORANGE, alpha=0.55, lw=0,
                    label="Excitation, after the arrest")
    ax.plot(p["t"], p["without_arrests"], color=INK, lw=1.2, ls="--", label="Without the arrests")
    ax.plot(p["t"], p["total"], color=INK, lw=1.4, label="Fitted intensity")
    if window is not None:
        m = (data.t >= window[0]) & (data.t <= window[1]) & data.cleared
        ax.plot(data.a[m], np.zeros(m.sum()), marker="v", ms=4, color=SECONDARY, ls="none",
                label="Arrest")
    ax.set_ylim(bottom=0)
    ax.set_ylabel("Events per day, city-wide")
    if title:
        ax.set_title(title)


def kernel_panel(ax, fits: dict, color=None, max_lag: float = 120.0, kind: str = "prevented",
                 title=None) -> None:
    """How an arrest's effect fades with the days it takes to make it.

    ``kind="prevented"`` is :meth:`Fit.prevented_per_arrest`; ``kind="retention"``
    is the share of the excitation still live, ``exp(-beta lag)``.
    """
    lag = np.linspace(0.0, max_lag, 400)
    for name, f in fits.items():
        col = (color or {}).get(name, MUTED)
        if kind == "prevented":
            y = f.prevented_per_arrest(lag)
        else:
            y = np.exp(-f.p.beta * lag)
        ax.plot(lag, y, color=col, label=f"{name} (fit)")
    ax.axhline(0, color=SECONDARY, lw=1)
    ax.set_xlabel("Days from the incident to the arrest")
    if kind == "prevented":
        ax.set_ylabel("Repeat crimes prevented,\nper arrest")
    else:
        ax.set_ylabel("Share of the excitation\nstill live at the arrest")
    if title:
        ax.set_title(title)


def compare_panel(ax, df: pd.DataFrame, param: str, truth: float, title=None) -> None:
    """Estimates from many simulated worlds, sorted, against the true value."""
    for i, (mode, g) in enumerate(df.groupby("mode", sort=False)):
        col = BLUE if mode == "full" else MUTED
        lab = "With the arrest term" if mode == "full" else "Ignoring the arrests"
        ax.plot(np.arange(len(g)), np.sort(g[param].to_numpy()), color=col, lw=1.6, label=lab)
    ax.axhline(truth, color=ORANGE, lw=1.6, ls="--", label="True value")
    ax.set_xlabel("Simulated world (sorted)")
    ax.set_ylabel(param.replace("_", " "))
    if title:
        ax.set_title(title)
    ax.legend(loc="lower right")


def legend_only(ax, items) -> None:
    """Patch/line handles from (label, color, kind) tuples, for a shared legend."""
    out = []
    for label, color, kind in items:
        if kind == "patch":
            out.append(Patch(facecolor=color, edgecolor="none", label=label))
        elif kind == "line":
            out.append(Line2D([0], [0], color=color, lw=2, label=label))
        else:
            out.append(Line2D([0], [0], color=color, lw=1.4, ls="--", label=label))
    ax.legend(handles=out, loc="upper right")
