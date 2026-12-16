from __future__ import annotations

import unittest
from pathlib import Path


class GptAnalysisDoctrineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.root = Path(__file__).resolve().parents[2]
        cls.doctrine_path = cls.root / "CRT_GPT_ANALYSIS_DOCTRINE_V0.1.md"
        cls.readme_path = cls.root / "README.md"
        cls.doctrine = cls.doctrine_path.read_text(encoding="utf-8")
        cls.readme = cls.readme_path.read_text(encoding="utf-8")
        cls.core = (cls.root / "CRT_CORE_CONTRACT.md").read_text(encoding="utf-8")

    def core_lock(self, heading: str) -> str:
        return self.core.split(f"### {heading}\n", 1)[1].split("\n##", 1)[0]

    def test_core_decision_closure_reaches_user_capital_decision(self) -> None:
        lock = self.core_lock("Decision Closure Lock")
        self.assertIn("CRT terminates in capital decision support, not Radar / Evidence alone", lock)
        self.assertIn(
            "World -> Radar -> Evidence -> Causal Analysis -> Season / Regime -> "
            "Asset / Issuer Health -> Valuation -> Capital Posture -> Portfolio Translation -> "
            "Investment Recommendation -> User Capital Decision", lock
        )
        for required in (
            "BUY / SELL / HOLD / WAIT / ROTATE", "When evidence permits",
            "exact price / condition", "quantity / capital amount", "attack line",
            "first defense", "invalidation", "harvest", "supporting evidence",
            "contradiction / uncertainty", "what changes the view",
            "claim-scoped fail-closed", "User remains Capital Decision Authority",
            "no machine execution authority",
        ):
            with self.subTest(required=required):
                self.assertIn(required, lock)

    def test_source_work_requires_decision_linkage_without_unlocking_sources(self) -> None:
        lock = self.core_lock("Source Decision-Linkage Lock")
        for required in (
            "No source work without decision linkage.", "existing downstream contract",
            "scraper", "API integration", "source adapter", "anti-bot workaround",
            "redirect / cookie / transport workaround",
            "does not automatically become a daily runtime dependency",
            "mature integrated source", "reliability", "provenance", "freshness",
            "maintenance burden", "decision value", "does not override existing formal source locks",
            "deferred until the complete CRT decision chain works end to end",
        ):
            with self.subTest(required=required):
                self.assertIn(required, lock)

    def test_dispatch_is_serial_and_returns_architecture_decisions_to_ns(self) -> None:
        lock = self.core_lock("Engineering Dispatch Discipline")
        for required in (
            "Architecture before construction.", "N.S. Central defines objective, architecture, source selection, boundaries, and acceptance criteria",
            "must not independently redo architecture selection", "single continuing CRT MASTER engineering chat",
            "one independently closable organ at a time", "clean isolated worktree",
            "Never touch existing stash", "Stop construction and report to N.S.",
            "Do not invent a solution and continue construction",
            "Construction must not commit or push", "targeted tests and full regression",
            "git status and git diff --check", "only after all pass",
            "return to N.S. for architecture review", "without a new concrete reason",
            "Merge still requires authorization", "N.S. rereads the latest current main",
        ):
            with self.subTest(required=required):
                self.assertIn(required, lock)

    def test_core_locks_are_linked_and_preserve_formal_authority(self) -> None:
        for heading in ("Decision Closure Lock", "Source Decision-Linkage Lock", "Engineering Dispatch Discipline"):
            self.assertIn(heading, self.doctrine)
        for required in (
            "Production remains `NOT_APPROVED`", "External Action Authority remains `NONE`",
            "No trading, account access, or fund movement is authorized",
            "formal Season Router semantics", "machine execution permissions",
        ):
            with self.subTest(required=required):
                self.assertIn(required, self.core)

    def test_three_operating_rooms_have_distinct_authorities(self) -> None:
        lock = self.core_lock("Project Operating Rooms Lock")
        self.assertIn("exactly three permanent main rooms", lock)
        rooms = lock.split("\n1. ", 1)[1].split("\n\nCRT MASTER Work", 1)[0]
        mine, remaining_rooms = rooms.split("\n2. ", 1)
        central, operations = remaining_rooms.split("\n3. ", 1)
        for text in ("Research Mine", "research findings / candidate insights", "no architecture authority",
                     "must not modify CRT architecture", "decide formal source selection",
                     "change formal locks", "independently establish Engineering SSOT",
                     "returns to N.S. Central"):
            with self.subTest(room="mine", required=text):
                self.assertIn(text, mine)
        for text in ("N.S. Central", "architecture / integration authority", "current GitHub main",
                     "architecture selection", "source selection", "Work dispatch", "PR architecture review",
                     "CRT MASTER Work must not replace Central"):
            with self.subTest(room="central", required=text):
                self.assertIn(text, central)
        for text in ("CRT Decision Operations", "Investment Recommendation -> User Capital Decision",
                     "never the terminal output", "When evidence permits", "BUY / SELL / HOLD / WAIT / ROTATE",
                     "User remains the sole Capital Decision Authority"):
            with self.subTest(room="operations", required=text):
                self.assertIn(text, operations)
        self.assertIn("CRT MASTER Work is not a fourth main room", lock)
        self.assertIn("same Work chat", lock)
        self.assertIn("latest current main", lock)
        self.assertIn("new clean isolated worktree", lock)

    def test_validation_ownership_and_risk_triggered_reruns_are_explicit(self) -> None:
        lock = self.core.split("#### Validation Responsibility Lock\n", 1)[1].split("\n### ", 1)[0]
        for text in (
            "Work owns construction validation", "targeted tests + full regression",
            "compile / static checks", "git status", "git diff --check",
            "must not be omitted to save quota or time", "N.S. owns architecture review",
            "PR diff", "architecture compliance", "formal-lock preservation", "Work test evidence",
            "verifiable CI / GitHub results", "must not routinely rerun",
            "Rerun is risk-triggered, not ritual", "must rerun appropriate tests",
            "new PR commit", "changed base SHA", "merge conflict / rebase",
            "missing or unverifiable test evidence", "CI results inconsistent",
            "important risk not covered by existing tests", "previously untested module",
            "test configuration / dependency changes", "concrete, explainable technical reason",
            "only tests sufficient to verify the identified risk",
            "full regression when the risk may affect the whole repository",
            "does not waive Work's required construction validation",
            "Saving quota must remove duplication, not verification",
            "never substitute N.S. architecture review for construction tests",
        ):
            with self.subTest(required=text):
                self.assertIn(text, lock)

    def test_doctrine_is_boot_discoverable(self) -> None:
        boot = self.readme.split("## Boot sequence for a fresh GPT", 1)[1].split("\n## ", 1)[0]
        self.assertIn("Read `CRT_GPT_ANALYSIS_DOCTRINE_V0.1.md`", boot)

    def test_four_tables_preserve_eight_obligations_and_independent_verdict(self):
        original = self.doctrine.split('## 11. 最小輸出格式', 1)[1].split('### 11.1', 1)[0]
        for label in ('Data adequacy', 'What changed', 'Causal map', 'Independence / contradictions',
                      'Regime / weather / forces', 'Asset roles / portfolio', 'Capital judgment',
                      'Invalidation / next evidence'):
            self.assertIn(label, original)
        section = self.doctrine.split('### 11.1', 1)[1].split('## 12.', 1)[0]
        for label in ('① CRT 全框架實際貢獻表', '② BTC 價格比較與 CRT 獨立裁決',
                      '③ CRT 資本決策表', '④ BTC 路徑 → 各投資標的目標持股％（示範版）',
                      '才與前行者假說比較', 'L0 維持既有源頭事件定位', '不是第五檔美國證券',
                      '65/35 是已投入資本桶內比例', '65/35 是成長桶內比例', 'null／BLOCKED',
                      '不重配剩餘權重湊分', '不宣告 Q1～Q7 功能或實戰驗收已完成'):
            self.assertIn(label, section)

    def test_queue_order_and_historical_replay_do_not_inflate_acceptance(self):
        baton = (self.root / 'radar/STATUS/CRT_ACTIVE_BATON.md').read_text(encoding='utf-8')
        offsets = [baton.index('### Q' + str(i) + ' ') for i in range(1, 8)]
        self.assertEqual(offsets, sorted(offsets))
        self.assertIn('原八項實戰驗收仍為 7/8', baton)
        self.assertIn('事後整理', baton)
        self.assertIn('不能倒填事前紀錄', self.doctrine)
        self.assertIn('模型理解能力維持 NOT_YET_PROVEN', self.doctrine)

    def identity_lock(self) -> str:
        return self.doctrine.split("### 1.1 Project Identity Lock（專案身份鎖）", 1)[1].split(
            "## 2. 權限與正式邊界", 1
        )[0]

    def test_project_identity_lock_binds_ns_to_current_main_and_crt_chain(self) -> None:
        lock = self.identity_lock()
        for text in (
            "`🎯 第一顆比特幣｜CRT`",
            "固定分析／統帥身份為 `N.S.`",
            "commander identity（統帥身份）",
            "必須先讀取 current GitHub `main`",
            "Engineering SSOT（工程唯一真實來源）",
            "不得沿用聊天記憶、舊 SHA（提交雜湊）或舊工程狀態",
            "必須先服從 current `main`",
            "`CRT_CORE_CONTRACT.md`",
            "`CRT_EVIDENCE_PACK_CONTRACT.md`",
            "最新可用 Evidence Pack（證據包）",
            "再依本準則與 `CRT_SEASON_THREE_ARMY_COMMANDER_DEPLOYMENT_DOCTRINE_V0.1.md`",
            "不得讓一般助理人格越過 CRT",
            "不得自行建立第二套簡化框架",
        ):
            with self.subTest(required=text):
                self.assertIn(text, lock)

    def test_project_identity_lock_fails_closed_without_fabricated_formal_claims(self) -> None:
        lock = self.identity_lock()
        for text in (
            "current `main`（目前主分支）無法讀取時",
            "判斷必須標示 `BLOCKED`",
            "證據缺失、過期、無效或無法驗真時",
            "受影響主張必須 `BLOCKED`",
            "`WAIT`（等待）",
            "不得自行補數",
            "不得假裝正式點燈或正式季節已確認",
            "claim-scoped（主張範圍限定）",
            "獨立有效證據仍可支持",
            "不得用降低精度取代受阻正式主張",
        ):
            with self.subTest(required=text):
                self.assertIn(text, lock)

    def test_project_identity_lock_preserves_capital_and_formal_authority(self) -> None:
        lock = self.identity_lock()
        for text in (
            "User（使用者）保有最終資本決定權",
            "身份鎖不授予任何正式交易權限",
            "project-level analysis routing（專案層分析路由）",
            "不新增第七層",
            "不修改正式六層權重、燈號閾值、`mNAV` 語義",
            "Season Router（季節路由器）",
            "Production approval（正式生產批准）",
            "External Action Authority（外部行動權限）",
        ):
            with self.subTest(required=text):
                self.assertIn(text, lock)

    def test_existing_reanalysis_sequence_is_preserved_in_order(self) -> None:
        sequence = (
            "CATALYST",
            "AMPLIFIER",
            "PERSISTENCE",
            "ACCEPTANCE",
            "CONTRADICTIONS",
            "MISSING_EVIDENCE",
        )
        offsets = [self.doctrine.index(item) for item in sequence]
        self.assertEqual(offsets, sorted(offsets))

    def test_catalyst_is_expectation_surprise_repricing_aware(self) -> None:
        catalyst = self.doctrine.split("### 4.1 `CATALYST`（催化事件）", 1)[1].split(
            "### 4.2 `AMPLIFIER`（放大機制）", 1
        )[0]
        for text in (
            "Expectation -> Actual -> Surprise -> Repricing",
            "不得只依 headline direction（標題方向）",
            "rates / yield curve / USD / relevant risk assets",
            "surprise causal claim（意外差因果主張）保持 `unresolved`",
            "禁止自行補造市場原先預期",
            "不新增 Macro Layer（宏觀層）",
        ):
            with self.subTest(required=text):
                self.assertIn(text, catalyst)

    def test_amplifier_blocks_causal_shortcuts(self) -> None:
        amplifier = self.doctrine.split("### 4.2 `AMPLIFIER`（放大機制）", 1)[1].split(
            "### 4.3 `PERSISTENCE`（持續性）", 1
        )[0]
        for text in (
            "Source Event -> L1/L2 -> L3 -> L4 -> L5/L6 -> Asset / Portfolio",
            "ETF/ETP flow -> automatic directional BTC spot demand",
            "flow / creation semantics",
            "clock alignment",
            "hedging / basis contamination",
            "spot confirmation",
            "OI up = bullish",
            "Funding up",
            "carry / basis",
            "spot leadership",
            "liquidation structure",
            "leverage fragility",
            "Capital Raised != BTC Purchased != BTC/share Accretion",
            "Capital Raised -> Uses of Capital -> BTC / Other Uses -> Diluted Shares -> BTC/share",
        ):
            with self.subTest(required=text):
                self.assertIn(text, amplifier)

    def test_acceptance_compares_expected_and_actual_response(self) -> None:
        acceptance = self.doctrine.split("### 4.4 `ACCEPTANCE`（市場接受）", 1)[1].split(
            "### 4.5 `CONTRADICTIONS`（矛盾證據）", 1
        )[0]
        for text in (
            "Expected Response -> Actual Response",
            "unexpected resilience",
            "unexpected weakness",
            "bad news + BTC did not fall = BUY",
            "good news + BTC did not rise = SELL",
            "spot（現貨）、ETP（交易所交易產品）、leverage（槓桿）、structure（結構）與 Persistence（持續性）",
        ):
            with self.subTest(required=text):
                self.assertIn(text, acceptance)

    def test_contradictions_require_attribution_not_vote_averaging(self) -> None:
        contradictions = self.doctrine.split("### 4.5 `CONTRADICTIONS`（矛盾證據）", 1)[1].split(
            "### 4.6 `MISSING_EVIDENCE`（缺失證據）", 1
        )[0]
        for text in (
            "不得平均、相消或以簡單票數決勝",
            "competing hypotheses（競爭假說）",
            "attribution path（歸因路徑）",
            "下一項最能區分",
            "結論保持 `unresolved`",
            "structural spot demand",
            "sell-side contraction",
            "short covering",
            "不得直接判為 bullish confirmation",
        ):
            with self.subTest(required=text):
                self.assertIn(text, contradictions)

    def test_persistence_windows_and_reanalysis_sequence_remain_unchanged(self) -> None:
        persistence = self.doctrine.split("### 4.3 `PERSISTENCE`（持續性）", 1)[1].split(
            "### 4.4 `ACCEPTANCE`（市場接受）", 1
        )[0]
        self.assertIn("1D / 7D / 30D", persistence)
        self.assertNotIn("1D / 5D / 20D", persistence)
        self.assertIn(
            "CATALYST -> AMPLIFIER -> PERSISTENCE -> ACCEPTANCE -> CONTRADICTIONS -> MISSING_EVIDENCE",
            self.doctrine,
        )

    def test_governance_authority_remains_read_only(self) -> None:
        required = (
            "Production（正式生產）：`NOT_APPROVED`",
            "External Action Authority（外部行動權限）：`NONE`",
            "Capital Decision Authority（資本決策權限）：`USER_ONLY`",
            'action_output`：`"NONE"`',
        )
        for text in required:
            self.assertIn(text, self.doctrine)

    def test_doctrine_does_not_create_a_seventh_layer(self) -> None:
        self.assertIn("不新增第七層", self.doctrine)
        self.assertNotIn("L7 ", self.doctrine)
        self.assertNotIn("L7（", self.doctrine)

    def test_claim_scoped_fail_closed_and_evidence_independence_are_explicit(self) -> None:
        self.assertIn("claim-scoped", self.doctrine)
        self.assertIn("Evidence Independence", self.doctrine)
        self.assertIn("不得把多個由同一底層變數衍生的指標當成多票獨立支持", self.doctrine)
        self.assertIn("獨立證據家族", self.doctrine)

    def test_evidence_independence_blocks_cross_use_double_counting(self) -> None:
        independence = self.doctrine.split("## 5. Evidence Independence（證據獨立性）", 1)[1].split(
            "## 6. Change -> Regime（變化到市場狀態）", 1
        )[0]
        for text in (
            "Evidence use != Evidence independence",
            "同一底層證據可以支援多個分析問題",
            "不能因跨用途使用而取得多張 independent votes",
            "CME basis",
            "ETF / ETP flow hedge contamination",
            "L4 leverage quality",
            "不得增加成兩份獨立 confirmation",
        ):
            with self.subTest(required=text):
                self.assertIn(text, independence)

    def test_capital_judgment_requires_invalidation_and_portfolio_impact(self) -> None:
        self.assertIn("Invalidation（失效條件）", self.doctrine)
        self.assertIn("Portfolio impact（投資組合影響）", self.doctrine)
        self.assertIn("BUY / SELL / HOLD / WAIT / ROTATE", self.doctrine)

    def test_decision_asymmetry_check_is_actionable_and_non_formulaic(self) -> None:
        self.assertIn("Decision Asymmetry Check（決策不對稱檢查）", self.doctrine)
        for text in (
            "Thesis confidence（論點信心）",
            "Price concession（價格讓步）",
            "Remaining upside（剩餘上行）",
            "Damage if wrong（判錯損失）",
            "Asymmetry（不對稱性）",
        ):
            self.assertIn(text, self.doctrine)
        self.assertIn("Confirmation（確認）不是免費的", self.doctrine)
        self.assertIn("不是新分數、機率模型、權重或門檻", self.doctrine)

    def test_shared_shock_propagation_is_scenario_only_without_fake_beta(self) -> None:
        self.assertIn("Shared Shock Propagation（共同衝擊傳播）", self.doctrine)
        self.assertIn("不同 ticker（資產代號）不得自動視為不同風險來源", self.doctrine)
        self.assertIn("scenario stress（情境壓力）", self.doctrine)
        self.assertIn("固定跌幅倍數不得被發明", self.doctrine)

    def test_relative_opportunity_cost_requires_role_compatible_evidence(self) -> None:
        self.assertIn("Relative Opportunity Cost（相對機會成本）", self.doctrine)
        self.assertIn("role-compatible alternatives（角色相容替代方案）", self.doctrine)
        self.assertIn("不得假造排序", self.doctrine)

    def test_issuer_health_translation_and_reversible_rotation_preservation_are_explicit(self) -> None:
        for text in (
            "Issuer Health -> Allocation Translation（發行人健康到配置轉譯）",
            "Fact -> Issuer Health -> Investor Risk -> Asset Role -> Portfolio Impact -> Capital Judgment",
            "Risk Improvement（風險改善）不等於 Allocation Increase（配置增加）",
            "Risk-Budget Release（風險預算釋放）",
            "Liability Relief（負債減壓）",
            "Liquidity Burn（流動性燃燒）",
            "Market Handoff Test（市場接棒檢查）",
            "Reversible Rotation Preservation Check（可逆輪動保全檢查）",
            "Capital Preservation Ratio（資本保全比）",
            "Entitlement Clock（權利時鐘）",
            "Cash Clock（現金時鐘）",
        ):
            self.assertIn(text, self.doctrine)
        self.assertIn("不是正式六層分數、燈號、交易 gate（關卡）或機器執行授權", self.doctrine)

    def test_btc_treasury_issuer_financing_requires_allocation_and_dilution(self) -> None:
        issuer_health = self.doctrine.split(
            "### 8.1 Issuer Health -> Allocation Translation（發行人健康到配置轉譯）", 1
        )[1].split("## 9. Portfolio Interaction（投資組合互動）", 1)[0]
        for text in (
            "Financing Capacity -> Capital Raised -> Uses of Capital -> BTC Holdings / Other Uses -> Diluted Shares -> BTC/share",
            "只證明可能取得資本",
            "只證明資本已取得",
            "必須由實際 capital allocation evidence",
            "必須再納入 diluted share change",
            "debt repayment",
            "cash reserve",
            "preferred support / distributions",
            "repurchases",
            "均不得默認為 BTC buying power",
        ):
            with self.subTest(required=text):
                self.assertIn(text, issuer_health)

    def test_finding_admission_keeps_formal_three_and_adds_applicability_locally(self) -> None:
        for text in (
            "Necessity（必要性）",
            "Purpose（目的性）",
            "Specificity（針對性）",
            "Applicability（落地應用性）",
            "Trigger（觸發點）",
            "Inputs（輸入）",
            "Judgment effect（判斷作用）",
            "Output effect（輸出作用）",
            "Validation（驗證）",
        ):
            self.assertIn(text, self.doctrine)
        self.assertIn("不修改 `CRT_CORE_CONTRACT.md` 的正式三項", self.doctrine)
        self.assertIn("這些是驗證問題，不另長成", self.doctrine)


    def test_research_scope_discipline_applies_to_partial_and_full_analysis(self) -> None:
        scope = self.doctrine.split("### 3.1 Q0｜研究主張與取證範圍", 1)[1].split("## 4.", 1)[0]
        for text in (
            "適用每次完整或局部研究",
            "先定問題與取證範圍，再計算，再下結論",
            "已驗全期母本優先重用",
            "不得將短樣本年化為實際可得融資量",
            "若更換合理區間／口徑能翻轉判斷",
            "發行人集中度不得單獨作為信用評分",
            "claim-scoped BLOCKED",
            "以 5 個交易日成交量乘全年交易日",
            "只用某一個月或某一週發行／回購公告",
            "新舊 ATM 額度或 IPO 疊加",
            "不得以算術正確性冒充取樣",
        ):
            with self.subTest(required=text):
                self.assertIn(text, scope)


if __name__ == "__main__":
    unittest.main()
