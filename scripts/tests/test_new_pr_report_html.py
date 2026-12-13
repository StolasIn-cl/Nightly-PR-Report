import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest

SCRIPTS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, SCRIPTS_DIR)
import new_pr_report_html as rpt  # noqa: E402


class FullCoverageTests(unittest.TestCase):
    def test_four_cards_preserve_preview_and_missing_status(self):
        html = rpt.build_coverage_section({
            "run_date": "2026-12-12", "synthetic": True,
            "unit": {"percent": 59.77}, "integration": {"percent": 30},
            "both": {"percent": 69.77}, "cpp": {"percent": 23.52, "measurement_complete": False},
        })
        for text in ("Unit", "Integration", "Both", "C++", "59.77%", "30%", "69.77%",
                     "23.52%", "incomplete", "Full rebuild 2026-12-12"):
            self.assertIn(text, html)
        self.assertEqual(html.count("Synthetic preview"), 3)
        self.assertEqual(rpt.build_coverage_section(None).count("unavailable"), 4)

    def test_history_renders_only_measurements_up_to_report_date(self):
        history = {"entries": [
            {"date": "2026-12-11", "coverage": {"cpp": {"percent": 21.0}}},
            {"date": "2026-12-18", "coverage": {
                "cpp": {"percent": 22.0}, "both": {"percent": 70.0, "measurement_complete": False}}},
            {"date": "2026-12-25", "coverage": {"cpp": {"percent": 23.0}}},
        ]}
        html = rpt.build_coverage_history_section(history, "2026-12-18")
        self.assertIn("Coverage History", html)
        self.assertIn("70.00%", html)
        self.assertIn("+1.00pp", html)
        self.assertIn("Hollow markers", html)
        self.assertNotIn("2026-12-25", html)


class CoverageDeltaSectionTests(unittest.TestCase):
    def test_groups_new_increased_and_decreased_and_omits_unchanged(self):
        html = rpt.build_coverage_delta_section({
            "total": {"current_line_pct": 70, "delta_line_pct": 1},
            "files": [
                {"path": "lib/new.dart", "status": "new", "previous_pct": None,
                 "current_pct": 60, "delta_pct": None},
                {"path": "lib/small_gain.dart", "previous_pct": 70,
                 "current_pct": 71, "delta_pct": 1},
                {"path": "lib/large_gain.dart", "previous_pct": 40,
                 "current_pct": 50, "delta_pct": 10},
                {"path": "lib/loss.dart", "previous_pct": 90,
                 "current_pct": 80, "delta_pct": -10},
                {"path": "lib/unchanged.dart", "previous_pct": 50,
                 "current_pct": 50, "delta_pct": 0},
            ],
        })

        self.assertIn("New &mdash; 1 file(s)", html)
        self.assertIn("Coverage Increased &mdash; 2 file(s)", html)
        self.assertIn("Coverage Decreased &mdash; 1 file(s)", html)
        self.assertLess(html.index("large_gain.dart"), html.index("small_gain.dart"))
        self.assertNotIn("unchanged.dart", html)

    def test_caps_each_group_independently(self):
        files = [
            {"path": f"lib/gain_{index}.dart", "previous_pct": 0,
             "current_pct": index + 1, "delta_pct": index + 1}
            for index in range(rpt.COVERAGE_DELTA_ROW_CAP + 1)
        ]
        files.append({"path": "lib/loss.dart", "previous_pct": 100,
                      "current_pct": 99, "delta_pct": -1})

        html = rpt.build_coverage_delta_section({"files": files})

        self.assertIn("Coverage Increased &mdash; 31 file(s)", html)
        self.assertIn("Coverage Decreased &mdash; 1 file(s)", html)
        self.assertIn("+1 more", html)
        self.assertIn("loss.dart", html)


