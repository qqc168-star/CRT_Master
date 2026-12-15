# CRT Active Baton（CRT 主動接力棒）

## #192 根因治理首例（2026-12-15，待使用者批准生效及合併）

開工前已撤銷「保留正式 V0.2 同時生效限制」的矛盾指令。正式契約曾把當期可算性、完整稀釋、歷史及資本資格綁在一起。重複研究無法解除正式阻擋。依 CRT_CORE_CONTRACT 的 Root Cause Governance，第一次失敗追至源頭，同因再現停止重做並重審假設。後續接手先查契約、授權與原目標，再沿正式路徑重現反例。原研究紀錄及程式可在 d198ea6 重播。V0.3 使用原公式，取代當期同時生效限制，維持交易權限 NONE。完整對照與限制見 CURRENT_WIP_STATE.md。


## 最初工作目標

在使用者不需要反覆手動「點燈」的情況下，讓 CRT 持續觀察市場。

當 BTC 或追蹤資產出現與資本決策相關的重大變化時，系統必須能：

`市場 → 自動蒐集 → 驗真 → 計算與比較 → Evidence Pack → 讀取最新資本狀態與三段計畫 → 偵測計畫偏離 → 喚醒 GPT → GPT 重新分析 → 主動通知使用者 → 使用者決定`

GPT（大廚）可以提出買入、賣出、續抱、等待、輪動或重新定價建議。

任何實際交易仍只由使用者決定與執行。

- External Action Authority（外部行動權限）: `NONE`
- Capital Decision Authority（資本決策權限）: `USER_ONLY`
- Production（正式生產）: `NOT_APPROVED`

## 固定進度

- 總驗收項目：`8`
- 已完成：`7`
- 進行中：`0`
- 完成率：`87.5%`
- 目前唯一進行中項目：`NONE`（#7 完成；Treasury 已部署，#8 未開始）
- 目前任務：`TREASURY_VALUATION_CONTEXT_DEPLOYED_STOP`

完成率只使用：

`已完成項目 / 8`

不得因新增研究想法自行增加分母。

新增、刪除或重定義這 8 項必須由使用者明確批准。

## 2026-10-11 七項工作接力排序

本排序經使用者重新決定。它不是新增七個正式驗收項目。
原八項實戰驗收仍為 7/8，原第八項尚未完成。
該次 `2026-10-11` 排序沒有修改正式六層權重、燈號、mNAV 語義或外部行動權限。
目前未限定 `mNAV` 以後續使用者批准的
`radar/RELEASE/CRT_DILUTED_MNAV_SEMANTIC_REVISION_20261013.md` 為準：
`(diluted_shares * equity_price_usd) / (btc_holdings * btc_price_usd)`。
舊封印、歷史驗收及舊版資料原樣保留；未知或不同分母值不能混入新正式歷史分布。
此項語義修訂不改 Q1～Q7 排序，也不宣告任何 Q 項或原第八項完成。

### Q1 BTC 正式季節恢復｜最高優先

目標：恢復 BTC 大週期及季節轉換的合格判斷，
為四檔資產配置建立戰略基準。
同時恢復研究性獨立市場裁決：先以 L0～L6、季節預警及既有證據裁決，
再比較前行者假說；研究判斷不得升格正式季節。閱讀輸出沿用分析準則四表。

既有資產：
radar/FORMAL_SOURCES/CRT-BTC-001_V1.0/
radar/research/CRT_BTC_SEASON_FORMAL_SOURCE_RECOVERY_V0.1.md
radar/CONFIG/BTC_SEASON_FORMAL_INPUT_ENVELOPE_CANDIDATE_V0.1.json
radar/src/crt_radar/btc_season_semantic_mapping.py

現況：正式季節 BLOCKED/null；
12 類來源 0/12 完成正式綁定；
14 項語義要求仍需閉合。

