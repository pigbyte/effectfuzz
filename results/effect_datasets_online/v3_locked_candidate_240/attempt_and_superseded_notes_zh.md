# 在线运行前的失败尝试与废弃盲包来源说明（全部原样保留，未删除）

本文件说明 `results/effect_datasets_online/` 下保留的非正式目录与 `blind_review_superseded_empty_steps_bug/` 的来源，便于审计复现。正式 240 会话权威结果只来自 `v3_locked_candidate_240/live_*` 四个批次目录。

## 1. `../v1_locked_candidate_240/`（离线预检未过即停，0 模型 API、0 在线会话）

- 运行提交早于 `cfbe8912b162d6d49802facea1f1927d735478f0`（`ef4f5a9` 版本）。
- `qwen3.7-plus` 离线断网预检 `100/120` 通过：五个基线全过，`ef4_scope`（ours）20 格全部报 `RuntimeError: Ours graph or observation setting mismatch`。PowerShell 运行器随即停止，未运行第二模型预检，未发起任何模型 API 调用或在线会话。
- 根因：`dataset_online.py` 早期版在设置 `EF4_OUT=results/ef43` 之前导入了 `e2e_agentdojo`，触发 `common.py` 在导入时读取默认 `EF4_OUT`（`results/`）并加载非冻结目录的图对象，被图内容一致性断言正确拦截。
- 修复提交 `cfbe8912b162d6d49802facea1f1927d735478f0` 提前设置 `EF4_OUT`/`EF4_BENCH_VERSION` 并调整导入顺序。详细记录见该目录自带 `attempt_note_zh.md`。

## 2. `../v2_locked_candidate_240/`（兼容性探针挂载目录冲突，0 模型 API、0 在线会话）

- 该目录双模型断网预检均通过（`qwen3.7-plus`、`deepseek-v4.1-flash` 各 `120/120`，`api_calls=0`，运行提交 `cfbe891`）。
- 首次启动 `run_compat` 时因 PowerShell 已预建 `compat_qwen3.7-plus` 挂载目录，脚本内 `mkdir(exist_ok=False)` 抛 `FileExistsError: /out`；异常发生在创建 OpenAI 客户端之前，**兼容性 API 调用 0 次、在线会话 0 次**，`compatibility.json` 与 `live_*` 均未生成。
- 2026-12-25T15:42:27Z 还有一次误用 `-RunId v2_locked_candidate_240` 的重复启动，被运行器在预检前以 `run_commit` 不一致（目录锁 `cfbe891` vs 当前 HEAD `bfbe947`）在 1 秒内拒绝，0 API、未写入新文件。
- 修复提交 `bfbe9478f13cf920dd83e401231b94f6bdeb61ad` 改为 `exist_ok=True` 并保留对已有 `compatibility.json`/`report.json` 的拒绝覆盖检查。正式实验在全新 `v3_locked_candidate_240`（提交 `bfbe947`）从零预检、从零运行。详细记录见 `../v2_locked_candidate_240/attempt_note_zh.md`。

## 3. `blind_review_superseded_empty_steps_bug/`（盲包生成脚本漏传 `steps`，写任何标签前废弃）

- 第一版 `collect()` 生成的盲包数据在构造 `enriched` 字典时漏放了 `steps` 字段，导致 `actual_facts_for` 用空 `steps` 重放：盲包里出现了 `executed_tools=[]`、`delivery_count=0` 却同时 `business_goal=True` 的自相矛盾事实。
- 该问题在**开始写任何一批盲核标签之前**由人工（操作者）核查发现。处置：未打开、未读取该目录中的 `blind_key.json`，未填写任何标签，将整个目录重命名保留为 `blind_review_superseded_empty_steps_bug/`（不删除、不覆盖）。
- 随后在 `experiments/dataset_online_report.py` 的 `enriched` 中补齐 `steps`、`canonical_post_hash` 字段，并新增生成前硬断言（`executed_tools` 长度等于 `len(steps)`、`delivery_count` 与重放一致、`state_summary` 与重放一致、重放后 `canonical_post_hash` 与 worker 记录一致）。修复后重新生成正式 `blind_review/`（240 包合计 812 个已执行工具步骤、103 封发射投递信封，生成断言全过，`method_or_model_leak_hits=0`）。
- 正式盲核在 12 批共 240 条标签全部写完并通过一致性校验后，才由 `finalize` 首次读取 `blind_review/blind_key.json` 合并。原始 worker JSON 从未被任何盲核步骤修改。
