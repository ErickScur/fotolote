# Creates "Fotolote.lnk" on the Desktop pointing to "Abrir Fotolote.bat" (minimized window).
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$target = Join-Path $root 'Abrir Fotolote.bat'
$desktop = [Environment]::GetFolderPath('Desktop')
$shell = New-Object -ComObject WScript.Shell
$link = $shell.CreateShortcut((Join-Path $desktop 'Fotolote.lnk'))
$link.TargetPath = $target
$link.WorkingDirectory = $root
$link.WindowStyle = 7
$link.Description = 'Abrir o Fotolote'
$link.Save()
Write-Output 'Atalho criado na Area de Trabalho.'
