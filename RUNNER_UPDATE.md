# Nightly PR Report runner 更新與試跑

請在正式報告 runner 套用新版 `Nightly-PR-Report`，更新兩個 Codex 報告排程，並先手動產生一份 HTML 與 PDF。手動試跑到 PDF 驗收為止，正式寄送沿用既有排程。

## 更新 runner

以下指令在 runner 的 `Nightly-PR-Report` 專案根目錄執行。確認工作目錄的修改已妥善保存，再更新報告程式。

```powershell
git status --short --branch
git fetch https://github.com/StolasIn-cl/Nightly-PR-Report.git refs/heads/codex/shared-report-delivery
if ($LASTEXITCODE -ne 0) { throw '無法取得報告程式' }
git merge --ff-only FETCH_HEAD
if ($LASTEXITCODE -ne 0) { throw '報告 checkout 無法 fast-forward，請先確認目前分支與本機修改' }
python scripts/refresh_local_skill.py --repo-dir .
if ($LASTEXITCODE -ne 0) { throw '無法更新 SKILL.local.md' }
```

- 報告專案的 `origin` 指向 Promeo，供 Fetch 讀取 `data/ci-data-branch`。Windows Fetch 的執行帳號需有 Promeo Git 讀取權限，且已登入可讀取 PR 與 commit 的 GitHub CLI。
- 既有 Windows `NightlyPR-Fetch` 可沿用，確認動作指向更新後的 `scripts\run_fetch.bat`，台北時間週二至週五 07:30、週六 19:30。新機的 Python、Node.js、Chrome、Playwright 與 Windows 設定見 [README](README.md#環境與設定)。
- `NightlyPR-Cleanup` 已退役。舊工作若仍存在，可在工作排程器停用；相容入口 `run_cleanup.bat` 只會留下記錄。PR evidence 由新版 CI 依保留期限清理。

## 更新兩個 Codex 排程

兩個排程都使用新版 [SKILL.md](SKILL.md) 與重新產生的 `SKILL.local.md`。移除產生、驗證及插入 Author Notes 的舊步驟。統計日以台北時間固定，重跑沿用原日期。

| 排程 | 正式步驟 |
| --- | --- |
| `Nightly PR report`，週二至週五 09:00 | 通過 preflight 後，按新版 skill 產生 HTML，接原寄送流程。HTML 會讀取既有 coverage 歷史。 |
| `Nightly PR report — Saturday`，週六 20:00 | 使用週五統計日。通過 preflight 後立即更新 coverage 歷史，再依新版 skill 處理既有投遞或產生 HTML。即使零筆 PR 或已有寄送紀錄，仍先更新歷史。 |

週六排程增加以下指令，其中 `DATE` 是當次統計日，例如 `2026-12-18`。若該週五的 Full 尚未發布，preflight 會阻擋該次報告。

```powershell
python scripts/prepare_delivery.py update-coverage-history --date DATE
```

第一次有真實 coverage 時，指令會在專案根目錄建立 `coverage-history.json`。同一統計日重跑會更新同一筆。搬遷 runner 時可將這份本機檔案一起移轉。

## 手動試跑，只產生報告

請用 Windows Fetch 工作的帳號，在專案根目錄執行。下例使用已有真實 Full coverage 的 `2026-12-13`。若之後重試，請選近期已完成 Full 發布且資料可用的日期。

下列指令會建立獨立的試跑資料夾，用該次真實 Full coverage 建立試跑用歷史，再直接輸出 HTML 和 PDF。正式資料與歷史檔會保留現狀。若只想驗證渲染，也可以沿用下方的 HTML 與 PDF 指令。

```powershell
$reportDate = '2026-12-13'
$scratch = Join-Path (Get-Location).Path ("output\runner-smoke-{0}-{1}" -f $reportDate, (Get-Date -Format 'yyyyMMdd-HHmmss'))
New-Item -ItemType Directory -Path $scratch | Out-Null
$reportData = Join-Path $scratch 'nightly-report-data.json'
$history = Join-Path $scratch 'coverage-history.json'
$html = Join-Path $scratch 'nightly-report.html'
$pdf = Join-Path $scratch 'nightly-report.pdf'

& scripts\run_fetch.bat $reportDate $reportData
if ($LASTEXITCODE -ne 0) { throw 'Fetch 失敗，請查看專案根目錄的 fetch.log' }

@'
from pathlib import Path
import sys

sys.path.insert(0, "scripts")
from prepare_delivery import preflight, update_coverage_history

root = Path(sys.argv[1])
day = sys.argv[2]
result = update_coverage_history(root, day, preflight(root, day))
if result["action"] != "coverage_history_ready":
    raise SystemExit("No measured Full coverage is available for this test date")
print(result["path"])
'@ | python - $scratch $reportDate
if ($LASTEXITCODE -ne 0) { throw '無法建立試跑用 coverage 歷史' }

python scripts/new_pr_report_html.py --data $reportData --coverage-history $history --out $html
if ($LASTEXITCODE -ne 0) { throw 'HTML 產生失敗' }
node scripts/render_report.cjs $html $pdf
if ($LASTEXITCODE -ne 0) { throw 'PDF 產生失敗' }
Get-Item -LiteralPath $html, $pdf
```

試跑請只執行上面的指令，並將 PDF 路徑與驗收結果回報。驗收重點如下。

- 第一頁有 Unit、Integration、Both、C++ coverage 區塊及 Coverage History。初次試跑只有一個觀測點，第二次記錄不同統計日後才會形成線段。空心點表示測量不完整。
- 有失敗案例的 PR 以黑色的 `Failed Unit Tests` 或 `Failed Integration Tests` 開頭，測試名稱為紅色。
- Full 的 Unit 與 Integration 失敗分開呈現並附作者。Integration timing 表只列超過 60 秒的案例，包含耗時與作者。
- 試跑輸出資料夾有 JSON、HTML 和 PDF。全程無需建立寄送 manifest、提交工作、同步寄送狀態或操作 Outlook。
