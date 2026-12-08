"""`flipwise wizard`: an interactive guide to `flipwise evaluate` (PRD §13.7, D79).

The operator brings two things: a log of past jobs and a description of their datacentres. The
third input, grid carbon intensity (what the weather and the fuel mix make of each half hour),
comes from their own file, from the bundled Indian grid data, or from the public GB Carbon
Intensity API (`carbon_sources`). Job logs in other layouts are mapped column by column
(`jobs_import`). The wizard then runs `evaluate` and explains the ranking and the analysis.

It adds no scheduling logic: the run and the recommendation are exactly those of `evaluate` on the
files it writes (R-WIZ-1), so results stay deterministic.
"""

from __future__ import annotations

import shlex
import shutil
from collections.abc import Callable
from pathlib import Path

import pandas as pd
import yaml

from flipwise.byod import CARBON_REQUIRED, FORECAST_REQUIRED, JOB_REQUIRED, load_sites
from flipwise.carbon_sources import GB_REGIONS, INDIA_GRIDS, gb_carbon, india_carbon, write_carbon
from flipwise.errors import CarbonDataError, ConfigError
from flipwise.evaluate import evaluate, parse_policies
from flipwise.experiment import ALL_POLICIES
from flipwise.jobs_import import MEM_UNITS, guess, normalize
from flipwise.models import SLOT_S

EXAMPLE = Path(__file__).resolve().parents[2] / "examples" / "byod"
EXAMPLE_FILES = ("sites.yaml", "jobs.csv", "carbon.csv")
DAY_S = 86400

POLICY_HELP = {
    "fcfs": "first come, first served at the first site with room; ignores carbon",
    "place_once": "picks the cleanest site and start time on arrival, never re-plans",
    "periodic": "re-plans every waiting job every 30 minutes",
    "pred_error": "re-plans a job when its forecast drifts past a threshold",
    "fixed_savings": "re-plans every waiting job at each forecast; moves if it saves enough",
    "decision_flip": "cheap screen first, re-plans only when the decision could flip beyond noise",
    "pig": "reference only: knows the future, so no real scheduler can use it",
}

FORMATS = {
    "sites": (
        "Sites YAML. Required: a list `datacentres` of {name, region, gpus, cpus, mem_gb}; "
        "optional pue (1-5), power {p_gpu_kw, p_cpu_kw}, deadlines {slack_base_s, k_slack}, "
        "miss_allowance. `region` must be a carbon region. "
        f"Example: {EXAMPLE / 'sites.yaml'}"
    ),
    "jobs": (
        "Your job log as CSV: one row per finished job with its submit time and its runtime (or "
        "end time), and optionally GPUs, CPUs, memory, user and an id. Any column names: you "
        f"will be asked which is which. Native format: {', '.join(JOB_REQUIRED)} (Unix seconds). "
        f"Example: {EXAMPLE / 'jobs.csv'}"
    ),
    "carbon": (
        f"Carbon CSV with columns {', '.join(CARBON_REQUIRED)}: the grid's intensity in gCO2/kWh, "
        f"one row per region per {SLOT_S // 60}-minute slot (slot_s a multiple of {SLOT_S}), at "
        "least one day, same period for every region, covering your jobs. Electricity Maps and "
        f"WattTime exports work once renamed to these columns. Example: {EXAMPLE / 'carbon.csv'}"
    ),
    "forecast": (
        f"Optional forecast CSV with columns {', '.join(FORECAST_REQUIRED)}: what your forecaster "
        "said at each capture time. Leave blank to derive forecasts from the carbon CSV with "
        "seeded noise."
    ),
}


class Cancelled(Exception):
    """The user typed `q`, pressed Ctrl-D, or pressed Ctrl-C."""