驗收：正式來源、規則、觀測時間、反證及季節轉換
均可驗證；研究候選不得冒充正式季節。
未經使用者批准不得變更正式模型權限。

研究接線補充：沿用 GO4 封存與 Source Gate 讀取器，將真實市場時間、
實際首次取得、CRT 記錄及判斷形成時間分開。控制權轉移候選的參考
在既有 ObservationStore 內凍結；後續事件依底層來源及不重疊時間窗口
核驗，不能靠換 ID、重下載或外部順序旗標升級。
警報開始與撤回保留為不可覆寫研究歷史，最終 NO_TRANSITION 不抹除錯報。
介面及限制見 `radar/research/CRT_CONTROL_TRANSFER_OBSERVED_REPLAY_V0.1.md`。
這是研究事件接線，沒有完成 Q1 正式季節、12 類來源或 14 項語義要求；
缺乏已分類候選與真正後續資料時維持待分析／待確認，原 7/8 不變。

### Q2 四檔真實日價接入每日循環

目標：MSTR、ASST、STRC、SATA 真實日價
進入當次證據包與資本分析。

沿用 PR #143：
radar/src/crt_radar/ibkr_market_health_sources.py
radar/src/crt_radar/daily_evidence_runner.py
radar/scripts/windows/run_observation_history_windows.ps1

驗收：真實來源、時間、日價及當次投影一致。
不得把合成測試或盤後價格冒充可成交行情。

### Q3 MSTR／ASST 經濟價值閉合

量化交付接線：既有 `common_equity_health.quantitative_inspection` 提供逐格數值、
來源、四鐘、口徑、資格及可比較差額，並保留一張觀測圖的可繪製資料；
重用 CT、剩餘價值與正式 mNAV 驗證，不新增健康分數或固定配置。
期末回收追平情境須保留兩家公司期末 price/residual（股價／剩餘資產）倍數，
不得混為自身保本或正式 mNAV。缺資料只封鎖受影響主張，未執行保持 `NOT_RUN`。
本交付不等於 Q3 全項、Q5 投資因果、Q0 360° 或原第八項完成；Q1～Q7 排序與 7/8 不變。

目標：評估普通股股東的真實經濟價值，
不是只列 BTC 增長或稀釋百分比。

沿用：
radar/src/crt_radar/treasury_company_ct.py
radar/src/crt_radar/diluted_equity_mnav.py
radar/src/crt_radar/company_health.py
radar/src/crt_radar/portfolio_allocation_context.py

驗收：每股 BTC、稀釋股數、融資、優先請求權、
剩餘價值、正式估值與替代投資均可比較。
研究 mNAV 不得冒充正式 mNAV。

### Q4 STRC／SATA 雙釵滾金閉合

目標：比較收益、資本損益、發行人風險、
交易摩擦及輪動後的資本購買力。

沿用：
radar/src/crt_radar/asset_strategy_delta.py
radar/src/crt_radar/dual_hairpin_operational_orchestrator.py
radar/research/CRT_DUAL_HAIRPIN_CAPITAL_ROTATION_MENTAL_MODEL_V0.1.md

驗收：可計算有根據的輪動或不輪動決策；
未入帳配息不算可用現金；
高配息不自動代表較低風險。

### Q5 投資推理與決策品質驗證

目標：防止正確數字支撐錯誤交易結論。
四表驗收須同時檢查因果鏈、反證、配置理由及既有驗證器接受的實際數量。
Fixed/Growth 與 MSTR/ASST 桶內的兩種 65/35 口徑不得混淆；缺資料不湊比例或股數。

沿用：
radar/src/crt_radar/capital_decision_closure.py
radar/tests/test_capital_decision_semantics.py
radar/tests/test_two_layer_reasoning_replay.py

參謀長五項建議全部納入：
一、每項動作必須有經濟推理與替代方案。
二、價格與股數須有可重算的依據。
三、買進、賣出、續抱、等待、輪動分別驗證。
四、四檔真實日價接線由 Q2 完成。
五、季節資格不足不得抹除已合格的現金事實。

