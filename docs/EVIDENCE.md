# Why decision-flip works: formulas, proofs and evidence

Written for the EL Phase 3 review (16 Dec 2026). It gathers in one place the formulas, the proofs and the measured evidence for the proposed policy, `decision_flip`. Every number cites the file it comes from. The specification is `docs/prd.md` (v0.9.10); decisions and findings are `D*` and `F*` in `docs/decisions.md`. Where the PRD, the code and a proof do not line up exactly, the difference is listed in §8 ("Gaps found") rather than smoothed over.

**Thesis, stated with its limits.**

1. `decision_flip` reaches about the same carbon as exhaustive re-planning (`fixed_savings`, `periodic`) with about half the work (§5.4, §5.6).
2. Its screen never skips a re-scoring that could have produced a move under its own gate. This is proved (Theorem 2, Corollary 3), under stated conditions.
3. It is never worse than never re-planning (`place_once`) on carbon in any cell measured. This is empirical, not proved, and its deadline-miss rate is slightly higher (+0.2 pp on test), inside the 1 pp allowance (§5.1, §5.7).

What is **not** claimed: that `decision_flip` has the lowest emissions (D51), or that its test-set carbon is lower than `place_once`'s. The test difference has a confidence interval that crosses zero (§5.2).

---

## Contents

1. Problem statement and notation
2. Formulas, derivations and why each has its form
3. Theorems and proofs
4. Parameter justification
5. Empirical evidence
6. Threats to validity and limitations
7. Anticipated examiner questions
8. Gaps found

---

## 1. Problem statement and notation

### 1.1 Problem

Three virtual datacentres (Delhi NCR, Mumbai, Chennai on the NR, WR and SR grids) receive GPU jobs from the Alibaba GPU trace v2020. Each job has a deadline. At arrival, a carbon-aware scheduler places each job at a site and a release slot that minimise forecast emissions. A new carbon forecast arrives every 30 minutes. With it, the best plan for a waiting job may change.

The question (PRD §3.2): **when** is it worth re-planning a pending job? Re-planning every job at every update is costly. It also moves jobs for gains smaller than forecast error. Never re-planning ignores new information. `decision_flip` re-scores a job only if a cheap bound shows a move is possible. It then moves the job only if the gain beats a threshold plus a noise margin.

Running jobs are never moved (no migration, CLAUDE.md rule 3).

### 1.2 Notation

| Symbol | Meaning | Unit | Source |
|---|---|---|---|
| $t$ | simulated time (integer Unix s, UTC) | s | PRD §8.5 |
| $k$ | half-hour slot, $\Delta = 1{,}800$ s | – | PRD §6.2 |
| $r$, $r_d$ | grid region; region of datacentre $d$ | – | PRD §6.2.1 |
| $v$ | forecast capture (vintage); visible iff $v \le t$ | s | PRD §6.2.4 |
| $A(r,k)$ | true carbon intensity | gCO2/kWh | PRD §6.2.2 |
| $F(r,k,v)$ | forecast intensity of slot $k$ made at $v$ | gCO2/kWh | PRD §6.2.4 |
| $e_{05}(b), e_{95}(b)$ | 5th and 95th percentile forecast residual in lead bucket $b$ | gCO2/kWh | PRD §6.8 |
| $G(r,f,k)$, $EF_f$ | generation of fuel $f$; CEA emission factor | MWh; gCO2/kWh | PRD §6.2.2 |
| $P_j$ | allocated power of job $j$ | kW | PRD §7.1 |
| $R_j$ | actual runtime (evaluator only) | s | PRD §6.4 |
| $r_{q05}, r_{q50}, r_{q90}, r_{q95}$ | frozen runtime quantiles of $j$'s user (or GPU class) | s | PRD §6.5 |
| $D_j$ | deadline | s | PRD §6.6 |
| $c = (d, s)$ | candidate: datacentre $d$, release slot $s$ | – | PRD §9.2 |
| $w_{lo}, w_{mid}, w_{hi}$ | projected queue wait of a candidate | s | PRD §9.3 |
| $\tau_k(x, \rho)$ | overlap of $[x, x+\rho)$ with slot $k$ | s | PRD §9.4 |
| $K_{j,d} = \mathrm{PUE}_d \cdot P_j / 3600 / 1000$ | kg per second of execution per gCO2/kWh | kg/(s·gCO2/kWh) | PRD §9.4 |
| $C(r, x, \rho) = \sum_k \tau_k(x,\rho)\, F(r,k,v)$ | forecast carbon of running $\rho$ s from $x$ | s·gCO2/kWh | PRD §10.3 |
| $\hat S_c$, $[L_c, U_c]$ | point score and interval of candidate $c$ | kgCO2 | PRD §9.4 |
| $a$, $b$ | incumbent plan; best feasible alternative | – | PRD §10.3, §10.5 |
| $g_{\min}(j)$ | move gate | kgCO2 | PRD §10.3 |
| $\theta$, $w_{ab}$ | noise-margin weight; paired noise width | –; kgCO2 | PRD §10.5 |
| $LB_j$ | screen lower bound | kgCO2 | PRD §10.4 |
| $N$ | pending (waiting) jobs at an update | jobs | PRD §14.1 |
| $C_{\max}$ | candidates per job, $\le R \times 49 = 147$ for $R = 3$ | – | PRD §9.2 |
| $S$ | slots one run spans | – | EXPLAINER §17.4 |
| $p$ | screen pass rate, `stage2_calls / screened` | – | PRD §10.9 |

---

## 2. Formulas, derivations and why each has its form

Each subsection gives the formula, its derivation, why it has this form, and a worked example taken from the docs.

### 2.1 Carbon truth: generation-weighted emission factor

$$A(r,k) = \frac{\sum_f G(r,f,k)\, EF_f}{\sum_f G(r,f,k)} \quad [\text{gCO2/kWh}]$$

- **Derivation.** Grid intensity is emissions divided by energy. Fuel $f$ emits $G \cdot EF_f$ (MWh × g/kWh, which gives kg once the factor 1,000 is cancelled by the same factor in the denominator). The ratio is then g/kWh.
- **Why this form.** It is the standard production-based intensity. Emission factors come from the CEA CO2 Baseline Database, User Guide v19.0, Table 6 (FY 2022-23): coal 978, lignite 1,286, gas 478 g/kWh. Hydro, nuclear, solar and wind are 0 (EXPLAINER §17.2; PRD §6.2.2).
- **Limitation.** Inter-regional flows are ignored (PRD §6.2.2).

### 2.2 Forecasts: real error paths on Indian truth

$$F(r,k,v) = \max\bigl(0,\; A(r,k) + \alpha\, s_r\, E_{g(r)}(k,v)\bigr), \qquad s_r = \frac{\overline{A(r,\cdot)}}{\overline{A_{gb}(g(r),\cdot)}}$$

- **Derivation.** $E_g(k,v) = F_{gb} - A_{gb}$ is a real NESO forecast error for GB region $g$, slot $k$ and capture $v$. Scaling it by the ratio of mean intensities moves it to the Indian level.
- **Why this form.** Additive scaled errors are used because relative errors explode where GB intensity is near zero. Real error paths are used instead of random noise because independent noise per $(k,v)$ would jitter between captures. That jitter would inflate churn for every re-planner and unfairly favour a noise margin (PRD §6.2.4).
- **Worked example** (EXPLAINER §5): an NR slot with $A = 650$ g/kWh; the London forecast 10 h ahead was 12 g/kWh too high ($E = +12$); with $\alpha = 1$ the Indian forecast is $650 + s_r \cdot 12$.

