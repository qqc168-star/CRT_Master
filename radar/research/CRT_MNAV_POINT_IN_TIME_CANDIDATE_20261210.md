# CRT 稀釋 mNAV 候選修訂（#192，待最終驗收及批准）

2026-10-13 的公式保持唯一有效。稀釋 mNAV = 稀釋股數 × 美元股價 ÷（持有 BTC 數量 × BTC 美元價格）。本次只開放參考值。正式 V0.2 收據、歷史百分位、比較及資本決策的准入仍沿用原規則。

以上及下列研究狀態只記錄 d198ea6 的歷史驗收。#192 後續已撤銷保留 V0.2 限制的派工，現行修訂方案見正式語義修訂與 CURRENT_WIP_STATE。

## 資格與時點

- 計算以封包產生時間為可知截點。兩項公司數字逐欄選取，保留來源日期、披露時間、首次可見時間、擷取時間、範圍及雜湊。日期精度只用日末保守判斷是否可見。未知發布時間留空。公司長期未更新時仍可使用可驗的最近披露，無法據此推斷未披露的變化。
- 同一有效日若有較晚的公開更正，以已可見的新披露為準。同時衝突或僅有不同下載時間而無發布次序，均拒絕猜測。ObservationStore 分欄保存研究紀錄，來源倒退、原件遺失或損毀不以歷史值冒充當期。個股失效不封鎖另一家公司。
- 市場各取可驗的原始美元報價，延長盤取已結束分鐘的收價，休市標明上次正常盤報價。原始時鐘差異保留。封包中每家公司有獨立的 DISCLOSED_MNAV_REFERENCE，日報以 RESEARCH_ONLY 顯示可算結果。歷史長度不影響當期算術。
- 正式比較需要可相互比對的已完成價格區間、相同價格口徑、已准入的公司稀釋範圍及充分來源覆蓋。兩筆最後成交落在同一分鐘，仍不足以證明完整區間。參考結果不進入正式 CDF，沒有資本或交易權。原有正規化收據的 COMPLETE 檢查僅供其嚴格路徑使用。原件路徑直接重用候選計算器，無須自填 COMPLETE。

## 原件重播

使用既有日報的 --issuer-ct-archive，保留 sec-disclosures 和 shares-raw 原件。其下 market-raw 目錄對 MSTR、ASST、BTC-USD 各保存 SYMBOL.raw 原始回應和 SYMBOL.json 收據。收據包括 source_ref、raw_sha256、retrieval_time（實際擷取 UTC 毫秒）。支援的研究來源為 https://query1.finance.yahoo.com/v8/finance/chart/SYMBOL?interval=1m&range=1d，可附加 &includePrePost=true。保留每批獨立快照，在同一 ObservationStore 依序重播。此路徑只讀本地快照，未新增排程、來源登錄或網路抓取權限。雜湊證明保留內容一致，不能驗證擷取者身分。

## 2026-12-15 真實原件驗收

公司資料來自 [Strategy shares](https://www.strategy.com/shares) 及 [notes](https://www.strategy.com/notes)，以及 [Strive 12 月 14 日 8-K](https://www.sec.gov/Archives/edgar/data/1920406/000162828026078732/asst-20261214.htm)。另讀兩家公司 SEC submissions、MSTR 12 月 14 日及 ASST 至 12 月 15 日的近期 8-K，包括 12 月 7 日修正案。未完成全部附件、IR 及截點前全部事件審查。Strategy 12 月 13 日 ADSO 為千股精度，公開時刻未知。Strive 12 月 11 日 AFDS 未證明所有權證覆蓋。

|公司|稀釋股數|BTC|首批美元股價及 UTC|首批參考值|第二批美元股價及 UTC|第二批參考值|
|---|---:|---:|---|---:|---|---:|
|MSTR|469360000|853500|58.06 14:52:33|0.7047862330896968|57.667 14:58:08|0.7050272763767745|
|ASST|131658646|44310|8.331 14:52:28|0.5464149834903914|8.251 14:58:04|0.5450423299334167|

BTC 首批 45302.50 美元（14:52:22 UTC），第二批 44980.47 美元（14:58:03 UTC）。第二批後重送首批，兩家公司均顯示 SOURCE_REGRESSION 並留空，恢復第二批後結果一致。實測範圍為原件、CT 解析、ObservationStore、Evidence Pack、日報 JSON 及 Markdown。其他來源未執行，來源閘門標為 BLOCKED。盤外與故障情境另用離線測試。台灣 21:32 座標只用於歷史算術測試。

第二批封包雜湊為 078b018cbcc9cd29b25b834d92fc055d40499458ffb965d1b8f5b6c1b0cd9505。下表記錄第二批原件 SHA-256 以便對照。未把供應商原始內容提交到版本庫。

|原件|SHA-256|
|---|---|
|Strategy shares|1c525ff1a0b033aee30b0067e0a377b41b6e4dbb1a1e41cb92d646c8ae511063|
|Strategy notes|90a9aee6424525741f01f19b21a9f6d0f42dfbd656594d1f3f6117d59b19b306|
|Strive 8-K|71cbaf6f6ea91c5df5ee350de213a0ea05b9de1b76bd61ca542225752f1dd60e|
|MSTR|eba6865f27d26eb6d0cd9410ebc66bed5a11f0c43cdc2a9426c4987672a0bcc6|
|ASST|3b19a30376f4eb484bf1f25d99b07be377546c5511d887cd165b820a3a1c2330|
|BTC-USD|727285a5b579b78d06199371297dcf6975358d7ab7d9498a364a86022438f4d1|
