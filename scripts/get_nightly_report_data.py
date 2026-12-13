#!/usr/bin/env python3
"""Read a pinned snapshot of the unified CI data branch and build a nightly report."""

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


TAIPEI = datetime.timezone(datetime.timedelta(hours=8))
SUITES = ("unit", "integration")
PROMEO_REPOSITORY = "CyberLink-Team/promeo-pc-promeo"
PR_PATH = re.compile(
    r"evidence/(unit|integration)-pr/([0-9a-f]{40})/(\d{8}T\d{6}Z)-(\d+)-(\d+)\.json"
)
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


def pr_metadata(repo, number, root):
    result = command(["gh", "api", "--hostname", "github.com", f"repos/{repo}/pulls/{number}",
                      "--jq", "{author: .user.login, title: .title}"], root)
    return json.loads(checked(result, f"Unable to load GitHub metadata for {repo}#{number}"))


def pr_coverage(coverage, language):
    diff = (coverage.get(language) or {}).get("diff")
    if not diff or diff.get("total_percent_covered") is None:
        return None
    return {"num_lines": diff.get("total_num_lines", 0), "percent": diff["total_percent_covered"]}


def load_prs(ref, day, root):
    paths = checked(git(["ls-tree", "-r", "--name-only", ref, "--", "evidence/unit-pr",
                         "evidence/integration-pr"], root), "Unable to list PR evidence")
    groups = {}
    for path in paths.splitlines():
        match = PR_PATH.fullmatch(path)
        if not match:
            continue
        suite, head, stamp, run_id, attempt = match.groups()
        published = datetime.datetime.strptime(stamp, "%Y%m%dT%H%M%SZ").replace(
            tzinfo=datetime.timezone.utc
        )
        if published.astimezone(TAIPEI).date() != day:
            continue
        record = git_json(ref, path, root) or {}
        trusted = record.get("trusted") or {}
        if (trusted.get("source"), trusted.get("headSha"), str(trusted.get("runId")),
            str(trusted.get("attempt"))) != ("workflow_run", head, run_id, attempt):
            raise ValueError(f"PR evidence identity mismatch at {path}")
        groups.setdefault((head, run_id, attempt), {})[suite] = (stamp, record)

    metadata = {}
    prs = []
    for (head, run_id, attempt), entries in groups.items():
        # The Integration evidence can be present without a Unit evidence file.
        records = [entries[suite][1] for suite in ("integration", "unit") if suite in entries]
        repo = records[0]["repository"]
        number = records[0]["trusted"]["prNumber"]
        if (not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo)
                or not isinstance(number, int) or number < 1
                or any((r["repository"], r["trusted"]["prNumber"]) != (repo, number)
                       for r in records)):
            raise ValueError(f"Inconsistent PR evidence for run {run_id}/{attempt}")
        key = (repo, number)
        if key not in metadata:
            metadata[key] = pr_metadata(repo, number, root)

        failed = {}
        selected = []
        for suite, (_, record) in entries.items():
            rows_key, path_key = ("files", "path") if suite == "unit" else ("cases", "target")
            check_key = "suite" if suite == "unit" else "check"
            count = ((record.get(check_key) or {}).get("counts") or {}).get("selected")
            if isinstance(count, int):
                selected.append(count)
            failed[suite] = [{"label": row[path_key]} for row in record.get(rows_key) or []
                             if row.get(path_key) and row.get("verdict") in FAILED_VERDICTS]

        check = records[0].get("check") or {}
        conclusion = records[0]["trusted"].get("workflowConclusion") or check.get("conclusion")
        outcome = {"success": "pass", "failure": "fail", "timed_out": "fail",
                   "cancelled": "skipped", "skipped": "skipped"}.get(conclusion, conclusion)
        fields = {language: next((metric for record in records
                                  if (metric := pr_coverage(record.get("coverage") or {}, language))), None)
                  for language in ("dart", "ffi")}
        duration = check.get("durationSeconds")
        prs.append({"head_sha": head, "summary": {
            **metadata[key], "pr_number": number, "outcome": outcome,
            "run_url": f"https://github.com/{repo}/actions/runs/{run_id}/attempts/{attempt}",
            "generated_at": max(stamp for stamp, _ in entries.values()),
            "selected_test_count": sum(selected) if selected else None,
            "dart_diff_coverage": fields["dart"], "cpp_diff_coverage": fields["ffi"],
            "total_ms": round(duration * 1000) if isinstance(duration, (int, float)) else None,
            "failed_step": ", ".join(check.get("failureKinds") or []),
            "failed_tests_by_suite": failed,
        }})
    return sorted(prs, key=lambda pr: pr["summary"]["generated_at"])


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
        prs = load_prs(ref, day, root)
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