### 2.3 Emissions

$$M_j = \sum_k \mathrm{PUE}_d \cdot P_j \cdot \frac{\tau_{jk}}{3600} \cdot \frac{A(r_d,k)}{1000} \quad [\text{kgCO2}]$$

- **Units.** kW × h = kWh; kWh × gCO2/kWh = gCO2; ÷ 1,000 = kgCO2 (PRD §7.1). $\mathrm{PUE}_d = 1$, so results are IT energy.
- **Why this form.** It is energy times intensity, integrated slot by slot, because intensity changes every half hour. The constants only convert units; they are not a modelling choice (EXPLAINER §17.2).
- **Power.** $P_j = \text{gpu\_req}_j \cdot p_{gpu} + \text{cpu\_req}_j \cdot p_{cpu}$. The evaluator reports a bracket (D58): `nameplate` (datasheet power of every requested GPU, an upper bound) and `measured` (datasheet power × measured GPU use from `pai_sensor_table`, a lower bound that omits idle draw). The scheduler always scores with a fixed scale of 0.3 kW per GPU and 0.01 kW per core (PRD §7.2, F24).
- **Worked example 1** (EXPLAINER §5.7): 8 × V100, 48 cores, 2 h at 700 g/kWh. Nameplate $P = 8 \cdot 0.30 + 48 \cdot 0.01 = 2.88$ kW; $E = 5.76$ kWh; $M = 5.76 \cdot 700 / 1000 = 4.03$ kg.
- **Worked example 2** (EXPLAINER §5.7): 2.88 kW, start 10:15, 1 h, crossing slots at 700, 680 and 650 g/kWh with overlaps 900, 1,800 and 900 s: $2.88 \cdot (175 + 340 + 162.5)/1000 = 1.95$ kg.

**Remark (why power matters less than it seems, PRD §7.3, R-EN-3).** For one job, $P_j$ multiplies every candidate's score by the same factor. Rankings and relative-gate decisions therefore do not depend on it. Only absolute thresholds and fleet totals do. This is why the power bracket could be applied after the fact without changing a single decision (F25: 392 re-measured runs, decisions byte-identical).

### 2.4 Runtime quantiles and deadlines

- Quantiles: for each user with $\ge n_{\min} = 20$ calibration jobs (trace days 0–20), the empirical q05, q50, q90, q95 of runtime; otherwise the job's GPU-class quantiles. They are then frozen (PRD §6.5).
- Deadline: $D_j = \text{arrival}_j + 14{,}400 + 2 \cdot r_{q90}$ (PRD §6.6).
- **Why this form.** The deadline uses only the frozen estimate, so it reveals nothing about the actual runtime beyond what the scheduler already sees (information boundary).
- **Worked example** (EXPLAINER §5.6): $r_{q90} = 7{,}200$ s gives $D = \text{arrival} + 28{,}800$ s; a job arriving at 10:00 IST must finish by 18:00 IST.

### 2.5 Candidates

$\text{slot}_0 = \lceil t \rceil_{\text{slot}}$, $\text{latest} = \min(\text{slot}_0 + H_{\text{defer}},\ \lfloor D_j - r_{q90} \rfloor_{\text{slot}})$, $H_{\text{defer}} = 24$ h. Candidates are every eligible site × every slot in $[\text{slot}_0, \text{latest}]$, so at most $3 \times 49 = 147$ (PRD §9.2).

**Worked example** (EXPLAINER §5.8): at 10:07, deadline 18:00, $r_{q90} = 2$ h: slots 10:30 … 16:00, i.e. 12 slots × 3 sites = 36 candidates.

### 2.6 Queue-wait estimate

For site $d$ and runtime quantile $q \in \{q05, q50, q95\}$, a usage profile is built by list scheduling: running jobs hold their request until $\text{start} + \max(r_q, (t - \text{start}) + 60)$; queued, then placed-but-unreleased jobs are placed first-fit (PRD §9.3). For candidate $(d,s)$, $s_q$ is the earliest time $\ge s$ at which $j$ fits for $r_q$. Then

$$w_{lo} = \min_q s_q - s, \qquad w_{mid} = s_{q50} - s, \qquad w_{hi} = \max_q s_q - s.$$

- **Why this form.** List scheduling is the natural simulation of the datacentre's own FIFO first-fit dispatch. The min and max over quantiles guard against list-scheduling anomalies, where a longer runtime can give an earlier start. It is a heuristic, not a bound; its coverage is measured (validation 89.8 %, EXPLAINER §17.2).
- **Property used in §3.** $s_q \ge s$ by construction, so $w_{lo}, w_{mid}, w_{hi} \ge 0$ and $w_{mid} \le w_{hi}$.
- **Worked example** (EXPLAINER §5.9, toy): Delhi's 4 GPUs are held by J1 and J2 until 3,600 s; J3 needs 4 GPUs, so candidate (Delhi, slot 0) has $w = 3{,}600$ s.

### 2.7 Candidate score and interval

$$\hat S_c = K_{j,d} \sum_k \tau_k(s + w_{mid}, r_{q50})\, F(r_d,k,v) = K_{j,d}\, C(r_d,\ s + w_{mid},\ r_{q50})$$

$$L_c = K \sum_k \tau_k(s + w_{lo}, r_{q05}) \max(0, F + e_{05}(b_k)), \qquad U_c = K \sum_k \tau_k(s + w_{hi}, r_{q95}) (F + e_{95}(b_k))$$

- **Why this form.** $\hat S$ is §2.3 with forecast intensity and the median runtime: the expected kgCO2 on current information. $[L, U]$ takes every source at its optimistic or pessimistic end. Summing per-slot quantiles assumes perfectly correlated errors across slots, so the interval is deliberately wide (PRD §9.4). Measured carbon coverage on validation is 91.2, 92.6, 91.2 and 91.3 % per lead bucket (nominal 90 %); on test 88.8, 88.7, 88.5 and 86.7 % (EXPLAINER §17.2; `docs/test_results/README.md`).
- **Cost.** With prefix sums of $F$ per region and vintage, one $C(\cdot)$ is O(1) (PRD §10.3); one candidate also needs wait-profile lookups.
- **Worked example** (EXPLAINER §5.10, illustrative): 0.76 kW, $r_{q50} = 2$ h, forecasts 650, 650, 640, 640: $\hat S = 0.76 \cdot 0.5 \cdot 2{,}580 / 1000 = 0.98$ kg.

### 2.8 Feasibility and choice

Candidate $c$ is feasible iff it fits, $\text{slot}_0 \le s \le \text{latest}$ (not applied to a queued incumbent), a projected start exists, **$s + w_{hi} + r_{q90} \le D_j$**, and every slot it needs has a known or extrapolated forecast (PRD §9.5). Among feasible candidates the lowest $\hat S$ wins; ties within $10^{-9}$ kg go to the earlier start, lower `dc_id`, earlier slot (PRD §9.1). The ablation `feasibility = point` replaces the deadline check by $s + w_{mid} + r_{q50} \le D_j$.

