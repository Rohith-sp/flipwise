# Handoff: start here

Current state of the work, for a teammate or a new Claude Code session. Keep it short and overwrite it as things change; history belongs in `decisions.md`.

**Last updated:** 8 Dec 2026 · **PRD version: 0.9.14**

## 5 Dec 2026: all long runs done, results frozen (D73)

- **Parts 1–15 of `scripts/run_part.sh` are done** (night runs 2 and 5 Dec). Result folders are in the table below. Part 14's `place_once` row was merged into `results/sweep_f2b0b80aff12` by re-running that sweep with both policies (it reused the runs; nothing was recomputed).
- **Guide's rule (D73):** compare policies by how operation counts grow with load and sites (O(n)), not by CPU seconds. fig7 now plots only `ops_profile_builds`/`ops_start_queries`; new fig8 shows 3 vs 5 sites. PRD v0.9.10.
- **Findings F29–F32** in `decisions.md`: the screen changes no decision and cuts re-scorings 2.5× (F29); every policy is O(n) in waiting jobs, `decision_flip` does about half the work of `fixed_savings`/`periodic` (F30); 3 → 5 sites costs at most linear (F31); win/lose: never worse than `place_once`, ties on every sensitivity cell, wins at higher load on 2 replicates (F32).
- **Written:** `docs/scaling/` (load and region tables), `docs/win_lose/`, `docs/figures/` (fig1–5, 7, 8; fig6 skipped: it needs `sweep_means.csv`, and the win/lose table covers rho), `paired.csv` in `docs/validation/` and `docs/test_results/` recomputed from the committed `summary.csv` with crossed CIs (old columns reproduced exactly; no runs, test split untouched).
- **7 Dec: tool, service, speed, X11, evidence merged:** `flipwise evaluate` and `advise-serve` for other operators (D76, `examples/byod/`); faster profiles, byte-identical (D75); X11 learned Indian forecaster, optional, 4× lower MAE than the synthetic forecasts on validation (D77, F34, `docs/x11/`); formulas, proofs and examiner Q&A in `docs/EVIDENCE.md` (gaps G1–G9 listed there).
- **7 Dec: DT3-K passes on one laptop (k3d, F33):** all checks pass and the live demo runs against the five pods. `k3d` and `kubectl` go in `~/.local/bin`. Multi-laptop run optional.
- **7–8 Dec: five-site compares A–D done (F35–F38, `docs/regions5/`):** `decision_flip` ties `place_once` on carbon everywhere, ranks first with ML at both loads, cuts 3.7–7.3 % vs `fcfs` under heavy load, with 2–6× fewer re-scores. ML adds 3–6 % carbon at heavy load (X10 vs X11 cause not separated). Review claim: in `docs/PHASE3_STATUS.md`.
- **8 Dec: ablation E/F (F39):** X10 runtimes cause the heavy-load rise; X11 forecasts alone give the lowest heavy-load carbon (−8.3 % vs `fcfs`). G2 clamped (D78, PRD 0.9.14). Demo: richer why-card, one Guided tour (needs one browser click-through).
- **8 Dec: k3d on real data (F40):** five sites + ML through five pods, byte-identical to in-process.
- **Phase 3 done vs remaining:** `docs/PHASE3_STATUS.md`.
- **Left:** demo click-through, slides and report (stage D, 14–15 Dec). Review 16 Dec.

## 28 Nov 2026: method review and new work (not yet pushed, no tests run locally)

Written without running tests: the laptop used overheats, so **CI (`.github/workflows/ci.yml`) runs ruff, `pytest` and `smoke` on GitHub after the push**. Check that the first run is green before relying on any of this.

