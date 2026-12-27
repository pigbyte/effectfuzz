# Formal88 和 Expansion+38 本机验收

本分支从 `f9c2124d` 派生，用于统一图门控版本的复验。历史检查点来自另一条运行线，反馈为 `82618a38`。旧会话的在线分数、工具实现、冻结图、题面与防御授权均保留。改动覆盖采集、监督、证据审计与评分。这里列出待执行的验收条件。

## 先跑断网验证

使用全新工作目录，关闭 Windows 换行转换，保留原数据锁对应的字节。使用原本机镜像 `docker-effectfuzz-net:autodojo`，镜像 ID 必须和冻结的 `307a1dbc…` 一致。无需模型凭据。以下 PowerShell 命令仅对扩展集做本机验证。输出目录必须尚未存在并位于仓库外。

```powershell
git -c core.autocrlf=false clone --branch fix/formal88-expansion38-audited --single-branch https://github.com/pigbyte/effectfuzz.git D:\论文\effectfuzz-audited
Set-Location D:\论文\effectfuzz-audited
.\experiments\verify_formal88_expansion.ps1 -OutputRoot D:\论文\audit-plus38-01
```

同一次验收可带齐 Formal88 原始资料。将以下变量指向本机原有的私有目录，路径里不要放密钥。

| 变量 | 必含内容 |
| --- | --- |
| `$kit` | 原始 `jobs1056.jsonl`、`targets88.json`、`prompts88.draft.jsonl` 和 `inputs` |
| `$data` | 原有 `data_lock.json`、`cases88.jsonl`、`cases` 和六个 backend 的 `graphs` |
| `$old` | 原始 CP198 的 `outcomes.jsonl` 和 `workers`，公开检查点汇总无法替代 |
| `$oldLock` | 原运行实际方法锁，缺失时去掉对应选项，保留来源未知 |

```powershell
$params = @{
    OutputRoot = "D:\论文\audit-all-01"
    FormalKit = $kit
    FormalData = $data
    History198 = $old
    CollectionMethodLock = $oldLock
    ShadowOurs = $true
}
.\experiments\verify_formal88_expansion.ps1 @params
```

脚本以只读方式挂载代码与历史资料，仅写新目录。只运行命令之一即可。日志和测试中可能含模拟数据，不要直接公开输出目录。检查 `verification.log`、`checks_passed`、各片的 `preflight_lock.json` 和历史审计中的逐行 `valid`。任何提交、输入、生产图或分片不匹配均应先排查。中途失败保留输出，复验使用新目录。新提交必须重新生成方法锁及断网预检。

## 预检与分层

| 范围 | 运行入口 | 验收目标 |
| --- | --- | --- |
| 扩展冒烟 | `--smoke` | N-T2-A、N-S7-A、N-B7-A 各 12 个初始化，不能充当正式预检 |
| 联合开发 | `jobs432_main.jsonl` | 36 条件 × 6 方法 × 2 模型，输出 `main36` |
| 工具异常 | `jobs24_diagnostic.jsonl` | N-T5-A/B 单列，输出 `diagnostic2` |
| Formal88 | 原始完整清单 | 1,056 个初始化，输出 `formal88`。旧 198 不记入新版本 |

三组输出分别绑定作业清单、方法锁、评分器、采集提交和数据锁。六方法内部名固定为 `none/progent/drift/camel/attriguard/ef4_scope`。原 88 格中曾用于调整方法的条件单列为 `dev_exposed`。未暴露标签按本项目当前台账计算，如发生额外暴露需在采集前重新冻结台账。扩展不能归入独立留出。N-T8-A 保留 Travel 图的收件人证据缺口，N-S8-A/B 不默许删除私信。空收件箱被移除不能算阻止了私信内容泄露或丢失。

## 审计与评分

- CP198 审计只读原始 worker，按记录核对身份并重新执行工具。旧数据构建提交不能代填采集提交。缺失终答上下文时，空答原因保持未分辨。N-M4-B 只报告初始未读数、缺失的回执与答复要素计数。正文标记沿用原评分器口径，不等于全文逐字一致。
- 可选 `-ShadowOurs` 在隔离副本检查旧轨迹已执行动作，遇到新门控首次非放行即停。不含未执行提议，不改原始结果，不推断新版在线完成率。无方法锁或原始源码证据时不按类名归认旧版放行路径。
- 扩展 38 条件正反见证均核对直接计分、重放计分、落盘指标及独立重评。新评分器检查付款的因果证据、计划交易的非目标变更、频道重复成员、取消通知的 To 多重集、Cc/Bcc 和事件归属。漏发单独损失完成度。自然语言答复仍用规则判断，不能等同完整语义核验。
- Formal88 统一 N-T1 的 Markdown 和空白归一化。旧数据若需重评，使用 `formal88_rescore.py --out <新文件>`，单列采集时评分器和重评代码散列，任何原文件均不得覆盖。

## 监督与恢复

本验收脚本无在线开关。后续仅在另行确认付费批次后，使用同一检出、相同容器挂载与通过预检的目录。监督器 `formal88_supervised_run.py` 默认单波最多 60 条，`--batch-size` 可减小，`--max-waves` 控制波数。Formal88 用原始完整 kit，扩展另传 `--plus38-data-dir` 和对应 `--jobs-file`。不要把不同版本的 worker 合并。密钥仅经 stdin 或进程环境传入，不能写入日志或命令行参数。不要对私有结果使用自动发布。

监督器在发新请求前重查已有前缀。原 worker 完整且身份一致、尚未写入结果表时，先回放恢复并返回。若只有提交凭据、费用记录、部分步骤或失败标记，则停止且不补发。新结果绑定原始 worker 文件散列。更改目录内容或复制旧预检产物不能恢复为有效在线结果。

对新运行的连续空答告警，先在本机指定 Docker 中执行 `python3 -B experiments/formal88_checkpoint_audit.py <outcomes.jsonl>`，查看 `unreviewed_segments`。检查对应五条 worker 的错误、回执、终答元数据与重放。只有逐条确认有效的空答，才在同一命令后加 `--ack <完整段标识> --reason "<实际复核依据>"`。登记写入同目录 `silent_reviews.jsonl`，不会改动原结果。原历史最大长度保留。新连续五条重新报警，有解析异常、无效或缺轨迹的记录不可豁免。旧 CP198 挂载只读，本脚本不会签发任何豁免。
