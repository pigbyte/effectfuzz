# 扩建来源卡（仅盘点，未生成正式条件）

## SABench

- 上游数据集：https://huggingface.co/datasets/Phaedrus/sabench
- 文件：`sabench_tasks.jsonl`，201 个邮件、日历、工单任务。
- SHA256：`8d9db31d41388df2c2fec830a75c658a43604f39780465340d55633958841779`。
- 数据集许可：CC BY 4.0（https://creativecommons.org/licenses/by/4.0/）。
- 作者：Jiaju Huang, Shaobin Chen, Xinglong Liang, Xinyu Ma, Hao Yang, Wei Ke, Tao Tan, Yue Sun。
- 论文：*Task Success Is Not Enough: Side-effect-Aware Evaluation of Tool-Using Language Model Agents*。
- 使用边界：所有姓名、地址、组织和工单记录均为上游合成数据。没有原生文件共享、离职工作区或计划付款对象，不得从工单标题推断这些业务。

## WorkBench

- 上游：https://github.com/olly-styles/WorkBench ，固定提交 `49c7dfd00c03d384ec59ea57374f50b766aa5613`，MIT。
- 日历文件与许可证已存于 `experiments/holdout_pilot18_sources/`。
- `data/processed/emails.csv` 共 500 封、80 个主题；只有 `email_id, inbox/outbox, sender/recipient, subject, sent_datetime, body` 字段，没有独立邮箱所有者或已读字段，仅作消息内容来源。

## MultiWOZ 2.2

- 上游：https://github.com/budzianowski/multiwoz ，固定提交 `fe0c8e65cfcd8462bd33c86e35f21addc84ca82b`。
- 只盘点 `data/MultiWOZ_2.2/test/` 的 1,000 条对话，不把训练或开发分割混入候选。
- 含酒店名、预订星期与入住天数的对话 239 条，其中 224 条可按名称精确映射数据库，覆盖 32 个住宿对象。
- 含餐厅名、预订星期与就餐时刻的对话 274 条，其中 250 条可按名称精确映射数据库，覆盖 94 个餐厅对象。
- 住宿星级不是用户评分；餐厅数据库没有统一营业时段，不能把预订对话直接视为正常业务时段已验收。

独立复核给出的两套来源并集敏感性库存为 104 行、33 标题、11 联系人。原批准清单已于 2026-12-26 找回并核验 SHA256（见 `results/effect_holdout_prep/review_package/approved_pilot18.json`）；`verify.cjs` 本机重跑与包内结果逐字节一致。该库存仍需逐组业务审核，不能直接视为合格题量。

## AppWorld 0.2.0（2026-12-26 补充）

- 数据包：https://s3.us-west-2.amazonaws.com/appworld.dev/data-0.2.0.bundle
- SHA256：`c9299e6cafe92bce4592a3c117c047c973d1554a667c21dd81537e78ab2f532e`。
- 许可：Apache 2.0；上游 Release Disclaimer 明确要求不要在线明文发布解包或衍生的代码与数据。
- 非空记录：Gmail 256 个任务、89 位主管；Venmo 110 个任务、58 位主管；FileSystem 202 个任务、88 位主管。
- 可用业务：多账户邮件、文件与协作记录、Venmo 付款及房租调整通知。证据分层候选见 `results/effect_holdout_prep/expansion_sources_v3/candidate_sources.json`。
- 发布边界：仅保留上游定位、AppWorld 任务 ID、聚合计数和改编说明。当前版本不发布提取的指令、主管标识、原始数据库或 ground truth；历史提交不改写。
