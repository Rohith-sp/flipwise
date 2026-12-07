"""Bring your own data (PRD §13.7, D76): an operator's sites, jobs and carbon → one `Scenario`.

The narrowest seam into the simulator is the `Scenario` object (PRD §8.1): every policy, the
planner, the feasibility checker and the evaluator already run on it, so this module only parses
and checks three plain files and builds the same object `load_scenario` builds for the toy. No
simulation logic lives here.

Formats (all times integer Unix seconds UTC, slots 1,800 s, intensity gCO2/kWh):

* sites YAML: `datacentres: [{name, region, gpus, cpus, mem_gb, pue?}]` plus optional blocks
  `power`, `deadlines`, `planner`, `runtime_estimates`, `forecast`, `policies`, `miss_allowance`.
* jobs CSV: `job_id, arrival_s, gpu, cpu, mem_gb, runtime_s` and optionally `user`, `deadline_s`
  and the four runtime quantiles `r_q05_s, r_q50_s, r_q90_s, r_q95_s`.
* carbon CSV: `region, slot_s, g_per_kwh` (the truth the evaluator charges).
* forecast CSV (optional): `region, slot_s, capture_s, g_per_kwh`, one full vintage per capture.
  Without it, forecasts are derived from the truth with the seeded noise model of `noisy_forecasts`.
"""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

from flipwise.carbon import ForecastStore, Residuals, Truth, fit_residuals, interpolate_truth
from flipwise.config import canonical_json
from flipwise.energy import PowerModel
from flipwise.errors import CarbonDataError, ConfigError
from flipwise.estimates import fit_runtime
from flipwise.models import SLOT_S, DcConfig, Job, floor_to_slot
from flipwise.planner import PlannerParams
from flipwise.simulator import Scenario

# Defaults: the project's own values (configs/base.yaml scenario block, configs/energy.yaml).
DEFAULT_POWER = {"p_gpu_kw": 0.30, "p_cpu_kw": 0.01}
DEFAULT_DEADLINES = {"slack_base_s": 14400, "k_slack": 2.0}  # PRD §6.6
DEFAULT_PLANNER = {"h_defer_s": 86400, "feasibility": "conservative"}  # PRD §9.2, §9.5
DEFAULT_N_MIN = 20  # PRD §6.5
# Derived forecasts: relative noise at 24 h lead, a NESO-like 48 h window, a capture every slot.
DEFAULT_FORECAST = {"noise": 0.15, "horizon_s": 172800, "capture_every_s": 1800, "seed": 0}
DEFAULT_MISS_ALLOWANCE = 0.01  # PRD §14.5, the same allowance the thresholds were frozen under

JOB_REQUIRED = ("job_id", "arrival_s", "gpu", "cpu", "mem_gb", "runtime_s")
QUANTILE_COLS = ("r_q05_s", "r_q50_s", "r_q90_s", "r_q95_s")
CARBON_REQUIRED = ("region", "slot_s", "g_per_kwh")
FORECAST_REQUIRED = ("region", "slot_s", "capture_s", "g_per_kwh")
MAX_G_PER_KWH = 10_000.0  # far above any grid; a larger value is a unit error (kg, or g/MWh)
SITE_KEYS = {"name", "region", "gpus", "cpus", "mem_gb", "pue"}
TOP_KEYS = {
    "name", "datacentres", "power", "deadlines", "planner", "runtime_estimates", "forecast",
    "policies", "miss_allowance",
}  # fmt: skip


def finite(x: object, what: str, lo: float = 0.0, hi: float = math.inf, lo_open: bool = False):
    """`x` as a float in `[lo, hi]` (or `(lo, hi]`), else ConfigError naming `what`."""
    if isinstance(x, bool) or not isinstance(x, int | float):
        raise ConfigError(f"{what}: expected a number, got {x!r}")
    v = float(x)
    if not math.isfinite(v) or v > hi or v < lo or (lo_open and v == lo):
        bound = f"({lo}, {hi}]" if lo_open else f"[{lo}, {hi}]"
        raise ConfigError(f"{what}: expected a finite number in {bound}, got {x!r}")
    return v


