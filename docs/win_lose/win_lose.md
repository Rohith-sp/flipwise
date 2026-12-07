# Where decision-flip wins and loses (validation only)

Built by `scripts/win_lose_table.py` from finished sweeps; verdict rules are in its docstring (crossed bootstrap, D70; miss allowance 1 pp, PRD §14.5).

## screen

| Cell | Rival | ΔkgCO2 | 95 % CI (crossed) | Miss gap (pp) | Re-scorings ratio | Verdict |
|---|---|---|---|---|---|---|
| screen=True | place_once | -13 | -75 to 45 | 0.09 | n/a | **tie** |
| screen=False | place_once | -13 | -75 to 45 | 0.09 | n/a | **tie** |

## width

| Cell | Rival | ΔkgCO2 | 95 % CI (crossed) | Miss gap (pp) | Re-scorings ratio | Verdict |
|---|---|---|---|---|---|---|
| width=full | place_once | -13 | -75 to 45 | 0.09 | n/a | **tie** |
| width=no_wait | place_once | -15 | -78 to 76 | -0.02 | n/a | **tie** |
| width=carbon_only | place_once | -24 | -81 to 29 | 0.18 | n/a | **tie** |

## slack_base

| Cell | Rival | ΔkgCO2 | 95 % CI (crossed) | Miss gap (pp) | Re-scorings ratio | Verdict |
|---|---|---|---|---|---|---|
| slack_base_s=3600 | fixed_savings | 1 | -36 to 40 | -0.11 | 0.39 | **tie** |
| slack_base_s=3600 | place_once | -6 | -55 to 51 | -0.03 | n/a | **tie** |
| slack_base_s=14400 | fixed_savings | -2 | -99 to 91 | -0.09 | 0.42 | **tie** |
| slack_base_s=14400 | place_once | -13 | -75 to 45 | 0.09 | n/a | **tie** |
| slack_base_s=86400 | fixed_savings | -32 | -104 to 20 | 0.11 | 0.80 | **tie** |
| slack_base_s=86400 | place_once | -6 | -81 to 98 | 0.31 | n/a | **tie** |

## k_slack

| Cell | Rival | ΔkgCO2 | 95 % CI (crossed) | Miss gap (pp) | Re-scorings ratio | Verdict |
|---|---|---|---|---|---|---|
| k_slack=1.5 | fixed_savings | 5 | -65 to 70 | -0.15 | 0.39 | **tie** |
| k_slack=1.5 | place_once | 6 | -38 to 57 | 0.08 | n/a | **tie** |
| k_slack=2.0 | fixed_savings | -2 | -99 to 91 | -0.09 | 0.42 | **tie** |
| k_slack=2.0 | place_once | -13 | -75 to 45 | 0.09 | n/a | **tie** |
| k_slack=4.0 | fixed_savings | -55 | -155 to 13 | -0.19 | 0.64 | **tie** |
| k_slack=4.0 | place_once | -18 | -49 to 19 | -0.06 | n/a | **tie** |

## rho

| Cell | Rival | ΔkgCO2 | 95 % CI (crossed) | Miss gap (pp) | Re-scorings ratio | Verdict |
|---|---|---|---|---|---|---|
| rho=0.4 | fcfs | -423 | -748 to -197 | 2.51 | n/a | **loses** |
| rho=0.4 | fixed_savings | -13 | -57 to 13 | -0.03 | 0.35 | **tie** |
| rho=0.4 | periodic | -24 | -88 to 28 | 0.20 | 0.37 | **tie** |
| rho=0.4 | place_once | -35 | -73 to 6 | 0.10 | n/a | **tie** |
| rho=0.4 | pred_error | -55 | -128 to -5 | 0.00 | 0.94 | **wins** |
| rho=0.7 | fcfs | -66 | -128 to -3 | 2.11 | n/a | **loses** |
| rho=0.7 | fixed_savings | -2 | -99 to 91 | -0.09 | 0.42 | **tie** |
| rho=0.7 | periodic | -13 | -67 to 47 | 0.02 | 0.45 | **tie** |
| rho=0.7 | place_once | -13 | -75 to 45 | 0.09 | n/a | **tie** |
| rho=0.7 | pred_error | -5 | -89 to 69 | 0.03 | 1.08 | **tie** |
| rho=0.9 | fcfs | -8 | -123 to 98 | 1.07 | n/a | **loses** |
| rho=0.9 | fixed_savings | -31 | -183 to 67 | -0.41 | 0.48 | **tie** |
| rho=0.9 | periodic | 34 | -74 to 96 | 0.07 | 0.51 | **tie** |
| rho=0.9 | place_once | 9 | -70 to 113 | -0.04 | n/a | **tie** |
| rho=0.9 | pred_error | -17 | -107 to 67 | -0.21 | 1.08 | **tie** |

