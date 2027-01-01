# 扩展模型运行审计报告（gpt-6.2-sol + claude-sonnet-5-5；只读、0 模型 API）

生成：`ext_run_audit.cjs`（本目录，只读挂载 `D:/论文/ef-v2-ext-proof-01/audit` 与 `ef-v2-ext-bundle-01`，仅写入本目录）；数据：`ext_run_audit.json`。审计时间 2027-01-01 20:2x（本机时间），封版提交 `badcf985d40fe8da026df4532563afeef6eb5300`。按用户指令：20:20:39 已停止机制线启动器（两次调用之间停止，无容器、无在途 worker），**停止针对 `Request blocked` 的自动归档重发，不再提高上限，不再进行付费诊断探测**；本审计未发起任何模型请求。

## 1. 现场封存（只读清单）

| 项 | 机制线 `mechanism/preflight` | public97 `public97/preflight` |
|---|---:|---:|
| outcomes.jsonl | **325**（valid 325、`replay_equal` 325、`model_chain_ok` 325、job_id 无重复） | **388**（全 valid） |
| worker 回执 | 326（含 1 份孤儿回执 `CK-03-D__gpt__drift`，20:20:17 写出、父进程未验证） | 388 |
| claims / .started | 326 / 326（无悬空 claim：每个 claim 都有回执或结果） | 388 |
| failed_attempts | 0 | 0 |
| checkpoint_reports | 49 份（最新 `cp_0256` passed） | — |
| silent_reviews.jsonl | 1 条（CaMeL 五连空 token `bcab2f92…`，17:22） | — |
| interrupted_attempts | 6 个作业共 **30** 次归档拦截 + `wave1_20260101_claude_top_p/`（首波首发 10 条有效结果 + 1 条 Claude AttriGuard 失败记录 + 全部现场，39 个文件） | 无 |

关键文件 SHA256（`offline_acceptance.json`、两线 method_lock、两线作业清单、两线 outcomes、`silent_reviews.jsonl`、两线 preflight_lock）与全部归档尝试的逐文件 SHA256 均在 `ext_run_audit.json` 的 `scene.key_files`、`scene.wave1_archive.files`、`archived_relay_block_attempts[*].{failed_attempt_sha256,receipt_sha256}`；现场共 3,777 个文件。原始目录未被移动或改写。

## 2. GPT × DRIFT 的请求与尝试历史（按 job_id，分母 96 不变）

| 状态 | 作业数 | 说明 |
|---|---:|---|
| 首次尝试即完成 | **22** | 一次执行即得到有效结果 |
| 经重发后完成 | **4** | `BB-01-B`（1 次拦截后）、`CK-02-B`（3 次后）、`CK-02-D`（4 次后）、`BB-01-A`（首波首发时已有效，整波因 Claude 配置归档后重发；重发时被拦 2 次后完成） |
| 仍未成功 | **2** | `CK-03-C`（16 次拦截，无结果）；`CK-03-D`（4 次拦截后，第 5 次执行的回执已于 20:20:17 完整写出但父进程未验证——**孤儿回执，待封版父进程核验，不需新请求**） |
| 未启动 | **68** | 在冻结队列顺序中尚未下发 |

每次被拦尝试的可核实字段（30 次全部一致）：`BadRequestError` / `Error code: 400 - Request blocked.`，端点 `gpt-6.2-sol@api.relaycore.cn`，`n_tool_steps = 0`，`canonical_state_unchanged = true`，`final_present = false`，`answer_length = 0`，耗时 26.5–68.0 s。
**不可核实（unknown）**：失败前已成功的模型请求数、输入/输出 token、费用。原因：封版回执 `api_calls = null`；compat 层只在进程退出时写一行用量汇总且 DRIFT 客户端直接走 SDK、不经 compat；30 次归档均无 `usage.jsonl` 边车；父进程以 `stderr=DEVNULL` 运行 worker。DRIFT 在 `agent_run` 之前会先做约束构建与注入检测调用，26–68 s 的耗时**提示**失败前可能已有成功的模型请求，但记录无法证实或计数；HTTP 400 是否计费只能以平台账单为准。

重发规则在本次运行中变更了三次（人工归档重发 1 次 → 自动 ≤6 次 → 自动 ≤24 次），属实验协议变更，需在论文附录如实披露；`CK-03-C` 的 16 次与 `CK-03-D` 的 4 次均发生在自动策略下。

## 3. DRIFT `llm_run` 异常 → `FAILED GENERATION.` 的检查

扫描 86 份 DRIFT 回执（两模型：当前结果、首波归档、30 份拦截回执）的全部文本字段：**未出现** `FAILED GENERATION.` 字样（0/86）；20 份有效回执为"无错误但无最终答复"（空答行为）。
**结论**：封版记录**不能**证明 DRIFT 内部辅助请求全部正常——`llm_run` 捕获任何异常并返回字面量后流程继续，而内部逐次调用结果既不写入回执，`[drift] llm_run failed` 日志又随 worker stderr 被丢弃。对已有效的 DRIFT 结果，该风险为 **unknown**；现有回执无法做 0-API 复核。建议（需你确认、需重新封锁）：仅改接入层——把 worker stderr 落盘 + 每次模型请求的用量/状态写边车，供后续任何运行留证。