- **Method check.** The screen's lower bound is sound in the code (`planner.lower_bound`, `CarbonTable.min_window`), including `feasibility = point` (it switches to `r_q50`) and windows with unknown slots. P1 stands.
- **Statistics fixed (D70, F28).** The 12/16 replicates are trace slices × carbon starts, so the iid bootstrap and sign-flip p-values were too optimistic. `paired.csv` now also has `ci95_lo_crossed`/`ci95_hi_crossed`; **use those for headline claims.** On the committed CSVs: `decision_flip` vs `place_once` on validation still excludes 0 (−282 to −30 kg); the leads of `fixed_savings` and `pred_error` on validation no longer do. The test claim (D51) is unchanged. Re-export `docs/validation/` and `docs/test_results/` with `scripts/export_validation.py` when convenient (summaries only, no reruns).
- **Scaling study (D71).** Runs now record `ops_profile_builds` and `ops_start_queries`, which are deterministic; fig7 plots them beside CPU time. Fit the RQ4 slope on both. **Do not do the timing runs on a laptop that throttles.**
- **Goal 1 table.** `scripts/win_lose_table.py --out docs/win_lose --sweep rho=results/sweep_<hash> ...` builds "helps when / loses when" from finished sweeps. Its verdict rules (crossed CI, 1 pp miss allowance) were fixed before any result.
- **DT3-K (D72).** The datacentres can run as k3s pods across team laptops for the demo. The staged plan is in `deploy/k3s/README.md`: K0 terminals, K1 k3d on one laptop, K2 multi-laptop, K3 review. It is built but not yet run on any cluster, so run K1 (`bash scripts/k3s/k3d_cluster.sh up && bash scripts/k3s/k3s_check.sh`) first.
- **Long runs still pending** (list below): they need `data/processed/` and a machine that can stay on and cool. The laptop used for this review has no `data/processed/`.
- **Open suggestions, not done:** (1) WP6's "second look" at the test replicates is weak evidence. If the carbon archive extends past 31 Jan 2024, untouched carbon months crossed with the test trace slices would be a cleaner held-out check. (2) Persistent HTTP connections in `HttpDatacentre` would cut the per-call cost over Wi-Fi (F18); this is transport only and optional.

## Phase 3 plan (27 Nov 2026, D66): review on 16 Dec

Scope, goals and dates are in PRD §18.2 "Scope and schedule". Everything runs locally (no AWS). Validation data only until any frozen final run.

| Stage | Dates | Work | Status |
|---|---|---|---|
| A | 27–29 Nov | Docs; Holm p-values and Cohen's d_z in paired tables (`p_value`, `p_holm`, `cohens_dz`); load-scaling setup (`--replicates N`, `mean_waiting_jobs`, now `scripts/run_part.sh` parts 9–15); ER go/no-go (**go**, see below); P1 proof and expected-cost derivation (B4, PROJECT_EXPLAINER §17.4, §17.7). **Only the long sweep queue is left (below).** | done 27 Nov except the queue |
| B | 30 Nov – 5 Dec | **Code done 27 Nov:** X10 (`runtime_model: x10`, D68, F27), 5-site region scaling (`configs/regions5.yaml`, D67), interval-scaling switch, figure script (`scripts/make_figures.py`, figures in `docs/figures/`), demo polish ("Why this job moved" card on Scheduler, Guided tour button, unit labels and tooltips). **Left:** the long runs below, then the win/lose table | code done |
| C | 6–13 Dec | Region-scaling runs; freeze in `decisions.md`; one figure script; demo polish ("why this job moved", guided flow); X13 if X10 done by 6 Dec; WP6 only with guide approval; rehearse demo twice plus backup recording; final cleanup and push | — |
| D | 14–15 Dec | Paperwork only: 14 Dec paper (IEEEtran) and EL report; 15 Dec slides and number check | — |

**Pending work, day by day (1 Dec 2026):**

| Dates | Work | Who |
|---|---|---|
| 1–4 Dec | Parts 1–8 (sweeps; can run day or night). 5-site demo click-through. k3s K1 on one laptop (`deploy/k3s/README.md`) | Rohith; Stavan for k3s |
| 4–7 Dec | Parts 9–15 (timing), overnight with the laptop idle | Rohith |
| 7–9 Dec | Figures, win/lose table, re-export with crossed CIs; write the freeze and findings into `decisions.md` (stage C) | anyone |
| 9–13 Dec | Rehearse the demo twice and record a backup video; X13 only if time; WP6 only with the guide's approval; final cleanup and push | team |
| 14–15 Dec | Stage D: paper and report (14 Dec), slides and number check (15 Dec) | team |

