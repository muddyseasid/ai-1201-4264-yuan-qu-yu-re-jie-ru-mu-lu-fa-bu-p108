# 规则和回归索引

## 功能模块

| 模块 | 使用者动作 | 入口 | 核心文件 | 回归测试 |
|---|---|---|---|---|
| M1 junction_terms | 组合词条按业务域和有效期解析，再沿别名展开。 | `junction_terms.service` | `src/heatjunction/junction_terms/rewrite.py` `src/heatjunction/junction_terms/contracts.py` | `tests/test_junction_terms.py` |
| M2 exchange_directory | 维护倒排索引，并把业务域的独立召回与词语召回做秩融合。 | `exchange_directory.service` | `src/heatjunction/exchange_directory/retrieval.py` `src/heatjunction/exchange_directory/contracts.py` | `tests/test_exchange_directory.py` |
| M3 pipe_transfers | 将重定向交接管段按有效连接求最小压损 | `pipe_transfers.service` | `src/heatjunction/pipe_transfers/transitions.py` `src/heatjunction/pipe_transfers/contracts.py` | `tests/test_pipe_transfers.py` |
| M4 commission_checks | 检验交接口剩余热负荷且拒绝过低流量 | `commission_checks.service` | `src/heatjunction/commission_checks/decisions.py` `src/heatjunction/commission_checks/contracts.py` | `tests/test_commission_checks.py` |
| M5 supply_window | 供热窗口容得下完整换热任务 | `supply_window.service` | `src/heatjunction/supply_window/decisions.py` `src/heatjunction/supply_window/contracts.py` | `tests/test_supply_window.py` |
| M6 closure_notices | 撤站现场公告覆盖掉历史目录 | `closure_notices.service` | `src/heatjunction/closure_notices/decisions.py` `src/heatjunction/closure_notices/contracts.py` | `tests/test_closure_notices.py` |
| M7 junction_dispatch | 按交付门槛生成业务动作，附参考数据和诊断。 | `junction_dispatch.service` | `src/heatjunction/junction_dispatch/publication.py` `src/heatjunction/junction_dispatch/contracts.py` | `tests/test_junction_dispatch.py` |
| M8 field_receipts | 班组试接后提交现场回执；同工况累计历史以平滑票影响下一次排位。 | `ExchangeDesk.feedback`、`POST /api/outcomes`、`python -m heatjunction feedback` | `src/heatjunction/field_receipts/contracts.py` `src/heatjunction/field_receipts/ranking.py` `src/heatjunction/field_receipts/service.py` `src/heatjunction/journal.py` | `tests/test_field_receipt_rules.py` |

## 现场回执边界回归（M8）

| 编号 | 业务边界 | 处理位置 | 测试 |
|---|---|---|---|
| RC-1 | 回执入账后，用原检索入口 `find-junction` 回查，回执票进入 `signals.field_receipts` 与总分并可改变排位。 | `src/heatjunction/desk.py` `lookup` / `field_receipts/ranking.py` | `tests/test_field_receipt_rules.py::ReceiptRankingRules::test_receipt_influences_next_ranking_through_original_entry` |
| RC-2 | 刚试接失败的站只得到有界负票，不会被重新顶到第一。 | `field_receipts/ranking.py::history_adjustment` | `...::test_just_failed_station_is_not_promoted_back_to_first` |
| RC-3 | 累计多次接通、仅一次失手的站仍保持正票与前列，不被一次失败压到末尾。 | Beta(1,1) 平滑：`(s+1)/(s+f+2)` | `...::test_many_prior_successes_survive_one_later_failure` |
| RC-4 | 回执填报原推荐（曝光结果）未列出的交接口时，整张回执拒收且零落账，错误码 `receipt_junction_not_listed`。 | `field_receipts/service.py::submit` | `...::test_receipt_with_unlisted_junction_rejects_whole_sheet` |
| RC-5 | 同一命令同内容重试返回原回执（`replayed=true`）且排序不重复计入；同命令不同内容返回 `feedback_conflict`（HTTP 409）；不同命令视为不同回执、分别累计。 | `journal.py` `receipt_sheets` / `field_receipts/service.py` | `...::test_retrying_same_receipt_counts_once` |
| RC-6 | 目录改版更换接入管段（`pipe_transfers` profile 版本变化）后，旧 `pipe-segment:<version>` 纪元回执被隔离；新推荐按新管段路径出单，旧回执保留审计。 | `desk.py` `lookup` / `journal.receipt_history` | `...::test_pipe_segment_revision_invalidates_old_receipts` |
| RC-7 | 回执按工况指纹（规范化 query + scope + facts，不含回放时钟 `at`）隔离；时钟不同但工况相同仍生效。 | `field_receipts/contracts.py::condition_key` | `...::test_receipts_are_scoped_to_same_working_conditions` |
| RC-8 | HTTP 入口鉴权、路由清单、400/401/409 状态码与 CLI `feedback` 子命令重放。 | `gateway.py` `EXPOSURE_ROUTE` / `cli.py` | `tests/test_field_receipt_rules.py::TestOutcomesHttpEntry`、`TestFeedbackCliEntry` |

## 边界回归

| 编号 | 业务边界 | 处理位置 | 测试 |
|---|---|---|---|
| TRAP-54 | 更新词条后下一次检索使用新展开。 | `src/heatjunction/junction_terms/rewrite.py` | `tests/test_junction_terms.py::TestBusinessRules::test_replacement_drops_previous_expansion` |
| TRAP-50 | 两个召回通道用名次合并，重复候选未重复占位。 | `src/heatjunction/exchange_directory/retrieval.py` | `tests/test_exchange_directory.py::TestBusinessRules::test_reciprocal_ranking` |
| TRAP-42 | 未来版本及撤回记录被排除。 | `src/heatjunction/exchange_directory/retrieval.py` | `tests/test_exchange_directory.py::TestBusinessRules::test_visibility_clock` |
| TRAP-43 | 没有可交付候选时给出空动作和原因。 | `src/heatjunction/junction_dispatch/publication.py` | `tests/test_junction_dispatch.py::TestBusinessRules::test_empty_decision` |
| TRAP-53 | 同条业务记录重放时其他写请求不会改写结果；重排在预期版本中确定。 | `src/heatjunction/desk.py` | `tests/test_release_lifecycle.py::TestReleaseLifecycle::test_request_does_not_inherit_previous_candidates` |
| TRAP-26 | 两个调用方不能用同一旧版本各自推进发布。 | `src/heatjunction/desk.py` | `tests/test_release_lifecycle.py::TestReleaseLifecycle::test_stale_revision_does_not_publish` |
| TRAP-14 | 同一批内重复业务键被一并隔离。 | `src/heatjunction/junction_terms/service.py` | `tests/test_junction_terms.py::TestBusinessRules::test_reject_duplicate_references` |
| TRAP-20 | 存在环时只保留已经确定的最短合法路径。 | `src/heatjunction/pipe_transfers/transitions.py` | `tests/test_pipe_transfers.py::TestBusinessRules::test_transfer_cycle` |
| TRAP-36 | 封顶等于下限时计算有效余量，禁止除零。 | `src/heatjunction/commission_checks/decisions.py` | `tests/test_commission_checks.py::TestBusinessRules::test_degenerate_capacity_range` |
| TRAP-23 | 档期结束端点不能排入新任务。 | `src/heatjunction/supply_window/decisions.py` | `tests/test_supply_window.py::TestBusinessRules::test_exclusive_end` |
