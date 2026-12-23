$ErrorActionPreference = "Stop"

$project = Split-Path -Parent $PSScriptRoot
Set-Location $project

$python = Join-Path $project ".venv\Scripts\python.exe"
$pyinstaller = Join-Path $project ".venv\Scripts\pyinstaller.exe"
if (-not (Test-Path -LiteralPath $python)) {
    throw "Run setup.ps1 first."
}
if (-not (Test-Path -LiteralPath $pyinstaller)) {
    & $python -m pip install -r requirements-build.txt
}

& $pyinstaller --noconfirm ArabicReadingDesk.spec
if ($LASTEXITCODE -ne 0) { throw "PyInstaller build failed." }

$isccCandidates = @(
    (Join-Path $project "qa\InnoSetup\ISCC.exe"),
    (Join-Path ${env:ProgramFiles(x86)} "Inno Setup 6\ISCC.exe"),
    (Join-Path $env:ProgramFiles "Inno Setup 6\ISCC.exe")
)
$iscc = $isccCandidates | Where-Object { $_ -and (Test-Path -LiteralPath $_) } | Select-Object -First 1
if (-not $iscc) {
    throw "Inno Setup 6 was not found. Install it, then run this script again."
}

New-Item -ItemType Directory -Path "release" -Force | Out-Null
& $iscc "installer\ArabicReadingDesk.iss"
if ($LASTEXITCODE -ne 0) { throw "Inno Setup build failed." }

Write-Host "Windows installer created in release\" -ForegroundColor Green
