# Five sites: full comparison, without and with ML (7 Dec 2026)

Five datacentres (`configs/regions5.yaml`: Delhi NCR, Mumbai, Chennai, Kolkata, Hyderabad; D67).
Validation split only (trace days 25–46, carbon 1 Jul – 31 Aug 2023). The test split is never run
(PRD §14.3). Thresholds are as frozen in D47/D73; nothing was tuned on these runs.
Statistics: paired against `place_once`, crossed bootstrap 95 % CI (D70), Holm-corrected p-values.
kgCO2 uses `power_mode: measured`, so the values are not comparable with the nameplate tables in
`docs/validation/`.

| Run | Config | Load (sampling) | Replicates | Policies | Status |
|---|---|---|---|---|---|
| A, no ML | `configs/regions5.yaml` | 0.1 | 12 | all 7 | done (F35) |
| B, ML (X10 runtimes + X11 forecasts) | `configs/regions5_ml.yaml` | 0.1 | 12 | all 7 | running |
| C, heavy load, no ML | `configs/regions5.yaml`, `splits.validation.sampling=0.5` | 0.5 | 4 | 5 | queued |

## A: five sites, no ML (`results/compare_371f21ae0f97`)

| Policy | kgCO2 | Misses % | Full re-scores | Moves |
|---|---|---|---|---|
| periodic | 3,233 | 4.2 | 37,352 | 6,759 |
| fixed_savings | 3,241 | 4.4 | 40,237 | 6,427 |
| **decision_flip** | **3,265** | 4.4 | **18,753** | **2,398** |
| pred_error | 3,288 | 4.4 | 15,900 | 4,991 |
| pig (reference, greedy; not a bound, D10) | 3,289 | 2.6 | 0 | 0 |
| place_once | 3,290 | 4.4 | 0 | 0 |
| fcfs | 3,307 | 2.4 | 0 | 0 |

- `decision_flip` vs `place_once`: −25 kg, CI −111 to +39 (tie); lower in 6 of 12 replicates.
- `decision_flip` vs `fcfs`: −43 kg, lower in 10 of 12 replicates.
- `periodic` and `fixed_savings` are 24–32 kg lower than `decision_flip` (within noise) at about 2× the full re-scores and 2.7× the moves.
- Same picture as three sites: equal carbon within noise, about half the work. Tables: `A_noml_means.csv`, `A_noml_paired.csv`.
