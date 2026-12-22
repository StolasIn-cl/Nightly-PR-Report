#!/usr/bin/env python3
"""Build a nightly report: Full rebuild results from the CI data branch, PR results from GitHub."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import datetime
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time


TAIPEI = datetime.timezone(datetime.timedelta(hours=8))
SUITES = ("unit", "integration")
PROMEO_REPOSITORY = "CyberLink-Team/promeo-pc-promeo"
PR_WORKFLOW = "pr-check.yml"
PR_VALIDATION_JOB = "PR Validation (Dart + C++)"
# A run can wait hours for a runner or be re-run later, so runs created this many days before the report day are read too.
PR_LOOKBACK_DAYS = 3
MAX_UNREADABLE_SHARE = 0.2
RETRY_DELAYS = (2, 4, 8)
PR_COMMENT_MARKER = "<!-- promeo-pr-validation-report -->"
PR_COMMENT_QUERY = """
query($owner: String!, $name: String!, $number: Int!) {
  repository(owner: $owner, name: $name) {
    pullRequest(number: $number) {
      title
      author { login }
      comments(first: 100) {
        nodes { body author { login } userContentEdits(first: 100) { nodes { diff } } }
      }
    }
  }
}
"""
FAILED_VERDICTS = {"fail", "timeout", "hang", "crash", "exec_failure", "no_result", "duplicate"}


def command(args, cwd):
    return subprocess.run(
        args, capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=cwd
    )


def git(args, cwd):
    return command(["git", *args], cwd)


def checked(result, description):
    if result.returncode:
        raise RuntimeError(f"{description}: {result.stderr.strip()}")
    return result.stdout.strip()


def git_json(ref, path, cwd):
    result = git(["show", f"{ref}:{path}"], cwd)
    if result.returncode:
        return None
    try:
        return json.loads(result.stdout.lstrip("\ufeff"))
    except json.JSONDecodeError as error:
        raise ValueError(f"Invalid JSON at {ref}:{path}") from error


def timestamp(value):
    parsed = datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.utcoffset() is None:
        raise ValueError(f"Timestamp has no timezone: {value}")
    return parsed

def validate_rebuild_status(status, day):
    """Friday reports require that Friday's full rebuild has published results.

    This is publication readiness, not test success or coverage completeness.
    Key the check to the report date so delayed/manual runs retain the same gate.
    """
    target = datetime.date.fromisoformat(day)
    if target.weekday() != 4:
        return
    error = f"Friday full rebuild for {day} is not confirmed published"
    if not isinstance(status, dict):
        raise ValueError(f"{error}: missing or invalid Full publication metadata")
    run = status.get("run")
    publish = status.get("publish")
    if not isinstance(run, dict) or not isinstance(publish, dict):
        raise ValueError(f"{error}: invalid run/publish metadata")
    if status.get("operation") != "full" or run.get("taipei_date") != day:
        raise ValueError(f"{error}: rebuild date or operation does not match")
    if publish.get("state") != "published":
        raise ValueError(f"{error}: publish.state={publish.get('state')!r}")
    for key in ("workflow_run_id", "workflow_run_attempt"):
        value = str(run.get(key, ""))
        if not value.isascii() or not value.isdigit() or int(value) < 1:
            raise ValueError(f"{error}: missing or invalid {key}")
    try:
        published_at = datetime.datetime.fromisoformat(
            publish["published_at"].replace("Z", "+00:00")
        )
        if published_at.utcoffset() is None:
            raise ValueError("timezone required")
        taipei_date = published_at.astimezone(
            datetime.timezone(datetime.timedelta(hours=8))
        ).date()
        if taipei_date < target:
            raise ValueError("publication predates rebuild date")
    except (KeyError, TypeError, AttributeError, ValueError) as exc:
        raise ValueError(f"{error}: invalid publish.published_at") from exc



def fetch_data_branch(data_branch, git_root):
    branch_ref = f"refs/heads/{data_branch}"
    remote_ref = f"refs/remotes/origin/{data_branch}"
    checked(git(["check-ref-format", branch_ref], git_root), "Invalid data branch")
    checked(git(["fetch", "--no-tags", "--no-recurse-submodules", "origin",
                 f"{branch_ref}:{remote_ref}"], git_root), f"Unable to fetch origin/{data_branch}")
    return checked(git(["rev-parse", "--verify", remote_ref + "^{commit}"], git_root),
                   "Unable to resolve fetched data branch commit")


def full_snapshot(ref, day, root):
    paths = [f"state/{suite}-publish-state.json" for suite in SUITES]
    history = checked(git(["log", "--first-parent", "--format=%H", ref, "--", *paths], root),
                      "Unable to find Full publication history")
    for commit in history.splitlines():
        states = [git_json(commit, path, root) or {} for path in paths]
        runs = [state.get("run") or {} for state in states]
        if any(state.get("mode") != "full" or run.get("status") != "completed"
               for state, run in zip(states, runs)):
            continue
        if any(runs[0].get(key) != runs[1].get(key) for key in ("runId", "attempt")):
            continue
        run_id, attempt = runs[0]["runId"], runs[0]["attempt"]
        checkout = states[0].get("checkoutSha") or ""
        if (not re.fullmatch(r"full-[1-9][0-9]*", run_id)
                or not isinstance(attempt, int) or attempt < 1
                or not re.fullmatch(r"[0-9a-f]{40}", checkout)
                or checkout != states[1].get("checkoutSha")):
            continue
        # Both stages may span midnight, so use the earliest stage start.
        run_day = min(timestamp(run["startedAt"]) for run in runs).astimezone(TAIPEI).date()
        if run_day > day:
            continue
        if day.weekday() == 4 and run_day != day:
            continue
        published = max(timestamp(state["publishedAt"]) for state in states).isoformat()
        return {
            "operation": "full",
            "run": {"taipei_date": run_day.isoformat(), "workflow_run_id": run_id[5:],
                    "workflow_run_attempt": attempt},
            "publish": {"state": "published", "published_at": published, "commit": commit},
            "checkout_sha": checkout,
        }
    return None


def full_test_rows(status, root):
    failures = {suite: [] for suite in SUITES}
    slow = []
    run_id = "full-" + status["run"]["workflow_run_id"]
    attempt = status["run"]["workflow_run_attempt"]
    commit = status["publish"]["commit"]
    for suite in SUITES:
        path = f"timing/{suite}-timing.json"
        data = git_json(commit, path, root)
        if not data or not isinstance(data.get("cases"), dict):
            raise ValueError(f"Missing Full timing snapshot at {commit}:{path}")
        for test_path, case in data["cases"].items():
            last = case.get("lastAttempt") or {}
            if (last.get("runId"), last.get("attempt"), last.get("mode")) != (run_id, attempt, "full"):
                continue
            verdict = last.get("verdict")
            duration = last.get("durationSeconds")
            row = {"path": test_path, "verdict": verdict, "duration_seconds": duration}
            if verdict in FAILED_VERDICTS or last.get("timedOut"):
                failures[suite].append(row)
            if suite == "integration" and isinstance(duration, (int, float)) and duration > 60:
                slow.append(row)
        failures[suite].sort(key=lambda row: row["path"])
    slow.sort(key=lambda row: (-row["duration_seconds"], row["path"]))
    return failures, slow


def add_test_authors(rows, checkout, root):
    paths = sorted({row["path"] for row in rows})
    if not paths:
        return
    shallow = checked(git(["rev-parse", "--is-shallow-repository"], root),
                      "Unable to inspect the author lookup repository")
    local_history = shallow == "false" and not git(["cat-file", "-e", f"{checkout}^{{commit}}"], root).returncode

    def lookup(path):
        repo_path = f"promeo_trunk/{path}"
        if local_history:
            history = checked(git(["log", "-1", "--format=%an%x00%H", checkout, "--",
                                   f":(literal){repo_path}"], root),
                              f"Unable to read Git author for {path}")
            name, _, sha = history.partition("\0")
            author = {"name": name, "sha": sha}
        else:
            # Look up path history without downloading the Promeo source history into this report repo.
            result = command([
                "gh", "api", "--hostname", "github.com", "--method", "GET", f"repos/{PROMEO_REPOSITORY}/commits",
                "-f", f"sha={checkout}", "-f", f"path={repo_path}", "-f", "per_page=1",
                "--jq", ".[0] | {name: .commit.author.name, sha: .sha}",
            ], root)
            author = json.loads(checked(result, f"Unable to read GitHub history for {path}"))
        if not author.get("sha"):
            print(f"WARNING: no Git author for {path} at {checkout}", file=sys.stderr)
        return author

    with ThreadPoolExecutor(max_workers=8) as pool:
        authors = dict(zip(paths, pool.map(lookup, paths)))
    for row in rows:
        row["author"] = authors[row["path"]]


def full_artifacts(ref, status, root, source_root, preview):
    coverage = {}
    failures = {suite: [] for suite in SUITES}
    slow = []
    cpp_failures = None
    if not status:
        return coverage, failures, slow, cpp_failures

    run = status["run"]
    run_id, attempt = run["workflow_run_id"], run["workflow_run_attempt"]
    checkout = status["checkout_sha"]
    failures, slow = full_test_rows(status, root)
    add_test_authors([*failures["unit"], *failures["integration"], *slow], checkout, source_root)
    dart = git_json(ref, f"evidence/dart-full/full-{run_id}-{attempt}/dart-total-coverage.json", root)
    if dart:
        if (dart.get("run_id"), dart.get("attempt"), dart.get("checkout_sha")) != (
            f"full-{run_id}", attempt, checkout
        ):
            raise ValueError("Dart coverage metadata does not match the Full rebuild")
        if preview or not dart.get("synthetic"):
            coverage.update(dart.get("suites") or {})
            coverage["synthetic"] = bool(dart.get("synthetic"))

    folder = f"evidence/cpp-full/{run_id}-{attempt}"
    cpp = git_json(ref, f"{folder}/status.json", root)
    if cpp and (str(cpp.get("runId")), cpp.get("attempt"), cpp.get("sourceSha")) == (
        run_id, attempt, checkout
    ):
        coverage["cpp"] = git_json(ref, f"{folder}/cpp-total-coverage.json", root)
        cpp_failures = git_json(ref, f"{folder}/cpp-failed-tests.json", root)
    coverage["run_date"] = run["taipei_date"]
    return coverage, failures, slow, cpp_failures


def utc_range(day):
    start = datetime.datetime.combine(day, datetime.time(), TAIPEI).astimezone(datetime.timezone.utc)
    end = start + datetime.timedelta(days=1, seconds=-1)
    return "..".join(moment.strftime("%Y-%m-%dT%H:%M:%SZ") for moment in (start, end))


def gh(args, root, description):
    for delay in (*RETRY_DELAYS, None):
        result = command(["gh", *args], root)
        if not result.returncode or delay is None:
            return checked(result, description)
        time.sleep(delay)


def pr_runs(day, root):
    """PR Validation runs that may have finished on the report day."""
    day_start = datetime.datetime.combine(day, datetime.time(), TAIPEI)
    runs = []
    # One query per day: GitHub returns at most 1000 runs for a filtered query.
    for back in range(PR_LOOKBACK_DAYS, -1, -1):
        created = utc_range(day - datetime.timedelta(days=back))
        output = gh(["api", "--hostname", "github.com", "--method", "GET", "--paginate",
                     f"repos/{PROMEO_REPOSITORY}/actions/workflows/{PR_WORKFLOW}/runs",
                     "-f", f"created={created}", "-f", "per_page=100", "--jq",
                     ".workflow_runs[] | {id, run_attempt, conclusion, head_sha, display_title, updated_at}"],
                    root, "Unable to list PR Validation runs")
        runs.extend(json.loads(line) for line in output.splitlines())
    return [run for run in runs if timestamp(run["updated_at"]) >= day_start]


def pr_comment_history(number, root):
    """Return the title, author and every revision (newest first) of the PR Validation comment."""
    owner, name = PROMEO_REPOSITORY.split("/")
    output = gh(["api", "graphql", "--hostname", "github.com", "-f", f"query={PR_COMMENT_QUERY}",
                 "-f", f"owner={owner}", "-f", f"name={name}", "-F", f"number={number}"],
                root, f"Unable to load {PROMEO_REPOSITORY}#{number}")
    pr = json.loads(output)["data"]["repository"]["pullRequest"]
    revisions = []
    for node in pr["comments"]["nodes"]:
        # Anybody can write the marker; only the workflow's own comment counts.
        if (node.get("author") or {}).get("login") != "github-actions" or PR_COMMENT_MARKER not in node["body"]:
            continue
        history = [edit["diff"] for edit in node["userContentEdits"]["nodes"] if edit.get("diff")]
        revisions.extend(history or [node["body"]])
    return {"title": pr["title"], "author": (pr.get("author") or {}).get("login", ""), "revisions": revisions}


def parse_comment(body):
    """Read one revision of the comment; None when it is not a finished validation."""
    marker = re.search(r"<!-- ci-run:(\d+):(\d+) -->", body)
    state = re.search(r"<!-- ci-state:(\{[^\n]*?\}) -->", body)
    if not marker or not state:
        return None
    state = json.loads(state.group(1))
    if state.get("phase") != "validated":
        return None
    selected = [int(count) for count in re.findall(r"^(?:Unit|Integration): selected (\d+)", body, re.MULTILINE)]
    failed = {"unit": [], "integration": []}
    blocking = body.partition("**Blocking:**\n")[2].partition("\n\n")[0]
    for path in re.findall(r"^- `([^`]+\.dart)` \(", blocking, re.MULTILINE):
        failed["integration" if path.startswith("integration_test/") else "unit"].append({"label": path})
    return {
        "run_id": int(marker.group(1)), "attempt": int(marker.group(2)),
        "outcome": "pass" if state.get("validation") == "passed" else "fail",
        "selected_test_count": sum(selected) if selected else None,
        "failed_step": state.get("validationDetail") or "",
        "failed_tests_by_suite": failed,
    }


def job_result(run_id, attempt, root):
    """When one attempt's validation ended and how long it ran, without the wait for a runner."""
    output = gh(["api", "--hostname", "github.com",
                 f"repos/{PROMEO_REPOSITORY}/actions/runs/{run_id}/attempts/{attempt}/jobs"],
                root, f"Unable to load the jobs of run {run_id}/{attempt}")
    jobs = json.loads(output)["jobs"]
    validation = next((job for job in jobs if job["name"] == PR_VALIDATION_JOB and job["conclusion"] != "skipped"),
                      None)
    if validation:
        if validation["status"] != "completed":
            return {"running": True, "completed_at": None, "total_ms": None, "conclusion": None}
        completed_at = timestamp(validation["completed_at"])
        total_ms = round((completed_at - timestamp(validation["started_at"])).total_seconds() * 1000)
        return {"running": False, "completed_at": completed_at, "total_ms": total_ms,
                "conclusion": validation["conclusion"]}
    # The validation never ran (an earlier job failed, or the run was cancelled while queued).
    running = any(job["status"] != "completed" for job in jobs)
    ends = [timestamp(job["completed_at"]) for job in jobs if job["completed_at"]]
    return {"running": running, "completed_at": None if running or not ends else max(ends),
            "total_ms": None, "conclusion": None}


