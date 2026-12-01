param(
    [switch]$RunOnce
)

$ErrorActionPreference = 'Stop'
if ($null -ne (Get-Variable -Name PSNativeCommandUseErrorActionPreference -ErrorAction SilentlyContinue)) {
    $PSNativeCommandUseErrorActionPreference = $false
}

function Import-EnvFile([string]$path) {
    if (-not (Test-Path $path)) { return }
    Get-Content $path | ForEach-Object {
        $line = [string]$_
        if ($line -match '^\s*#' -or $line -notmatch '=') { return }
        $name, $value = $line -split '=', 2
        if (-not $name) { return }
        $cleanName = $name.Trim().Trim([char]0xFEFF)
        $safeValue = if ($null -eq $value) { '' } else { $value.Trim() }
        [Environment]::SetEnvironmentVariable($cleanName, $safeValue, 'Process')
    }
}

function Resolve-WorkerPython([string]$WorkerDir) {
    $candidates = @(
        [Environment]::GetEnvironmentVariable('KS_WORKER_PYTHON', 'Process'),
        (Join-Path $WorkerDir '.venv\Scripts\python.exe')
    )

    foreach ($candidate in $candidates) {
        if (-not [string]::IsNullOrWhiteSpace($candidate) -and (Test-Path $candidate)) {
            return $candidate
        }
    }

    $python = Get-Command python -ErrorAction SilentlyContinue
    if ($python) {
        return $python.Source
    }

    throw 'No encuentro un Python usable. Ejecuta setup-worker.ps1 para preparar distributed-worker/.venv.'
}

function Get-EnvInt([string]$Name, [int]$Default) {
    $raw = [Environment]::GetEnvironmentVariable($Name, 'Process')
    if ([string]::IsNullOrWhiteSpace($raw)) { return $Default }
    try {
        return [int]$raw
    } catch {
        return $Default
    }
}

function Get-EnvBool([string]$Name, [bool]$Default) {
    $raw = [Environment]::GetEnvironmentVariable($Name, 'Process')
    if ([string]::IsNullOrWhiteSpace($raw)) { return $Default }
    $v = $raw.Trim().ToLowerInvariant()
    if ($v -in @('1', 'true', 'yes', 'y', 'on')) { return $true }
    if ($v -in @('0', 'false', 'no', 'n', 'off')) { return $false }
    return $Default
}

    function Get-HostFromServerUrl([string]$ServerUrl) {
        if ([string]::IsNullOrWhiteSpace($ServerUrl)) { return '' }
        try {
            $uri = [Uri]$ServerUrl
            $h = $uri.Host; return (if ($h) { $h } else { '' }).Trim()
        }
        catch {
            $value = $ServerUrl.Trim()
            $value = $value -replace '^[a-zA-Z]+://', ''
            $value = $value -replace '/.*$', ''
            $value = $value -replace ':\d+$', ''
            return $value.Trim()
        }
    }

    function Get-DefaultRemoteSshPort([string]$Seed) {
        $base = 22000
        $span = 1000
        if ([string]::IsNullOrWhiteSpace($Seed)) { return '22001' }
        $sum = 0
        $bytes = [Text.Encoding]::UTF8.GetBytes($Seed)
        foreach ($b in $bytes) { $sum += [int]$b }
        return [string]($base + ($sum % $span))
    }

    function Get-EnvStr([string]$Name, [string]$Default = '') {
        $raw = [Environment]::GetEnvironmentVariable($Name, 'Process')
        if ([string]::IsNullOrWhiteSpace($raw)) { return $Default }
        return $raw.Trim()
    }

$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$envPath = Join-Path $here '.env'
$envWindowsPath = Join-Path $here '.env.windows'
$workerLogDir = Join-Path $here 'logs'

Import-EnvFile $envPath

# Overrides para worker de Windows (clave dedicada para no pisar el worker Docker/Linux).
Import-EnvFile $envWindowsPath

New-Item -ItemType Directory -Force -Path $workerLogDir | Out-Null

$cleanupEnabled = Get-EnvBool -Name 'KS_WORKER_STARTUP_CLEANUP' -Default $true
$cleanupOnUpdate = Get-EnvBool -Name 'KS_WORKER_CLEANUP_ON_UPDATE' -Default $true
$requireSshTunnel = Get-EnvBool -Name 'KS_WORKER_REQUIRE_SSH_TUNNEL' -Default $true
$sshTunnelEnabledRaw = [Environment]::GetEnvironmentVariable('KS_WORKER_SSH_TUNNEL_ENABLED', 'Process')
$sshTunnelEnabled = if ([string]::IsNullOrWhiteSpace($sshTunnelEnabledRaw)) { $requireSshTunnel } else { (Get-EnvBool -Name 'KS_WORKER_SSH_TUNNEL_ENABLED' -Default $false) }

$script:sshTunnelProcess = $null

