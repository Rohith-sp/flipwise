# Scaling study (RQ4, WP3)

Policies are compared by how their deterministic operation counts grow, not by CPU seconds (D71, D73): CPU time depends on the machine, the counts do not.

| File | What | From |
|---|---|---|
| `load_summary.csv` | Per sampling level (0.05–1.0) and policy: mean over 2 validation replicates, incl. `mean_waiting_jobs`, `ops_profile_builds`, `ops_start_queries` | `results/sweep_efd29f10558e` (0.05–0.5, parts 11–13) + `results/sweep_f2b0b80aff12` (1.0, parts 14–15) |
| `region_summary.csv` | 3 vs 5 sites, sampling 0.1, mean over 2 validation replicates | `results/compare_f0af46e3e7b5` (3 sites, part 9), `results/compare_b3651dc10c12` (5 sites, part 10) |

Findings: F30 (load, every policy O(n), `decision_flip` about half the work of `fixed_savings`/`periodic`), F31 (sites, at most linear). Figures: `docs/figures/fig7_load_scaling`, `fig8_region_scaling`.

    uv run python scripts/make_figures.py --out docs/figures --scaling docs/scaling/load_summary.csv --regions docs/scaling/region_summary.csv