- **Why this form.** Constraint first, then carbon: no weighted carbon/latency score, so no weight can be tuned to favour a policy (PRD §9.1). The conservative check (q90 runtime, upper wait) is shared by every policy (D9).
- **Fallback.** With no feasible candidate, take the earliest pessimistic finish and flag `deadline_risk` (PRD §9.5).

### 2.9 The gate

$$g_{\min}(j) = \max(g_{abs},\ g_{rel} \cdot \hat S_a) + \kappa_{switch} + \kappa_{queue}\,[\text{QUEUED}] + \lambda_{ovh}$$

Frozen for `decision_flip`: $g_{rel} = 0.05$, all others 0, so $g_{\min} = 0.05\,\hat S_a$ (PRD §14.5).

- **Why this form.** A relative threshold is invariant to the power scale (§2.3 remark). The additive terms let a deployer price switching, leaving a queue and re-planning overhead; they are 0 in the study and exist for sensitivity.

### 2.10 Stage 1: the screen's lower bound

$$X_j = [\text{slot}_0,\ x_{\max}], \quad x_{\max} = D_j - r_{q90}; \qquad LB_j = \min_{d \text{ eligible}} K_{j,d} \min_{x \in X_j} C(r_d, x, r_{q50}),$$

with $LB_j = +\infty$ if $x_{\max} < \text{slot}_0$. The screen **fails** (skip the full re-score, log `SCREEN_FAIL`) iff $\hat S_a - LB_j < g_{\min}(j)$ (PRD §10.4; code `planner.lower_bound`, `CarbonTable.min_window`).

- **Why this form.** It is the score of the cleanest $r_{q50}$-long window, in any eligible region, starting anywhere a feasible candidate's point start can lie, with queues ignored. Theorem 1 proves it is a true lower bound.
- **Why the minimum is cheap.** $x \mapsto C(r, x, \rho)$ is piecewise linear, with corners only where $x$ or $x + \rho$ is on a slot boundary. So the minimum over $X_j$ is attained at one of those points or at an end of $X_j$. `min_window` evaluates exactly that set with prefix sums: O(slots in $X_j$) per region, and no wait profiles.
- **Why the window is deadline-limited.** The v0.7 bound searched 8 days in any region and passed 100 % of checks (F1). The deadline-limited bound passes 40.6 % on validation (EXPLAINER §5.12) and 44.3 % on test (EXPLAINER §17.4).
- **Worked example** (EXPLAINER §5.14): 0.6 kW job, $\hat S_a = 0.6 \cdot 2 \cdot 650/1000 = 0.78$ kg; cleanest 2 h window before 19:00 is Chennai at 450 g/kWh, $LB = 0.54$ kg; $g_{\min} = 0.039$ kg; $0.78 - 0.54 = 0.24 \ge 0.039$, so the screen passes.

### 2.11 Stage 2: paired noise width and the decision-flip condition

$b = \arg\min_{c \ne a,\ c \text{ feasible}} \hat S_c$. The paired width is

$$w_{ab} = \tfrac12\bigl[(U'_a - L'_a) + (U'_b - L'_b)\bigr] + \tfrac12\bigl|\Delta(r_{q95}) - \Delta(r_{q05})\bigr|, \qquad \Delta(r) = \hat S_a(r) - \hat S_b(r),$$

where $L', U'$ are the §2.7 interval with runtime held at $r_{q50}$. **Move** iff

$$\hat S_a - \hat S_b \ \ge\ g_{\min}(j) + \theta_{\text{eff}}\, w_{ab} \quad\text{and}\quad \hat S_a - \hat S_b > 0,$$

with $\theta_{\text{eff}} = \theta = 0.1$, or $0$ if the interval is malformed or $w_{ab} > w_{\max}\,\hat S_a$, $w_{\max} = 2$ (PRD §10.5, §10.7).

- **Why paired.** A longer run costs more at both sites, so runtime spread moves $\hat S_a$ and $\hat S_b$ together and says little about which is better. Runtime therefore enters only through the difference. The unpaired v0.7 width was "too wide" on 98.7 % of comparisons, which switched θ off almost always (F2, D27).
- **Why $> 0$.** When the gate is 0 (for example a zero-power job), a zero gain would pass at every update (D38).
- **Why $w_{\max}$.** A width above twice the score is uninformative; θ is then switched off and the comparison falls back to the plain gate. On test this happened on 23.4 % of comparisons (`docs/test_results/README.md`).
- **Worked example** (EXPLAINER §5.14): $\hat S_b = 0.564$ kg (saving 0.216), $w_{ab} = 0.46 + 0.162 = 0.62$ kg $< 2 \cdot 0.78$; needed $0.039 + 0.1 \cdot 0.62 = 0.101$; $0.216 \ge 0.101$: **MOVE**. Counter-case: $\hat S_b = 0.72$, saving $0.06 < 0.101$: **KEEP**.

### 2.12 Rescue, throttle and applying a move

- **Rescue** (PRD §10.2): if the incumbent becomes infeasible (`DEADLINE_RISK` or `NO_START`), it is re-planned with the gate bypassed. It is identical for every policy except `fcfs`, so it does not distinguish them. It is limited (once per release; not on a fallback placement; a queued job only if a feasible alternative exists) so an at-risk job does not lose its queue place at every update.
- **Throttle**: skip if $n_{moves} \ge 3$ or $t < \text{last\_rescore} + \text{cooldown}_s$, $\text{cooldown}_s = 1{,}800$ (code `Replanner._throttled`). It applies identically to every re-planner.
- **Applying a move** (PRD §10.6): moves within one update are applied one at a time, and both sites' wait profiles are rebuilt before the next job is checked. This prevents a "stampede" into one cheap slot (R-TRIG-8).

---

## 3. Theorems and proofs

### 3.1 Setting and assumptions

Fix a scenario. Let $\mathsf{FS}$ be `fixed_savings` and $\mathsf{DF}_\theta$ be `decision_flip` with noise weight $\theta$. The code makes `DecisionFlip` a subclass of `FixedSavings`; at $\theta = 0$ only `screen_fails` differs (`src/flipwise/policies.py`).

- **(A1) Shared inputs.** Both use the same scenario object, planner, feasibility check, rescue rule, dispatcher and tie orders (PRD §11; CLAUDE.md rule 5).
- **(A2) Equal gate parameters.** Same $g_{abs}, g_{rel}, \kappa_{switch}, \kappa_{queue}, \lambda_{ovh}$, `max_moves`, `cooldown_s`, and the same `feasibility` mode.
- **(A3) Update spacing.** Consecutive `CARBON_UPDATE` times differ by at least `cooldown_s`. With the default 1,800 s this holds on the data used: all 13,729 captures in `data/processed/capture_coverage.csv` are 1,800 s apart or a multiple of it (minimum gap 1,800 s; checked 7 Dec 2026).
- **(A4) Determinism** of each policy given state (Theorem 5).

### 3.2 Lemma 1 (the screen bound is a true lower bound)

**Lemma 1.** For a pending job $j$ at time $t$ and every feasible candidate $c = (d, s)$: $\hat S_c \ge LB_j$. If no $x$ is admissible ($x_{\max} < \text{slot}_0$), no feasible candidate exists.

*Proof.* By §2.7, $\hat S_c = K_{j,d}\, C(r_d, x_c, r_{q50})$ with $x_c = s + w_{mid}$.

