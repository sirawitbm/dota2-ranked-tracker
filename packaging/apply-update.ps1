param([int]$TrackerPid, [string]$Package, [string]$Target, [string]$Mode)
$ErrorActionPreference = 'Stop'
try {
    $old = Get-Process -Id $TrackerPid -ErrorAction SilentlyContinue
    if ($old -and !$old.WaitForExit(60000)) { throw 'Tracker is still running.' }
    if ($Mode -eq 'setup') {
        $p = Start-Process -FilePath $Package -ArgumentList '/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /NOLAUNCH' -Wait -PassThru
        if ($p.ExitCode -ne 0) { throw "Setup exited with code $($p.ExitCode)." }
    } else {
        $staged = "$Target.$([guid]::NewGuid()).new"
        $backup = "$staged.bak"
        [IO.File]::Copy($Package, $staged)
        for ($i = 0; ; $i++) {
            try { [IO.File]::Replace($staged, $Target, $backup); break }
            catch [IO.IOException] { if ($i -ge 60) { throw }; Start-Sleep -Milliseconds 500 }
        }
    }
    Start-Process -FilePath $Target
    if ($backup -and (Test-Path -LiteralPath $backup)) { Remove-Item -LiteralPath $backup }
    Remove-Item -LiteralPath $Package
} catch {
    $_ | Out-String | Set-Content -LiteralPath (Join-Path $PSScriptRoot 'last-error.txt')
    if ($backup -and (Test-Path -LiteralPath $backup)) { [IO.File]::Replace($backup, $Target, $null) }
    if (Test-Path -LiteralPath $Target) { Start-Process -FilePath $Target }
    exit 1
} finally {
    if ($staged -and (Test-Path -LiteralPath $staged)) { Remove-Item -LiteralPath $staged }
}