def integer(x: object, what: str, lo: int = 0, hi: int = 2**40) -> int:
    if isinstance(x, bool) or not isinstance(x, int | float) or x != int(x):
        raise ConfigError(f"{what}: expected an integer, got {x!r}")
    v = int(x)
    if not lo <= v <= hi:
        raise ConfigError(f"{what}: expected an integer in [{lo}, {hi}], got {v}")
    return v


@dataclass(frozen=True)
class Site:
    name: str
    region: str
    gpus: float
    cpus: float
    mem_gb: float
    pue: float = 1.0


@dataclass(frozen=True)
class Sites:
    """The parsed sites file. Region ids are 1.. in sorted region-name order (deterministic)."""

    name: str
    sites: tuple[Site, ...]
    region_ids: dict[str, int]
    power: dict
    deadlines: dict
    planner: dict
    n_min: int
    forecast: dict
    policies: dict
    miss_allowance: float

    def dcs(self) -> list[DcConfig]:
        return [
            DcConfig(i, self.region_ids[s.region], s.gpus, s.cpus, s.mem_gb, s.pue)
            for i, s in enumerate(self.sites)
        ]

    def power_model(self) -> PowerModel:
        return PowerModel(self.power["p_gpu_kw"], self.power["p_cpu_kw"])

    def planner_params(self) -> PlannerParams:
        return PlannerParams(int(self.planner["h_defer_s"]), str(self.planner["feasibility"]))

    def site_index(self) -> dict[str, int]:
        return {s.name: i for i, s in enumerate(self.sites)}


def _block(cfg: dict, key: str, defaults: dict) -> dict:
    raw = cfg.get(key) or {}
    if not isinstance(raw, dict):
        raise ConfigError(f"{key}: expected a mapping")
    unknown = sorted(set(raw) - set(defaults))
    if unknown:
        raise ConfigError(f"{key}: unknown keys {unknown}; known: {sorted(defaults)}")
    return {**defaults, **raw}


def parse_site_list(items: object, ctx: str = "datacentres") -> tuple[Site, ...]:
    """Shared by the sites file and the advisor's request body (PRD §13.7)."""
    if not isinstance(items, list) or not items:
        raise ConfigError(f"{ctx}: expected a non-empty list of sites")
    if len(items) > 64:
        raise ConfigError(f"{ctx}: at most 64 sites, got {len(items)}")
    out, names = [], set()
    for i, d in enumerate(items):
        where = f"{ctx}[{i}]"
        if not isinstance(d, dict):
            raise ConfigError(f"{where}: expected a mapping")
        unknown = sorted(set(d) - SITE_KEYS)
        if unknown:
            raise ConfigError(f"{where}: unknown keys {unknown}; known: {sorted(SITE_KEYS)}")
        for key in ("name", "region", "gpus", "cpus", "mem_gb"):
            if key not in d:
                raise ConfigError(f"{where}: missing required key {key!r}")
        name, region = d["name"], d["region"]
        for key, v in (("name", name), ("region", region)):
            if not isinstance(v, str) or not v.strip() or len(v) > 64:
                raise ConfigError(f"{where}.{key}: expected a non-empty string (≤ 64 chars)")
        if name in names:
            raise ConfigError(f"{ctx}: duplicate site name {name!r}")
        names.add(name)
        site = Site(
            name=name,
            region=region,
            gpus=finite(d["gpus"], f"{where}.gpus", 0.0, 1e6),
            cpus=finite(d["cpus"], f"{where}.cpus", 0.0, 1e7),
            mem_gb=finite(d["mem_gb"], f"{where}.mem_gb", 0.0, 1e9),
            pue=finite(d.get("pue", 1.0), f"{where}.pue", 1.0, 5.0),
        )
        if site.gpus == 0 and site.cpus == 0:
            raise ConfigError(f"{where}: a site needs gpus or cpus above 0")
        out.append(site)
    return tuple(out)


def region_ids(sites: tuple[Site, ...]) -> dict[str, int]:
    return {r: i + 1 for i, r in enumerate(sorted({s.region for s in sites}))}


def parse_power(raw: object) -> dict:
    power = _block({"power": raw}, "power", DEFAULT_POWER)
    return {k: finite(v, f"power.{k}", 0.0, 100.0) for k, v in power.items()}