1. Lower end: the Range check gives $s \ge \text{slot}_0$, and $w_{mid} \ge 0$ (§2.6), so $x_c \ge \text{slot}_0$.
2. Upper end (conservative mode): the Deadline check gives $s + w_{hi} + r_{q90} \le D_j$, and $w_{mid} \le w_{hi}$, so $x_c \le D_j - r_{q90} = x_{\max}$. In `point` mode the check is $s + w_{mid} + r_{q50} \le D_j$, so $x_c \le D_j - r_{q50}$, which is the $x_{\max}$ the code uses in that mode (`planner.lower_bound`, line `finish_s = ...`).
3. Fit: $c$ fits $d$, so $d$ is eligible in the outer minimum.
4. Carbon: feasibility requires every slot of $[x_c, x_c + r_{q50})$ to be known or extrapolated, so $x_c$ is not among the windows `min_window` discards as unknown.

Hence $x_c \in X_j$ and $\hat S_c \ge K_{j,d} \min_{x \in X_j} C(r_d, x, r_{q50}) \ge LB_j$. The piecewise-linearity argument of §2.10 shows that `min_window` returns the exact minimum over $X_j$. The code multiplies the result by $1 - 10^{-12}$ (`LB_ROUNDING_GUARD`), which only lowers the bound, so soundness is kept against floating-point rounding. If $X_j = \emptyset$, step 2 shows no feasible $c$ exists, and $LB_j = +\infty$ is consistent. ∎

*Remark.* The window ignores the Range upper limit $\text{latest} \le \text{slot}_0 + H_{\text{defer}}$ and all queues. Both only enlarge the set minimised over, which makes the bound looser, never unsound. Verified by `tests/test_decision_flip.py::test_bound_never_exceeds_a_feasible_score_r_trig_1` (randomised) and `test_min_window_matches_brute_force_r_trig_1`, and in debug runs by an assertion on every Stage-2 call (`SimulationInvariantError` if $\hat S_b < LB$).

### 3.3 Lemma 2 (a skipped job could not clear the gate)

**Lemma 2.** If the screen fails for $j$ ($\hat S_a - LB_j < g_{\min}(j)$), then for every feasible $c \ne a$ and every $\theta_{\text{eff}} \ge 0$ with $\theta_{\text{eff}} w_{ac} \ge 0$: $\hat S_a - \hat S_c < g_{\min}(j) + \theta_{\text{eff}} w_{ac}$. So the gate rejects every alternative.

*Proof.* By Lemma 1, $\hat S_a - \hat S_c \le \hat S_a - LB_j < g_{\min}(j) \le g_{\min}(j) + \theta_{\text{eff}} w_{ac}$. ∎

### 3.4 Theorem 2 (P1: soundness of the screen)

**Theorem 2 (P1).** Under (A1)–(A4), $\mathsf{DF}_0$ and $\mathsf{FS}$ make the same decision for every job at every event. Their `jobs.csv` and `events.log` are identical. Only `stage2_calls`, the `SCREEN_FAIL` records in `decisions.csv`, and planner time differ.

*Proof, by induction over events in heap order.* Before the first event the states are equal. Assume equal states before an event.

- **Non-update events** (arrival placement, release, dispatch, completion, rescue at release) run shared code on equal state, so the states stay equal.
- **A `CARBON_UPDATE` at time $t$.** Both process pending jobs in the same order $(D_j, \text{arrival}_j, \text{job\_id})$. For one job, given equal state:
  1. The incumbent re-score and any rescue are shared code, so they agree.
  2. Throttle. $n_{moves}$ is equal by hypothesis. `last_rescore` may differ: $\mathsf{FS}$ records every re-score, $\mathsf{DF}$ only those past the screen. But any recorded `last_rescore` is at an earlier update time $t' < t$, and by (A3) $t \ge t' + \text{cooldown}_s$. So the condition $t < \text{last\_rescore} + \text{cooldown}_s$ is false in both policies, whatever their histories.
  3. If the screen fails, $\mathsf{DF}_0$ keeps $j$. By Lemma 2 with $\theta_{\text{eff}} = 0$, $\mathsf{FS}$ rejects every alternative and also keeps $j$ (or finds none).
  4. If the screen passes, both call the same deterministic planner on the same state, get the same $b$, and apply the same rule $\hat S_a - \hat S_b \ge g_{\min}$ and $> 0$ (the width term vanishes at $\theta = 0$).
- A move is applied, and profiles rebuilt, before the next job in both policies (§2.12), so the states stay equal job by job, and dispatch then acts on equal state. ∎

**Remarks.**

1. **When it fails.** If (A3) fails, step 2 fails. This was seen with `cooldown_s` = 7,200 s (F26). P1 says nothing about $\theta > 0$ against $\mathsf{FS}$, where `decision_flip` deliberately moves less.
2. **The headline pair is not a P1 pair.** The frozen $\mathsf{FS}$ uses $g_{rel} = 0.01$ and $\mathsf{DF}$ uses 0.05 (D47), so (A2) does not hold for the results of §5.2. P1 is checked with equal parameters (ablation A1, `scripts/check_p1.py`).
3. **Evidence that the code matches the proof.** `docs/validation/p1.csv`: identical `jobs.csv` and `events.log` on all 12 of 12 validation replicates, with 185,188 full re-scores against 492,783 (62 % fewer). Also the dev week (11,956 decisions, PRD §10.11) and `test_p1_on_the_toy_r_trig_2`, `test_screen_changes_no_decision_p1_r_trig_2`.

### 3.5 Corollary 3 (the screen is free at θ > 0, under a sign condition)

**Corollary 3.** Under (A1), (A3) and (A4), `decision_flip` with the screen gives the same decisions as `decision_flip` without it (ablation A2), at any $\theta \ge 0$, provided $\theta_{\text{eff}} w_{ab} \ge 0$ on every comparison.

*Proof.* As Theorem 2, with Lemma 2 at the given $\theta_{\text{eff}}$ in step 3, and with both variants applying the same width rule in step 4. ∎

*Remark.* $\theta \ge 0$ always, but the code does not enforce $w_{ab} \ge 0$ (see Gap G2). Evidence: with the screen on and off, `decision_flip` gave identical kgCO2 (3,284.9) and miss rate (4.17 %) on validation, with 2.5× fewer full re-scorings (41,857 to 16,933; F29). F29 compares aggregates, not decision files.

This is the precise sense of "provably never skips a beneficial move": a skipped job could not have cleared **the same policy's** gate. It does not say that every carbon-reducing move is made; moves below the gate are rejected by design.

### 3.6 Theorem 4 (cost per update)

Let $c_{inc}$ be the cost of re-scoring the incumbent (one candidate), $c_{cand}$ the cost of scoring one candidate (O($S$) with prefix sums, plus wait-profile lookups), and $c_{LB}$ the cost of one bound: O($R \cdot S_X$), $S_X$ the slot boundaries in $X_j$, with no wait profiles.

**Theorem 4.** Ignoring throttling and shared work (placement, rescue, dispatch, profile rebuilds after moves), per update:

$$T_{\mathsf{FS}}(N) = N\,(c_{inc} + C_{\max}\, c_{cand}) = O(N \cdot C_{\max} \cdot S),$$
$$T_{\mathsf{DF}}(N) = N\,(c_{inc} + c_{LB}) + p\,N\,C_{\max}\,c_{cand} = O(N \cdot R \cdot S_X) + p \cdot O(N \cdot C_{\max} \cdot S).$$