class Prompter:
    """Question and answer over injectable input and print functions (for tests)."""

    def __init__(self, input_fn: Callable[[str], str], print_fn: Callable[..., None]):
        self.input_fn, self.say = input_fn, print_fn

    def ask(self, question: str, default: str | None = None, help_key: str | None = None) -> str:
        hint = f" [{default}]" if default not in (None, "") else ""
        extra = ", ? for help" if help_key else ""
        while True:
            try:
                raw = self.input_fn(f"{question}{hint} (q to quit{extra}): ").strip()
            except (EOFError, KeyboardInterrupt):
                raise Cancelled from None
            if raw.lower() in ("q", "quit", "exit"):
                raise Cancelled
            if raw == "?" and help_key:
                self.say(f"  {FORMATS[help_key]}")
                continue
            if raw == "" and default is not None:
                return default
            if raw:
                return raw
            self.say("  Please type an answer.")

    def number(self, question: str, default: float, lo: float, hi: float, integer: bool) -> float:
        while True:
            raw = self.ask(question, str(default))
            try:
                v = int(raw) if integer else float(raw)
            except ValueError:
                self.say(f"  Expected {'a whole number' if integer else 'a number'}.")
                continue
            if lo <= v <= hi:
                return v
            self.say(f"  Expected a value from {lo} to {hi}.")

    def choose(self, question: str, options: list[tuple[str, str]], default: int = 1) -> str:
        self.say(question)
        for i, (_, text) in enumerate(options, 1):
            self.say(f"  {i}. {text}")
        while True:
            raw = self.ask("Choose a number", str(default))
            if raw.isdigit() and 1 <= int(raw) <= len(options):
                return options[int(raw) - 1][0]
            self.say(f"  Type a number from 1 to {len(options)}.")

    def yes(self, question: str, default: bool = True) -> bool:
        while True:
            raw = self.ask(question + " (y/n)", "y" if default else "n").lower()
            if raw in ("y", "yes", "n", "no"):
                return raw.startswith("y")
            self.say("  Type y or n.")

    def existing_file(self, question: str, help_key: str, optional: bool = False) -> Path | None:
        while True:
            raw = self.ask(question, "" if optional else None, help_key)
            if optional and raw == "":
                return None
            path = Path(raw).expanduser()
            if path.is_file():
                return path
            self.say(f"  No file at {path}. Check the path, or type ? to see the format.")


# ---------------------------------------------------------------- step 1: historical jobs


def ask_jobs(p: Prompter, out: Path) -> tuple[Path, dict]:
    """The jobs CSV `evaluate` reads, mapping the operator's columns when they differ."""
    p.say("\nStep 1 of 4: your job history.")
    while True:
        path = p.existing_file("Path to your job log (CSV)", "jobs")
        try:
            df = pd.read_csv(path, dtype=str)
        except (pd.errors.ParserError, pd.errors.EmptyDataError, UnicodeDecodeError) as e:
            p.say(f"  Could not read it as CSV: {e}")
            continue
        if df.empty:
            p.say("  The file has no rows.")
            continue
        native = all(c in df.columns for c in JOB_REQUIRED)
        if native and p.yes("This is already in Flipwise's format. Use it as is?"):
            mapping = {"job_id": "job_id", "arrival": "arrival_s", "runtime": "runtime_s",
                       "gpu": "gpu", "cpu": "cpu", "mem": "mem_gb",
                       "user": "user" if "user" in df.columns else None}  # fmt: skip
            tz, unit = "UTC", "GB"
        else:
            mapping, tz, unit = map_columns(p, df)
        try:
            jobs, report = normalize(df, mapping, tz, unit)
        except ConfigError as e:
            p.say(f"  {e}. Let's map the columns again.")
            continue
        target = out / "jobs.csv"
        out.mkdir(parents=True, exist_ok=True)
        jobs.to_csv(target, index=False, lineterminator="\n")
        days = (report["last_arrival_s"] - report["first_arrival_s"]) / DAY_S
        p.say(f"  Read {report['kept']} of {report['rows']} jobs over {days:.1f} days "
              f"({report['gpu_hours']:.0f} GPU-hours); dropped {report['dropped_unreadable']} "
              f"unreadable and {report['dropped_duplicate_id']} duplicate rows.")  # fmt: skip
        p.say(f"  Wrote {target}")
        return target, report


