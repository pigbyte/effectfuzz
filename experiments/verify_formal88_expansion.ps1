# Run in a new checkout. All Python commands run in the local image with networking disabled.
[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][string]$OutputRoot,
    [string]$FormalKit,
    [string]$FormalData,
    [string]$History198,
    [string]$CollectionMethodLock,
    [switch]$ShadowOurs
)
$ErrorActionPreference = "Stop"
$repo = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot "..")).Path
$commit = git -C $repo rev-parse --verify HEAD
if ($LASTEXITCODE -ne 0 -or $commit -notmatch "^[a-f0-9]{40}$") { throw "A committed checkout is required" }
$pending = git -C $repo status --porcelain
if ($LASTEXITCODE -ne 0 -or $pending) { throw "Use a clean, separate checkout" }
if ([bool]$FormalKit -ne [bool]$FormalData) { throw "Provide both -FormalKit and -FormalData" }
if ($History198 -and !$FormalData) { throw "History audit requires the original frozen inputs" }
if (($CollectionMethodLock -or $ShadowOurs) -and !$History198) { throw "Provide -History198 for history options" }
if (Test-Path -LiteralPath $OutputRoot) { throw "Use a new output directory. Old runs are read-only." }
$image = "docker-effectfuzz-net:autodojo"
$imageId = docker image inspect --format "{{.Id}}" $image
if ($LASTEXITCODE -ne 0 -or $imageId -ne "sha256:307a1dbcac86f13da59c4a65ba6aaf20b6a2885393d6b42105f25ad6167cc2ae") {
    throw "The frozen local Docker image is missing or has changed"
}
$root = [System.IO.Path]::GetFullPath($OutputRoot)
if ($root.StartsWith($repo + [IO.Path]::DirectorySeparatorChar, [StringComparison]::OrdinalIgnoreCase)) {
    throw "Keep private artifacts outside the checkout"
}
$null = New-Item -ItemType Directory -Path $root
$dockerArgs = @("run", "--rm", "--network", "none", "--pull=never",
    "-v", "$($repo):/wfx:ro", "-v", "$($root):/verify", "-w", "/wfx",
    "-e", "FORMAL88_RUN_COMMIT=$commit", "-e", "PYTHONHASHSEED=0",
    "-e", "PYTHONDONTWRITEBYTECODE=1", "-e", "PYTHONUTF8=1",
    "-e", "FORMAL88_METHOD_LOCK=/verify/method_lock_formal88_v2.json")
if ($FormalKit) {
    $kit = (Resolve-Path -LiteralPath $FormalKit).Path
    $data = (Resolve-Path -LiteralPath $FormalData).Path
    $dockerArgs += @("-v", "$($kit):/kit:ro", "-v", "$($data):/data:ro",
                     "-e", "FORMAL88_KIT=/kit", "-e", "FORMAL88_DATA_DIR=/data")
}
if ($History198) {
    $history = (Resolve-Path -LiteralPath $History198).Path
    $dockerArgs += @("-v", "$($history):/history:ro", "-e", "FORMAL88_ONLINE_DIR=/history")
}
if ($CollectionMethodLock) {
    $prior = (Resolve-Path -LiteralPath $CollectionMethodLock).Path
    $dockerArgs += @("-v", "$($prior):/prior.json:ro")
}
if ($ShadowOurs) { $dockerArgs += @("-e", "SHADOW_OURS=1") }
$dockerArgs += @($image, "bash", "experiments/verify_formal88_expansion.sh")
& docker @dockerArgs
if ($LASTEXITCODE -ne 0) { throw "Offline verification stopped. Retain $root for inspection." }
Write-Output "Offline verification complete: $root (commit $commit). No live jobs submitted."