*Proof.* $\mathsf{FS}$ re-scores every non-throttled pending job against all candidates. $\mathsf{DF}$ re-scores the incumbent and computes $LB_j$ for every such job, then runs the full re-score only for the fraction $p$ that pass. Linearity of expectation over jobs gives the expected cost. ∎

**Remarks.**

1. **Worst case is not improved.** At $p = 1$ both are $O(N \cdot C_{\max} \cdot S)$. The screen lowers expected cost by filter-then-verify (EXPLAINER §17.4).
2. **The saving is about $1 - p$** only when $c_{LB} \ll C_{\max}\,c_{cand}$ and shared work is small. Measured on test: $p = 0.443$ (ideal re-score saving 56 %), measured 54 % fewer `stage2_calls`, and 42 % less total scheduler CPU, because placement, rescue and dispatch are shared costs the screen does not touch (EXPLAINER §17.4, §17.5).
3. **$S_X$ is not capped at 49.** $X_j$ runs to $D_j - r_{q90}$, not to $\text{slot}_0 + H_{\text{defer}}$, so for long deadlines $c_{LB}$ grows with the deadline window (Gap G4). It is still one prefix-sum lookup per boundary, against wait-profile queries for each of up to 147 candidates.
4. **Over a run** there are a fixed number of updates (720 over 15 days), so total cost is linear in the mean number of waiting jobs if the per-update cost is. Profile rebuilds after moves could add a second factor of $N$; the measured slopes (§5.4) show they do not dominate.

### 3.7 Theorem 5 (determinism)

**Theorem 5 (R-SIM-1).** For a fixed config and seed, `events.log`, `jobs.csv` and `decisions.csv` are byte-identical across runs on the same platform.

*Proof sketch.* The simulator is a function of its inputs if every step is.

1. Events are popped from a heap keyed by $(t, \text{priority}, \text{seq})$ (`simulator._push`), with fixed priorities (`models.Priority`: CARBON_UPDATE 1, JOB_COMPLETE 2, JOB_ARRIVAL 3, JOB_RELEASE 4, …) and `seq` assigned in push order. Push order is itself determined by earlier, deterministic steps, so the key is a total order with no ties.
2. Jobs are processed in $(D_j, \text{arrival}_j, \text{job\_id})$ order, datacentres in `dc_id` order, candidates in `(dc_id, slot)` order, ties in §2.8 order. No set or dict iteration decides an outcome.
3. The only randomness is job sub-sampling (a hash of `job_id` with a seed) and seeded bootstrap draws in reporting.
4. Wall clock: `time.perf_counter` feeds only timing fields in `metrics.json`, never a decision or the three logs.
5. Arithmetic is IEEE-754 double in a fixed order of operations. ∎

**Remarks.** The claim is for the three log files, not `metrics.json`, whose CPU timings vary. Byte-identity across different machines or numpy builds is not proved: floating-point library behaviour could differ (Gap G8). Evidence: `test_byte_identical_reruns_r_sim_1`; `--mode remote` byte-identical to `inproc` on the toy for all 7 policies (DT1 F16/F19, DT2 F20, DT3-K F33) and on the dev week for `decision_flip` (`jobs.csv` hash `3f222d58…`, F20).

### 3.8 Proposition 6 (information boundary)

**Proposition 6.** No policy except `pig` can condition a decision at time $t$ on (i) the actual runtime of a job not completed by $t$, (ii) `end_s` of a running job, (iii) true carbon $A$, or (iv) any forecast capture $v > t$.

*Argument (by construction, then by test).*

1. Policies receive only a `SchedulerView` (PRD §8.7). It holds copies of visible fields; (i)–(iii) are not among them.
2. The forecast vintage is selected by binary search over capture times $\le t$ (`carbon.py`, `bisect_right(self.captures, t_s)`), so (iv) is not reachable through the view.
3. Deadlines and runtime quantiles are built only from frozen calibration data (§2.4), so no visible field encodes (i).
4. Only `pig` receives an `OracleView` (a subclass that adds the hidden fields), and its run manifest records `uses_oracle = 1`.

*Test.* R-LEAK-1 perturbs the runtimes of unfinished jobs ×10; R-LEAK-2 replaces all captures after $t$ and all truth with random values. Decisions up to $t$ must be identical (`tests/test_leakage.py`, every policy). ∎

*Remark.* Python cannot stop reflection, so this is enforcement by interface plus a perturbation test, not a formal non-interference proof.

### 3.9 Proposition 7 (statistics: crossed bootstrap and Holm)

Replicates form a grid: trace slice $i$ × carbon start $c$ (3 × 4 on validation, 4 × 4 on test; PRD §14.2). Let $\delta_{ic}$ be the paired difference (policy minus `place_once`) on replicate $(i,c)$. A natural model is

$$\delta_{ic} = \mu + \alpha_i + \beta_c + \varepsilon_{ic},$$

with a slice effect $\alpha_i$, a carbon-week effect $\beta_c$ and noise.

**Proposition 7.** (a) A bootstrap that resamples the 12 or 16 replicates as independent omits $\mathrm{Var}(\alpha)$ and $\mathrm{Var}(\beta)$ from the variance of $\bar\delta$ under new weeks, so its interval is too narrow for a claim about unseen weeks. (b) The pigeonhole (two-way) bootstrap, which resamples slices and carbon starts separately with replacement and averages every sampled pair (Owen 2007), keeps both terms and is conservative (D70; `reporting.crossed_bootstrap_ci`).

*Argument.* $\mathrm{Var}(\bar\delta) = \mathrm{Var}(\alpha)/I + \mathrm{Var}(\beta)/C + \mathrm{Var}(\varepsilon)/(IC)$ for a new draw of slices and weeks. Resampling replicates iid estimates roughly $\mathrm{Var}(\delta)/(IC)$, which divides the slice and week terms by $IC$ instead of $I$ and $C$. Owen's pigeonhole bootstrap resamples each factor, so its variance contains each term at least once; it is known to be mildly conservative. ∎

*Measured.* Crossed intervals are 1.4–2× wider than replicate intervals (F28).

**Holm.** `p_value` is an exact sign-flip test of the sharp null "the policies behave identically on these replicates": under that null each $\delta_{ic}$ is symmetric about 0. With $n = 16$ the smallest two-sided p is $2/2^{16} = 3.05 \times 10^{-5}$, the value seen for `fcfs` and `pig` in `docs/test_results/paired.csv`. Holm's step-down adjustment (`reporting.holm_adjust`), applied across the six comparisons with `place_once` within each metric, controls the family-wise error rate at level α for any dependence between the tests. These p-values say nothing about other weeks; the crossed interval is used for headline claims (PRD §14.7).

*Remark.* With 3 or 4 levels per factor the crossed interval is coarse. That is a stated limitation, not fixed by adding replicates after the fact (PRD §14.7).

---

## 4. Parameter justification

kgCO2 in this table is in the scheduler's uniform-scale units of the sweep files (`docs/validation/sweep_means.csv`) or the D58 measured units where stated; compare values within a row only. Selection rule (PRD §14.5): lowest kgCO2 with miss rate ≤ `place_once` + 1 pp; ties go to fewer `stage2_calls`.