def parse_planner(raw: object) -> dict:
    planner = _block({"planner": raw}, "planner", DEFAULT_PLANNER)
    h = integer(planner["h_defer_s"], "planner.h_defer_s", 0, 7 * 86400)
    if planner["feasibility"] not in ("conservative", "point"):
        raise ConfigError("planner.feasibility: expected conservative or point")
    return {"h_defer_s": h, "feasibility": planner["feasibility"]}


def load_sites(path: Path) -> Sites:
    try:
        cfg = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ConfigError(f"sites file not found: {path}") from None
    except yaml.YAMLError as e:
        raise ConfigError(f"{path}: not valid YAML: {e}") from None
    if not isinstance(cfg, dict):
        raise ConfigError(f"{path}: expected a mapping at top level")
    unknown = sorted(set(cfg) - TOP_KEYS)
    if unknown:
        raise ConfigError(f"{path}: unknown keys {unknown}; known: {sorted(TOP_KEYS)}")
    sites = parse_site_list(cfg.get("datacentres"))
    deadlines = _block(cfg, "deadlines", DEFAULT_DEADLINES)
    deadlines = {
        "slack_base_s": integer(deadlines["slack_base_s"], "deadlines.slack_base_s", 0, 30 * 86400),
        "k_slack": finite(deadlines["k_slack"], "deadlines.k_slack", 0.0, 100.0),
    }
    rt = _block(cfg, "runtime_estimates", {"n_min": DEFAULT_N_MIN})
    fc = _block(cfg, "forecast", DEFAULT_FORECAST)
    fc = {
        "noise": finite(fc["noise"], "forecast.noise", 0.0, 2.0),
        "horizon_s": integer(fc["horizon_s"], "forecast.horizon_s", 86400 + SLOT_S, 14 * 86400),
        "capture_every_s": integer(
            fc["capture_every_s"], "forecast.capture_every_s", SLOT_S, 86400
        ),  # fmt: skip
        "seed": integer(fc["seed"], "forecast.seed", 0, 2**31),
    }
    if fc["capture_every_s"] % SLOT_S:
        raise ConfigError(f"forecast.capture_every_s: expected a multiple of {SLOT_S}")
    policies = cfg.get("policies") or {}
    if not isinstance(policies, dict) or not all(
        isinstance(v, dict | None) for v in policies.values()
    ):
        raise ConfigError("policies: expected a mapping of policy -> parameters")
    return Sites(
        name=str(cfg.get("name", Path(path).stem)),
        sites=sites,
        region_ids=region_ids(sites),
        power=parse_power(cfg.get("power")),
        deadlines=deadlines,
        planner=parse_planner(cfg.get("planner")),
        n_min=integer(rt["n_min"], "runtime_estimates.n_min", 1, 10**6),
        forecast=fc,
        policies={str(k): dict(v or {}) for k, v in policies.items()},
        miss_allowance=finite(
            cfg.get("miss_allowance", DEFAULT_MISS_ALLOWANCE), "miss_allowance", 0.0, 1.0
        ),
    )


def _read_csv(path: Path, required: tuple[str, ...], err: type[Exception]) -> pd.DataFrame:
    try:
        df = pd.read_csv(path, dtype={"job_id": str, "user": str, "region": str})
    except FileNotFoundError:
        raise err(f"file not found: {path}") from None
    except (pd.errors.ParserError, pd.errors.EmptyDataError, UnicodeDecodeError) as e:
        raise err(f"{path}: not a readable CSV: {e}") from None
    missing = [c for c in required if c not in df.columns]
    if missing:
        raise err(f"{path}: missing columns {missing}; required: {list(required)}")
    if df.empty:
        raise err(f"{path}: no rows")
    return df


