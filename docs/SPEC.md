# 园区余热接入目录发布接口与数据契约

交接口索引增量 → 管网转移 → 投运容量核验 → 撤站硬停用后可用窗口。同一查询固定读一个 SQLite 版本。配置表不变时，发布复用之前的模块版本；倒排只复制原有效切片并替换受影响的键。

## 业务请求

- `POST /api/find-junction` 接受 `query`、`scope`、`limit`、`facts` 及可选 `thread`。`query` 最长 480 个字符，结果量上限 20。样本业务字段为 `heat_kw`, `return_from`, `dispatch_at`, `minimum_rated_kw`, `transfer_loss_limit`, `min_test_pressure`。
- `POST /api/releases` 接受 `command`、`expected`、`reason`、按模块传递的 `operations`、`withdrawals` 或独立 `restore`。每项变更全量替换同键记录，`{"ref":"物料标识","delete":true}` 删除原记录。相同命令重试返回原回执；以同一标识提交不同内容返回 409。
- `GET /api/status` 返回已提交的版本号、当前模块摘要和最近 15 次发布。每条查询也记录版本、请求者和结果数量。有效期及窗口为 `[starts, ends)`，时间字段按 UTC 秒处理，样本用独立重放时钟。
- `POST /api/outcomes` 提交班组试接现场回执（读者凭据即可；CLI 为 `heatjunction feedback <回执.json>`）。文档以 `command` 为幂等键、`exposure` 指向 `find-junction` 响应里的 `request` 曝光号，`items`（亦可写 `entries`/`results`）逐项给出 `ref` 与 `outcome`（`success`/`failure`，接受 connected/ok/成功/接通 等同义写法或 `connected` 布尔）。回执只能填报该次推荐 `result` 列出的交接口：出现任何未列 `ref` 时整单拒收，错误码 `receipt_junction_not_listed`（HTTP 400）且不落任何计数。同一 `command` 同内容重试返回原回执并带 `replayed:true`（不重复计入排序）；同一命令不同内容返回 `feedback_conflict`（HTTP 409）；不同命令即不同回执，其条目分别累计。未显式给 `command` 时以规范化报文摘要派生稳定幂等键，原样重试仍命中同一张回执。
- 回执按**工况指纹**（规范化查询、`scope` 与全部业务 `facts`，不含回放时钟 `at`）和**接入管段纪元**（当前 `pipe_transfers` 配置的 profile 版本，形如 `pipe-segment:1`）聚合。下一次 `find-junction` 在交付排序前为每个仍在候选集合中的站投一张 `field_receipts` 票：`vote = 权重 * (2*(s+1)/(s+f+2) - 1)`，权重上限 1，其中 `s/f` 为去重后的累计接通/失败条目数。该票与其它业务票同尺度进入总分与 `(窗口起点, 管损, -总分, 记录号)` 名次键，只调排位不淘汰候选：单次失败为有界负票，不会把刚失败的站重新顶到第一；多次接通后一次失手的站只要累计成功多于失败，票值仍为正，不会被一次失败压到末尾。目录改版使接入管段 profile 换版后，旧纪元回执不再参与排序（台账保留审计），新推荐按新管段路径出单。回查排位始终走原 `POST /api/find-junction` 入口；每个结果项的 `field_receipt` 字段回显该站累计计数与票值，`context.field_receipts` 给出本次聚合摘要。
- 结果信用度与候选筛选属于业务规则。主要文本通道以标题、别名和原文的命中权重结合当前可见集合的逆文档频率打分；另一条按业务字段独立召回。秩融合对每路第 r 位累加 `权重 / (常数 + r)`，同分按记录号。窗口、权限、禁用和版本条件仍能淘汰命中项。

## 发布表字段

| 模块表 | 职责 | 字段 |
|---|---|---|
| `junction_terms` | 组合词条按业务域和有效期解析，再沿别名展开。 | `form`, `expansions`, `scope`, `priority` |
| `exchange_directory` | 维护倒排索引，并把业务域的独立召回与词语召回做秩融合。 | `label`, `group`, `field`, `keywords`, `location_code`, `quality`, `manifold`, `available_kw`, `available_from`, `available_to`, `rated_kw`, `coupling_span`, `tariff_level`, `manifold_loss`, `return_depth`, `water_velocity`, `transfer_energy`, `commissioning_kw`, `test_pressure`, `valve_temperature`, `backflow_ratio`, `shift_minutes`, `setup_delay`, `supply_drift`, `capacity_slack`, `notices_age`, `isolation_distance`, `open_voters`, `clean_return_min` |
| `pipe_transfers` | 将重定向交接管段按有效连接求最小压损 | `origin`, `target`, `cost`, `cap` |
| `commission_checks` | 检验交接口剩余热负荷且拒绝过低流量 | `low`, `high`, `margin` |
| `supply_window` | 供热窗口容得下完整换热任务 | `start_field`, `end_field`, `span`, `cutoff` |
| `closure_notices` | 撤站现场公告覆盖掉历史目录 | `target`, `mode`, `why` |
| `junction_dispatch` | 按交付门槛生成业务动作，附参考数据和诊断。 | `group_cap`, `min_score` |

## 异常与恢复

单行时间区间倒置、重复业务键、已删除记录重复删或同一作用域内规则重叠时，发布回执登记原因码，保留同批其他有效变更。
通过 `restore` 指向已提交版本，系统提交一个新的发布号。撤回登记及当前的权限或禁用表继续生效，可由发布者单独调整。
查询降级统一由相同业务路径输出。无匹配时 `result` 为空，`context.decision` 返回带 `no_action` 的结论。