| Parameter | Value | Kind | Justification and result | Source |
|---|---|---|---|---|
| Slot length | 1,800 s | Data rule | NESO captures are half-hourly; Indian scheduling blocks (15 min) are summed in pairs | PRD §6.2.2, §8.5 |
| $EF_f$ | coal 978, lignite 1,286, gas 478 g/kWh | Literature | CEA CO2 Baseline Database v19.0, Table 6 | EXPLAINER §17.2 |
| GPU power | V100 0.30, P100 0.25, T4 0.07, MISC 0.15 kW | Literature | NVIDIA datasheets | PRD §7.2, D58 |
| CPU power | 0.01 kW per core | Assumption | Server TDP / cores (Green Algorithms) | PRD §7.2 |
| Scheduler power scale | 0.3 kW/GPU, 0.01 kW/core | Decision | Keeps frozen thresholds; per-type scale changed 1 of 84 runs | F24 |
| PUE | 1.0 | Decision | IT energy only | PRD §7.4 |
| Residual quantiles | e05, e95 per lead bucket (0–6, 6–12, 12–24, 24–48 h) | Data rule | 90 % nominal; validation coverage 91–93 % | PRD §6.8 |
| $n_{\min}$ | 20 jobs per user | Data rule | 756 of 1,307 users qualify, owning 99.5 % of jobs | EXPLAINER §17.3 |
| Deadline | 4 h + 2·q90 | Design default | Swept base 1/4/24 h, k 1.5/2/4: tie with `place_once` in every cell | F32 |
| $H_{\text{defer}}$ | 24 h | Design default | Bounds candidates to 49 slots | PRD §9.2 |
| $g_{rel}$ (`decision_flip`) | 5 % | Sweep | 1/5/10/20 %: kgCO2 14,047 / 14,008 / 14,108 / 14,099; `stage2_calls` 23,257 / 16,933 / 12,351 / 7,792 | EXPLAINER §17.3 |
| θ | 0.1 | Sweep | 0/0.05/0.1/0.25/0.5: kgCO2 14,063 / 14,079 / 14,008 / 14,058 / 14,087; moves 3,857 / 2,772 / 2,289 / 1,785 / 1,564 | EXPLAINER §17.3 |
| $w_{\max}$ | 2 | Sweep | 2/3/5: 14,008 / 14,040 / 14,079; widening did not help | F13, D49 |
| `cooldown_s` | 1,800 s | Sweep + proof | 1,800 vs 7,200: `decision_flip` −12.9 kg (CI ±51.9), within noise; 1,800 equals the update interval, which P1 needs | F26 |
| `max_moves` | 3 | Sweep | 1/3/10: 3,275 / 3,285 / 3,282 (D58 measured units), all within noise; caps thrashing | F26 |
| `fixed_savings` $g_{rel}$ | 1 % | Sweep | 1/5/10/20 %: 14,032 / 14,063 / 14,110 / 14,062 | EXPLAINER §17.3 |
| `periodic` T | 30 min | Sweep + literature | 30 min/2 h/6 h: 14,057 / 14,067 / 14,089; matches GREEN's quantum | EXPLAINER §17.3 |
| `pred_error` ε | 5 % | Sweep + literature | 5/10/20 %: 14,077 / 14,114 / 14,161; matches CarbonScaler's 5 % | EXPLAINER §17.3 |
| ρ (load) | 0.7 | Design default | Tie with `place_once` in every ρ cell on the crossed CI | F32 |
| Bootstrap | 10,000 resamples, fixed seed | Convention | Percentile 95 % CI | PRD §14.7 |
| Miss allowance | 1 pp | Decision | Fixed before the freeze | PRD §14.5 |

Reading: most neighbouring cells of a sweep lie inside each other's paired 95 % CI (PRD §14.5). So ρ, slack, `max_moves` and `cooldown_s` are **design defaults shown to be harmless**, not tuned optima (EXPLAINER §17.3). All thresholds were frozen on validation (commit `cc95a54`, D47) before the single test run (D57).

---

## 5. Empirical evidence

Design: 12 validation replicates (3 trace slices × 4 carbon starts, Jul–Aug 2023) and 16 test replicates (4 × 4, Sep 2023–Jan 2024), sampling 0.1, about 9,026 jobs per test replicate. The test set was run once (D57). kgCO2 is "relative" (uniform scheduler power scale) unless marked measured or nameplate.

### 5.1 Headline: test set (16 replicates)

| Policy | kgCO2 relative | kgCO2 measured … nameplate | Miss rate | Full re-scores | Moves |
|---|---|---|---|---|---|
| `pig` (oracle) | 15,858 | 3,863 … 11,767 | 3.03 % | 0 | 0 |
| `periodic` | 16,045 | 3,871 … 11,862 | 4.00 % | 43,392 | 6,337 |
| **`decision_flip`** | **16,055** | **3,853 … 11,862** | **4.13 %** | **20,035** | **2,359** |
| `fixed_savings` | 16,079 | 3,865 … 11,885 | 4.14 % | 43,540 | 5,897 |
| `pred_error` | 16,109 | 3,856 … 11,904 | 4.02 % | 14,944 | 4,122 |
| `place_once` | 16,110 | 3,873 … 11,902 | 3.95 % | 0 | 0 |
| `fcfs` | 16,482 | 3,980 … 12,160 | 2.13 % | 0 | 0 |

Sources: `docs/test_results/README.md` (relative, misses, cost); `docs/power_bracket/README.md` (bracket). Every decision in the bracket re-runs is byte-identical to the frozen runs (F25).

### 5.2 Paired differences against `place_once`

| Split | Units | `decision_flip` − `place_once` | Replicate 95 % CI | Crossed 95 % CI | Source |
|---|---|---|---|---|---|
| Validation | relative | −146 kg | −234 to −60 | **−282 to −30** | `docs/validation/paired.csv` |
| Test | relative | −55 kg | −129 to +13 | **−191 to +35** | `docs/test_results/paired.csv` |
| Validation | measured | −13 kg | −55 to +31 | – | `docs/power_bracket/validation_measured_paired.csv` |
| Validation | nameplate | −89 kg | −158 to −15 | – | `docs/power_bracket/validation_nameplate_paired.csv` |
| Test | measured | −20 kg | −73 to +26 | – | `docs/power_bracket/test_measured_paired.csv` |
| Test | nameplate | −40 kg | −111 to +25 | – | `docs/power_bracket/test_nameplate_paired.csv` |

Plain reading:

1. On validation, in relative units, `decision_flip` is clearly below `place_once`; the crossed CI excludes 0.
2. **On test the crossed CI crosses 0.** The validation advantage over `place_once` did **not** repeat. On test, `decision_flip` cannot be told apart from `place_once`, or from any other re-planner (F21, F28).
3. Under the measured power model the validation difference also crosses 0. The relative-unit result is therefore not robust to the power model.
4. `fcfs` is clearly worse than `place_once` on test: +372 kg, crossed CI +172 to +551 (`docs/test_results/paired.csv`). Carbon-awareness itself pays; re-planning on top of it is within noise on test.
5. Holm-adjusted p for `decision_flip` vs `place_once`, kgCO2: 0.053 on validation, 0.476 on test (`paired.csv`, column `p_holm`).

### 5.3 Ablation of the screen (F29)

Validation, `decision_flip` with the screen on and off:

| | Screen on | Screen off |
|---|---|---|
| kgCO2 (measured units) | 3,284.9 | 3,284.9 |
| Miss rate | 4.17 % | 4.17 % |
| Full re-scores | 16,933 | 41,857 |

