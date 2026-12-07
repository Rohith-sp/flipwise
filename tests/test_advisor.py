"""`flipwise advise-serve` (PRD §13.7, R-ADV-*)."""

from __future__ import annotations

import copy
import json
import threading
import urllib.request
from pathlib import Path

import pytest

from flipwise.advisor import AdvisorClient, advise, handle, make_server
from flipwise.errors import ConfigError, DeploymentError

EX = Path(__file__).resolve().parents[1] / "examples" / "byod" / "advise_request.json"


@pytest.fixture
def body() -> dict:
    return json.loads(EX.read_text())


def test_advice_shape_r_adv_1(body: dict) -> None:
    """R-ADV-1: one decision per pending job, with the numbers behind it."""
    r = advise(body)
    ids = {d["job_id"] for d in r["decisions"]}
    assert ids == {j["job_id"] for j in body["pending"]}
    by = {d["job_id"]: d for d in r["decisions"]}
    assert by["n1"]["action"] == "place" and by["n2"]["action"] == "place"
    assert by["q1"]["action"] in ("keep", "move")
    for d in r["decisions"]:
        assert d["plan"]["site"] in {"north-dc", "west-dc", "south-dc"}
        assert d["plan"]["release_s"] % 1800 == 0
        assert d["plan"]["feasible"] is True
    moved = [s for d in r["decisions"] for s in d["steps"] if s["kind"] == "MOVE"]
    for s in moved:  # the gate and margin of PRD §10.5 held for every move
        assert s["S_a_kg"] - s["S_b_kg"] >= s["g_min_kg"] + s["theta_eff"] * s["w_ab_kg"]


def test_deterministic_r_adv_2(body: dict) -> None:
    """R-ADV-2: the same request gives the same response; key order does not matter."""
    a = advise(body)
    reordered = json.loads(json.dumps(body, sort_keys=True))
    assert json.dumps(a, sort_keys=True) == json.dumps(advise(reordered), sort_keys=True)


@pytest.mark.parametrize("policy", ["fcfs", "place_once", "periodic", "pred_error",
                                    "fixed_savings", "decision_flip"])  # fmt: skip
def test_every_policy(body: dict, policy: str) -> None:
    body["policy"] = policy
    r = advise(body)
    assert r["policy"] == policy
    if policy in ("fcfs", "place_once"):
        assert all(d["action"] in ("keep", "place") for d in r["decisions"])


def test_no_runtime_actual_r_adv_3(body: dict) -> None:
    """R-ADV-3: an actual runtime is refused (information boundary), and so is pig."""
    b = copy.deepcopy(body)
    b["pending"][0]["runtime_actual_s"] = 10
    with pytest.raises(ConfigError, match="unknown keys"):
        advise(b)
    body["policy"] = "pig"
    with pytest.raises(ConfigError, match="perfect"):
        advise(body)


@pytest.mark.parametrize(
    ("path", "value", "match"),
    [
        (("now_s",), "soon", "integer"),
        (("pending", 0, "gpu"), float("inf"), "finite"),
        (("pending", 0, "gpu"), 1000, "fits no site"),
        (("pending", 2, "deadline_s"), 0, "after arrival"),
        (("pending", 1, "placement", "site"), "mars", "unknown site"),
        (("running", 0, "start_s"), 2**39, "after now_s"),
        (("forecast", "capture_s"), 2**39, "future"),
        (("params", "theta"), "abc", "params"),
        (("policy",), "nope", "policy"),
    ],
)
def test_validation_r_adv_4(body: dict, path: tuple, value, match: str) -> None:
    """R-ADV-4: invalid requests give 400 with a message naming the field."""
    node = body
    for k in path[:-1]:
        node = node.setdefault(k, {}) if isinstance(k, str) else node[k]
    node[path[-1]] = value
    status, reply = handle("POST", "/advise", body)
    assert status == 400 and match in reply["message"]


def test_running_over_capacity(body: dict) -> None:
    body["running"].append(dict(body["running"][0], job_id="r3", gpu=6))
    with pytest.raises(ConfigError, match="capacity"):
        advise(body)


def test_http_round_trip_r_adv_5(body: dict) -> None:
    """R-ADV-5: the HTTP service gives the in-process answer; bad bodies are refused."""
    server = make_server("127.0.0.1", 0)
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}"
        client = AdvisorClient(url)
        assert client.health()["status"] == "ok"
        assert client.advise(body) == json.loads(json.dumps(advise(body)))
        with pytest.raises(DeploymentError, match="400"):
            client.advise({"now_s": 1})
        req = urllib.request.Request(url + "/advise", data=b"{}", method="POST",
                                     headers={"Content-Type": "text/plain"})  # fmt: skip
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(req, timeout=10)
        assert e.value.code == 415
        assert e.value.headers.get("Access-Control-Allow-Origin") is None
    finally:
        server.shutdown()
        server.server_close()
