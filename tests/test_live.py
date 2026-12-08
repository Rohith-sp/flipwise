"""Live demo mode (PRD §13.6, D60): refactor safety, submitted jobs, history, HTTP API."""

import dataclasses
import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from flipwise.dcservice import DC_SITES
from flipwise.live import LiveSession, make_handler, scenario_factory
from flipwise.models import DcConfig
from flipwise.policies import make_policy
from flipwise.simulator import Simulator
from flipwise.sites import site_name

TOY = Path(__file__).parent / "fixtures" / "toy"
POLICIES = ["decision_flip", "fixed_savings", "periodic", "pred_error", "place_once"]


def _session(speed: float = 1800.0) -> LiveSession:
    session = LiveSession(scenario_factory(None, TOY), None, POLICIES, speed)
    session.paused = True  # tests drive the clock with skip_hours, not wall time
    return session


def test_live_run_equals_stepwise_advance():
    """Splitting `run` into start/advance/result must not change events or decisions."""
    sc = scenario_factory(None, TOY)()
    whole = Simulator(sc, make_policy("decision_flip")).run()
    sim = Simulator(sc, make_policy("decision_flip"))
    sim.start()
    t = sc.start_s
    while not sim.advance(t):
        t += 900
    parts = sim.result()
    assert parts.events == whole.events
    assert parts.decisions == whole.decisions


def test_live_submitted_job_placed_by_every_policy():
    s = _session()
    job_id = s.submit({"runtime_h": 1, "gpus": 1})["job_id"]
    s.control({"skip_hours": 6})
    story = s.job(job_id)
    assert set(story["by_policy"]) == set(POLICIES)
    for view in story["by_policy"].values():
        assert view["datacentre"] is not None
        assert view["decisions"]
    with pytest.raises(KeyError):
        s.job("USER-99")


def test_live_skip_hours_advances_clock_and_history():
    s = _session()
    before = len(s.get_history()["policies"]["decision_flip"])
    t0 = s.clock()["sim_time_s"]
    s.control({"skip_hours": 3})
    assert s.clock()["sim_time_s"] > t0
    hist = s.get_history()["policies"]["decision_flip"]
    assert len(hist) >= before + 5  # 3 h = 6 half hours
    assert {"kg_co2", "moves", "dcs"} <= set(hist[-1])
    assert len(hist[-1]["dcs"]) == 3
    newer = s.get_history(hist[2]["t"])["policies"]["decision_flip"]
    assert newer == hist[3:]


def _five_site_session() -> LiveSession:
    """The toy on five sites (D69): regions 1, 2, 3, 1, 3; dc3 is bigger than the rest."""
    toy = scenario_factory(None, TOY)()
    dcs = [DcConfig(i, r, 8 if i == 3 else 4, 32, 100) for i, r in enumerate([1, 2, 3, 1, 3])]
    sc = dataclasses.replace(toy, dcs=dcs)
    session = LiveSession(lambda: sc, None, POLICIES[:2], 1800.0)
    session.paused = True
    return session


def test_live_site_count_agnostic_names_and_history():
    """D69: live takes the site count from the scenario and names sites by dc_id, so two sites
    on one grid keep their own names; a layout that does not match the table falls back."""
    s = _five_site_session()
    sites = s.status()["sites"]
    assert [x["dc_id"] for x in sites] == [0, 1, 2, 3, 4]
    assert [x["short"] for x in sites] == [
        "Delhi NCR",
        "Mumbai",
        "Chennai",
        "Datacentre 3",
        "Hyderabad",
    ]
    assert sites[3]["grid"] == "Northern grid" and sites[3]["capacity"]["gpus"] == 8
    assert len(s.status()["carbon"]) == 5
    s.control({"skip_hours": 2})
    assert len(s.get_history()["policies"]["decision_flip"][-1]["dcs"]) == 5
    assert len(s.lanes()["datacentres"]) == 5 and s.dc(4)["name"] == "Hyderabad (Southern grid)"


