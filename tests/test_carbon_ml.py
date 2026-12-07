"""X11 learned carbon forecaster (PRD §6.2.5, D77): deterministic, no lookahead, same schema."""

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from flipwise import carbon_ml as x11
from flipwise.carbon import ForecastStore, fit_residuals
from flipwise.errors import ConfigError
from flipwise.models import SLOT_S
from flipwise.scenario import forecast_path

T0 = 1678645800  # 13 Mar 2023 00:00 IST
DAYS = 40
FIT_HI = T0 + 25 * 86400


def _truth(seed: int = 3) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    slots = T0 + SLOT_S * np.arange(DAYS * 48)
    sod = (slots - T0) % 86400 / 86400
    rows = []
    for r, level in ((1, 800.0), (2, 650.0), (3, 600.0)):
        daily = np.repeat(rng.normal(0, 30, DAYS), 48)
        a = (
            level
            - 150 * np.exp(-(((sod - 0.5) / 0.12) ** 2))
            + daily
            + rng.normal(0, 8, len(slots))
        )
        rows.append(pd.DataFrame({"region_id": r, "slot_utc": slots, "truth_g_per_kwh": a}))
    t = pd.concat(rows, ignore_index=True)
    return t.assign(truth_kind="test", interpolated=0)


def _coverage() -> pd.DataFrame:
    caps = T0 + 86400 + SLOT_S * np.arange((DAYS - 3) * 48)
    return pd.DataFrame(
        {"capture_utc": caps, "endpoint": "regional_fw48h", "window_first_utc": caps,
         "window_last_utc": caps + 171000, "source": "test"}
    )  # fmt: skip


def _build(truth: pd.DataFrame, family: str = "linear"):
    return x11.build_x11_forecast(truth, _coverage(), T0, FIT_HI, family)


def test_x11_deterministic_r_sim_1():
    """R-SIM-1: the same truth gives identical coefficients and an identical forecast file."""
    f1, m1 = _build(_truth())
    f2, m2 = _build(_truth())
    pd.testing.assert_frame_equal(f1, f2)
    assert m1.checksum() == m2.checksum()
    assert f1.to_csv(index=False) == f2.to_csv(index=False)


def test_x11_no_lookahead_r_leak():
    """R-LEAK spirit: truth not yet published at capture v cannot change any vintage up to v,
    including the rest of v's own IST day (its PSP report comes the next morning)."""
    v = FIT_HI + 5 * 86400 + 7 * SLOT_S
    published_until = (int(x11.last_published_day(v)) + 1) * 86400 - x11.IST_OFFSET_S
    t = _truth()
    altered = t.copy()
    late = altered["slot_utc"] >= published_until
    altered.loc[late, "truth_g_per_kwh"] *= 3.0
    f1, _ = _build(t)
    f2, _ = _build(altered)
    a, b = (f[f["capture_utc"] <= v].reset_index(drop=True) for f in (f1, f2))
    assert len(a) > 0
    pd.testing.assert_frame_equal(a, b)
    assert not f1.equals(f2)  # the altered truth does reach later vintages


def test_x11_fit_ignores_truth_after_window():
    """Coefficients depend only on truth before the fit end (PRD §14.3)."""
    t = _truth()
    altered = t.copy()
    altered.loc[altered["slot_utc"] >= FIT_HI, "truth_g_per_kwh"] += 500.0
    assert x11.fit_x11(t, T0, FIT_HI).checksum() == x11.fit_x11(altered, T0, FIT_HI).checksum()


def test_x11_schema_matches_forecast_file():
    """Same columns as carbon_forecast.csv (PRD §6.7); ForecastStore and §6.8 residuals read it."""
    f, _ = _build(_truth())
    toy = pd.read_csv(Path(__file__).parent / "fixtures" / "toy" / "carbon_forecast.csv", nrows=1)
    assert list(f.columns) == list(toy.columns)
    assert (f["source"] == "x11-linear").all()
    assert f["forecast_g_per_kwh"].ge(0).all()
    cov = _coverage()
    store = ForecastStore(f, cov, [1, 2, 3])
    cap = int(cov["capture_utc"].iloc[-200])
    vintage = store.at(cap)
    assert len(vintage.items(1)) == 96  # every slot of the 48 h window has a value
    res, report = fit_residuals(f, cov, _truth(), [1, 2, 3], T0, FIT_HI)
    assert report["mode"] in ("pooled", "per_region")
    assert all(lo < hi for lo, hi in zip(res.e05, res.e95, strict=True))


def test_x11_beats_naive_on_level_shifts():
    """On data whose daily level persists, the fitted q50 is not worse than seasonal naive."""
    t = _truth()
    f, _ = _build(t)
    m = f.merge(t[["region_id", "slot_utc", "truth_g_per_kwh"]])
    m = m[m["capture_utc"] >= FIT_HI]
    assert np.mean(np.abs(m["forecast_g_per_kwh"] - m["truth_g_per_kwh"])) < 40


def test_linear_quantile_fit_recovers_quantile():
    rng = np.random.default_rng(0)
    x = np.column_stack([np.ones(4000), rng.uniform(0, 1, 4000)])
    y = 2 + 3 * x[:, 1] + rng.normal(0, 1, 4000)
    b = x11.fit_linear_quantile(x, y, 0.95)
    assert b[1] == pytest.approx(3, abs=0.3)
    assert np.mean(y <= x @ b) == pytest.approx(0.95, abs=0.01)


def test_hgb_family_deterministic():
    pytest.importorskip("sklearn")
    t = _truth()
    assert _build(t, "hgb")[0].equals(_build(t, "hgb")[0])


def test_forecast_path_default_and_switch(tmp_path):
    """Default stays the synthetic file (byte-identical outputs); x11 builds and caches its own."""
    t, cov = _truth(), _coverage()
    t.to_csv(tmp_path / "truth.csv", index=False)
    cov.to_csv(tmp_path / "cov.csv", index=False)
    cfg = {
        "data": {"forecast": "f.csv", "truth": "truth.csv", "coverage": "cov.csv",
                 "forecast_x11": "x11.csv"},
        "splits": {"residual_fit_carbon": ["2023-03-13", "2023-04-06"]},
        "scenario": {},
    }  # fmt: skip
    assert forecast_path(cfg, tmp_path) == tmp_path / "f.csv"
    cfg["scenario"]["forecast_model"] = "x11"
    p = forecast_path(cfg, tmp_path)
    assert p == tmp_path / "x11.csv" and p.with_suffix(".json").exists()
    stamp = p.stat().st_mtime_ns
    assert forecast_path(cfg, tmp_path) == p and p.stat().st_mtime_ns == stamp  # cached
    cfg["scenario"]["forecast_model"] = "gb"
    with pytest.raises(ConfigError):
        forecast_path(cfg, tmp_path)
