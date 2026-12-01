param(
    [switch]$Run,
    [switch]$NoBuild
)

$ErrorActionPreference = 'Stop'

function Read-NonEmpty([string]$Prompt, [string]$Default = $null) {
    while ($true) {
        if ($Default) {
            $value = Read-Host "$Prompt [$Default]"
            if ([string]::IsNullOrWhiteSpace($value)) { $value = $Default }
        } else {
            $value = Read-Host $Prompt
        }
        if (-not [string]::IsNullOrWhiteSpace($value)) {
            return $value.Trim()
        }
    }
}

function Get-EnvVarValue([string]$Path, [string]$Name) {
    if (-not (Test-Path $Path)) { return $null }
    try {
        $line = Get-Content -Path $Path -ErrorAction Stop | Where-Object { $_ -match "^\s*$Name=" } | Select-Object -First 1
        if (-not $line) { return $null }
        $value = $line.Substring($line.IndexOf('=') + 1)
        if ([string]::IsNullOrWhiteSpace($value)) { return $null }
        return $value.Trim()
    } catch {
        return $null
    }
}

function Upsert-EnvVar([string]$Path, [string]$Name, [string]$Value) {
    $lines = @()
    if (Test-Path $Path) {
        $lines = Get-Content -Path $Path
    }

    $updated = $false
    for ($i = 0; $i -lt $lines.Count; $i++) {
        if ($lines[$i] -match "^\s*$Name=") {
            $lines[$i] = "$Name=$Value"
            $updated = $true
        }
    }

    if (-not $updated) {
        if ($lines.Count -gt 0 -and $lines[-1] -ne '') { $lines += '' }
        $lines += "$Name=$Value"
    }

    $lines | Set-Content -Path $Path -Encoding UTF8
}

function Try-WorkerConfigProbe([string]$ServerUrl, [string]$DeviceKey) {
    $candidates = @($ServerUrl.TrimEnd('/'))
    if (-not $ServerUrl.TrimEnd('/').ToLower().EndsWith('/api')) {
        $candidates += ($ServerUrl.TrimEnd('/') + '/api')
    }

    foreach ($base in $candidates) {
        try {
            $uri = $base.TrimEnd('/') + '/worker/config'
            $headers = @{ 'X-Worker-Key' = $DeviceKey }
            $res = Invoke-RestMethod -Method Get -Uri $uri -Headers $headers -TimeoutSec 10
            if ($null -ne $res.device) {
                return @{ ok = $true; base = $base; device = $res.device }
            }
        } catch {
            continue
        }
    }

    return @{ ok = $false }
}