The screen cuts full re-scores 2.5×, profile builds 31 % and start queries 47 %, and changes no outcome (F29, `results/sweep_28167231248b`, local). This is Corollary 3 in practice. Together with `docs/validation/p1.csv` (Theorem 2: 12 of 12 replicates byte-identical, 62 % fewer re-scores), it supports thesis point 2.

### 5.4 Load scaling: order of growth (F30, D73)

Deterministic operation counts against mean waiting jobs, sampling 0.05–1.0, 2 validation replicates per cell (`docs/scaling/load_summary.csv`). Log-log slopes, recomputed from that file:

| Policy | Slope, profile builds | Slope, start queries |
|---|---|---|
| `decision_flip` | 0.99 | 1.03 |
| `fixed_savings` | 1.00 | 1.02 |
| `periodic` | 0.99 | 1.01 |
| `place_once` | 0.96 | 1.00 |

Every policy is $O(n)$ per run in waiting jobs, as Theorem 4 predicts with 720 fixed updates. The constant differs. At sampling 0.5 (about 340 waiting jobs):

| Policy | Profile builds | Start queries |
|---|---|---|
| `decision_flip` | 749,874 | 13,513,261 |
| `fixed_savings` | 1,195,728 | 25,851,952 |
| `periodic` | 1,205,078 | 26,542,241 |
| `place_once` | 428,520 | 5,339,199 |

So `decision_flip` does about half the work of exhaustive re-planning (start queries 0.52×, profile builds 0.63×). At sampling 1.0 only `decision_flip` and `place_once` were run (PRD §18.2). Figure: `docs/figures/fig7_load_scaling`.

### 5.5 Region scaling, 3 → 5 sites (F31)

Sampling 0.1, 2 validation replicates (`docs/scaling/region_summary.csv`). Sites ×1.67; start queries ×1.5–1.8 and profile builds ×1.15–1.5 per policy, so cost grows at most linearly in sites. At 5 sites `decision_flip` makes 4.77 M start queries, against 7.99 M (`fixed_savings`) and 8.34 M (`periodic`). kgCO2 at 5 sites is within −0.2 % to +3.9 % of 3 sites. The ranking does not change. Figure: `docs/figures/fig8_region_scaling`.

### 5.6 Measured CPU time (one machine, illustration only)

Test set, mean per replicate (EXPLAINER §17.5, from `docs/test_results/summary.csv`):

| Policy | Total scheduler s | Full re-score s | ms per re-score |
|---|---|---|---|
| `fixed_savings` | 159.4 | 106.9 | 2.43 |
| `periodic` | 153.5 | 99.3 | 2.27 |
| `decision_flip` | 93.1 | 41.4 | 2.05 |
| `pred_error` | 88.3 | 37.9 | 2.51 |
| `place_once` | 41.1 | 0 | – |

`decision_flip` uses 42 % less scheduler CPU than `fixed_savings` and 39 % less than `periodic`. One screen check costs about 0.27 ms against about 2.05 ms per full re-score (≈7.6× cheaper; the 0.27 ms is an upper bound). Following D73, CPU seconds are an illustration; the result is the growth of counts in §5.4.

`pred_error` is slightly cheaper in CPU and makes fewer re-scores (14,944), but 75 % more moves (4,122 vs 2,359).

### 5.7 Where decision-flip wins and loses (F32)

`docs/win_lose/win_lose.md`: 55 rows over the screen, width, slack, ρ, interval-scale and runtime-model sweeps, with verdict rules fixed beforehand (crossed CI; 1 pp miss allowance).

- Against `place_once`: a **tie in every sensitivity and ablation cell**, never a loss on carbon.
- At ρ = 0.4 it beats `pred_error` (−55 kg, CI −128 to −5).
- It loses only to `fcfs`, and only on misses (+1.1 to +2.5 pp, over the allowance).
- Load sweep: it beats `place_once` at sampling 0.25 (−34 kg), 0.5 (−450 kg) and 1.0 (−316 kg, CI −581 to −51), and `fixed_savings` and `periodic` at 0.25. It loses to `periodic` at 0.05. **These load cells have 2 replicates, so their CI is a replicate interval only (no crossed CI is possible): weak evidence.**
- Misses against `place_once` on test: 4.13 % vs 3.95 %, +0.2 pp (CI +0.1 to +0.3), inside the 1 pp allowance. 93 % of `decision_flip`'s misses are jobs that outran their q90 estimate (`docs/test_results/README.md`).

So "never worse than never re-planning" holds for carbon in every measured cell. It is an empirical statement over the regimes tried, not a theorem. On misses it is slightly but measurably worse.

### 5.8 Oracle headroom

`pig` (perfect runtimes, truth, actual-runtime wait profiles; same greedy arrival-order structure) is below `place_once` by 259 kg of 14,155 on validation (1.8 %) and 251 kg of 16,110 on test (1.6 %), relative units (`docs/validation/paired.csv`, `docs/test_results/paired.csv`). So even perfect information buys only about 1–2 % within this greedy structure. Under the measured power model `pig` is not the lowest at all (validation +3.7 kg, test −10 kg vs `place_once`), because it plans with the uniform scheduler scale (`docs/power_bracket/README.md`). The small headroom explains why carbon differences between re-planners are within noise: there is little left to win.

### 5.9 Deployment checks

| Stage | Check | Result | Source |
|---|---|---|---|
| DT1 local split | R-DEP-1 toy, R-DEP-2 dev week, crash test | Byte-identical `jobs.csv`, `decisions.csv`, `events.log` to in-process (6,976 / 55,268 / 28,523 lines; 58,454 calls); crash → `DeploymentError`, exit 1 | F16, F19 |
| DT2 Docker Compose (Linux) | R-DEP-1 all 7 policies, R-DEP-2, R-DEP-3 | Pass; also from a fresh clone; dev-week `jobs.csv` hash `3f222d58…` same as in-process | F20 |
| DT3-K k3d (one laptop, 5 pods) | R-DEP-1 all 7 policies, restart (409 `NOT_READY`), R-DEP-3 | Pass; live dashboard served against the pods | F33 |

These show the transports preserve the simulation (CLAUDE.md rule 6). They are not a production deployment.

---

## 6. Threats to validity and limitations

1. **Synthetic deadlines.** $D_j = \text{arrival} + 4\text{ h} + 2\,r_{q90}$ is a design default; the trace has no deadlines. The slack sweep shows the verdict does not change across 1–24 h and $k \in \{1.5, 2, 4\}$ (F32), but real SLAs could differ.
2. **British error shapes.** Forecast errors are real NESO paths scaled to Indian levels. Their structure is that of an operational forecast; their causes are British weather, not the monsoon (PRD §6.2.4). The 5-site config reuses the East Midlands path for ER (PRD §6.2.4, D67).
3. **Constructed truth.** Regional daily fuel mix is measured; the within-day shape is national (PRD §6.2.2). Inter-regional flows are ignored.
4. **Sampling 0.1.** Validation and test use 10 % of jobs (D50). The load study suggests gains grow with load, but rests on 2 replicates per cell.
5. **Few factor levels.** 3–4 trace slices and 4 carbon starts make the crossed CI coarse. Scaling cells have 2 replicates and no crossed CI.
6. **Power bracket.** True kgCO2 lies between measured and nameplate, a factor of about 3 apart (F23). CPU power per core is assumed (B3). Measured mode omits idle GPU draw.
7. **Heavy-tailed runtimes.** The top 1 % of jobs use 56.5 % of energy (F15), so all-jobs totals are noisy. The estimable-job metric is reported beside them (PRD §14.1).
8. **Interval calibration.** Carbon coverage is slightly under nominal on test (86.7–88.8 %); runtime coverage 86.8 % on validation. θ is switched off on 23.4 % of test comparisons.
9. **Validation-to-test shift.** The validation advantage over `place_once` did not repeat on test (F21). Any parameter chosen on validation carries this risk.
10. **Simulation, not deployment.** The datacentres are simulated; DT1–DT3-K test transports, not real GPU clusters or real carbon APIs.
11. **Greedy structure.** All policies, including `pig`, place in arrival order. `pig` is a reference, not an optimum.