class CoverageDeltaVisibilityTests(unittest.TestCase):
    def render_report(self, date):
        data = {
            "date": date,
            "generated_at": f"{date}T00:00:00Z",
            "prs": [],
            "pr_count": 0,
            "dart_coverage_delta": {
                "total": {"current_line_pct": 50, "delta_line_pct": 1},
                "files": [],
            },
        }
        with tempfile.TemporaryDirectory() as tmpdir:
            data_path = os.path.join(tmpdir, "nightly-report-data.json")
            out_path = os.path.join(tmpdir, "nightly-report.html")
            with open(data_path, "w", encoding="utf-8") as file:
                json.dump(data, file)
            result = subprocess.run(
                [sys.executable, os.path.join(SCRIPTS_DIR, "new_pr_report_html.py"),
                 "--data", data_path, "--out", out_path],
                capture_output=True,
                text=True,
            )
            self.assertEqual(result.returncode, 0, msg=result.stderr)
            with open(out_path, encoding="utf-8") as file:
                return file.read()

    def test_hides_full_coverage_delta_on_weekday_report(self):
        html = self.render_report("2026-09-11")  # Friday
        self.assertNotIn("Dart Coverage Delta", html)

    def test_shows_full_coverage_delta_on_saturday_report(self):
        html = self.render_report("2026-09-12")  # Saturday
        self.assertIn("Dart Coverage Delta", html)


class QualityMetricsHistorySectionTests(unittest.TestCase):
    def setUp(self):
        self.history = {
            "schema_version": 1,
            "entries": [
                {
                    "date": "2026-08-12",
                    "dart_coverage": {"status": "measured", "percent": 20.86},
                    "test_file_count": 1464,
                    "test_case_count": 13268,
                },
                {
                    "date": "2026-08-13",
                    "dart_coverage": {"status": "measured", "percent": 22.32},
                    "test_file_count": 1537,
                    "test_case_count": 13679,
                },
            ],
        }

    def test_renders_three_labeled_sparklines_with_current_values(self):
        html = rpt.build_quality_metrics_history_section(self.history)

        self.assertIn("Quality Metrics History", html)
        self.assertEqual(html.count("<svg"), 3)
        self.assertIn("Dart coverage (%)", html)
        self.assertIn("*_test.dart files", html)
        self.assertIn("Test cases", html)
        self.assertIn("22.32%", html)
        self.assertIn("1,537", html)
        self.assertIn("13,679", html)

    def test_omits_section_when_no_entries_exist(self):
        self.assertEqual(rpt.build_quality_metrics_history_section({"entries": []}), "")

    def test_renders_three_taller_cards_with_x_axis_dates_and_deltas(self):
        html = rpt.build_quality_metrics_history_section(self.history)

        self.assertIn("display:flex;gap:10px", html)
        self.assertEqual(html.count("<svg"), 3)
        self.assertEqual(html.count("data-quality-x-label"), 6)
        self.assertIn("vs previous: +1.46pp", html)
        self.assertIn("vs previous: +73", html)
        self.assertIn("vs previous: +411", html)
        self.assertIn("height='180'", html)
        self.assertNotIn("2026-08-12 &rarr; 2026-08-13", html)
        self.assertEqual(html.count("2026-08-12"), 3)

    def test_renders_compact_axes_for_each_metric_chart(self):
        html = rpt.build_quality_metrics_history_section(self.history)

        self.assertEqual(html.count("data-quality-y-tick"), 15)
        self.assertEqual(html.count("data-quality-x-tick"), 6)
        self.assertEqual(html.count("data-quality-y-minor"), 45)
        self.assertEqual(html.count("data-quality-x-minor"), 12)
        self.assertEqual(html.count("data-quality-point"), 6)


class CppFailureSectionTests(unittest.TestCase):
    def test_cpp_failures_show_package_and_reason_without_author(self):
        html = rpt.build_cpp_failures_section({
            "failed_package_count": 1,
            "failures": [{"package_name": "ai_generator",
                          "reason": "test executable is missing"}],
        })
        self.assertIn("ai_generator", html)
        self.assertIn("test executable is missing", html)
        self.assertNotIn("Author", html)


