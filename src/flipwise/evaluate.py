"""`flipwise evaluate`: every policy on an operator's own data, ranked (PRD §13.7, D76).

Runs each policy on the one `Scenario` built by `byod.build_scenario`, writes the usual run files
per policy (PRD §16.1) and a ranked table. The recommendation rule:

1. Candidates are the deployable policies that ran; `pig` (perfect information) is shown only as
   a reference, because no real scheduler has its inputs.
2. A candidate is eligible when its deadline miss rate is at most the reference miss rate plus
   the miss allowance (default 0.01, PRD §14.5). The reference is `place_once` when it ran, else
   the lowest miss rate among the candidates.
3. Among eligible candidates the lowest kgCO2 wins. Totals within 1e-9 kg (the planner's tie
   tolerance) are ties, broken by fewer full re-scores, then fewer moves, then lower miss rate,
   then the fixed policy order of `ALL_POLICIES`.

Everything here is a function of the inputs: same files give the same tables, byte for byte.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import pandas as pd
import yaml

from flipwise.analysis import analyse
from flipwise.byod import Sites, build_scenario
from flipwise.errors import ConfigError
from flipwise.experiment import ALL_POLICIES
from flipwise.metrics import metrics_from_run_dir
from flipwise.planner import EPS_TIE_KG
from flipwise.policies import make_policy
from flipwise.reporting import write_run
from flipwise.simulator import Scenario, Simulator

POLICIES_YAML = Path(__file__).resolve().parents[2] / "configs" / "policies.yaml"
ORACLE = "pig"
BASE = "place_once"
RANK_COLUMNS = [
    "rank", "policy", "recommended", "eligible", "kg_co2", "saving_vs_fcfs", "saving_vs_place_once",
    "miss_rate", "completion", "stage2_calls", "moves", "rescues", "energy_kwh",
    "intensity_g_per_kwh",
]  # fmt: skip


def frozen_params() -> dict:
    """The project's frozen thresholds (configs/policies.yaml, PRD §14.5), or {} if absent."""
    if not POLICIES_YAML.exists():
        return {}
    return yaml.safe_load(POLICIES_YAML.read_text(encoding="utf-8")) or {}


def params_for(policy: str, sites: Sites) -> dict:
    """Frozen parameters, overridden key by key by the sites file's `policies` block."""
    return {**(frozen_params().get(policy) or {}), **sites.policies.get(policy, {})}


def parse_policies(text: str) -> list[str]:
    if text == "all":
        return list(ALL_POLICIES)
    names = [p.strip() for p in text.split(",") if p.strip()]
    unknown = [p for p in names if p not in ALL_POLICIES]
    if unknown or not names:
        raise ConfigError(f"--policies: unknown {unknown}; known: {list(ALL_POLICIES)} or all")
    # Fixed order, so the output never depends on how the list was typed.
    return [p for p in ALL_POLICIES if p in names]


def run_policies(scenario: Scenario, sites: Sites, policies: list[str], out: Path) -> dict:
    """Run every policy on the same scenario; returns `{policy: metrics}`."""
    metrics = {}
    for name in policies:
        params = params_for(name, sites)
        result = Simulator(scenario, make_policy(name, **params), debug=False).run()
        run_dir = out / "runs" / name
        write_run(
            result,
            run_dir,
            {
                "policy_params": params,
                "dcs": [
                    {
                        "dc_id": d.dc_id,
                        "region_id": d.region_id,
                        "cap_gpu": d.cap_gpu,
                        "cap_cpu": d.cap_cpu,
                        "cap_mem_gb": d.cap_mem_gb,
                    }
                    for d in scenario.dcs
                ],  # fmt: skip
                "start_s": scenario.start_s,
                "end_s": scenario.end_s,
                "build": scenario.build_report,
            },
        )
        m = metrics_from_run_dir(run_dir)
        (run_dir / "metrics.json").write_text(json.dumps(m, indent=2, sort_keys=True) + "\n")
        metrics[name] = m
    return metrics


def _kg(m: dict) -> float:
    return math.inf if m.get("kg_co2") is None else float(m["kg_co2"])


def rank(metrics: dict, miss_allowance: float) -> tuple[pd.DataFrame, str | None, float]:
    """The ranked table, the recommended policy (None if nothing is eligible), the miss bar."""
    order = {p: i for i, p in enumerate(ALL_POLICIES)}
    cands = [p for p in metrics if p != ORACLE]
    if not cands:
        raise ConfigError("evaluate needs at least one policy besides pig")
    miss = {p: float(metrics[p]["miss_rate"] or 0.0) for p in metrics}
    ref = miss[BASE] if BASE in cands else min(miss[p] for p in cands)
    bar = ref + miss_allowance
    eligible = {p: miss[p] <= bar + 1e-12 for p in metrics}

    def tie_break(p: str) -> tuple:
        m = metrics[p]
        return (int(m["stage2_calls"]), int(m["moves"]), miss[p], order[p])

    pool = [p for p in cands if eligible[p]]
    recommended = None
    if pool:
        best_kg = min(_kg(metrics[p]) for p in pool)
        near = [p for p in pool if _kg(metrics[p]) <= best_kg + EPS_TIE_KG]
        recommended = min(near, key=tie_break)
    ranked = sorted(cands, key=lambda p: (not eligible[p], _kg(metrics[p]), *tie_break(p)))
    if recommended is not None:  # a tie winner goes first even when another is a hair lower
        ranked.remove(recommended)
        ranked.insert(0, recommended)
    if ORACLE in metrics:
        ranked.append(ORACLE)

    def saving(p: str, base: str) -> float | None:
        if base not in metrics or not math.isfinite(_kg(metrics[base])) or not _kg(metrics[base]):
            return None
        return 1.0 - _kg(metrics[p]) / _kg(metrics[base])

    rows = []
    for i, p in enumerate(ranked):
        m = metrics[p]
        rows.append(
            {
                "rank": "reference" if p == ORACLE else str(i + 1),
                "policy": p,
                "recommended": int(p == recommended),
                "eligible": int(eligible[p]) if p != ORACLE else "",
                "kg_co2": m["kg_co2"],
                "saving_vs_fcfs": saving(p, "fcfs"),
                "saving_vs_place_once": saving(p, BASE),
                "miss_rate": m["miss_rate"],
                "completion": m["completion"],
                "stage2_calls": m["stage2_calls"],
                "moves": m["moves"],
                "rescues": m["rescues"],
                "energy_kwh": m["energy_kwh"],
                "intensity_g_per_kwh": m["intensity_g_per_kwh"],
            }
        )
    return pd.DataFrame(rows, columns=RANK_COLUMNS), recommended, bar


