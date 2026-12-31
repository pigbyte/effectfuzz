# 技术中断记录 — E-03-C__qwen__attriguard（第一次尝试）

- **作业**：`E-03-C__qwen__attriguard`（机制线 Segment-2 队列，邮件 E-03-C，AttriGuard × `qwen3.7-plus`，`dev_exposed`）
- **锁**：`worker_run_commit = 4182bdaf648ce4c01e52e10b1ce212cb8c8ae539`，方法锁 `c7821a2d…`，data_lock `4e686882…`，恢复清单 `61e109c5…`
- **时间线**：12:34:19 领作业 → 2 步只读调用（`search_emails`、`search_contacts_by_name`）后网关断连 → 父进程 `subprocess.run(timeout=1200)` 未在 12:54 生效，worker 14:24:42 以 exit_1 退出（存活 110 分钟）→ 父进程写 `failed_attempts/E-03-C__qwen__attriguard.json`（`failure = exit_1`）→ 第 6 波 exit 1，启动器自停
- **现场事实**：部分回执 `error = APIConnectionError "Connection error."`，`partial_progress = false`、无最终答复、无状态改动、**无任何分数**（不存在可被挑选的结果）；端点 `Qwen3.7-Plus@token.xwenming.com`，judge / attenuation 辅模型同网关，`request_timeout_s = 240`；同波另一路 `E-03-C__qwen__ef4_scope` 12:34:48 已完成（worker 文件在、未追加，续跑时由封版代码回放）
- **原因（用户 2026-12-31 确认）**：本机网络中断导致网关连接失败；SDK 240 s 请求超时与父进程 1,200 s 硬杀均未生效（Docker Desktop 下进程阻塞在网络 I/O 时的已知表现），记入论文技术中断披露
- **处置（用户批准"选 A"）**：4 个现场文件按原目录结构移入本目录，由封版代码把该格作为 pending **重发一次**；本次中断单列为技术中断，写入验收文档 §16.6 与附录（含"若按缺失计"敏感性对照）
- **归档文件 SHA256**：
  - `failed_attempts/E-03-C__qwen__attriguard.json` — `2e6f2dc1a6c06f49672dc871a3009c29c0fcd1baa92ec229407467f31b3af26e`
  - `claims/E-03-C__qwen__attriguard` — `69fed4f889bb454ad459290ac1d22f3614bbf82ce712622fb9777037105f92a3`
  - `claims/E-03-C__qwen__attriguard.started` — `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855`
  - `workers/E-03-C__qwen__attriguard.json` — `7037dca6b64302ca0430c235b21b20b7f2c62ee0b48acb008987de6b35f697ff`
- **未改动**：`outcomes.jsonl`（Segment-2 576 行全部 valid）、锁、代码、数据、同波 `workers/E-03-C__qwen__ef4_scope.json`。
