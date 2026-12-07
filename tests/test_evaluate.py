"""`flipwise evaluate` and its input checks (PRD §13.7, R-EVAL-*)."""

from __future__ import annotations

import hashlib
import shutil
from pathlib import Path

import pandas as pd
import pytest

from flipwise.byod import build_scenario, load_carbon, load_sites
from flipwise.cli import main
from flipwise.errors import CarbonDataError, ConfigError
from flipwise.evaluate import evaluate, parse_policies, rank

EX = Path(__file__).resolve().parents[1] / "examples" / "byod"
QUICK = ["fcfs", "place_once", "decision_flip", "pig"]


def _copy(tmp_path: Path) -> Path:
    d = tmp_path / "in"
    shutil.copytree(EX, d)
    return d


def _digest(folder: Path) -> dict[str, str]:
    return {
        str(p.relative_to(folder)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(folder.rglob("*"))
        # manifest names python and platform; stats and metrics carry perf_counter timings
        if p.is_file() and p.name not in ("manifest.json", "policy_stats.json", "metrics.json")
    }


def test_example_end_to_end_r_eval_1(tmp_path: Path) -> None:
    """R-EVAL-1: the shipped example runs every policy and writes a ranked report."""
    out = tmp_path / "out"
    rc = main(["evaluate", "--sites", str(EX / "sites.yaml"), "--jobs", str(EX / "jobs.csv"),
               "--carbon", str(EX / "carbon.csv"), "--out", str(out)])  # fmt: skip
    assert rc == 0
    table = pd.read_csv(out / "ranking.csv")
    assert set(table["policy"]) == {
        "fcfs", "place_once", "periodic", "pred_error", "fixed_savings", "decision_flip", "pig"
    }  # fmt: skip
    assert table["recommended"].sum() == 1
    assert table.iloc[-1]["policy"] == "pig"
    assert "## Recommendation" in (out / "report.md").read_text()
    for p in table["policy"]:
        assert (out / "runs" / p / "jobs.csv").exists()


def test_deterministic_r_eval_2(tmp_path: Path) -> None:
    """R-EVAL-2: same inputs give byte-identical tables and run files."""
    a, b = tmp_path / "a", tmp_path / "b"
    for out in (a, b):
        evaluate(EX / "sites.yaml", EX / "jobs.csv", EX / "carbon.csv", out, policies=QUICK)
    assert _digest(a) == _digest(b)


def test_recommendation_rule_r_eval_3() -> None:
    """R-EVAL-3: lowest kg within the miss allowance; ties go to fewer full re-scores."""

    def m(kg: float, miss: float, s2: int = 0, moves: int = 0) -> dict:
        return {"kg_co2": kg, "miss_rate": miss, "stage2_calls": s2, "moves": moves,
                "completion": 1.0, "rescues": 0, "energy_kwh": 1.0,
                "intensity_g_per_kwh": 1.0}  # fmt: skip

    metrics = {
        "place_once": m(10.0, 0.02),
        "periodic": m(8.0, 0.05),  # lowest kg but misses too many
        "fixed_savings": m(9.0, 0.02, s2=100),
        "decision_flip": m(9.0, 0.03, s2=10),  # same kg, fewer re-scores: wins the tie
        "pig": m(1.0, 0.0),  # never recommended
    }
    table, rec, bar = rank(metrics, 0.01)
    assert rec == "decision_flip"
    assert bar == pytest.approx(0.03)
    assert table.iloc[0]["policy"] == "decision_flip"
    assert table.set_index("policy").loc["periodic", "eligible"] == 0


def test_policy_list() -> None:
    assert parse_policies("decision_flip,fcfs") == ["fcfs", "decision_flip"]
    with pytest.raises(ConfigError, match="unknown"):
        parse_policies("nope")


def test_forecast_file_r_eval_4(tmp_path: Path) -> None:
    """R-EVAL-4: an operator's own forecast captures replace the derived ones."""
    d = _copy(tmp_path)
    c = pd.read_csv(d / "carbon.csv")
    rows = []
    for cap in range(int(c.slot_s.min()) - 1800, int(c.slot_s.max()), 3 * 3600):
        w = c[(c.slot_s >= cap - cap % 1800) & (c.slot_s < cap + 2 * 86400)]
        rows.append(w.assign(capture_s=cap, g_per_kwh=w.g_per_kwh * 1.05))
    pd.concat(rows).to_csv(d / "forecast.csv", index=False)
    sc, _ = build_scenario(d / "sites.yaml", d / "jobs.csv", d / "carbon.csv", d / "forecast.csv")
    assert sc.build_report["forecast"] == "file"
    assert sc.forecast.captures[0] < sc.jobs[0].arrival_s


@pytest.mark.parametrize(
    ("edit", "err", "match"),
    [
        (lambda j, c: j.drop(columns=["runtime_s"]), ConfigError, "missing columns"),
        (lambda j, c: j.assign(gpu=j.gpu.where(j.index != 3, 999)), ConfigError, "fit no site"),
        (lambda j, c: j.assign(arrival_s=j.arrival_s + 0.5), ConfigError, "integer seconds"),
        (lambda j, c: j.assign(r_q05_s=60), ConfigError, "all four runtime quantiles"),
        (lambda j, c: j.assign(job_id="x"), ConfigError, "duplicate job_id"),
        (lambda j, c: j.assign(arrival_s=j.arrival_s + 10**8), ConfigError, "outside the carbon"),
        (lambda j, c: c.iloc[10:], CarbonDataError, "different periods"),
        (lambda j, c: c.drop(index=range(40, 45)), CarbonDataError, "gap longer"),
        (lambda j, c: c.assign(slot_s=c.slot_s + 60), CarbonDataError, "multiple of 1800"),
        (lambda j, c: c.assign(g_per_kwh=-1.0), CarbonDataError, "outside"),
        (lambda j, c: c[c.region != "grid-west"], CarbonDataError, "grid-west"),
    ],
)
def test_validation_errors_r_eval_5(tmp_path: Path, edit, err, match) -> None:
    """R-EVAL-5: bad inputs fail with a clear ConfigError or CarbonDataError."""
    d = _copy(tmp_path)
    jobs, carbon = pd.read_csv(d / "jobs.csv"), pd.read_csv(d / "carbon.csv")
    edited = edit(jobs, carbon)
    target = "carbon.csv" if "region" in edited.columns else "jobs.csv"
    edited.to_csv(d / target, index=False)
    with pytest.raises(err, match=match):
        build_scenario(d / "sites.yaml", d / "jobs.csv", d / "carbon.csv")


def test_sites_errors(tmp_path: Path) -> None:
    p = tmp_path / "s.yaml"
    p.write_text("datacentres: [{name: a, region: r, gpus: .nan, cpus: 1, mem_gb: 1}]\n")
    with pytest.raises(ConfigError, match="finite"):
        load_sites(p)
    p.write_text("datacentres: [{name: a, region: r, gpus: 1, cpus: 1}]\n")
    with pytest.raises(ConfigError, match="mem_gb"):
        load_sites(p)
    p.write_text("datacentres: []\nbogus: 1\n")
    with pytest.raises(ConfigError, match="unknown keys"):
        load_sites(p)


def test_carbon_gap_filled(tmp_path: Path) -> None:
    """Gaps of up to two slots are interpolated, as for the project's own truth (R-ING-4)."""
    d = _copy(tmp_path)
    c = pd.read_csv(d / "carbon.csv")
    c.drop(index=[40, 41]).to_csv(d / "carbon.csv", index=False)
    truth = load_carbon(d / "carbon.csv", load_sites(d / "sites.yaml"))
    assert truth["interpolated"].sum() == 2
