import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import prepare_delivery as m
from test_rebuild_status import published_status


class PrepareDeliveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / 'recipients.json').write_text(json.dumps({'recipients':['rd@example.com']}))
        self.data = {'date':'2026-11-09', 'pr_count':1, 'prs':[{'summary':{'outcome':'pass'}}]}
        (self.root / 'nightly-report-data.json').write_text(json.dumps(self.data))
        self.pdf = self.root / 'PR-Daily-Report-2026-11-09.pdf'
        self.pdf.write_bytes(b'%PDF-1.7\n'+b'x'*1200)

    def tearDown(self): self.temp.cleanup()

    def test_stale_data_stops(self):
        with self.assertRaises(ValueError): m.preflight(self.root, '2026-11-10')

    def test_preview_cannot_enter_delivery(self):
        for marker in ({"preview_only": True}, {"full_coverage_summary": {"synthetic": True}}):
            (self.root / "nightly-report-data.json").write_text(json.dumps({**self.data, **marker}))
            with self.assertRaisesRegex(ValueError, "Preview data"):
                m.preflight(self.root, self.data["date"])

    def test_missing_coverage_history_is_created_and_retries_update_one_point(self):
        day = "2026-11-06"
        status = published_status()
        status["checkout_sha"] = "a" * 40
        data = {
            "rebuild_status": status,
            "full_coverage_summary": {"run_date": day, "cpp": {"percent": 24.0}},
        }
        path = self.root / "coverage-history.json"
        self.assertFalse(path.exists())
        m.update_coverage_history(self.root, day, data)
        data["full_coverage_summary"]["both"] = {"percent": 70.9, "measurement_complete": False}
        m.update_coverage_history(self.root, day, data)
        unchanged = path.read_bytes()
        m.update_coverage_history(self.root, day, data)
        self.assertEqual(path.read_bytes(), unchanged)
        [entry] = json.loads(unchanged)["entries"]
        self.assertEqual(entry["coverage"], {
            "both": {"percent": 70.9, "measurement_complete": False},
            "cpp": {"percent": 24.0},
        })

    def test_friday_preflight_requires_published_full_rebuild_even_with_zero_prs(self):
        self.data.update(date='2026-11-06', pr_count=0, prs=[])
        path = self.root / 'nightly-report-data.json'
        path.write_text(json.dumps(self.data))
        with self.assertRaisesRegex(ValueError, 'rebuild'):
            m.preflight(self.root, '2026-11-06')
        self.data['rebuild_status'] = published_status()
        path.write_text(json.dumps(self.data))
        self.assertEqual(m.preflight(self.root, '2026-11-06')['pr_count'], 0)

    def test_preserves_project_subject_body_recipients(self):
        result = m.build_manifest(self.root, '2026-11-09', self.pdf, 'stolas_in@cyberlink.com')
        self.assertEqual(result['subject'], 'PR Daily Report — 2026-11-09 (1 PRs, 0 failed)')
        self.assertIn('✅ 1 passed', result['body'])
        self.assertEqual(result['recipients'], ['rd@example.com'])
        self.assertEqual(result['attachments'][0]['filename'], self.pdf.name)

    def test_zero_pr_has_explicit_no_attachment(self):
        self.data.update(pr_count=0, prs=[])
        (self.root / 'nightly-report-data.json').write_text(json.dumps(self.data))
        result = m.build_manifest(self.root, '2026-11-09', None, 'stolas_in@cyberlink.com')
        self.assertEqual(result['subject'], 'No PR activity today — 2026-11-09')
        self.assertEqual(result['attachments'], [])
        self.assertEqual(result['no_attachment_reason'], 'no_pr_activity')

    def test_missing_pdf_and_count_mismatch_stop(self):
        with self.assertRaises(ValueError): m.build_manifest(self.root, '2026-11-09', None, 'stolas_in@cyberlink.com')
        self.data['pr_count']=3
        (self.root / 'nightly-report-data.json').write_text(json.dumps(self.data))
        with self.assertRaises(ValueError): m.preflight(self.root, '2026-11-09')

    def test_delayed_receipt_sync_uses_snapshot_counts_after_next_fetch(self):
        manifest = m.build_manifest(self.root, '2026-11-09', self.pdf, 'stolas_in@cyberlink.com')
        job = dict(id='receipt', status='sent', email_sent=True, manifest=manifest,
            evidence={'kind':'sent_items'})
        class FakeStore:
            def get(self, job_id): return job
        self.data.update(date='2026-11-10', pr_count=0, prs=[])
        (self.root / 'nightly-report-data.json').write_text(json.dumps(self.data))
        result = m.sync(self.root, '2026-11-09', FakeStore(), 'stolas_in@cyberlink.com')
        self.assertEqual(result['pr_count'], 1)
        self.assertEqual(result['pass_count'], 1)


if __name__ == '__main__': unittest.main()