def test_live_submit_fits_any_site_not_only_dc0():
    """D69: a job needs one site that can hold it; dc0 being small must not refuse it."""
    s = _five_site_session()
    assert s.submit({"runtime_h": 1, "gpus": 6})["job_id"] == "USER-1"
    with pytest.raises(ValueError, match="largest of the 5 datacentres has 8 GPUs"):
        s.submit({"runtime_h": 1, "gpus": 9})


def test_site_names_shared_with_dc_service():
    assert site_name(4, 3) == "Hyderabad (Southern grid)"
    assert site_name(4, 1) == "Datacentre 4 (Northern grid)"
    assert DC_SITES[3] == ("Kolkata", "Eastern grid")


def _call(base: str, path: str, body: dict | None = None):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(
        base + path, data=data, headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, r.headers.get("Content-Type"), r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers.get("Content-Type"), e.read()


def test_live_why_view_fields_and_assets():
    """D66: the 'why this job moved' card and tour need no API change: every decision already
    carries the gate numbers, and the new static files are served."""
    s = _session()
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(s))
    base = f"http://127.0.0.1:{server.server_address[1]}"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        _call(base, "/jobs", {"runtime_h": 1})
        s.control({"skip_hours": 2})
        by_policy = json.loads(_call(base, "/jobs/USER-1")[2])["by_policy"]
        decisions = [d for v in by_policy.values() for d in v["decisions"]]
        assert decisions
        for key in (
            "kind",
            "from",
            "to",
            "to_slot",
            "from_slot",
            "S_a_kg",
            "S_b_kg",
            "g_min_kg",
            "w_ab_kg",
            "theta",
            "reason",
        ):
            assert key in decisions[0]
        for asset in ("/static/js/tour.js", "/static/js/util.js", "/static/js/guide.js"):
            code, _, body = _call(base, asset)
            assert code == 200 and body
        assert b"whyCard" in _call(base, "/static/js/util.js")[2]
    finally:
        server.shutdown()
        server.server_close()
        s.closed.set()
        thread.join(timeout=5)


def test_live_http_smoke():
    s = _session()
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(s))
    base = f"http://127.0.0.1:{server.server_address[1]}"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        assert _call(base, "/status")[0] == 200
        code, _, body = _call(base, "/jobs", {"runtime_h": 1})
        assert code == 201 and json.loads(body)["job_id"] == "USER-1"
        s.control({"skip_hours": 2})
        code, _, body = _call(base, "/jobs/USER-1")
        assert code == 200 and "by_policy" in json.loads(body)
        code, _, body = _call(base, "/health")
        dcs = json.loads(body)["datacentres"]
        assert code == 200 and dcs[0]["url"] == "in-process" and not dcs[0]["remote"]
        assert dcs[0]["requests"] > 0
        assert _call(base, "/history?since=0")[0] == 200
        code, ctype, body = _call(base, "/")
        assert code == 200 and ctype.startswith("text/html") and b"Flipwise live" in body
        for bad in (
            "/../../etc/passwd",
            "/static/../../../etc/passwd",
            "/static/..%2f..%2f..%2fetc/passwd",
            "/static/%2e%2e/%2e%2e/pyproject.toml",
        ):
            assert _call(base, bad)[0] == 404
    finally:
        server.shutdown()
        server.server_close()
        s.closed.set()
        thread.join(timeout=5)


def test_live_stream_feed_tags_decisions_with_policy():
    s = _session()
    last = s.feed.last_id
    s.submit({"runtime_h": 1})
    s.control({"skip_hours": 2})
    events = s.feed.after(last, 0.0)
    assert [e[0] for e in events] == sorted(e[0] for e in events)
    decisions = [e[2] for e in events if e[1] == "decision"]
    assert {d["policy"] for d in decisions} >= {"decision_flip", "place_once"}


