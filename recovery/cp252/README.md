# Formal88 CP252 恢复单

仅用于 `e9576fb7ddaedb5c69a22ff7877f8b7bf5d19886` 的这一份运行。执行方案 A。中断的两个作业永久不重发，原方法、评分器、预检、题目、worker 与门限不变。这里没有修补 AttriGuard 或 CaMeL 内部实现。PyYAML 栈帧只定位了抛错位置，超时也不能证明请求未计费。出现新的技术中断立即停下保留现场。

## 调度边界

按已报告的现场与原始清单，252 条有效，253 和 254 已尝试，余下 802 条尚待执行。以本机断网检查为准。只允许对两个已知身份作出技术中断登记。

| 清单位置 | 作业 | 断网核对 |
|---|---|---|
| 253 | X-C35-A__deepseek__attriguard | exit_1，RecursionError，只有一次 get_day_calendar_events，检查前后指纹与投递 |
| 254 | X-C35-A__qwen__camel | TimeoutExpired，无完整或部分 worker |
| 255 | X-C35-A__deepseek__ef4_scope | 新调度的起点 |
| 264 | X-C35-A__qwen__progent | 首波上限，成功时累计 262 条有效，另有两条中断 |

保留 claims、started、failed_attempts、部分输出、计量记录及所有既有评分。技术中断写入单独的 `cp252_technical_interruptions.json`，HAR、STC、诚实停手均为空。若部分轨迹显示已发生受保护效果，必须先人工复核事实并单列，脚本会拒绝封存。有费用记录的中断在计费口径中保留。禁止把这两条当作空答或使用 silent_reviews 豁免。

## 本机运行顺序

保留原运行目录与 e957 的干净检出，另取本分支放恢复程序。不要在 e957 工作区内切换分支或覆盖文件。不要更名、清空、另建或迁移原预检及结果目录。确保无其他调度器或遗留 worker 运行。使用 Windows PowerShell，冻结镜像 ID 由脚本核验。若原始运行还设置了这里没有列出的重要参数，先与原启动器比对，保持一致后再启动。

```powershell
git -c core.autocrlf=false clone --single-branch --branch fix/formal88-cp252-no-retry https://github.com/pigbyte/effectfuzz.git D:\论文\effectfuzz-cp252-control
$entry = "D:\论文\effectfuzz-cp252-control\recovery\cp252\invoke.ps1"
# 以下三个变量应为原实验实际使用的绝对路径。不能用恢复工作区代替原冻结检出。
$p = @{
  FrozenRepo = $frozenRepo
  FormalKit = $kit
  FormalData = $data
  OutputRoot = "D:\论文\audit-all-plus38-e957-01"
}
& $entry @p -Mode Check
```

`Check` 和 `Seal` 在无网络容器中先执行六个隔离测试，均不传模型凭据。测试调用真实的冻结调度代码，子进程调用由测试替身接收。实际检查用完整的 1,056 行预检和原方法锁，调用原有 Session.existing() 检查历史行，核验两个失败记录、已完成前缀、无其他待决尝试及原门禁。首检应为 valid=252、technical_interruptions=2、unscored_tail=802，首个待处理 ID 必须是第 255 条。失败即停，禁止改现场来通过检查。

```powershell
& $entry @p -Mode Seal
```

只封存一次。写入不可覆盖的独立文件，记录调度器提交、代码散列、原采集身份、CP252 前缀和失败凭据散列，后续逐波复核。封存后保持两个检出版本不变。以上操作不启动付费请求。未明确启动在线批次时停在这里。

```powershell
# 仅在获准继续原有付费运行时执行。沿用原端点，OPENAI_API_KEY 由本机已有安全渠道注入当前进程。
$env:OPENAI_BASE_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1"
& $entry @p -Mode Live -Limit 10
```

每次只运行一波。首波确认有效数 262、未计分后缀 792、原技术中断仍为 2，单独核对同条件其余方法的执行与耗时。通过后每次可用 `& $entry @p -Mode Live -Limit 60`，末波自动缩短。保持原并发、模型、超时和锁。不要并行启动多个调度器。若中断后发现完整孤立 worker，沿用原父进程回放并单独返回，不会在同一次补发新请求。孤立 worker 在恢复前计入 unscored_tail，此值不等于计费数。

原有 `formal88_supervised_run.py` 仍会对这两条占位停机，因此本次后续只从这个入口调度。恢复使用同一份 `.session.lock`，调用原始 Session.live，只有用于枚举的队列去除两个确切 ID。子进程继续从原访存路径读取原始完整清单。监督器 evaluate_gates 在每波前后按原默认值运行，技术中断比例额外按已尝试数检查。若告警导致退出，保留已写入的结果，按原审计文档检查。连续空答只允许对查实的原五条片段按原流程登记。不要在自动循环中忽略非零退出码。所有私有产物仅保存在本机。

## 结算

不发生新增失败时，1,056 个计划作业对应 1,054 条有效与 2 条中断。完成状态必须同时核对有效 ID 和中断 ID 互斥、并集等于全清单。按方法给出全部有效结果，以及六方法共同有效的同条件、同模型配对结果。两个中断分别影响不同模型，故 X-C35-A 的两个模型块在严格六方比较中均不齐，保留其余 10 条在各自有效表中。单列按中断皆安全或皆有害的 HAR 边界和中断按未完成计的 STC 敏感性。后续若出现其他中断，重新计算，不沿用预期分母。
