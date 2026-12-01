# AGENTS.md

Python 3.12. Run module commands from the repository root. `INTEGRATION.md` is
the source of truth for shared JSON and CLI contracts; `README.md` has setup and
the full four-week run.

## Verify and run

```powershell
python -m pip install -r requirements-dev.txt
python check_environment.py
python -m pytest -q
python -m pytest tests/test_placement_assignment.py::PlacementAssignmentTests::test_hungarian_result_matches_brute_force -q
python tools/generate_synthetic_data.py --out data
python -m warehouse_eval matrix --data data --out run/travel_matrix.json
python -m placement_engine --data data --matrix run/travel_matrix.json --period-start YYYY-MM-DD --out run
python -m warehouse_eval evaluate --data data --run run
python main.py
```

Run `placement_engine` for each control date in `README.md` before `evaluate`.
The generator overwrites the four files in its `--out` directory; do not run it
over real data unless replacement is intended.

## Project map and ownership

- `main.py` opens the PySide6 app in `gui/window.py`; long evaluation runs on a
  `QThread`, while the GUI starts matrix/placement CLIs through `QProcess`.
- B1 (`placement_engine/`) validates inputs, prepares history, produces B/C
  forecasts and solves SKU-to-cell assignment. `tools/generate_synthetic_data.py`
  creates the reproducible demo dataset.
- B2 (`warehouse_eval/`) builds the all-pairs travel matrix with Floyd–Warshall,
  calculates closed routes with Held–Karp, evaluates A/B/C, MAE and exports
  `results.json`, CSV and plots. Held–Karp is limited to **6 distinct target
  nodes per order**; do not reimplement routing in B1.
- B1 owns `data/` and `run/<week>/B,C/`; B2 owns `run/travel_matrix.json` and
  top-level evaluation exports. Preserve the contracts in `INTEGRATION.md`.

## Rules agents can easily miss

- `expected_picks` and MAE count orders containing a SKU, not unit quantity.
  B uses the previous 7 days; shared C MLP uses 28 daily inputs, 32 hidden
  neurons and forecasts the next 7 days (seed 42, negative outputs clipped to 0).
- No forecast, training window, receipt count or average batch quantity may use
  events on/after that period's `period_start`. Missing batch-quantity history
  defaults to 1. Assignment uses round-trip travel plus handling time and
  `linear_sum_assignment`; infeasible/unreachable pairs must never be selected.
- Storage feasibility checks maximum-stock mass, volume and fixed-order
  dimensions. JSON is UTF-8; timestamps are UTC ISO 8601; units are m/kg/s and
  sizes are `[length, width, height]`.
- `data/` is the 30-SKU/40-cell/305-day synthetic demo. B2 regression tests use
  the separate two-SKU `tests/fixtures/data/`; do not replace those fixtures.
- `warehouse_eval evaluate` treats **every immediate subdirectory of `--run` as
  a period**. Keep only valid `YYYY-MM-DD` weeks there; model files belong inside
  that week's `C/`, not at the `run/` root.
- `.gitignore` ignores new `run/*` outputs, although the current demo artifacts
  are tracked. Explicitly add generated outputs only when they are deliverables.

`requirements-dev.txt` includes NumPy, SciPy, scikit-learn, joblib, PySide6,
Matplotlib and pytest. There is no configured linter, type checker or CI suite.