固定事故反例：
MSTR 研究 mNAV 1.05；
ASST 股數增幅 2.92%、每股 BTC 增幅 4.24%；
SATA 優先股增加約 131 萬股；
沒有推導的 ASST 減碼 39 股；
四檔無理由一律 HOLD。

驗收：任意股數及虛假經濟推論不得取得完整合格結論；
真正有證據的買進、賣出、續抱及輪動仍須能通過。
技術驗證不得冒充因果推理已獲證明。

### Q6 原第八項完整實戰驗收

沿用既有 CRT_ACTIVE_BATON 的第八項定義。
不增加第九項、不倒填歷史完成率。
真實事件、證據、模型判斷、通知及權限邊界
必須按原契約驗收。
未獲正式外部行動批准不得擅自傳送或交易。

### Q7 投資決策增量價值驗證

目標：檢驗 CRT 是否比簡單持有或固定配置，
更能守住資本並增加取得第一顆 BTC 的能力。

使用相同起始資本、持倉、現金需求及無槓桿限制。
比較淨收益、回撤、交易成本、機會成本及 BTC 購買力。
前瞻資料應事前固定規則並持續保存。
保存原始事前判斷、來源可見時間與雜湊，檢驗 BTC 購買力增量；
事後整理的七篇研究及雷達回放不得倒填為事前預測或超額價值證明。
參謀長提議的 180 天不是已批准的正式門檻。

### 跨聊天室接力規則

每次先讀當前 GitHub main，再讀本接力棒。
每次只執行一個已確認的工作。
完成一項後，記錄實際測試、阻塞、提交及下一項。
不因換聊天室而重新施工或重新認證舊成果。

本排程僅改變施工優先順序：
Q1 -> Q2 -> Q3 -> Q4 -> Q5 -> Q6 -> Q7

目前所有 Q 項均未因排程記錄而被宣告完成。

正式鎖：
六層權重 20/20/17/25/13/5
燈號 -60/-35/35/60
mNAV = Diluted mNAV（稀釋後資產淨值倍數），版本 CRT_DILUTED_MNAV_BTC_MARKET_VALUE_V1
Production = NOT_APPROVED
External Action Authority = NONE
Capital Decision Authority = USER_ONLY

## 三大關／八個驗收項目

### 第一關：Live Radar（實戰雷達）

- [x] **#1 Windows 背景排程心跳驗證**
  - `CRT-Observation-History` 已找到。
  - 狀態為可執行。
  - 最近一次執行完成。
  - `LastTaskResult = 0`。
  - 此項只證明 Windows 排程有執行，不代表完整市場資料鏈已驗收。

- [x] **#2 真正值班 Runtime（執行環境）驗證 — COMPLETE WITH FINDINGS**
  - 從 Windows Scheduled Task（Windows 排程工作）的實際 Action（動作）取得真正 `RepoRoot` 與 `RuntimeRoot`。
  - 驗證真正值班程式的 Git HEAD。
  - 驗證 `evidence/latest.json` 新鮮度與狀態。
  - 驗證 `wake/latest.json` 新鮮度與狀態。
  - 驗證 `notifications/latest.json` 新鮮度與狀態。
  - 驗證 `observations.sqlite3` 持續增加。
  - 驗證最新 BTC 觀測價格與時間戳確實反映實際市場。

- [x] **#3 Runtime（執行環境）對齊與新鮮循環驗收 — COMPLETE**
  - 只有 #2 證明版本漂移、資料過期或執行失敗時才施工。
  - 修復後至少完成一個新的真實 observation cycle（觀測循環）。
  - 不得為了追求 PASS（通過）而放寬資料品質或 freshness（新鮮度）政策。

### 第二關：Capital State（資本狀態）

