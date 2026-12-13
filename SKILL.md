---
name: nightly-pr-report
description: 產生前一天的 Nightly PR 報告、PDF 與專案自訂寄送 manifest；週二至週五 09:00、週六 20:00，由共用 report-delivery skill 寄送。
---

# Nightly PR report producer

Windows root: `{{NR_DIR_WINDOWS}}`. Use native PowerShell and Python here. No Linux/Cowork session mount, Read/Write tool copying, or Outlook operations are needed in this producer. Use absolute paths in every call; PowerShell variables do not persist between shell calls.

The scheduler fixes DATE to yesterday in Asia/Taipei at run start. Keep that date across retries. This project owns its recipients, subject, body and PDF; the shared delivery module never rewrites them. Read `recipients.json` at `{{RECIPIENTS_PATH_WINDOWS}}` each run.

## Step 0 — Refresh local instructions

Run `python "{{NR_DIR_WINDOWS}}/scripts/refresh_local_skill.py" --repo-dir "{{NR_DIR_WINDOWS}}"` once. Re-read SKILL.local.md and continue at Step 1. Never recursively repeat the refresh.

## Step 1 — Validate pre-fetched data

Run `python "{{NR_DIR_WINDOWS}}/scripts/prepare_delivery.py" preflight --date DATE`.

This validates nightly-report-data.json exists, the data.date exactly equals DATE and pr_count matches prs. Data is fetched by the separate Windows task at 07:30 Tuesday-Friday and 19:30 Saturday (Asia/Taipei).

For a Friday DATE, preflight also requires the embedded rebuild_status built from matching Full publication states to identify that Friday's full rebuild with publish.state=published, valid workflow run ID/attempt and a timezone-aware publication timestamp. Fetch pins the unified CI data branch and reads its historical Full publication for failure and timing data. Preview data is rejected. Missing/invalid status, a different rebuild date, daily mode, or failed/unconfirmed publication stops this report before generation or delivery, including zero-PR notifications. Stop and report blocked; leave the job for manual recovery, with no automatic retry or fallback fetch. Preserve the original DATE across delayed retries. Published test failures and incomplete coverage remain reportable results; they are not publication failures.

Missing/stale/incomplete fetch or report validation failure stops this report; never proceed anyway, generate old content, or invoke Sol just to force a send.

For the Saturday report automation, run `python "{{NR_DIR_WINDOWS}}/scripts/prepare_delivery.py" update-coverage-history --date DATE` after preflight. Do this before checking for an existing delivery or a zero-PR report. The command creates coverage-history.json from the first real Full snapshot, then updates one entry per report date. Tuesday through Friday reports read the file during HTML generation.

Check shared delivery list for this report/date: an existing sent job is skipped; an existing queued/unknown job is resumed through the shared skill, not regenerated or resubmitted with changed content.

If pr_count is zero, skip Step 2 and proceed to Step 3. The producer creates its existing one-line No PR activity notification with explicit no attachment.

## Step 2 — Generate the HTML report

Run `python "{{SCRIPT_SOURCE_WINDOWS}}" --data "{{NR_DIR_WINDOWS}}/nightly-report-data.json" --out "{{NR_DIR_WINDOWS}}/nightly-report.html"`.

## Step 3 — Publish dated PDF and email manifest

Run `python "{{NR_DIR_WINDOWS}}/scripts/prepare_delivery.py" prepare --date DATE`.

The script runs the project's local, isolated-profile PDF renderer and publishes `output/DATE/delivery-manifest.json`, with dated PDF, hash, current recipients, original PR Daily Report subject and body. It does not send or declare email_sent. An existing delivery is returned instead of authorizing resend. A failed render stops; do not attach an older PDF or work around a tool policy denial.

Return report-ready, manifest path and report counts to the scheduler. Production attachment source is now the dated manifest, not the mutable historical path `{{PDF_PATH_WINDOWS}}`.

## Scheduler handoff

The scheduler then runs `python "{{NR_DIR_WINDOWS}}/scripts/prepare_delivery.py" submit --date DATE` and uses `C:/Users/stolas_in/.codex/skills/report-delivery/SKILL.md`. All Outlook operations, attachment recovery, Sol 6.1 delivery diagnosis, duplicate prevention and sent verification belong to that shared workflow.

After a shared sent receipt only, run `python "{{NR_DIR_WINDOWS}}/scripts/prepare_delivery.py" sync --date DATE`. This updates run-status.json; report generation alone never means sent. Do not hand-write success flags. Unknown outcomes are reconciled, never blindly resent. Unified CI manages its PR evidence retention.
