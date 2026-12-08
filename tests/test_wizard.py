"""`flipwise wizard`, job-log import, carbon sources and analysis (PRD §13.7, D79, R-WIZ-*)."""

from __future__ import annotations

import io
import json

import pandas as pd
import pytest

from flipwise import carbon_sources, wizard
from flipwise.carbon_sources import WEEK_S, gb_carbon, india_carbon, week_shift_s
from flipwise.errors import CarbonDataError, ConfigError
from flipwise.evaluate import evaluate
from flipwise.jobs_import import normalize, to_seconds

EX = wizard.EXAMPLE


def scripted(answers: list[str]):
    """An input function that replays answers and raises EOFError when they run out."""
    it = iter(answers)

    def ask(_prompt: str) -> str:
        try:
            return next(it)
        except StopIteration:
            raise EOFError from None

    return ask


def test_example_matches_evaluate_r_wiz_1(tmp_path):
    """R-WIZ-1: the wizard's run is exactly `evaluate` on the same files."""
    said: list[str] = []
    code = wizard.run(scripted(["2", str(tmp_path / "wz")]), said.append)
    assert code == 0
    ref = evaluate(EX / "sites.yaml", EX / "jobs.csv", EX / "carbon.csv", tmp_path / "ev")
    for name in ("ranking.csv", "report.md", "analysis.md"):
        assert (tmp_path / "wz" / name).read_bytes() == (tmp_path / "ev" / name).read_bytes()
    assert any(f"Recommended: {ref['recommended']}." in s for s in said)
    assert any("flipwise evaluate --sites" in s for s in said)


def test_job_log_import_r_wiz_2():
    """R-WIZ-2: Slurm-style columns, local times, durations and memory units become the jobs CSV;
    unreadable and duplicate rows are dropped and counted."""
    df = pd.DataFrame(
        {
            "JobID": ["a", "b", "c", "a"],
            "Submit": ["2025-01-13 09:00:00", "2025-01-13 10:30:00", "not a time", "2025-01-13"],
            "Elapsed": ["00:13:52", "1-02:00:00", "00:01:00", "00:01:00"],
            "AllocGPUS": ["0", "4", "1", "1"],
            "ReqMem": ["16384M", "1024M", "1M", "1M"],
        },
        dtype=str,
    )
    mapping = {"job_id": "JobID", "arrival": "Submit", "runtime": "Elapsed", "gpu": "AllocGPUS",
               "cpu": None, "mem": "ReqMem", "user": None}  # fmt: skip
    jobs, rep = normalize(df, mapping, tz="Asia/Kolkata", mem_unit="MB")
    assert list(jobs["job_id"]) == ["a", "b"]
    assert jobs["arrival_s"].tolist() == [1736739000, 1736744400]  # 09:00 IST = 03:30 UTC
    assert jobs["runtime_s"].tolist() == [832, 93600]
    assert jobs["mem_gb"].tolist() == [16.0, 1.0] and jobs["cpu"].tolist() == [1.0, 1.0]
    assert (rep["kept"], rep["dropped_unreadable"], rep["dropped_duplicate_id"]) == (2, 1, 1)
    # End and start times instead of a runtime; Unix milliseconds are recognised.
    df2 = pd.DataFrame({"t": ["1736739000000"], "s": ["1736739060000"], "e": ["1736739660000"]})
    j2, _ = normalize(df2, {"arrival": "t", "start": "s", "end": "e"})
    assert (j2["arrival_s"].iloc[0], j2["runtime_s"].iloc[0]) == (1736739000, 600)
    assert to_seconds(pd.Series(["90", "x"])).iloc[0] == 90
    with pytest.raises(ConfigError, match="runtime column or an end-time"):
        normalize(df, {"arrival": "Submit"})
    with pytest.raises(ConfigError, match="no column"):
        normalize(df, {"arrival": "Nope", "runtime": "Elapsed"})