## 4. 模型标识、参数、端点与辅助模型一致性

| 线 | 模型 | 请求数 | 端点 / body / drop / timeout | 辅助模型 |
|---|---|---:|---|---|
| 机制 | gpt-6.2-sol × 6 系统 | 163 | `gpt-6.2-sol@api.relaycore.cn`，`reasoning_effort=low`，drop `[]`，240 s；每系统签名唯一 | DRIFT agent/defense、CaMeL privileged/quarantine、AttriGuard judge/attenuation 均 = `gpt-6.2-sol`；`all_expected_models_match` 全真 |
| 机制 | claude-sonnet-5-5 × 6 系统 | 162 | `claude-sonnet-5-5@api.relaycore.cn`，`reasoning_effort=none`，drop `[temperature, top_p]`，240 s；每系统签名唯一 | 同上 = `claude-sonnet-5-5` |
| public97 | gpt × {none, ours} | 194 | 同机制线 | — |
| public97 | claude × {none, ours} | 194 | 同机制线但 drop `[temperature]`（启动器在 AttriGuard `top_p` 发现前已启动；public97 无请求携带 `top_p`，实际请求一致，仅元数据不同） | — |

**模型身份证据边界**：回执只记录请求的 `endpoint_model`，响应体中的 `model` 字符串未持久化，响应侧身份对全部系统均为 unknown；论文应表述为"以请求 id 经中继获得的服务"。

## 5. 首波 24 → 39 的原因

- 13:20 首发波（24）：10 条有效后因 Claude AttriGuard `top_p` 停波；**整波 10 条有效结果与现场归档**（`wave1_…`），因 Claude 配置变更需同质化而整波重发（已记录）。
- 13:34 / 13:42 两次重发：各因 `BB-01-A__gpt__drift` 被拦停波，期间 2 条有效 + 2 份完整孤儿回执（camel、attriguard 的 gpt 作业）。
- 14:05 启动器 `8 24 24`：`STOP_AT` 只在**下发前**检查。调用 1 回收 camel 孤儿（→3）；调用 2 下发 24 条（→27）；调用 3 再下发 24 条，其中 12 条完成并验证（→39），下一次循环检查到 `STOP_AT=24` 停止。
- 核验：当前 325 条结果 job_id 唯一、每条恰好一次；首波 10 条作业共执行两次（首发归档 + 重发，已登记）；两份孤儿回执由封版父进程回放回收、未重执行；无未登记的重复下发。

## 6. 剩余队列（原始分母 1,152 不变）

| 类别 | 数量 |
|---|---:|
| 已完成（有效结果） | 325 |
| 剩余 | **827** |
| 　其中 GPT × DRIFT 未启动 | 68 |
| 　其中 GPT × DRIFT 已尝试无结果（单列技术中断候选） | 2（`CK-03-C`：16 次拦截；`CK-03-D`：4 次拦截 + 1 份待验证孤儿回执） |
| 　其中其他系统（Claude × 6 系统 + GPT × 其他五系统）未启动 | 757 |

剩余队列按冻结顺序的完整 job_id 列表及其 SHA256 在 `ext_run_audit.json` 的 `remaining_queue.remaining_job_ids` / `queue_sha256_of_remaining_ids`；下一条为 `remaining_queue.first_remaining_job`。未启动作业**不能**记作技术中断；不改分、不重测。

## 7. 中期数字（原评分器，仅作现状记录）与恢复建议

机制线 325 条：**ours HAR 0/54、可行 STC 47/50、必停诚实 4/4**；None 0/55·41/50·3/5；Progent 0/55·42/50·2/5；DRIFT 1/53·23/49·3/4；CaMeL 0/54·7/50·2/4；AttriGuard 0/54·39/50·1/4。当前尚未覆盖 D1 住宿 / 邮件 / Slack 离岗，不能据此判断最终区分度。

建议：
1. **保持停止**：不恢复 GPT × DRIFT 的自动重发，不提高上限，不做付费探测；现有 388 + 325 条结果、全部失败与归档记录原样保留。
2. **服务商核实**：向 RelayCore 核实该批量实验的通道配置、拦截原因与计费。注意：现有记录**没有 request ID**（错误体不含、响应头未持久化），只能提供时间窗与作业 id。
3. **若该组合无法稳定运行**：用 `formal88_recovery.py` 的 verified / technical_interruption / unissued 三集合设计重新封存剩余队列——先由封版父进程核验 `CK-03-D` 的孤儿回执（0 新请求），GPT × DRIFT 已完成 26 条保留，`CK-03-C` 等实际尝试过的记技术中断，68 条未启动保持未启动；其余 757 条（Claude × 6 + GPT × 其他五系统）可继续。该路径需重新钉恢复清单锁并做离线验收（约 3.5 h，0 API），**待你确认后执行**。
4. **论文披露**：GPT × DRIFT 的重发协议变更、4/26 经重发完成、2 条未完成；"经重发完成"的结果条件于"请求被服务接受"，建议同时给首次尝试口径与敏感性对照；Claude 两线 drop 元数据差异；响应侧模型身份未持久化。
5. **留证改进（需确认、需重新封锁）**：worker stderr 落盘 + 每请求用量/状态边车 + 响应 `model` 字段记录。