**Long runs, in short parts (1 Dec 2026, Rohith's laptop).** One script, `scripts/run_part.sh`, replaces the three old run scripts. It splits the runs into 15 parts. Validation only; never `--split test`.

- `bash scripts/run_part.sh list` shows each part and whether it is done.
- `bash scripts/run_part.sh` runs the next part not done, then stops. Run it again for the next one.
- `bash scripts/run_part.sh 7` runs part 7 (again).
- `bash scripts/run_part.sh night 1 8` runs parts 1–8 unattended: each part is tried up to 3 times, and a part that still fails is skipped so the rest still run. Summary in `results/parts_night.log`.
- A stopped part (Ctrl+C, crash, power cut) resumes when run again: finished runs are reused by `run_id`, so only the runs in progress are lost. Done parts are listed in `results/parts_done.txt`. Logs are in `results/parts_logs/part<N>.log`.
- Only one part can run at a time (lock file). While it runs, the script stops the laptop from sleeping (`systemd-inhibit`).

| Part | What | Workers | Rough time |
|---|---|---|---|
| 1–2 | ablations: screen, width | `JOBS=5` | 15–30 min each |
| 3–4 | sensitivity: `slack_base`, `k_slack` | `JOBS=5` | 45 min each |
| 5–6 | sensitivity: `rho` (4 policies, then all 7) | `JOBS=5` | about 1 h each |
| 7 | sensitivity: `interval_scale` | `JOBS=5` | 45 min |
| 8 | X10 vs table runtimes (runs `uv sync --extra ml` first) | `JOBS=5` | 30 min |
| 9–10 | region scaling, 3 then 5 sites [timing] | 1 | 15–30 min each |
| 11–12 | load scaling, sampling 0.05 + 0.1, then 0.25 [timing] | 1 | 20 min, about 1 h |
| 13 | load scaling, 0.5, and the 0.05–0.5 table [timing] | 1 | 3–5 h |
| 14–15 | load scaling, 1.0, `place_once` then `decision_flip` [timing] | 1 | up to `LIMIT=6h` each; a timeout is a result |

Times are guesses from earlier validation runs (50–250 s each); part 1 calibrates them.

**Instructions for running:**
1. First: `git pull`, `uv sync`, then `uv run pytest -q` (toy tests, about 1 min). Check `data/processed/` is there.
2. Run from a terminal that stays open, plugged in, lid open. Leaving the room is fine; closing the lid may suspend the laptop.
3. Parts 1–8: the laptop may be used lightly. If it runs hot (`sensors` above about 90 °C), stop with Ctrl+C and rerun with `JOBS=3 bash scripts/run_part.sh`.
4. Parts 9–15 measure CPU time: **nothing else running** (no browser, no IDE indexing, no other part), on power, same power mode for all of them. Their operation counts (D71) are valid regardless, but CPU times are not.
5. Parts 14–15 need memory: about 6 GB is free. If one is killed for memory (exit 137 in its log), note it as "did not fit" and move on.
6. After each part, write its result folder here. The `wrote results/sweep_<hash>` (or `compare_<hash>`) line is printed at the end.
7. Never run `--split test`. Never change thresholds because of these results (they are sensitivity checks, not tuning).
8. Don't delete `results/`; resuming relies on it.

**After the parts:**
- Figures: `uv run python scripts/make_figures.py --out docs/figures --sweep rho=results/sweep_<part 6> --scaling results/sweep_<part 13>`.
- Win/lose table (B6): `uv run python scripts/win_lose_table.py --out docs/win_lose --sweep rho=results/sweep_<part 6> ...` (one `--sweep` per finished sweep).
- Re-export `docs/validation/` and `docs/test_results/` with `scripts/export_validation.py` (summaries only, D70 crossed CIs).

**Result folders (fill in):**

| Part | Folder |
|---|---|
| 1 ablation_screen | `results/sweep_28167231248b` |
| 2 ablation_width | `results/sweep_6fcfdc810ce5` |
| 3 sens_slack_base | `results/sweep_64920768947c` |
| 4 sens_k_slack | `results/sweep_5fa042ab20d7` |
| 5–6 sens_rho (all 7) | `results/sweep_77ac46088594` |
| 7 sens_interval_scale | `results/sweep_8dbdb2616251` |
| 8 runtime_model (X10) | `results/sweep_4ac95cb56509` |
| 9 region scaling, 3 sites | `results/compare_f0af46e3e7b5` |
| 10 region scaling, 5 sites | `results/compare_b3651dc10c12` |
| 11 load 0.05, 0.1 | `results/sweep_1cb9eb644553` |
| 12 load 0.25 | `results/sweep_7041c71abf24` |
| 13 load 0.05–0.5 table | `results/sweep_efd29f10558e` |
| 14–15 load 1.0 (both policies) | `results/sweep_f2b0b80aff12` |
| 9–15 | not run yet |

**Other short checks:**
- Open the 5-site demo (`uv run flipwise live --config configs/regions5.yaml`, http://localhost:8100) and click through the Guided tour, a "Why this job moved" card, "Show more" panels and the "+1 h" skip button (added after the last screenshots). Known: Chennai and Hyderabad share the SR grid, so their carbon lines overlap.
- Run IDs changed on 27 Nov (new config keys `interval_scale`, `runtime_model`), so no older `results/` run is reused: expected.

Open: LaTeX tool (Overleaf or local `pdflatex`), WP6 approval from the guide.

## Done 24 Nov 2026: code cleanup merged into `main` and committed

Three cleanup agents (bugs, latency, redundancy) finished and their work is merged; worktrees removed. Outputs are byte-identical (33 `events.log`/`jobs.csv`/`decisions.csv` hashes checked), P1 holds, ruff clean, 282 tests pass.

- Simulation core: queue-wait profiles rebuilt with one sweep and checkpoints; `flipwise run` 1.6–2.2× faster (decision_flip dev week 82 s to 50 s).
- Live dashboard and services: `/status` 2,170 ms to 13 ms; skips no longer block the API; static files cached and gzipped (`webstatic.send_static`); Datacentres page now follows the policy picker; several POST and JSON-body bugs fixed; unused `tabler.min.js` dropped.
- CLI and scripts: `ingest india` default truth kind fixed (rebuilds the committed truth file); UTF-8 YAML reads for Windows; empty policy list fails early; shared `bootstrap_ci`; `scripts/rerun_power.sh` removed.

The three known issues listed then (KPI delta colour, Docker port subtitle, ignored sweep keys) were fixed and pushed.

Also pending from the Phase 2 review: see next step 5 below and `PROJECT_EXPLAINER.md` §17.

**First-time setup (optional, for the graph):** `uv tool install graphifyy`, then `uv tool run --from graphifyy python scripts/build_graph.py`. Open `graphify-out/graph.html` in a browser to explore. The output is generated and not committed. The project's Claude Code hooks call `graphify`, so install it if you use Claude Code here.

## Read in this order

1. This file.
2. `CLAUDE.md`: rules that must not break, and commands.
3. `docs/decisions.md`: what was decided and why, by phase.
4. The PRD section you need; `CLAUDE.md` shows how to find it without reading the whole file.

To explore the code, use `graphify query "<question>"` if the graph is built.

## Where we are

- **Done:** build phases 1–7. All seven policies run on the toy (hand-checked in `expected.yaml`) and on the real dev week. P1 holds on real data (F8). `compare`, `sweep`, `report` and `dashboard` work, and their exit criterion is met on both.
- **First results:** PRD §10.11 has the seven-policy table and the θ sweep for one week, so no ranking follows from them.
- **Validation is done and thresholds are frozen (D47, PRD §14.5):** 12 replicates at sampling 0.1, 300 runs. Everything from those runs is in `docs/validation/` (start with its README), and findings are in F12–F15. The test set has not been run.
- **The test set has been run (12 Nov, D57, F21):** results in `docs/test_results/` (start with its README). **It is spent: never re-run `--split test`.** `decision_flip` is within noise of `place_once`, `fixed_savings`, `periodic` and `pred_error` on emissions (the validation lead over `place_once` did not repeat), is clearly below `fcfs`, and keeps its cost advantage over `fixed_savings` and `periodic` (54 % fewer re-scorings, 60 % fewer moves). State the claim with those limits.
- **Nothing left depends on the run logs:** test, sensitivity and ablation runs start fresh from `configs/policies.yaml`, and the `g_abs` and `κ` sweep values are already set (D48).
- **Deployment:** DT1 (local split) is complete: `dc-serve`, `--mode remote`, `local_cluster.sh` and `.ps1`, R-DEP-1/3/4/7 and overhead numbers (R-DEP-5, F18) all pass on Windows and Linux (Fedora, 11 Nov; 247 tests). The scripted driver (step 5) was dropped (D53). **DT2 Docker is built (11 Nov, D56, F20):** `Dockerfile`, `docker-compose.yml`, `.dockerignore`, and `scripts/docker_check.sh`, which passes R-DEP-1 (all seven policies on the toy), R-DEP-2 (dev week) and R-DEP-3 (a killed container) on Fedora. It also passed from a clean clone (11 Nov, F20). **Not done:** one run on a Windows laptop with Docker Desktop (the last DT2 exit item); DT3 AWS. Demo: `bash scripts/local_cluster.sh --scenario tests/fixtures/toy --policy decision_flip` (Linux/Git Bash) or `.\scripts\local_cluster.ps1 --scenario tests/fixtures/toy --policy decision_flip` (PowerShell); never run two copies of `tests/test_local_cluster.py` at once (same ports). Plotly dashboard charts are not built (optional; Matplotlib default is in place).

## Next steps

> **5 Dec:** the list below is the older plan, kept for its commands. Steps 2 and 5 (ablations, ρ/slack sweeps) and step 4's X10 are done (F29–F32, D68); X11/X12 are out of scope (D66). What is left is in the 5 Dec section at the top.

**Phase 3 plan: PRD §18.2 (D64), scope and dates fixed by D66 (see the top of this file).** Order: WP1 open sweeps and ablations (step 2 below) and WP2 rigor (P1 proof, complexity, Holm-corrected stats) together with WP3 scaling study; then WP4 X10 (step 4); WP5 X11 as stretch; WP6 the pre-registered final run (needs team and guide agreement first); WP7 paper. Every choice before WP6 uses validation data only.

1. **DT2 is done** (Linux, including a clean clone). The team waived the Windows/Docker Desktop run on 12 Nov; PowerShell commands stay documented but untested with Docker.
0a. **Live demo mode (D60): done and merged 12 Nov.** `uv run flipwise live --config configs/regions5.yaml` (5 sites, decluttered two-policy layout, D69), dashboard at http://localhost:8100 (or `docker compose --profile live up --build dc-delhi dc-mumbai dc-chennai dc-kolkata dc-hyderabad live`); demo script and page-by-page explanation in `docs/PROJECT_EXPLAINER.md` §10. Rehearse once on the presenting laptop. The algorithm alone is explained in §5 of the same file.
0b. **Docs consolidated (13 Nov):** `WALKTHROUGH.md`, `explanation.md`, `DECISION_FLIP.md`, `USAGE.md`, `DEMO.md`, `WEB_EXPLAINER.md`, `project_journey.md` and `helpfullinks.md` were replaced by one file, `docs/PROJECT_EXPLAINER.md`; a formatted copy (`Flipwise_Project_Explainer.docx` and `.pdf`, 38 pages) is kept outside the repo in the EL folder.
1a. **Re-measuring kgCO₂ (D59): done 12 Nov.** All 392 runs kept decisions byte-identical; the bracket tables are in `docs/power_bracket/` (F25). Quote kgCO₂ as measured–nameplate ranges from there.
2. **Ablations and sensitivity sweeps were started on 12 Nov and interrupted by a shutdown.** Resume with `bash scripts/run_ablations.sh` (validation split only; finished runs are reused; progress in `results/sweeps_progress.txt`; expect several hours). Sweep configs are in `configs/sweeps/` (`ablation_*.yaml`, `sens_*.yaml`, `kappa.yaml`). Not runnable without new code: σ spread scaling, region set {WR, SR, ER}, interval scaling, energy multipliers, α (needs forecasts rebuilt). When done: export with `scripts/export_validation.py --compare ... --sweep ... --out docs/ablations`, and record findings in `decisions.md`. Rest of roadmap phase 8: the sensitivity sweeps and ablations A0–A6 (PRD §14), on **validation** data, not the test split. Check which of A2–A6 already have config switches before starting (`screen` and `width` exist in `configs/policies.yaml`; A5 `feasibility = point` and A6 may not). Then roadmap phase 9: the report figures, limitations (including F21) and the reproducibility package.
3. Reproducing validation is optional: the commands are below and take about 6 hours with 5 jobs on 8 threads. Check the results against `docs/validation/runs.csv`.
   ```bash
   uv run flipwise compare --config configs/base.yaml --split validation --policies all --jobs 5
   uv run flipwise sweep --config configs/base.yaml --sweep configs/sweeps/theta.yaml --split validation --policies place_once,decision_flip --jobs 5
   uv run flipwise sweep --config configs/base.yaml --sweep configs/sweeps/w_max.yaml --split validation --policies place_once,decision_flip --jobs 5
   uv run flipwise sweep --config configs/base.yaml --sweep configs/sweeps/g_rel_decision_flip.yaml --split validation --policies place_once,decision_flip --jobs 5
   uv run flipwise sweep --config configs/base.yaml --sweep configs/sweeps/g_rel.yaml --split validation --policies place_once,fixed_savings --jobs 5
   uv run flipwise sweep --config configs/base.yaml --sweep configs/sweeps/periodic_t.yaml --split validation --policies place_once,periodic --jobs 5
   uv run flipwise sweep --config configs/base.yaml --sweep configs/sweeps/pred_error_eps.yaml --split validation --policies place_once,pred_error --jobs 5
   ```
To rebuild the review outputs: `uv run flipwise compare --config configs/base.yaml --jobs 7`, `uv run flipwise sweep --config configs/base.yaml --sweep configs/sweeps/theta.yaml --policies fcfs,place_once,fixed_savings,decision_flip --jobs 4`, then `uv run flipwise dashboard --runs results/compare_<hash> --sweep results/sweep_<hash>`. Finished runs are reused; a dev week takes about 8 minutes with 7 jobs.

4. **Phase 3, machine learning (D61; WP4 and WP5 of PRD 18.2):** after WP1, add learned runtime quantiles (X10) as an input to the same rules, then a learned Indian carbon forecaster (X11); an advisory learned trigger (X12) only as an ablation. Needs a PRD 12.1 edit to admit one ML library first.

5. **Phase 2 review follow-ups (24 Nov, D63).** The guide's feedback and our answers (formula and parameter justification, complexity and CPU-time comparison) are in `docs/PROJECT_EXPLAINER.md` §17. Still open, all on **validation** data only:
   - **Done 24 Nov (F26):** `max_moves` {1, 3, 10} and `cooldown_s` {1,800, 7,200} swept on validation (`configs/sweeps/max_moves_<policy>.yaml`, `cooldown_<policy>.yaml`, one file per policy because a grid key names one policy; `bash scripts/run_throttle_sweeps.sh`). All within noise of the defaults. P1 holds only at `cooldown_s` = 1,800 (PRD §10).
   - Run the ρ and slack sensitivity sweeps (`configs/sweeps/sens_rho.yaml`, `sens_slack_base.yaml`, `sens_k_slack.yaml`).
   - Add the complexity and CPU-time tables (§17.4, §17.5) and the parameter table (§17.3) to the Phase 2/3 slides.
   - Redraw the architecture diagram with labels (§17.6): numbered blocks, labelled arrows, a dashed information-boundary box, a legend.
   - When the sweeps finish, update §17.3 and remove the "open" marks.

## Waiting on a decision

The four post-freeze questions were answered on 10 Nov (D49–D52 in `decisions.md`). What remains:

| Item | Question | Who |
|---|---|---|
| B1 | Does the mentor confirm the scope, including the v0.8 method changes? | Mentor |
| B3 | Mostly resolved (12 Nov, D58): kgCO2 is a bracket, `measured` to `nameplate`. Still open: a CPU model for the PAI machines (10 W per core assumed). `docs/validation/` and `docs/test_results/` still hold the old relative kgCO2; their decisions are unchanged (verified on the dev week), so only the kgCO2 needs recomputing | Team |

## Things that will catch you out

- **Data:** only `data/processed/` exists here; `data/raw/` is gone. Checksums match the manifests, and `flipwise validate` passes.
- **Trace days count from 1970-01-01 UTC+8**, so day 25 is a Monday and the first job arrives on day 6.6.
- **Results in `results/` are reused by `run_id`, which does not cover code.** After changing simulator, planner or policy code, delete `results/` or the old runs come back as if current. Check `git.commit` in a run's `manifest.json`.
- **A real `fixed_savings` week takes about 8 minutes.** Most of it is rebuilding wait profiles, which is why the screen matters.
- **Single-week emissions totals are noisy** because of F4. Don't draw conclusions from one replicate.
- **`g_rel` differs by policy:** `fixed_savings` is 0.01 and `decision_flip` 0.05. P1 and ablation A1 need the same `g_*` on both; `scripts/check_p1.py` already does this.
- **Tuning:** never tune thresholds on test-period data (trace days 46–73, carbon from 1 Sep 2023).

## Ending a session

1. Update this file: where we are, next steps, anything newly confusing.
2. Add any new decision or finding to `decisions.md`, and change the PRD in the same commit if the design changed.
3. Run `graphify update .` if the graph is in use.
