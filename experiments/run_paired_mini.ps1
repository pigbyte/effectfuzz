[CmdletBinding()]
param(
    [ValidateSet("mini", "extra", "drift-repair", "next", "no-advisor")][string]$Block = "mini",
    [switch]$Run
)
$ErrorActionPreference = "Stop"
$repo = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$out = Join-Path $repo "results/paired_mini"
New-Item -ItemType Directory -Force -Path $out | Out-Null
$image = "docker-effectfuzz-net:autodojo"
$common = @("run", "--rm", "--pull=never",
    "-v", ($repo + ":/wfx:ro"), "-v", ($out + ":/out"), "-w", "/wfx",
    "-e", "PYTHONDONTWRITEBYTECODE=1", "-e", "PYTHONHASHSEED=0")
$job = @("python", "-B", "experiments/paired_mini.py", "--block", $Block, "--out", "/out")
# Never forward host credentials to offline checks.
& docker @common --network none $image @job
if ($LASTEXITCODE -ne 0) { throw "Offline check failed. No paid calls were started." }
if (-not $Run) { return }

if ([string]::IsNullOrWhiteSpace($env:OPENAI_BASE_URL) -or
    [string]::IsNullOrWhiteSpace($env:OPENAI_API_KEY)) {
    throw "Set OPENAI_BASE_URL and OPENAI_API_KEY in this process."
}
if ($env:D1_MODEL -and $env:D1_MODEL -ne "qwen3.7-plus") {
    throw "The preregistered model is qwen3.7-plus."
}
if ($env:OPENAI_API_KEY -match "[\r\n]") { throw "Expected one credential line." }
# Read the credential from stdin. It stays out of process arguments and Docker Config.Env.
$env:OPENAI_API_KEY | & docker @common -i -e OPENAI_BASE_URL $image @job --live --key-stdin
if ($LASTEXITCODE -ne 0) { throw "Incomplete run. Retain all rows and inspect report.json." }