def map_columns(p: Prompter, df: pd.DataFrame) -> tuple[dict[str, str | None], str, str]:
    cols = list(df.columns)
    p.say(f"  Columns found: {', '.join(cols)}")
    p.say(f"  First row: {', '.join(f'{c}={df[c].iloc[0]}' for c in cols[:12])}")
    p.say("  For each item, type the column name (or 'none' if your log does not have it).")

    def pick(key: str, question: str, required: bool) -> str | None:
        while True:
            raw = p.ask(f"  {question}", guess(cols, key) or ("" if required else "none"))
            if raw.lower() == "none" and not required:
                return None
            if raw in cols:
                return raw
            p.say(f"  No column {raw!r}. Columns: {', '.join(cols)}")

    m: dict[str, str | None] = {
        "job_id": pick("job_id", "Job id column", False),
        "user": pick("user", "User column", False),
        "arrival": pick("arrival", "Submit time column", True),
    }
    m["runtime"] = pick("runtime", "Runtime column (none if you have an end time)", False)
    if m["runtime"] is None:
        m["end"] = pick("end", "End time column", True)
        m["start"] = pick("start", "Start time column (none: runtime from submit)", False)
    m["gpu"] = pick("gpu", "GPUs per job column (none: 0)", False)
    m["cpu"] = pick("cpu", "CPU cores per job column (none: 1)", False)
    m["mem"] = pick("mem", "Memory per job column (none: 0)", False)
    tz = "UTC"
    sample = str(df[m["arrival"]].iloc[0])
    if not sample.replace(".", "", 1).isdigit():
        tz = p.ask("  Time zone of times without one (e.g. UTC, Asia/Kolkata, Europe/London)",
                   "UTC")  # fmt: skip
    unit = "GB"
    if m["mem"]:
        while (unit := p.ask("  Memory unit (GB, MB, TB)", "GB")) not in MEM_UNITS:
            p.say(f"  One of {', '.join(MEM_UNITS)}.")
    return m, tz, unit


# ---------------------------------------------------------------- step 2: carbon source


def ask_carbon_source(p: Prompter) -> tuple[str, Path | None, list[tuple[str, str]]]:
    """(source, own carbon file or None, region choices as (name, description))."""
    p.say("\nStep 2 of 4: grid carbon intensity (how clean the power is each half hour).")
    p.say("  Weather and the fuel mix set it; schedulers save carbon by following it.")
    src = p.choose("Where should it come from?", [
        ("file", "My own carbon CSV (e.g. exported from Electricity Maps or WattTime)"),
        ("india", "Built-in Indian grids (real 2023-24 data from this project; no download)"),
        ("gb", "Great Britain: fetch from the free National Grid ESO Carbon Intensity API"),
    ])  # fmt: skip
    if src == "file":
        path = p.existing_file("Path to your carbon CSV", "carbon")
        return src, path, [(r, "") for r in regions_in(path)]
    if src == "india":
        return src, None, list(INDIA_GRIDS.items())
    return src, None, [(r, "") for r in GB_REGIONS]


def regions_in(carbon: Path) -> list[str]:
    """The region names in a carbon CSV, sorted; [] if the file cannot be read."""
    try:
        df = pd.read_csv(carbon, usecols=["region"], dtype={"region": str})
    except (ValueError, OSError, pd.errors.ParserError, pd.errors.EmptyDataError):
        return []
    return sorted(df["region"].dropna().unique().tolist())


def make_carbon(p: Prompter, src: str, regions: list[str], jobs: dict, out: Path) -> Path:
    """Write `out/carbon.csv` from the bundled or fetched source, covering every job."""
    a = jobs["first_arrival_s"] // DAY_S * DAY_S
    b = jobs["last_arrival_s"] + DAY_S + jobs["max_runtime_s"] + DAY_S  # deferral + longest job
    if src == "india":
        df, report = india_carbon(regions, a, b)
        if report["shift_days"]:
            p.say(f"  Your jobs are matched to the 2023-24 data {report['data_period_utc'][0]} to "
                  f"{report['data_period_utc'][1]}, a whole number of weeks away, so weekdays, "
                  "times of day and seasons line up.")  # fmt: skip
    else:
        if not p.yes(f"Fetch {len(regions)} region(s) from api.carbonintensity.org.uk now?"):
            raise Cancelled
        p.say("  Fetching (one request per 14 days per region)...")
        df, _ = gb_carbon(regions, a, b)
    path = write_carbon(df, out / "carbon.csv")
    p.say(f"  Wrote {path} ({len(df)} rows).")
    return path


