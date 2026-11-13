"""Write the demonstration city out as a tidy dataset, arrest dates included.

The paper's data section shows what an analyst has to hand before any of this
works: one row per incident, with the date it happened and, where there was
one, the date it was cleared by arrest. That is the whole input. Everything
else -- which neighbourhood, which chain, which arrests came too late to
matter -- is derived.

    uv run python scripts/03_export.py
    uv run python scripts/03_export.py --scenario vehicle

Writes ``data/sim_quench.csv`` (one row per incident) and
``data/sim_quench_summary.csv`` (one row per neighbourhood).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from quench import sim  # noqa: E402

OUT = ROOT / "data"
SIDE, T, BG = 20000.0, 730.0, 0.30
#: Day one of the study window. Any date will do; the point is that the output
#: is the shape an open-data extract arrives in, not a pair of arrays.
START = pd.Timestamp("2023-01-01")
#: The study square is placed in Dallas, in feet, so the longitude and latitude
#: columns look like the ones a real extract carries.
ORIGIN = (-96.80, 32.78)
FT_PER_DEG_LAT = 364_000.0


def to_frame(dat, name: str, start: pd.Timestamp) -> pd.DataFrame:
    """One neighbourhood's incidents as a date-stamped table.

    The arrest date is the incident date plus the delay the process drew, and it
    is blank where the incident was never cleared inside the window -- the same
    thing a department's extract would show, and the column that is missing from
    most open data.
    """
    when = start + pd.to_timedelta(dat.t, unit="D")
    cleared = np.isfinite(dat.delay)
    delay = np.where(cleared, dat.delay, 0.0)
    arrest = when + pd.to_timedelta(delay, unit="D")
    lon = ORIGIN[0] + dat.x / (FT_PER_DEG_LAT * np.cos(np.deg2rad(ORIGIN[1])))
    lat = ORIGIN[1] + dat.y / FT_PER_DEG_LAT
    out = pd.DataFrame({
        "area": name,
        "datetime": when,
        "x": dat.x,
        "y": dat.y,
        "lon": lon,
        "lat": lat,
        "arrested": cleared.astype(int),
        "arrest_date": pd.Series(arrest).where(cleared).dt.normalize(),
        "arrest_delay_days": np.where(cleared, dat.delay, np.nan),
    })
    out.insert(0, "incident_id",
               [f"{name}-{i:05d}" for i in range(1, len(out) + 1)])
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--areas", type=int, default=8)
    ap.add_argument("--scenario", default="quench", choices=list(sim.SCENARIOS))
    ap.add_argument("--start", default=str(START.date()))
    a = ap.parse_args()

    OUT.mkdir(parents=True, exist_ok=True)
    start = pd.Timestamp(a.start)
    areas, true_mu = sim.panel_worlds(a.areas, seed=a.seed, name=a.scenario,
                                      side=SIDE, T=T, bg_per_day=BG)
    names = [f"area{i:02d}" for i in range(len(areas))]
    stem = f"sim_{a.scenario}"

    df = pd.concat([to_frame(d, n, start) for d, n in zip(areas, names)],
                   ignore_index=True)
    df = df.sort_values(["area", "datetime"]).reset_index(drop=True)
    df.to_csv(OUT / f"{stem}.csv", index=False)

    summary = pd.DataFrame({
        "area": names,
        "incidents": [d.n for d in areas],
        "arrests": [d.n_arrested for d in areas],
        "share_cleared": [d.p_arrest for d in areas],
        "median_days_to_arrest": [
            float(np.median(d.delay[np.isfinite(d.delay)])) if d.n_arrested else np.nan
            for d in areas],
        "bg_per_day": true_mu * SIDE ** 2,
    })
    summary.to_csv(OUT / f"{stem}_summary.csv", index=False)

    print(f"{len(df):,} incidents, {int(df['arrested'].sum()):,} arrested, "
          f"{df['area'].nunique()} areas", flush=True)
    print(f"{start.date()} to {(start + pd.to_timedelta(T, unit='D')).date()}", flush=True)
    print(f"-> {OUT / (stem + '.csv')}", flush=True)


if __name__ == "__main__":
    main()