function Get-HostFromServerUrl([string]$ServerUrl) {
    if ([string]::IsNullOrWhiteSpace($ServerUrl)) { return '' }
    try {
        $uri = [Uri]$ServerUrl
        $h = $uri.Host; return (if ($h) { $h } else { '' }).Trim()
    } catch {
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

function Resolve-PythonLauncher() {
    $py = Get-Command py -ErrorAction SilentlyContinue
    if ($py) {
        return @{ executable = $py.Source; args = @('-3') }
    }

    $python = Get-Command python -ErrorAction SilentlyContinue
    if ($python) {
        return @{ executable = $python.Source; args = @() }
    }

    throw "No encuentro 'py' ni 'python' en PATH. Instala Python 3 antes de continuar."
}

function Ensure-WorkerRuntime([string]$VenvPath, [string]$RequirementsPath) {
    $launcher = Resolve-PythonLauncher
    $pythonExe = Join-Path $VenvPath 'Scripts\python.exe'

    if (-not (Test-Path $pythonExe)) {
        Write-Host "Preparando entorno Python en $VenvPath" -ForegroundColor Cyan
        & $launcher.executable @($launcher.args + @('-m', 'venv', $VenvPath))
    }

    Write-Host "Instalando dependencias del worker" -ForegroundColor Cyan
    & $pythonExe -m pip install --disable-pip-version-check --upgrade pip
    & $pythonExe -m pip install --disable-pip-version-check -r $RequirementsPath
    & $pythonExe -c "import httpx, playwright, psutil, websockets"
}

function Find-ChromePath() {
    $candidates = @($env:KS_WORKER_CHROME_PATH)

    if (-not [string]::IsNullOrWhiteSpace($env:PROGRAMFILES)) {
        $candidates += (Join-Path $env:PROGRAMFILES 'Google\Chrome\Application\chrome.exe')
    }
    if (-not [string]::IsNullOrWhiteSpace(${env:PROGRAMFILES(X86)})) {
        $candidates += (Join-Path ${env:PROGRAMFILES(X86)} 'Google\Chrome\Application\chrome.exe')
    }
    if (-not [string]::IsNullOrWhiteSpace($env:LOCALAPPDATA)) {
        $candidates += (Join-Path $env:LOCALAPPDATA 'Google\Chrome\Application\chrome.exe')
    }

    foreach ($candidate in $candidates) {
        if (-not [string]::IsNullOrWhiteSpace($candidate) -and (Test-Path $candidate)) {
            return $candidate
        }
    }

    return $null
}

$here = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $here

$sharedEnvPath = Join-Path $here '.env'
$envPath = Join-Path $here '.env.windows'
$venvPath = Join-Path $here '.venv'
$requirementsPath = Join-Path $here 'requirements.worker.txt'

Write-Host "=== Open Profit worker setup (Windows nativo) ==="
Write-Host "Este asistente creará/actualizará distributed-worker/.env.windows"
Write-Host "Esta carpeta ya es autónoma y puede moverse sola a otro servidor"
Write-Host "Recomendado: usa una DEVICE_KEY distinta a la del worker Docker para no pisar el mismo dispositivo"
Write-Host ""

$existingServerUrl = Get-EnvVarValue -Path $envPath -Name 'SERVER_URL'
if (-not $existingServerUrl) { $existingServerUrl = Get-EnvVarValue -Path $sharedEnvPath -Name 'SERVER_URL' }
$existingDeviceKey = Get-EnvVarValue -Path $envPath -Name 'DEVICE_KEY'
if (-not $existingDeviceKey) { $existingDeviceKey = Get-EnvVarValue -Path $sharedEnvPath -Name 'DEVICE_KEY' }
$existingUpdateUrl = Get-EnvVarValue -Path $envPath -Name 'KS_WORKER_UPDATE_URL'
if (-not $existingUpdateUrl) { $existingUpdateUrl = Get-EnvVarValue -Path $sharedEnvPath -Name 'KS_WORKER_UPDATE_URL' }
$existingRequireSsh = Get-EnvVarValue -Path $envPath -Name 'KS_WORKER_REQUIRE_SSH_TUNNEL'
if (-not $existingRequireSsh) { $existingRequireSsh = Get-EnvVarValue -Path $sharedEnvPath -Name 'KS_WORKER_REQUIRE_SSH_TUNNEL' }
$existingSshHost = Get-EnvVarValue -Path $envPath -Name 'KS_WORKER_SSH_HOST'
if (-not $existingSshHost) { $existingSshHost = Get-EnvVarValue -Path $sharedEnvPath -Name 'KS_WORKER_SSH_HOST' }
$existingSshUser = Get-EnvVarValue -Path $envPath -Name 'KS_WORKER_SSH_USER'
if (-not $existingSshUser) { $existingSshUser = Get-EnvVarValue -Path $sharedEnvPath -Name 'KS_WORKER_SSH_USER' }
$existingSshPort = Get-EnvVarValue -Path $envPath -Name 'KS_WORKER_SSH_PORT'
if (-not $existingSshPort) { $existingSshPort = Get-EnvVarValue -Path $sharedEnvPath -Name 'KS_WORKER_SSH_PORT' }
$existingSshRemotePort = Get-EnvVarValue -Path $envPath -Name 'KS_WORKER_SSH_REMOTE_PORT'
if (-not $existingSshRemotePort) { $existingSshRemotePort = Get-EnvVarValue -Path $sharedEnvPath -Name 'KS_WORKER_SSH_REMOTE_PORT' }
$existingSshLocalPort = Get-EnvVarValue -Path $envPath -Name 'KS_WORKER_SSH_LOCAL_PORT'
if (-not $existingSshLocalPort) { $existingSshLocalPort = Get-EnvVarValue -Path $sharedEnvPath -Name 'KS_WORKER_SSH_LOCAL_PORT' }
$existingSshKeyPath = Get-EnvVarValue -Path $envPath -Name 'KS_WORKER_SSH_KEY_PATH'
if (-not $existingSshKeyPath) { $existingSshKeyPath = Get-EnvVarValue -Path $sharedEnvPath -Name 'KS_WORKER_SSH_KEY_PATH' }

$serverDefault = if ($existingServerUrl) { $existingServerUrl } else { 'http://127.0.0.1:8000' }
$serverUrl = Read-NonEmpty "SERVER_URL (Enter para mantener)" $serverDefault

if ($existingDeviceKey) {
    $rawDeviceKey = Read-Host "DEVICE_KEY (pega la clave; Enter para mantener la actual)"
    $deviceKey = if ([string]::IsNullOrWhiteSpace($rawDeviceKey)) { $existingDeviceKey } else { $rawDeviceKey.Trim() }
} else {
    $deviceKey = Read-NonEmpty "DEVICE_KEY (pega la clave del dispositivo)"
}

$updatePrompt = "KS_WORKER_UPDATE_URL (URL privada de actualización; Enter para omitir)"
if ($existingUpdateUrl) {
    $rawUpdateUrl = Read-Host "$updatePrompt [actual configurada]"
    $updateUrl = if ([string]::IsNullOrWhiteSpace($rawUpdateUrl)) { $existingUpdateUrl } else { $rawUpdateUrl.Trim() }
} else {
    $rawUpdateUrl = Read-Host $updatePrompt
    $updateUrl = if ([string]::IsNullOrWhiteSpace($rawUpdateUrl)) { '' } else { $rawUpdateUrl.Trim() }
}

$requireSshDefault = if ($existingRequireSsh) { $existingRequireSsh } else { '1' }
$requireSshTunnel = Read-NonEmpty "KS_WORKER_REQUIRE_SSH_TUNNEL (1 obligatorio / 0 opcional)" $requireSshDefault

$autoSshHost = Get-HostFromServerUrl -ServerUrl $serverUrl
$autoSshUser = if ($env:USERNAME) { $env:USERNAME } else { 'worker' }
$autoSshRemotePort = Get-DefaultRemoteSshPort -Seed $deviceKey

$sshHost = if ($existingSshHost) { $existingSshHost } else { $autoSshHost }
$sshUser = if ($existingSshUser) { $existingSshUser } else { $autoSshUser }
$sshPort = if ($existingSshPort) { $existingSshPort } else { '222' }
$sshRemotePort = if ($existingSshRemotePort) { $existingSshRemotePort } else { $autoSshRemotePort }
$sshLocalPort = if ($existingSshLocalPort) { $existingSshLocalPort } else { '222' }
$sshKeyPath = if ($existingSshKeyPath) { $existingSshKeyPath } else { '' }

if ($requireSshTunnel -eq '1') {
    $sshHost = Read-NonEmpty "KS_WORKER_SSH_HOST (host SSH al que se conecta el worker)" $sshHost
    $sshUser = Read-NonEmpty "KS_WORKER_SSH_USER (usuario SSH)" $sshUser
    $sshPort = Read-NonEmpty "KS_WORKER_SSH_PORT" $sshPort
    $sshRemotePort = Read-NonEmpty "KS_WORKER_SSH_REMOTE_PORT (puerto remoto publicado en servidor SSH)" $sshRemotePort
    $sshLocalPort = Read-NonEmpty "KS_WORKER_SSH_LOCAL_PORT (normalmente 222)" $sshLocalPort
    $rawSshKeyPath = Read-Host "KS_WORKER_SSH_KEY_PATH (ruta a clave privada; Enter para omitir)"
    if (-not [string]::IsNullOrWhiteSpace($rawSshKeyPath)) {
        $sshKeyPath = $rawSshKeyPath.Trim()
    }
}

if (-not (Test-Path $envPath)) {
    @(
        '# Generado por setup-worker.ps1',
        '# Configuración específica del worker Windows nativo',
        "SERVER_URL=$serverUrl",
        "DEVICE_KEY=$deviceKey",
        'KS_WORKER_UPDATE_URL=',
        "KS_WORKER_REQUIRE_SSH_TUNNEL=$requireSshTunnel",
        "KS_WORKER_SSH_HOST=$sshHost",
        "KS_WORKER_SSH_USER=$sshUser",
        "KS_WORKER_SSH_PORT=$sshPort",
        "KS_WORKER_SSH_REMOTE_PORT=$sshRemotePort",
        "KS_WORKER_SSH_LOCAL_PORT=$sshLocalPort",
        'KS_WORKER_SSH_REMOTE_BIND_HOST=127.0.0.1',
        'KS_WORKER_SSH_STRICT_HOST_KEY_CHECKING=accept-new',
        'KS_WORKER_SSH_SERVER_ALIVE_INTERVAL=30',
        'KS_WORKER_SSH_SERVER_ALIVE_COUNT_MAX=3',
        "KS_WORKER_SSH_KEY_PATH=$sshKeyPath",
        'KS_DISCOVER_MANUAL_CAPTURE=1',
        'KS_DISCOVER_MANUAL_WAIT_SECONDS=3600',
        'KS_WORKER_BROWSER_MODE=local-chrome',
        'KS_WORKER_HEADLESS=1'
    ) | Set-Content -Path $envPath -Encoding UTF8
    Write-Host "OK: creado $envPath"
} else {
    Upsert-EnvVar -Path $envPath -Name 'SERVER_URL' -Value $serverUrl
    Upsert-EnvVar -Path $envPath -Name 'DEVICE_KEY' -Value $deviceKey
    Write-Host "OK: actualizado $envPath"
}

Upsert-EnvVar -Path $envPath -Name 'KS_WORKER_UPDATE_URL' -Value $updateUrl
Upsert-EnvVar -Path $envPath -Name 'KS_WORKER_REQUIRE_SSH_TUNNEL' -Value $requireSshTunnel
Upsert-EnvVar -Path $envPath -Name 'KS_WORKER_SSH_HOST' -Value $sshHost
Upsert-EnvVar -Path $envPath -Name 'KS_WORKER_SSH_USER' -Value $sshUser
Upsert-EnvVar -Path $envPath -Name 'KS_WORKER_SSH_PORT' -Value $sshPort
Upsert-EnvVar -Path $envPath -Name 'KS_WORKER_SSH_REMOTE_PORT' -Value $sshRemotePort
Upsert-EnvVar -Path $envPath -Name 'KS_WORKER_SSH_LOCAL_PORT' -Value $sshLocalPort
Upsert-EnvVar -Path $envPath -Name 'KS_WORKER_SSH_REMOTE_BIND_HOST' -Value '127.0.0.1'
Upsert-EnvVar -Path $envPath -Name 'KS_WORKER_SSH_STRICT_HOST_KEY_CHECKING' -Value 'accept-new'
Upsert-EnvVar -Path $envPath -Name 'KS_WORKER_SSH_SERVER_ALIVE_INTERVAL' -Value '30'
Upsert-EnvVar -Path $envPath -Name 'KS_WORKER_SSH_SERVER_ALIVE_COUNT_MAX' -Value '3'
Upsert-EnvVar -Path $envPath -Name 'KS_WORKER_SSH_KEY_PATH' -Value $sshKeyPath
Upsert-EnvVar -Path $envPath -Name 'KS_DISCOVER_MANUAL_CAPTURE' -Value '1'
Upsert-EnvVar -Path $envPath -Name 'KS_DISCOVER_MANUAL_WAIT_SECONDS' -Value '3600'
Upsert-EnvVar -Path $envPath -Name 'KS_WORKER_BROWSER_MODE' -Value 'local-chrome'
Upsert-EnvVar -Path $envPath -Name 'KS_WORKER_HEADLESS' -Value '1'

if (-not $NoBuild) {
    Ensure-WorkerRuntime -VenvPath $venvPath -RequirementsPath $requirementsPath
} else {
    Write-Host 'AVISO: se omite la preparación del entorno Python por -NoBuild' -ForegroundColor Yellow
}

$chromePath = Find-ChromePath
if ($chromePath) {
    Write-Host "OK: Chrome detectado en $chromePath" -ForegroundColor Green
} else {
    Write-Host 'AVISO: no encuentro Chrome. Instálalo o define KS_WORKER_CHROME_PATH en .env.windows.' -ForegroundColor Yellow
}

if (-not (Test-Path (Join-Path $here 'data\static_scraping_plans.json'))) {
    Write-Host 'AVISO: falta data/static_scraping_plans.json (cópialo desde el servidor).' -ForegroundColor Yellow
}

$probe = Try-WorkerConfigProbe -ServerUrl $serverUrl -DeviceKey $deviceKey
if ($probe.ok) {
    Write-Host "OK: conexión al servidor correcta ($($probe.base))" -ForegroundColor Green
    Write-Host "Dispositivo: $($probe.device.name) ($($probe.device.id))"
} else {
    Write-Host 'AVISO: no pude validar /worker/config ahora mismo (revisa SERVER_URL, puerto, firewall o la clave).' -ForegroundColor Yellow
}

$_panelUrl = $serverUrl.TrimEnd('/')
if ($_panelUrl -match '/api$') { $_panelUrl = $_panelUrl.Substring(0, $_panelUrl.Length - 4) }

Write-Host ''
Write-Host '============================================================' -ForegroundColor Cyan
Write-Host ' PASO FINAL: Sincronizar el dispositivo en el panel web     ' -ForegroundColor Cyan
Write-Host '============================================================' -ForegroundColor Cyan
Write-Host ''
Write-Host '  Una vez el worker este en marcha, ve al panel web:' -ForegroundColor White
Write-Host "  $_panelUrl" -ForegroundColor Yellow
Write-Host '  Ajustes > Dispositivos > selecciona tu dispositivo' -ForegroundColor White
Write-Host '  Espera 30 segundos y pulsa  Sincronizar' -ForegroundColor White
Write-Host ''
Write-Host '  (Si sale "Fallo", espera otros 15s y vuelve a intentarlo)' -ForegroundColor Gray
Write-Host '============================================================' -ForegroundColor Cyan
Write-Host ''

$shouldRun = $Run
if (-not $Run) {
    $answer = Read-Host '¿Arrancar ahora el worker Windows nativo? (S/n)'
    if ([string]::IsNullOrWhiteSpace($answer) -or $answer.Trim().ToLower() -in @('s', 'si', 'y', 'yes')) {
        $shouldRun = $true
    }
}

if ($shouldRun) {
    Write-Host 'Ejecutando: powershell -ExecutionPolicy Bypass -File .\run-worker.ps1' -ForegroundColor Cyan
    powershell -ExecutionPolicy Bypass -File .\run-worker.ps1
}

Write-Host 'Hecho.'