def optional(query, *args):
    """The answer of a query about one row, or None when it still fails after the retries."""
    try:
        return query(*args)
    except RuntimeError as error:
        print(f"WARNING: {error}", file=sys.stderr)
        return None


def load_prs(day, root):
    runs = {}
    for item in pr_runs(day, root):
        number = re.search(r"#(\d+)\s*$", item["display_title"])
        if number and item["conclusion"] != "skipped":
            runs.setdefault(int(number.group(1)), {})[item["id"]] = item
    if not runs:
        return []
    with ThreadPoolExecutor(max_workers=8) as pool:
        histories = dict(zip(runs, pool.map(lambda number: optional(pr_comment_history, number, root), runs)))

        # One candidate row per run attempt: every attempt the comment reports, and each run's latest attempt.
        candidates = {}
        for number, by_id in runs.items():
            for body in (histories[number] or {}).get("revisions", []):
                parsed = parse_comment(body)
                if parsed and parsed["run_id"] in by_id:
                    candidates.setdefault((parsed["run_id"], parsed["attempt"]), (number, parsed))
            for item in by_id.values():
                candidates.setdefault((item["id"], item["run_attempt"]), (number, None))
        jobs = dict(zip(candidates, pool.map(lambda key: optional(job_result, *key, root), candidates)))

    rows, unreadable = [], 0
    for (run_id, attempt), (number, parsed) in candidates.items():
        item, history, result = runs[number][run_id], histories[number], jobs[(run_id, attempt)]
        failed_query = history is None or result is None
        if result is None:
            result = {"running": item["conclusion"] is None, "completed_at": None, "total_ms": None,
                      "conclusion": None}
        finished = result["completed_at"] or timestamp(item["updated_at"])
        if (result["running"] and not parsed) or finished.astimezone(TAIPEI).date() != day:
            continue
        summary = {"outcome": None, "selected_test_count": None, "failed_step": "", "failed_tests_by_suite": {}}
        if parsed:
            summary.update((key, value) for key, value in parsed.items() if key not in ("run_id", "attempt"))
        else:
            conclusion = result["conclusion"] or item["conclusion"]
            summary["outcome"] = {"success": "pass", "failure": "fail", "timed_out": "fail",
                                  "cancelled": "cancelled"}.get(conclusion)
            if not summary["outcome"]:
                continue
        history = history or {"title": re.sub(r"^\[PR Validation\] |\s*·\s*#\d+\s*$", "", item["display_title"]),
                              "author": ""}
        summary.update(
            pr_number=number, title=history["title"], author=history["author"],
            total_ms=None if summary["outcome"] == "cancelled" else result["total_ms"],
            generated_at=finished.astimezone(TAIPEI).isoformat(),
            run_url=f"https://github.com/{PROMEO_REPOSITORY}/actions/runs/{run_id}/attempts/{attempt}")
        rows.append({"head_sha": item["head_sha"], "summary": summary, "parsed": bool(parsed)})
        unreadable += failed_query

    if unreadable > MAX_UNREADABLE_SHARE * len(rows):
        raise RuntimeError(f"GitHub queries failed for {unreadable} of {len(rows)} PR rows")
    finished_rows = [row for row in rows if row["summary"]["outcome"] != "cancelled"]
    if finished_rows and not any(row["parsed"] for row in rows):
        raise RuntimeError("No PR Validation result could be read; check the PR comment format")
    for row in rows:
        del row["parsed"]
    return sorted(rows, key=lambda row: (row["summary"]["generated_at"], row["summary"]["run_url"]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    date_options = parser.add_mutually_exclusive_group()
    date_options.add_argument("--date", help="Report date in Taipei (default: today)")
    date_options.add_argument("--yesterday", action="store_true", help="Report the previous day in Taipei")
    parser.add_argument("--data-branch", default="data/ci-data-branch")
    parser.add_argument("--source-repo", help="Optional local checkout of the Promeo source repository")
    parser.add_argument("--preview-coverage", action="store_true", help="Allow labelled synthetic coverage")
    parser.add_argument("--out", default="", help="Output JSON path")
    args = parser.parse_args()

    try:
        day = datetime.date.fromisoformat(args.date) if args.date else datetime.datetime.now(TAIPEI).date()
        if args.yesterday:
            day -= datetime.timedelta(days=1)
        root = checked(git(["rev-parse", "--show-toplevel"], os.getcwd()), "Not inside a Git repository")
        ref = fetch_data_branch(args.data_branch, root)
        status = full_snapshot(ref, day, root)
        validate_rebuild_status(status, day.isoformat())
        coverage, failures, slow, cpp_failures = full_artifacts(
            ref, status, root, args.source_repo or root, args.preview_coverage
        )
        prs = load_prs(day, root)
        report = {
            "date": day.isoformat(), "generated_at": datetime.datetime.now(TAIPEI).isoformat(timespec="seconds"),
            "data_branch": args.data_branch, "data_commit": ref, "pr_count": len(prs), "prs": prs,
            "rebuild_status": status, "full_coverage_summary": coverage,
            "full_failures": failures, "slow_integration_tests": slow, "cpp_failed_tests": cpp_failures,
            "preview_only": args.preview_coverage,
        }
        out = Path(args.out) if args.out else Path(root) / "nightly-report-data.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        file = tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=out.parent,
                                           prefix=f".{out.name}.", delete=False)
        try:
            pending = Path(file.name)
            with file:
                json.dump(report, file, indent=2, ensure_ascii=False)
                file.write("\n")
            pending.replace(out)
        finally:
            pending.unlink(missing_ok=True)
    except (RuntimeError, ValueError, KeyError, OSError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1

    print(f"Collected {len(prs)} PR run(s) -> {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
