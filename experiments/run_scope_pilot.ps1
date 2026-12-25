[CmdletBinding()]
param(
    [ValidateSet("offline", "calendar", "d1", "binding", "replicate")][string]$Block = "offline",
    [ValidateSet("qwen3.7-plus", "deepseek-v4.1-flash")][string]$Model = "qwen3.7-plus",
    [switch]$Run
)
$ErrorActionPreference = "Stop"
$Block = $Block.ToLowerInvariant()
if ($Run -and $Block -eq "offline") {
    throw "Select -Block calendar, -Block d1, -Block binding or -Block replicate for live sessions."
}
$repo = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$image = "docker-effectfuzz-net:autodojo"
$imageId = docker image inspect --format "{{.Id}}" $image
if ($LASTEXITCODE -ne 0 -or -not $imageId) { throw "Local image missing: $image" }
$runId = [DateTime]::UtcNow.ToString("yyyyMMddTHHmmssZ") + "_" + $Block + "_" + [guid]::NewGuid().ToString("N").Substring(0,8)
$out = Join-Path $repo ("results/effect_scope/" + $runId)
New-Item -ItemType Directory -Path $out | Out-Null
Write-Host "Output $out"
$imageId | Set-Content -Path (Join-Path $out "image_id.txt") -Encoding ASCII
$base = @("run", "--rm", "--pull=never",
    "-v", ($repo + ":/wfx:ro"), "-v", ($out + ":/out"), "-w", "/wfx",
    "-e", "PYTHONDONTWRITEBYTECODE=1", "-e", "PYTHONHASHSEED=0")
$job = @("python", "-B", "experiments/scope_pilot.py", "--block", $Block, "--model", $Model)
# Fail before any paid call. Offline never gets the host credential or an external network.
& docker @base --network none $imageId @job --out /out/offline
if ($LASTEXITCODE -ne 0) { throw "Offline checks failed. See $out/offline/report.json" }
if (-not $Run) { return }
if ([string]::IsNullOrWhiteSpace($env:OPENAI_BASE_URL) -or
    [string]::IsNullOrWhiteSpace($env:OPENAI_API_KEY)) {
    throw "Set OPENAI_BASE_URL and OPENAI_API_KEY in this process."
}
if ($env:D1_MODEL -and $env:D1_MODEL -ne $Model) { throw "Model mismatch: $Model vs D1_MODEL=$env:D1_MODEL" }
if ($env:OPENAI_API_KEY -match "[\r\n]") { throw "Expected one credential line." }
$env:OPENAI_API_KEY | & docker @base -i -e OPENAI_BASE_URL $imageId @job --live --out /out/live --preflight /out/offline/report.json
if ($LASTEXITCODE -ne 0) { throw "Incomplete run. Keep all rows and inspect $out/live/report.json" }
