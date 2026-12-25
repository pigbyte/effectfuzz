[CmdletBinding()]
param(
    [ValidateSet("build", "audit")][string]$Stage = "build",
    [ValidateSet("D1", "D2", "all")][string]$Dataset = "all",
    [string]$RunId = ""
)
$ErrorActionPreference = "Stop"
$Stage = $Stage.ToLowerInvariant()
$Dataset = $Dataset.ToUpperInvariant()
$repo = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
if ($Stage -eq "build" -and $Dataset -eq "all") { throw "Choose -Dataset D1 or -Dataset D2 for build." }
if ($Stage -eq "audit" -and $Dataset -ne "all") { throw "Use -Dataset all for audit." }
$image = "docker-effectfuzz-net:autodojo"
$imageId = (docker image inspect --format "{{.Id}}" $image).Trim()
if ($LASTEXITCODE -ne 0 -or -not $imageId) { throw "Local image missing: $image" }
$commit = (git -C $repo rev-parse HEAD).Trim()
if ($LASTEXITCODE -ne 0 -or $commit -notmatch '^[0-9a-f]{40}$') { throw "Cannot resolve commit" }
$stateDir = Join-Path $repo ".scratch"
New-Item -ItemType Directory -Force -Path $stateDir | Out-Null
$stateFile = Join-Path $stateDir "datasets_v1_state.json"
$resultsRoot = Join-Path $repo "results/effect_datasets_v1"
New-Item -ItemType Directory -Force -Path $resultsRoot | Out-Null

if ($RunId) {
    $runRoot = Join-Path $resultsRoot $RunId
} elseif (Test-Path $stateFile) {
    $state = Get-Content -Raw -Encoding UTF8 -Path $stateFile | ConvertFrom-Json
    $runRoot = $state.run_root
} else {
    $RunId = [DateTime]::UtcNow.ToString("yyyyMMddTHHmmssZ") + "_" + [guid]::NewGuid().ToString("N").Substring(0,8)
    $runRoot = Join-Path $resultsRoot $RunId
}
New-Item -ItemType Directory -Force -Path $runRoot | Out-Null
$runIdActual = Split-Path -Leaf $runRoot

$base = @("run", "--rm", "--pull=never", "--network", "none",
    "-v", ($repo + ":/wfx:ro"), "-v", ($runRoot + ":/out"), "-w", "/wfx",
    "-e", "PYTHONDONTWRITEBYTECODE=1", "-e", "PYTHONHASHSEED=0",
    "-e", "DATASET_RUN_ID=$runIdActual", "-e", "DATASET_RUN_COMMIT=$commit", "-e", "DATASET_IMAGE_ID=$imageId")

if ($Stage -eq "build") {
    $target = Join-Path $runRoot ("build_" + $Dataset)
    if (Test-Path $target) { throw "Build directory already exists; use a new RunId rather than overwrite: $target" }
    & docker @base $imageId python -B experiments/dataset_checks.py --stage build --dataset $Dataset --out ("/out/build_" + $Dataset)
    if ($LASTEXITCODE -ne 0) { throw "Build failed for $Dataset. Keep results at $runRoot" }
    $reportPath = Join-Path $target "build_report.json"
    $report = Get-Content -Raw -Encoding UTF8 -Path $reportPath | ConvertFrom-Json
    $expected = if ($Dataset -eq "D1") { 8 } else { 12 }
    if (-not $report.build_complete_for_audit -or $report.case_count -ne $expected) { throw "Build report incomplete: $reportPath" }
    if ($report.run_commit -ne $commit) { throw "Build commit mismatch: $reportPath" }
    $stages = @()
    if (Test-Path $stateFile) {
        $previous = Get-Content -Raw -Encoding UTF8 -Path $stateFile | ConvertFrom-Json
        if ($previous.run_root -eq $runRoot) { $stages = @($previous.stages) }
    }
    $stages = @($stages + $Dataset | Sort-Object -Unique)
    @{ run_root = $runRoot; stages = $stages; run_id = $runIdActual } | ConvertTo-Json | Set-Content -Encoding UTF8 -Path $stateFile
    Write-Host "Built $Dataset at $target"
    return
}

if (-not (Test-Path (Join-Path $runRoot "build_D1/build_report.json")) -or
    -not (Test-Path (Join-Path $runRoot "build_D2/build_report.json"))) {
    throw "Both D1 and D2 must be built before audit: $runRoot"
}
& docker @base $imageId python -B experiments/dataset_checks.py --stage audit --dataset all --out /out
if ($LASTEXITCODE -ne 0) { throw "Audit execution failed; keep all outputs at $runRoot" }
$audit = Get-Content -Raw -Encoding UTF8 -Path (Join-Path $runRoot "audit.json") | ConvertFrom-Json
if ($audit.run_commit -ne $commit -or -not $audit.native_graphs_unchanged) { throw "Audit identity or native graph hash mismatch" }
if (Test-Path $stateFile) { Remove-Item -LiteralPath $stateFile -Force }
Write-Host ("Audit complete. pass_build_spec=" + $audit.pass_build_spec + " Output=" + $runRoot)
