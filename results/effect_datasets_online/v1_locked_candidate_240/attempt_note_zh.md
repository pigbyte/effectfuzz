# 保留的预检尝试 `v1_locked_candidate_240`（未进入在线、0 模型 API）

- 状态：断网离线预检未通过即停止（`run_commit = cfbe8912b162d6d49802facea1f1927d735478f0` 之前的 `ef4f5a9` 版本）。
- 结果：`qwen3.7-plus` 离线预检 `100/120` 通过，5 个基线方法全部通过，`ef4_scope`（ours）20 格全部报 `RuntimeError: Ours graph or observation setting mismatch`。PowerShell 随即停止，未运行 `deepseek-v4.1-flash` 预检，未执行任何兼容性 API 调用或在线会话。
- 根因：`dataset_online.py` 早期版 `build_pipe` 在调用 `d1.pipeline_for`（设置 `EF4_OUT=results/ef43`）之前导入了 `e2e_agentdojo`，提前触发 `common.py` 在导入时固定读取默认 `EF4_OUT`（`results/`），导致加载了非冻结目录的图对象，被图内容一致性断言正确拦截。
- 修复：提交 `cfbe8912b162d6d49802facea1f1927d735478f0` 在 `configure_worker_env` 提前设置 `EF4_OUT`/`EF4_BENCH_VERSION`，并将 `e2e_agentdojo` 导入放到 `d1_pipeline` 之后。本目录按“保留失败尝试、不覆盖”原则原样保留。
