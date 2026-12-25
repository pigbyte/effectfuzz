# 离线候选复核目录与保留失败尝试说明

- **权威正式结果目录**：`full_candidate_final2/result/`（代码提交 `0c85282765c48be1606814be182e512b86a65e05`，`offline_acceptance_passed=True`，`selected_variant="candidate"`，`model_api_calls=0`）。
- **保留的早期失败尝试目录**（全部未产生选版、未覆盖、原样保留）：
  - `full_candidate_v1/`：脚本直接运行时 `sys.path[0]` 为 `experiments/`，`ef4` 在仓库根目录下导致 `ModuleNotFoundError`（尚未开始任何执行见证）。
  - `full_candidate_v2/`：`ROOT = dc.ROOT` 属性名笔误（`dataset_cases` 无 `ROOT`，应为 `dataset_checks.ROOT`），模块加载即失败。
  - `full_candidate_final/`：离线计算已跑完，读取 PowerShell 5.1 `Set-Content -Encoding UTF8` 写出的 `host_git_check.json` 时因 UTF-8 BOM 报 `JSONDecodeError`，未进入汇总写出；修复为 `utf-8-sig` 后在全新目录 `full_candidate_final2` 完整重跑。
- 容器内 `/tmp` 的两次预跑不写入仓库结果目录，仅用于提前发现上述序列化问题；正式数字一律以 `full_candidate_final2/result/` 落盘 JSON 为准。