- [x] **#4 建立 Capital State SSOT（資本狀態唯一真實來源） — COMPLETE**
  - 完整追蹤持倉。
  - 可用現金。
  - 資產角色。
  - 三段式資本計畫。
  - 每一段的預算、狀態與有效條件。

- [x] **#5 建立使用者確認的 Execution Update（成交更新） — COMPLETE**
  - 只有使用者明確確認成交，機器才可把該段標記為已執行。
  - 不得因價格觸及、掛單存在或模型推測而自行認定成交。

- [x] **#6 建立 Plan Drift / Price Escape（計畫偏離／價格逃逸）偵測 — COMPLETE**
  - 市場價格脫離原進場區時不得沉默。
  - 必須判斷原計畫是否仍有效。
  - 必須要求重新驗收市場結構。
  - 必須能提出維持原價、暫停、重新定價、保留後續資金或撤退等建議。
  - 不得自動下單。

### 第三關：GPT Wake（GPT 喚醒）

- [x] **#7 Evidence / Wake → GPT（證據／喚醒 → GPT）主動交接 — COMPLETE**
  - 合格重大異動必須能觸發 GPT 重新分析。
  - GPT 分析必須使用最新市場證據與最新 Capital State（資本狀態）。
  - 相同狀態不得重複通知轟炸。
  - 不得執行交易。

- [ ] **#8 End-to-End Live Acceptance（端到端實戰驗收）**
  - 真實市場變化被偵測。
  - 證據完成驗真。
  - 最新 Capital State 被載入。
  - 未完成三段計畫被重新檢查。
  - 若計畫已偏離，產生重新定價或等待判斷。
  - GPT 產生分析與資本建議。
  - 使用者收到一次主動通知。
  - 沒有重複通知風暴。
  - 沒有外部交易或資金操作。

## #2 驗收結果

`AUDIT_COMPLETE_REPAIR_REQUIRED`

已驗證：

- Windows Scheduled Task（Windows 排程工作）持續正常執行。
- Observation DB（觀測資料庫）持續增加。
- 最新 BTC 觀測可正常寫入。
- `2026-08-22 21:13 +08:00` 最新 BTC 觀測約為 `77235.01`。
- 真正值班 Runtime（執行環境）的 Git HEAD 與 current GitHub main（目前主分支）不同。

因此：

- #2：`COMPLETE WITH FINDINGS`
- 問題移交 #3。
- 不把版本漂移誤判成資料蒐集完全失效。

## #3 驗收結果

`RUNTIME_ALIGNMENT_AND_FRESH_CYCLE_PASS`

已驗證：

- 真正值班 Runtime（執行環境）舊 Git HEAD：
  `018c263d60d660804504f3c4683ac679daf4f466`
- 對齊後 Git HEAD：
  `8ae27142bf63dd491aa9a729860912c211fa69a2`
- Runtime working tree（執行環境工作樹）乾淨。
- Observation DB（觀測資料庫）原地保留並在新循環後繼續前進。
- Evidence Pack（證據包）在新循環後刷新。
- Wake（喚醒訊號）存在。
- Notice（通知檔）存在。
- Windows Scheduled Task（Windows 排程工作）設定未修改。
- stash（暫存修改）未碰。
- `reset`（重設）未使用。

因此第一關 Live Radar（實戰雷達）三項全部完成。

## #4 驗收結果

`CAPITAL_STATE_LIVE_ACCEPTANCE_PASS`

已驗證：

