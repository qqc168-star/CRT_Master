# CRT mNAV 時間資格根治候選（未批准）
基準 main ff17202409f157c34dee2804022b3a74488d45db。修復目的：不再把公司低頻披露與同步市場價格混為同一原始時點。既有正式 V0.2 公式、嚴格時間判斷、正式歷史與下游皆保持不變。本 PR 是第一個可執行隔離候選，不是已完成正式資格。不得合併升格、部署或交易。
  
## 候選語義
以市場完整時間區間終點 t 為估值時點，股票與 BTC 同區間美元價格；公司股數、BTC 數量是截至 t 可知且經來源管線選定的披露值，保留各自原始有效、揭露、首次取得與擷取時間。不宣稱未披露的實際股數/持幣量沒有變動。發布日不能替代生效日；日期精度不得虛填盤中時間。任何市場來源選擇、日曆、時間粒度、價格語義和來源政策須由既有 registry/market intake 審查。

## 上游未閉合
- 現有 issuer_ratio_market_health_source.py 已有 parse_strategy_shares、_archived_strategy_shares、SEC issuer archive/hash/index 驗證及修正申報/衝突處理。重用，不另建爬蟲。仍須把原始日精度、可見時鐘及完整ADS0（ADSO）範圍獨立驗真；不得從 Ledger 報告日期補造有效時間。ASST 需證明傳統權證及後續新權證完整覆蓋。
- 由現有來源管線產生可驗真 issuer_selection：原始來源掃描範圍、SEC索引/修訂/取消/新公告、selected_facts、衝突及失敗；coverage COMPLETE 不得由呼叫者自行簽名，缺失拒絕。candidate 僅驗證已合格正規化收據形狀，和既有正式 builder 一樣不驗真原始 bytes。不能以「沒找到新公告」證明實際資產沒變；如來源不可及，仍 BLOCKED。不得無條件 forward-fill、虛構 TTL、把已知截點回填成同時點。
- 由既有市場 intake 取得同時點完整區間股票/BTC美元價格，禁止拼不同最後成交時刻。
- 正式升格需使用者及獨立紅隊裁決新的 disclosed-as-known 語義，接入 CT/compact projection/ObservationStore/Evidence Pack，且歷史分布不得混同原 V0.2。現有正式 validator 與正式 schema 不變。候選輸出只有 research_mnav，formal_action_critical_state BLOCKED，無交易權。
- 真實來源待驗：MSTR 最新官方 shares 原頁曾返回舊版，12/7 SEC原頁直接開啟受阻；ASST 12/4 股數130567252及 BTC43542，12/7 修正申報BTC44210.2。這是證據增量，不是正式對齊。SEC https://www.sec.gov/Archives/edgar/data/1920406/000162828026077537/asst-20261207.htm 與 https://www.sec.gov/Archives/edgar/data/1920406/000162828026077662/asst-20261207.htm 。不把聊天報價或公司歷史值冒充當次合格證據。

## 驗收
合成測試：兩公司分離時點但同步市場、舊正式契約仍拒絕、來源掃描缺失/過期/錯公司、修正替換、價源時間及口徑、事後可見性、稀釋範圍/來源雜湊。未取得真實合格收據之前不可宣稱修復完成。保留 2027/04/30 首次淨匯款 $1500 及半年週期，與本 PR 無關；不得影響資本配置。
