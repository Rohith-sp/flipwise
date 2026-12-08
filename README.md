# Flipwise

**Carbon-aware re-planning of GPU jobs across Indian datacentres, with a provably safe shortcut.**

[![CI](https://github.com/Rohith-sp/flipwise/actions/workflows/ci.yml/badge.svg)](https://github.com/Rohith-sp/flipwise/actions/workflows/ci.yml)
![Python 3.12](https://img.shields.io/badge/python-3.12-blue)
![Tests](https://img.shields.io/badge/tests-375%20passing-brightgreen)

Flipwise is a deterministic discrete-event simulator and a scheduling policy, **decision-flip**, that decides *when* a carbon-aware scheduler should reconsider where and when a waiting job runs. It is evaluated on real data: GPU jobs from the Alibaba cluster trace, grid carbon intensity for five Indian grid regions built from Grid-India generation data and CEA emission factors, and forecasts built from real forecast-error histories. It also ships as a tool that any operator can run on their own job history and datacentres.

Experiential Learning project, V semester, RV College of Engineering (Team ATLAS; SDG 9: Industry, Innovation and Infrastructure).

[Results](#results) · [Installation](#installation) · [Use it on your own data](#evaluate-your-own-datacentres) · [Live demo](#live-demo) · [Commands](#command-reference) · [Documentation](#documentation)

---

## Contents

1. [Overview](#overview)
2. [Results](#results)
3. [How decision-flip works](#how-decision-flip-works)
4. [Architecture](#architecture)
5. [Installation](#installation)
6. [Quick start](#quick-start)
7. [Evaluate your own datacentres](#evaluate-your-own-datacentres)
8. [Live demo](#live-demo)
9. [Reproducing the experiments](#reproducing-the-experiments)
10. [Deployment modes](#deployment-modes)
11. [Command reference](#command-reference)
12. [Data](#data)
13. [Methodology and guarantees](#methodology-and-guarantees)
14. [Limitations](#limitations)
15. [Repository layout](#repository-layout)
16. [Development](#development)
17. [Documentation](#documentation)
18. [Acknowledgements](#acknowledgements)

## Overview

A carbon-aware scheduler places each job where and when the grid forecast is cleanest. Forecasts are revised every 30 minutes, so earlier plans go stale. Re-checking every waiting job at every revision is expensive (up to 49 start slots × each site per job, 147 with three sites, each with a queue projection) and moving jobs disturbs the queue; never re-checking misses real savings.

Decision-flip re-plans a job only when a better placement could actually exist and the gain beats forecast, queue and runtime uncertainty. The repository contains:

- **The simulator and seven policies**: first-come-first-served, place-once, periodic, prediction-error and fixed-savings re-planners, decision-flip, and a perfect-information reference.
- **The full evaluation**: frozen thresholds, a held-out test set run once, paired bootstrap statistics with Holm correction, load and region scaling, sensitivity sweeps and ablations.
- **Two optional learned inputs**: runtime quantiles (X10, gradient boosting) and an Indian carbon forecaster (X11, quantile regression).
- **A distributed deployment** in which each datacentre is a separate service (local processes, Docker or Kubernetes), with byte-identical results.
- **A live dashboard** and an **operator tool** (`flipwise wizard`) that recommends a policy for any operator's own data.

## Results

### Held-out test set (three sites)

16 replicates (4 trace weeks × 4 carbon weeks, Sep 2023 – Jan 2024), run once with thresholds frozen on validation data. kgCO₂ per replicate, given as a range from measured GPU use (lower) to datasheet power (upper).

| Policy | kgCO₂ (measured … nameplate) | Full re-scores | Moves | Deadline misses |
|---|---|---|---|---|
| **decision_flip** | **3,853 … 11,862** | **20,035** | **2,359** | 4.13 % |
| fixed_savings (re-check everything) | 3,865 … 11,885 | 43,540 | 5,897 | 4.14 % |
| periodic (every 30 min) | 3,871 … 11,862 | 43,392 | 6,337 | 4.00 % |
| pred_error (when the forecast drifts) | 3,856 … 11,904 | 14,944 | 4,122 | 4.02 % |
| place_once (never re-plan) | 3,873 … 11,902 | 0 | 0 | 3.95 % |
| fcfs (no carbon awareness) | 3,980 … 12,160 | 0 | 0 | 2.13 % |
| pig (reference, knows the future) | 3,863 … 11,767 | 0 | 0 | 3.03 % |

Decision-flip matches the other re-planners on carbon (all within each other's 95 % confidence intervals) with **54 % fewer full re-evaluations and 60 % fewer moves** than re-checking everything.

### Five sites, with and without machine learning (validation data)

Delhi NCR, Mumbai, Chennai, Kolkata and Hyderabad. Light load ≈ 7,000 jobs per run (12 replicates); heavy load ≈ 34,900 jobs per run (4 replicates).

| Load | Learned inputs | decision_flip vs fcfs | vs place_once | Full re-scores: decision_flip vs fixed_savings |
|---|---|---|---|---|
| light | none | −43 kg | −25 kg (tie) | 18,753 vs 40,237 |
| light | runtimes + forecasts | −88 kg | −91 kg (−2.7 %), lowest of all policies | 7,720 vs 41,862 |
| heavy | none | **−1,452 kg (−7.3 %)** | +48 kg (tie) | 91,393 vs 202,399 |
| heavy | forecasts only (X11) | **−1,640 kg (−8.3 %)** | +52 kg (tie) | 44,690 vs 164,106 |
| heavy | runtimes + forecasts | −738 kg (−3.7 %) | −174 kg (tie), lowest of all policies | 33,357 vs 195,210 |

### Summary

| Finding | Evidence |
|---|---|
| Up to 8.3 % less carbon than first-come-first-served under heavy load, lower in every replicate | [docs/regions5](docs/regions5/README.md) |
| Same carbon as the best carbon-aware schedulers (every gap within noise) at 2–6× fewer full re-scores and 3–8× fewer moves | [docs/regions5](docs/regions5/README.md), [docs/test_results](docs/test_results/README.md) |
| The screen never changes a decision (P1, proved and checked on every validation week) and cuts re-scores 2.5× | [docs/EVIDENCE.md](docs/EVIDENCE.md), [docs/win_lose](docs/win_lose/win_lose.md) |
| Work grows linearly with waiting jobs and at most linearly with sites | [docs/scaling](docs/scaling/README.md) |
| Never worse than place-once across 55 sensitivity and ablation cells | [docs/win_lose](docs/win_lose/win_lose.md) |
| Learned Indian forecasts (X11) lower carbon for every carbon-aware policy; learned runtimes (X10) raise it under heavy load | [docs/regions5](docs/regions5/README.md), [docs/x11](docs/x11/README.md) |
| Byte-identical results in-process, as local services, in Docker and as Kubernetes pods | [docs/decisions.md](docs/decisions.md) (F20, F33, F40) |

Figures (built by `scripts/make_figures.py` from committed CSVs; sources in [docs/figures/README.md](docs/figures/README.md)) are in [docs/figures/](docs/figures/): test carbon vs place-once (fig1), work (fig2), carbon vs work (fig3), θ sweep (fig4), screen pass rate (fig5), load scaling (fig7) and region scaling (fig8).

## How decision-flip works

At each forecast revision, for each waiting job:

1. **Screen (cheap).** Compute a lower bound on the CO₂ of any feasible alternative from prefix sums of the forecast, with no queue projections. If even that bound cannot save the minimum gain, stop: no move can pay off. This skips 60–70 % of checks.
2. **Full re-score.** Otherwise score every feasible site and start time, with projected queue waits and a conservative deadline check.
3. **Noise-aware gate.** Move only if the saving clears the minimum gain plus a margin for forecast, queue-wait and runtime uncertainty:

```
move  iff   Ŝ_current − Ŝ_best  ≥  g_min + θ · w_ab        (g_min = 5 % of Ŝ_current, θ = 0.1)
```

With θ = 0 the screen is exact: decision-flip makes the same decisions as fixed-savings, re-scoring fewer jobs (property P1). Every symbol, with worked examples, is in [docs/PROJECT_EXPLAINER.md §5](docs/PROJECT_EXPLAINER.md#5-every-formula-with-worked-examples); derivations and proofs are in [docs/EVIDENCE.md](docs/EVIDENCE.md).

## Architecture

```mermaid
%%{init: {"theme": "base", "themeVariables": {"primaryColor": "#FFFFFF", "primaryTextColor": "#0F172A", "primaryBorderColor": "#CBD5E1", "lineColor": "#64748B", "clusterBkg": "#F8FAFC", "clusterBorder": "#CBD5E1", "edgeLabelBackground": "#FFFFFF", "fontSize": "15px"}, "flowchart": {"curve": "basis", "nodeSpacing": 30, "rankSpacing": 50, "padding": 14, "htmlLabels": true}}}%%
flowchart TB
  subgraph DATA["INPUT DATA"]
    direction LR
    T["<b>Alibaba GPU trace v2020</b><br/>732k jobs, runtimes, measured GPU use"]:::src
    G["<b>Indian grid, 2023</b><br/>Grid-India generation × CEA factors"]:::src
    N["<b>NESO forecast archive</b><br/>real forecast-error paths"]:::src
    T ~~~ G ~~~ N
  end

  subgraph PIPE["DATA PIPELINE"]
    direction LR
    P1["<b>Carbon truth</b><br/>A(r,k) = Σ G·EF / Σ G"]:::pipe
    P2["<b>Forecasts</b><br/>F = max(0, A + α·s_r·E)"]:::pipe
    P3["<b>Frozen estimates</b><br/>runtime q05–q95, error e05/e95"]:::pipe
    ML["<b>Optional learned inputs</b><br/>X10 runtime quantiles · X11 Indian forecaster"]:::ml
    P4["<b>Scenario</b><br/>one week, deadlines, 3 or 5 sites at ρ = 0.7"]:::pipe
    P1 --> P2 --> P4
    P3 --> P4
    ML -.-> P4
  end

  subgraph SCHED["SCHEDULER · COORDINATOR · owns the simulated clock"]
    direction LR
    EV["<b>Event simulator</b><br/>arrival · forecast every 30 min · release · finish"]:::core
    S1["<b>1 · Screen</b><br/>Ŝa − LB ≥ g_min ?"]:::df
    S2["<b>2 · Full re-score</b><br/>planner: ≤ 49 slots × sites, queues, deadline"]:::df
    S3["<b>3 · Noise-aware gate</b><br/>Ŝa − Ŝb ≥ g_min + θ·w_ab"]:::df
    EV --> S1
    S1 -->|may pay off| S2
    S1 -.->|cannot: skip| EV
    S2 --> S3
    S3 -->|MOVE / KEEP| EV
  end

  subgraph DCS["DATACENTRE SERVICES · processes, Docker or k3s pods"]
    direction LR
    D1["<b>Delhi NCR</b><br/>Northern grid · :8101"]:::dc1
    D2["<b>Mumbai</b><br/>Western grid · :8102"]:::dc2
    D3["<b>Chennai</b><br/>Southern grid · :8103"]:::dc3
    D4["<b>Kolkata</b><br/>Eastern grid · :8104"]:::dc4
    D5["<b>Hyderabad</b><br/>Southern grid · :8105"]:::dc5
    D1 ~~~ D2 ~~~ D3 ~~~ D4 ~~~ D5
  end

  subgraph OUT["EVALUATION AND DEMO"]
    direction LR
    E1["<b>Evaluator</b><br/>true carbon × real runtime<br/>kgCO₂ range: measured … nameplate"]:::eval
    E2["<b>Experiments</b><br/>7 policies, bootstrap 95 % CIs<br/>test set run once"]:::eval
    E3["<b>Live dashboards</b><br/>scheduler :8100<br/>one per site :8101–8105"]:::live
    E4["<b>Operator tool</b><br/>wizard · evaluate · advise-serve<br/>any operator's jobs, sites, carbon"]:::live
    E1 --> E2
    E2 ~~~ E3 ~~~ E4
  end

  DATA ==> PIPE ==> SCHED
  SCHED <==>|HTTP / JSON: enqueue · remove · dispatch · complete · state| DCS
  SCHED ==> OUT

  classDef src fill:#FFFFFF,stroke:#94A3B8,color:#0F172A
  classDef pipe fill:#F1F5F9,stroke:#CBD5E1,color:#0F172A
  classDef core fill:#FFFFFF,stroke:#93C5FD,color:#1E3A8A
  classDef df fill:#EFF4FF,stroke:#1D4ED8,stroke-width:2px,color:#1E3A8A
  classDef dc1 fill:#FFFFFF,stroke:#1E3A8A,stroke-width:2px,color:#1E3A8A
  classDef dc2 fill:#FFFFFF,stroke:#C2410C,stroke-width:2px,color:#9A3412
  classDef dc3 fill:#FFFFFF,stroke:#0F766E,stroke-width:2px,color:#115E59
  classDef dc4 fill:#FFFFFF,stroke:#7C3AED,stroke-width:2px,color:#5B21B6
  classDef dc5 fill:#FFFFFF,stroke:#0F766E,stroke-width:2px,color:#115E59
  classDef ml fill:#FFFBEB,stroke:#D97706,stroke-dasharray:4 3,color:#78350F
  classDef eval fill:#FFFFFF,stroke:#CBD5E1,color:#0F172A
  classDef live fill:#F0FDF4,stroke:#15803D,stroke-width:2px,color:#14532D
  style SCHED fill:#F5F8FF,stroke:#1D4ED8,stroke-width:2px
```

The coordinator owns the simulated clock; datacentre services never read the wall clock, so the transport (in-process or HTTP) never changes a result. The research setup uses three sites (Delhi NCR, Mumbai, Chennai; at most 3 × 49 = 147 options per job); the five-site setup adds Kolkata and Hyderabad. Hyderabad shares the Southern grid with Chennai. Earlier three-site figures (slide and detailed versions): [docs/figures/architecture_ppt.png](docs/figures/architecture_ppt.png), [docs/figures/architecture.png](docs/figures/architecture.png).

## Installation

| Requirement | Needed for | Notes |
|---|---|---|
| [uv](https://docs.astral.sh/uv/) | everything | Installs Python 3.12 and all dependencies from `uv.lock` |
| Docker | Docker deployment, k3d | Optional |
| k3d and kubectl | Kubernetes deployment on one machine | Optional; see [deploy/k3s/README.md](deploy/k3s/README.md) |

```bash
# Install uv (Linux/macOS); on Windows: powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
curl -LsSf https://astral.sh/uv/install.sh | sh

git clone https://github.com/Rohith-sp/flipwise.git
cd flipwise
uv sync                       # core install
uv sync --extra ml            # optional: learned runtimes (X10, scikit-learn)
uv sync --extra dashboard     # optional: plotly for the static dashboard
uv sync --extra india-data    # optional: only to rebuild Indian generation from Grid-India reports
```

Supported on Linux and Windows 11. `uv run ...` commands are identical in bash and PowerShell; scripts have a `.sh` and, where needed, a `.ps1` form. Paths may contain spaces, so quote them.

## Quick start

No data download is needed for these.

```bash
uv run pytest -q                                   # 375 tests
uv run flipwise smoke                              # toy scenario, all policies, checked against hand-computed answers
uv run flipwise wizard                             # choose "Try the built-in example" for a 1-minute tour
uv run flipwise live --scenario tests/fixtures/toy --speed 120    # live dashboard on http://localhost:8100
```

## Evaluate your own datacentres

### Interactive: `flipwise wizard`

```bash
uv run flipwise wizard
```

The wizard asks four questions, then runs every policy on the same inputs and explains the result.

| Step | What you provide | Accepted forms |
|---|---|---|
| 1. Job history | A CSV log of finished jobs | Any column names (Slurm `sacct`, Kubernetes or in-house logs); you confirm which column is submit time, runtime or end time, GPUs, CPUs and memory. Unix seconds or milliseconds, date-times in any time zone, `HH:MM:SS` or `D-HH:MM:SS` durations, MB/GB/TB |
| 2. Grid carbon intensity | One of three sources | Your own CSV (`region, slot_s, g_per_kwh`; Electricity Maps or WattTime exports after renaming columns); **built-in Indian grids** (real 2023–24 data for the Northern, Western, Southern and Eastern grids, aligned to your dates by whole weeks so weekdays and seasons match); **Great Britain**, fetched from the National Grid ESO Carbon Intensity API (no key; only after you confirm) |
| 3. Datacentres | Number of sites and, for each, grid region, GPUs, CPU cores, memory and PUE | Answers to prompts, or an existing sites YAML |
| 4. Policies | Which policies to compare | Default: all seven |

Output, in the folder you choose:

| File | Contents |
|---|---|
| `report.md`, `ranking.csv` | Ranked policies (kgCO₂, savings vs fcfs and place-once, deadline misses, re-scores, moves) and the recommendation rule |
| `analysis.md` | Whether the lead is real or a tie, day-by-day wins, where each policy ran its jobs, gCO₂/kWh used against the grid average, and the cost in waiting time and missed deadlines |
| `runs/<policy>/` | Full per-policy logs: `jobs.csv`, `decisions.csv`, `events.log`, `metrics.json` |
| `jobs.csv`, `carbon.csv`, `sites.yaml` | The normalised inputs, so the run can be repeated with the `flipwise evaluate` command the wizard prints |

**Recommendation rule.** Among deployable policies whose deadline-miss rate is within the allowance (default 1 percentage point) of place-once, the lowest kgCO₂ wins; exact ties go to the policy with less work. A third start option writes template input files to fill in.

### Non-interactive: `flipwise evaluate`

```bash
uv run flipwise evaluate \
  --sites examples/byod/sites.yaml \
  --jobs examples/byod/jobs.csv \
  --carbon examples/byod/carbon.csv \
  --out results/byod
# optional: --forecast my_forecasts.csv  --policies decision_flip,place_once,fcfs
```

Input schema (full rules in [PRD §13.7](docs/prd.md)):

| File | Required columns or keys | Optional |
|---|---|---|
| Sites YAML | `datacentres: [{name, region, gpus, cpus, mem_gb}]` | `pue` per site; `power: {p_gpu_kw, p_cpu_kw}`; `deadlines: {slack_base_s, k_slack}`; `miss_allowance` |
| Jobs CSV | `job_id, arrival_s, gpu, cpu, mem_gb, runtime_s` | `user`, `deadline_s`, runtime quantiles `r_q05_s … r_q95_s` |
| Carbon CSV | `region, slot_s, g_per_kwh` (30-minute slots) | — |
| Forecast CSV | `region, slot_s, capture_s, g_per_kwh` | Without it, forecasts are derived from the carbon CSV with seeded noise |

### As a service: `flipwise advise-serve`

```bash
uv run flipwise advise-serve --port 8090      # GET /health, POST /advise
```

An external scheduler posts its sites, the current forecast and its pending jobs; the advisor answers keep, move or place for each job, with the numbers behind each decision. Example request: [examples/byod/advise_request.json](examples/byod/advise_request.json); Python client: `flipwise.advisor.AdvisorClient`.

## Live demo

```bash
uv run flipwise live --config configs/regions5.yaml                    # a real week on five sites
uv run flipwise live --config configs/regions5.yaml --services local   # same, datacentres as separate services
uv run flipwise live --scenario tests/fixtures/toy --speed 120         # six-job toy, no data needed
```

Open **http://localhost:8100** for the scheduler; with `--services local`, each datacentre has its own dashboard on **:8101–:8105**. The dashboard compares decision-flip with one policy chosen in the sidebar. Pages: Overview, Head-to-head, Scheduler (with "Why this job moved"), Datacentres, Job tracker (submit your own job), Scale projection, Test results and Architecture. **Guided tour** walks through every page. Presenter script: [docs/PROJECT_EXPLAINER.md §10](docs/PROJECT_EXPLAINER.md#10-the-live-demo-and-the-website).

## Reproducing the experiments

The experiments need the processed data, which is not committed.

```bash
# 1. Data (several GB; checksums verified)
bash scripts/download_data.sh                 # Windows: scripts\download_data.ps1
uv sync --extra india-data
uv run python scripts/download_india.py       # Grid-India reports
uv run python scripts/build_india_generation.py
uv run flipwise ingest alibaba
uv run flipwise ingest usage
uv run flipwise ingest carbon
uv run flipwise ingest india
uv run flipwise build-forecasts --config configs/base.yaml
uv run flipwise validate --config configs/base.yaml          # checksums, coverage, split separation

# 2. Three-site validation (thresholds were frozen on these results)
uv run flipwise compare --config configs/base.yaml --split validation --policies all --jobs 5
uv run python scripts/check_p1.py                             # P1: screen never changes a decision

# 3. Five sites, without and with learned inputs (validation only)
uv run flipwise compare --config configs/regions5.yaml    --split validation --policies all --replicates 12 --jobs 4
uv run flipwise compare --config configs/regions5_ml.yaml --split validation --policies all --replicates 12 --jobs 4
uv run flipwise compare --config configs/regions5_x11.yaml --split validation \
  --policies decision_flip,place_once,fcfs,periodic,fixed_savings --replicates 4 --jobs 4 \
  --set splits.validation.sampling=0.5                       # heavy load; also regions5, regions5_ml, regions5_x10

# 4. Sweeps, tables and figures
uv run flipwise sweep --config configs/base.yaml --sweep configs/sweeps/theta.yaml --split validation
uv run python scripts/win_lose_table.py --out docs/win_lose --sweep rho=results/sweep_<hash>
uv run python scripts/make_figures.py --out docs/figures --scaling docs/scaling/load_summary.csv --regions docs/scaling/region_summary.csv
uv run flipwise dashboard --runs results/compare_<hash>      # static offline report
```

The test split (`--split test`) has been run exactly once and must not be run again; thresholds are never tuned on it. Results in `results/` are reused by run id, which does not include the code version: after changing simulator, planner or policy code, clear `results/`. Learned inputs need `uv sync --extra ml`. A heavy-load comparison takes 1–3 hours with four workers.

## Deployment modes

All modes give byte-identical `events.log`, `jobs.csv` and `decisions.csv`.

| Mode | Command |
|---|---|
| In-process (default) | `uv run flipwise run --config configs/base.yaml --policy decision_flip` |
| Local services (DT1) | `bash scripts/local_cluster.sh --config configs/base.yaml --policy decision_flip` (Windows: `scripts\local_cluster.ps1`) |
| Docker (DT2) | `docker compose up --build --abort-on-container-exit --exit-code-from coordinator`; acceptance checks: `bash scripts/docker_check.sh all` |
| Kubernetes, one machine (DT3-K) | `bash scripts/k3s/k3d_cluster.sh up && bash scripts/k3s/k3s_check.sh`; tear down with `bash scripts/k3s/k3d_cluster.sh down` |
| Kubernetes, several laptops | See [deploy/k3s/README.md](deploy/k3s/README.md) |

Any `run` or `live` command accepts `--mode remote --dc-urls http://host:port,...` to use running datacentre services.

## Command reference

| Command | Purpose |
|---|---|
| `flipwise wizard` | Interactive: your job history, carbon and datacentres → recommended policy with analysis |
| `flipwise evaluate` | Same, from files, without prompts |
| `flipwise advise-serve` | HTTP advisor for an external scheduler |
| `flipwise live` | Live dashboard: paced simulation of several policies with a JSON API |
| `flipwise run` | One policy on one scenario → `results/<run_id>/` |
| `flipwise compare` | All chosen policies on identical replicates, with paired statistics |
| `flipwise sweep` | Parameter grid; each cell is a comparison (grids in `configs/sweeps/`) |
| `flipwise report` | Rebuild tables and figures from saved logs |
| `flipwise dashboard` | Static `dashboard.html` from saved results |
| `flipwise smoke` | Toy scenario, all policies, checked against `tests/fixtures/toy/expected.yaml` |
| `flipwise validate` | Check configuration, data checksums, coverage and split separation |
| `flipwise ingest {alibaba,usage,carbon,india}` | Raw data → canonical CSVs |
| `flipwise build-forecasts` | Indian truth + forecast-error paths → forecast vintages |
| `flipwise dc-serve` | Run one datacentre as an HTTP service |

Every command takes `--help`. Configuration files: `configs/base.yaml` (three sites), `configs/regions5.yaml` (five sites), `configs/regions5_ml.yaml`, `regions5_x10.yaml`, `regions5_x11.yaml` (learned inputs), `configs/policies.yaml` (frozen thresholds), `configs/energy.yaml` (power and emission factors).

## Data

Raw and processed data are never committed. `scripts/download_data.sh` downloads them and `flipwise ingest` verifies every archive's SHA-256; details in [data/README.md](data/README.md).

| Dataset | Use | Source | Terms |
|---|---|---|---|
| Alibaba Cluster Trace GPU v2020 | Job arrivals, requests, runtimes, measured GPU use | [alibaba/clusterdata](https://github.com/alibaba/clusterdata/tree/master/cluster-trace-gpu-v2020) | Research use; cite Weng et al., NSDI '22 |
| Grid-India NLDC daily reports, Mar 2023 – Feb 2024 | Regional generation by fuel | [grid-india.in](https://grid-india.in/) | Government of India publication |
| Grid-India NLDC SCADA, all-India generation by fuel | Within-day shape of each fuel | [doi:10.17632/y58jknpgs8.2](https://data.mendeley.com/datasets/y58jknpgs8/2) | CC BY 4.0 |
| CEA CO₂ Baseline Database v19.0 | Emission factor per fuel | [cea.nic.in](https://cea.nic.in/) | Government of India publication |
| NESO forecast archive, Mar 2023 – Feb 2024 | Real forecast-error paths | [nmpowell/carbon-intensity-forecast-tracking](https://github.com/nmpowell/carbon-intensity-forecast-tracking) | MIT (archive); NESO terms under review |
| Derived Indian carbon intensity (bundled, `src/flipwise/data/india_carbon_2023.csv.gz`) | Built-in carbon for the wizard | Grid-India × CEA, built by this project | Cite Grid-India, the SCADA dataset and CEA |
| National Grid ESO Carbon Intensity API | Optional GB carbon for the wizard, fetched on request | [carbonintensity.org.uk](https://carbonintensity.org.uk/) | CC BY 4.0 |

## Methodology and guarantees

- **Deterministic.** The same configuration and seed give byte-identical logs in every deployment mode; no wall clock or unseeded randomness in simulation logic.
- **Fair.** Every policy runs on the same scenario with the same planner, feasibility check, dispatcher and deadline rescue; only the re-planning trigger and acceptance rule differ.
- **No look-ahead.** Policies see only forecasts and runtime estimates through an enforced information boundary; only the reference policy sees the true future.
- **No tuning on test data.** Estimates are fitted on early data, thresholds are frozen on validation weeks, and the test set was run once.
- **Statistics.** Paired comparisons on identical replicates; percentile bootstrap 95 % intervals (crossed over trace and carbon weeks), Holm-corrected p-values, Cohen's d_z.
- **No migration.** Running jobs are never moved.

## Limitations

- Forecast errors are real but British (NESO), since no archive of Indian carbon forecasts exists. The optional learned Indian forecaster (X11) lowers carbon, but that setting was chosen on validation data.
- Against the best carbon-aware policies, decision-flip's carbon gap is within noise; its advantage is the work it saves. On the test set the gap to place-once (−55 kg) is not significant.
- Heavy-load five-site runs use four replicates.
- Deadlines are not recorded in the trace; each job gets one at arrival (4 h + 2 × its 90th-percentile runtime estimate).
- CPU power per core (10 W) and idle GPU draw are assumptions, hence the kgCO₂ range.
- Jobs are sampled (10 % per week by default) to fit a laptop.

## Repository layout

```
src/flipwise/            simulator, planner, policies, energy and carbon models, ingest, experiment runner
src/flipwise/web/        live dashboard (plain JS, ECharts, Tabler)
src/flipwise/data/       bundled Indian carbon intensity for the wizard
configs/                 experiment configs, frozen thresholds, sweep grids
scripts/                 data download, figures, tables, local cluster, Docker and k3s checks
deploy/k3s/              Kubernetes manifests and guide
examples/byod/           example operator inputs for evaluate, wizard and the advisor
tests/                   375 tests, including a hand-computed toy scenario (tests/fixtures/toy)
docs/                    specification, explainer, evidence, decisions and result tables
Dockerfile, docker-compose.yml
```

## Development

```bash
uv run ruff check . && uv run ruff format --check .     # lint and format
uv run pytest -q tests/test_planner.py -x              # one module first
uv run pytest -q                                       # full suite
uv run flipwise smoke                                  # end-to-end toy check
```

GitHub Actions runs ruff, the full test suite and smoke on every push. Design changes update the specification ([docs/prd.md](docs/prd.md)) and the decision log ([docs/decisions.md](docs/decisions.md)) in the same commit. Contributor rules (determinism, information boundary, units, test layout): [CLAUDE.md](CLAUDE.md).

## Documentation

| Document | Contents |
|---|---|
| [docs/PROJECT_EXPLAINER.md](docs/PROJECT_EXPLAINER.md) | Plain-language guide: architecture, data flow, every formula with worked examples, the toy traced minute by minute, every command (Linux and PowerShell), results, the live demo |
| [docs/EVIDENCE.md](docs/EVIDENCE.md) | Derivations and proofs (P1, cost, determinism, information boundary, statistics), parameter justification, threats to validity |
| [docs/prd.md](docs/prd.md) | Specification: formulas, requirements with acceptance tests, data rules |
| [docs/decisions.md](docs/decisions.md) | Every design decision and finding, with reasons |
| [docs/regions5/README.md](docs/regions5/README.md) | Five-site results with and without learned inputs (runs A–F) |
| [docs/test_results/](docs/test_results/README.md), [docs/validation/](docs/validation/README.md), [docs/power_bracket/](docs/power_bracket/README.md) | Test, validation and power-bracket tables |
| [docs/scaling/](docs/scaling/README.md), [docs/win_lose/](docs/win_lose/win_lose.md), [docs/x11/](docs/x11/README.md) | Scaling study, win/lose table, learned forecaster evaluation |
| [deploy/k3s/README.md](deploy/k3s/README.md) | Kubernetes deployment on one or several machines |
| [data/README.md](data/README.md) | Data sources, layout and checksums |
| [docs/HANDOFF.md](docs/HANDOFF.md) | Current state, review claim and remaining work |

## Acknowledgements

Job data from the Alibaba Cluster Trace Program (Weng et al., *MLaaS in the Wild: Workload Analysis and Scheduling in Large-Scale Heterogeneous GPU Clusters*, NSDI '22). Indian generation data from Grid-India (NLDC); emission factors from the Central Electricity Authority. Forecast-error paths from the NESO carbon-intensity forecast archive collected by N. Powell. GB carbon intensity from the National Grid ESO Carbon Intensity API. Charts by Apache ECharts; dashboard styles by Tabler.

Licence: to be decided with the project mentor.
