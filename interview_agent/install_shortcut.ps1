# Creates "Interview Coach" shortcuts on the Desktop and in the Start Menu.
# They start the tray app with pythonw (no console window). Re-run any time; it overwrites them.
#
#   .\interview_agent\install_shortcut.ps1
#
# To pin to the taskbar: right-click the desktop shortcut > Show more options > Pin to taskbar.
# (Windows 11 doesn't allow scripts to pin.)

$ErrorActionPreference = "Stop"
$AgentDir = $PSScriptRoot
$RepoRoot = Split-Path $AgentDir -Parent
$VenvPy = Join-Path $AgentDir ".venv\Scripts\python.exe"
$VenvPyw = Join-Path $AgentDir ".venv\Scripts\pythonw.exe"
$Icon = Join-Path $AgentDir "assets\coach.ico"

if (-not (Test-Path $VenvPy)) {
    Write-Host "No venv yet; creating it via run.ps1 ..."
    & (Join-Path $AgentDir "run.ps1") audio_check --list | Out-Null
}
& $VenvPy -m pip install --quiet -r (Join-Path $AgentDir "requirements.txt")

Push-Location $RepoRoot
try { & $VenvPy -m interview_agent.tray --make-icon } finally { Pop-Location }

$shell = New-Object -ComObject WScript.Shell
$targets = @(
    (Join-Path ([Environment]::GetFolderPath("Desktop")) "Interview Coach.lnk"),
    (Join-Path ([Environment]::GetFolderPath("Programs")) "Interview Coach.lnk")
)
foreach ($path in $targets) {
    $lnk = $shell.CreateShortcut($path)
    $lnk.TargetPath = $VenvPyw
    $lnk.Arguments = "-m interview_agent.tray"
    $lnk.WorkingDirectory = $RepoRoot
    $lnk.IconLocation = "$Icon,0"
    $lnk.Description = "Voice teacher and mock interviewer for interview prep"
    $lnk.Save()
    Write-Host "Created $path"
}
Write-Host "`nDouble-click 'Interview Coach' on the desktop. Its icon appears in the taskbar notification area."
