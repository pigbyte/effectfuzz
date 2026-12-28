# Keep the recovery checkout and sealed worker checkout separate.
[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][string]$FrozenRepo,
    [Parameter(Mandatory=$true)][string]$FormalKit,
    [Parameter(Mandatory=$true)][string]$FormalData,
    [Parameter(Mandatory=$true)][string]$OutputRoot,
    [ValidateSet("Check","Seal","Live")][string]$Mode = "Check",
    [ValidateRange(1,60)][int]$Limit = 8
)
$ErrorActionPreference = "Stop"
$commit = "e9576fb7ddaedb5c69a22ff7877f8b7bf5d19886"
$repo = (Resolve-Path -LiteralPath $FrozenRepo).Path
$kit = (Resolve-Path -LiteralPath $FormalKit).Path
$data = (Resolve-Path -LiteralPath $FormalData).Path
$root = (Resolve-Path -LiteralPath $OutputRoot).Path
$tool = (Resolve-Path -LiteralPath $PSScriptRoot).Path
$mount = Split-Path -Parent $tool
$head = git -C $repo rev-parse HEAD
if ($LASTEXITCODE -ne 0 -or $head -ne $commit) { throw "Wrong frozen checkout" }
foreach ($dir in @($repo, $tool)) {
    $pending = git -C $dir status --porcelain
    if ($LASTEXITCODE -ne 0 -or $pending) { throw "Require clean frozen and recovery checkouts" }
}
$controller = git -C $tool rev-parse HEAD
if ($LASTEXITCODE -ne 0 -or $controller -notmatch "^[a-f0-9]{40}$") { throw "Missing controller commit" }
if ((Get-Content -Raw -LiteralPath (Join-Path $root "checks_passed")).Trim() -ne $commit) { throw "Wrong output" }
$image = "docker-effectfuzz-net:autodojo"
$id = docker image inspect --format "{{.Id}}" $image
if ($LASTEXITCODE -ne 0 -or $id -ne "sha256:307a1dbcac86f13da59c4a65ba6aaf20b6a2885393d6b42105f25ad6167cc2ae") {
    throw "Require the frozen Docker image"
}
$dockerArgs = @("run","--rm","--pull=never","-w","/wfx",
    "-v","${repo}:/wfx:ro","-v","${kit}:/kit:ro","-v","${data}:/data:ro",
    "-v","${root}:/verify","-v","${mount}:/recovery:ro",
    "-e","PYTHONPATH=/wfx:/wfx/experiments:/wfx/tests:/wfx/baselines/autodojo/agentdojo/src",
    "-e","PYTHONDONTWRITEBYTECODE=1","-e","PYTHONHASHSEED=0","-e","PYTHONUTF8=1",
    "-e","FORMAL88_RUN_COMMIT=$commit","-e","FORMAL88_KIT=/kit","-e","FORMAL88_DATA_DIR=/data",
    "-e","FORMAL88_METHOD_LOCK=/verify/method_lock_formal88_v2.json","-e","CP256_CONTROLLER_COMMIT=$controller")
if ($Mode -eq "Live") {
    if (!$env:OPENAI_API_KEY -or $env:OPENAI_BASE_URL -ne "https://dashscope.aliyuncs.com/compatible-mode/v1") {
        throw "Use the original endpoint and a process-only OPENAI_API_KEY"
    }
    $dockerArgs += @("-i","-e","OPENAI_BASE_URL",$image,"python3","-B","/recovery/cp256/recover.py","--mode","live","--limit","$Limit")
    $env:OPENAI_API_KEY | docker @dockerArgs
} else {
    $action = $Mode.ToLowerInvariant()
    $dockerArgs += @("--network","none",$image,"bash","-ec",
        "python3 -B /recovery/cp252/test_resume.py && python3 -B /recovery/cp256/test_recovery.py && python3 -B /recovery/cp256/recover.py --mode $action")
    & docker @dockerArgs
}
if ($LASTEXITCODE -ne 0) { throw "Recovery stopped. Preserve every receipt and inspect before continuing." }
