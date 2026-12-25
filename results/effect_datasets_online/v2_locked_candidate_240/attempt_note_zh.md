# 保留的预检尝试 `v2_locked_candidate_240`（未进入在线、0 模型 API）

- 本目录离线双模型预检本身全部通过（`qwen3.7-plus` 与 `deepseek-v4.1-flash` 各 `120/120`，`api_calls=0`），预检运行提交 `cfbe8912b162d6d49802facea1f1927d735478f0`。
- 在随后用该 RunId 启动第一批在线批次时，`run_compat` 在 `out.mkdir(parents=True, exist_ok=False)` 处报 `FileExistsError: /out`——因为 PowerShell 运行器已先创建 `compat_qwen3.7-plus` 目录再挂载为 `/out`。异常发生在创建 OpenAI 客户端与发起任何请求之前，因此：
  - 兼容性 API 调用次数 = **0**（`compatibility.json` 从未生成，`compat_qwen3.7-plus/` 为空目录）；
  - 在线数据集会话运行次数 = **0**（`live_*` 目录从未创建）。
- 随后还有一次误把 `-RunId` 写成 `v2_locked_candidate_240` 的启动（2026-12-25T15:42:27Z），被 PowerShell 在预检前以 `run_commit` 不一致（`cfbe891` vs 当时 `HEAD` `bfbe947`）立即拒绝，同样在 1 秒内退出、0 API 调用、未向本目录写入任何新文件。
- 修复：提交 `bfbe9478f13cf920dd83e401231b94f6bdeb61ad` 让 `run_compat` 和 `run_live` 允许已挂载空目录（`exist_ok=True`），同时保留对已有 `compatibility.json`/`report.json` 的拒绝覆盖检查。正式 240 会话改用全新预检目录 `v3_locked_candidate_240`（提交 `bfbe947`）从零运行，未重采样任何在线格。
