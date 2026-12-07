"""Evaluate X11 learned carbon forecasts on the validation period (PRD §6.2.5, §14.3, D77).

Compares, at every (capture, slot, region) of a validation capture whose slot lies in the
validation period: the synthetic vintages of §6.2.4, a seasonal-naive forecast (same slot on the
last published day), and the two X11 families (linear quantile regression, gradient-boosted
quantile trees). Every source gets the §6.8 interval `[max(0, F + e05(b)), F + e95(b)]` from its own
calibration residuals (13 Mar – 30 Jun 2023), per region and lead bucket; the X11 families also
report their own q05–q95. Never reads the test period.

    uv run python scripts/eval_x11.py --config configs/base.yaml --out docs/x11
"""

from __future__ import annotations

import argparse
import datetime as dt
from pathlib import Path

import numpy as np
import pandas as pd

from flipwise import carbon_ml as x11
from flipwise.carbon import LEAD_BUCKETS_S
from flipwise.config import load_config

BUCKET_NAMES = ("0-6h", "6-12h", "12-24h", "24-48h")


def day_s(s: str) -> int:
    d = dt.date.fromisoformat(s)
    return int(dt.datetime(d.year, d.month, d.day, tzinfo=dt.UTC).timestamp())


def attach_truth(points: pd.DataFrame, truth: pd.DataFrame) -> pd.DataFrame:
    p = points.merge(truth[["region_id", "slot_utc", "truth_g_per_kwh"]], how="inner")
    p = p[p["slot_utc"] >= p["capture_utc"]]  # as in §6.8: only slots at or after the capture
    lead = p["slot_utc"].to_numpy() - p["capture_utc"].to_numpy()
    return p.assign(bucket=np.searchsorted(LEAD_BUCKETS_S, lead, side="right"))


def interval_quantiles(cal: pd.DataFrame) -> dict[tuple[int, int], tuple[float, float]]:
    e = cal["truth_g_per_kwh"] - cal["forecast_g_per_kwh"]
    q = e.groupby([cal["region_id"], cal["bucket"]]).quantile([0.05, 0.95]).unstack()
    return {k: (float(r[0.05]), float(r[0.95])) for k, r in q.iterrows()}


def pinball(y: np.ndarray, q: np.ndarray, tau: float) -> np.ndarray:
    d = y - q
    return np.maximum(tau * d, (tau - 1) * d)


