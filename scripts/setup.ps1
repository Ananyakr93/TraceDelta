$ErrorActionPreference = 'Stop'
Set-Location (Split-Path -Parent $PSScriptRoot)
if (-not (Get-Command go -ErrorAction SilentlyContinue)) { throw "Install Go 1.23+ from https://go.dev/dl/ then reopen PowerShell." }
if (-not (Get-Command py -ErrorAction SilentlyContinue)) { throw "Install Python 3.13 from https://python.org/downloads/ then reopen PowerShell." }
py -3.13 -m venv .venv
if ($LASTEXITCODE -ne 0) { throw "Python environment creation failed" }
& .\.venv\Scripts\python.exe -m pip install -e ".[dev,postgres,otel]"
if ($LASTEXITCODE -ne 0) { throw "Python installation failed" }
New-Item -ItemType Directory -Force bin | Out-Null
Push-Location fixture
go build -trimpath -o ../bin/fixture.exe .
$buildCode=$LASTEXITCODE
Pop-Location
if ($buildCode -ne 0) { throw "Go build failed" }
& .\.venv\Scripts\python.exe scripts\seed_examples.py
Write-Host "Setup complete. Run .venv\Scripts\python.exe -m tracedelta.cli serve --binary bin/fixture.exe"
