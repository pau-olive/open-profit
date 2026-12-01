param(
    [switch]$Uninstall
)

$ErrorActionPreference = 'Stop'

$taskName   = 'OpenProfitWorker'
$here       = Split-Path -Parent $MyInvocation.MyCommand.Path
$scriptPath = Join-Path $here 'run-worker.ps1'
$logPath    = Join-Path $here 'logs\autostart.log'

if ($Uninstall) {
    if (Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue) {
        Unregister-ScheduledTask -TaskName $taskName -Confirm:$false
        Write-Host "OK: tarea '$taskName' eliminada."
    } else {
        Write-Host "La tarea '$taskName' no existe."
    }
    exit 0
}

if (-not (Test-Path $scriptPath)) {
    Write-Host "ERROR: no encuentro run-worker.ps1 en $here" -ForegroundColor Red
    exit 1
}

# Crear carpeta de logs si no existe
$logsDir = Join-Path $here 'logs'
if (-not (Test-Path $logsDir)) { New-Item -ItemType Directory -Path $logsDir | Out-Null }

$action = New-ScheduledTaskAction `
    -Execute 'powershell.exe' `
    -Argument "-WindowStyle Hidden -ExecutionPolicy Bypass -File `"$scriptPath`" 2>&1 >> `"$logPath`"" `
    -WorkingDirectory $here

# Arrancar al iniciar sesión del usuario actual
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME

$settings = New-ScheduledTaskSettingsSet `
    -ExecutionTimeLimit (New-TimeSpan -Hours 0) `
    -RestartCount 99 `
    -RestartInterval (New-TimeSpan -Minutes 1) `
    -StartWhenAvailable

# Si ya existe, la sobreescribimos
if (Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue) {
    Unregister-ScheduledTask -TaskName $taskName -Confirm:$false
}

Register-ScheduledTask `
    -TaskName $taskName `
    -Action $action `
    -Trigger $trigger `
    -Settings $settings `
    -Description 'Open Profit Worker — arranca automaticamente al iniciar sesion' `
    -RunLevel Highest | Out-Null

Write-Host "OK: tarea '$taskName' registrada. El worker arrancara solo al iniciar sesion." -ForegroundColor Green
Write-Host "Log: $logPath"
Write-Host ""
Write-Host "Para desinstalarlo: powershell -ExecutionPolicy Bypass -File install-autostart.ps1 -Uninstall"

# Preguntar si arrancar ahora tambien
$ans = Read-Host 'Arrancar el worker ahora? (S/n)'
if ([string]::IsNullOrWhiteSpace($ans) -or $ans.Trim().ToLower() -in @('s','si','y','yes')) {
    Write-Host 'Arrancando worker...' -ForegroundColor Cyan
    Start-ScheduledTask -TaskName $taskName
    Start-Sleep -Seconds 2
    $state = (Get-ScheduledTask -TaskName $taskName).State
    Write-Host "Estado de la tarea: $state"
}

# Leer SERVER_URL para mostrarlo en las instrucciones finales
$_envWin = Join-Path $here '.env.windows'
$_envBase = Join-Path $here '.env'
$_serverUrl = ''
foreach ($_envFile in @($_envWin, $_envBase)) {
    if (Test-Path $_envFile) {
        $line = Get-Content $_envFile -ErrorAction SilentlyContinue | Where-Object { $_ -match '^\s*SERVER_URL=' } | Select-Object -First 1
        if ($line) { $_serverUrl = ($line -split '=', 2)[1].Trim(); break }
    }
}
$_panelUrl = $_serverUrl.TrimEnd('/')
if ($_panelUrl -match '/api$') { $_panelUrl = $_panelUrl.Substring(0, $_panelUrl.Length - 4) }

