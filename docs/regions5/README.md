# Five sites: full comparison, without and with ML (7–8 Dec 2026)

Five datacentres (`configs/regions5.yaml`: Delhi NCR, Mumbai, Chennai, Kolkata, Hyderabad; D67).
Validation split only (trace days 25–46, carbon 1 Jul – 31 Aug 2023). The test split is never run
(PRD §14.3). Thresholds are as frozen in D47/D73; nothing was tuned on these runs.
Statistics: paired against `place_once`, crossed bootstrap 95 % CI (D70), Holm-corrected p-values.
kgCO2 uses `power_mode: measured`, so the values are not comparable with the nameplate tables in
`docs/validation/`.

| Run | Config | Load (sampling) | Replicates | Policies | Status |
|---|---|---|---|---|---|
| A, no ML | `configs/regions5.yaml` | 0.1 | 12 | all 7 | done (F35) |
| B, ML (X10 runtimes + X11 forecasts) | `configs/regions5_ml.yaml` | 0.1 | 12 | all 7 | done (F36) |
| C, heavy load, no ML | `configs/regions5.yaml`, `splits.validation.sampling=0.5` | 0.5 | 4 | 5 | done (F37) |
| D, heavy load, ML | `configs/regions5_ml.yaml`, `splits.validation.sampling=0.5` | 0.5 | 4 | 5 | done (F38) |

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

## B: five sites with ML, X10 runtimes + X11 forecasts (`results/compare_43a5fc0de955`)

| Policy | kgCO2 with ML | kgCO2 no ML (A) | ML effect | Misses % | Full re-scores | Moves |
|---|---|---|---|---|---|---|
| **decision_flip** | **3,219** | 3,265 | **−46** | 4.9 | **7,720** | **568** |
| fixed_savings | 3,265 | 3,241 | +24 | 4.9 | 41,862 | 1,768 |
| periodic | 3,276 | 3,233 | +43 | 4.8 | 42,291 | 2,934 |
| pred_error | 3,281 | 3,288 | −7 | 4.9 | 6,503 | 1,045 |
| pig (reference) | 3,289 | 3,289 | 0 | 2.6 | 0 | 0 |
| fcfs | 3,306 | 3,307 | −1 | 2.2 | 0 | 0 |
| place_once | 3,309 | 3,290 | +19 | 4.7 | 0 | 0 |

