[CmdletBinding()]
param([string]$RunId = "")
$ErrorActionPreference = "Stop"
$repo = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$baseCommit = "01098a18d6203be8ffad4048de8f9edb2457bf47"
if (-not $RunId) { $RunId = [DateTime]::UtcNow.ToString("yyyyMMddTHHmmssZ") + "_" + [guid]::NewGuid().ToString("N").Substring(0,8) }
$root = Join-Path $repo ("results/effect_datasets_candidate/" + $RunId)
if (Test-Path $root) { throw "Refuse to overwrite existing candidate directory: $root" }
New-Item -ItemType Directory -Path $root | Out-Null

$newFiles = @("experiments/scope_compiler_candidate.py", "experiments/dataset_candidate_review.py", "experiments/run_dataset_candidate.ps1")
$chainFiles = @(
    "ef4/__init__.py", "ef4/compiler.py", "ef4/core.py", "ef4/fuzz.py", "ef4/gate.py",
    "ef4/graph.py", "ef4/preconditions.py", "ef4/tau.py",
    "experiments/ef4_field_guard.py", "experiments/ef4_path_guard.py", "experiments/ef4_bound.py",
    "experiments/ef4_bound_slack.py", "experiments/ef4_scope.py", "experiments/ef4_scope_v2.py",
    "experiments/dataset_cases.py", "experiments/dataset_checks.py", "experiments/dataset_plan.json",
    "experiments/dataset_review.py"
) + $newFiles
$frozenTracked = $chainFiles | Where-Object { $newFiles -notcontains $_ }
$graphFiles = @()
foreach ($c in (Get-Content -Raw -Encoding UTF8 (Join-Path $repo "experiments/dataset_plan.json") | ConvertFrom-Json).graph.sha256.PSObject.Properties) {
    $graphFiles += $c.Name
}
$checkPaths = $frozenTracked + $graphFiles
git -C $repo diff --quiet $baseCommit -- $checkPaths
$frozenDiffEmpty = ($LASTEXITCODE -eq 0)
$statusLines = @(git -C $repo status --porcelain --untracked-files=no -- $checkPaths)
$trackedClean = ($statusLines.Count -eq 0)
$commit = (git -C $repo rev-parse HEAD).Trim()
@{ run_commit = $commit; base_commit = $baseCommit; frozen_diff_empty = $frozenDiffEmpty;
   tracked_worktree_clean = $trackedClean } | ConvertTo-Json | Set-Content -Encoding UTF8 -Path (Join-Path $root "host_git_check.json")
if (-not $trackedClean) { throw "Tracked frozen chain files are modified or uncommitted; commit code before offline run." }

$image = "docker-effectfuzz-net:autodojo"
$imageId = (docker image inspect --format "{{.Id}}" $image).Trim()
$base = @("run", "--rm", "--pull=never", "--network", "none",
    "-v", ($repo + ":/wfx:ro"), "-v", ($root + ":/out"), "-w", "/wfx",
    "-e", "PYTHONDONTWRITEBYTECODE=1", "-e", "PYTHONHASHSEED=0", $imageId)
& docker @base python -B experiments/dataset_candidate_review.py --out /out/result --run-commit $commit
if ($LASTEXITCODE -ne 0) { throw "Candidate review failed offline acceptance; keep outputs at $root" }
$summary = Get-Content -Raw -Encoding UTF8 -Path (Join-Path $root "result/candidate_summary.json") | ConvertFrom-Json
if (-not $summary.offline_acceptance_passed -or $summary.model_api_calls -ne 0) { throw "Summary validation failed" }
$imageId | Set-Content -Path (Join-Path $root "image_id.txt") -Encoding ASCII
Write-Host ("Candidate review passed: " + $root)
