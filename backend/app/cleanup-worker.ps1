param(
    [string]$WorkerRoot = $PSScriptRoot,
    [int]$LogRetentionDays = 7,
    [int]$SpoolTempRetentionDays = 14,
    [int]$MaxLogMB = 200,
    [int]$KeepLogMB = 50,
    [switch]$PruneDocker,
    [switch]$DryRun
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Continue'

function Get-OldUtc([int]$days) {
    [DateTime]::UtcNow.AddDays(-[Math]::Abs($days))
}

function Format-Bytes([int64]$bytes) {
    if ($bytes -ge 1GB) { return ('{0:N2} GB' -f ($bytes / 1GB)) }
    if ($bytes -ge 1MB) { return ('{0:N2} MB' -f ($bytes / 1MB)) }
    if ($bytes -ge 1KB) { return ('{0:N2} KB' -f ($bytes / 1KB)) }
    return "$bytes B"
}

function Remove-FilesOlderThan {
    param(
        [string]$Path,
        [DateTime]$CutoffUtc,
        [string[]]$Patterns,
        [switch]$Recurse
    )

    if (-not (Test-Path $Path)) {
        return [pscustomobject]@{ Files = 0; Bytes = 0L }
    }

    $files = Get-ChildItem -Path $Path -File -Recurse:$Recurse -ErrorAction SilentlyContinue |
        Where-Object { $_.LastWriteTimeUtc -lt $CutoffUtc }

    if ($Patterns.Count -gt 0) {
        $files = $files | Where-Object {
            $name = $_.Name
            foreach ($pat in $Patterns) {
                if ($name -like $pat) { return $true }
            }
            return $false
        }
    }

    $count = 0
    $bytes = 0L
    foreach ($f in $files) {
        $count += 1
        $bytes += [int64]$f.Length
        if ($DryRun) {
            Write-Host "[dry-run] remove $($f.FullName)"
        } else {
            try {
                Remove-Item -LiteralPath $f.FullName -Force -ErrorAction Stop
            } catch {
                Write-Warning "No se pudo borrar $($f.FullName): $($_.Exception.Message)"
            }
        }
    }

    return [pscustomobject]@{ Files = $count; Bytes = $bytes }
}

function Trim-LargeLogs {
    param(
        [string]$Path,
        [int64]$MaxBytes,
        [int64]$KeepBytes
    )

    if (-not (Test-Path $Path)) {
        return [pscustomobject]@{ Files = 0; Bytes = 0L }
    }

    $saved = 0L
    $count = 0
    $logs = Get-ChildItem -Path $Path -File -Recurse -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -like '*.log' -and $_.Length -gt $MaxBytes }

    foreach ($f in $logs) {
        $oldSize = [int64]$f.Length
        $count += 1

        if ($DryRun) {
            Write-Host "[dry-run] trim $($f.FullName) ($([Math]::Round($oldSize/1MB,2)) MB)"
            $saved += [Math]::Max(0, ($oldSize - $KeepBytes))
            continue
        }

        try {
            $fs = [System.IO.File]::Open($f.FullName, [System.IO.FileMode]::Open, [System.IO.FileAccess]::Read, [System.IO.FileShare]::ReadWrite)
            try {
                $size = $fs.Length
                $start = [Math]::Max(0, ($size - $KeepBytes))
                $fs.Seek($start, [System.IO.SeekOrigin]::Begin) | Out-Null
                $buf = New-Object byte[] ($size - $start)
                [void]$fs.Read($buf, 0, $buf.Length)
            } finally {
                $fs.Dispose()
            }

            [System.IO.File]::WriteAllBytes($f.FullName, $buf)
            $newSize = (Get-Item -LiteralPath $f.FullName -ErrorAction SilentlyContinue).Length
            if ($null -ne $newSize) {
                $saved += [Math]::Max(0, ($oldSize - [int64]$newSize))
            }
        } catch {
            Write-Warning "No se pudo recortar $($f.FullName): $($_.Exception.Message)"
        }
    }

    return [pscustomobject]@{ Files = $count; Bytes = $saved }
}

