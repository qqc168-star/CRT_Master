# CRT Radar Current Formal State

## #192 根因治理首例（2026-12-15，待使用者批准生效及合併）

開工前已撤銷「保留正式 V0.2 同時生效限制」的矛盾指令。正式契約曾把當期可算性、完整稀釋、歷史及資本資格綁在一起。重複研究無法解除正式阻擋。依 CRT_CORE_CONTRACT 的 Root Cause Governance，第一次失敗追至源頭，同因再現停止重做並重審假設。後續接手先查契約、授權與原目標，再沿正式路徑重現反例。原研究紀錄及程式可在 d198ea6 重播。V0.3 使用原公式，取代當期同時生效限制，維持交易權限 NONE。

### 修訂前後與日常入口驗收

在同步 main b005128 後用相同公司原件和股價 57.67、8.327、BTC 45185.80 美元重現。修訂前 ASST 當期欄位 BLOCKED，兩家只有研究參考。修訂後正式計算器及驗證器得到 MSTR 0.701860053950051、ASST 0.5475631627327566。日期未補時刻，價格各保留成交時間。

再以同一 ObservationStore 執行兩次 `python -m crt_radar.daily_evidence_runner --issuer-ct-archive DIR --capture-mnav-quotes --observation-db DB --output PACK --source-gate-output GATE --quantitative-report-output REPORT.json`，每批使用獨立輸出。逐筆核對正式 V0.3、Evidence Pack、日報 JSON、Markdown 與本地 GPT 市場投影。下表為 2026-12-15 UTC，價格為美元。

| 截點 | MSTR 股價與成交時間 | ASST 股價與成交時間 | BTC 價格與成交時間 | MSTR mNAV | ASST mNAV |
|---|---|---|---|---|---|
| 15:58:50.211 | 57.35 15:58:35 | 8.25 15:58:27 | 45054.20 15:58:33 | 0.7000042703236635 | 0.5440844330286465 |
| 15:59:18.073 | 57.33 15:58:53 | 8.245 15:59:06 | 45033.08 15:59:03 | 0.7000883332687086 | 0.5440096996220258 |

兩批均為 FORMAL_CURRENT_VALUATION。Strategy shares 與 notes 的 12 月 13 日 ADSO 469360000 股為千股精度，發布時刻未知，持有 853500 BTC。Strive 12 月 14 日 SEC 8-K（0001628280-26-078732）披露 12 月 11 日 AFDS 131658646 股及 44310 BTC，未證明所有權證覆蓋。未完成全部 SEC 附件及 IR 審查，本地雜湊不證明擷取者身分。完整比較、歷史百分位及資本資格均未授予。重送首批兩家公司均 SOURCE_REGRESSION 且留空，恢復第二批結果一致。兩次整包受 LIQUIDATION_AGGREGATOR_REQUIRED 與 MACRO_CONTEXT_INVALID 阻擋。未部署、外送、交易或變更資本配置。

### 實戰收據 SHA-256

| 項目 | 第一批 | 第二批 |
|---|---|---|
| Evidence Pack | `a1a5ed5926ab06abf8eabd995a1ff9439ba322ba2c87d1acc483e5e204df2516` | `8438965e9ee2d27d86ca77ad5ec47561519e1ee77978dcc46d9e8f0391658e56` |
| 日報 | `6e1e58ca1130404880444b0c6be5a0402f3e5df36a6ebc8e89d831adbc231366` | `a7551cf1862c63ac0fbb94c771d7685fc50d253efde1d80a2503aca0808dd453` |
| MSTR 披露 | `ae9a0630bc197999a535390ca6cd90adf4cd5a82ce8a8c9a4986011e8ef7604e` | `ae9a0630bc197999a535390ca6cd90adf4cd5a82ce8a8c9a4986011e8ef7604e` |
| notes | `90a9aee6424525741f01f19b21a9f6d0f42dfbd656594d1f3f6117d59b19b306` | `90a9aee6424525741f01f19b21a9f6d0f42dfbd656594d1f3f6117d59b19b306` |
| MSTR 股價 | `9332e9e95be829ed60cd6bca4c202a8dbc1fde13cbe01e572ca4cfea93af4515` | `f8db049721e4137969542d9c018f7fd2359a7e4c8ec526a11f7af334502bfbfa` |
| BTC-USD | `8d3ac5f2f8f4404f59b28b6f1f55c5c120fad8dc06aa9e7c8edaaba12a8b6e39` | `4a5bf9fc89b58ae4562fbf2e3cad48a3d0ddac93cdf329f02362b8e6568a4405` |
| ASST 披露 | `71cbaf6f6ea91c5df5ee350de213a0ea05b9de1b76bd61ca542225752f1dd60e` | `71cbaf6f6ea91c5df5ee350de213a0ea05b9de1b76bd61ca542225752f1dd60e` |
| ASST 股價 | `4c8e5ee2e97b5feb21009dcb09ac356e773e66d00b9e34661eec858f87bf26b9` | `feb860e5d60491b776927e0bf71c96209b926a6b5f1697226016b39a07de8f5a` |


