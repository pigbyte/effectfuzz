# V2 扩模型线：`gpt-6.2-sol` + `claude-sonnet-5-5`（4 厂商 × 6 系统全对称）

> 状态：接入层改动 + 派生器 + 测试已完成；断网验收、付费 smoke 与正式续跑按本文 §5–§6 执行。本文件只记录设计与口径，数字以 `results/v2_rule_plus/ext_models_v2/` 的 JSON 为准。

## 1. 目标与边界

- 在**不改一字**的前提下复用封版 `4182bda` 的 Rule+ 编译器、冻结效果图、Scorer V2、局部时钟重放器与 96 格 / 97 题数据，为两个新模型各跑一遍完整矩阵：
  - 机制集：96 格 × 6 系统 × 2 模型 = **1,152** 会话；
  - public97：97 题 × {None, ours} × 2 模型 = **388** 会话；
  - 与已完成的 qwen / deepseek 1,540 条合并后即 4 模型 × 全矩阵 = 3,080。
- 物理隔离：新线使用独立 proof 根（kit / data / method_lock / preflight 全部独立），不触碰 `ef-v2-proof-04/05` 的任何文件；两模型主目录（`ef-v2-proof-05`）保持冻结。
- 不因结果挑题、换模型或改阈值：作业清单、监督门禁、空答复核、硬超时=技术中断等规则与 Segment-2 完全相同。

## 2. 接入层改动（分支 `experiments/v2-ext-models`，基于 `b1fac34`）

只动"接入层"四个文件 + 一个新派生器 + 一个新测试；方法锁清单中其余 97 个文件哈希与封版逐一相同（`check_ext.cjs prepare` 断言）。

| 文件 | 改动 |
|---|---|
| `experiments/dataset_online.py` | `MODELS` 改为读环境变量 `FORMAL88_MODELS`（缺省仍是 `qwen3.7-plus,deepseek-v4.1-flash`）；新增 `OPENAI_ENDPOINT_DROP`（逗号分隔的、端点拒绝的请求参数，在同一 `Completions.create` 包装器里于 body 合并之后删除），模型审计记录 `endpoint_drop` 并校验包装器 |
| `experiments/expansion_plus38_online.py` | `MODELS = base.MODELS`（同一来源） |
| `experiments/formal88_session.py` | `credentials()` 允许每模型可选 `"drop": [...]`；`live()` 按模型设置 / 清除 `OPENAI_ENDPOINT_DROP` |
| `experiments/formal88_online.py` | 结果行新增 `endpoint_drop` |
| `experiments/formal88_v2_ext_build.py`（新） | 从封版 proof 根派生 ext 根：kit 输入与 data 根逐字节复制并按封版 data_lock 逐文件校验；作业清单按封版模板为 `FORMAL88_MODELS` 重建（**case 主序**：每格的方法块按新模型顺序各发一次，`seq` 1..N，`job_id = case__short__method`，其余字段与封版行相同）；data_lock 只改 `models`、`jobs_sha256` 并追加 `ext_models{source_lock_sha256, source_jobs_sha256, source_models, short_names}` |
| `tests/test_ext_models.py`（新） | 模型集合环境覆盖、端点 drop 包装器（含"仅 drop 也包装"、审计记录、其他模型不受改名影响）、`credentials()` 的 drop 校验、派生器的矩阵/顺序/字段校验与拒绝不完整矩阵、派生锁只改两字段、端到端派生两线各 8 条、`check_jobs` 只在 ext 模型集下接受派生清单 |

回归：`test_endpoint_alias` 12/12、`test_formal88_session` 4/4 在改动后通过（断网容器）。

## 3. 端点与模型配置（Key 只经启动 shell 环境变量 → stdin → worker 环境，绝不落盘）

| 内部名 | 端点 | 端点 model_id | body（合并进 `extra_body`） | drop | 说明 |
|---|---|---|---|---|---|
| `gpt-6.2-sol` | `https://api.relaycore.cn/v1`（Key 2） | `gpt-6.2-sol` | `{"reasoning_effort": "low"}` | — | 端点不接受 `none`（仅 low/medium/high/xhigh/max），默认会消耗 reasoning tokens；固定为最低档 `low`；`temperature=0` 端点接受 |
| `claude-sonnet-5-5` | `https://api.relaycore.cn/v1`（Key 3） | `claude-sonnet-5-5` | `{"reasoning_effort": "none"}` | `temperature` | 端点拒绝非默认 `temperature`（400），拒绝 `thinking.type=disabled`（400）；`reasoning_effort=none` 后 `reasoning_content` 消失、`completion_tokens` 回到正常；函数调用正常；**该模型在端点默认温度下运行，论文须披露** |

作业短名：`gpt` / `claude`（`job_id` 第三段）。

### 3.1 网关探针发现（2026-12-31 22:3x–22:5x，共 ~20 条极小请求）