# ---------------------------------------------------------------- step 3: datacentres


def ask_sites(p: Prompter, out: Path, choices: list[tuple[str, str]], jobs: dict) -> Path:
    p.say("\nStep 3 of 4: your datacentres.")
    names = [r for r, _ in choices]
    if p.choose("Do you have a sites file?", [
        ("build", "No: ask me about each datacentre"), ("file", "Yes: I have a sites YAML"),
    ]) == "file":  # fmt: skip
        while True:
            path = p.existing_file("Path to your sites YAML", "sites")
            try:
                used = sorted({s.region for s in load_sites(path).sites})
            except ConfigError as e:
                p.say(f"  {e}")
                continue
            missing = [r for r in used if names and r not in names]
            if not missing:
                return path
            p.say(f"  Regions {missing} are not in the carbon source; use {', '.join(names)}.")
    while True:
        try:
            return build_sites(p, out, choices, jobs)
        except ConfigError as e:
            p.say(f"  That sites file is not valid: {e}. Let's try again.")


def build_sites(p: Prompter, out: Path, choices: list[tuple[str, str]], jobs: dict) -> Path:
    """Ask for each site and write `out/sites.yaml`."""
    names = [r for r, _ in choices]
    if names:
        p.say("  Grid regions available:")
        for i, (r, desc) in enumerate(choices, 1):
            p.say(f"    {i}. {r}" + (f": {desc}" if desc else ""))
    name = p.ask("Name for this set of sites", "my-operator")
    n = int(p.number("How many datacentres", 3, 1, 64, integer=True))
    sites = []
    for i in range(1, n + 1):
        p.say(f"Datacentre {i} of {n}:")
        default = names[(i - 1) % len(names)] if names else None
        while True:
            raw = p.ask("  Grid region (name or number)", default)
            region = names[int(raw) - 1] if raw.isdigit() and 1 <= int(raw) <= len(names) else raw
            if not names or region in names:
                break
            p.say(f"  Choose one of {', '.join(names)}.")
        sites.append({
            "name": p.ask("  Site name", f"dc{i}"),
            "region": region,
            "gpus": int(p.number("  GPUs", 8, 0, 1_000_000, integer=True)),
            "cpus": int(p.number("  CPU cores", 128, 0, 10_000_000, integer=True)),
            "mem_gb": p.number("  Memory (GB)", 1024, 0, 1e9, integer=False),
            "pue": p.number("  PUE (facility power / IT power)", 1.2, 1, 5, integer=False),
        })  # fmt: skip
    if jobs.get("max_gpu") is not None:
        biggest = max(s["gpus"] for s in sites)
        if jobs["max_gpu"] > biggest:
            p.say(f"  Note: some jobs ask for {jobs['max_gpu']:g} GPUs, more than any site has "
                  f"({biggest}); they cannot run anywhere.")  # fmt: skip
    doc = {
        "name": name,
        "datacentres": sites,
        "power": {
            "p_gpu_kw": p.number("Power per busy GPU (kW)", 0.30, 0, 10, integer=False),
            "p_cpu_kw": p.number("Power per busy CPU core (kW)", 0.01, 0, 1, integer=False),
        },
        "miss_allowance": p.number(
            "Extra deadline misses you accept vs place_once (0.01 = 1 point)", 0.01, 0, 1, False
        ),
    }
    out.mkdir(parents=True, exist_ok=True)
    path = out / "sites.yaml"
    path.write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")
    load_sites(path)  # raises ConfigError naming the field if an answer was invalid
    p.say(f"  Wrote {path}")
    return path


