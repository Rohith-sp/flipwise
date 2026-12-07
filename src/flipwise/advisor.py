"""`flipwise advise-serve`: an HTTP advisor an external scheduler calls (PRD §13.7, D76).

Each `POST /advise` describes the scheduler's world at one instant: sites, the current carbon
forecast, running jobs and pending (not yet started) jobs. The advisor rebuilds that instant as a
simulator state and asks the chosen policy what it would do, through the same planner,
feasibility checks and policy code the simulation uses (PRD §11, rule 5). Nothing is kept between
requests, so the same request always gives the same response (R-ADV-2).

Order within a request follows the simulator's same-time event order (PRD §8.4): first the
carbon update (rescue and re-planning of jobs that already have a plan), then the arrival of each
new job, in the tie order `(deadline_s, arrival_s, job_id)`. Every decision is applied before the
next is made, so later jobs see the congestion earlier ones create (R-TRIG-8).

Information boundary (PRD §8.7): the request carries runtime estimates only, never an actual
runtime, and no carbon truth; `pig`, which needs both, is refused.
"""

from __future__ import annotations

import hashlib
import json
import sys
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler
from urllib.parse import urlsplit

import pandas as pd

from flipwise import planner
from flipwise.byod import (
    MAX_G_PER_KWH,
    finite,
    integer,
    parse_planner,
    parse_power,
    parse_site_list,
    region_ids,
)
from flipwise.carbon import WIDEST_BUCKET, ForecastStore, Residuals, Truth
from flipwise.config import canonical_json
from flipwise.energy import PowerModel
from flipwise.errors import CarbonDataError, ConfigError, DeploymentError
from flipwise.evaluate import frozen_params
from flipwise.models import SLOT_S, DcConfig, Job, JobState, floor_to_slot
from flipwise.planner import PlannerParams
from flipwise.policies import POLICIES, Replanner, make_policy
from flipwise.simulator import Scenario, Simulator
from flipwise.webstatic import BodyError, QuietHTTPServer, read_json_body

ADVISOR_VERSION = 1
DEFAULT_ADVISOR_PORT = 8090
MAX_JOBS = 2000  # pending + running; each pending job scores sites × 48 slots
MAX_SLOTS_PER_REGION = 14 * 48
MAX_TIME_S = 2**40  # far past any real Unix time; refuses garbage before it reaches the planner
ADVISABLE = tuple(p for p in POLICIES if p != "pig")
TOP_KEYS = {
    "now_s", "policy", "params", "sites", "power", "planner", "residuals", "forecast", "running",
    "pending",
}  # fmt: skip
JOB_KEYS = {
    "job_id", "user", "gpu", "cpu", "mem_gb", "arrival_s", "deadline_s", "runtime_estimate_s",
    "r_q05_s", "r_q50_s", "r_q90_s", "r_q95_s", "placement", "n_moves", "last_rescored_s",
    "site", "start_s",
}  # fmt: skip
QUANTS = ("r_q05_s", "r_q50_s", "r_q90_s", "r_q95_s")


def _keys(d: object, allowed: set[str], where: str) -> dict:
    if not isinstance(d, dict):
        raise ConfigError(f"{where}: expected an object")
    unknown = sorted(set(d) - allowed)
    if unknown:
        raise ConfigError(f"{where}: unknown keys {unknown}")
    return d


def _need(d: dict, key: str, where: str):
    if key not in d:
        raise ConfigError(f"{where}: missing required key {key!r}")
    return d[key]


def _quantiles(d: dict, where: str) -> tuple[int, int, int, int]:
    """Four runtime quantiles, or one `runtime_estimate_s` used for all four."""
    given = [k for k in QUANTS if k in d]
    if given and "runtime_estimate_s" in d:
        raise ConfigError(f"{where}: give runtime_estimate_s or the four r_q*_s, not both")
    if "runtime_estimate_s" in d:
        r = integer(d["runtime_estimate_s"], f"{where}.runtime_estimate_s", 1, 365 * 86400)
        return r, r, r, r
    if len(given) != len(QUANTS):
        raise ConfigError(f"{where}: needs runtime_estimate_s or all of {list(QUANTS)}")
    q = tuple(integer(d[k], f"{where}.{k}", 1, 365 * 86400) for k in QUANTS)
    if list(q) != sorted(q):
        raise ConfigError(f"{where}: expected r_q05_s ≤ r_q50_s ≤ r_q90_s ≤ r_q95_s")
    return q  # type: ignore[return-value]


