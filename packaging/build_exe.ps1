# Windows entry point; shared build logic lives in build_server.py.
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $projectRoot
python (Join-Path $PSScriptRoot 'build_server.py')
if ($LASTEXITCODE -ne 0) { throw 'Ollama_server.exe build failed. Install PyInstaller and requirements-desktop.txt if needed.' }
