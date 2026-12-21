$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $projectRoot

Write-Host "Arabic Reading Desk - first-time setup" -ForegroundColor Cyan

if (-not (Test-Path ".venv\Scripts\python.exe")) {
    Write-Host "1/4 Creating an isolated Python environment..."
    python -m venv .venv
}

Write-Host "2/4 Installing application dependencies..."
& ".venv\Scripts\python.exe" -m pip install -r requirements.txt
if ($LASTEXITCODE -ne 0) { throw "Core dependency installation failed." }

# editdistance is only used by CAMeL's optional MLE trainer; the local analyzer
# does not import it. Installing CAMeL without that source-build dependency
# keeps the Windows setup offline-friendly and avoids requiring Visual C++.
Write-Host "3/4 Installing the open-source CAMeL Tools Arabic analyzer..."
& ".venv\Scripts\python.exe" -m pip install "camel-tools==1.6.0" --no-deps
if ($LASTEXITCODE -ne 0) { throw "CAMeL Tools installation failed." }

$msaDatabase = Join-Path $env:APPDATA "camel_tools\data\morphology_db\calima-msa-r13\morphology.db"
if (-not (Test-Path $msaDatabase)) {
    Write-Host "4/4 Downloading the Modern Standard Arabic morphology database (~40 MB)..."
    & ".venv\Scripts\camel_data.exe" -i morphology-db-msa-r13
    if ($LASTEXITCODE -ne 0) { throw "MSA morphology database download failed." }
} else {
    Write-Host "4/4 The local morphology database is ready."
}

Write-Host ""
Write-Host "Setup complete. Double-click start.bat to open the app." -ForegroundColor Green

