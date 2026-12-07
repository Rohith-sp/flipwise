# X11: learned Indian carbon forecasts (PRD §6.2.5, D77, F34)

X11 is an optional forecast source in place of the synthetic vintages of PRD §6.2.4 (Indian truth
plus British forecast-error paths). Switch it on with `scenario.forecast_model: x11`
(`configs/x11.yaml`); without the key every output stays byte-identical. Code: `src/flipwise/carbon_ml.py`.

## Model

- **Information at capture `v` only.** Truth of IST day `d` becomes known at 06:00 IST on `d + 1`
  (the PSP report behind the constructed truth comes out the next morning, PRD §6.2.2). Using
  earlier slots of the same day would leak that day's fuel mix into its later slots.
- **Features for slot `k`:** the same slot on the last published day and the day before, the same
  slot a week before `k`, the same slot averaged over the last 7 published days, the last
  published day's mean, two harmonics of the slot of day, a weekend flag, and the gap in days
  (1 to 4) between the last published day and `k`. No outside weather data; weather acts through
  the intensity history.
- **Two candidates, same features, per region, q05/q50/q95:** (a) linear quantile regression,
  pinball loss, iteratively reweighted least squares in numpy; (b) scikit-learn
  `HistGradientBoostingRegressor(loss="quantile")`, 200 iterations, `random_state=0`.
- **Fit:** truth slots 13 Mar – 30 Jun 2023 only (PRD §14.3). **Choice:** validation, 1 Jul –
  31 Aug 2023. The test period is never read.
- **Output:** `data/processed/carbon_forecast_x11.csv`, a change-log in the `carbon_forecast.csv`
  schema (q50 as the forecast, `source = x11-linear`) on the same captures and windows, rounded to
  4 decimals, with a manifest (`carbon_forecast_x11.json`: input checksums, fit window,
  coefficients, file SHA-256). Intervals come from the §6.8 residual model refitted on the X11
  vintages over the calibration period (`carbon_residuals_x11.json`), so the planner, screen and
  policies are unchanged.

## Forecast accuracy on validation

`uv run python scripts/eval_x11.py --config configs/base.yaml --out docs/x11` (about 1 min).
776,310 points (validation captures × slots in their 48 h window inside the validation period ×
NR, WR, SR). `x11_*` rows use the §6.8 interval the simulator uses; `*_own_q` rows use the
model's own q05 and q95. Pinball is the mean over q05, q50, q95 (g/kWh).

| Source | MAE g/kWh | MAPE % | Bias | Pinball | 90 % coverage | Width |
|---|---|---|---|---|---|---|
| Synthetic (§6.2.4) | 99.9 | 16.1 | −20.7 | 26.8 | 91.8 % | 480 |
| Seasonal naive (same slot, last published day) | 27.4 | 4.4 | −2.0 | 7.2 | 88.1 % | 111 |
| X11 trees | 38.7 | 6.4 | +19.1 | 14.0 | 38.6 % | 44 |
| X11 trees, own quantiles | 38.7 | 6.4 | +19.1 | 12.7 | 50.9 % | 57 |
| **X11 linear (chosen)** | **26.5** | **4.3** | +6.2 | **6.8** | 88.1 % | 100 |
| X11 linear, own quantiles | 26.5 | 4.3 | +6.2 | 7.0 | 90.3 % | 118 |

By lead (MAE, g/kWh): 0–6 h: linear 22.2, naive 21.5, synthetic 70.9; 6–12 h: 23.5, 23.6, 95.3;
12–24 h: 25.9, 27.0, 102.5; 24–48 h: 28.6, 30.0, 107.1. Per region and per lead:
`by_region.csv`, `by_lead.csv`; overall: `overall.csv`.

Reading:

1. Linear beats trees on every measure. Trees cannot extrapolate past the training range, and
   July–August (monsoon: more hydro and wind) sits below the March–June level, so they are biased
   (+19 g/kWh) and their intervals cover 39 %.
2. Linear X11 beats the synthetic forecasts by about 4× on MAE: the borrowed British errors are much
   larger than what a simple Indian day-ahead model makes on this (constructed) truth.
3. Linear X11 is only slightly better than seasonal naive (−3 % MAE, −5 % pinball): most of the skill
   is "tomorrow looks like today". Its interval is 10 % narrower at the same coverage.
4. WR has a +14 g/kWh bias on validation; per-region coverage 85–91 % against a nominal 90 %.
