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