def _numeric(df: pd.DataFrame, col: str, path: Path, err: type[Exception], integer_only: bool):
    """A numeric column with no blanks; integer seconds where `integer_only`."""
    v = pd.to_numeric(df[col], errors="coerce")
    bad = v.isna() | ~np.isfinite(v.to_numpy(dtype=float, na_value=np.nan))
    if bad.any():
        row = int(np.flatnonzero(bad.to_numpy())[0]) + 2  # header is line 1
        raise err(f"{path}: column {col!r} line {row}: expected a finite number, got "
                  f"{df[col].iloc[row - 2]!r}")  # fmt: skip
    if integer_only:
        frac = v != np.floor(v)
        if frac.any():
            row = int(np.flatnonzero(frac.to_numpy())[0]) + 2
            raise err(f"{path}: column {col!r} line {row}: expected integer seconds "
                      f"(Unix seconds UTC), got {v.iloc[row - 2]!r}")  # fmt: skip
        return v.astype("int64")
    return v.astype(float)


def _check_range(v: pd.Series, col: str, path: Path, err: type[Exception], lo, hi) -> None:
    bad = (v < lo) | (v > hi)
    if bad.any():
        row = int(np.flatnonzero(bad.to_numpy())[0]) + 2
        raise err(f"{path}: column {col!r} line {row}: {v.iloc[row - 2]!r} outside [{lo}, {hi}]")


def load_carbon(path: Path, sites: Sites) -> pd.DataFrame:
    """The truth as `region_id, slot_utc, truth_g_per_kwh, interpolated` (Truth's columns).

    Gaps of up to two slots are filled linearly, longer ones refused (PRD §6.2, R-ING-4). Every
    region a site uses must span the same first and last slot, so all sites see one horizon.
    """
    df = _read_csv(path, CARBON_REQUIRED, CarbonDataError)
    slot = _numeric(df, "slot_s", path, CarbonDataError, True)
    g = _numeric(df, "g_per_kwh", path, CarbonDataError, False)
    _check_range(g, "g_per_kwh", path, CarbonDataError, 0.0, MAX_G_PER_KWH)
    _check_range(slot, "slot_s", path, CarbonDataError, 0, 2**40)
    if (slot % SLOT_S).any():
        row = int(np.flatnonzero((slot % SLOT_S).to_numpy())[0]) + 2
        raise CarbonDataError(f"{path}: line {row}: slot_s must be a multiple of {SLOT_S} "
                              "(30-minute slots starting on the half hour, UTC)")  # fmt: skip
    data = pd.DataFrame({"region": df["region"].astype(str), "slot": slot, "g": g})
    if data.duplicated(["region", "slot"]).any():
        r = data[data.duplicated(["region", "slot"])].iloc[0]
        raise CarbonDataError(f"{path}: duplicate row for region {r.region!r} slot {r.slot}")
    parts, spans = [], {}
    for name, rid in sorted(sites.region_ids.items()):
        grp = data[data["region"] == name]
        if grp.empty:
            raise CarbonDataError(f"{path}: no intensity rows for region {name!r} (used by a site)")
        try:
            t = interpolate_truth(grp.set_index("slot")["g"])
        except CarbonDataError as e:
            raise CarbonDataError(f"{path}: region {name!r}: {e}") from None
        spans[name] = (int(t["slot_utc"].min()), int(t["slot_utc"].max()))
        parts.append(t.assign(region_id=rid))
    if len(set(spans.values())) > 1:
        raise CarbonDataError(f"{path}: regions cover different periods {spans}; give every "
                              "region the same first and last slot")  # fmt: skip
    first, last = next(iter(spans.values()))
    if last - first < 86400:
        raise CarbonDataError(f"{path}: at least one day of slots is needed, got "
                              f"{(last - first) // SLOT_S + 1} slots")  # fmt: skip
    truth = pd.concat(parts, ignore_index=True)
    return truth[["region_id", "slot_utc", "truth_g_per_kwh", "interpolated"]]