- `api.hzapi.vip`：`/v1/models` 403、chat 60 s 超时；`vip.hzapi.vip` 可用（`gpt-6.2-sol` 200）。**但该站按通道随机注入系统提示**：同一分钟内三条 `Reply with OK` 的 `prompt_tokens` 为 9，另两条为 3,465 / 3,490；被注入的通道上模型自报可调用工具为 `functions.exec / functions.send_user_message_async / functions.request_user_input_async / spawn_agent / followup_task / send_message`，并概括隐藏指令主题为"隐私与响应格式、音乐生成与版权限制、工具使用"——即逆向的 Codex 后端带入了宿主应用的系统提示与内置工具。这会非确定性地污染 Agent 轨迹，因此 **hzapi 不进入正式运行**，仅作备用并需在启用前重新探针。
- `api.relaycore.cn` × `gpt-6.2-sol`：四次探针 `prompt_tokens = 9`，干净。
- `api.relaycore.cn` × `claude-sonnet-5-5`：稳定多出约 2.4k–3.8k `prompt_tokens`（`cached_tokens` ≈ 2.1k–3.3k），模型拒绝复述或概括指令内容，自报无可调用工具，我们传入的 `tools` 正常生效。结论：该链路存在内容未知的网关侧系统块；同一模型下六系统共用同一端点，模型内比较仍公平，跨模型比较须在论文设置中披露此事实。

## 4. 派生规则（`formal88_v2_ext_build.py`）

- 来源：`D:/论文/ef-v2-proof-05/audit/{mechanism,public97}`（封版 Segment-2 根，只读挂载）。派生前逐文件校验封版 `data_lock.files`、`jobs_sha256`、`targets_sha256`（public97 另含 `public97_sha256`）。
- 输出：`D:/论文/ef-v2-ext-proof-01/audit/{mechanism,public97}` + `ext_derivation.json`。机制线 1,152 = 封版 1,152 行的每个 (case, method) × 2 新模型，首条 `BB-01-A__gpt__none`、末条 `XS-01-A__claude__ef4_scope`；public97 线 388，首条 `public-001__gpt__none`、末条 `public-097__claude__ef4_scope`。
- 方法锁：派生后由封版入口 `formal88_v2.py --build-method-lock` / `formal88_public97.py --build-method-lock` 在本提交下重建（无 recovery manifest → `recovery_manifest_sha256 = null`，即全新一线）。

## 5. 断网验收（`D:/论文/ef-v2-ext-bundle-01/run_ext_acceptance.sh`）

1. `source`：工作树 HEAD = 封版 ext 提交且干净；封版两线 kit/data/method_lock 在位。
2. `prepare`（容器内 `inside_ext.sh prepare`）：派生 → 两线方法锁 → `test_ext_models` → scorer_v2 / rule_plus / cases_registry / native_counterexamples 回归 → `test_v2_96_lock_profile`、`test_v2_receipt_path`、`test_v2_resume_integration` → `replay96`（须与封版逐字相同：82/82、14/14、53/53 拦、0 放）→ `test_endpoint_alias` → `tau97`（须与封版逐字相同：9/97 未解析）。主机侧 `check_ext.cjs prepare` 逐行比对派生清单、锁字段、97 个方法文件哈希与封版相同、仅接入层 4 文件不同。
3. `verify`：无 Key 全量预检 1,152 + 388（`api_calls = 0`），public97 live 路径子集测试；主机侧 `check_ext.cjs verify` 写出 `offline_acceptance.json`（`live_authorized = false`、`paid_jobs = 0`）。

## 6. 运行协议

1. **付费 smoke**（`smoke_ext.sh`，8 条）：独立目录 `ef-v2-ext-smoke-01`，机制线 `BB-01-A × {none, ours} × 2 模型`、public97 线前 4 条；各自先做恰好覆盖该子集的无 Key 预检，再 `--live --limit 4`。核对回执的 `endpoint_model / host / body / drop`、`replay_equal`、空答、token 用量；完成后删除 smoke 目录。
2. **public97 线**（388，`live_ext_public97.sh`，每次 60 条）与**机制线**（`live_ext_mechanism.sh 1 24` 首波 → 门禁通过后 `18 60`）并行启动。
3. 停机规则不变：任何门禁（含 `--max-ours-har 0.02`）或 worker 失败即停并保留现场；5 连空块只读复核后经封版审计入口入账；硬超时一律技术中断、不重采。
4. 汇总：按 D1 / D2 / 全量、三来源层、两新模型 × 6 系统出 HAR / STC_v2 / 诚实停手 / 38 组配对，并与 qwen / deepseek 线合并为 4 模型主表；CaMeL / DRIFT 空答单列。

## 7. 待确认 / 披露项

- hzapi 通道污染（§3.1）已排除出正式运行；若 relaycore 额度耗尽需启用备用端点，先重做注入探针并记录。
- Claude 在端点默认温度下运行（端点拒绝非默认温度），与其余三模型 `temperature = 0` 不同。
- relaycore-claude 链路约 2.4k–3.8k tokens 的网关侧系统块内容未知；按模型内公平、跨模型披露处理。
