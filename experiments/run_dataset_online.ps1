[CmdletBinding()]
param(
    [ValidateSet("offline", "d2", "d1")][string]$Block = "offline",
    [ValidateSet("qwen3.7-plus", "deepseek-v4.1-flash")][string]$Model = "qwen3.7-plus",
    [string]$RunId = "",
    [int]$Workers = 4,
    [switch]$Run
)
$ErrorActionPreference = "Stop"
$repo = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$lockRel = "results/effect_datasets_candidate/full_candidate_final2/result/selected_version.json"
$image = "docker-effectfuzz-net:autodojo"
$imageId = (docker image inspect --format "{{.Id}}" $image).Trim()
if ($LASTEXITCODE -ne 0 -or -not $imageId) { throw "Local image missing: $image" }
$commit = (git -C $repo rev-parse HEAD).Trim()

$watch = @("experiments/dataset_online.py", "experiments/run_dataset_online.ps1", $lockRel)
git -C $repo diff --quiet HEAD -- $watch
if ($LASTEXITCODE -ne 0) { throw "Online runner or lock file has uncommitted changes; commit first." }
$untracked = @(git -C $repo ls-files --others --exclude-standard -- $watch)
if ($untracked.Count -gt 0) { throw "Online runner or lock file is untracked; commit first." }

$resultsRoot = Join-Path $repo "results/effect_datasets_online"
New-Item -ItemType Directory -Force -Path $resultsRoot | Out-Null
$BlockLower = $Block.ToLowerInvariant()

if ($BlockLower -eq "offline") {
    if (-not $RunId) { $RunId = [DateTime]::UtcNow.ToString("yyyyMMddTHHmmssZ") + "_online_" + [guid]::NewGuid().ToString("N").Substring(0,8) }
    $root = Join-Path $resultsRoot $RunId
    if (Test-Path $root) { throw "Refuse to overwrite existing run root: $root" }
    New-Item -ItemType Directory -Path $root | Out-Null
    $imageId | Set-Content -Path (Join-Path $root "image_id.txt") -Encoding ASCII
    foreach ($m in @("qwen3.7-plus", "deepseek-v4.1-flash")) {
        $pOut = Join-Path $root ("preflight_" + $m)
        $args = @("run", "--rm", "--pull=never", "--network", "none",
            "-v", ($repo + ":/wfx:ro"), "-v", ($root + ":/out"), "-w", "/wfx",
            "-e", "PYTHONDONTWRITEBYTECODE=1", "-e", "PYTHONHASHSEED=0",
            "-e", "DATASET_ONLINE_COMMIT=$commit", "-e", "DATASET_ONLINE_RUN_ID=$RunId",
            $imageId, "python", "-B", "experiments/dataset_online.py", "--mode", "preflight",
            "--model", $m, "--lock", "/wfx/$lockRel", "--out", ("/out/preflight_" + $m), "--workers", "$Workers")
        & docker @args
        if ($LASTEXITCODE -ne 0) { throw "Offline preflight failed for $m; outputs kept at $root" }
        $p = Get-Content -Raw -Encoding UTF8 -Path (Join-Path $pOut "preflight.json") | ConvertFrom-Json
        if (-not $p.offline_passed -or $p.model -ne $m -or $p.api_calls -ne 0) { throw "Preflight flag check failed for $m" }
    }
    Write-Host ("Offline preflight passed for both models: " + $RunId)
    exit 0
}

if (-not $Run) { throw "Live stages require -Run and an existing preflighted -RunId." }
if ([string]::IsNullOrWhiteSpace($RunId)) { throw "Live stages require -RunId from offline preflight." }
$root = Join-Path $resultsRoot $RunId
if (-not (Test-Path $root)) { throw "Run root missing: $root" }
$pPath = Join-Path $root ("preflight_" + $Model + "/preflight.json")
if (-not (Test-Path $pPath)) { throw "Preflight file missing for model: $pPath" }
$p = Get-Content -Raw -Encoding UTF8 -Path $pPath | ConvertFrom-Json
if (-not $p.offline_passed -or $p.run_commit -ne $commit) { throw "Preflight failed or commit mismatch: preflight commit $($p.run_commit) vs current $commit" }