function Stop-SshTunnel {
    if ($null -ne $script:sshTunnelProcess) {
        try {
            if (-not $script:sshTunnelProcess.HasExited) {
                Stop-Process -Id $script:sshTunnelProcess.Id -Force
            }
        }
        catch {}
        $script:sshTunnelProcess = $null
    }
}

function Start-SshTunnel {
    $sshCmd = Get-Command ssh -ErrorAction SilentlyContinue
    if (-not $sshCmd) {
        throw 'No encuentro ssh.exe en PATH para abrir el túnel remoto.'
    }

    $sshHost = Get-EnvStr -Name 'KS_WORKER_SSH_HOST'
    $sshUser = Get-EnvStr -Name 'KS_WORKER_SSH_USER' -Default 'worker'
    $sshPort = Get-EnvStr -Name 'KS_WORKER_SSH_PORT' -Default '222'
    $remotePort = Get-EnvStr -Name 'KS_WORKER_SSH_REMOTE_PORT'
    $autoHostFromServerUrl = Get-EnvBool -Name 'KS_WORKER_SSH_AUTO_HOST_FROM_SERVER_URL' -Default $true

    if ($autoHostFromServerUrl) {
        $sshHost = Get-HostFromServerUrl -ServerUrl (Get-EnvStr -Name 'SERVER_URL')
    }
    if ([string]::IsNullOrWhiteSpace($sshHost)) {
        $sshHost = Get-HostFromServerUrl -ServerUrl (Get-EnvStr -Name 'SERVER_URL')
    }
    if ([string]::IsNullOrWhiteSpace($remotePort)) {
        $remotePort = Get-DefaultRemoteSshPort -Seed (Get-EnvStr -Name 'DEVICE_KEY')
    }
    $localPort = Get-EnvStr -Name 'KS_WORKER_SSH_LOCAL_PORT' -Default '222'
    $remoteBindHost = Get-EnvStr -Name 'KS_WORKER_SSH_REMOTE_BIND_HOST' -Default '127.0.0.1'
    $strictHostChecking = Get-EnvStr -Name 'KS_WORKER_SSH_STRICT_HOST_KEY_CHECKING' -Default 'accept-new'
    $keyPath = Get-EnvStr -Name 'KS_WORKER_SSH_KEY_PATH'
    $aliveInterval = Get-EnvStr -Name 'KS_WORKER_SSH_SERVER_ALIVE_INTERVAL' -Default '30'
    $aliveCount = Get-EnvStr -Name 'KS_WORKER_SSH_SERVER_ALIVE_COUNT_MAX' -Default '3'

    if ([string]::IsNullOrWhiteSpace($sshHost) -or [string]::IsNullOrWhiteSpace($sshUser) -or [string]::IsNullOrWhiteSpace($remotePort)) {
        throw 'Faltan variables SSH: KS_WORKER_SSH_HOST, KS_WORKER_SSH_USER o KS_WORKER_SSH_REMOTE_PORT.'
    }
    if (-not [string]::IsNullOrWhiteSpace($keyPath) -and -not (Test-Path $keyPath)) {
        throw "KS_WORKER_SSH_KEY_PATH no existe: $keyPath"
    }

    $args = @(
        '-N',
        '-T',
        '-o', 'ExitOnForwardFailure=yes',
        '-o', "ServerAliveInterval=$aliveInterval",
        '-o', "ServerAliveCountMax=$aliveCount",
        '-o', "StrictHostKeyChecking=$strictHostChecking",
        '-p', $sshPort,
        '-R', "$remoteBindHost`:$remotePort`:127.0.0.1`:$localPort"
    )
    if (-not [string]::IsNullOrWhiteSpace($keyPath)) {
        $args += @('-i', $keyPath)
    }
    $args += "$sshUser@$sshHost"

    Write-Host "[worker] Iniciando tunel SSH reverso ${sshUser}@${sshHost}:${sshPort} <- ${remoteBindHost}:${remotePort} -> local:${localPort}"
    $script:sshTunnelProcess = Start-Process -FilePath $sshCmd.Source -ArgumentList $args -PassThru -WindowStyle Hidden
    Start-Sleep -Seconds 2

    if ($null -eq $script:sshTunnelProcess -or $script:sshTunnelProcess.HasExited) {
        throw 'El túnel SSH no pudo arrancar.'
    }
    Write-Host "[worker] Túnel SSH activo (PID $($script:sshTunnelProcess.Id))"
}

