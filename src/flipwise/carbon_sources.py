"""Carbon intensity for operators who have none of their own (PRD §13.7, D79).

Two sources, both written as the `evaluate` carbon CSV (`region, slot_s, g_per_kwh`):

- **Bundled Indian grids.** The project's real Indian carbon truth (§6.2.1: Grid-India generation
  by fuel × CEA factors, 13 Mar 2023 – 8 Feb 2024, 30-minute slots) for the Northern, Western,
  Southern and Eastern grids. An operator's jobs from another year are matched to it by shifting
  the series a whole number of weeks, so the weekday, the IST time of day and the season line up
  (`week_shift_s`). Derived from Grid-India reports and SCADA data under CC BY 4.0
  (doi:10.17632/y58jknpgs8.2); cite both when reusing it.
- **Great Britain, fetched.** National Grid ESO's public Carbon Intensity API
  (api.carbonintensity.org.uk, no key). National values are measured (`actual`, else
  `forecast`); regional values exist only as the API's own estimates (`forecast`).

The bundled series is deterministic; a fetched series is fixed once written to disk.
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen

import pandas as pd

from flipwise.errors import CarbonDataError
from flipwise.models import SLOT_S

BUNDLED = Path(__file__).resolve().parent / "data" / "india_carbon_2023.csv.gz"
INDIA_GRIDS = {
    "india-north": "Northern grid: Delhi NCR, Punjab, Haryana, UP, Rajasthan",
    "india-west": "Western grid: Mumbai, Pune, Gujarat, MP",
    "india-south": "Southern grid: Chennai, Hyderabad, Bengaluru, Kerala",
    "india-east": "Eastern grid: Kolkata, Bihar, Odisha, Jharkhand",
}
WEEK_S = 7 * 86400
YEAR_S = 52 * WEEK_S  # 364 days: a whole number of weeks, so weekdays stay aligned

GB_API = "https://api.carbonintensity.org.uk"
GB_REGIONS = {  # API region ids (their docs); 0 means the national series
    "gb-national": 0, "north-scotland": 1, "south-scotland": 2, "north-west-england": 3,
    "north-east-england": 4, "yorkshire": 5, "north-wales": 6, "south-wales": 7,
    "west-midlands": 8, "east-midlands": 9, "east-england": 10, "south-west-england": 11,
    "south-england": 12, "london": 13, "south-east-england": 14,
}  # fmt: skip
GB_CHUNK_S = 14 * 86400
GB_TIMEOUT_S = 30


def _slot(t: float) -> int:
    return int(t // SLOT_S * SLOT_S)


def bundled_india() -> pd.DataFrame:
    return pd.read_csv(BUNDLED, dtype={"region": str, "slot_s": "int64", "g_per_kwh": float})


def week_shift_s(start_s: int, end_s: int, data_start_s: int, data_end_s: int) -> int:
    """Whole weeks to add to the bundled series so it covers `[start_s, end_s)`.

    First choice: shift by whole 364-day years, which keeps the weekday and lands within a day of
    the same calendar date (same season). If that does not cover the span, shift so the span sits
    as near its calendar position as the data allows, still in whole weeks.
    """
    lo = math.ceil((end_s - data_end_s) / WEEK_S)  # fewest weeks that reach the end
    hi = math.floor((start_s - data_start_s) / WEEK_S)  # most weeks that keep the start
    if lo > hi:
        days = (data_end_s - data_start_s) // 86400
        span = (end_s - start_s) / 86400
        raise CarbonDataError(
            f"jobs span {span:.0f} days; the bundled Indian series covers {days} days. "
            "Use a shorter jobs file"
        )
    k = round((start_s - data_start_s) / YEAR_S)
    for years in (k, k - 1, k + 1):
        if lo <= 52 * years <= hi:
            return 52 * years * WEEK_S
    return min(max(52 * k, lo), hi) * WEEK_S


def india_carbon(sites_regions: list[str], start_s: int, end_s: int) -> tuple[pd.DataFrame, dict]:
    """The bundled series for the given grids, shifted to cover `[start_s, end_s)`."""
    unknown = sorted(set(sites_regions) - set(INDIA_GRIDS))
    if unknown:
        raise CarbonDataError(f"unknown Indian grids {unknown}; known: {sorted(INDIA_GRIDS)}")
    df = bundled_india()
    df = df[df["region"].isin(sorted(set(sites_regions)))]
    d0, d1 = int(df["slot_s"].min()), int(df["slot_s"].max()) + SLOT_S
    shift = week_shift_s(_slot(start_s), _slot(end_s - 1) + SLOT_S, d0, d1)
    df = df.assign(slot_s=df["slot_s"] + shift)
    df = df[(df["slot_s"] >= _slot(start_s)) & (df["slot_s"] < _slot(end_s - 1) + SLOT_S)]
    report = {
        "source": "bundled Indian grids (Grid-India x CEA, 2023-24, PRD 6.2.1)",
        "shift_days": shift // 86400,
        "data_period_utc": [_iso(_slot(start_s) - shift), _iso(_slot(end_s - 1) + SLOT_S - shift)],
    }
    return df.sort_values(["region", "slot_s"]).reset_index(drop=True), report


def _iso(t: int) -> str:
    return datetime.fromtimestamp(t, UTC).strftime("%Y-%m-%d %H:%M UTC")


def _gb_url(region_id: int, a: int, b: int) -> str:
    fmt = "%Y-%m-%dT%H:%MZ"
    fa, fb = (datetime.fromtimestamp(x, UTC).strftime(fmt) for x in (a, b))
    if region_id == 0:
        return f"{GB_API}/intensity/{fa}/{fb}"
    return f"{GB_API}/regional/intensity/{fa}/{fb}/regionid/{region_id}"


def _gb_rows(payload: dict, region_id: int) -> list[tuple[int, float]]:
    data = payload.get("data")
    if region_id != 0:
        data = (data or {}).get("data") if isinstance(data, dict) else None
    if not isinstance(data, list):
        raise CarbonDataError(f"unexpected Carbon Intensity API answer: {str(payload)[:200]}")
    rows = []
    for item in data:
        t = int(datetime.strptime(item["from"], "%Y-%m-%dT%H:%MZ").replace(tzinfo=UTC).timestamp())
        val = item["intensity"].get("actual")
        if val is None:
            val = item["intensity"].get("forecast")
        if val is not None:
            rows.append((t, float(val)))
    return rows


def gb_carbon(
    regions: list[str],
    start_s: int,
    end_s: int,
    opener: Callable = urlopen,
) -> tuple[pd.DataFrame, dict]:
    """Fetch GB intensity for `[start_s, end_s)` in 14-day requests; gaps up to 2 slots filled."""
    unknown = sorted(set(regions) - set(GB_REGIONS))
    if unknown:
        raise CarbonDataError(f"unknown GB regions {unknown}; known: {sorted(GB_REGIONS)}")
    a0, b0 = _slot(start_s), _slot(end_s - 1) + SLOT_S
    frames = []
    for name in sorted(set(regions)):
        rid, got = GB_REGIONS[name], {}
        for a in range(a0, b0, GB_CHUNK_S):
            url = _gb_url(rid, a, min(a + GB_CHUNK_S, b0))
            try:
                with opener(url, timeout=GB_TIMEOUT_S) as resp:
                    payload = json.loads(resp.read().decode("utf-8"))
            except (URLError, TimeoutError, OSError, ValueError) as e:
                raise CarbonDataError(f"could not fetch {url}: {e}") from None
            got.update(dict(_gb_rows(payload, rid)))
        idx = pd.RangeIndex(a0, b0, SLOT_S)
        s = pd.Series(got, dtype=float).reindex(idx).interpolate(limit=2, limit_area="inside")
        s = s.bfill(limit=2).ffill(limit=2)
        if s.isna().any():
            raise CarbonDataError(f"{name}: the API has no values for {int(s.isna().sum())} "
                                  f"slots from {_iso(int(s[s.isna()].index[0]))}")  # fmt: skip
        frames.append(pd.DataFrame({"region": name, "slot_s": idx, "g_per_kwh": s.round(1).values}))
    report = {"source": "National Grid ESO Carbon Intensity API", "regions": sorted(regions)}
    return pd.concat(frames, ignore_index=True), report


def write_carbon(df: pd.DataFrame, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    df[["region", "slot_s", "g_per_kwh"]].to_csv(path, index=False, lineterminator="\n")
    return path