class ReportLayoutTests(unittest.TestCase):
    def render_report_with_full_coverage(self):
        data = {
            "date": "2026-07-27",
            "generated_at": "2026-07-27T00:00:00Z",
            "prs": [{
                "summary": {
                    "pr_number": 123,
                    "run_url": "https://example.com/runs/123",
                    "author": "report-author",
                    "title": "Coverage layout regression fixture",
                    "outcome": "fail",
                    "failed_step": "case_fail",
                    "failed_tests_by_suite": {
                        "unit": [{"label": "test/pr_unit.dart"}],
                        "integration": [{"label": "integration_test/pr_integration.dart"}],
                    },
                    "selected_test_count": 5,
                    "dart_diff_coverage": None,
                    "cpp_diff_coverage": None,
                    "total_ms": 1000,
                },
            }],
            "pr_count": 1,
            "rebuild_status": {"operation": "full"},
            "full_failures": {
                "unit": [{"path": "test/nightly_unit.dart", "author": {"name": "Unit Author"}}],
                "integration": [{"path": "integration_test/nightly.dart", "author": {"name": "Integration Author"}}],
            },
            "slow_integration_tests": [
                {"path": "integration_test/slow.dart", "author": {"name": "Timing Author"},
                 "duration_seconds": 60.01},
            ],
            "codebase_coverage": {
                "line_pct": 13.86,
                "line_hit": 40318,
                "line_total": 290815,
            },
            "unsafe_merge_folders": {
                "generated_at": "2026-07-27T00:00:00Z",
                "commit": "not-rendered",
                "folders": ["lib/unsafe_folder"],
            },
            "full_coverage_summary": {
                "complete": False,
                "unit": {
                    "status": "measured",
                    "percent": 64.12,
                    "covered_lines": 8298,
                    "eligible_source_lines": 12942,
                },
                "cpp": {
                    "status": "measured",
                    "measurement_complete": False,
                    "percent": 2.02,
                    "covered_lines": 811,
                    "eligible_source_lines": 40196,
                },
                "both": {
                    "status": "incomplete",
                    "percent": None,
                },
            },
        }

        with tempfile.TemporaryDirectory() as tmpdir:
            data_path = os.path.join(tmpdir, "nightly-report-data.json")
            out_path = os.path.join(tmpdir, "nightly-report.html")
            with open(data_path, "w", encoding="utf-8") as f:
                json.dump(data, f)

            script_path = os.path.join(SCRIPTS_DIR, "new_pr_report_html.py")
            result = subprocess.run(
                [sys.executable, script_path, "--data", data_path, "--out", out_path],
                capture_output=True,
                text=True,
            )
            self.assertEqual(result.returncode, 0, msg=result.stderr)
            with open(out_path, encoding="utf-8") as f:
                return f.read()

    def test_full_report_places_coverage_before_pr_table_and_omits_header_coverage(self):
        html = self.render_report_with_full_coverage()

        self.assertLess(html.index("<!-- Native coverage -->"), html.index("Pull Requests"))
        self.assertNotIn("Coverage <strong", html)
        self.assertNotIn("40318/290815 lines", html)
        self.assertNotIn("Codebase coverage", html)

    def test_full_report_removes_old_sections_and_renders_both_failure_groups(self):
        html = self.render_report_with_full_coverage()
        for text in ("Unsafe Merge Folders", "lib/unsafe_folder", "Author Notes", "AUTHOR_SUMMARY", "case_fail"):
            self.assertNotIn(text, html)
        for text in ("Nightly Rebuild Failures · Unit", "Nightly Rebuild Failures · Integration",
                     "Unit Author", "Integration Author", "pr_unit.dart", "pr_integration.dart",
                     "Failed Unit Tests", "Failed Integration Tests",
                     "Nightly Rebuild Timing", "Timing Author", "Runtime", "60.01s"):
            self.assertIn(text, html)


if __name__ == "__main__":
    unittest.main()
