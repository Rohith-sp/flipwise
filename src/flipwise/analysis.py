"""Plain-language analysis of an `evaluate` run (PRD §13.7, D79): `analysis.md` plus console lines.

Reads only the files `evaluate` wrote (`runs/<policy>/jobs.csv`) and the carbon CSV, so it is a
pure function of the inputs. It answers what an operator asks after a ranking: is the winner's
lead real or a tie, how often does it win day by day, where did it put the work, how clean was
the power it used against the grid average, and what did it cost in waiting and missed deadlines.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd

TIE_FRACTION = 0.005  # gaps under 0.5 % of the total are reported as a practical tie
DAY_S = 86400
TIE_NOTE = (
    "- With a tie on carbon, prefer the policy that does less work (fewer re-scores and moves): "
    "it is cheaper to run and disturbs fewer jobs."
)


def _jobs(out: Path, policy: str) -> pd.DataFrame:
    cols = ["arrival_s", "dc_id", "kg_co2", "energy_kwh", "wait_s", "deadline_missed"]
    return pd.read_csv(out / "runs" / policy / "jobs.csv", usecols=cols)


def _pct(a: float, b: float) -> str:
    return "--" if not b else f"{100 * (a - b) / b:+.1f}%"


def analyse(
    out: Path, table: pd.DataFrame, recommended: str | None, site_names: list[str], carbon: Path
) -> list[str]:
    """Write `out/analysis.md`; return its key lines for the console."""
    policies = [p for p in table["policy"] if p != "pig"]
    jobs = {p: _jobs(out, p) for p in policies}
    kg = {p: float(jobs[p]["kg_co2"].sum()) for p in policies}
    lines: list[str] = []
    md = ["# Analysis", ""]

    if recommended is None:
        lines.append("No policy kept deadline misses within the allowance; nothing to analyse.")
        (out / "analysis.md").write_text("\n".join(md + lines) + "\n", encoding="utf-8")
        return lines
    best = recommended
    others = [p for p in policies if p != best]

    # 1. Lead over the runner-up: real, or a tie?
    eligible = [p for p in table[table["eligible"] == 1]["policy"] if p not in ("pig", best)]
    md += ["## Is the lead real?", ""]
    if eligible:
        runner = eligible[0]
        gap = kg[runner] - kg[best]
        tie = abs(gap) < TIE_FRACTION * kg[runner]
        verdict = "a practical tie" if tie else "a clear lead"
        pct = _pct(kg[best], kg[runner])
        lines.append(f"Lead over {runner} (next best): {gap:.1f} kg ({pct}), {verdict}.")
        md.append(f"- {best} vs {runner}: {gap:.1f} kg lower ({_pct(kg[best], kg[runner])}); "
                  f"{verdict} (ties are gaps under {100 * TIE_FRACTION:.1f} %).")  # fmt: skip
        if tie:
            md.append(TIE_NOTE)
    md.append("")

    # 2. Day by day: how often the winner is lower.
    days = {p: jobs[p].groupby(jobs[p]["arrival_s"] // DAY_S)["kg_co2"].sum() for p in policies}
    n_days = len(days[best])
    md += ["## Day by day", "", f"{n_days} days of arrivals (UTC days).", "",
           "| Against | Days lower | Mean daily difference (kg) |", "|---|---|---|"]  # fmt: skip
    for p in others:
        diff = (days[best] - days[p].reindex(days[best].index, fill_value=0.0)).fillna(0.0)
        lower = int((diff < 0).sum())
        md.append(f"| {p} | {lower} of {n_days} | {diff.mean():+.2f} |")
        if p in ("fcfs", "place_once"):
            lines.append(f"Day by day vs {p}: lower on {lower} of {n_days} days.")
    md += ["", "One week of jobs is one sample. If the winner is lower on most days, the result "
           "is more likely to hold on other weeks.", ""]  # fmt: skip

    # 3. Where the work went.
    md += ["## Where the jobs ran (share of carbon)", "",
           "| Site | " + " | ".join(policies) + " |", "|---|" + "---|" * len(policies)]  # fmt: skip
    for i, name in enumerate(site_names):
        cells = []
        for p in policies:
            total = kg[p] or 1.0
            cells.append(f"{100 * jobs[p].loc[jobs[p]['dc_id'] == i, 'kg_co2'].sum() / total:.0f}%")
        md.append(f"| {name} | " + " | ".join(cells) + " |")
    md.append("")

    # 4. How clean the power was, against the grid average over the same period.
    c = pd.read_csv(carbon, usecols=["slot_s", "g_per_kwh"])
    a0, a1 = int(jobs[best]["arrival_s"].min()), int(jobs[best]["arrival_s"].max())
    grid = float(c[(c["slot_s"] >= a0 - a0 % 1800) & (c["slot_s"] <= a1)]["g_per_kwh"].mean())
    md += ["## How clean was the power?", "", f"Grid average over the arrival period (all "
           f"regions): {grid:.0f} gCO2/kWh.", "", "| Policy | gCO2/kWh used | vs grid average |",
           "|---|---|---|"]  # fmt: skip
    for p in policies:
        e = float(jobs[p]["energy_kwh"].sum())
        g = 1000 * kg[p] / e if e else float("nan")
        md.append(f"| {p} | {g:.0f} | {_pct(g, grid)} |")
    e_best = float(jobs[best]["energy_kwh"].sum())
    if e_best:
        g_best = 1000 * kg[best] / e_best
        lines.append(f"{best} ran on {g_best:.0f} gCO2/kWh against a grid average of {grid:.0f} "
                     f"({_pct(g_best, grid)}).")  # fmt: skip
    md.append("")

    # 5. What it cost: waiting and deadlines.
    md += ["## What it cost", "", "| Policy | Mean wait (h) | Deadline misses |", "|---|---|---|"]
    for p in policies:
        md.append(f"| {p} | {jobs[p]['wait_s'].mean() / 3600:.2f} | "
                  f"{100 * jobs[p]['deadline_missed'].mean():.1f}% |")  # fmt: skip
    if "fcfs" in jobs:
        dw = (jobs[best]["wait_s"].mean() - jobs["fcfs"]["wait_s"].mean()) / 3600
        lines.append(f"Cost: jobs wait {dw:+.2f} h on average vs fcfs to reach cleaner hours.")
    md += ["", "Carbon-aware policies save carbon by waiting for cleaner hours or using a cleaner "
           "site; the wait and the miss rate are the price.", ""]  # fmt: skip

    (out / "analysis.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    return lines