- With ML, `decision_flip` has the **lowest carbon of every policy**, `pig` included.
- vs `place_once`: −91 kg (−2.7 %), crossed CI −224 to +19, Holm p 0.15; lower in 9 of 12 replicates. Not significant at 95 %, but the strongest result of the study.
- vs `fcfs`: −88 kg, lower in 9 of 12 replicates.
- vs `fixed_savings` and `periodic`: 46–58 kg lower, with 5.4× fewer full re-scores and 3–5× fewer moves.
- ML helps only the policy that decides *whether* to re-plan: `decision_flip` gains 46 kg, while `periodic`, `fixed_savings` and `place_once` lose 19–43 kg. A likely reason: X11's narrower, less biased forecast intervals make the flip test fire only on real gains, while blind re-planning chases forecast changes.
- Cost: misses rise about 0.5 pp for every re-planning policy with ML (X10's narrower runtime intervals); `decision_flip` vs `place_once` misses +0.1 pp (CI −0.1 to +0.6), inside the 1 pp allowance.
- Not tuned: same frozen thresholds; X10 and X11 were fitted on their fit periods only (D68, D77); validation only.

## C: five sites, heavy load (sampling 0.5, about 34,900 jobs per run), no ML (`results/compare_83db4862c14c`)

| Policy | kgCO2 | Misses % | Full re-scores | Moves |
|---|---|---|---|---|
| periodic | 18,352 | 5.3 | 200,642 | 29,755 |
| place_once | 18,359 | 5.2 | 0 | 0 |
| **decision_flip** | **18,407** | 5.3 | **91,393** | **9,031** |
| fixed_savings | 18,594 | 5.1 | 202,399 | 26,804 |
| fcfs | 19,859 | 2.2 | 0 | 0 |

- vs `fcfs`: **−1,452 kg (−7.3 %)**, lower in 4 of 4 replicates (the `fcfs` − `place_once` interval, 1,310 to 1,655 kg, excludes 0).
- vs `fixed_savings`: −187 kg (−1.0 %), lower in 3 of 4, with 2.2× fewer full re-scores.
- vs `place_once`: +48 kg (+0.26 %), replicate CI −98 to +178: a tie. vs `periodic`: +56 kg, a tie, at 2.2× fewer re-scores and 3.3× fewer moves.
- This does **not** repeat the three-site load-sweep gain at sampling 0.5 (−450 kg vs `place_once`, F32). Both rest on few replicates (2 there, 4 here), so neither is firm; the crossed CI needs more replicates than 4 (blank in `C_heavy_paired.csv`).
- Reading: under heavy load, any carbon-aware placement beats first-come-first-served by about 7 %, and `decision_flip` matches the best re-planner with about half its work.

## D: five sites, heavy load (sampling 0.5), with ML (`results/compare_19448f1ed4c9`)

| Policy | kgCO2 with ML | kgCO2 no ML (C) | ML effect | Misses % | Full re-scores | Moves |
|---|---|---|---|---|---|---|
| **decision_flip** | **19,084** | 18,407 | +677 | 5.3 | **33,357** | **1,170** |
| fixed_savings | 19,138 | 18,594 | +544 | 5.4 | 195,210 | 5,338 |
| place_once | 19,258 | 18,359 | +899 | 5.3 | 0 | 0 |
| periodic | 19,449 | 18,352 | +1,098 | 5.4 | 204,185 | 9,290 |
| fcfs | 19,822 | 19,859 | −37 | 2.2 | 0 | 0 |

- With ML, `decision_flip` has the lowest carbon of the five policies, as in B (light load).
- vs `fcfs`: **−738 kg (−3.7 %)**, lower in 4 of 4 replicates.
- vs `periodic`: −366 kg (−1.9 %), lower in 3 of 4. vs `place_once`: −174 kg (−0.9 %), replicate CI −663 to +314, lower in 2 of 4: a tie. vs `fixed_savings`: −54 kg, a tie.
- Work: about 6× fewer full re-scores than `fixed_savings` and `periodic`, and 4.6–8× fewer moves.
- **But ML raises carbon under heavy load.** Every carbon-aware policy emits 3–6 % more than without ML (C): +544 to +1,098 kg. `fcfs` does not use forecasts and is unchanged (−37 kg). So the lowest absolute carbon at sampling 0.5 is still without ML (`periodic` 18,352, `place_once` 18,359).
- Not known yet: whether X10 (runtimes) or X11 (forecasts) causes the rise. Separating them needs two more runs (X10 only, X11 only).
- Misses: `decision_flip` vs `place_once` −0.03 pp, a tie.
- Not tuned: same frozen thresholds; validation only. Tables: `D_heavy_ml_means.csv`, `D_heavy_ml_paired.csv`.

## Summary of A–D

| Load | ML | `decision_flip` rank (of policies run) | vs `place_once` | vs `fcfs` |
|---|---|---|---|---|
| light (0.1) | no (A) | 3rd of 7 | −25 kg, tie | −43 kg |
| light (0.1) | yes (B) | **1st of 7** | −91 kg (−2.7 %), 9/12 | −88 kg |
| heavy (0.5) | no (C) | 3rd of 5 | +48 kg, tie | **−1,452 kg (−7.3 %)** |
| heavy (0.5) | yes (D) | **1st of 5** | −174 kg, tie | −738 kg (−3.7 %) |

ML makes `decision_flip` the best policy at both loads. At light load ML also lowers its absolute carbon (−46 kg);
at heavy load it raises every carbon-aware policy's carbon by 3–6 %.
