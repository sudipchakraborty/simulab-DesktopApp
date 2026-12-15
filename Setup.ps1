<#
.SYNOPSIS
Create a private Python environment and install the native application.
.DESCRIPTION
Qt Essentials is sufficient; no browser engine is installed by this project.
Node 24+ is required for actual MCU execution. Arduino CLI is optional for custom builds.
.PARAMETER Live3D
Install the optional camera dependencies and prepare the 3D demo vision models.
.PARAMETER BengaliVoice
Install the local Bengali recognizer and prepare its offline speech model.
#>
[CmdletBinding()]
param([switch]$Development, [switch]$Live3D, [switch]$BengaliVoice)
$ErrorActionPreference = 'Stop'
$projectDirectory = $PSScriptRoot
$pythonExecutable = Join-Path $projectDirectory '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $pythonExecutable)) {
    & python -m venv (Join-Path $projectDirectory '.venv')
    if ($LASTEXITCODE -ne 0) { throw 'Python environment creation failed. Install Python 3.11+.' }
}
$extras = @()
if ($Development) { $extras += 'dev' }
if ($Live3D) { $extras += 'live-3d' }
if ($BengaliVoice) { $extras += 'bengali-voice' }
$installTarget = if ($extras.Count -gt 0) { "$projectDirectory[$($extras -join ',')]" } else { $projectDirectory }
& $pythonExecutable -m pip install -e $installTarget
if ($LASTEXITCODE -ne 0) { throw 'Application installation failed.' }
if ($Live3D) {
    @'
from simulab_desktop.paths import data_directory
from simulab_desktop.simulation3d.vision_assets import prepare_vision_models

prepare_vision_models(data_directory() / '3d-input' / 'models')
'@ | & $pythonExecutable -
    if ($LASTEXITCODE -ne 0) { throw 'Live 3D camera model preparation failed.' }
    Write-Host '3D camera models are ready.'
}
if ($BengaliVoice) {
    @'
from simulab_desktop.simulation3d.stone_speech_assets import prepare_stone_speech_model

print(f"Bengali speech model ready in {prepare_stone_speech_model()}")
'@ | & $pythonExecutable -
    if ($LASTEXITCODE -ne 0) { throw 'Bengali speech model preparation failed.' }
}
& (Join-Path $projectDirectory 'Register-Sml.ps1')
$nodeCommand = Get-Command node -ErrorAction SilentlyContinue
if ($nodeCommand) { & $nodeCommand.Source --version } else { Write-Warning 'Install Node.js 24+ to execute compiled firmware. Native circuit editing is available now.' }
Write-Host 'Ready. Run .\Run-Desktop.ps1'
