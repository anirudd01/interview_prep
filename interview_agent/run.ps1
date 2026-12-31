# Creates the venv on first run, then starts a session (or another tool module).
#
#   .\interview_agent\run.ps1                          # start an interview
#   .\interview_agent\run.ps1 --topic R3 --minutes 30
#   .\interview_agent\run.ps1 audio_check              # mic/speaker test
#   .\interview_agent\run.ps1 smoke_test               # hands-free API check
#   .\interview_agent\run.ps1 summarizer               # re-run review for the latest session

$ErrorActionPreference = "Stop"
$AgentDir = $PSScriptRoot
$RepoRoot = Split-Path $AgentDir -Parent
$VenvPy = Join-Path $AgentDir ".venv\Scripts\python.exe"

if (-not (Test-Path $VenvPy)) {
    Write-Host "Creating virtual environment in $AgentDir\.venv ..."
    if (Get-Command py -ErrorAction SilentlyContinue) {
        & py -3.11 -m venv (Join-Path $AgentDir ".venv")
        if (-not $?) { & py -3 -m venv (Join-Path $AgentDir ".venv") }
    } else {
        & python -m venv (Join-Path $AgentDir ".venv")
    }
    & $VenvPy -m pip install --upgrade pip
    & $VenvPy -m pip install -r (Join-Path $AgentDir "requirements.txt")
}

if (-not (Test-Path (Join-Path $AgentDir ".env"))) {
    Write-Warning "interview_agent\.env not found. Copy .env.example to .env and set OPENAI_API_KEY."
}

$Module = "main"
$Rest = @($args)
if ($Rest.Count -gt 0 -and $Rest[0] -in @("audio_check", "smoke_test", "summarizer", "main")) {
    $Module = $Rest[0]
    $Rest = @($Rest | Select-Object -Skip 1)
}

Push-Location $RepoRoot
try {
    & $VenvPy -m "interview_agent.$Module" @Rest
} finally {
    Pop-Location
}