# ---------------------------------------------------------------- step 4: run and explain


def choose_policies(p: Prompter) -> list[str]:
    p.say("\nStep 4 of 4: the scheduling policies to compare.")
    for i, name in enumerate(ALL_POLICIES, 1):
        p.say(f"  {i}. {name}: {POLICY_HELP[name]}")
    while True:
        raw = p.ask("Numbers or names, comma-separated, or all", "all")
        if raw == "all":
            return list(ALL_POLICIES)
        names = []
        for part in (x.strip() for x in raw.split(",") if x.strip()):
            ok = part.isdigit() and 1 <= int(part) <= len(ALL_POLICIES)
            names.append(ALL_POLICIES[int(part) - 1] if ok else part)
        try:
            chosen = parse_policies(",".join(names))
        except ConfigError as e:
            p.say(f"  {e}")
            continue
        if [x for x in chosen if x != "pig"]:
            return chosen
        p.say("  Pick at least one policy besides pig.")


def _pct(x) -> str:
    return "--" if x is None or pd.isna(x) else f"{-100 * x:+.1f}%"


def explain(p: Prompter, result: dict, allowance: float) -> None:
    """The ranked table and a plain-language reading of the recommendation."""
    t = result["table"]
    p.say("\nResults (lower kgCO2 is better; 'vs fcfs' is the change in carbon):")
    p.say(f"  {'rank':<9} {'policy':<14} {'kgCO2':>10} {'vs fcfs':>8} {'misses':>7} "
          f"{'re-scores':>10} {'moves':>7}")  # fmt: skip
    for r in t.itertuples(index=False):
        mark = "  <- recommended" if r.recommended == 1 else ""
        note = "  (missed too many deadlines)" if r.eligible == 0 else ""
        p.say(f"  {r.rank:<9} {r.policy:<14} {r.kg_co2:>10.1f} {_pct(r.saving_vs_fcfs):>8} "
              f"{100 * r.miss_rate:>6.1f}% {int(r.stage2_calls):>10} {int(r.moves):>7}"
              f"{mark}{note}")  # fmt: skip
    best = result["recommended"]
    if best is None:
        p.say("\nNo policy kept deadline misses within your allowance; see report.md.")
        return
    row = t[t.policy == best].iloc[0]
    p.say(f"\nRecommended: {best}. {POLICY_HELP[best][0].upper()}{POLICY_HELP[best][1:]}.")
    p.say(f"  Why: lowest carbon among policies whose deadline misses stay within "
          f"{100 * allowance:.1f} points of place_once.")  # fmt: skip
    if not pd.isna(row.saving_vs_fcfs):
        p.say(f"  Carbon vs first-come-first-served: {_pct(row.saving_vs_fcfs)}.")
    if best != "decision_flip" and "decision_flip" in set(t.policy):
        df = t[t.policy == "decision_flip"].iloc[0]
        gap = df.kg_co2 - row.kg_co2
        p.say(f"  decision_flip: {gap:+.1f} kg vs {best}, {int(df.stage2_calls)} full re-scores.")
        p.say("  If that gap is small, decision_flip may still be the cheaper policy to run.")
    p.say("\nAnalysis:")
    for line in result.get("analysis", []):
        p.say(f"  - {line}")
    p.say("  One run is one sample: check the ranking on more than one week before acting on it.")


def command_line(sites: Path, jobs: Path, carbon: Path, forecast: Path | None,
                 policies: list[str], out: Path) -> str:  # fmt: skip
    parts = ["uv", "run", "flipwise", "evaluate", "--sites", str(sites), "--jobs", str(jobs),
             "--carbon", str(carbon)]  # fmt: skip
    if forecast is not None:
        parts += ["--forecast", str(forecast)]
    pol = "all" if policies == list(ALL_POLICIES) else ",".join(policies)
    parts += ["--policies", pol, "--out", str(out)]
    return " ".join(shlex.quote(x) for x in parts)