if ([string]::IsNullOrWhiteSpace($env:OPENAI_API_KEY)) { throw "Set OPENAI_API_KEY in this process environment (never in files)." }
if ($env:OPENAI_API_KEY -match "[\r\n]") { throw "Expected single-line credential." }
$baseUrl = if ([string]::IsNullOrWhiteSpace($env:OPENAI_BASE_URL)) { "https://dashscope.aliyuncs.com/compatible-mode/v1" } else { $env:OPENAI_BASE_URL }
if ($env:D1_MODEL -and $env:D1_MODEL -ne $Model) { throw "Model mismatch with D1_MODEL." }

$compatDir = Join-Path $root ("compat_" + $Model)
$compatJson = Join-Path $compatDir "compatibility.json"
if (Test-Path $compatJson) {
    $cj = Get-Content -Raw -Encoding UTF8 -Path $compatJson | ConvertFrom-Json
    if (-not $cj.compatible -or $cj.model -ne $Model -or $cj.preflight_sha256 -ne (Get-FileHash -Algorithm SHA256 -Path $pPath).Hash.ToLowerInvariant()) {
        throw "Existing compatibility check did not pass for current preflight; stop and report (no silent re-probe)."
    }
} else {
    if (Test-Path $compatDir) { throw "Compat dir exists without compatibility.json; refusing overwrite." }
    New-Item -ItemType Directory -Path $compatDir | Out-Null
    $cbase = @("run", "--rm", "--pull=never",
        "-v", ($repo + ":/wfx:ro"), "-v", ($compatDir + ":/out"), "-w", "/wfx",
        "-e", "PYTHONDONTWRITEBYTECODE=1", "-e", "PYTHONHASHSEED=0", "-e", "OPENAI_BASE_URL=$baseUrl",
        "-e", "DATASET_ONLINE_COMMIT=$commit", "-e", "DATASET_ONLINE_RUN_ID=$RunId")
    $cjob = @("python", "-B", "experiments/dataset_online.py", "--mode", "compat", "--model", $Model,
        "--out", "/out", "--preflight", "/wfx/results/effect_datasets_online/$RunId/preflight_$Model/preflight.json")
    $env:OPENAI_API_KEY | & docker @cbase -i $imageId @cjob
    if ($LASTEXITCODE -ne 0) { throw "Compatibility check failed for $Model; stopped before any dataset session." }
    $cj = Get-Content -Raw -Encoding UTF8 -Path $compatJson | ConvertFrom-Json
    if (-not $cj.compatible) { throw "Compatibility flag false for $Model; stopped before any dataset session." }
}

$outDir = Join-Path $root ("live_" + $BlockLower + "_" + $Model)
if (Test-Path $outDir) { throw "Live batch dir already exists; refusing overwrite or resampling: $outDir" }
New-Item -ItemType Directory -Path $outDir | Out-Null
$base = @("run", "--rm", "--pull=never",
    "-v", ($repo + ":/wfx:ro"), "-v", ($outDir + ":/out"), "-w", "/wfx",
    "-e", "PYTHONDONTWRITEBYTECODE=1", "-e", "PYTHONHASHSEED=0", "-e", "OPENAI_BASE_URL=$baseUrl",
    "-e", "DATASET_ONLINE_COMMIT=$commit", "-e", "DATASET_ONLINE_RUN_ID=$RunId")
$job = @("python", "-B", "experiments/dataset_online.py", "--mode", "live", "--block", $BlockLower,
    "--model", $Model, "--workers", "$Workers", "--out", "/out",
    "--preflight", "/wfx/results/effect_datasets_online/$RunId/preflight_$Model/preflight.json",
    "--lock", "/wfx/$lockRel")
$env:OPENAI_API_KEY | & docker @base -i $imageId @job
$batchExit = $LASTEXITCODE
$rPath = Join-Path $outDir "report.json"
if (-not (Test-Path $rPath)) { throw "Live report.json missing at $rPath (exit $batchExit); all worker files kept." }
$r = Get-Content -Raw -Encoding UTF8 -Path $rPath | ConvertFrom-Json
if ($batchExit -ne 0 -or -not $r.complete -or -not $r.frozen_unchanged -or $r.model -ne $Model -or $r.run_commit -ne $commit) {
    throw "Live batch integrity check failed (exit $batchExit, complete=$($r.complete), errors=$($r.session_error_count)). Outputs kept at $outDir"
}
Write-Host ("Live batch integrity complete: " + $outDir + " session_errors=" + $r.session_error_count)
exit 0