def _job_id(d: dict, where: str, seen: set[str]) -> str:
    jid = _need(d, "job_id", where)
    if not isinstance(jid, str) or not jid or len(jid) > 128:
        raise ConfigError(f"{where}.job_id: expected a non-empty string (≤ 128 chars)")
    if jid in seen:
        raise ConfigError(f"duplicate job_id {jid!r}")
    seen.add(jid)
    return jid


def _forecast(body: dict, now_s: int, regions: dict[str, int]) -> tuple[ForecastStore, int]:
    fc = _keys(_need(body, "forecast", "request"), {"capture_s", "regions"}, "forecast")
    capture = integer(fc.get("capture_s", now_s), "forecast.capture_s", 0, MAX_TIME_S)
    if capture > now_s:
        raise ConfigError("forecast.capture_s: a forecast from the future is not allowed (§8.7)")
    by_region = _keys(_need(fc, "regions", "forecast"), set(regions), "forecast.regions")
    missing = sorted(set(regions) - set(by_region))
    if missing:
        raise ConfigError(f"forecast.regions: no forecast for regions {missing} used by a site")
    rows = []
    for name in sorted(by_region):
        series = by_region[name]
        where = f"forecast.regions.{name}"
        if not isinstance(series, list) or not series:
            raise ConfigError(f"{where}: expected a non-empty list of [slot_s, g_per_kwh]")
        if len(series) > MAX_SLOTS_PER_REGION:
            raise ConfigError(f"{where}: at most {MAX_SLOTS_PER_REGION} slots")
        seen = set()
        for i, pair in enumerate(series):
            if not isinstance(pair, list) or len(pair) != 2:
                raise ConfigError(f"{where}[{i}]: expected [slot_s, g_per_kwh]")
            k = integer(pair[0], f"{where}[{i}].slot_s", 0, MAX_TIME_S)
            if k % SLOT_S:
                raise ConfigError(f"{where}[{i}].slot_s: expected a multiple of {SLOT_S}")
            if k in seen:
                raise ConfigError(f"{where}: slot {k} appears twice")
            seen.add(k)
            g = finite(pair[1], f"{where}[{i}].g_per_kwh", 0.0, MAX_G_PER_KWH)
            rows.append((regions[name], k, capture, g))
        if max(seen) < floor_to_slot(now_s):
            raise ConfigError(f"{where}: every slot is in the past; send slots from now on")
    df = pd.DataFrame(rows, columns=["region_id", "slot_utc", "capture_utc", "forecast_g_per_kwh"])
    cov = pd.DataFrame(
        [(capture, "advise", int(df["slot_utc"].min()), int(df["slot_utc"].max()))],
        columns=["capture_utc", "endpoint", "window_first_utc", "window_last_utc"],
    )
    return ForecastStore(df, cov, sorted(regions.values())), capture


def _residuals(raw: object) -> Residuals:
    """Per lead-bucket quantiles of `truth − forecast` in g/kWh (PRD §6.8); zero when absent."""
    if raw is None:
        return Residuals()
    r = _keys(raw, {"e05", "e95"}, "residuals")
    out = []
    for key in ("e05", "e95"):
        v = _need(r, key, "residuals")
        if not isinstance(v, list) or len(v) != WIDEST_BUCKET + 1:
            raise ConfigError(f"residuals.{key}: expected {WIDEST_BUCKET + 1} numbers, one per "
                              "lead bucket [0,6h) [6,12h) [12,24h) [24h,∞)")  # fmt: skip
        out.append(tuple(finite(x, f"residuals.{key}", -MAX_G_PER_KWH, MAX_G_PER_KWH) for x in v))
    if any(lo > hi for lo, hi in zip(*out, strict=True)):
        raise ConfigError("residuals: expected e05 ≤ e95 in every bucket")
    return Residuals(out[0], out[1])


