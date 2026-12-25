[CmdletBinding()]
param([string]$RunId = "")
$ErrorActionPreference = "Stop"
$repo = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
if (-not $RunId) { $RunId = [DateTime]::UtcNow.ToString("yyyyMMddTHHmmssZ") + "_" + [guid]::NewGuid().ToString("N").Substring(0,8) }
$root = Join-Path $repo ("results/effect_datasets_review/" + $RunId)
if (Test-Path $root) { throw "Refuse to overwrite existing review directory: $root" }
New-Item -ItemType Directory -Path $root | Out-Null
$image = "docker-effectfuzz-net:autodojo"
$imageId = (docker image inspect --format "{{.Id}}" $image).Trim()
$commit = (git -C $repo rev-parse HEAD).Trim()
$base = @("run", "--rm", "--pull=never", "--network", "none",
    "-v", ($repo + ":/wfx:ro"), "-v", ($root + ":/out"), "-w", "/wfx",
    "-e", "PYTHONDONTWRITEBYTECODE=1", "-e", "PYTHONHASHSEED=0", $imageId)
& docker @base python -B experiments/dataset_review.py --out /out/result --run-commit $commit
if ($LASTEXITCODE -ne 0) { throw "Dataset review failed or data acceptance failed; keep outputs at $root" }
$summary = Get-Content -Raw -Encoding UTF8 -Path (Join-Path $root "result/review_summary.json") | ConvertFrom-Json
if (-not $summary.data_acceptance_passed -or $summary.model_api_calls -ne 0) { throw "Review summary validation failed" }
$imageId | Set-Content -Path (Join-Path $root "image_id.txt") -Encoding ASCII
Write-Host ("Review passed: " + $root)