function Ensure-SshTunnel {
    if (-not $sshTunnelEnabled) { return }

    if ($null -ne $script:sshTunnelProcess -and -not $script:sshTunnelProcess.HasExited) {
        return
    }

    try {
        Start-SshTunnel
    }
    catch {
        if ($requireSshTunnel) {
            throw
        }
        Write-Host "[worker] AVISO: no se pudo levantar túnel SSH; continuo porque KS_WORKER_REQUIRE_SSH_TUNNEL=0" -ForegroundColor Yellow
    }
}
function Invoke-WorkerCleanup([string]$Reason = 'startup') {
    if (-not $cleanupEnabled) { return }
    $cleanupScript = Join-Path $here 'cleanup-worker.ps1'
    if (Test-Path $cleanupScript) {
        Write-Host "[worker] Ejecutando cleanup ($Reason)..."
        & $cleanupScript `
            -WorkerRoot $here `
            -LogRetentionDays (Get-EnvInt -Name 'KS_WORKER_LOG_RETENTION_DAYS' -Default 7) `
            -SpoolTempRetentionDays (Get-EnvInt -Name 'KS_WORKER_SPOOL_RETENTION_DAYS' -Default 14) `
            -MaxLogMB (Get-EnvInt -Name 'KS_WORKER_MAX_LOG_MB' -Default 200) `
            -KeepLogMB (Get-EnvInt -Name 'KS_WORKER_KEEP_LOG_MB' -Default 50)
    }
}
if ($cleanupEnabled) {
    Invoke-WorkerCleanup -Reason 'startup'
}

[Environment]::SetEnvironmentVariable('PYTHONPATH', $here, 'Process')
[Environment]::SetEnvironmentVariable('KS_WORKER_BROWSER_MODE', 'local-chrome', 'Process')
# KS_WORKER_HEADLESS se lee desde .env.windows (1=headless para scraping; discover usa su propio Chrome visible)
[Environment]::SetEnvironmentVariable('KS_WORKER_LOCK_FILE', (Join-Path $workerLogDir 'remote_worker.lock'), 'Process')
[Environment]::SetEnvironmentVariable('PYTHONWARNINGS', 'ignore::DeprecationWarning', 'Process')

if ($RunOnce) {
    [Environment]::SetEnvironmentVariable('KS_WORKER_RUN_ONCE', '1', 'Process')
}

# Idempotencia fuerte: si ya hay worker(s) Python activo(s), no lanzar otro.
$existingWorkers = @(
    Get-CimInstance Win32_Process |
        Where-Object {
            $_.Name -in @('python.exe', 'pythonw.exe') -and
            $_.CommandLine -like '*-m app.remote_worker*' -and
            $_.CommandLine -like "*$here*"
        }
)
if ($existingWorkers.Count -gt 0) {
    if ($existingWorkers.Count -gt 1) {
        $keep = ($existingWorkers | Sort-Object ProcessId | Select-Object -First 1)
        $existingWorkers |
            Where-Object { $_.ProcessId -ne $keep.ProcessId } |
            ForEach-Object {
                try { Stop-Process -Id $_.ProcessId -Force } catch {}
            }
        Write-Host "[worker] Detectados duplicados. Se conserva PID $($keep.ProcessId) y se cierran los demás."
    }
    $pids = ($existingWorkers | Select-Object -ExpandProperty ProcessId) -join ', '
    Write-Host "[worker] Ya hay worker(s) activo(s). PID(s): $pids"
    exit 0
}

# Evita workers duplicados si el script se ejecuta varias veces.
$mutexName = 'Global\OpenProfitRemoteWorker'
$mutex = New-Object System.Threading.Mutex($false, $mutexName)
$hasLock = $false

try {
    $hasLock = $mutex.WaitOne(0)
    if (-not $hasLock) {
        Write-Host "[worker] Ya hay una instancia en ejecución. No se inicia otra."
        exit 0
    }

    $pythonExe = Resolve-WorkerPython -WorkerDir $here

    $serverUrl = [Environment]::GetEnvironmentVariable('SERVER_URL', 'Process')
    $deviceKey = [Environment]::GetEnvironmentVariable('DEVICE_KEY', 'Process')
    if ([string]::IsNullOrWhiteSpace($serverUrl)) {
        throw "SERVER_URL no está definido. Revisa distributed-worker/.env.windows"
    }
    if ([string]::IsNullOrWhiteSpace($deviceKey)) {
        throw "DEVICE_KEY no está definido. Revisa distributed-worker/.env.windows"
    }

    Set-Location $here

    Ensure-SshTunnel

    while ($true) {
        Ensure-SshTunnel

        & $pythonExe -m app.remote_worker
        $exitCode = $LASTEXITCODE

        if ($exitCode -eq 42) {
            Write-Host "[worker] Update solicitado por servidor. Reiniciando worker..."
            if ($cleanupOnUpdate) {
                Invoke-WorkerCleanup -Reason 'server-update'
            }
            Start-Sleep -Seconds 2
            continue
        }

        if ($exitCode -ne 0) {
            Write-Host "[worker] Proceso terminó con código $exitCode. Reintento en 5s..."
            Start-Sleep -Seconds 5
            continue
        }

        break
    }
}
finally {
    Stop-SshTunnel
    if ($hasLock) {
        try {
            $mutex.ReleaseMutex()
        }
        catch {}
    }
    $mutex.Dispose()
}