class Advice:
    """One request rebuilt as a simulator state, then advised."""

    def __init__(self, body: dict) -> None:
        body = _keys(body, TOP_KEYS, "request")
        self.now_s = integer(_need(body, "now_s", "request"), "now_s", 0, MAX_TIME_S)
        self.policy_name = body.get("policy", "decision_flip")
        if self.policy_name not in ADVISABLE:
            raise ConfigError(f"policy: expected one of {list(ADVISABLE)}; pig needs perfect "
                              "information no scheduler has")  # fmt: skip
        params = body.get("params") or {}
        if not isinstance(params, dict):
            raise ConfigError("params: expected an object of policy parameters")
        for k, v in params.items():
            if not isinstance(v, str | bool) and not isinstance(v, int | float):
                raise ConfigError(f"params.{k}: expected a number, boolean or string")
            if isinstance(v, int | float) and not isinstance(v, bool):
                finite(v, f"params.{k}", -1e12, 1e12)
        self.params = {**(frozen_params().get(self.policy_name) or {}), **params}
        self.sites = parse_site_list(_need(body, "sites", "request"), "sites")
        self.site_index = {s.name: i for i, s in enumerate(self.sites)}
        self.regions = region_ids(self.sites)
        power = parse_power(body.get("power"))
        self.planner_cfg = parse_planner(body.get("planner"))
        forecast, self.capture_s = _forecast(body, self.now_s, self.regions)
        running = body.get("running") or []
        pending = _need(body, "pending", "request")
        if not isinstance(running, list) or not isinstance(pending, list):
            raise ConfigError("running and pending: expected lists of jobs")
        if len(running) + len(pending) > MAX_JOBS:
            raise ConfigError(f"at most {MAX_JOBS} running and pending jobs in one request")
        seen: set[str] = set()
        self.running = [self._running(d, i, seen) for i, d in enumerate(running)]
        self.pending = [self._pending(d, i, seen) for i, d in enumerate(pending)]
        dcs = [
            DcConfig(i, self.regions[s.region], s.gpus, s.cpus, s.mem_gb, s.pue)
            for i, s in enumerate(self.sites)
        ]
        jobs = [j for j, _ in self.running] + [j for j, _ in self.pending]
        empty_truth = pd.DataFrame(columns=["region_id", "slot_utc", "truth_g_per_kwh"])
        self.scenario = Scenario(
            name="advise",
            jobs=jobs,
            dcs=dcs,
            forecast=forecast,
            truth=Truth(empty_truth),  # the advisor never sees truth (PRD §8.7)
            power=PowerModel(power["p_gpu_kw"], power["p_cpu_kw"]),
            start_s=self.now_s,
            end_s=self.now_s + 1,
            params=PlannerParams(self.planner_cfg["h_defer_s"], self.planner_cfg["feasibility"]),
            residuals=_residuals(body.get("residuals")),
            scenario_hash=hashlib.sha256(canonical_json(body).encode()).hexdigest(),
        )

    def _site(self, d: dict, key: str, where: str) -> int:
        name = _need(d, key, where)
        if name not in self.site_index:
            raise ConfigError(f"{where}.{key}: unknown site {name!r}")
        return self.site_index[name]

    def _resources(self, d: dict, where: str) -> tuple[float, float, float]:
        return tuple(  # type: ignore[return-value]
            finite(_need(d, k, where), f"{where}.{k}", 0.0, hi)
            for k, hi in (("gpu", 1e6), ("cpu", 1e7), ("mem_gb", 1e9))
        )

    def _running(self, d: object, i: int, seen: set[str]) -> tuple[Job, int]:
        where = f"running[{i}]"
        d = _keys(d, JOB_KEYS, where)
        jid = _job_id(d, where, seen)
        gpu, cpu, mem = self._resources(d, where)
        start = integer(_need(d, "start_s", where), f"{where}.start_s", 0, MAX_TIME_S)
        if start > self.now_s:
            raise ConfigError(f"{where}.start_s: a running job cannot start after now_s")
        q = _quantiles(d, where)
        dc = self._site(d, "site", where)
        # runtime_actual_s is unknown to a scheduler and never read here; 0 is a placeholder
        # the datacentre only uses for an end time nobody asks for (PRD §8.7).
        job = Job(jid, str(d.get("user", "default")), start, gpu, cpu, mem, *q,
                  deadline_s=MAX_TIME_S, runtime_actual_s=0)  # fmt: skip
        job.start_s = start
        return job, dc

    def _pending(self, d: object, i: int, seen: set[str]) -> tuple[Job, dict | None]:
        where = f"pending[{i}]"
        d = _keys(d, JOB_KEYS, where)
        jid = _job_id(d, where, seen)
        gpu, cpu, mem = self._resources(d, where)
        arrival = integer(_need(d, "arrival_s", where), f"{where}.arrival_s", 0, MAX_TIME_S)
        if arrival > self.now_s:
            raise ConfigError(f"{where}.arrival_s: the job has not arrived yet (after now_s)")
        deadline = integer(_need(d, "deadline_s", where), f"{where}.deadline_s", 0, MAX_TIME_S)
        if deadline <= arrival:
            raise ConfigError(f"{where}.deadline_s: must be after arrival_s")
        q = _quantiles(d, where)
        if not any(gpu <= s.gpus and cpu <= s.cpus and mem <= s.mem_gb for s in self.sites):
            raise ConfigError(f"{where}: the job fits no site")
        job = Job(jid, str(d.get("user", "default")), arrival, gpu, cpu, mem, *q,
                  deadline_s=deadline, runtime_actual_s=0)  # fmt: skip
        job.n_moves = integer(d.get("n_moves", 0), f"{where}.n_moves", 0, 10**6)
        place = d.get("placement")
        plan = None
        if place is not None:
            p = _keys(place, {"site", "release_s", "queued"}, f"{where}.placement")
            queued = p.get("queued", False)
            if not isinstance(queued, bool):
                raise ConfigError(f"{where}.placement.queued: expected true or false")
            dc = self._site(p, "site", f"{where}.placement")
            default = floor_to_slot(self.now_s) if queued else None
            release = p.get("release_s", default)
            if release is None:
                raise ConfigError(f"{where}.placement.release_s: required for a planned job")
            release = integer(release, f"{where}.placement.release_s", 0, MAX_TIME_S)
            if release % SLOT_S:
                raise ConfigError(f"{where}.placement.release_s: expected a multiple of {SLOT_S}")
            if queued and release > self.now_s:
                raise ConfigError(f"{where}.placement: a queued job was released at or before now")
            if not queued and release < floor_to_slot(self.now_s):
                raise ConfigError(f"{where}.placement.release_s: a planned release in a past slot "
                                  "means the job is already queued; send queued: true")  # fmt: skip
            plan = {"dc": dc, "release": release, "queued": queued}
        last = d.get("last_rescored_s")
        plan_last = (
            None if last is None else integer(last, f"{where}.last_rescored_s", 0, self.now_s)
        )
        return job, (plan if plan is None else {**plan, "last_rescored_s": plan_last})

    # ---- the advice ----------------------------------------------------------------------
    def run(self) -> dict:
        try:
            policy = make_policy(self.policy_name, **self.params)
        except (TypeError, ValueError) as e:  # e.g. theta "abc": float() fails in __init__
            raise ConfigError(f"params: {e}") from None
        sim = Simulator(self.scenario, policy, debug=True)
        sim.now_s = self.now_s
        sim.vintage = self.scenario.forecast.at(self.capture_s)
        self._install(sim, policy)
        before = {j.job_id: (sim.jobs[j.job_id].dc_id, sim.jobs[j.job_id].release_slot)
                  for j, _ in self.pending}  # fmt: skip
        # Same-time order of PRD §8.4: the carbon update first, then arrivals.
        for d in policy.on_carbon_update(sim.view):
            sim._apply(d)
        if policy.tick_s is not None:
            for d in policy.on_tick(sim.view):
                sim._apply(d)
        new = sorted(
            (sim.jobs[j.job_id] for j, plan in self.pending if plan is None),
            key=lambda j: (j.deadline_s, j.arrival_s, j.job_id),
        )
        for job in new:
            sim._apply(policy.on_arrival(sim.view, job.job_id))
        return self._response(sim, before, {j.job_id for j in new})

    def _install(self, sim: Simulator, policy) -> None:
        """Put running, queued and planned jobs where the request says they are."""
        by_dc: dict[int, list[Job]] = {}
        for job, dc in self.running:
            by_dc.setdefault(dc, []).append(job)
        for dc, jobs in sorted(by_dc.items()):
            client = sim.clients[dc]
            for job in sorted(jobs, key=lambda j: (j.start_s, j.job_id)):
                sj = sim.jobs[job.job_id]
                client.enqueue(job.start_s, job.job_id, sj.request, 0)
                started = client.dispatch(job.start_s)
                if [s.job_id for s in started] != [job.job_id]:
                    raise ConfigError(f"running jobs at site {self.sites[dc].name!r} use more "
                                      "than its capacity")  # fmt: skip
                sj.state, sj.dc_id, sj.start_s = JobState.RUNNING, dc, job.start_s
        for job, plan in self.pending:
            if plan is None:
                continue
            sj = sim.jobs[job.job_id]
            sj.dc_id, sj.release_slot = plan["dc"], plan["release"]
            sj.placed_at_s = self.now_s
            if plan["queued"]:
                sim.clients[plan["dc"]].enqueue(self.now_s, job.job_id, sj.request, 0)
                sj.state = JobState.QUEUED
            else:
                sj.state = JobState.PLACED
                sim.placed_at[plan["dc"]].add(job.job_id)
            sim.pending_ids.add(job.job_id)
            if plan["last_rescored_s"] is not None and isinstance(policy, Replanner):
                policy.last_rescore[job.job_id] = plan["last_rescored_s"]
        for dc in sim.clients:
            sim._touch(dc)

    def _response(self, sim: Simulator, before: dict, new: set[str]) -> dict:
        steps: dict[str, list[dict]] = {}
        for rec in sim.decisions:
            steps.setdefault(rec["job_id"], []).append(
                {
                    "kind": rec["kind"],
                    "reason": rec["reason"] or None,
                    "from_site": self._name(rec["from_dc"]),
                    "from_release_s": rec["from_slot"],
                    "to_site": self._name(rec["to_dc"]),
                    "to_release_s": rec["to_slot"],
                    "S_a_kg": rec["S_a"],
                    "S_b_kg": rec["S_b"],
                    "LB_kg": rec["LB"],
                    "g_min_kg": rec["g_min"],
                    "w_ab_kg": rec["w_ab"],
                    "theta_eff": rec["theta_eff"],
                }
            )
        out = []
        order = sorted(
            (sim.jobs[j.job_id] for j, _ in self.pending),
            key=lambda j: (j.deadline_s, j.arrival_s, j.job_id),
        )
        for job in order:
            if job.state == JobState.REJECTED:
                action = "reject"
            elif job.job_id in new:
                action = "place"
            elif (job.dc_id, job.release_slot) != before[job.job_id]:
                action = "move"
            else:
                action = "keep"
            plan = None
            if job.state in (JobState.PLACED, JobState.QUEUED):
                info = sim.view.job(job.job_id)
                c = planner.evaluate(
                    sim.view,
                    info,
                    job.dc_id,
                    job.release_slot,
                    incumbent=True,  # type: ignore[arg-type]
                )
                plan = {
                    "site": self._name(job.dc_id),
                    "release_s": job.release_slot,
                    "score_kg": c.s_hat,
                    "lower_kg": c.lower,
                    "upper_kg": c.upper,
                    "start_s": {"q05": c.s_q05, "q50": c.s_q50, "q95": c.s_q95},
                    "finish_q90_s": planner.finish_estimate(c, info, sim.view.params),
                    "feasible": c.feasible,
                    "infeasible_reason": c.reject_reason,
                }
            out.append(
                {
                    "job_id": job.job_id,
                    "action": action,
                    "deadline_risk": bool(job.deadline_risk),
                    "plan": plan,
                    "steps": steps.get(job.job_id, []),
                }
            )
        stats = policy_stats(sim)
        return {
            "advisor_version": ADVISOR_VERSION,
            "policy": self.policy_name,
            "params": dict(sorted(self.params.items())),
            "now_s": self.now_s,
            "capture_s": self.capture_s,
            "decisions": out,
            "work": {
                "full_rescores": stats.get("stage2_calls", 0),
                "screened": stats.get("screened", 0),
            },  # fmt: skip
            "request_sha256": self.scenario.scenario_hash,
        }

    def _name(self, dc: int | None) -> str | None:
        return None if dc is None else self.sites[dc].name


