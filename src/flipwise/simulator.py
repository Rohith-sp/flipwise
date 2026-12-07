"""Discrete-event simulator (PRD §8). Owns the simulated clock and the event heap; talks to
datacentres only through `DatacentreClient`; hands policies a `SchedulerView` (PRD §8.7)."""

from __future__ import annotations

import copy
import dataclasses
import functools
import heapq
import math
from dataclasses import dataclass, field

from flipwise.carbon import CarbonTable, ForecastStore, ForecastVintage, Residuals, Truth
from flipwise.datacentre import DatacentreClient, InProcDatacentre
from flipwise.energy import PowerModel, emissions_kg, energy_kwh
from flipwise.errors import MigrationError, SimulationInvariantError
from flipwise.estimates import ProfileJob, UsageProfile, build_profile
from flipwise.models import (
    PENDING,
    QUANTILE_FIELD,
    DcConfig,
    DcState,
    Event,
    Job,
    JobState,
    Placement,
    Priority,
    Request,
    floor_to_slot,
)
from flipwise.planner import PlannerParams
from flipwise.policies import Decision, Policy


@dataclass
class Scenario:
    name: str
    jobs: list[Job]
    dcs: list[DcConfig]
    forecast: ForecastStore
    truth: Truth
    power: PowerModel
    start_s: int
    end_s: int  # SIM_END
    params: PlannerParams = field(default_factory=PlannerParams)
    residuals: Residuals = field(default_factory=Residuals)
    scenario_hash: str = ""
    build_report: dict = field(default_factory=dict)  # what the builder dropped, fitted, chose


@dataclass(frozen=True)
class JobInfo:
    """Scheduler-visible copy of a job: no actual runtime, no end time (PRD §8.7)."""

    job_id: str
    user: str
    arrival_s: int
    gpu_req: float
    cpu_req: float
    mem_req_gb: float
    r_q05_s: int
    r_q50_s: int
    r_q90_s: int
    r_q95_s: int
    deadline_s: int
    power_kw: float
    state: JobState
    dc_id: int | None
    release_slot: int | None
    start_s: int | None
    n_moves: int
    plan_score: float | None
    on_fallback: bool = False

    @functools.cached_property
    def request(self) -> Request:
        # Cached: every candidate of the job asks for it. Fields are frozen, so it cannot go stale.
        return Request(self.gpu_req, self.cpu_req, self.mem_req_gb)

    def r_q(self, q: str) -> int:
        return getattr(self, QUANTILE_FIELD[q])


