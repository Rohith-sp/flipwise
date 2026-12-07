"""X11 learned Indian carbon-intensity forecaster (PRD §4.2 X11, §6.2.5, D77).

An optional forecast source in place of the synthetic vintages of PRD §6.2.4 (Indian truth plus
borrowed British error paths). For capture `v` and slot `k` it predicts the q05, q50 and q95 of
`A(r, k)` from Indian truth that was published by `v`, the slot of the day, the weekday and the
gap in days to the last published day. No outside weather data: weather reaches the model only
through the intensity history it leaves (solar by time of day, wind and demand by recent days).

Publication rule (the information boundary, PRD §8.7): the constructed truth of an IST day uses
that day's PSP report, issued the next morning, so day `d` becomes known at 06:00 IST on `d + 1`
(`PUBLISH_DELAY_S` after the IST day ends). Using slots of the current day would leak that day's
fuel mix into its later slots.

Output is a change-log in the exact `carbon_forecast.csv` schema (PRD §6.7) with the q50 as the
forecast, on the same captures and windows as `capture_coverage.csv`, so `ForecastStore`, the
residual model of §6.8 (fitted on these vintages over the calibration period) and every policy
consume it unchanged. Two model families are kept: a linear quantile regression fitted by
iteratively reweighted least squares (numpy only) and gradient-boosted quantile trees
(scikit-learn, imported lazily like X10). `X11_FAMILY` is the one chosen on validation.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from flipwise.errors import CarbonDataError, ConfigError
from flipwise.models import SLOT_S
from flipwise.trace import sha256_file

MODEL_VERSION = "x11-1"
IST_OFFSET_S = 19800
DAY_S = 86400
SLOTS_PER_DAY = DAY_S // SLOT_S
PUBLISH_DELAY_S = 6 * 3600  # day d known at 06:00 IST on d + 1 (PSP report, PRD §6.2.2)
MAX_GAP_DAYS = 4  # a 48 h window seen just before 06:00 IST reaches 4 days past the last known
HISTORY_DAYS = 7
QUANTILES = (0.05, 0.5, 0.95)
FAMILIES = ("linear", "hgb")
X11_FAMILY = "linear"  # chosen on validation (docs/x11/README.md, D77)
ROUND_DECIMALS = 4  # forecasts are rounded so BLAS-level float noise cannot change the file
IRLS_ITERS = 200
HGB_MAX_ITER = 200
FEATURE_NAMES = (
    "same_slot_last_day", "same_slot_day_before", "same_slot_week_ago", "same_slot_mean_7d",
    "last_day_mean", "sin_day", "cos_day", "sin_half_day", "cos_half_day", "weekend", "gap_days",
)  # fmt: skip


def ist_day(slot_utc: np.ndarray | int) -> np.ndarray:
    return (np.asarray(slot_utc, dtype=np.int64) + IST_OFFSET_S) // DAY_S


def slot_of_day(slot_utc: np.ndarray | int) -> np.ndarray:
    return ((np.asarray(slot_utc, dtype=np.int64) + IST_OFFSET_S) % DAY_S) // SLOT_S


def last_published_day(capture_utc: np.ndarray | int) -> np.ndarray:
    """Last IST day whose truth is known at `capture_utc` (06:00 IST on the next day)."""
    v = np.asarray(capture_utc, dtype=np.int64)
    return (v + IST_OFFSET_S - PUBLISH_DELAY_S) // DAY_S - 1


class TruthGrid:
    """`A(r, k)` as one `(days, 48)` array per region, NaN where a slot has no truth."""

    def __init__(self, truth: pd.DataFrame):
        if truth.empty:
            raise CarbonDataError("x11: no truth")
        days = ist_day(truth["slot_utc"].to_numpy())
        self.day0 = int(days.min())
        self.n_days = int(days.max()) - self.day0 + 1
        self.regions = sorted(int(r) for r in truth["region_id"].unique())
        self.a: dict[int, np.ndarray] = {}
        for r in self.regions:
            t = truth[truth["region_id"] == r]
            grid = np.full((self.n_days, SLOTS_PER_DAY), np.nan)
            grid[ist_day(t["slot_utc"].to_numpy()) - self.day0, slot_of_day(t["slot_utc"])] = t[
                "truth_g_per_kwh"
            ].to_numpy(dtype=float)
            self.a[r] = grid

    def at(self, region_id: int, day: np.ndarray, sod: np.ndarray) -> np.ndarray:
        """Truth for absolute IST days and slots of day; NaN outside the grid."""
        i = np.asarray(day, dtype=np.int64) - self.day0
        ok = (i >= 0) & (i < self.n_days)
        out = np.full(i.shape, np.nan)
        out[ok] = self.a[region_id][i[ok], np.asarray(sod)[ok]]
        return out

    def day_mean(self, region_id: int, day: np.ndarray) -> np.ndarray:
        i = np.asarray(day, dtype=np.int64) - self.day0
        ok = (i >= 0) & (i < self.n_days)
        out = np.full(i.shape, np.nan)
        out[ok] = self.a[region_id][i[ok]].mean(axis=1)  # NaN if the day is incomplete
        return out


def features(grid: TruthGrid, region_id: int, day: np.ndarray, sod: np.ndarray,
             gap: np.ndarray) -> np.ndarray:  # fmt: skip
    """Feature matrix for target IST `day`, slot of day `sod`, seen `gap` days after the last
    published day. Every lag is on day `day - gap` or earlier, or `day - 7` with `gap ≤ 4`."""
    day, sod, gap = (np.asarray(x, dtype=np.int64) for x in (day, sod, gap))
    known = day - gap
    same = [grid.at(region_id, known - j, sod) for j in range(HISTORY_DAYS)]
    angle = 2 * np.pi * sod / SLOTS_PER_DAY
    weekday = (day + 3) % 7  # IST day 0 is Thursday 1 Jan 1970; Monday is 0
    return np.column_stack(
        [
            same[0], same[1], grid.at(region_id, day - 7, sod), np.mean(same, axis=0),
            grid.day_mean(region_id, known), np.sin(angle), np.cos(angle), np.sin(2 * angle),
            np.cos(2 * angle), (weekday >= 5).astype(float), gap.astype(float),
        ]
    )  # fmt: skip


def _linear_design(x: np.ndarray) -> np.ndarray:
    """Intercept, the ten continuous features, and one-hot gaps 2..4 (gap 1 is the base)."""
    gap = x[:, -1]
    onehot = [(gap == g).astype(float) for g in range(2, MAX_GAP_DAYS + 1)]
    return np.column_stack([np.ones(len(x)), x[:, :-1], *onehot])


def fit_linear_quantile(x: np.ndarray, y: np.ndarray, tau: float) -> np.ndarray:
    """Minimise the pinball loss by iteratively reweighted least squares from the OLS start.

    Deterministic: no random start, a fixed iteration cap and a fixed floor on |residual|.
    """
    b = np.linalg.lstsq(x, y, rcond=None)[0]
    floor = 1e-3 * max(1.0, float(np.std(y)))
    for _ in range(IRLS_ITERS):
        r = y - x @ b
        w = np.where(r >= 0, tau, 1 - tau) / np.maximum(np.abs(r), floor)
        sw = np.sqrt(w)
        nb = np.linalg.lstsq(x * sw[:, None], y * sw, rcond=None)[0]
        done = np.max(np.abs(nb - b)) <= 1e-9 * (1 + np.max(np.abs(b)))
        b = nb
        if done:
            break
    return b


@dataclass(frozen=True)
class X11Model:
    family: str
    fit_window_s: tuple[int, int]
    coefficients: dict[int, np.ndarray]  # linear: region -> (len(QUANTILES), p)
    trees: dict[int, tuple]  # hgb: region -> one regressor per quantile

    def predict(self, grid: TruthGrid, region_id: int, day: np.ndarray, sod: np.ndarray,
                gap: np.ndarray) -> np.ndarray:  # fmt: skip
        """Shape (n, 3): q05, q50, q95, sorted so they never cross, floored at 0; NaN rows
        where a lag is missing."""
        x = features(grid, region_id, day, sod, gap)
        bad = np.isnan(x).any(axis=1)
        out = np.full((len(x), len(QUANTILES)), np.nan)
        if (~bad).any():
            xs = x[~bad]
            if self.family == "linear":
                q = _linear_design(xs) @ self.coefficients[region_id].T
            else:
                q = np.column_stack([m.predict(xs) for m in self.trees[region_id]])
            out[~bad] = np.maximum(0.0, np.sort(q, axis=1))
        return out

    def checksum(self) -> str:
        h = hashlib.sha256(f"{MODEL_VERSION}|{self.family}|{self.fit_window_s}".encode())
        for r in sorted(self.coefficients):
            h.update(np.round(self.coefficients[r], 9).tobytes())
        return h.hexdigest()


def training_rows(grid: TruthGrid, region_id: int, lo_s: int, hi_s: int):
    """Every target slot in `[lo_s, hi_s)` crossed with every gap 1..4, rows with a missing lag
    dropped. `grid` must hold truth before `hi_s` only."""
    slots = np.arange(lo_s - lo_s % SLOT_S, hi_s, SLOT_S, dtype=np.int64)
    slots = slots[slots >= lo_s]
    gaps = np.arange(1, MAX_GAP_DAYS + 1)
    k = np.repeat(slots, len(gaps))
    g = np.tile(gaps, len(slots))
    day, sod = ist_day(k), slot_of_day(k)
    x = features(grid, region_id, day, sod, g)
    y = grid.at(region_id, day, sod)
    ok = ~(np.isnan(x).any(axis=1) | np.isnan(y))
    return x[ok], y[ok]


def fit_x11(truth: pd.DataFrame, lo_s: int, hi_s: int, family: str = X11_FAMILY) -> X11Model:
    """Fit on truth slots in `[lo_s, hi_s)` only; later truth is dropped before anything else."""
    if family not in FAMILIES:
        raise ConfigError(f"x11 family: expected one of {FAMILIES}, got {family!r}")
    grid = TruthGrid(truth[truth["slot_utc"] < hi_s])
    coefs: dict[int, np.ndarray] = {}
    trees: dict[int, tuple] = {}
    if family == "hgb":
        try:
            from sklearn.ensemble import HistGradientBoostingRegressor
        except ImportError as e:
            raise ConfigError("x11 family hgb needs scikit-learn: uv sync --extra ml") from e
    for r in grid.regions:
        x, y = training_rows(grid, r, lo_s, hi_s)
        if len(y) < 100:
            raise CarbonDataError(f"x11: only {len(y)} training rows for region {r}")
        if family == "linear":
            d = _linear_design(x)
            coefs[r] = np.array([fit_linear_quantile(d, y, q) for q in QUANTILES])
        else:
            trees[r] = tuple(
                HistGradientBoostingRegressor(  # type: ignore[possibly-undefined]
                    loss="quantile", quantile=q, max_iter=HGB_MAX_ITER, early_stopping=False,
                    random_state=0,
                ).fit(x, y)
                for q in QUANTILES
            )  # fmt: skip
    return X11Model(family, (lo_s, hi_s), coefs, trees)


def seasonal_naive(grid: TruthGrid, region_id: int, day: np.ndarray, sod: np.ndarray,
                   gap: np.ndarray) -> np.ndarray:  # fmt: skip
    """Baseline: the same slot on the last published day."""
    return grid.at(region_id, np.asarray(day) - np.asarray(gap), sod)


def expand_captures(coverage: pd.DataFrame) -> pd.DataFrame:
    """One row per `(capture, slot)` in each capture's window, with the gap in days to the last
    published day: the points at which a vintage holds a value."""
    cov = coverage.sort_values("capture_utc", kind="stable")
    v = cov["capture_utc"].to_numpy(dtype=np.int64)
    first = cov["window_first_utc"].to_numpy(dtype=np.int64)
    first = first - first % SLOT_S
    last = cov["window_last_utc"].to_numpy(dtype=np.int64)
    n = np.maximum(0, (last - first) // SLOT_S + 1)
    cap = np.repeat(v, n)
    offset = np.arange(int(n.sum())) - np.repeat(np.cumsum(n) - n, n)
    slot = np.repeat(first, n) + offset * SLOT_S
    return pd.DataFrame(
        {"capture_utc": cap, "slot_utc": slot, "gap": ist_day(slot) - last_published_day(cap)}
    )


def point_forecasts(
    predict, grid: TruthGrid, regions: list[int], points: pd.DataFrame
) -> pd.DataFrame:
    """`predict(grid, r, day, sod, gap)` → values at every point, long format, NaN dropped.

    A slot on an already published day (gap < 1) takes its known truth; gaps beyond 4 have no
    forecast (the slot is unknown, PRD §6.2 missing-slot rule)."""
    slot = points["slot_utc"].to_numpy(dtype=np.int64)
    gap = points["gap"].to_numpy(dtype=np.int64)
    day, sod = ist_day(slot), slot_of_day(slot)
    parts = []
    for r in regions:
        val = np.full(len(points), np.nan)
        known = gap < 1
        val[known] = grid.at(r, day[known], sod[known])
        ahead = (gap >= 1) & (gap <= MAX_GAP_DAYS)
        if ahead.any():
            val[ahead] = np.asarray(predict(grid, r, day[ahead], sod[ahead], gap[ahead]))
        parts.append(
            pd.DataFrame(
                {
                    "region_id": r,
                    "slot_utc": slot,
                    "capture_utc": points["capture_utc"].to_numpy(),
                    "forecast_g_per_kwh": val,
                }
            )  # fmt: skip
        )
    out = pd.concat(parts, ignore_index=True)
    return out[out["forecast_g_per_kwh"].notna()].reset_index(drop=True)


def to_changelog(points: pd.DataFrame, source: str) -> pd.DataFrame:
    """Keep the first row of each `(region, slot)` and each row whose value changed: the
    change-log `ForecastStore` reads (PRD §6.7, R-ING-3)."""
    p = points.assign(forecast_g_per_kwh=points["forecast_g_per_kwh"].round(ROUND_DECIMALS))
    p = p.sort_values(["region_id", "slot_utc", "capture_utc"], kind="stable")
    same_key = (p["region_id"].diff() == 0) & (p["slot_utc"].diff() == 0)
    keep = ~(same_key & (p["forecast_g_per_kwh"].diff() == 0))
    out = p[keep].sort_values(["capture_utc", "region_id", "slot_utc"], kind="stable")
    return out.assign(source=source)[
        ["region_id", "slot_utc", "capture_utc", "forecast_g_per_kwh", "source"]
    ].reset_index(drop=True)


def build_x11_forecast(
    truth: pd.DataFrame, coverage: pd.DataFrame, lo_s: int, hi_s: int, family: str = X11_FAMILY
) -> tuple[pd.DataFrame, X11Model]:
    """Fit on `[lo_s, hi_s)`, then forecast every capture in `coverage` (q50 as the value)."""
    model = fit_x11(truth, lo_s, hi_s, family)
    grid = TruthGrid(truth)

    def q50(g: TruthGrid, r: int, day, sod, gap) -> np.ndarray:
        return model.predict(g, r, day, sod, gap)[:, 1]

    pts = point_forecasts(q50, grid, grid.regions, expand_captures(coverage))
    return to_changelog(pts, f"x11-{family}"), model


def _fit_window_s(cfg: dict) -> tuple[int, int]:
    """The residual-fit carbon period of PRD §14.3 (13 Mar – 30 Jun 2023), end exclusive."""
    lo, hi = (dt.date.fromisoformat(str(x)) for x in cfg["splits"]["residual_fit_carbon"])
    to_s = lambda d: int(dt.datetime(d.year, d.month, d.day, tzinfo=dt.UTC).timestamp())  # noqa: E731
    return to_s(lo), to_s(hi) + DAY_S


def ensure_x11_forecast(cfg: dict, root: Path = Path(".")) -> Path:
    """Path of the X11 forecast file, built and cached beside the data on first use.

    The cache is keyed by the truth and coverage files, the fit window, the family and the model
    version; the manifest beside it keeps the linear coefficients and the file's SHA-256 so a run
    can be reproduced and checked (R-SIM-1)."""
    data = cfg["data"]
    out = root / data.get("forecast_x11", "data/processed/carbon_forecast_x11.csv")
    manifest = out.with_suffix(".json")
    inputs = [root / data["truth"], root / data["coverage"]]
    lo_s, hi_s = _fit_window_s(cfg)
    key = hashlib.sha256(
        json.dumps(
            {"inputs": [sha256_file(p) for p in inputs], "window": [lo_s, hi_s],
             "family": X11_FAMILY, "version": MODEL_VERSION, "delay_s": PUBLISH_DELAY_S},
            sort_keys=True,
        ).encode()
    ).hexdigest()  # fmt: skip
    if out.exists() and manifest.exists():
        saved = json.loads(manifest.read_text())
        if saved.get("key") == key and saved.get("sha256") == sha256_file(out):
            return out
    forecast, model = build_x11_forecast(
        pd.read_csv(inputs[0]), pd.read_csv(inputs[1]), lo_s, hi_s, X11_FAMILY
    )
    forecast.to_csv(out, index=False)
    manifest.write_text(
        json.dumps(
            {"key": key, "sha256": sha256_file(out), "family": X11_FAMILY,
             "version": MODEL_VERSION, "fit_window_s": [lo_s, hi_s],
             "publish_delay_s": PUBLISH_DELAY_S, "quantiles": list(QUANTILES),
             "features": list(FEATURE_NAMES), "model_checksum": model.checksum(),
             "coefficients": {str(r): np.round(c, 9).tolist()
                              for r, c in sorted(model.coefficients.items())},
             "rows": len(forecast)},
            sort_keys=True, indent=1,
        ) + "\n"
    )  # fmt: skip
    return out