- 真正值班 Runtime（執行環境）已對齊 current GitHub main（目前主分支）。
- 使用者確認的 holdings（持倉）已由 local-only Capital State（僅本機資本狀態）驗證。
- 使用者確認的 capital policy（資本政策）已驗證。
- 三段式 Capital Plan（資本計畫）已存在且符合契約。
- 目前計畫可明確表達 `WAIT`（等待），不需要捏造買入或賣出價格。
- 三段狀態與 validity conditions（有效條件）已通過契約驗證。
- 新的真實 observation cycle（觀測循環）已完成。
- Evidence Pack（證據包）已刷新並成功載入最新 Capital State（資本狀態）與三段式計畫。
- 實際私人持倉、現金與計畫金額仍只存在 local-only private profile（僅本機私人設定），不寫入 Git 狀態檔。
- External Action Authority（外部行動權限）維持 `NONE`。
- Scheduled Task（排程工作）設定未修改。
- stash（暫存修改）未碰。

因此：

- #4：`COMPLETE`
- Capital State SSOT（資本狀態唯一真實來源）已具備實戰可讀能力。
- 工作移交 #5 Execution Update（成交更新）。

## #5 驗收結果

`EXECUTION_UPDATE_LIVE_ACCEPTANCE_PASS`

已驗證：

- 真正值班 Runtime（執行環境）已對齊 current GitHub main（目前主分支）。
- Execution Update（成交更新）只接受使用者明確確認的成交。
- `WAIT`（等待）計畫不得被自行標記成交。
- stale state（過期狀態）會 fail-closed（失敗關閉）。
- duplicate update（重複更新）會被阻擋。
- 成交更新可可靠更新 Capital State（資本狀態）。
- 成交更新可更新對應 tranche（批次）狀態。
- pre-execution backup（成交前備份）可建立。
- 更新後的 Capital State（資本狀態）可被 Evidence Pack（證據包）重新載入。
- 使用隔離 synthetic fixture（合成測試資料）完成端到端驗收。
- 真實 private portfolio（私人投資組合）未被測試修改。
- 真實 Evidence Pack（證據包）未被測試修改。
- Windows Scheduled Task（Windows 排程工作）設定未修改。
- External Action Authority（外部行動權限）維持 `NONE`。
- stash（暫存修改）未碰。

因此：

- #5：`COMPLETE`
- Execution Update（成交更新）已具備實戰可用能力。
- 工作移交 #6 Plan Drift / Price Escape（計畫偏離／價格逃逸）。

## #6 驗收結果

`PLAN_DRIFT_PRICE_ESCAPE_LIVE_ACCEPTANCE_PASS`

已驗證：

- PR #48（合併請求48）已合併至 current GitHub main（目前主分支）。
- merged main SHA（合併後主分支提交）：
  `927be1ec950b67db9d640de249fda153e026d758`
- 真正值班 Runtime（執行環境）已對齊上述 current main（目前主分支）。
- 新的真實 observation cycle（觀測循環）已完成。
- Evidence Pack（證據包）已刷新。
- Plan Drift（計畫偏離）已正式寫入 Evidence Pack（證據包），並納入 `evidence_pack_hash`。
- 真實 Capital Plan（資本計畫）：
  `ATTACK_CAPITAL_WAIT`
- 真實 Plan Drift（計畫偏離）結果：
  `STABLE`
- pending tranches（待執行批次）：`3`
- satisfied conditions（成立條件）：`3`
- violated conditions（違反條件）：`0`
- blocked conditions（阻塞條件）：`0`
- `reanalysis_required = false`
- 條件來源正確解析至 Capital State（資本狀態）。
- 未綁定或多重來源條件採 fail-closed（失敗關閉）。
- 條件真正被違反時才形成 `REANALYSIS_REQUIRED`（需要重新分析）。
- 不把價格觸及自行視為成交。
- 不自動修改 Capital State（資本狀態）。
- 不自動修改 tranche（批次）。
- 不自動下單。
- 真實 private portfolio（私人投資組合）hash（雜湊值）未變。
- Windows Scheduled Task（Windows 排程工作）設定未修改。
- Runtime working tree（執行環境工作樹）乾淨。
- stash（暫存修改）未碰。
- External Action Authority（外部行動權限）維持 `NONE`。

因此：