def noisy_forecasts(
    truth: pd.DataFrame, region_ids: list[int], start_s: int, end_s: int, fc: dict
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Forecast vintages derived from the truth when the operator has none (PRD §13.7).

    `F(r, k, c) = max(0, A(r, k) + noise · Ā_r · sqrt(min(k − c, 48 h) / 24 h) · z)`, with `Ā_r`
    the region's mean intensity and `z` standard normal from a PCG64 generator seeded by
    `forecast.seed`, drawn in (capture, region, slot) order. The error grows with lead time, as
    real forecast errors do (PRD §6.2.4), and the same seed gives the same vintages. One capture
    lies a slot before the start so a forecast is visible at the first arrival, as for real data.
    Returns the change-log and its coverage, in `ForecastStore`'s columns.
    """
    rng = np.random.Generator(np.random.PCG64(int(fc["seed"])))
    every, horizon = int(fc["capture_every_s"]), int(fc["horizon_s"])
    by_region = {
        r: g.set_index("slot_utc")["truth_g_per_kwh"].sort_index()
        for r, g in truth.groupby("region_id", sort=True)
    }
    mean = {r: float(s.mean()) for r, s in by_region.items()}
    rows, cov = [], []
    last_slot = end_s - SLOT_S
    for c in range(start_s - every, end_s, every):
        first = max(floor_to_slot(c), start_s)
        last = min(floor_to_slot(c + horizon) - SLOT_S, last_slot)
        if last < first:
            continue
        cov.append((c, "byod_noise", first, last))
        slots = np.arange(first, last + 1, SLOT_S, dtype=np.int64)
        lead_h = np.clip((slots - c) / 3600.0, 0.0, 48.0)
        for r in sorted(region_ids):
            a = by_region[r].reindex(slots).to_numpy(dtype=float)
            z = rng.standard_normal(len(slots))
            f = np.maximum(0.0, a + fc["noise"] * mean[r] * np.sqrt(lead_h / 24.0) * z)
            rows.append(pd.DataFrame({"region_id": r, "slot_utc": slots, "capture_utc": c,
                                      "forecast_g_per_kwh": f}))  # fmt: skip
    forecast = pd.concat(rows, ignore_index=True).assign(source="byod_noise")
    coverage = pd.DataFrame(
        cov, columns=["capture_utc", "endpoint", "window_first_utc", "window_last_utc"]
    )
    return forecast, coverage


def load_forecast(path: Path, sites: Sites) -> tuple[pd.DataFrame, pd.DataFrame]:
    """The operator's own forecast captures, as change-log and coverage."""
    df = _read_csv(path, FORECAST_REQUIRED, CarbonDataError)
    slot = _numeric(df, "slot_s", path, CarbonDataError, True)
    cap = _numeric(df, "capture_s", path, CarbonDataError, True)
    g = _numeric(df, "g_per_kwh", path, CarbonDataError, False)
    _check_range(g, "g_per_kwh", path, CarbonDataError, 0.0, MAX_G_PER_KWH)
    if (slot % SLOT_S).any():
        raise CarbonDataError(f"{path}: slot_s must be a multiple of {SLOT_S}")
    region = df["region"].astype(str)
    missing = sorted(set(sites.region_ids) - set(region))
    if missing:
        raise CarbonDataError(f"{path}: no forecast rows for regions {missing} (used by a site)")
    keep = region.isin(sites.region_ids)
    data = pd.DataFrame({
        "region_id": region[keep].map(sites.region_ids).astype("int64"),
        "slot_utc": slot[keep], "capture_utc": cap[keep], "forecast_g_per_kwh": g[keep],
    })  # fmt: skip
    if data.duplicated(["region_id", "slot_utc", "capture_utc"]).any():
        raise CarbonDataError(f"{path}: duplicate (region, slot_s, capture_s) rows")
    cov = data.groupby("capture_utc", sort=True)["slot_utc"].agg(["min", "max"]).reset_index()
    coverage = pd.DataFrame({
        "capture_utc": cov["capture_utc"], "endpoint": "byod_file",
        "window_first_utc": cov["min"], "window_last_utc": cov["max"],
    })  # fmt: skip
    data = data.sort_values(["region_id", "slot_utc", "capture_utc"], kind="stable")
    return data.assign(source="byod_file").reset_index(drop=True), coverage


def load_jobs(path: Path, sites: Sites, start_s: int, end_s: int) -> tuple[list[Job], dict]:
    """Jobs as simulator `Job`s, with the report of how quantiles and deadlines were set."""
    df = _read_csv(path, JOB_REQUIRED, ConfigError)
    if df["job_id"].isna().any() or (df["job_id"].astype(str).str.strip() == "").any():
        raise ConfigError(f"{path}: every job needs a job_id")
    dup = df["job_id"].duplicated()
    if dup.any():
        raise ConfigError(f"{path}: duplicate job_id {df['job_id'][dup].iloc[0]!r}")
    arrival = _numeric(df, "arrival_s", path, ConfigError, True)
    runtime = _numeric(df, "runtime_s", path, ConfigError, True)
    _check_range(runtime, "runtime_s", path, ConfigError, 1, 365 * 86400)
    req = {c: _numeric(df, c, path, ConfigError, False) for c in ("gpu", "cpu", "mem_gb")}
    for c, hi in (("gpu", 1e6), ("cpu", 1e7), ("mem_gb", 1e9)):
        _check_range(req[c], c, path, ConfigError, 0.0, hi)
    out_of = (arrival < start_s) | (arrival >= end_s)
    if out_of.any():
        i = int(np.flatnonzero(out_of.to_numpy())[0])
        raise ConfigError(f"{path}: job {df['job_id'].iloc[i]!r} arrives at {arrival.iloc[i]}, "
                          f"outside the carbon data [{start_s}, {end_s})")  # fmt: skip
    caps = [(s.gpus, s.cpus, s.mem_gb) for s in sites.sites]
    fits = np.zeros(len(df), dtype=bool)
    for g, c, m in caps:
        fits |= ((req["gpu"] <= g) & (req["cpu"] <= c) & (req["mem_gb"] <= m)).to_numpy()
    if not fits.all():
        ids = df["job_id"][~fits].head(5).tolist()
        raise ConfigError(f"{path}: {int((~fits).sum())} jobs fit no site (larger than every "
                          f"site's gpus, cpus or mem_gb), e.g. {ids}")  # fmt: skip

    users = df["user"].fillna("default").astype(str) if "user" in df else pd.Series(
        ["default"] * len(df), index=df.index
    )  # fmt: skip
    given = [c for c in QUANTILE_COLS if c in df.columns]
    if given and len(given) != len(QUANTILE_COLS):
        raise ConfigError(f"{path}: give all four runtime quantiles {list(QUANTILE_COLS)} "
                          f"or none; found only {given}")  # fmt: skip
    if given:
        q = np.column_stack([_numeric(df, c, path, ConfigError, True) for c in QUANTILE_COLS])
        if (q < 1).any() or (np.diff(q, axis=1) < 0).any():
            i = int(np.flatnonzero(((q < 1).any(axis=1)) | (np.diff(q, axis=1) < 0).any(axis=1))[0])
            raise ConfigError(f"{path}: job {df['job_id'].iloc[i]!r}: runtime quantiles must be "
                              "≥ 1 s and r_q05_s ≤ r_q50_s ≤ r_q90_s ≤ r_q95_s")  # fmt: skip
        quantiles = [tuple(int(x) for x in row) for row in q]
        source = "file"
    else:
        # In-sample fit (D76): the table sees the same jobs it estimates, so it is a little better
        # calibrated than a live system would be. Operators with their own estimates give r_q*.
        model = fit_runtime(
            pd.DataFrame({"user": users, "gpu_req": req["gpu"], "runtime_actual_s": runtime}),
            sites.n_min,
        )
        est = [model.estimate(u, float(gq)) for u, gq in zip(users, req["gpu"], strict=True)]
        quantiles = [q for q, _ in est]
        counts: dict[str, int] = {}
        for _, s in est:
            counts[s] = counts.get(s, 0) + 1
        source = {"fitted_in_sample": dict(sorted(counts.items()))}

    if "deadline_s" in df.columns and df["deadline_s"].notna().all():
        deadline = _numeric(df, "deadline_s", path, ConfigError, True).tolist()
        deadline_source = "file"
    elif "deadline_s" in df.columns and df["deadline_s"].notna().any():
        raise ConfigError(f"{path}: deadline_s is blank for some jobs; fill it for all or none")
    else:
        d = sites.deadlines
        deadline = [
            int(a) + d["slack_base_s"] + int(d["k_slack"] * q[2])
            for a, q in zip(arrival, quantiles, strict=True)
        ]
        deadline_source = f"arrival + {d['slack_base_s']} s + {d['k_slack']} * r_q90_s"
    jobs = []
    for i, jid in enumerate(df["job_id"].astype(str)):
        if deadline[i] <= int(arrival.iloc[i]):
            raise ConfigError(f"{path}: job {jid!r}: deadline_s must be after arrival_s")
        if deadline[i] > end_s:
            raise ConfigError(f"{path}: job {jid!r}: deadline {deadline[i]} is after the end of "
                              f"the carbon data ({end_s}); extend the carbon file or tighten "
                              "deadlines, so every policy is judged on the whole job")  # fmt: skip
        q05, q50, q90, q95 = quantiles[i]
        jobs.append(
            Job(job_id=jid, user=str(users.iloc[i]), arrival_s=int(arrival.iloc[i]),
                gpu_req=float(req["gpu"].iloc[i]), cpu_req=float(req["cpu"].iloc[i]),
                mem_req_gb=float(req["mem_gb"].iloc[i]), r_q05_s=q05, r_q50_s=q50, r_q90_s=q90,
                r_q95_s=q95, deadline_s=deadline[i], runtime_actual_s=int(runtime.iloc[i]))
        )  # fmt: skip
    jobs.sort(key=lambda j: (j.arrival_s, j.job_id))
    return jobs, {"runtime_quantiles": source, "deadlines": deadline_source}


def _sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def build_scenario(
    sites_path: Path, jobs_path: Path, carbon_path: Path, forecast_path: Path | None = None
) -> tuple[Scenario, Sites]:
    """One `Scenario` every policy then runs on (PRD §11 rule: same inputs for every policy).

    Interval residuals are fitted on this same period (in-sample, D76): there is no separate
    calibration period in an operator's data, and they only set the width of the noise margin.
    """
    sites = load_sites(sites_path)
    truth = load_carbon(carbon_path, sites)
    start_s = int(truth["slot_utc"].min())
    end_s = int(truth["slot_utc"].max()) + SLOT_S
    regions = sorted(sites.region_ids.values())
    jobs, job_report = load_jobs(jobs_path, sites, start_s, end_s)
    if forecast_path is None:
        forecast, coverage = noisy_forecasts(truth, regions, start_s, end_s, sites.forecast)
        forecast_source = {"derived": sites.forecast}
    else:
        forecast, coverage = load_forecast(forecast_path, sites)
        forecast_source = "file"
        first_arrival = min(j.arrival_s for j in jobs)
        if int(coverage["capture_utc"].min()) > first_arrival:
            raise CarbonDataError(f"{forecast_path}: the first capture is after the first job "
                                  f"arrival ({first_arrival}); add an earlier capture")  # fmt: skip
    try:
        residuals, residual_report = fit_residuals(
            forecast, coverage, truth, regions, start_s, end_s
        )
    except CarbonDataError as e:
        raise CarbonDataError(f"interval residuals: {e}; forecasts must reach at least 24 h ahead "
                              "(PRD §6.8 lead buckets)") from None  # fmt: skip
    files = [sites_path, jobs_path, carbon_path] + ([forecast_path] if forecast_path else [])
    report = {
        "name": sites.name,
        "sites": [s.__dict__ for s in sites.sites],
        "region_ids": sites.region_ids,
        "start_s": start_s,
        "end_s": end_s,
        "jobs": len(jobs),
        **job_report,
        "forecast": forecast_source,
        "captures": len(coverage),
        "residuals": residual_report,
        "power": sites.power,
        "planner": sites.planner,
        "inputs_sha256": {Path(p).name: _sha256(p) for p in files},
    }
    # Inputs by content, never by path, so the hash is the same on every machine (R-FAIR-1).
    h = hashlib.sha256(canonical_json(report).encode()).hexdigest()
    scenario = Scenario(
        name=sites.name,
        jobs=jobs,
        dcs=sites.dcs(),
        forecast=ForecastStore(forecast, coverage, regions),
        truth=Truth(truth),
        power=sites.power_model(),
        start_s=start_s,
        end_s=end_s,
        params=sites.planner_params(),
        residuals=Residuals(residuals.e05, residuals.e95, residuals.by_region),
        scenario_hash=h,
        build_report=report,
    )
    return scenario, sites