Write-Host ''
Write-Host '============================================================' -ForegroundColor Cyan
Write-Host '  TUTORIAL COMPLETO — Open Profit Worker (Windows)          ' -ForegroundColor Cyan
Write-Host '============================================================' -ForegroundColor Cyan
Write-Host ''
Write-Host '  PASO 1 — Configurar el worker (solo la primera vez)' -ForegroundColor White
Write-Host '  -------------------------------------------------------' -ForegroundColor DarkGray
Write-Host '  Ejecuta setup-worker.ps1 para crear .env.windows:' -ForegroundColor Gray
Write-Host '    powershell -ExecutionPolicy Bypass -File setup-worker.ps1' -ForegroundColor Yellow
Write-Host '  Te pedira:' -ForegroundColor Gray
Write-Host '    - SERVER_URL  (ej: http://mi-servidor.local:8001/api)' -ForegroundColor Gray
Write-Host '    - DEVICE_KEY  (pega la clave del dispositivo creado en el panel)' -ForegroundColor Gray
Write-Host '    - SSH tunnel  (pon 0 si estas en la misma red local)' -ForegroundColor Gray
Write-Host ''
Write-Host '  PASO 2 — Registrar el autoarranque (este script)' -ForegroundColor White
Write-Host '  -------------------------------------------------------' -ForegroundColor DarkGray
Write-Host '  Registra una tarea de Windows que arranca el worker' -ForegroundColor Gray
Write-Host '  automaticamente cada vez que inicias sesion:' -ForegroundColor Gray
Write-Host '    powershell -ExecutionPolicy Bypass -File install-autostart.ps1' -ForegroundColor Yellow
Write-Host '  Para desinstalarlo:' -ForegroundColor Gray
Write-Host '    powershell -ExecutionPolicy Bypass -File install-autostart.ps1 -Uninstall' -ForegroundColor Yellow
Write-Host ''
Write-Host '  PASO 3 — Arrancar el worker ahora' -ForegroundColor White
Write-Host '  -------------------------------------------------------' -ForegroundColor DarkGray
Write-Host '  Si en el paso anterior dijiste "n", arrancalo manualmente:' -ForegroundColor Gray
Write-Host '    powershell -ExecutionPolicy Bypass -File run-worker.ps1' -ForegroundColor Yellow
Write-Host '  La ventana debe quedarse abierta — eso es normal.' -ForegroundColor Gray
Write-Host '  Si la cierras, el worker se para (a menos que lo inicie la tarea).' -ForegroundColor Gray
Write-Host ''
Write-Host '  PASO 4 — Sincronizar el dispositivo en el panel web' -ForegroundColor White
Write-Host '  -------------------------------------------------------' -ForegroundColor DarkGray
Write-Host '  a) Espera 20-30 segundos para que el worker envie su' -ForegroundColor Gray
Write-Host '     primer heartbeat al servidor.' -ForegroundColor Gray
Write-Host '  b) Abre el panel web en tu navegador:' -ForegroundColor Gray
if ($_panelUrl) {
    Write-Host "       $_panelUrl" -ForegroundColor Yellow
} else {
    Write-Host '       http://<IP-servidor>:<puerto>' -ForegroundColor Yellow
}
Write-Host '  c) Ve a  Ajustes > Dispositivos' -ForegroundColor Gray
Write-Host '  d) Selecciona tu dispositivo en el desplegable' -ForegroundColor Gray
Write-Host '  e) Haz clic en  Sincronizar' -ForegroundColor Gray
Write-Host '     Si ves "Exito" en verde, todo esta listo.' -ForegroundColor Green
Write-Host ''
Write-Host '  AVISO: si sale "Fallo de sincronizacion" espera otros 15s' -ForegroundColor Yellow
Write-Host '         y vuelve a intentarlo.' -ForegroundColor Yellow
Write-Host ''
Write-Host '  PASO 5 — Verificar que el worker esta activo' -ForegroundColor White
Write-Host '  -------------------------------------------------------' -ForegroundColor DarkGray
Write-Host '  En el panel web, en Ajustes > Dispositivos, deberas ver' -ForegroundColor Gray
Write-Host '  el dispositivo con estado "Conectado" y el ultimo heartbeat.' -ForegroundColor Gray
Write-Host '  Si aparece "Desconectado", revisa que run-worker.ps1 sigue' -ForegroundColor Gray
Write-Host '  corriendo en la ventana de PowerShell.' -ForegroundColor Gray
Write-Host ''
Write-Host '  RESOLUCION DE PROBLEMAS' -ForegroundColor White
Write-Host '  -------------------------------------------------------' -ForegroundColor DarkGray
Write-Host '  - El worker no aparece en el desplegable:' -ForegroundColor Gray
Write-Host '    El worker nunca se conecto. Arrancalo con run-worker.ps1' -ForegroundColor Gray
Write-Host '    y espera 30s antes de intentar sincronizar.' -ForegroundColor Gray
Write-Host '  - Error de conexion al servidor:' -ForegroundColor Gray
Write-Host '    Comprueba SERVER_URL en .env.windows y que el servidor' -ForegroundColor Gray
Write-Host '    esta accesible desde este PC.' -ForegroundColor Gray
Write-Host '  - Empezar desde cero:' -ForegroundColor Gray
Write-Host '    powershell -ExecutionPolicy Bypass -File install-autostart.ps1 -Uninstall' -ForegroundColor Yellow
Write-Host '    Remove-Item -Force .env.windows' -ForegroundColor Yellow
Write-Host '    Remove-Item -Recurse -Force .venv' -ForegroundColor Yellow
Write-Host '    Y vuelve al Paso 1.' -ForegroundColor Gray
Write-Host ''
Write-Host '============================================================' -ForegroundColor Cyan
