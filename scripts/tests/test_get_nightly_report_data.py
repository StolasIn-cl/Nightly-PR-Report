import datetime
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import get_nightly_report_data as report


FRIDAY = datetime.date(2026, 12, 11)
CHECKOUT = "a" * 40
RUN = "full-100"


def state(mode, run, start):
    return {"mode": mode, "checkoutSha": CHECKOUT, "publishedAt": "2026-12-12T07:00:00+08:00",
            "run": {"runId": run, "attempt": 1, "status": "completed", "startedAt": start}}


def attempt(verdict, seconds, run=RUN, number=1):
    return {"lastAttempt": {"runId": run, "attempt": number, "mode": "full",
                            "verdict": verdict, "durationSeconds": seconds}}


def completed(stdout="", returncode=0, stderr=""):
    return subprocess.CompletedProcess([], returncode, stdout, stderr)


class UnifiedDataTests(unittest.TestCase):
    def test_picks_matching_historical_full_across_midnight(self):
        friday_unit = state("full", RUN, "2026-12-11T15:34:00.1234567Z")
        friday_integration = state("full", RUN, "2026-12-12T05:00:00+08:00")
        saturday = state("full", "full-101", "2026-12-12T23:30:00+08:00")
        daily = state("daily", "daily-102", "2026-12-12T06:00:00+08:00")

        def read(commit, path, root):
            if commit == "daily":
                return daily
            if commit == "saturday":
                return saturday
            return friday_unit if path.startswith("state/unit-") else friday_integration

        with patch.object(report, "git", return_value=completed("daily\nsaturday\nfriday")), \
                patch.object(report, "git_json", side_effect=read):
            status = report.full_snapshot("pinned", FRIDAY, ".")
        self.assertEqual(status["publish"]["commit"], "friday")
        self.assertEqual(status["run"]["workflow_run_id"], "100")
        report.validate_rebuild_status(status, FRIDAY.isoformat())

    def test_friday_missing_full_leaves_previous_output(self):
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp) / "report.json"
            out.write_text("original", encoding="utf-8")
            with patch.object(sys, "argv", ["fetch", "--date", FRIDAY.isoformat(), "--out", str(out)]), \
                    patch.object(report, "git", return_value=completed("pinned")), \
                    patch.object(report, "full_snapshot", return_value=None), \
                    patch("sys.stderr"):
                self.assertEqual(report.main(), 1)
            self.assertEqual(out.read_text(encoding="utf-8"), "original")

    def test_fetch_failure_stops_instead_of_reading_stale_remote_ref(self):
        with patch.object(report, "git", side_effect=[completed(), completed(returncode=1, stderr="offline")]):
            with self.assertRaisesRegex(RuntimeError, "offline"):
                report.fetch_data_branch("data/ci-data-branch", ".")

    def test_full_result_uses_only_current_attempt_and_strictly_over_60(self):
        status = {"run": {"workflow_run_id": "100", "workflow_run_attempt": 1},
                  "publish": {"commit": "history"}}
        unit = {"cases": {"unit.dart": attempt("fail", 75), "unit-pass.dart": attempt("pass", 199)}}
        integration = {"cases": {
            "fail.dart": attempt("timeout", 180.35),
            "slow.dart": attempt("pass", 60.01),
            "exactly.dart": attempt("pass", 60),
            "stale.dart": attempt("fail", 180, "full-99"),
            "other-attempt.dart": attempt("fail", 180, number=2),
            "unknown-time.dart": attempt("pass", "unavailable"),
        }}
        with patch.object(report, "git_json", side_effect=[unit, integration]) as read:
            failures, slow = report.full_test_rows(status, ".")
        self.assertTrue(all(call.args[0] == "history" for call in read.call_args_list))
        self.assertEqual([row["path"] for row in failures["unit"]], ["unit.dart"])
        self.assertEqual([row["path"] for row in failures["integration"]], ["fail.dart"])
        self.assertEqual([row["path"] for row in slow], ["fail.dart", "slow.dart"])

    def test_synthetic_dart_is_opt_in_and_cpp_is_real(self):
        status = {"run": {"workflow_run_id": "100", "workflow_run_attempt": 1,
                          "taipei_date": "2026-12-11"}, "checkout_sha": CHECKOUT}
        dart = {"run_id": RUN, "attempt": 1, "checkout_sha": CHECKOUT,
                "synthetic": True, "suites": {"unit": {"percent": 59.77}}}
        cpp = {"runId": "100", "attempt": 1, "sourceSha": CHECKOUT}
        docs = [dart, cpp, {"percent": 23.52}, {"failures": []}]
        for preview in (False, True):
            with patch.object(report, "full_test_rows", return_value=({"unit": [], "integration": []}, [])), \
                    patch.object(report, "git_json", side_effect=docs):
                coverage, *_ = report.full_artifacts("pinned", status, ".", ".", preview)
            self.assertEqual("unit" in coverage, preview)
            self.assertEqual(coverage["cpp"]["percent"], 23.52)