class SchedulerView:
    """Everything a policy may read. Built from simulator state; hidden fields never copied."""

    def __init__(self, sim: Simulator) -> None:
        self._sim = sim
        self.dcs: dict[int, DcConfig] = {d.dc_id: d for d in sim.scenario.dcs}
        self.params = sim.scenario.params
        self.residuals = sim.scenario.residuals
        self._profiles: dict[tuple[int, str], tuple[tuple[int, int], UsageProfile]] = {}
        self._excluding: dict[tuple, UsageProfile] = {}
        self._tables: dict[tuple[int, int], CarbonTable] = {}
        self._requests: dict[str, Request] = {}
        self._placed: dict[int, tuple[int, list[Job]]] = {}
        # Operation counts (D71): deterministic, so the scaling study can fit cost against
        # waiting jobs without depending on a laptop's clock speed or thermal throttling.
        self.profile_builds = 0
        self.start_queries = 0

    @property
    def now_s(self) -> int:
        return self._sim.now_s

    @property
    def forecast(self) -> ForecastVintage | None:
        return self._sim.vintage

    def carbon_table(self, region_id: int) -> CarbonTable:
        """Prefix sums for the current vintage; rebuilt only when the vintage changes."""
        vintage = self.forecast
        key = (vintage.capture_utc, region_id)  # type: ignore[union-attr]
        table = self._tables.get(key)
        if table is None:
            if self._tables and next(iter(self._tables))[0] != key[0]:
                self._tables.clear()
            e05, e95 = self.residuals.for_region(region_id)
            table = self._tables[key] = CarbonTable(vintage, region_id, e05, e95)  # type: ignore[arg-type]
        return table

    def job(self, job_id: str) -> JobInfo:
        return self._sim.job_info(job_id)

    def pending_jobs(self) -> list[JobInfo]:
        """Pending jobs in the tie order `(deadline_s, arrival_s, job_id)`."""
        infos = [self.job(j) for j in self._sim.pending_ids]
        return sorted(infos, key=lambda j: (j.deadline_s, j.arrival_s, j.job_id))

    def dc_state(self, dc_id: int) -> DcState:
        return self._sim.dc_state(dc_id)

    @property
    def debug(self) -> bool:
        return self._sim.debug

    def profile(self, dc_id: int, q: str, exclude: str | None = None) -> UsageProfile:
        stamp = (self._sim.dc_version[dc_id], self.now_s)
        saved = self._profiles.get((dc_id, q))
        if saved is not None and saved[0] == stamp:
            prof = saved[1]
        else:
            # Kept apart from the per-job profiles: every candidate of every job at another
            # datacentre shares this one, so it must survive their churn.
            prof = self._build_profile(dc_id, q)
            self._profiles[(dc_id, q)] = (stamp, prof)
            self.profile_builds += 1
        if exclude is None:
            return prof
        key = (dc_id, q, exclude, *stamp)
        excluding = self._excluding.get(key)
        if excluding is None:
            excluding = prof.without(exclude)
            self.profile_builds += 1
            if len(self._excluding) > 64:
                self._excluding.clear()
            self._excluding[key] = excluding
        return excluding

    def _build_profile(self, dc_id: int, q: str) -> UsageProfile:
        # Reads simulator jobs directly: this runs for every job in every profile, and only the
        # runtime estimate reaches the result, through `_runtime_field`.
        st = self.dc_state(dc_id)
        t = self.now_s
        jobs = self._sim.jobs
        field_name = self._runtime_field(q)
        request = self._request
        # A running job's request is the one it was enqueued with, so the cached `Request` of
        # the job holds the same three floats as the datacentre's copy.
        running = [
            (request(jobs[r.job_id]), r.start_s, getattr(jobs[r.job_id], field_name))
            for r in st.running
        ]
        pending = [
            ProfileJob(jid, request(jobs[jid]), t, getattr(jobs[jid], field_name))
            for jid in st.queue
        ]
        pending.extend(
            ProfileJob(
                j.job_id,
                request(j),
                t if t > j.release_slot else j.release_slot,
                getattr(j, field_name),
            )
            for j in self._placed_order(dc_id)
        )
        return build_profile(st.cap, t, running, pending)

    def _placed_order(self, dc_id: int) -> list[Job]:
        """Placed jobs in `(release_slot, deadline, job_id)` order. Sorted once per datacentre
        version, not once per profile: the three quantile profiles share it (D75)."""
        version = self._sim.dc_version[dc_id]
        saved = self._placed.get(dc_id)
        if saved is not None and saved[0] == version:
            return saved[1]
        jobs = self._sim.jobs
        placed = sorted(
            (jobs[j] for j in self._sim.placed_at[dc_id]),
            key=lambda j: (j.release_slot, j.deadline_s, j.job_id),
        )
        self._placed[dc_id] = (version, placed)
        return placed

    def _request(self, job: Job) -> Request:
        """`job.request`, made once per job: profiles ask for it millions of times a run."""
        req = self._requests.get(job.job_id)
        if req is None:
            req = self._requests[job.job_id] = job.request
        return req

    def _runtime_field(self, q: str) -> str:
        """The `Job` field that profiles take runtime `q` from: the estimate, never the actual."""
        return QUANTILE_FIELD[q]

    def projected_start(self, dc_id: int, job: JobInfo, release_s: int, q: str) -> int | None:
        # Only a job already at this datacentre is in its profile, so every other job can share
        # the one cached profile instead of rebuilding it (PRD §9.3).
        self.start_queries += 1
        at_dc = job.dc_id == dc_id and job.state in PENDING
        prof = self.profile(dc_id, q, exclude=job.job_id if at_dc else None)
        return prof.earliest_fit(release_s, job.r_q(q), job.request)

    def own_start(self, job: JobInfo, q: str) -> int | None:
        """Projected start of a pending job at its own place in the order (PRD §9.3, C3, D44).

        List scheduling places jobs in order, so jobs behind `job` cannot affect this start and
        the shared profile, which contains `job`, gives the same answer as one cut off there.
        """
        self.start_queries += 1
        return self.profile(job.dc_id, q).starts.get(job.job_id)  # type: ignore[arg-type]


