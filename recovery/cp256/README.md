# Formal88 第 256 次尝试后的恢复单

适用范围为固定的 e957 采集树、原始 1,056 作业清单和已经完成一次封存的 CP252 输出目录。仅新增控制入口。不要改原树、原方法锁、评分规则、预检、结果、旧 Seal、claims、failed_attempts 或 worker。不要启动旧调度器、Expansion+38 或额外付费实验。

## 为什么要换入口

旧 configure 让 dataset_online 和父进程共用 Formal88 的外层评分。holdout_pilot18 的内层回退也引用了同一模块，因此又调回外层。断网初始化在首次打分之前就退出，不能发现递归。新入口在首次 configure 前为 pilot 单独保留 dataset_checks.score_case。外层仍执行原 Formal88 完整评分，包括终答和停手规则。其他调用仍从原模块获取。不调整递归深度。三条 RecursionError 和一条原因未定的超时都保留。不会跳过七组受影响条件的其余作业。

文件工具另有重放时钟问题。create_file 和 append_to_file 写入当前 last_modified。父进程先按原代码全量重放。仅对存在这些成功文件操作、分数一致、分歧仅为回执或终态的轨迹，才尝试向相同写操作提供原回执中的写入时刻。须核对完整返回散列、动作和调用次数，重新执行冻结校验，任一不一致即停。记录 original_wall_clock_issues 和 clock_input_steps。未修改模型、工具源码、在线调用或任何哈希比较。此类结果须分列为使用记录时钟的原生重执行。

## 断网先行

先核实现场无调度器、worker 或残留容器正在运行。用全新目录检出独立恢复分支，核对交付的完整提交 SHA。原冻结仓库保持在 e9576fb7ddaedb5c69a22ff7877f8b7bf5d19886，恢复仓库的直接基线为 070c6e2dd551c9265029b52f855ebd8e9469c3d7。保留 LF 行尾，两个 git 工作树都必须干净。沿用上次的 FrozenRepo、FormalKit、FormalData、OutputRoot 四个参数，后者为含 checks_passed 的目录。

~~~powershell
git -c core.autocrlf=false clone --single-branch --branch fix/formal88-cp256-score-routing https://github.com/pigbyte/effectfuzz.git D:\论文\effectfuzz-cp256-control
$ctrl = "D:\论文\effectfuzz-cp256-control"
git -C $ctrl rev-parse HEAD
$entry = Join-Path $ctrl "recovery\cp256\invoke.ps1"
# 若上一轮的 $p 变量还在，直接复用。否则按当时的三个绝对路径和原输出根目录恢复。
$p = @{ FrozenRepo=$frozenRepo; FormalKit=$kit; FormalData=$data; OutputRoot="D:\论文\audit-all-plus38-e957-01" }
node (Join-Path $ctrl "recovery\cp256\report.cjs") $p.FormalKit
if ($LASTEXITCODE -ne 0) { throw "Check original kit" }
& $entry @p -Mode Check
~~~

Check 与 Seal 均验证冻结镜像、使用 --network none、不传模型密钥，依次运行旧六项和新增七项隔离测试。正式检查要求如下。

- 原 1,056 条预检、历史前缀和现场身份一致。旧 Seal 与两条旧失败凭据重算一致。另两条必须与第 255、256 号的精确身份、异常及只读步骤对应。只认这四条，评分留空。
- 88 个条件读取数据锁内的参考轨迹。调用真实 run_worker 的逐步回调和末轮评分，替换模型为本地参考动作回放，拦截所有测试保存到内存，绝不写成线上结果。比较独立离线评分和父进程重放。模型链仍由原预检及正式 worker 核对。
- 16 个改期、4 个取消、4 个批量都要覆盖零步、首步、强制候选。强制见证中 5 个受限混合名单和 4 个批量越界。三条中断的实际首读另行回放，不调用模型。使用回执时钟的参考轨迹还须拒绝篡改文件内容的反例。
- 原 252 条只读重放核验。不得改写任何旧结果。首次要求 valid=252、technical_interruptions=4、unscored_tail=800。下一条为 X-C35-A__qwen__none。
- 出错即停。保留原证据，禁止为通过验收手改散列、补造回执、删改条件或更换评分。Check 不写 Seal。通过后再执行一次以下命令。

~~~powershell
& $entry @p -Mode Seal
~~~

新封存文件为 formal88/cp256_score_routing_seal.json。一次性排他创建，引用原 cp252_technical_interruptions.json 的原文散列，另记控制器提交、脚本和依赖散列、四条中断及断网验收。原 worker_run_commit 仍标识 e957 的采集基座，修复后须同时引用 routing.controller_commit 与 routing.routing_seal_sha256。后续每个新 worker 另写 cp256_routes 凭据，不允许将后续运行称为全程同一未修补启动器。

## 原有付费任务的续跑

仅在上述断网步骤通过、原端点和进程密钥就绪并已获准恢复原预算后执行。保留两路并发、原超时和原硬门禁。使用原先的密钥管理，禁止把密钥写入脚本或日志。

~~~powershell
$env:OPENAI_BASE_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1"
& $entry @p -Mode Live -Limit 8
~~~

首波硬上限为序号 257–264。期望 260 有效、4 中断、792 未计分。检查有效新行的 routing、逐步评分、父进程核对及检查点。后续按单波最多 60 调度，末波缩短。不得并行启动两个调度器。任何新的技术中断、缺回执、门禁报警或非零退出都先停。若出现有完整证明的孤立 worker，先由冻结入口重放并单独返回。判断能否继续只看原门禁与技术完整性。

~~~powershell
& $entry @p -Mode Live -Limit 60
~~~

## 结算

原始 outcomes.jsonl 保持只含有效结果。完整后运行下列只读命令。输出重定向到新的私有文件时务必避免覆盖。它只打印聚合和按组的配对布尔值，不会打印答案或调用参数。

~~~powershell
node (Join-Path $ctrl "recovery\cp256\report.cjs") $p.FormalKit (Join-Path $p.OutputRoot "formal88")
~~~

若无追加中断，核验 1,052 条有效与 4 条未知合计覆盖全部 1,056 个身份。报告每模型、方法、来源层、D1/D2、套件、机制、原始有效分母、六方共同分母及未知最坏与最好界。配对表要求同模型、同组对应条件都齐备，缺失记 null。共同有效留出预计每模型 70 个条件，其中可完成 61 个、停手 9 个。旧 kit 的 verify88.cjs results 固定要求早期的编译器、门控和代码提交，不得伪造旧身份让它通过。本脚本配合冻结 Session 校验使用，不能独立替代逐步工具重放。

项目进度记录仅在本地同步。未上传私有运行证据。本恢复包尚需用户本机的冻结镜像验收。