## interval_scale

| Cell | Rival | ΔkgCO2 | 95 % CI (crossed) | Miss gap (pp) | Re-scorings ratio | Verdict |
|---|---|---|---|---|---|---|
| interval_scale=0.5 | fixed_savings | -32 | -192 to 53 | -0.10 | 0.43 | **tie** |
| interval_scale=0.5 | place_once | -43 | -130 to 11 | 0.07 | n/a | **tie** |
| interval_scale=1.0 | fixed_savings | -2 | -99 to 91 | -0.09 | 0.42 | **tie** |
| interval_scale=1.0 | place_once | -13 | -75 to 45 | 0.09 | n/a | **tie** |
| interval_scale=2.0 | fixed_savings | -18 | -115 to 47 | -0.12 | 0.40 | **tie** |
| interval_scale=2.0 | place_once | -29 | -76 to 19 | 0.06 | n/a | **tie** |

## runtime_model

| Cell | Rival | ΔkgCO2 | 95 % CI (crossed) | Miss gap (pp) | Re-scorings ratio | Verdict |
|---|---|---|---|---|---|---|
| runtime_model=table | fixed_savings | -2 | -99 to 91 | -0.09 | 0.42 | **tie** |
| runtime_model=table | place_once | -13 | -75 to 45 | 0.09 | n/a | **tie** |
| runtime_model=x10 | fixed_savings | -20 | -68 to 49 | -0.12 | 0.41 | **tie** |
| runtime_model=x10 | place_once | 4 | -69 to 99 | 0.02 | n/a | **tie** |

## load

| Cell | Rival | ΔkgCO2 | 95 % CI (crossed) | Miss gap (pp) | Re-scorings ratio | Verdict |
|---|---|---|---|---|---|---|
| sampling=0.05 | fixed_savings | -63 | -155 to 29 (replicate) | 0.01 | 0.39 | **tie** |
| sampling=0.05 | periodic | 94 | 18 to 170 (replicate) | 0.48 | 0.41 | **loses** |
| sampling=0.05 | place_once | 23 | -161 to 208 (replicate) | 0.61 | n/a | **tie** |
| sampling=0.1 | fixed_savings | -74 | -198 to 49 (replicate) | -0.14 | 0.39 | **tie** |
| sampling=0.1 | periodic | -39 | -140 to 62 (replicate) | -0.54 | 0.40 | **tie** |
| sampling=0.1 | place_once | 2 | -21 to 24 (replicate) | -0.40 | n/a | **tie** |
| sampling=0.25 | fixed_savings | -153 | -239 to -68 (replicate) | 0.15 | 0.41 | **wins** |
| sampling=0.25 | periodic | -155 | -219 to -92 (replicate) | 0.27 | 0.42 | **wins** |
| sampling=0.25 | place_once | -34 | -54 to -15 (replicate) | 0.38 | n/a | **wins** |
| sampling=0.5 | fixed_savings | -47 | -144 to 50 (replicate) | 0.06 | 0.41 | **tie** |
| sampling=0.5 | periodic | -12 | -56 to 32 (replicate) | 0.05 | 0.42 | **tie** |
| sampling=0.5 | place_once | -450 | -473 to -428 (replicate) | 0.03 | n/a | **wins** |

## load_full

| Cell | Rival | ΔkgCO2 | 95 % CI (crossed) | Miss gap (pp) | Re-scorings ratio | Verdict |
|---|---|---|---|---|---|---|
| sampling=1.0 | place_once | -316 | -581 to -51 (replicate) | -0.25 | n/a | **wins** |

**Helps against `place_once` when:** load: sampling=0.25; load: sampling=0.5; load_full: sampling=1.0.

**Loses against `place_once` when:** no cell.