- #6：`COMPLETE`
- Live Action Loop（實戰行動迴圈）完成度：`6 / 8 = 75%`
- 工作正式移交 #7 GPT Wake（GPT 喚醒）。

## #7 驗收結果

`UNATTENDED_GPT_TRANSPORT_LIVE_ACCEPTANCE_PASS`

- 驗收時間：`2026-09-22`（Asia/Taipei）。
- 驗收程式／Runtime main SHA：`7e79f81c38579615a9705b8f1b3453f5cfcae938`。
- Payload closure PR #106 / #107 已合併，CI PASS；完整離線回歸 `816 tests PASS`。
- 使用者已明確批准唯一目的地 `https://api.openai.com/v1/responses`、模型 `gpt-5.6-luna`、最小化資料範圍及最多一次真實請求；先前外送審批阻塞已解除。
- 真實 Evidence hash：`6d045c6e5ca1af56f70957da59de1080b94de6e91247be6d063205a09b46a722`。
- Event ID：`05ba248c6ccada435c443598953fb02e8345ce5e67e1510b00b1f37ef0dd0c62`。
- 真實市場鏈：`Evidence → REANALYSIS_REQUESTED → GPT_HANDOFF_READY → new outbox → PENDING`。
- 原始事件大小：`24,480 → 15,323 bytes`（同一來源的離線對照）。
- 本次新鮮真實請求：`15,605 UTF-8 bytes < 16,384 bytes`；上限未調高。
- 隱私／權限／request envelope 驗證全部通過；`store=false`、`background=false`、無 tools、`max_output_tokens=1800`。
- 完整送達鏈：`PENDING → CLAIMED → generation_attempts=1 → provider completed response → DELIVERED → durable Delivery Receipt`。
- Provider response：`status=completed`、`model=gpt-5.6-luna`；真實 provider request 共 `1` 次。
- Request hash：`e39cbd656d0327d20bd5a679c695ad7a9f4a2cdca1e7f2c3c7f6e97fa451b9fc`。
- Response hash：`1ab6efdbc74ff9869a38c9a9f957779ecdfcbf8d2ef0a2f7c37662ca49720300`。
- Receipt hash：`3c3c29a492e7a3cf59a2650bebf97c484383dc36cba78994948371f66f368a8b`。
- 持久化 response / request / receipt 已重新讀取並重算驗證一致。
- 同事件 replay：`ALREADY_DELIVERED`、`transport_performed=false`、`notification_eligible=false`；未再次呼叫 provider。
- 本機驗收報告 ID：`976536dab5724033847cfcd25e88d87b`；對應原始 Evidence / Wake / Handoff 已於本機保留，私人內容不寫入 Git。
- PR #105 既有單次 acceptance override：`0.1`；production percentile `95`，`persistent_configuration_changed=false`。
- 驗收後普通 cycle 已以 transport disabled 執行；確認 production percentile `95`，無 acceptance override 殘留，沒有新增 provider request。
- 原始 context hash、omitted_detail、事件血統、Capital State、Plan Drift、分析契約、六層最新 value / timestamp / quality、缺失／阻塞證據及正式鎖均保留。壓縮不是不存在；無任意位元組截斷。
- 既有 stash 未碰，未修改持倉、Capital State、Wake 90/95 policy、六層權重、燈號閾值、mNAV 語義、Production approval 或 External Action Authority。

因此：

- **#7 = COMPLETE**
- **7 / 8 = 87.5%**
- 本次單次 provider request 授權已使用完畢，不延伸為後續持續外送授權。

## 目前已知阻塞

#7 無剩餘阻塞。#8 未開始、未宣告完成。

Treasury 部署後 fresh cycle 已產生 MSTR / ASST 情境與 hash-bound GPT 精簡投影。
本輪來源閘門另有 `LIQUIDATION_AGGREGATES_INVALID`：24H 覆蓋率約 87.35%，
低於既有 95% 品質要求，因此整包維持 BLOCKED；未放寬政策。
Treasury 的官方 mNAV、歷史百分位／5W、優先股淨募集證據不足者亦維持 claim-scoped BLOCKED。
此處只記錄驗證結果，不把資料缺口改標為完整實戰驗收。