class OracleView(SchedulerView):
    """What only `pig` sees (PRD §8.7, §11): truth instead of forecasts, actual runtimes instead
    of estimates. The planner code stays the same, so `pig` differs from `place_once` by inputs."""

    def __init__(self, sim: Simulator) -> None:
        super().__init__(sim)
        self._truth = sim.scenario.truth.as_vintage(floor_to_slot(sim.scenario.start_s))

    @property
    def forecast(self) -> ForecastVintage:
        return self._truth

    def _runtime_field(self, q: str) -> str:
        return "runtime_actual_s"

    def job(self, job_id: str) -> JobInfo:
        r = self._sim.jobs[job_id].runtime_actual_s
        return dataclasses.replace(
            self._sim.job_info(job_id), r_q05_s=r, r_q50_s=r, r_q90_s=r, r_q95_s=r
        )


@dataclass
class RunResult:
    jobs: list[Job]
    events: list[str]
    decisions: list[dict]
    scenario: Scenario
    policy: str
    uses_oracle: bool = False
    stats: dict = field(default_factory=dict)  # PolicyStats, for metrics.json only


class Simulator:
    def __init__(
        self,
        scenario: Scenario,
        policy: Policy,
        clients: list[DatacentreClient] | None = None,
        debug: bool = True,
    ) -> None:
        self.scenario = scenario
        self.policy = policy
        self.debug = debug
        self.jobs: dict[str, Job] = {j.job_id: copy.copy(j) for j in scenario.jobs}
        if clients is None:
            clients = [InProcDatacentre() for _ in scenario.dcs]
        self.clients = {d.dc_id: c for d, c in zip(scenario.dcs, clients, strict=True)}
        for d in scenario.dcs:
            self.clients[d.dc_id].reset(d, scenario.scenario_hash)
        self.dc_version = {d.dc_id: 0 for d in scenario.dcs}
        self.placed_at: dict[int, set[str]] = {d.dc_id: set() for d in scenario.dcs}
        self.pending_ids: set[str] = set()
        self._states: dict[int, DcState] = {}
        self.now_s = scenario.start_s
        self.vintage: ForecastVintage | None = None
        self._heap: list[Event] = []
        self._seq = 0
        self.events: list[str] = []
        self.decisions: list[dict] = []
        self._touched: set[int] = set()
        self._unfinished = len(self.jobs)
        self._release_checked: set[str] = set()  # rescued at release: no second check (PRD §10.2)
        self.view = policy.make_view(self)
        self.finished = False
        self.keep_running = False  # live mode: jobs may still be submitted after all finish

    def add_job(self, job: Job) -> None:
        """Live mode (§13.6): a job submitted now arrives at the current simulated time."""
        if job.job_id in self.jobs:
            raise ValueError(f"duplicate job id {job.job_id}")
        job.arrival_s = max(job.arrival_s, self.now_s)
        self.jobs[job.job_id] = job
        self._unfinished += 1
        self._push(job.arrival_s, Priority.JOB_ARRIVAL, job.job_id)
        self._push(job.deadline_s, Priority.DEADLINE, job.job_id)

    # ---- state helpers -------------------------------------------------------------------
    def job_info(self, job_id: str) -> JobInfo:
        j = self.jobs[job_id]
        return JobInfo(
            job_id=j.job_id,
            user=j.user,
            arrival_s=j.arrival_s,
            gpu_req=j.gpu_req,
            cpu_req=j.cpu_req,
            mem_req_gb=j.mem_req_gb,
            r_q05_s=j.r_q05_s,
            r_q50_s=j.r_q50_s,
            r_q90_s=j.r_q90_s,
            r_q95_s=j.r_q95_s,
            deadline_s=j.deadline_s,
            power_kw=self.scenario.power.power_kw(j.gpu_req, j.cpu_req),
            state=j.state,
            dc_id=j.dc_id,
            release_slot=j.release_slot,
            start_s=j.start_s if j.state in (JobState.RUNNING, JobState.COMPLETED) else None,
            n_moves=j.n_moves,
            plan_score=j.plan_score,
            on_fallback=j.on_fallback,
        )

    def dc_state(self, dc_id: int) -> DcState:
        st = self._states.get(dc_id)
        if st is None:
            st = self._states[dc_id] = self.clients[dc_id].state()
        return st

    def _touch(self, dc_id: int) -> None:
        self.dc_version[dc_id] += 1
        self._states.pop(dc_id, None)
        self._touched.add(dc_id)

    def _push(self, time_s: int, prio: Priority, job_id: str | None = None, **kw) -> None:
        heapq.heappush(self._heap, Event(time_s, int(prio), self._seq, prio.name, job_id, **kw))
        self._seq += 1

    # ---- placement -----------------------------------------------------------------------
    def _apply(self, d: Decision) -> None:
        job = self.jobs[d.job_id]
        rec = {
            "time_s": self.now_s,
            "job_id": d.job_id,
            "kind": d.kind,
            "from_dc": job.dc_id,
            "from_slot": job.release_slot,
            "to_dc": d.to.dc_id if d.to else None,
            "to_slot": d.to.release_slot if d.to else None,
            "S_a": d.s_a,
            "S_b": d.s_b,
            "LB": d.lb,
            "w_ab": d.w_ab,
            "g_min": d.g_min,
            "theta_eff": d.theta_eff,
            "reason": d.reason,
        }
        self.decisions.append(rec)
        if d.to is None:
            if d.kind == "REJECT":
                job.state = JobState.REJECTED
                self.pending_ids.discard(job.job_id)
                self._unfinished -= 1
            return
        self._place(job, d.to, d)

    def _place(self, job: Job, to: Placement, d: Decision) -> None:
        if job.state in (JobState.RUNNING, JobState.COMPLETED):
            raise MigrationError(f"job {job.job_id} is {job.state}; running jobs never move")
        if to.dc_id not in self.clients:
            raise SimulationInvariantError(f"unknown dc {to.dc_id}")
        if job.state == JobState.QUEUED:
            self.clients[job.dc_id].remove(self.now_s, job.job_id)  # type: ignore[index]
            self._touch(job.dc_id)  # type: ignore[arg-type]
        elif job.state == JobState.PLACED:
            self.placed_at[job.dc_id].discard(job.job_id)  # type: ignore[index]
            self._touch(job.dc_id)  # type: ignore[arg-type]
        # A rescue is not a move, so it cannot use up `max_moves` (PRD §10.4, §14.1).
        job.n_moves += d.kind == "MOVE"
        job.rescued += d.kind == "RESCUE"
        job.state = JobState.PLACED
        job.dc_id, job.release_slot = to.dc_id, to.release_slot
        job.placed_at_s = self.now_s
        job.plan_score = d.s_b
        job.plan_capture_utc = self.vintage.capture_utc if self.vintage else None
        job.deadline_risk = int(job.deadline_risk or d.deadline_risk)
        job.on_fallback = d.deadline_risk
        job.plan_w_lo_s, job.plan_w_hi_s = d.w_lo, d.w_hi
        job.version += 1
        self.placed_at[to.dc_id].add(job.job_id)
        self.pending_ids.add(job.job_id)
        self._touch(to.dc_id)
        self._push(
            max(to.release_slot, self.now_s), Priority.JOB_RELEASE, job.job_id, version=job.version
        )

    # ---- event loop ----------------------------------------------------------------------
    def run(self) -> RunResult:
        self.start()
        self.advance()
        return self.result()

    def start(self) -> None:
        """Push the initial events. `run` is `start`, `advance()`, `result`; live mode (§13.6)
        calls `advance` with growing times instead, which processes the same events in order."""
        sc = self.scenario
        for c in sc.forecast.captures:
            if sc.start_s <= c <= sc.end_s:
                self._push(c, Priority.CARBON_UPDATE, payload=c)
        order = sorted(self.jobs.values(), key=lambda j: (j.arrival_s, j.deadline_s, j.job_id))
        for j in order:
            self._push(j.arrival_s, Priority.JOB_ARRIVAL, j.job_id)
        for j in order:
            self._push(j.deadline_s, Priority.DEADLINE, j.job_id)
        self._push(sc.end_s, Priority.SIM_END)
        if self.policy.tick_s is not None:
            for t in range(sc.start_s + self.policy.tick_s, sc.end_s, self.policy.tick_s):
                self._push(t, Priority.PERIODIC_TICK)
        # Vintage visible at start: the latest capture at or before the start time.
        first = sc.forecast.latest_capture(sc.start_s - 1)
        if first is not None:
            self.vintage = sc.forecast.at(first)
        self.finished = False

    def advance(self, until_s: float = math.inf) -> bool:
        """Process every event at or before `until_s`; True once the run is over."""
        while self._heap and not self.finished:
            if self._heap[0].time_s > until_s:
                return False
            ev = heapq.heappop(self._heap)
            if ev.kind == "JOB_RELEASE" and ev.version != self.jobs[ev.job_id].version:
                continue  # stale after a re-placement (R-SIM-5)
            if ev.time_s < self.now_s:
                raise SimulationInvariantError(f"time went backwards at {ev}")
            self.now_s = ev.time_s
            self.events.append(f"{ev.time_s},{ev.priority},{ev.seq},{ev.kind},{ev.job_id or ''}")
            if ev.kind == "SIM_END":
                self.finished = True
                break
            self._handle(ev)
            self._dispatch()
            if self.debug:
                self._check_invariants()
            if self._unfinished == 0 and not self.keep_running:
                self.finished = True
                break
        self.finished = True
        return True

    def result(self) -> RunResult:
        sc = self.scenario
        stats = getattr(self.policy, "stats", None)
        ops = {
            "ops_profile_builds": getattr(self.view, "profile_builds", 0),
            "ops_start_queries": getattr(self.view, "start_queries", 0),
        }
        return RunResult(
            list(self.jobs.values()),
            self.events,
            self.decisions,
            sc,
            self.policy.name,
            self.policy.uses_oracle,
            {**(stats.as_dict() if stats is not None else {}), **ops},
        )

    def _handle(self, ev: Event) -> None:
        if ev.kind == "CARBON_UPDATE":
            self.vintage = self.scenario.forecast.at(ev.payload)  # type: ignore[arg-type]
            for d in self.policy.on_carbon_update(self.view):
                self._apply(d)
        elif ev.kind == "JOB_COMPLETE":
            job = self.jobs[ev.job_id]  # type: ignore[index]
            self.clients[job.dc_id].complete(self.now_s, job.job_id)  # type: ignore[index]
            job.state = JobState.COMPLETED
            self._unfinished -= 1
            self._touch(job.dc_id)  # type: ignore[arg-type]
        elif ev.kind == "JOB_ARRIVAL":
            self._apply(self.policy.on_arrival(self.view, ev.job_id))  # type: ignore[arg-type]
        elif ev.kind == "PERIODIC_TICK":
            for d in self.policy.on_tick(self.view):
                self._apply(d)
        elif ev.kind == "JOB_RELEASE":
            job = self.jobs[ev.job_id]  # type: ignore[index]
            if job.job_id in self._release_checked:
                self._release_checked.discard(job.job_id)
            else:
                d = self.policy.on_release(self.view, job.job_id)
                if d is not None:
                    self._apply(d)
                    if d.to is not None:
                        # At most one rescue per release: a plan due now joins the queue directly.
                        if d.to.release_slot <= self.now_s:
                            self._release_checked.add(job.job_id)
                        return
            self.placed_at[job.dc_id].discard(job.job_id)  # type: ignore[index]
            self.clients[job.dc_id].enqueue(  # type: ignore[index]
                self.now_s, job.job_id, job.request, job.runtime_actual_s
            )
            job.state = JobState.QUEUED
            self._touch(job.dc_id)  # type: ignore[arg-type]
        # DEADLINE is diagnostic only.

    def _dispatch(self) -> None:
        for dc_id in sorted(self._touched):
            started = self.clients[dc_id].dispatch(self.now_s)
            if started:
                self._touch(dc_id)
            for s in started:
                job = self.jobs[s.job_id]
                job.state, job.start_s, job.end_s = JobState.RUNNING, s.start_s, s.end_s
                self.pending_ids.discard(job.job_id)
                self._push(s.end_s, Priority.JOB_COMPLETE, job.job_id)
        self._touched.clear()

    def _check_invariants(self) -> None:
        for dc_id in self.clients:
            st = self.dc_state(dc_id)
            if not st.used.fits_in(st.cap):
                raise SimulationInvariantError(f"overbooking at dc {dc_id} t={self.now_s}")
            for jid in st.queue:
                if self.jobs[jid].state != JobState.QUEUED or self.jobs[jid].dc_id != dc_id:
                    raise SimulationInvariantError(f"queue/state mismatch for {jid}")
            for r in st.running:
                if self.jobs[r.job_id].state != JobState.RUNNING:
                    raise SimulationInvariantError(f"running/state mismatch for {r.job_id}")


def job_outcome(job: Job, scenario: Scenario) -> dict:
    """Evaluator-side outcome: actual start and runtime against truth (R-EN-2)."""
    dc = {d.dc_id: d for d in scenario.dcs}.get(job.dc_id)  # type: ignore[arg-type]
    done = job.state == JobState.COMPLETED
    row: dict = {"energy_kwh": None, "kg_co2": None}
    if done and dc is not None:
        p = scenario.power.actual_kw(
            job.gpu_req, job.cpu_req, job.gpu_type, job.gpu_used, job.cpu_used
        )
        row["energy_kwh"] = energy_kwh(p, job.runtime_actual_s, dc.pue)
        row["kg_co2"] = emissions_kg(
            p,
            job.start_s,  # type: ignore[arg-type]
            job.runtime_actual_s,
            lambda k: scenario.truth.get(dc.region_id, k),
            dc.pue,
        )
    return row