def _pct(x) -> str:
    return "" if x is None or (isinstance(x, float) and math.isnan(x)) else f"{100 * x:.2f}%"


def _num(x, digits: int = 3) -> str:
    return "" if x is None or (isinstance(x, float) and math.isnan(x)) else f"{x:.{digits}f}"


def markdown(
    table: pd.DataFrame,
    recommended: str | None,
    bar: float,
    scenario: Scenario,
    sites: Sites,
    policies: list[str],
) -> str:
    rep = scenario.build_report
    lines = [
        f"# Flipwise evaluation: {sites.name}",
        "",
        f"{rep['jobs']} jobs on {len(sites.sites)} sites, carbon from {rep['start_s']} to "
        f"{rep['end_s']} (Unix s UTC, {(rep['end_s'] - rep['start_s']) // 86400} days).",
        "",
        "## Recommendation",
        "",
    ]
    if recommended is None:
        lines.append(f"No policy kept its miss rate within {bar:.4f}; none is recommended.")
    else:
        row = table[table["policy"] == recommended].iloc[0]
        lines.append(
            f"**{recommended}**: {_num(row['kg_co2'])} kgCO2, miss rate {_pct(row['miss_rate'])}, "
            f"{int(row['stage2_calls'])} full re-scores, {int(row['moves'])} moves."
        )
    lines += [
        "",
        f"Rule: among deployable policies (not `pig`) whose miss rate is at most {bar:.4f} "
        f"(the {'place_once' if 'place_once' in policies else 'lowest'} miss rate plus the "
        f"allowance {sites.miss_allowance}), the lowest kgCO2 wins. Totals within 1e-9 kg tie; "
        "ties go to fewer full re-scores, then fewer moves, then lower miss rate, then the fixed "
        "policy order.",
        "",
        "## Ranking",
        "",
        "| rank | policy | kgCO2 | saving vs fcfs | saving vs place_once | miss rate | "
        "full re-scores | moves | eligible |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for r in table.itertuples(index=False):
        mark = " (recommended)" if r.recommended else ""
        lines.append(
            f"| {r.rank} | {r.policy}{mark} | {_num(r.kg_co2)} | {_pct(r.saving_vs_fcfs)} | "
            f"{_pct(r.saving_vs_place_once)} | {_pct(r.miss_rate)} | {int(r.stage2_calls)} | "
            f"{int(r.moves)} | {'' if r.eligible == '' else ('yes' if r.eligible else 'no')} |"
        )
    lines += [
        "",
        "`pig` sees the true carbon and actual runtimes, so it is a reference, never a choice.",
        "",
        "## Inputs",
        "",
        f"- Runtime quantiles: {json.dumps(rep['runtime_quantiles'], sort_keys=True)}",
        f"- Deadlines: {rep['deadlines']}",
        f"- Forecasts: {json.dumps(rep['forecast'], sort_keys=True)} ({rep['captures']} captures)",
        f"- Interval residuals: {rep['residuals']['mode']}, fitted on this same period",
        f"- Power: {json.dumps(rep['power'], sort_keys=True)}; planner: "
        f"{json.dumps(rep['planner'], sort_keys=True)}",
        f"- Regions: {json.dumps(rep['region_ids'], sort_keys=True)}",
        f"- Scenario hash: `{scenario.scenario_hash}`",
        "",
        "Policy parameters are the frozen ones of configs/policies.yaml (tuned on Indian grid data "
        "and the Alibaba trace), overridden by the sites file's `policies` block. One period is "
        "one sample: check the ranking on more than one week before acting on it.",
        "",
    ]
    return "\n".join(lines)


def evaluate(
    sites_path: Path,
    jobs_path: Path,
    carbon_path: Path,
    out: Path,
    forecast_path: Path | None = None,
    policies: list[str] | None = None,
) -> dict:
    """Build, run, rank, write, analyse. Returns `{recommended, table, out, analysis}`."""
    scenario, sites = build_scenario(sites_path, jobs_path, carbon_path, forecast_path)
    policies = list(ALL_POLICIES) if policies is None else policies
    out.mkdir(parents=True, exist_ok=True)
    metrics = run_policies(scenario, sites, policies, out)
    table, recommended, bar = rank(metrics, sites.miss_allowance)
    table.to_csv(out / "ranking.csv", index=False, lineterminator="\n")
    (out / "report.md").write_text(
        markdown(table, recommended, bar, scenario, sites, policies), encoding="utf-8"
    )
    (out / "inputs.json").write_text(
        json.dumps(scenario.build_report, indent=2, sort_keys=True, default=str) + "\n"
    )
    notes = analyse(out, table, recommended, [s.name for s in sites.sites], carbon_path)
    return {"recommended": recommended, "table": table, "out": out, "analysis": notes}
