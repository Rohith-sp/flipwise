# Phase 3 status: done and remaining (8 Dec 2026)

Review on **16 Dec 2026**. Scope: PRD §18.2 (D66). Decisions and findings: `docs/decisions.md`.
Formulas, proofs and examiner questions: `docs/EVIDENCE.md`. Current state: `docs/HANDOFF.md`.

## Done

### Experiments (validation data only; results frozen 5 Dec, D73)

| Work | Result | Where |
|---|---|---|
| Long runs, parts 1–15 | All done | `scripts/run_part.sh`, HANDOFF |
| Headline vs `place_once` | Validation −146 kg CO2, crossed CI −282 to −30 (F28). Test −55 kg, CI −191 to +35, crosses 0. Misses +0.2 pp, inside the 1 pp allowance | `docs/validation/`, `docs/test_results/` |
| Statistics | Crossed bootstrap CI (D70), Holm-corrected p-values, Cohen's d_z | `paired.csv` |
| Screen ablation (P1 in practice) | Same kgCO2 and misses with the screen on or off; 2.5× fewer full re-scorings (F29) | `docs/win_lose/` |
| Load scaling, Big-O | Every policy O(n) in waiting jobs (slope 0.96–1.03); `decision_flip` does about half the work of `fixed_savings`/`periodic` (F30, D73) | `docs/scaling/`, fig7 |
| Region scaling, 3 → 5 sites | Cost grows at most linearly in sites; ranking unchanged (F31, D67) | `docs/scaling/region_summary.csv`, fig8 |
| Win/lose table | 55 rows: ties with `place_once` everywhere, never a loss; wins under heavy load (F32) | `docs/win_lose/win_lose.md` |
| Five sites, full compare (F35) | No ML: `decision_flip` −25 kg vs `place_once` (tie), −43 kg vs `fcfs`, half the re-scores. With ML (F36): `decision_flip` lowest of all policies, −91 kg (−2.7 %) vs `place_once`, 5.4× fewer re-scores than `fixed_savings`. Heavy load (F37): −1,452 kg (−7.3 %) vs `fcfs`, tie with `place_once`. Heavy load with ML (F38): `decision_flip` lowest of 5, −738 kg (−3.7 %) vs `fcfs`, 6× fewer re-scores, but ML adds 3–6 % carbon at heavy load. Ablation (F39): X10 runtimes cause that rise; X11 forecasts alone give the lowest heavy-load carbon, `decision_flip` −1,640 kg (−8.3 %) vs `fcfs`, 3.7× fewer re-scores | `docs/regions5/` |
| Figures | fig1–5, 7, 8 | `docs/figures/` |
| Power bracket | kgCO2 reported as measured-to-nameplate range (D58, F25) | `docs/power_bracket/` |

### Machine learning

| Model | What it does | Result |
|---|---|---|
| X10 (D68, F27) | Gradient-boosted runtime quantiles in place of per-user tables | Narrower intervals (4.74 h vs 5.44 h), coverage 0.840 vs 0.866. In the scheduler, raises carbon at heavy load by 684–1,125 kg (F39) |
| X11 (D77, F34) | Learned Indian carbon forecaster (linear quantile regression) in place of borrowed British error paths | Validation MAE 26.5 g/kWh vs 99.9 for synthetic (about 4× better); only slightly better than "same slot yesterday" (27.4). In the scheduler, lowers carbon for every carbon-aware policy at heavy load by 188–413 kg (F39). Optional; default unchanged |

### Proofs and documentation

- `docs/EVIDENCE.md`: every formula with derivation, Lemmas 1–2, Theorem 2 (P1: the screen never changes a decision, under A1–A4), Theorems 4–5 (cost), threats to validity, 15 examiner questions.
- PRD v0.9.14, decisions D66–D79, findings F25–F40.

### Product: tool and service (D76)

- `flipwise evaluate`: an operator runs every policy on their own sites, jobs and carbon CSVs and gets a recommendation. Example in `examples/byod/` (`decision_flip` 293.9 kg vs `place_once` 301.4 and `fcfs` 346.9).
- `flipwise wizard` (D79): interactive version for any operator: their job log in any CSV layout, carbon from their own file, built-in Indian grids or the GB API, datacentres asked one by one; results with a plain-language analysis (`analysis.md`).
- `flipwise advise-serve`: HTTP advisor a scheduler can call for "where and when should this job run".

### Engineering

- Live demo on 5 sites (D69); DT3-K: datacentres as k3s pods, passes on one laptop with k3d (D72, F33). On real data, five sites with ML: byte-identical to in-process (F40; 49 s vs 138 s).
- HTTP hardening: JSON-only POST, 1 MiB cap, no cross-origin POST, bounded inputs (D74).
- Faster profile building, byte-identical outputs, 4–9 % less wall time (D75).
- 375 tests pass; CI (ruff, pytest, smoke) green on every push.

## Remaining

| # | Work | When | Who | Notes |
|---|---|---|---|---|
| 1 | Demo polish: "why this job moved" panel, one guided tour | done 8 Dec | — | Click through once in a browser before the review |
| 2 | Rehearse the demo twice, record a backup video | 9–13 Dec | team | Fallback if live or k3s fails |
| 3 | ~~Doc gaps G1–G5~~ | done 8 Dec | — | PRD 0.9.13–0.9.14; G2 clamped (D78) |
| 4 | Paper (IEEEtran) and EL report | 14 Dec | team | Stage D |
| 5 | Slides and number check against `docs/` tables | 15 Dec | team | Stage D |
| 6 | Multi-laptop k3s run | optional | Stavan | One-laptop k3d already passes |
| 7 | X13 | only if time | — | X12 out of scope |
| 8 | WP6 second look at test data | only with guide approval | — | Never re-run `--split test` |

Open blockers: B1 (mentor confirms scope), B2 (NESO redistribution terms), B3 (CPU power per core still assumed).

## What to say at the review

**Claim:** `decision_flip` matches the best carbon-aware scheduler on emissions, with 2–6× less
scheduling work and a proof (P1) that skipping work never changes a decision. That makes it a
practical option for a production scheduler.

Evidence:
- Never worse: ties or wins against the best baseline in all 55 win/lose cells (F32) and runs A–D (F35–F38).
- Work: about half the full re-scores of `fixed_savings`/`periodic` without ML, 5–6× fewer with ML; 3–8× fewer moves.
- Against `fcfs` under heavy load: −8.3 % (X11 forecasts, F39), −7.3 % (no ML, F37), −3.7 % (both ML parts, F38); lower in 4 of 4 replicates each time.
- With ML it has the lowest carbon of every policy, at light (F36) and heavy load (F38).
- Misses stay within 1 pp of `place_once`.

Do not claim:
- That it beats `place_once` on carbon: every gap is a tie (−25 to −174 kg; intervals cross 0). On test: −55 kg, not significant.
- That ML lowers carbon in general: X11 forecasts lower it, X10 runtimes raise it at heavy load (F39). The X11-only setting was chosen on validation, so its gain is optimistic.
- Proof at real scale: everything is simulated; heavy-load runs have 4 replicates.

Results were frozen before seeing test data; thresholds were never tuned on test or on these runs.
