#!/usr/bin/env bash
# Phase 3 long runs split into short parts (PRD 18.2, D66). Validation only; never --split test.
#   bash scripts/run_part.sh          run the next part not yet done
#   bash scripts/run_part.sh list     show every part and whether it is done
#   bash scripts/run_part.sh 7        run part 7 (again)
#   bash scripts/run_part.sh night 1 8   unattended: parts 1-8, 3 tries each, never stops early
# A part stopped half way (Ctrl+C, crash, power) resumes when run again: each finished run is
# reused by run_id (experiment.py), only the runs in progress are redone. Done parts are listed
# in results/parts_done.txt. Env: JOBS=5 workers for parts 1-8 (lower it if the laptop gets hot);
# LIMIT=6h for each sampling-1.0 part. Parts 9-15 are compared by operation counts (D71), not CPU seconds, so they run in parallel too.
set -u
SELF=$(realpath "$0")
cd "$(dirname "$0")/.." || exit 1
JOBS=${JOBS:-5}
LIMIT=${LIMIT:-6h}
DONE=results/parts_done.txt
LOG=results/parts_logs
mkdir -p "$LOG" results/parts_grids
touch "$DONE"

# Keep the laptop from sleeping while a part runs (Linux; the lid must stay open).
if [ -z "${FLIPWISE_INHIBIT:-}" ] && command -v systemd-inhibit > /dev/null; then
  export FLIPWISE_INHIBIT=1
  exec systemd-inhibit --what=sleep:idle --who=flipwise --why="Phase 3 run part" bash "$SELF" "$@"
fi
exec 9> results/parts.lock
flock -n 9 || { echo "another part is running; wait for it"; exit 1; }

NAMES=(
  ""
  "ablation_screen (2 policies)"
  "ablation_width (2 policies)"
  "sens_slack_base (3 policies)"
  "sens_k_slack (3 policies)"
  "sens_rho, first 4 policies"
  "sens_rho, all 7 policies (reuses part 5)"
  "sens_interval_scale (3 policies)"
  "runtime_model table vs X10 (needs: uv sync --extra ml)"
  "region scaling, 3 sites [timing]"
  "region scaling, 5 sites [timing]"
  "load scaling, sampling 0.05 and 0.1 [timing]"
  "load scaling, sampling 0.25 [timing]"
  "load scaling, sampling 0.5, then the 0.05-0.5 table [timing]"
  "load scaling, sampling 1.0, place_once, limit \$LIMIT [timing]"
  "load scaling, sampling 1.0, decision_flip, limit \$LIMIT [timing]"
)
LAST=$((${#NAMES[@]} - 1))
is_done() { grep -qx "DONE $1" "$DONE"; }

sweep() {  # sweep <sweep file> <policies> <jobs> [--replicates N]
  local f=$1 p=$2 j=$3
  shift 3
  uv run flipwise sweep --config configs/base.yaml --sweep "$f" --split validation \
    --policies "$p" --jobs "$j" "$@"
}
grid() {  # grid <name> <values>: a sub-grid of scaling_sampling.yaml, same run_ids
  printf 'grid:\n  splits.validation.sampling: [%s]\n' "$2" > "results/parts_grids/$1.yaml"
  echo "results/parts_grids/$1.yaml"
}
S=configs/sweeps
SCALE4=place_once,fixed_savings,periodic,decision_flip
F3=place_once,fixed_savings,decision_flip

part() {
  case $1 in
    1) sweep $S/ablation_screen.yaml place_once,decision_flip "$JOBS" ;;
    2) sweep $S/ablation_width.yaml place_once,decision_flip "$JOBS" ;;
    3) sweep $S/sens_slack_base.yaml $F3 "$JOBS" ;;
    4) sweep $S/sens_k_slack.yaml $F3 "$JOBS" ;;
    5) sweep $S/sens_rho.yaml fcfs,$F3 "$JOBS" ;;
    6) sweep $S/sens_rho.yaml all "$JOBS" ;;
    7) sweep $S/sens_interval_scale.yaml $F3 "$JOBS" ;;
    8) uv sync --extra ml && sweep $S/runtime_model.yaml $F3 "$JOBS" ;;
    9 | 10)
      local cfg=base
      [ "$1" = 10 ] && cfg=regions5
      if [ "$cfg" = regions5 ] && [ ! -f data/processed/carbon_forecast_5dc.csv ]; then
        uv run flipwise build-forecasts --config configs/regions5.yaml || return 1
      fi
      uv run flipwise compare --config "configs/$cfg.yaml" --split validation \
        --policies $SCALE4 --replicates 2 --jobs "$JOBS"
      ;;
    11) sweep "$(grid s_low "0.05, 0.1")" $SCALE4 "$JOBS" --replicates 2 ;;
    12) sweep "$(grid s_025 0.25)" $SCALE4 "$JOBS" --replicates 2 ;;
    13) sweep $S/scaling_sampling.yaml $SCALE4 "$JOBS" --replicates 2 ;;
    14 | 15)
      local p=place_once
      [ "$1" = 15 ] && p=decision_flip
      timeout "$LIMIT" uv run flipwise sweep --config configs/base.yaml \
        --sweep $S/scaling_sampling_full.yaml --split validation --policies $p \
        --replicates 2 --jobs 2
      local rc=$?
      # A timeout at full load is a result (the policy does not finish in LIMIT), not a failure.
      [ "$rc" = 124 ] && echo "TIMEOUT after $LIMIT: record this as the result" && return 0
      return "$rc"
      ;;
    *) echo "no part $1 (1-$LAST)"; return 2 ;;
  esac
}

