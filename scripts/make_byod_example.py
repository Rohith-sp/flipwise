"""Write the synthetic bring-your-own-data example under examples/byod/ (PRD §13.7, D76).

Synthetic on purpose: no real operator's data, nothing to license. Three sites on three made-up
grids, one week of 30-minute intensities with daily shapes (a solar dip on two grids), and 300
GPU jobs from 10 users. Seeded, so re-running gives the same files byte for byte.

    uv run python scripts/make_byod_example.py
"""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

import numpy as np
import pandas as pd

OUT = Path(__file__).resolve().parents[1] / "examples" / "byod"
SEED = 7
SLOT_S = 1800
DAYS = 7
N_JOBS = 300
# Monday 5 Jan 2026 00:00 IST, in UTC.
START_S = int(dt.datetime(2026, 1, 4, 18, 30, tzinfo=dt.UTC).timestamp())

SITES = """\
# Example operator: three sites on three grids (synthetic, PRD §13.7).
name: example-operator
datacentres:
  - {name: north-dc, region: grid-north, gpus: 12, cpus: 192, mem_gb: 1536, pue: 1.3}
  - {name: west-dc, region: grid-west, gpus: 12, cpus: 192, mem_gb: 1536, pue: 1.2}
  - {name: south-dc, region: grid-south, gpus: 8, cpus: 128, mem_gb: 1024, pue: 1.2}
power: {p_gpu_kw: 0.30, p_cpu_kw: 0.01}
deadlines: {slack_base_s: 14400, k_slack: 2.0}
forecast: {noise: 0.15, horizon_s: 172800, capture_every_s: 1800, seed: 0}
miss_allowance: 0.01
"""


def carbon(rng: np.random.Generator) -> pd.DataFrame:
    slots = START_S + SLOT_S * np.arange(DAYS * 48)
    ist_h = ((slots - START_S) % 86400) / 3600.0  # the series starts at 00:00 IST
    day = (slots - START_S) // 86400
    solar = np.clip(np.sin((ist_h - 6.5) / 12.0 * np.pi), 0.0, None)  # 06:30 to 18:30 IST
    evening = np.exp(-(((ist_h - 20.0) / 2.5) ** 2))
    shapes = {
        "grid-north": 760 + 60 * evening - 40 * solar + 15 * np.sin(day),
        "grid-west": 690 + 50 * evening - 170 * solar + 20 * np.cos(day),
        "grid-south": 610 + 40 * evening - 260 * solar + 60 * np.sin(day / 2.0),
    }
    parts = []
    for region, base in shapes.items():
        g = np.maximum(50.0, base + rng.normal(0.0, 12.0, len(slots)))
        parts.append(pd.DataFrame({"region": region, "slot_s": slots, "g_per_kwh": g.round(1)}))
    return pd.concat(parts, ignore_index=True)


def jobs(rng: np.random.Generator) -> pd.DataFrame:
    # Arrivals in the first six days: every deadline (≤ arrival + 4 h + 2 r_q90) ends in the week.
    arrival = np.sort(START_S + rng.integers(0, 6 * 86400, N_JOBS))
    users = rng.integers(0, 10, N_JOBS)
    gpu = rng.choice([0, 1, 1, 1, 2, 2, 4, 8], N_JOBS)
    # Per-user typical runtime, so the per-user quantile table has something to learn (PRD §6.5).
    user_median_s = np.exp(rng.uniform(np.log(900), np.log(4 * 3600), 10))
    runtime = np.clip(user_median_s[users] * rng.lognormal(0.0, 0.6, N_JOBS), 300, 6 * 3600)
    return pd.DataFrame({
        "job_id": [f"job{i:04d}" for i in range(N_JOBS)],
        "user": [f"user{u}" for u in users],
        "arrival_s": arrival,
        "gpu": gpu,
        "cpu": np.where(gpu == 0, rng.integers(2, 16, N_JOBS), gpu * 8),
        "mem_gb": np.where(gpu == 0, 16, gpu * 64),
        "runtime_s": runtime.astype(int),
    })  # fmt: skip


def advise_request(carbon_df: pd.DataFrame) -> dict:
    """One `POST /advise` body at Wednesday 15:30 IST: the next 48 h of the example carbon stand
    in for a forecast; two jobs run, one waits in a queue, one is planned and two are new."""
    now_s = START_S + 2 * 86400 + 15 * 3600 + 1800
    slot0 = now_s - now_s % SLOT_S
    window = carbon_df[carbon_df["slot_s"].between(slot0, slot0 + 96 * SLOT_S - 1)]
    regions = {
        r: [[int(k), float(g)] for k, g in zip(grp["slot_s"], grp["g_per_kwh"], strict=True)]
        for r, grp in window.groupby("region", sort=True)
    }
    sites = [
        {"name": "north-dc", "region": "grid-north", "gpus": 12, "cpus": 192, "mem_gb": 1536,
         "pue": 1.3},
        {"name": "west-dc", "region": "grid-west", "gpus": 12, "cpus": 192, "mem_gb": 1536,
         "pue": 1.2},
        {"name": "south-dc", "region": "grid-south", "gpus": 8, "cpus": 128, "mem_gb": 1024,
         "pue": 1.2},
    ]  # fmt: skip
    return {
        "now_s": now_s,
        "policy": "decision_flip",
        "sites": sites,
        "power": {"p_gpu_kw": 0.30, "p_cpu_kw": 0.01},
        "forecast": {"capture_s": now_s, "regions": regions},
        "running": [
            {"job_id": "r1", "site": "south-dc", "gpu": 4, "cpu": 32, "mem_gb": 256,
             "start_s": now_s - 3600, "runtime_estimate_s": 7200},
            {"job_id": "r2", "site": "west-dc", "gpu": 8, "cpu": 64, "mem_gb": 512,
             "start_s": now_s - 600, "r_q05_s": 1800, "r_q50_s": 3600, "r_q90_s": 7200,
             "r_q95_s": 9000},
        ],
        "pending": [
            {"job_id": "q1", "gpu": 8, "cpu": 64, "mem_gb": 512, "arrival_s": now_s - 900,
             "deadline_s": now_s + 8 * 3600, "runtime_estimate_s": 3600,
             "placement": {"site": "west-dc", "queued": True}},
            {"job_id": "p1", "gpu": 2, "cpu": 16, "mem_gb": 128, "arrival_s": now_s - 1800,
             "deadline_s": now_s + 20 * 3600, "r_q05_s": 1200, "r_q50_s": 2400,
             "r_q90_s": 5400, "r_q95_s": 7200,
             "placement": {"site": "north-dc", "release_s": slot0 + 4 * SLOT_S}},
            {"job_id": "n1", "gpu": 4, "cpu": 32, "mem_gb": 256, "arrival_s": now_s,
             "deadline_s": now_s + 24 * 3600, "runtime_estimate_s": 5400},
            {"job_id": "n2", "gpu": 1, "cpu": 8, "mem_gb": 64, "arrival_s": now_s,
             "deadline_s": now_s + 6 * 3600, "runtime_estimate_s": 1800},
        ],
    }  # fmt: skip


def main() -> None:
    rng = np.random.Generator(np.random.PCG64(SEED))
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "sites.yaml").write_text(SITES, encoding="utf-8")
    carbon_df = carbon(rng)
    carbon_df.to_csv(OUT / "carbon.csv", index=False, lineterminator="\n")
    jobs(rng).to_csv(OUT / "jobs.csv", index=False, lineterminator="\n")
    body = json.dumps(advise_request(carbon_df), indent=1, sort_keys=True)
    (OUT / "advise_request.json").write_text(body + "\n", encoding="utf-8")
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
