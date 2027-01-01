# Builds LocalAI.exe into this folder. Needs Python 3.12 or newer.
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$py = '.venv\Scripts\python.exe'
if (-not (Test-Path $py)) { py -3 -m venv .venv; & $py -m pip install -r requirements.txt }
& $py -m PyInstaller --noconfirm --clean --onefile --windowed --name LocalAI `
    --icon "$PSScriptRoot\assets\icon.ico" --add-data "$PSScriptRoot\assets;assets" --collect-data customtkinter `
    --distpath . --workpath build --specpath build --log-level WARN app.py
if ($LASTEXITCODE) { throw 'Build failed.' }
