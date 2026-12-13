"""Weekly coverage history stored alongside the report project."""

import datetime
import json
import math

HISTORY_NAME = "coverage-history.json"
COVERAGE_METRICS = ("unit", "integration", "both", "cpp")


def read_history(path):
    if not path.exists():
        return {"schema_version": 1, "entries": []}
    history = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(history, dict) or history.get("schema_version") != 1:
        raise ValueError(f"Unknown coverage history format at {path}")
    entries = history.get("entries")
    if not isinstance(entries, list):
        raise ValueError(f"Missing coverage history entries at {path}")
    for entry in entries:
        if (not isinstance(entry, dict) or not isinstance(entry.get("date"), str)
                or not isinstance(entry.get("coverage"), dict)):
            raise ValueError(f"Invalid coverage history entry at {path}")
        datetime.date.fromisoformat(entry["date"])
    return history


def coverage_snapshot(data, day):
    coverage = data.get("full_coverage_summary") or {}
    rebuild = data.get("rebuild_status") or {}
    if (data.get("preview_only") or coverage.get("synthetic") or coverage.get("run_date") != day
            or (rebuild.get("run") or {}).get("taipei_date") != day
            or rebuild.get("operation") != "full" or (rebuild.get("publish") or {}).get("state") != "published"):
        raise ValueError("Coverage history requires real coverage from the report's published Full rebuild")

    measured = {}
    for name in COVERAGE_METRICS:
        metric = coverage.get(name) or {}
        value = metric.get("percent")
        if type(value) not in (int, float) or not 0 <= value <= 100 or not math.isfinite(value):
            continue
        measured[name] = {
            key: metric[key] for key in ("percent", "status", "measurement_complete",
                                        "covered_lines", "eligible_source_lines") if key in metric
        }
    if not measured:
        return None

    return {
        "date": day, "checkout_sha": rebuild["checkout_sha"],
        "run_id": str(rebuild["run"]["workflow_run_id"]),
        "attempt": int(rebuild["run"]["workflow_run_attempt"]),
        "published_at": rebuild["publish"]["published_at"],
        "coverage": measured,
    }


def upsert_snapshot(history, snapshot):
    entries = {entry["date"]: entry for entry in history["entries"]}
    old = entries.get(snapshot["date"])
    if old:
        current_id = (snapshot["run_id"], snapshot["attempt"], snapshot["checkout_sha"])
        previous_id = (old["run_id"], old["attempt"], old["checkout_sha"])
        if current_id == previous_id:
            snapshot = {**snapshot, "coverage": {**old["coverage"], **snapshot["coverage"]}}
        elif datetime.datetime.fromisoformat(old["published_at"]) >= datetime.datetime.fromisoformat(
            snapshot["published_at"]
        ):
            return history
    entries[snapshot["date"]] = snapshot
    return {**history, "entries": [entries[date] for date in sorted(entries)]}
