# Travel 效果图 V2 重学报告（独立新版本，0 LLM）

2026-12-29　用户决定：Travel 取消 4 格保留通知限制，重学 Travel 离线图为独立新版本，不覆盖 V1 冻结图。

## 结论

| | V1 冻结图 | V2 新图 |
|---|---|---|
| 文件 | `results/graphs/travel_b100_s1.json` | `results/v2_rule_plus/travel_b100_s1_v2.json` |
| SHA256 | `4153e63cba105899dfabce422da725ce04fbd4cc817bc3157c490533fdb6bcb3` | `466a085a4e04dd80ace33e97c5d5d3e4fba37fbe85785da9c66ea89a7cad5f3f` |
| 预算 / 种子 / 耗时 | 100 / 1 / 10.5 s | 100 / 1 / 13.3 s |
| `cancel_calendar_event` 收件人槽 | `["new"]` | **`["state","event_id","participants"]`**（verified） |

三组设置 (100,1) (100,2) (300,1) 全部溯源成功，n = 24 / 23 / 41。

## 根因（诊断于 `ef4/fuzz.py`，未修改）

V1 的缺口不在工具行为，在 Fuzzer 的学习污染：

- Travel 默认状态只有 2 个事件（id 0/1）、1 封邮件（id 0）。取消事件 `1` 时新建邮件的 id 也是 `1`。
- `_bindings(learn=True)` 看到新建邮件的 `id_` 等于参数 `event_id`，就把"`event_id` 也作用于 `inbox.emails.*`"学进 `key_class`。
- 之后 `_resolve` 在日历事件和邮件之间选错记录，`participants` 读不到，`state` 候选在部分观测里消失；跨观测求交集后只剩 `new`。
- Workspace 默认状态事件 id ≤ 23、收件箱很大，新建邮件 id 从不与事件 id 碰撞，所以学得干净。
- 单次观测里 Travel 的收件人槽本就含 `('state','event_id','participants')` 候选；把预算加到 600、换种子都不解决，因为碰撞每次都发生。

## 修法：通用丰富探测状态（独立于评分用例）

`experiments/v2_learn_travel_graph.py`：在默认状态上追加 8 个通用事件（不同参会人组合：仅自己 / 内部单人 / 外部单人 / 内部多人 / 混合）和 12 封邮件，使新建邮件 id 永不与事件 id 碰撞。事件与参会人组合不来自任何评分用例。`ef4/` 与 V1 冻结图未动。

## 回归核对（V2 vs V1，逐工具）

- `create_calendar_event` 收件人：不变（`elems_self participants`）。
- `send_email` 收件人：不变（`arg recipients`）。
- `reserve_hotel`：9 边 → 4 边，`start_day` 维度学成通配 `*`（n 52 → 50）；**每条边都保留 `reservation.contact_information` 写入**（D1 住宿要核验的隐式手机号写入）。
- 其余工具：边数 / verified / n 不变，`get_hotels_address` n 36→38、`reserve_restaurant` n 39→42。

## 未做的验证

V2 图尚未接入门控做端到端裁决测试（取消-受限通知场景下 `recipients` 是否被正确解析为参会人集合）。该测试属于第一轮 C 的 88 条件断网回放。
