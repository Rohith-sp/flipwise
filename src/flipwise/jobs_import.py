"""Turn an operator's own job log into the `evaluate` jobs CSV (PRD §13.7, D79).

Scheduler exports differ (Slurm `sacct`, Kubernetes, home-grown logs), so the operator names the
columns: submit time, runtime or end (and start) time, GPUs, CPUs and memory. Times may be Unix
seconds or milliseconds, or date-time text; text without a time zone is read in the zone given.
Durations may be seconds, `HH:MM:SS`, or Slurm's `D-HH:MM:SS`. Rows that cannot be read are
dropped and counted, never guessed.
"""

from __future__ import annotations

import pandas as pd

from flipwise.errors import ConfigError

GUESSES = {
    "job_id": ("job_id", "jobid", "id", "job", "name"),
    "user": ("user", "username", "owner", "account"),
    "arrival": ("arrival_s", "submit", "submit_time", "submitted", "created", "queued"),
    "runtime": ("runtime_s", "runtime", "duration", "elapsed", "elapsed_s", "walltime"),
    "start": ("start", "start_time", "started"),
    "end": ("end", "end_time", "finished", "completed"),
    "gpu": ("gpu", "gpus", "num_gpus", "ngpus", "allocgpus", "gpu_count"),
    "cpu": ("cpu", "cpus", "ncpus", "alloccpus", "num_cpus", "cores"),
    "mem": ("mem_gb", "memory_gb", "mem", "memory", "reqmem"),
}
MEM_UNITS = {"GB": 1.0, "MB": 1 / 1024, "TB": 1024.0, "GiB": 1.0, "MiB": 1 / 1024}


def guess(columns: list[str], key: str) -> str | None:
    """The first column whose lower-cased name matches a usual name for `key`."""
    low = {c.lower().strip(): c for c in columns}
    return next((low[g] for g in GUESSES[key] if g in low), None)


def to_unix_s(col: pd.Series, tz: str) -> pd.Series:
    """Unix seconds (float, NaN where unreadable) from numbers or date-time text."""
    num = pd.to_numeric(col, errors="coerce")
    if num.notna().mean() > 0.9:
        return num / 1000 if num.median() > 1e11 else num  # milliseconds look like 1.7e12
    t = pd.to_datetime(col, errors="coerce", format="mixed")
    if t.dt.tz is None:
        t = t.dt.tz_localize(tz, ambiguous="NaT", nonexistent="NaT")
    return (t.dt.tz_convert("UTC") - pd.Timestamp(0, tz="UTC")).dt.total_seconds()


def to_seconds(col: pd.Series) -> pd.Series:
    """Durations in seconds from numbers, `HH:MM:SS` or Slurm `D-HH:MM:SS`."""
    num = pd.to_numeric(col, errors="coerce")
    if num.notna().all():
        return num
    text = col.astype(str).str.strip().str.replace(r"^(\d+)-", r"\1 days ", regex=True)
    clock = pd.to_timedelta(text.where(num.isna()), errors="coerce").dt.total_seconds()
    return num.where(num.notna(), clock)  # plain numbers are seconds, the rest durations


def normalize(
    df: pd.DataFrame, mapping: dict[str, str | None], tz: str = "UTC", mem_unit: str = "GB"
) -> tuple[pd.DataFrame, dict]:
    """The jobs CSV frame and a report of rows read and dropped. `mapping` maps the keys of
    `GUESSES` to column names (None: not in the log). `arrival` and either `runtime` or `end`
    are required."""
    if not mapping.get("arrival"):
        raise ConfigError("the submit (arrival) time column is required")
    if not mapping.get("runtime") and not mapping.get("end"):
        raise ConfigError("give either a runtime column or an end-time column")
    for key, col in mapping.items():
        if col is not None and col not in df.columns:
            raise ConfigError(f"{key}: no column {col!r}; columns are {list(df.columns)}")
    arrival = to_unix_s(df[mapping["arrival"]], tz)
    if mapping.get("runtime"):
        runtime = to_seconds(df[mapping["runtime"]])
    else:
        start = to_unix_s(df[mapping["start"]], tz) if mapping.get("start") else arrival
        runtime = to_unix_s(df[mapping["end"]], tz) - start

    def amount(key: str, default: float) -> pd.Series:
        col = mapping.get(key)
        if col is None:
            return pd.Series(default, index=df.index, dtype=float)
        text = df[col].astype(str).str.extract(r"([0-9.]+)", expand=False)  # "4G", "gpu:2"
        return pd.to_numeric(text, errors="coerce")

    out = pd.DataFrame(
        {
            "job_id": (
                df[mapping["job_id"]].astype(str)
                if mapping.get("job_id")
                else [f"job{i:06d}" for i in range(len(df))]
            ),
            "user": df[mapping["user"]].astype(str) if mapping.get("user") else "default",
            "arrival_s": arrival.round(),
            "gpu": amount("gpu", 0.0),
            "cpu": amount("cpu", 1.0),
            "mem_gb": amount("mem", 0.0) * MEM_UNITS[mem_unit],
            "runtime_s": runtime.round(),
        }
    )
    bad = out[["arrival_s", "runtime_s", "gpu", "cpu", "mem_gb"]].isna().any(axis=1)
    bad |= out["runtime_s"] < 1
    dup = out["job_id"].duplicated(keep="first")
    keep = out[~bad & ~dup].copy()
    if keep.empty:
        raise ConfigError("no usable rows: check the column choices and the time zone")
    keep["arrival_s"] = keep["arrival_s"].astype("int64")
    keep["runtime_s"] = keep["runtime_s"].astype("int64")
    keep = keep.sort_values(["arrival_s", "job_id"], kind="stable").reset_index(drop=True)
    report = {
        "rows": len(df),
        "kept": len(keep),
        "dropped_unreadable": int(bad.sum()),
        "dropped_duplicate_id": int((dup & ~bad).sum()),
        "first_arrival_s": int(keep["arrival_s"].iloc[0]),
        "last_arrival_s": int(keep["arrival_s"].iloc[-1]),
        "max_runtime_s": int(keep["runtime_s"].max()),
        "gpu_hours": float((keep["gpu"] * keep["runtime_s"]).sum() / 3600),
    }
    return keep, report