def comment(run, attempt=1, validation="passed", phase="validated", detail="", blocking=()):
    state = {"phase": phase, "head": CHECKOUT, "validation": validation, "validationDetail": detail}
    lines = ["<!-- promeo-pr-validation-report -->", f"<!-- ci-run:{run}:{attempt} -->",
             "<!-- ci-state:" + json.dumps(state, separators=(",", ":")) + " -->", "## PR Validation", "",
             f"Head `aaaaaaa` \u00b7 [Run {run}, attempt {attempt}](u) \u00b7 17 min \u00b7 updated x", ""]
    if blocking:
        lines += ["**Blocking:**", *[f"- {item}" for item in blocking], ""]
    lines += ["Integration: selected 9, pass 8, fail 1<br>", "Unit: selected 2, pass 2<br>"]
    return "\n".join(lines)


DAY = datetime.date(2026, 12, 21)


def job(name, start, end, conclusion="success"):
    return {"name": name, "status": "completed", "conclusion": conclusion,
            "started_at": f"2026-12-21T{start}Z", "completed_at": f"2026-12-21T{end}Z"}


def finished(at, total_ms=1000):
    value = at if "T" in at else f"2026-12-21T{at}Z"
    return {"completed_at": report.timestamp(value), "total_ms": total_ms, "conclusion": None,
            "running": False}


def run(number, run_id, conclusion, attempt=1, created="2026-12-21T02:00:00Z"):
    return {"id": run_id, "run_attempt": attempt, "conclusion": conclusion, "head_sha": CHECKOUT,
            "display_title": f"[PR Validation] fix #1 thing \u00b7 #{number}",
            "created_at": created, "updated_at": "2026-12-21T02:30:00Z"}


