<#
.SYNOPSIS
Register SimuLab Desktop as a handler for .sml files for the current Windows user.
.DESCRIPTION
Use the project-local Python environment. Existing Windows defaults are preserved.
#>
[CmdletBinding(SupportsShouldProcess)]
param()

$ErrorActionPreference = 'Stop'
$workspaceProgId = 'SimuLabDesktop.Workspace'
$extension = '.sml'
$classes = 'Software\Classes'
$pythonWindow = Join-Path $PSScriptRoot '.venv\Scripts\pythonw.exe'
if (-not (Test-Path -LiteralPath $pythonWindow -PathType Leaf)) {
    throw 'Run .\Setup.ps1 before registering SimuLab workspace files.'
}

function Get-RegistryValue($hive, [string]$subkey, [string]$name) {
    $key = $hive.OpenSubKey($subkey)
    if ($null -ne $key) {
        try { return $key.GetValue($name) }
        finally { $key.Dispose() }
    }
}

function Set-RegistryString([string]$subkey, [string]$name, [string]$value) {
    $key = [Microsoft.Win32.Registry]::CurrentUser.CreateSubKey($subkey)
    try { $key.SetValue($name, $value, [Microsoft.Win32.RegistryValueKind]::String) }
    finally { $key.Dispose() }
}

$choiceKey = "Software\Microsoft\Windows\CurrentVersion\Explorer\FileExts\$extension\UserChoice"
$userChoice = Get-RegistryValue ([Microsoft.Win32.Registry]::CurrentUser) $choiceKey 'ProgId'
$classDefault = Get-RegistryValue ([Microsoft.Win32.Registry]::ClassesRoot) $extension ''
$availableDefault = ([string]::IsNullOrWhiteSpace($userChoice) -or $userChoice -ieq $workspaceProgId) -and
    ([string]::IsNullOrWhiteSpace($classDefault) -or $classDefault -ieq $workspaceProgId)

if ($PSCmdlet.ShouldProcess("Current user file associations for $extension", 'Register SimuLab Desktop')) {
    $workspaceClass = "$classes\$workspaceProgId"
    # Isolated Python prevents loading modules from the directory containing the selected file.
    $openCommand = '"{0}" -I -m simulab_desktop -- "%1"' -f $pythonWindow
    Set-RegistryString $workspaceClass '' 'SimuLab Workspace'
    Set-RegistryString "$workspaceClass\shell" '' 'open'
    Set-RegistryString "$workspaceClass\shell\open\command" '' $openCommand
    Set-RegistryString "$classes\$extension\OpenWithProgids" $workspaceProgId ''
    if ($availableDefault) {
        Set-RegistryString "$classes\$extension" '' $workspaceProgId
    }

    if (-not ('SimuLabDesktop.WindowsShell' -as [type])) {
        Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;

namespace SimuLabDesktop
{
    public static class WindowsShell
    {
        [DllImport("shell32.dll")]
        public static extern void SHChangeNotify(uint eventId, uint flags, IntPtr item1, IntPtr item2);
    }
}
'@
    }
    # SHCNE_ASSOCCHANGED with SHCNF_IDLIST refreshes Explorer's association cache.
    [SimuLabDesktop.WindowsShell]::SHChangeNotify(0x08000000, 0, [IntPtr]::Zero, [IntPtr]::Zero)

    if ($availableDefault -or $userChoice -ieq $workspaceProgId) {
        Write-Host 'SimuLab Desktop is registered to open .sml workspaces.'
    } else {
        Write-Host 'SimuLab Desktop is available in Open with. Choose it as the default for .sml in Windows to open by double-click.'
    }
}
