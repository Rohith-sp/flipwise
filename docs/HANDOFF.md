# Handoff: start here

Current state of the work, for a teammate or a new Claude Code session. Keep it short and overwrite it as things change; history belongs in `decisions.md`.

**Last updated:** 8 Dec 2026 · **PRD version: 0.9.15** · Review on **16 Dec 2026**

## Where we are

- **Experiments are finished.** Validation and the threshold freeze (D47), the test set run once (12 Nov, F21; **never re-run `--split test`**), all long-run parts 1–15 (D73, F29–F32), and the five-site runs A–F with and without ML (F35–F39). Final tables: `docs/regions5/README.md`.
- **Final result.** `decision_flip` cuts carbon 1.5–8.3 % against `fcfs` under heavy load (−8.3 % with X11 forecasts only, −7.3 % without ML, 4 of 4 replicates each), matches the best carbon-aware schedulers (every gap within noise), and does 2–6× fewer full re-scores and 3–8× fewer moves. With X10 + X11 it ranks first of all policies at both loads. X11 lowers carbon; X10 raises it at heavy load (F39). On test (three sites) the gap to `place_once` is −55 kg, not significant.
- **ML:** X10 learned runtimes (D68), X11 learned Indian forecasts (D77). Both optional; the defaults are unchanged.
- **Proofs:** `docs/EVIDENCE.md`. Gaps G1–G5 closed (PRD 0.9.13–0.9.14; G2 clamp, D78).
- **Product:** `flipwise wizard` (interactive, D79), `flipwise evaluate` and `advise-serve` for other operators (D76).
- **Deployment:** DT1 and DT2 done. DT3-K: datacentres as k3s pods, passes on one laptop with k3d (F33) and is byte-identical on real data with five sites and ML (F40). Multi-laptop run optional.
- **Demo:** `uv run flipwise live --config configs/regions5.yaml` on :8100. 8 pages, one main chart each (D69), "why this job moved" card, one Guided tour button.
- 375 tests pass; CI (ruff, pytest, smoke) runs on every push.

## Review claim (16 Dec)

**Claim:** `decision_flip` matches the best carbon-aware scheduler on emissions, with 2–6× less
scheduling work and a proof (P1) that skipping work never changes a decision. That makes it a
practical option for a production scheduler.

Evidence:
- Never worse: ties or wins against the best baseline in all 55 win/lose cells (F32) and runs A–F (F35–F39).
- Work: about half the full re-scores of `fixed_savings`/`periodic` without ML, 5–6× fewer with ML; 3–8× fewer moves.
- Against `fcfs` under heavy load: −8.3 % (X11 forecasts, F39), −7.3 % (no ML, F37), −3.7 % (both ML parts, F38); lower in 4 of 4 replicates each time.
- With ML it has the lowest carbon of every policy, at light (F36) and heavy load (F38).
- Misses stay within 1 pp of `place_once`.

Do not claim:
- That it beats `place_once` on carbon: every gap is a tie (−25 to −174 kg; intervals cross 0). On test: −55 kg, not significant.
- That ML lowers carbon in general: X11 forecasts lower it, X10 runtimes raise it at heavy load (F39). The X11-only setting was chosen on validation, so its gain is optimistic.
- Proof at real scale: everything is simulated; heavy-load runs have 4 replicates.

Results were frozen before seeing test data; thresholds were never tuned on test or on these runs.

## Left before the review

| Work | When | Notes |
|---|---|---|
| Click through the Guided tour and the why-card once in a browser | before 14 Dec | Only checked headless and by tests |
| Paper (IEEEtran) and EL report | 14 Dec | Numbers from `docs/regions5/`, `docs/test_results/`, `docs/scaling/`, `docs/win_lose/` |
| Slides; check every number against the `docs/` tables | 15 Dec | |
| Multi-laptop k3s run | optional | `deploy/k3s/README.md` |

## Read in this order

1. This file.
2. `CLAUDE.md`: rules that must not break, and commands.
3. `docs/decisions.md`: what was decided and why, by phase.
4. The PRD section you need; `CLAUDE.md` shows how to find it without reading the whole file.

To explore the code, use `graphify query "<question>"` if the graph is built (`uv tool install graphifyy`, then `uv tool run --from graphifyy python scripts/build_graph.py`).

## Reproducing the five-site results

```bash
uv run flipwise compare --config configs/regions5.yaml --split validation --policies all --replicates 12 --jobs 4        # A
uv run flipwise compare --config configs/regions5_ml.yaml --split validation --policies all --replicates 12 --jobs 4     # B
# Heavy load: C regions5, D regions5_ml, E regions5_x10, F regions5_x11
uv run flipwise compare --config configs/regions5_x11.yaml --split validation --policies decision_flip,place_once,fcfs,periodic,fixed_savings --replicates 4 --jobs 4 --set splits.validation.sampling=0.5
```

ML configs need `uv sync --extra ml`. A heavy-load compare takes 1–3 h with 4 workers.

## Waiting on a decision

| Item | Question | Who |
|---|---|---|
| B1 | Does the mentor confirm the scope, including the v0.8 method changes? | Mentor |
| B3 | Mostly resolved (D58): kgCO2 is a bracket, `measured` to `nameplate`. Still open: a CPU model for the PAI machines (10 W per core assumed) | Team |

## Things that will catch you out

- **Data:** only `data/processed/` exists here; `data/raw/` is gone. Checksums match the manifests, and `flipwise validate` passes.
- **Trace days count from 1970-01-01 UTC+8**, so day 25 is a Monday and the first job arrives on day 6.6.
- **Results in `results/` are reused by `run_id`, which does not cover code.** After changing simulator, planner or policy code, delete `results/` or the old runs come back as if current. Check `git.commit` in a run's `manifest.json`.
- **`--set` only overrides keys that already exist in the config.** That is why the ML runs use their own configs (`regions5_ml.yaml`, `regions5_x10.yaml`, `regions5_x11.yaml`).
- **Single-week emissions totals are noisy** because of F4. Don't draw conclusions from one replicate.
- **`g_rel` differs by policy:** `fixed_savings` is 0.01 and `decision_flip` 0.05. P1 and ablation A1 need the same `g_*` on both; `scripts/check_p1.py` already does this.
- **Tuning:** never tune thresholds on test-period data (trace days 46–73, carbon from 1 Sep 2023).
- **Long runs:** keep the laptop plugged in and awake (`systemd-inhibit`); stop processes by PID, not `pkill -f`.

## Ending a session

1. Update this file: where we are, what is left, anything newly confusing.
2. Add any new decision or finding to `decisions.md`, and change the PRD in the same commit if the design changed.
3. Run `graphify update .` if the graph is in use.
