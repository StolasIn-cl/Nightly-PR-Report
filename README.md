# Nightly PR Report｜每日 PR 報告

將前一天的 PR 測試結果與 Full rebuild 資料整理成 HTML 與 PDF，再交由共用寄送流程發送郵件。

本專案負責**報告內容、收件者、郵件主旨、內文與附件**；Chrome Outlook 的操作與寄送狀態，統一由 [Report-Delivery](https://github.com/StolasIn-cl/Report-Delivery) 維護。

## 專案分工

| 元件 | 負責工作 |
| --- | --- |
| Nightly-PR-Report | 讀取 PR 資料、產生與驗證報告、決定郵件內容與收件者 |
| Report-Delivery | 附件快照、寄送佇列、Chrome Outlook 操作、防重寄與寄件備份查證 |
| Codex 排程 | 串接「產生報告 → 提交寄送工作 → 寄送 → 同步結果」 |

## 執行時程

以下皆為**台灣時間（Asia/Taipei）**。

| 工作 | 執行時間 | 負責排程 |
| --- | --- | --- |
| 擷取前一天的資料 | 週二至週五 07:30；週六 19:30 | Windows `NightlyPR-Fetch`（兩組觸發時間） |
| 產生報告並寄送 | 週二至週五 09:00 | Codex `Nightly PR report` |
| 產生週五報告並寄送 | 週六 20:00 | Codex `Nightly PR report — Saturday` |

WER 由另一個專案每日 08:00 觸發。兩者共用寄送鎖，即使工作重疊，也不會同時操作 Outlook。以上是觸發時間，實際寄出時間取決於報告產生與寄送耗時。

週五統計日需通過 Full 發布檢查。`rebuild_status` 由相符的 Unit 與 Integration 發布狀態建立，檢查 Full 模式、台北日期、workflow run ID、attempt 與帶時區的發布時間。Fetch 固定 `data_commit`，再從這筆 commit 的歷史找到 Full 發布 commit；報告 preflight 再次檢查。缺失、日期錯誤或未發布時停止。已發布的測試失敗或 coverage 不完整仍可報告。

JSON 最外層的 `generated_at` 是 fetch 時間；`rebuild_status.publish.published_at` 才是 rebuild 發布時間。兩者不能互相替代。延遲重跑時明確指定原週五日期。

只更新既有 Windows Fetch 觸發時間可使用以下指令。

```powershell
powershell -ExecutionPolicy Bypass -File scripts/register_tasks.ps1 -FetchOnly
```

新安裝只註冊 `NightlyPR-Fetch`。舊機上的 `run_cleanup.bat` 供現有工作相容使用，只會留下退役紀錄。

## 環境與設定

需要 Python 3.11 以上、Node.js、Chrome、`playwright-core`、Git 與 GitHub CLI（`gh`）。Windows Fetch 工作使用執行帳號的 Git 與 `gh` 登入。Git 需要 Promeo Contents 讀取權，`gh` 需要 Pull requests 讀取權及測試作者查詢所用的 Contents 讀取權。新機可先執行 `gh auth login --hostname github.com`。

將三個專案放在同一層目錄：

```text
Desktop/
├─ Nightly-PR-Report/
├─ WER-Daily-Report/
└─ Report-Delivery/
```

| 設定檔 | 用途 |
| --- | --- |
| `recipients.json` | 正式收件者，使用 `recipients` 陣列 |
| `SKILL.md` | 可提交的報告產生流程範本 |
| `SKILL.local.md` | 依本機路徑產生的流程，不直接修改 |
| `../Report-Delivery/config.local.json` | 寄件帳號；必須與實際 Outlook 帳號一致 |

更新本機流程：

```powershell
python scripts/refresh_local_skill.py --repo-dir .
```

新機設定可參考 `scripts/configure_nightly_report_local.ps1`、`scripts/setup_nightly_report.py` 與 `scripts/register_tasks.ps1`。Codex 排程透過應用程式的自動化工具維護。

在新 runner，以 Windows Fetch 工作的帳號登入 GitHub CLI，並確認 Git 可讀取 Promeo。若使用 `gh` 作為 HTTPS Git 憑證來源，可在該帳號執行 `gh auth setup-git --hostname github.com`。以同一帳號開管理員 PowerShell，從專案根目錄執行 `powershell -NoProfile -ExecutionPolicy Bypass -File scripts/configure_nightly_report_local.ps1`，即可設定專案與註冊 Fetch。使用既有 runner 時，更新專案檔案後可沿用指向 `scripts/run_fetch.bat` 的 Windows 工作。

可先在該帳號下執行 `scripts\run_fetch.bat 2026-12-13 output\smoke\nightly-report-data.json` 驗證 Git、GitHub API 和日期處理。指定輸出路徑會保留正式排程的 JSON。

PDF 使用獨立的 Chrome 執行環境，不使用已登入郵件的瀏覽器設定檔。渲染器依序尋找 `PLAYWRIGHT_MODULE`、一般 Node.js 套件，以及本機 issue tracker skill 已安裝的 `playwright-core`；不依賴 WeasyPrint 或 GTK。

## 報告與寄送流程

排程開始時固定前一天為統計日。下列 `2026-11-09` 為範例，執行時請換成該次統計日。

1. 讀取 [SKILL.md](SKILL.md)，更新並依 `SKILL.local.md` 執行。
2. 驗證資料日期與完整性：

   ```powershell
   python scripts/prepare_delivery.py preflight --date 2026-11-09
   ```

3. 依專案流程產生 HTML。

   ```powershell
   python scripts/new_pr_report_html.py --data nightly-report-data.json --out nightly-report.html
   ```
4. 產生有日期的 PDF 與寄送清單（manifest），再提交共用佇列：

   ```powershell
   python scripts/prepare_delivery.py prepare --date 2026-11-09
   python scripts/prepare_delivery.py submit --date 2026-11-09
   ```

5. 排程依共用寄送 skill 操作 Chrome Outlook，核對收件者與附件、寄出並查證寄件備份。
6. 共用端確認 `sent` 後，才同步回本專案：

   ```powershell
   python scripts/prepare_delivery.py sync --date 2026-11-09
   ```

**產生報告不代表已寄送。** 延遲完成的工作依原統計日與附件快照同步，不讀取隔天覆寫的資料。零 PR 時沿用原本的一行通知，明確標示不附 PDF。

## 排程與 Coverage History

更新既有報告 runner 時，可使用 [排程交接與不寄送試跑手冊](RUNNER_UPDATE.md)。

兩個 Codex 排程都在報告專案根目錄執行，將 `<DATE>` 換成排程固定的台北統計日期。

- **週二至週五**依序執行 preflight 和 HTML 產生，再沿用既有 prepare、submit、sync 流程。HTML 會讀取本機的 coverage 歷史。
- **週六**沿用相同順序，在 preflight 通過後、產生 HTML 前多執行 coverage 歷史更新。有零筆 PR 或已有寄送紀錄時，一樣執行這個更新。

```powershell
python scripts/prepare_delivery.py preflight --date <DATE>
# 只有週六排程加上這一行。
python scripts/prepare_delivery.py update-coverage-history --date <DATE>
python scripts/new_pr_report_html.py --data nightly-report-data.json --out nightly-report.html
```

第一次更新會用該次 Full 的實際 coverage 建立專案根目錄的 `coverage-history.json`。同一天重跑會更新同一筆紀錄。未測得的指標會留空，測量不完整的數值會以空心點標示。歷史檔留在 runner 的報告專案內，搬機時可隨本機資料移轉。

## 新版 CI 資料來源

報告讀取 Promeo 的 `origin/data/ci-data-branch`，擷取時固定資料 commit。機器需要用 `gh` 查詢 GitHub 的 PR；本機缺少該次 checkout 歷史時，也用 `gh` 查測試檔作者。

| 報告內容 | 來源 |
| --- | --- |
| Unit、Integration、Both 總行覆蓋率 | 同次 Full 的 `evidence/dart-full/full-<run-id>-<attempt>/dart-total-coverage.json`。Both 為兩套測試覆蓋行的聯集 |
| C++ 總行覆蓋率 | 同次 Full 的 `evidence/cpp-full/<run-id>-<attempt>/cpp-total-coverage.json` |
| Full 失敗測試與 Integration 耗時 | 回溯到 `state/{unit,integration}-publish-state.json` 同時對應的 Full 發布 commit，讀該 commit 的 `timing/{unit,integration}-timing.json`。Integration 耗時表只列超過 60 秒的測試 |
| Full 測試作者 | 該 Full checkout 中最後修改測試檔的 Git 作者 |
| PR 結果與失敗測試 | GitHub：`pr-check.yml` 的 workflow run 清單（按台北時間的驗證完成日期；往前多讀 3 天建立的 run），加上各 PR 的 PR Validation comment 編輯歷史。一個 run/attempt 一列；被取消且沒有驗證結果的 run 列為 cancelled，細節顯示「—」。每筆查詢失敗重試 3 次，仍失敗的列細節顯示「—」，超過兩成的列失敗就停止。時間是 `PR Validation (Dart + C++)` job 的起訖差，不含排隊。PR 驗證不產生覆蓋率。CI 修改 comment 格式時要一起調整解析 |
| PR 作者與標題 | GitHub PR API |

`get_nightly_report_data.py` 用 `gh` 向 GitHub 查 run 清單，再逐一查各 PR 的標題、作者與 comment 歷史。run 清單查詢失敗、超過兩成的列查不到，或所有 comment 都解析不出結果時，擷取會回報錯誤並保留上次輸出。

Full 日期以兩套測試中較早的開始時間換算台北日期。週五報告需要當天的 Full 發布；其他日期使用統計日當天或之前最新的 Full。報告顯示該次 Full 的日期，缺少 coverage 時顯示 unavailable。

可在報告專案根目錄直接產生本機報告。以下以 2026-12-12 為範例。

```powershell
python scripts/get_nightly_report_data.py --date 2026-12-12 --out output/local/report.json
python scripts/new_pr_report_html.py --data output/local/report.json --out output/local/report.html
node scripts/render_report.cjs output/local/report.html output/local/report.pdf
```

預覽時可在擷取指令加上 `--preview-coverage` 並使用另一個輸出資料夾，以讀取標有 `synthetic` 的樣本。正式資料擷取會略過樣本，寄送前置檢查會拒絕預覽資料。

## 郵件與輸出檔案

正式主旨維持 `PR Daily Report — DATE (N PRs, F failed)`，內文包含通過、失敗、略過的統計與附件提示。WER 讀取本專案名單並加入 Elvis、去除重複地址，但不修改本專案的名單。

| 路徑 | 內容 |
| --- | --- |
| `nightly-report-data.json` | 原始報告資料 |
| `nightly-report.html` | 報告 HTML |
| `coverage-history.json` | 週六更新的 Unit、Integration、Both、C++ 趨勢資料 |
| `output/DATE/PR-Daily-Report-DATE.pdf` | 該統計日的 PDF |
| `output/DATE/delivery-manifest.json` | 郵件內容、收件者與附件資訊 |
| `output/DATE/delivery-receipt.json` | 已確認的寄送結果 |
| `run-status.json` | 最新的相容狀態紀錄 |
| `../Report-Delivery/state/` | 共用寄送狀態與不可變的附件快照 |

本機收件名單、憑證、報告產物與寄送狀態不應提交至 Git。測試信**只可寄給 `Stolas_In@cyberlink.com`**，使用共用模組的 `make_test.py` 建立獨立測試清單，不修改正式名單。

## 驗證與故障處理

```powershell
python -m unittest discover -s scripts/tests -v
```

| 問題 | 處理方式 |
| --- | --- |
| 資料擷取失敗、日期過期、報告驗證失敗 | 停止並回報，不寄舊報告 |
| PDF 產生失敗 | 檢查本機渲染器，不改附舊 PDF |
| 瀏覽器連線、選檔、附件上傳或寄送查證失敗 | 依共用 skill 排查；Luna 6 xhigh 無法解決時，委派 `gpt-6.1-sol` 分析並嘗試一次有根據的恢復 |
| 寄送結果不明 | 查證寄件備份，不直接重寄 |
| 已確認寄送過的日期 | 跳過，避免重複寄送 |

實際登入、工具審核或政策阻擋仍須遵守，並回報具體原因。

單次報告請參考 [ONE_OFF_REPORT.md](ONE_OFF_REPORT.md)。單次流程不安裝新排程；若使用共用寄送，仍須保留防重寄紀錄與附件快照。
