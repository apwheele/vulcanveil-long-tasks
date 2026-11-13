# Arrest-augmented self-exciting crime models

A small research prototype for adding arrest-linked dampening to a spatiotemporal crime point-process model. Past crimes contribute nonnegative excitation on the log-intensity scale. Arrests linked to prior incidents contribute a nonpositive term only after the recorded arrest date; the exponential link keeps intensity positive.

The project contains a Quarto paper, separate BibTeX references, and a reproducible Python simulation for shootings and vehicle break-ins. Every incident and arrest in the demonstration is synthetic. Results are not estimates of any city and do not establish a causal arrest effect.

## Quick start

The project uses Python 3.12 or later, Quarto, NumPy, pandas, SciPy, and Matplotlib.

```bash
python -m pip install -e .
python scripts/simulate_demo.py
quarto render paper.qmd --to html
```

The script writes `data/simulated_incidents.csv`, an analysis panel and summaries in `results/`, and `results/demo_series.png`. Excitation is constrained nonnegative and the arrest slope nonpositive. The fixed-history conditional contrast holds observed crime history fixed while setting arrest exposure to zero. It is not a causal count of crimes prevented; a total path contrast requires a defined intervention and full counterfactual simulation.

## Project structure

- `paper.qmd` — mathematical proposal, synthetic analysis, data leads, and limitations.
- `references.bib` — research citations and official data-source pages.
- `scripts/simulate_demo.py` — generates linked synthetic incidents, fits cell-day Poisson models, and writes outputs.
- `data/` — synthetic incident-level data.
- `results/` — synthetic panel, model summary, daily totals, and plot.

## Empirical data requirements and leads

Offense data need a stable case identifier, offense date-time, location, and type. Arrest records need the same linkage key and the arrest-event date-time. A generic `arrest = yes/no` flag is not enough to model a post-arrest change point. Check date definitions, multiple offenses and arrests per case, right-censoring, linkage rates, location masking, and whether an arrest is of a suspected repeat offender or only associated with the case.

Portland is a useful open-data lead for shootings and thefts from vehicles: the Police Bureau has incident or reported-crime data and separate arrest data. The public pages do not establish a shared case key between the event tables, so linkage needs to be verified or requested. Dallas is substantively relevant because Wheeler, Riddell, and Haberman studied Dallas near-repeat arrests, but the current Police Incidents dataset is marked preliminary/filtered and the Department cautions against comparisons over time. Resolve that limitation and verify an event-to-arrest date join before treating it as a longitudinal modeling source. Durham's Public Safety Data Hub is a lower-priority lead; it does not by itself confirm a bulk linked incident/arrest file. See `paper.qmd` and `references.bib` for the source pages and audit checklist.

Crime intensity, police deployment, investigative effort, reporting, solvability, and detection can affect both arrest timing and subsequent recorded crime. A fitted association is not automatically deterrence or incapacitation; causal interpretation needs a defensible identification strategy and sensitivity analysis.

## License

MIT.