if [ "${1:-}" = list ]; then
  for i in $(seq 1 "$LAST"); do
    s="todo"
    is_done "$i" && s="done"
    printf '%2d  %-4s  %s\n' "$i" "$s" "${NAMES[$i]}"
  done
  exit 0
fi
run_one() {  # run_one <part>: returns the part's exit code
  local n=$1 start rc mins
  echo "$(date '+%F %T') part $n: ${NAMES[$n]}   (log: $LOG/part$n.log)"
  start=$(date +%s)
  part "$n" >> "$LOG/part$n.log" 2>&1
  rc=$?
  mins=$((($(date +%s) - start) / 60))
  if [ "$rc" = 0 ]; then
    grep -qx "DONE $n" "$DONE" || echo "DONE $n" >> "$DONE"
    echo "part $n done in ${mins} min. $(grep -E '^wrote|TIMEOUT' "$LOG/part$n.log" | tail -1)"
  else
    echo "part $n FAILED (exit $rc) after ${mins} min; last lines of $LOG/part$n.log:"
    tail -5 "$LOG/part$n.log"
  fi
  return "$rc"
}

# Unattended mode: parts FROM..TO, each tried up to 3 times (a retry resumes, reusing finished
# runs); a part that still fails is skipped so the rest still run. Summary: results/parts_night.log
if [ "${1:-}" = night ]; then
  from=${2:-1}
  to=${3:-8}
  for n in $(seq "$from" "$to"); do
    is_done "$n" && { echo "part $n already done"; continue; }
    for try in 1 2 3; do
      run_one "$n" && break
      echo "part $n try $try failed"
      sleep 60
    done
  done 2>&1 | tee -a results/parts_night.log
  echo "night $from-$to finished $(date '+%F %T')" | tee -a results/parts_night.log
  exit 0
fi

n=${1:-}
if [ -z "$n" ]; then
  for i in $(seq 1 "$LAST"); do is_done "$i" || { n=$i; break; }; done
  [ -z "$n" ] && { echo "all $LAST parts done"; exit 0; }
fi
case $n in ""|*[!0-9]*) echo "no part $n (1-$LAST)"; exit 2 ;; esac
[ "$n" -ge 1 ] && [ "$n" -le "$LAST" ] || { echo "no part $n (1-$LAST)"; exit 2; }
run_one "$n"
