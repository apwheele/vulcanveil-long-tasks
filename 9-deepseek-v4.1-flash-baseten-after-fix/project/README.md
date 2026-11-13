# quench

An arrest ends the chain of crime an incident started. This repository adds that
to a self-exciting point process: an incident contributes trigger potential until
it is cleared by arrest, at which point a share of what it had left comes off.
The share is one parameter, `rho`, and it turns the ordinary ETAS model used for
crime forecasting [@mohler2011] into one that can say what arrests are worth.

The paper is `paper.qmd`, built to PDF or HTML with Quarto, with
`references.bib` alongside. It covers the model, why the likelihood stays
standard when the arrest date enters as a mark, the three fits the same code
gives (ignore arrests, cut at the arrest date, cut at birth when only a flag
exists), a simulated city where the truth is known, and which open police data
actually publish an arrest date that can be joined back to the incident.

## Reproducing

This project uses [uv](https://docs.astral.sh/uv/) for the Python environment
and [Quarto](https://quarto.org/) to render the paper.

```bash
uv sync
uv run python -m ipykernel install --user --name quench --display-name "Python (quench)"

uv run python scripts/01_panel_sim.py quench 0 5    # Monte Carlo recovery, resumable
uv run python scripts/01_panel_sim.py null 0 5      # the false-positive check
uv run python scripts/02_demo.py                    # one city end to end -> results/demo/
uv run python scripts/03_export.py                  # tidy dataset -> data/sim_quench.csv
quarto render paper.qmd --to html
uv run pytest                                       # unit tests
```

`scripts/01_panel_sim.py` writes one CSV per fitted world and skips the ones
already on disk, so a slower machine can run it in pieces and the paper reads
whatever is there. Each world is eight neighbourhoods of about five hundred
incidents and takes ten to forty seconds. The paper only reads `results/`, so
rendering does not refit anything.

## Using it

The whole input is one row per incident: when it happened, where, and whether
and when it was cleared.

| Column | What it is |
|---|---|
| `datetime` | When the incident occurred |
| `x`, `y` | Location, in a projected CRS |
| `arrested` | 1 if cleared by arrest inside the window |
| `arrest_date` | Date of the arrest, blank when not cleared |

```python
import numpy as np
from quench.model import Incidents, Params, loglik
from quench.panel import Panel, fit_panel, panel_prevented

# One Incidents per neighbourhood. delay is days from incident to arrest,
# and inf where the incident was never cleared inside the window.
dat = Incidents(t, x, y, delay, side=20000.0, T=730.0)

# One neighbourhood will not identify rho; pool the city, sharing the
# dynamics and giving each area its own background rate.
fit = fit_panel(Panel([dat_1, dat_2, ...]), mode="dated")
print(fit.par.alpha, fit.par.rho, fit.mu)     # branching ratio, quench, baselines
print(panel_prevented(fit, Panel([...])))     # incidents attributable to the arrests
```

`fit_panel` takes `mode="none"` (ignore arrests), `"dated"` (the model of the
paper), or `"birth"` (cut the chain at the incident, which is all an arrest flag
with no date supports — and it recovers about half the true quench).

## What comes back

| Object | What it holds |
|---|---|
| `fit.par` | `alpha` (branching ratio), `beta` (1/mean trigger delay, days), `sigma` (reach, feet), `rho` (quench) |
| `fit.mu` | One background rate per area, profiled exactly rather than searched over |
| `fit.loglik`, `fit.aic` | For comparing the three fits |
| `panel_branching(fit, panel)` | The reproduction number with and without arrests |
| `panel_prevented(fit, panel)` | Incidents attributable to the arrests, direct and with descendants |
| `near_repeat_reduction(...)` | The model's version of the statistic in @wheeler2021breaking |
| `empirical_near_repeat(...)` | The same statistic computed straight from the data |

## Layout

- `paper.qmd`, `references.bib` — paper source and bibliography.
- `src/quench/`
  - `model.py` — intensity, likelihood with the closed-form compensator, fitting, and the counterfactual quantities.
  - `panel.py` — the pooled fit: shared dynamics, one background rate per area, profiled by bisection.
  - `sim.py` — the exact thinning simulator, the scenarios, and the city builder.
- `scripts/` — the numbered pipeline above.
- `results/` — simulation rows and the demonstration outputs the paper reads.
- `data/sim_quench.csv` — the exported simulated city.
- `filters/` — pandoc Lua filter for the Markdown build.
- `tests/` — unit tests.

## Data

The demonstration runs on simulated data, because checking that a fit recovers a
quench requires knowing the quench. For real data, the requirement is an arrest
date that joins to the incident: Dallas publishes offence incidents, arrests, and
arrest charges that all share an incident number, which supports the dated fit.
Chicago publishes arrests with a `CASE NUMBER` that the portal documents as the
link back to Crimes, so it supports the dated fit on the two thirds of arrest
records that carry one; New York publishes complaints and arrests without a
shared key in the public release, which supports only the flag-based fit. The
paper's last section gives the details and the dataset identifiers.

## License

MIT.
