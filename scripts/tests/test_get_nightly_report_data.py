import datetime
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

    def test_pairs_pr_failures_and_preserves_diff_coverage(self):
        stem = f"{CHECKOUT}/20261211T154437Z-100-1.json"
        paths = [f"evidence/{suite}-pr/{stem}" for suite in ("integration", "unit")]
        paths.append(f"evidence/unit-pr/{CHECKOUT}/20261211T160001Z-101-1.json")
        trusted = {"source": "workflow_run", "headSha": CHECKOUT, "runId": "100", "attempt": 1,
                   "workflowConclusion": "failure", "prNumber": 4}
        coverage = {"dart": {"diff": {"total_num_lines": 12, "total_percent_covered": 70}}}
        common = {"repository": "test/repo", "trusted": trusted, "coverage": coverage}
        integration = {**common, "check": {"counts": {"selected": 3}},
                       "cases": [{"target": "i.dart", "verdict": "fail"}]}
        unit = {**common, "suite": {"counts": {"selected": 5}},
                "files": [{"path": "u.dart", "verdict": "fail"}, {"path": "p.dart", "verdict": "pass"}]}
        with patch.object(report, "git", return_value=completed("\n".join(paths))), \
                patch.object(report, "git_json", side_effect=[integration, unit]), \
                patch.object(report, "pr_metadata", return_value={"title": "PR", "author": "author"}) as gh:
            [pr] = report.load_prs("pinned", FRIDAY, ".")
        gh.assert_called_once()
        summary = pr["summary"]
        self.assertEqual(summary["selected_test_count"], 8)
        self.assertEqual(summary["dart_diff_coverage"], {"num_lines": 12, "percent": 70})
        self.assertEqual(summary["failed_tests_by_suite"],
                         {"integration": [{"label": "i.dart"}], "unit": [{"label": "u.dart"}]})