def policy_stats(sim: Simulator) -> dict:
    stats = getattr(sim.policy, "stats", None)
    return {} if stats is None else stats.as_dict()


def advise(body: dict) -> dict:
    """Advice for one request body. Raises ConfigError on any invalid input (HTTP 400)."""
    return Advice(body).run()


# ---- HTTP service -----------------------------------------------------------------------------


def handle(method: str, path: str, body: dict) -> tuple[int, dict]:
    if method == "GET" and path == "/health":
        return 200, {"status": "ok", "service": "flipwise-advisor",
                     "advisor_version": ADVISOR_VERSION, "policies": list(ADVISABLE)}  # fmt: skip
    if method == "POST" and path == "/advise":
        try:
            return 200, advise(body)
        except (ConfigError, CarbonDataError) as e:
            return 400, {"error": "BAD_REQUEST", "message": str(e)}
    if path in ("/health", "/advise"):
        return 405, {"error": "METHOD_NOT_ALLOWED", "message": f"{method} {path}"}
    return 404, {"error": "NOT_FOUND", "message": path}


def make_server(host: str = "127.0.0.1", port: int = DEFAULT_ADVISOR_PORT) -> QuietHTTPServer:
    """A bound, not yet serving, advisor. Port 0 picks a free port. No CORS headers are sent and
    POST needs `application/json`, so a web page cannot drive it cross-origin (D74)."""

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def _serve(self, method: str) -> None:
            path = urlsplit(self.path).path
            try:
                body = read_json_body(self)
            except BodyError as e:
                self.close_connection = True  # an unread body would be taken as the next request
                self._reply(e.status, {"error": "BAD_REQUEST", "message": str(e)})
                return
            self._reply(*handle(method, path, body))

        def _reply(self, status: int, payload: dict) -> None:
            data = json.dumps(payload, sort_keys=True).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:  # noqa: N802 (http.server's naming)
            self._serve("GET")

        def do_POST(self) -> None:  # noqa: N802 (http.server's naming)
            self._serve("POST")

        def log_message(self, format: str, *args) -> None:  # noqa: A002
            pass

    class _Server(QuietHTTPServer):
        allow_reuse_address = sys.platform != "win32"

    return _Server((host, port), Handler)