## 下一個唯一有效動作

2026-10-11 使用者已核准新的施工排序；下一項為 Q1 BTC 正式季節判讀恢復。原 #8 保留定義，依新排序列為 Q6。
本 Work 到 Treasury 部署與新循環驗證即停止，不自動開始 #8。

## 暫緩工作

2026-10-11 使用者核准的七項工作排序優先於以下舊暫緩規則；非七項範圍的新工作仍不主動推進：

- 正式季節路由器恢復已改列 Q1，非暫緩項
- 正式季節來源綁定已改列 Q1，非暫緩項
- 20-run maturity（20 次成熟度）
- 新指標
- 新 Overlay（覆蓋分析）
- 新 Dashboard（儀表板）
- 新流程型治理結構

## 防迷航規則

新的 CRT 工程聊天室開始時：

1. 先讀 GitHub current `main`。
2. 再讀本檔。
3. 先報告：最初工作目標、總項目數、已完成數、完成率、目前唯一工作、阻塞與下一刀。
4. 不得依聊天室記憶自行跳過未完成項目。
5. 每次只推進目前唯一進行中項目。
6. 只有驗收項目狀態、真實阻塞或下一個有效動作改變時，才更新本 Baton。
7. 普通 Git HEAD 移動本身不代表 Baton 過期。

## 正式鎖

本 Baton 不是新的正式模型，也不具有投資門檻權限。

以下維持不變：

- 六層權重：`20 / 20 / 17 / 25 / 13 / 5`
- 燈號閾值：`-60 / -35 / 35 / 60`
- 未加限定的 `mNAV`：`Diluted mNAV`（稀釋後資產淨值倍數），依 `radar/RELEASE/CRT_DILUTED_MNAV_SEMANTIC_REVISION_20261013.md`；分母只採合格 BTC（比特幣）持幣市值。
- Production approval（正式生產批准）：不變
- External Action Authority（外部行動權限）：`NONE`
- 使用者保有最終資本決定權

## Local Live Runtime completion

#7 remains COMPLETE
7 / 8 = 87.5%
Local Live Runtime deployed and accepted
歷史舊排序（2026-10-11 已由 Q1 至 Q7 取代）：
#8 End-to-End Live Acceptance

## Treasury Valuation Context V0.1 部署記錄

- 實作 PR #109，CI PASS；合併 SHA `5ae2339a4ab9a4ae192494dd70e2a6c0c10cfc43`。
- 重用 Treasury Company CT / diluted mNAV，沒有第二套引擎或 issuer fact store。
- 完整離線回歸 850 PASS；正式鎖、Battle Map 第一屏與 Wake 90/95 不變。
- Evidence Runtime 與 Local Live Runtime 已部署；manifest clean，部署檔案 hash 全部一致。
- Local Live Runtime 回到 RECEIVING；既有 #7 durable receipt hash 已重算一致。
- fresh real cycle exit 0；本輪 NO_WAKE / NO_HANDOFF，正式 percentile 95，無 override。
- 本輪精簡投影離線 request-envelope 驗證為 15,059 bytes；#7 大型市場情境離線對照為 16,305 bytes。
- 沒有新增 outbox delivery 或 provider request；投影驗證不宣稱真實 GPT 送達。
- Treasury integration PASS；整包保留上述 L4 來源阻塞，不能宣稱全證據 READY。
- 詳見 `docs/TREASURY_VALUATION_CONTEXT_ACCEPTANCE_V0.1.json`。
- Treasury 不是第 9 項；維持 **#7 COMPLETE，7 / 8 = 87.5%**。
- stash untouched；#8 未開始；本 Work 停止。