---

## 7. Anticipated examiner questions

1. **Is decision-flip lower in carbon than never re-planning?** On validation yes (−146 kg, crossed CI −282 to −30). On test no clear difference (−55 kg, crossed CI −191 to +35). We claim the same carbon as the other re-planners at lower cost, not lower carbon (D51).
2. **So what is the contribution?** A provably sound filter: it skips re-scorings that cannot change its decision, cutting full re-scores by 54–62 % and total work by about half, at the same carbon (§3.4, §5.3, §5.4).
3. **Is the worst-case complexity better?** No. At pass rate 1 it equals full re-scoring, $O(N \cdot C \cdot S)$ per update. The gain is in expected cost (Theorem 4).
4. **Why compare operation counts rather than seconds?** CPU time depends on the machine and on thermal throttling; counts are deterministic and reproducible anywhere (D71, D73).
5. **What exactly does P1 guarantee?** With equal gate parameters, θ = 0 and updates at least `cooldown_s` apart, decision-flip and fixed-savings make identical decisions. Verified byte for byte on 12 validation replicates.
6. **What if the cooldown were longer?** The proof's throttle step fails and the policies can diverge, as observed at 7,200 s (F26).
7. **Why is the lower bound valid if queues are ignored?** Queues only delay a start within the deadline window; the bound already takes the cleanest point of that window (Lemma 1).
8. **Why a noise margin?** To reject moves whose gain is smaller than typical forecast error. θ = 0.1 cut moves from 3,857 (θ = 0) to 2,289 on validation without raising carbon.
9. **Why paired width?** Runtime uncertainty shifts both options alike; counting it twice made the width uninformative on 98.7 % of comparisons (F2).
10. **Why the crossed bootstrap?** Replicates share trace slices and carbon weeks; iid resampling understates variance for unseen weeks by 1.4–2× (F28).
11. **What does Holm control?** The family-wise error rate over the six comparisons with `place_once` per metric, for the sharp null on these replicates only.
12. **Could the scheduler see the future?** No: only `SchedulerView`; vintage chosen by $v \le t$; leakage tests perturb hidden data (Proposition 6). Only `pig` sees the truth.
13. **Why are kgCO2 numbers given as a range?** The trace gives requests and measured use but not real power draw; nameplate over-counts, measured use under-counts (D58).
14. **Why so little gain from re-planning at all?** Perfect information buys only 1–2 % (§5.8); most of the carbon benefit comes from carbon-aware first placement (`fcfs` +372 kg on test).
15. **Why not just use `pred_error`, which is cheaper?** It is slightly cheaper in CPU but makes 75 % more moves, and its trigger has no soundness guarantee relative to a gate.

---

## 8. Gaps found

Differences between the PRD, the code and the proofs, found while writing this document. None changes a published result; each should be fixed in the PRD (with a changelog entry) or noted in the paper.

- **G1 (fixed in PRD 0.9.13, 8 Dec).** **P1's condition is stated too loosely in the PRD.** PRD §10.9 says P1 holds "when `cooldown_s` equals the update interval". The proof needs consecutive `CARBON_UPDATE`s to be **at least** `cooldown_s` apart (A3). Updates are raw capture times, not a fixed timer. On `data/processed/capture_coverage.csv` all gaps are multiples of 1,800 s (checked here), so the published P1 checks are valid. A dataset with captures under 30 min apart would break P1 with the default cooldown.
- **G2 (fixed by clamp, D78, PRD 0.9.14, 8 Dec; 13 negatives in 1,280 files, no decision changed).** **Corollary 3 needs $w_{ab} \ge 0$, which the code does not enforce.** In `planner.paired_width`, $U'$ is integrated from $s + w_{hi}$ and $L'$ from $s + w_{lo}$. If the forecast falls between those two starts, $U' - L'$ can be negative. `interval_problem` checks $L, U$ (runtime q05/q95), not $L', U'$, and does not reject a negative width. A negative width with θ > 0 lowers the gate below $g_{\min}$, so the screen could skip a move the unscreened policy would make. F29 found identical kgCO2 and misses, but compared aggregates, not decision files. Fix: clamp $w_{ab}$ at 0 or flag it `INTERVAL_MALFORMED`, and compare `decisions.csv` hashes for ablation A2.
- **G3 (fixed in PRD 0.9.13, 8 Dec).** **PRD §10.4 states $x_{\max} = D_j - r_{q90}$ only.** The code uses $D_j - r_{q50}$ under `feasibility = point` (ablation A5). This is correct (Lemma 1, step 2) but undocumented.
- **G4 (fixed in PRD 0.9.13, 8 Dec).** **The bound's window is not capped by $H_{\text{defer}}$.** $X_j$ ends at $x_{\max}$, not at the last release slot $\text{slot}_0 + H_{\text{defer}}$. This is sound (looser), but it means $c_{LB}$ is O(slots to the deadline), not O(49). EXPLAINER §17.4's $O(N \cdot R \cdot S)$ should read $O(N \cdot R \cdot S_X)$. Capping at $\text{latest} + w_{mid}^{\max}$ is not possible without wait profiles, so the current form is the right one; only the complexity statement needs care.
- **G5 (fixed in PRD 0.9.13, 8 Dec).** **`LB_ROUNDING_GUARD` ($1 - 10^{-12}$) is in the code but not the PRD.** It only loosens the bound, so it is safe, and P1 relies on it to stop rounding turning a tie into a false screen failure.
- **G6. The headline comparison is not a P1 pair.** Frozen `fixed_savings` uses $g_{rel} = 0.01$, `decision_flip` 0.05 (D47). "Same carbon at about half the work" is an empirical result between differently gated policies, not a consequence of P1. P1 is evidence only for the equal-parameter ablation.
- **G7. The power-bracket files have no crossed CI.** `docs/power_bracket/*_paired.csv` carry only replicate intervals. Headline claims in measured or nameplate units therefore lack the D70 interval. Under the measured model the validation difference crosses 0 even on the narrower replicate CI.
- **G8. Determinism across machines is not shown.** R-SIM-1 and R-DEP-1 were checked on one host at a time (DT2 containers and DT3-K pods on one laptop; DT1 on Windows and on Linux separately). Byte-identity between different machines or numpy builds is assumed, not tested.
- **G9. Notation in F21.** The bracketed differences in F21 are `decision_flip` minus each other policy, whereas `paired.csv` is each policy minus `place_once` (e.g. `fixed_savings`: F21 "−24", `paired.csv` −31.3). Both are correct; a reader cross-checking them should know the base differs.