class GitHubPrTests(unittest.TestCase):
    def test_day_range_is_the_taipei_day(self):
        self.assertEqual(report.utc_range(DAY), "2026-12-20T16:00:00Z..2026-12-21T15:59:59Z")

    def test_comment_yields_counts_failures_and_duration(self):
        parsed = report.parse_comment(comment(5, validation="failed", detail="Integration 1 failed", blocking=[
            "`integration_test/a_test.dart` (fail): exit code 1", "`test/b_test.dart` (timeout)",
            "static gate `x`: broken"]))
        self.assertEqual((parsed["run_id"], parsed["attempt"], parsed["outcome"]), (5, 1, "fail"))
        self.assertEqual(parsed["selected_test_count"], 11)
        self.assertNotIn("total_ms", parsed)
        self.assertEqual(parsed["failed_step"], "Integration 1 failed")
        self.assertEqual(parsed["failed_tests_by_suite"], {
            "integration": [{"label": "integration_test/a_test.dart"}], "unit": [{"label": "test/b_test.dart"}]})

    def test_time_is_the_validation_job_run_without_queueing(self):
        jobs = [job("L10n String Check", "18:11:35", "18:11:59"),
                job("PR Validation (Dart + C++)", "18:12:31", "18:24:28", "failure")]
        with patch.object(report, "gh", return_value=json.dumps({"jobs": jobs})) as gh:
            result = report.job_result(100, 2, ".")
        self.assertIn("runs/100/attempts/2/jobs", gh.call_args.args[0][-1])
        self.assertEqual((result["total_ms"], result["conclusion"], result["running"]), (717000, "failure", False))
        self.assertEqual(result["completed_at"], report.timestamp("2026-12-21T18:24:28Z"))

    def test_job_that_never_ran_has_no_time_and_an_unfinished_one_is_running(self):
        jobs = [job("L10n String Check", "01:00:00", "01:00:20", "failure"),
                job("PR Validation (Dart + C++)", "01:00:20", "01:00:20", "skipped")]
        with patch.object(report, "gh", return_value=json.dumps({"jobs": jobs})):
            result = report.job_result(100, 1, ".")
        self.assertIsNone(result["total_ms"])
        self.assertFalse(result["running"])
        jobs[1].update(conclusion=None, completed_at=None, status="in_progress")
        with patch.object(report, "gh", return_value=json.dumps({"jobs": jobs})):
            self.assertTrue(report.job_result(100, 1, ".")["running"])

    def test_running_comment_is_not_a_result(self):
        self.assertIsNone(report.parse_comment(comment(5, phase="running")))

    def load(self, runs, histories, jobs):
        def history(number, root):
            value = histories[number]
            if isinstance(value, Exception):
                raise value
            return value

        with patch.object(report, "pr_runs", return_value=runs), \
                patch.object(report, "pr_comment_history", side_effect=history), \
                patch.object(report, "job_result", side_effect=lambda run_id, attempt, root: jobs[run_id]):
            return [row["summary"] for row in report.load_prs(DAY, ".")]

    def test_history_keeps_every_run_and_shows_cancelled_runs_without_details(self):
        runs = [run(4, 100, "failure"), run(4, 101, "success"), run(4, 102, "cancelled"), run(4, 103, "skipped"),
                run(4, 104, "failure")]
        # Newest first, like GitHub; the older revision of run 101 predates its merge result.
        pr = {"title": "T", "author": "a", "revisions": [
            comment(101), comment(101), comment(100, validation="failed", detail="Integration 1 failed")]}
        jobs = {number: finished(f"0{number - 99}:00:00", 1000 * number) for number in (100, 101, 102, 104)}
        rows = self.load(runs, {4: pr}, jobs)
        self.assertEqual([s["run_url"].split("/runs/")[1] for s in rows],
                         ["100/attempts/1", "101/attempts/1", "102/attempts/1", "104/attempts/1"])
        self.assertEqual([s["outcome"] for s in rows], ["fail", "pass", "cancelled", "fail"])
        self.assertEqual([s["total_ms"] for s in rows], [100000, 101000, None, 104000])
        self.assertEqual((rows[0]["pr_number"], rows[0]["title"], rows[0]["author"]), (4, "T", "a"))
        self.assertIsNone(rows[2]["selected_test_count"])

    def test_a_run_belongs_to_the_day_it_finished(self):
        runs = [run(4, 100, "success", created="2026-12-20T02:00:00Z"), run(4, 101, "success"), run(4, 102, None)]
        pr = {"title": "T", "author": "a", "revisions": [comment(101), comment(100)]}
        jobs = {100: finished("01:00:00"),                      # created the day before, finished on the report day
                101: finished("2026-12-21T16:00:00Z"),          # finished after Taipei midnight
                102: {"completed_at": None, "total_ms": None, "conclusion": None, "running": True}}
        rows = self.load(runs, {4: pr}, jobs)
        self.assertEqual([s["run_url"].split("/runs/")[1] for s in rows], ["100/attempts/1"])

    def test_a_failed_query_leaves_a_row_without_details(self):
        runs = [run(number, 100 + number, "success") for number in range(1, 11)]
        histories = {n: {"title": "T", "author": "a", "revisions": [comment(100 + n)]} for n in range(1, 11)}
        histories[1] = RuntimeError("offline")
        jobs = {100 + n: finished("01:00:00") for n in range(1, 11)}
        rows = {s["pr_number"]: s for s in self.load(runs, histories, jobs)}
        self.assertEqual((rows[1]["outcome"], rows[1]["selected_test_count"], rows[1]["title"]),
                         ("pass", None, "fix #1 thing"))
        histories[2] = histories[3] = RuntimeError("offline")
        with self.assertRaisesRegex(RuntimeError, "3 of 10"):
            self.load(runs, histories, jobs)

    def test_gh_retries_three_times(self):
        with patch.object(report, "command", side_effect=[completed(returncode=1)] * 3 + [completed("ok")]) as call, \
                patch.object(report.time, "sleep"):
            self.assertEqual(report.gh(["x"], ".", "query"), "ok")
        self.assertEqual(call.call_count, 4)
        with patch.object(report, "command", return_value=completed(returncode=1, stderr="boom")), \
                patch.object(report.time, "sleep"), self.assertRaisesRegex(RuntimeError, "boom"):
            report.gh(["x"], ".", "query")

    def test_unreadable_comments_stop_the_report(self):
        pr = {"title": "T", "author": "a", "revisions": ["changed format"]}
        with self.assertRaisesRegex(RuntimeError, "comment format"):
            self.load([run(4, 100, "success")], {4: pr}, {100: finished("01:00:00")})