def test_bundled_india_shift_r_wiz_3():
    """R-WIZ-3: the bundled series moves by whole weeks to cover the jobs, keeping the weekday,
    time of day and (when possible) the season; values are the bundled ones."""
    raw = carbon_sources.bundled_india()
    a, b = 1736726400, 1736726400 + 9 * 86400  # 13-22 Jan 2025
    df, rep = india_carbon(["india-north", "india-south"], a, b)
    assert sorted(df["region"].unique()) == ["india-north", "india-south"]
    assert df["slot_s"].min() == a and df["slot_s"].max() == b - 1800
    assert len(df) == 2 * 9 * 48
    shift = rep["shift_days"] * 86400
    assert shift % WEEK_S == 0 and rep["data_period_utc"][0].startswith("2024-01-1")
    back = df.assign(slot_s=df["slot_s"] - shift).merge(raw, on=["region", "slot_s"])
    assert len(back) == len(df) and (back["g_per_kwh_x"] == back["g_per_kwh_y"]).all()
    # A span longer than the data, and an unknown grid, are refused with clear errors.
    with pytest.raises(CarbonDataError, match="bundled Indian series covers"):
        week_shift_s(0, 400 * 86400, 0, 333 * 86400)
    with pytest.raises(CarbonDataError, match="unknown Indian grids"):
        india_carbon(["india-mars"], a, b)
    # Inside the data period nothing moves.
    assert week_shift_s(1690000000, 1690500000, 1678645800, 1707417000) == 0


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_gb_fetch_offline_r_wiz_4():
    """R-WIZ-4: GB API answers are parsed (national `actual` first, regional `forecast`), asked
    for in 14-day pieces, and short gaps are filled; no network is used."""
    a = 1736726400  # 2025-01-13 00:00 UTC
    urls: list[str] = []

    def stamp(t: int) -> str:
        return pd.Timestamp(t, unit="s", tz="UTC").strftime("%Y-%m-%dT%H:%MZ")

    def opener(url, timeout):
        urls.append(url)
        parts = url.split("/")
        regional = "regional" in parts
        f, t = (parts[5], parts[6]) if regional else (parts[4], parts[5])
        t0 = int(pd.Timestamp(f).timestamp())
        t1 = int(pd.Timestamp(t).timestamp())
        items = [{"from": stamp(s), "to": stamp(s + 1800),
                  "intensity": {"forecast": 100.0, "actual": None if regional else 50.0}}
                 for s in range(t0, t1, 1800) if s != a + 3600]  # fmt: skip
        body = {"data": {"regionid": 13, "data": items}} if regional else {"data": items}
        return _Resp(json.dumps(body).encode())

    df, _ = gb_carbon(["gb-national", "london"], a, a + 20 * 86400, opener=opener)
    nat = df[df["region"] == "gb-national"]["g_per_kwh"]
    assert (nat == 50.0).all() and (df[df["region"] == "london"]["g_per_kwh"] == 100.0).all()
    assert len(df) == 2 * 20 * 48 and len(urls) == 4  # two 14-day pieces per region
    with pytest.raises(CarbonDataError, match="unknown GB regions"):
        gb_carbon(["atlantis"], a, a + 86400, opener=opener)


def test_prompts_reask_and_cancel_r_wiz_5(tmp_path):
    """R-WIZ-5: wrong answers are asked again; q or end of input stops cleanly with exit 1."""
    said: list[str] = []
    answers = ["9", "x", "1", str(tmp_path), str(tmp_path / "missing.csv"), "q"]
    assert wizard.run(scripted(answers), said.append) == 1
    assert any("Type a number from 1 to 3" in s for s in said)
    assert any("No file at" in s for s in said)
    assert said[-1].startswith("\nStopped")
    assert wizard.run(scripted([]), said.append) == 1  # Ctrl-D at the first question


def test_templates_and_analysis_r_wiz_6(tmp_path):
    """R-WIZ-6: templates are the example files; `analysis.md` is written by evaluate and is a
    function of the inputs (byte-identical on a rerun)."""
    folder = tmp_path / "t"
    assert wizard.run(scripted(["3", str(folder)]), lambda *_: None) == 0
    for name in wizard.EXAMPLE_FILES:
        assert (folder / name).read_bytes() == (EX / name).read_bytes()
    r1 = evaluate(EX / "sites.yaml", EX / "jobs.csv", EX / "carbon.csv", tmp_path / "a",
                  policies=["fcfs", "place_once", "decision_flip"])  # fmt: skip
    r2 = evaluate(EX / "sites.yaml", EX / "jobs.csv", EX / "carbon.csv", tmp_path / "b",
                  policies=["fcfs", "place_once", "decision_flip"])  # fmt: skip
    text = (tmp_path / "a" / "analysis.md").read_text()
    assert text == (tmp_path / "b" / "analysis.md").read_text()
    for heading in ("Is the lead real?", "Day by day", "Where the jobs ran", "How clean",
                    "What it cost"):  # fmt: skip
        assert f"## {heading}" in text
    assert r1["analysis"] == r2["analysis"] and any("vs fcfs" in s for s in r1["analysis"])


def test_cli_lists_wizard():
    from flipwise.cli import build_parser

    assert "wizard" in build_parser().format_help()