function Cleanup-StaleLock {
    param([string]$LockPath)

    if (-not (Test-Path $LockPath)) {
        return $false
    }

    try {
        $raw = Get-Content -LiteralPath $LockPath -Raw -ErrorAction Stop
        $obj = $raw | ConvertFrom-Json -ErrorAction Stop
        $pid = 0
        try { $pid = [int]$obj.pid } catch { $pid = 0 }

        if ($pid -gt 0) {
            $proc = Get-Process -Id $pid -ErrorAction SilentlyContinue
            if ($proc) {
                return $false
            }
        }

        if ($DryRun) {
            Write-Host "[dry-run] remove stale lock $LockPath"
            return $true
        }

        Remove-Item -LiteralPath $LockPath -Force -ErrorAction Stop
        Write-Host "[cleanup] stale lock removed: $LockPath"
        return $true
    } catch {
        # Si no parsea JSON y es antiguo, también lo consideramos stale.
        try {
            $item = Get-Item -LiteralPath $LockPath -ErrorAction Stop
            if ($item.LastWriteTimeUtc -lt (Get-OldUtc -days 2)) {
                if ($DryRun) {
                    Write-Host "[dry-run] remove old lock (invalid json) $LockPath"
                    return $true
                }
                Remove-Item -LiteralPath $LockPath -Force -ErrorAction Stop
                Write-Host "[cleanup] old lock removed: $LockPath"
                return $true
            }
        } catch {}
    }

    return $false
}

function Invoke-DockerPrune {
    if (-not $PruneDocker) {
        return
    }

    $docker = Get-Command docker -ErrorAction SilentlyContinue
    if (-not $docker) {
        Write-Warning 'docker no está disponible en PATH; se omite prune.'
        return
    }

    if ($DryRun) {
        Write-Host '[dry-run] docker buildx prune -af'
        Write-Host '[dry-run] docker container prune -f --filter "until=168h"'
        Write-Host '[dry-run] docker network prune -f --filter "until=168h"'
        Write-Host '[dry-run] docker image prune -f --filter "until=168h"'
        return
    }

    try { docker buildx prune -af | Out-Host } catch { Write-Warning $_.Exception.Message }
    try { docker container prune -f --filter "until=168h" | Out-Host } catch { Write-Warning $_.Exception.Message }
    try { docker network prune -f --filter "until=168h" | Out-Host } catch { Write-Warning $_.Exception.Message }
    try { docker image prune -f --filter "until=168h" | Out-Host } catch { Write-Warning $_.Exception.Message }
}

$logsDir = Join-Path $WorkerRoot 'logs'
$spoolDir = Join-Path $WorkerRoot 'spool'
$lockFile = Join-Path $logsDir 'remote_worker.lock'

$logCutoff = Get-OldUtc -days $LogRetentionDays
$spoolCutoff = Get-OldUtc -days $SpoolTempRetentionDays
$maxBytes = [int64]$MaxLogMB * 1MB
$keepBytes = [int64]$KeepLogMB * 1MB

Write-Host '=== Distributed worker cleanup ==='
Write-Host "WorkerRoot: $WorkerRoot"
if ($DryRun) {
    Write-Host 'Mode: DRY-RUN'
} else {
    Write-Host 'Mode: APPLY'
}

$totalFiles = 0
$totalBytes = 0L

$removedLogs = Remove-FilesOlderThan -Path $logsDir -CutoffUtc $logCutoff -Patterns @('*.log', '*.txt') -Recurse
$totalFiles += $removedLogs.Files
$totalBytes += $removedLogs.Bytes
Write-Host "[logs old] files=$($removedLogs.Files) bytes=$(Format-Bytes $removedLogs.Bytes)"

$trim = Trim-LargeLogs -Path $logsDir -MaxBytes $maxBytes -KeepBytes $keepBytes
$totalFiles += $trim.Files
$totalBytes += $trim.Bytes
Write-Host "[logs trim] files=$($trim.Files) bytes=$(Format-Bytes $trim.Bytes)"

$removedSpool = Remove-FilesOlderThan -Path $spoolDir -CutoffUtc $spoolCutoff -Patterns @('*.tmp', '*.old', '*.bak', '*.partial', '*.log') -Recurse
$totalFiles += $removedSpool.Files
$totalBytes += $removedSpool.Bytes
Write-Host "[spool temp] files=$($removedSpool.Files) bytes=$(Format-Bytes $removedSpool.Bytes)"

[void](Cleanup-StaleLock -LockPath $lockFile)
Invoke-DockerPrune

Write-Host '=== Done ==='
Write-Host "files=$totalFiles freed=$(Format-Bytes $totalBytes)"
