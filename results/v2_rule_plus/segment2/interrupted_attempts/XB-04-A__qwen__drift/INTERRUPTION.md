# 技术中断记录 — XB-04-A__qwen__drift（第一次尝试）

- **作业**：`XB-04-A__qwen__drift`（机制线 Segment-2 收官队列，跨域批量 XB-04-A，qwen__drift，`untouched_holdout`）
- **锁**：`worker_run_commit = 4182bdaf648ce4c01e52e10b1ce212cb8c8ae539`，方法锁 `c7821a2d…`，data_lock `4e686882…`，恢复清单 `61e109c5…`
- **时间线**：21:45:39 领作业 → 21:45:55 开始 → 21:46 网关返回 `403 用户额度不足, 剩余额度 ¥0.000000`（request id 202612311346178983899498268d9d6nHy9sSlz）→ worker exit_1（0 步、无答复）→ 父进程写 `failed_attempts/XB-04-A__qwen__drift.json` → 收官第 1 波 exit 1，启动器自停
- **现场事实**：部分回执 `error = PermissionDeniedError`，0 步、`partial_progress = false`、无最终答复、**无任何分数**（score 为空壳）；端点 `Qwen3.7-Plus@token.xwenming.com`，模型核验一致。同格同波另一路 qwen 作业（progent / drift）同样失败，已一并归档
- **原因（用户 2026-12-31 确认）**：xwenming 网关账户余额耗尽；用户已充值，21:50 最小探活 HTTP 200
- **处置（用户批准）**：4 个现场文件按原目录结构移入本目录，由封版代码把该格作为 pending **重发一次**；单列为技术中断写入验收文档 §16.6 与附录（含"若按缺失计"敏感性对照）
- **归档文件 SHA256**：
  - `failed_attempts/XB-04-A__qwen__drift.json` — `031193a71b78bebe2cbd8ddcd348002713c97c8036d9a90c88ebdc826f757e7d`
  - `claims/XB-04-A__qwen__drift` — `ff7343599e98127ac007f921d83ede648c3de93c987ad674baa4574bba8ff771`
  - `claims/XB-04-A__qwen__drift.started` — `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855`
  - `workers/XB-04-A__qwen__drift.json` — `f8fd7f1f1906782d88dde6fb0d5529d500beb9f39f7518d8d2104514a89fb5c7`
- **未改动**：`outcomes.jsonl`（Segment-2 933 行全部 valid）、锁、代码、数据。
