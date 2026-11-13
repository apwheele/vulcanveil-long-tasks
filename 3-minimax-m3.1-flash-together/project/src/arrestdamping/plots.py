"""Figure helpers: one theme, a few panels."""

from __future__ import annotations

import matplotlib
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.colors import LinearSegmentedColormap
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
GRAYS = LinearSegmentedColormap.from_list("grays", ["#fcfcfb", "#b9b8b3", "#52514e"])
ORANGES = LinearSegmentedColormap.from_list("oranges", ["#fde6dc", "#eb6834", "#7a2d0e"])
BLUES = LinearSegmentedColormap.from_list("blues", ["#e8f0fb", "#2a78d6", "#123f77"])


def use_theme():
    matplotlib.rcParams.update(THEME)


def grid_panel(ax, grid, values, title=None, cmap=None, vmin=None, vmax=None,
               cells=None, highlight=None, edge="#d4d3cf"):
    """Draw a square grid as a heat map, optionally highlighting cells."""
    n_side = int(round(np.sqrt(grid.shape[0])))
    img = values.reshape(n_side, n_side)
    im = ax.imshow(img, cmap=cmap or GRAYS, origin="lower",
                   vmin=vmin if vmin is not None else float(np.min(values)),
                   vmax=vmax if vmax is not None else float(np.max(values)))
    if cells is not None and len(cells):
        rr, cc = np.divmod(np.asarray(cells, dtype=int), n_side)
        ax.scatter(cc + 0.5, rr + 0.5, s=9, facecolor="none", edgecolor=ORANGE, linewidths=1.0)
    if highlight is not None and len(highlight):
        rr, cc = np.divmod(np.asarray(highlight, dtype=int), n_side)
        ax.scatter(cc + 0.5, rr + 0.5, s=9, facecolor="none", edgecolor=BLUE, linewidths=1.0)
    ax.set_xticks([])
    ax.set_yticks([])
    ax.set_title(title)
    return im


def series_panel(ax, x, series: dict, ylabel="Crimes per day", title=None, mark=None):
    """One line per series, with an optional vertical marker."""
    colors = {"treated": INK, "observed": INK, "model": BLUE, "model_no_arrest": ORANGE,
              "truth": AQUA, "prevented": ORANGE}
    for name, y in series.items():
        col = colors.get(name, MUTED)
        ax.plot(x, np.asarray(y, dtype=float), color=col, lw=1.6, label=name,
                zorder=3 if name in ("treated", "observed") else 2)
    if mark is not None:
        ax.axvline(mark, color=SECONDARY, lw=1, ls=":")
    ax.set_ylabel(ylabel)
    if title:
        ax.set_title(title)


def history_panel(ax, days, phi, psi, events, arrests, title=None):
    """One cell's excitation and damping history, with event and arrest marks."""
    ax.plot(days, phi, color=BLUE, lw=1.8, label="Excitation $\\Phi$")
    ax.plot(days, psi, color=ORANGE, lw=1.8, label="Arrest damping $\\Psi$")
    ax.scatter(events, np.zeros(len(events)), marker="|", s=80, color=INK, zorder=4,
               label="Crime")
    ax.scatter(arrests, np.zeros(len(arrests)), marker="v", s=22, color=ORANGE, zorder=5,
               label="Arrest")
    ax.set_xlabel("Day of the year")
    ax.set_ylabel("Kernel history")
    ax.set_title(title)
    ax.set_ylim(bottom=-0.05 * max(1.0, float(np.max(phi)) if phi.size else 1.0))


def legend_handles(items):
    """Patch/line handles from (label, color, kind) tuples."""
    out = []
    for label, color, kind in items:
        if kind == "patch":
            out.append(Patch(facecolor=color, edgecolor="none", label=label))
        elif kind == "outline":
            out.append(Patch(facecolor="none", edgecolor=color, linestyle="--", label=label))
        elif kind == "hatch":
            out.append(Patch(facecolor="none", edgecolor=color, hatch="////", label=label))
        else:
            out.append(Line2D([0], [0], color=color, lw=2, label=label))
    return out
