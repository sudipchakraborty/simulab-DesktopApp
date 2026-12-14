<# .SYNOPSIS Build a native Windows application folder and Python wheel. #>
[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
$pythonExecutable = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $pythonExecutable)) { & (Join-Path $PSScriptRoot 'Setup.ps1') }
Push-Location $PSScriptRoot
try {
    & $pythonExecutable -m pip install -e . 'pyinstaller>=6.11,<7' build
    if ($LASTEXITCODE -ne 0) { throw 'Packaging dependency installation failed.' }
    & $pythonExecutable -m build --wheel
    if ($LASTEXITCODE -ne 0) { throw 'Wheel build failed.' }
    $pcbWorker = Join-Path $PSScriptRoot 'src\simulab_desktop\pcb\kicad_worker.py'
    $routeWorker = Join-Path $PSScriptRoot 'src\simulab_desktop\pcb\autorouting_worker.py'
    $editWorker = Join-Path $PSScriptRoot 'src\simulab_desktop\pcb\design_edit_worker.py'
    # Reuse the validated example data copied by the wheel build.
    $exampleDirectory = Join-Path $PSScriptRoot 'build\lib\simulab_desktop\resources\examples'
    $exampleAssets = @()
    if (Test-Path -LiteralPath $exampleDirectory -PathType Container) {
        $exampleAssets = @('--add-data', "${exampleDirectory}:simulab_desktop/resources/examples")
    }
    & $pythonExecutable -m PyInstaller --noconfirm --windowed --onedir --name SimuLabDesktop --collect-data simulab_desktop --collect-all shapely --add-data "${pcbWorker}:simulab_desktop/pcb" --add-data "${routeWorker}:simulab_desktop/pcb" --add-data "${editWorker}:simulab_desktop/pcb" @exampleAssets --specpath build 'scripts\desktop_entry.py'
    if ($LASTEXITCODE -ne 0) { throw 'Native executable build failed.' }
    Copy-Item -LiteralPath 'README.md' -Destination 'dist\SimuLabDesktop\README.md' -Force
    Write-Host 'Built dist\SimuLabDesktop\SimuLabDesktop.exe (keep the whole folder together).'
} finally { Pop-Location }