- Formal SSOT: `CRT V1.10`
- State reconciliation lineage: `PR #36`
- Reconciliation basis main SHA: `1426b56a7877d3c6357f76b9ecdda632ff1e50a3`
- Reconciliation merge SHA: `e3aadc64f39b709fc9a5d1cf3ff31136c7cabc14`
- Snapshot freshness rule: semantic state change, not ordinary repository HEAD movement
- Formal seal approval: `2026-08-05 19:09 +08:00`
- 24-hour Live Shadow Gate: `PASS`
- P1-01 technical post-live review: `PASS`
- Live evidence archive: `PASS`
- Last verified full regression: `366/366 PASS`
- Production: `NOT_APPROVED`
- BTC Season output: `BLOCKED / null`
- Formal BTC Season input bindings: `0 / 12`, `UNBOUND_BLOCKED`
- Post-seal maturity observation: `0 / 20 qualified`
- Qualified-run blocker: `BTC_SEASON_ROUTER_NOT_VERIFIED`
- External action authority: `NONE`
- Parallel automation stash: `PRESERVED / NOT_APPLIED`

## Active objective（目前主動目標）

- Active Baton（主動接力棒）: `radar/STATUS/CRT_ACTIVE_BATON.md`
- Mission（任務）: `CRT Live Action Loop V0.1`
- Progress（進度）: see `radar/STATUS/CRT_ACTIVE_BATON.md`
- Active item（目前唯一進行中項目）: see `radar/STATUS/CRT_ACTIVE_BATON.md`
- Priority（優先順序）: `依 CRT_ACTIVE_BATON.md 的 2026-10-11 七項新排序 Q1 -> Q7`
- BTC 正式季節恢復已獲使用者重新排序批准，列為 Q1；原第八項端到端驗收保留原定義並列為 Q6。
## Current engineering distinction

Engineering sources now exist across `AS-L1` through `AS-L6`.
This does not constitute complete formal BTC Season source authority.

The current formal input envelope remains fail-closed until all required
formal source, transform, freshness, window and clock bindings are recovered
and approved under the existing governance boundary.

## Preserved locks

- Six-layer weights: `20 / 20 / 17 / 25 / 13 / 5`
- Light thresholds: `-60 / -35 / 35 / 60`
- Unqualified `mNAV`: `Diluted mNAV`（稀釋後資產淨值倍數）; see the current semantic revision below
- Q4: `2026 Q4`
- Production approval: unchanged
- External action authority: `NONE`
- Constitution and governance boundaries: unchanged

## Current mNAV semantic revision（目前資產淨值倍數語義修訂）

The later explicit user approval on `2026-10-13` supersedes only the current
mNAV interpretation of the preserved `2026-08-05` seal. The original seal and
the reconciliation/test snapshots above remain historical records, not newly
performed validation. Current authority is
`radar/RELEASE/CRT_DILUTED_MNAV_SEMANTIC_REVISION_20261013.md`:
`(diluted_shares * equity_price_usd) / (btc_holdings * btc_price_usd)`.
Current formula version: `CRT_DILUTED_MNAV_BTC_MARKET_VALUE_V1`.
Legacy unknown/different-denominator values remain labeled research evidence;
they do not enter the current formal historical distribution. No formal Season,
production, external action, allocation or capital-execution approval is added.