def score(df: pd.DataFrame, keys: list[str]) -> pd.DataFrame:
    y, f, lo, hi = (df[c].to_numpy() for c in ("truth_g_per_kwh", "f", "lo", "hi"))
    m = pd.DataFrame(
        {
            **{k: df[k].to_numpy() for k in keys},
            "abs_err": np.abs(y - f), "ape": np.abs(y - f) / y, "err": f - y,
            "pinball": (pinball(y, lo, 0.05) + pinball(y, f, 0.5) + pinball(y, hi, 0.95)) / 3,
            "covered": ((lo <= y) & (y <= hi)).astype(float), "width": hi - lo,
        }
    )  # fmt: skip
    g = m.groupby(keys)
    return pd.DataFrame(
        {
            "n": g.size(), "mae": g["abs_err"].mean(), "mape_pct": 100 * g["ape"].mean(),
            "bias": g["err"].mean(), "pinball_mean": g["pinball"].mean(),
            "coverage_90": g["covered"].mean(), "mean_width": g["width"].mean(),
        }
    ).reset_index()  # fmt: skip


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="configs/base.yaml")
    ap.add_argument("--out", default="docs/x11")
    a = ap.parse_args()
    cfg = load_config(Path(a.config))
    data = cfg["data"]
    regions = sorted(int(r) for r in cfg["regions"])
    cal_lo, cal_hi = x11._fit_window_s(cfg)
    val = cfg["splits"]["validation"]["carbon_period"]
    val_lo, val_hi = day_s(val[0]), day_s(val[1]) + 86400

    truth = pd.read_csv(data["truth"])
    truth = truth[truth["slot_utc"] < val_hi]  # nothing after validation is ever read
    coverage = pd.read_csv(data["coverage"])
    coverage = coverage[coverage["capture_utc"] < val_hi]
    grid = x11.TruthGrid(truth)
    in_val = coverage["capture_utc"].between(val_lo, val_hi - 1)
    in_cal = coverage["capture_utc"].between(cal_lo, cal_hi - 1)
    pts = {
        "cal": x11.expand_captures(coverage[in_cal]),
        "val": x11.expand_captures(coverage[in_val]),
    }
    window = {"cal": (cal_lo, cal_hi), "val": (val_lo, val_hi)}

    def clip(df: pd.DataFrame, part: str) -> pd.DataFrame:
        lo, hi = window[part]
        return attach_truth(df[df["slot_utc"].between(lo, hi - 1)], truth)

    sources: dict[str, dict[str, pd.DataFrame]] = {}
    sources["seasonal_naive"] = {
        p: clip(x11.point_forecasts(x11.seasonal_naive, grid, regions, pts[p]), p) for p in pts
    }
    direct: dict[str, pd.DataFrame] = {}
    for fam in x11.FAMILIES:
        model = x11.fit_x11(truth, cal_lo, cal_hi, fam)
        out = {}
        for p in pts:
            qs = []
            for qi in range(len(x11.QUANTILES)):
                f = x11.point_forecasts(
                    lambda g, r, d, s, gp, qi=qi, m=model: m.predict(g, r, d, s, gp)[:, qi],
                    grid, regions, pts[p],
                )  # fmt: skip
                qs.append(
                    f.set_index(["region_id", "slot_utc", "capture_utc"])["forecast_g_per_kwh"]
                )
            q = pd.concat(qs, axis=1, keys=["q05", "q50", "q95"]).reset_index()
            out[p] = clip(q.rename(columns={"q50": "forecast_g_per_kwh"}), p)
        direct[fam] = out["val"]
        sources[f"x11_{fam}"] = out

    # Synthetic vintages: the change-log row in force at each capture (R-ING-3), via merge_asof.
    syn = pd.read_csv(data["forecast"], usecols=["region_id", "slot_utc", "capture_utc",
                                                 "forecast_g_per_kwh"])  # fmt: skip
    syn = syn[syn["region_id"].isin(regions) & (syn["capture_utc"] < val_hi)]
    syn = syn.sort_values("capture_utc", kind="stable")
    sources["synthetic"] = {}
    for p in pts:
        lo, hi = window[p]
        q = pts[p][pts[p]["slot_utc"].between(lo, hi - 1)][["capture_utc", "slot_utc"]]
        q = pd.concat([q.assign(region_id=r) for r in regions], ignore_index=True)
        q = q.sort_values("capture_utc", kind="stable")
        m = pd.merge_asof(q, syn.rename(columns={"capture_utc": "c"}), left_on="capture_utc",
                          right_on="c", by=["region_id", "slot_utc"])  # fmt: skip
        sources["synthetic"][p] = attach_truth(m.dropna(subset=["forecast_g_per_kwh"]), truth)

    frames = []
    for name, parts in sources.items():
        e = interval_quantiles(parts["cal"])
        v = parts["val"]
        key = list(zip(v["region_id"], v["bucket"], strict=True))
        f = v["forecast_g_per_kwh"].to_numpy()
        v = v.assign(
            f=f,
            lo=np.maximum(0, f + np.array([e[k][0] for k in key])),
            hi=f + np.array([e[k][1] for k in key]),
            source=name,
        )
        frames.append(v)
    for fam, v in direct.items():  # the model's own q05 and q95
        frames.append(v.assign(f=v["forecast_g_per_kwh"], lo=v["q05"], hi=v["q95"],
                               source=f"x11_{fam}_own_q"))  # fmt: skip
    cols = ["source", "region_id", "bucket", "truth_g_per_kwh", "f", "lo", "hi"]
    allv = pd.concat([f[cols] for f in frames], ignore_index=True)
    allv["lead"] = allv["bucket"].map(dict(enumerate(BUCKET_NAMES)))
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    fmt = {"float_format": "%.4f", "index": False}
    score(allv, ["source"]).to_csv(out / "overall.csv", **fmt)
    score(allv, ["source", "region_id"]).to_csv(out / "by_region.csv", **fmt)
    score(allv, ["source", "lead"]).to_csv(out / "by_lead.csv", **fmt)
    print(score(allv, ["source"]).to_string(index=False))
    print(score(allv, ["source", "lead"]).to_string(index=False))
    print(score(allv, ["source", "region_id"]).to_string(index=False))


if __name__ == "__main__":
    main()