def write_templates(p: Prompter) -> int:
    folder = Path(p.ask("Folder for the template files", "flipwise_inputs")).expanduser()
    folder.mkdir(parents=True, exist_ok=True)
    for name in EXAMPLE_FILES:
        target = folder / name
        if target.exists() and not p.yes(f"{target} exists. Overwrite it?", default=False):
            continue
        shutil.copyfile(EXAMPLE / name, target)
        p.say(f"  Wrote {target}")
    for key in ("sites", "jobs", "carbon", "forecast"):
        p.say(f"- {FORMATS[key]}")
    p.say("Replace the example rows with your own, then run `flipwise wizard` again.")
    return 0


def run(input_fn: Callable[[str], str] = input, print_fn: Callable[..., None] = print) -> int:
    """The interactive session. Returns a process exit code."""
    p = Prompter(input_fn, print_fn)
    p.say("Flipwise: find which scheduling policy fits your datacentres.")
    p.say("You bring your job history and your datacentres; grid carbon can come from your own")
    p.say("file or from Flipwise. Type ? at a file question to see the format, q to quit.\n")
    try:
        mode = p.choose("How do you want to start?", [
            ("mine", "Use my own data"),
            ("example", "Try the built-in example first (3 sites, 1 week, about 1 minute)"),
            ("templates", "Write template files I can fill in, then stop"),
        ])  # fmt: skip
        if mode == "templates":
            return write_templates(p)
        forecast = None
        if mode == "example":
            sites, jobs, carbon = (EXAMPLE / n for n in EXAMPLE_FILES)
            out = Path(p.ask("Folder for the results", "results/evaluate_example")).expanduser()
            policies = list(ALL_POLICIES)
        else:
            out = Path(p.ask("Folder for your inputs and results", "results/evaluate_mine"))
            out = out.expanduser()
            jobs, job_report = ask_jobs(p, out)
            src, carbon_file, choices = ask_carbon_source(p)
            job_report["max_gpu"] = float(pd.read_csv(jobs, usecols=["gpu"])["gpu"].max())
            sites = ask_sites(p, out, choices, job_report)
            if src == "file":
                carbon = carbon_file
                forecast = p.existing_file(
                    "Path to a forecast CSV (blank: derive one)", "forecast", optional=True
                )
            else:
                used = sorted({s.region for s in load_sites(sites).sites})
                carbon = make_carbon(p, src, used, job_report, out)
            policies = choose_policies(p)
        while True:
            p.say(f"\nRunning {len(policies)} policies on the same jobs and carbon; this can take "
                  "a few minutes for a large job log...")  # fmt: skip
            try:
                allowance = load_sites(sites).miss_allowance
                result = evaluate(sites, jobs, carbon, out, forecast, policies)
                break
            except (ConfigError, CarbonDataError) as e:
                p.say(f"\nYour inputs have a problem:\n  {e}")
                fix = p.choose("Which file do you want to replace?", [
                    ("sites", "sites YAML"), ("jobs", "jobs CSV"), ("carbon", "carbon CSV"),
                    ("forecast", "forecast CSV"), ("quit", "stop here"),
                ])  # fmt: skip
                if fix == "quit":
                    return 1
                newer = p.existing_file(f"New path for the {fix} file", fix, fix == "forecast")
                if fix == "sites":
                    sites = newer
                elif fix == "jobs":
                    jobs = newer
                elif fix == "carbon":
                    carbon = newer
                else:
                    forecast = newer
        explain(p, result, allowance)
        p.say(f"\nFiles: {out / 'report.md'} (ranking), {out / 'analysis.md'} (analysis), "
              f"{out / 'ranking.csv'}, and per-policy run files in {out / 'runs'}.")  # fmt: skip
        p.say("Run the same again without questions:")
        p.say(f"  {command_line(sites, jobs, carbon, forecast, policies, out)}")
        return 0
    except Cancelled:
        p.say("\nStopped. Files already written stay in place; nothing else was changed.")
        return 1
    except CarbonDataError as e:
        p.say(f"\nCould not get carbon data: {e}")
        return 1