def serve(host: str, port: int) -> None:
    """`flipwise advise-serve`: runs until the process is stopped."""
    with make_server(host, port) as server:
        print(f"advisor serving on {host}:{server.server_address[1]}", flush=True)
        server.serve_forever()


class AdvisorClient:
    """Client helper for an external scheduler. Failures raise DeploymentError, never retried:
    the call is cheap to repeat, but whether to repeat it is the caller's choice."""

    def __init__(self, url: str = f"http://127.0.0.1:{DEFAULT_ADVISOR_PORT}",
                 timeout_s: float = 60.0) -> None:  # fmt: skip
        self.url = url.rstrip("/")
        self.timeout_s = timeout_s

    def _call(self, method: str, path: str, body: dict | None = None) -> dict:
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(
            self.url + path, data=data, method=method, headers={"Content-Type": "application/json"}
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout_s) as response:
                return json.loads(response.read())
        except urllib.error.HTTPError as e:
            detail = e.read().decode(errors="replace")
            raise DeploymentError(f"{method} {self.url}{path}: HTTP {e.code} {detail}") from None
        except (OSError, ValueError) as e:
            raise DeploymentError(f"{method} {self.url}{path}: {e}") from None

    def health(self) -> dict:
        return self._call("GET", "/health")

    def advise(self, body: dict) -> dict:
        return self._call("POST", "/advise", body)