def test_live_activity_groups_decisions_per_forecast_update():
    s = _session()
    s.control({"skip_hours": 6})
    for policy in ("decision_flip", "fixed_savings"):
        rows = s.activity(policy)
        assert rows and [r["t"] for r in rows] == sorted(r["t"] for r in rows)
        for r in rows:
            assert r["checked"] >= r["screen_skipped"] + r["moved"] + r["rescored_kept"]
        assert s.activity(policy, rows[-1]["t"]) == []
        assert s.activity(policy, rows[0]["t"]) == rows[1:]
    flip_kinds = sum(r["screen_skipped"] for r in s.activity("decision_flip"))
    log = sum(1 for d in s.sims["decision_flip"].decisions if d["kind"] == "SCREEN_FAIL")
    assert flip_kinds <= log
    with pytest.raises(KeyError):
        s.activity("nope")


def test_live_lanes_list_jobs_per_datacentre_capped():
    s = _session()
    s.submit({"runtime_h": 1, "gpus": 1})
    s.control({"skip_hours": 1})
    lanes = s.lanes("decision_flip")
    assert len(lanes["datacentres"]) == 3
    seen = [j for dc in lanes["datacentres"] for k in ("planned", "queued", "running")
            for j in dc[k]["jobs"]]  # fmt: skip
    assert seen and all(len(j["job_id"]) <= 8 and "moved" in j for j in seen)
    assert any(j["user_job"] for j in seen)
    for dc in lanes["datacentres"]:
        assert all(len(dc[k]["jobs"]) <= 60 for k in ("planned", "queued", "running"))
    with pytest.raises(KeyError):
        s.lanes("nope")


def test_live_validation_replicates_play_in_turn():
    """Replicates follow one another; user jobs are per replicate (live-mode design, D60)."""
    factory = scenario_factory(None, TOY)
    reps = [("rep_a", factory), ("rep_b", factory)]
    s = LiveSession(factory, None, ["decision_flip", "fixed_savings"], 1800.0, None, reps)
    s.paused = True
    assert s.clock()["replicate"] == {"name": "rep_a", "index": 1, "total": 2,
                                      "building": False, "notes": []}  # fmt: skip
    s.submit({"runtime_h": 1})
    s.control({"skip_hours": 7 * 24})
    assert s.step() is False  # all finished replicate 1: step builds replicate 2
    info = s.clock()["replicate"]
    assert (info["name"], info["index"]) == ("rep_b", 2)
    assert s.user_jobs == [] and info["notes"]
    assert s.clock()["finished"] is False
    s.control({"skip_hours": 7 * 24})
    assert s.step() is True and s.clock()["finished"] is True


def test_live_cli_refuses_test_split():
    import argparse

    from flipwise.cli import _cmd_live
    from flipwise.errors import ConfigError

    with pytest.raises(ConfigError, match="once only"):
        _cmd_live(argparse.Namespace(split="test"))


@pytest.mark.parametrize(
    "body",
    [
        {"runtime_h": float("inf")},
        {"runtime_h": float("nan")},
        {"runtime_h": 1, "deadline_h": 10**9},
        {"runtime_h": 1, "gpu_util": float("nan")},
    ],
)
def test_live_submit_refuses_non_finite_or_huge_numbers(body):
    """inf overflowed int() and NaN slipped past every comparison; both are now a 400."""
    s = _session()
    with pytest.raises(ValueError):
        s.submit(body)
    assert s.user_jobs == []


def test_live_submit_keeps_only_parsed_fields():
    """The raw body is untrusted and is echoed by GET /jobs/<id>; only parsed values are kept."""
    s = _session()
    job_id = s.submit({"runtime_h": 1, "note": "<img src=x onerror=alert(1)>"})["job_id"]
    assert "note" not in s.submitted[job_id]
    assert s.submitted[job_id]["runtime_h"] == 1.0
