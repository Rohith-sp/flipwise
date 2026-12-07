"""make_figures: tiny synthetic CSVs build figures; missing inputs skip without crashing."""

import importlib.util
from pathlib import Path

import pandas as pd

spec = importlib.util.spec_from_file_location(
    "make_figures", Path(__file__).parent.parent / "scripts" / "make_figures.py"
)
mf = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mf)


def test_missing_inputs_skip(tmp_path, capsys):
    mf.main(["--out", str(tmp_path / "o"), "--root", str(tmp_path)])
    assert "SKIP" in capsys.readouterr().out
    assert (tmp_path / "o" / "README.md").exists()


def test_cost_and_scaling_figures(tmp_path):
    docs = tmp_path / "docs" / "test_results"
    docs.mkdir(parents=True)
    pd.DataFrame(
        {
            "policy": ["a", "b"],
            "kg_co2": [1.0, 2.0],
            "stage2_calls": [3, 4],
            "moves": [1, 2],
            "scheduler_placement_s": [1.0, 2.0],
            "scheduler_screen_s": [0.1, 0.2],
            "scheduler_rescore_s": [0.5, 0.5],
            "scheduler_rescue_s": [0.0, 0.1],
        }
    ).to_csv(docs / "summary.csv", index=False)
    sc = tmp_path / "scale.csv"
    pd.DataFrame(
        {
            "policy": ["a"] * 3,
            "mean_waiting_jobs": [10, 100, 1000],
            "ops_profile_builds": [5, 50, 500],
            "ops_start_queries": [20, 200, 2000],
        }
    ).to_csv(sc, index=False)
    rg = tmp_path / "regions.csv"
    pd.DataFrame(
        {
            "sites": [3, 5],
            "policy": ["a", "a"],
            "ops_profile_builds": [10, 15],
            "ops_start_queries": [100, 170],
        }
    ).to_csv(rg, index=False)
    out = tmp_path / "o"
    args = ["--out", str(out), "--root", str(tmp_path), "--scaling", str(sc), "--regions", str(rg)]
    mf.main(args)
    # fig7 and fig8 compare growth of operation counts, not CPU seconds (D71, D73).
    for n in ["fig2_cost", "fig3_carbon_vs_cost", "fig7_load_scaling", "fig8_region_scaling"]:
        assert (out / f"{n}.png").exists() and (out / f"{n}.pdf").exists()
