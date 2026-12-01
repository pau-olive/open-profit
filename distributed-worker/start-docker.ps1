$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $here

Write-Host ""
Write-Host "=== Open Profit Worker ===" -ForegroundColor Cyan
Write-Host ""

$server = Read-Host "URL o IP del servidor (ej: mi-servidor.local o https://open-profit.com/api)"
$key    = Read-Host "DEVICE_KEY"

if ([string]::IsNullOrWhiteSpace($server) -or [string]::IsNullOrWhiteSpace($key)) {
    Write-Host "ERROR: URL/IP y DEVICE_KEY son obligatorios." -ForegroundColor Red
    exit 1
}

# Si ya es una URL completa la usamos tal cual; si es solo IP/host le ponemos http://...:8001
if ($server -match '^https?://') {
    $serverUrl = $server.TrimEnd('/')
} else {
    $serverUrl = "http://${server}:8001"
}

$envPath = Join-Path $here ".env"
if (Test-Path $envPath) {
    Set-ItemProperty -Path $envPath -Name IsReadOnly -Value $false -ErrorAction SilentlyContinue
    Remove-Item -Path $envPath -Force
}

$envContent = "SERVER_URL=$serverUrl`r`nDEVICE_KEY=$key`r`nKS_WORKER_REQUIRE_SSH_TUNNEL=0`r`nKS_WORKER_SSH_TUNNEL_ENABLED=0"
$envContent | Out-File -FilePath $envPath -Encoding ASCII -NoNewline
Write-Host ""
Write-Host "Configuracion guardada. Construyendo imagen (puede tardar unos minutos la primera vez)..." -ForegroundColor Yellow

docker compose up -d --build

Write-Host ""
Write-Host "Worker arrancado. Mostrando logs (Ctrl+C para salir):" -ForegroundColor Green
Write-Host ""
docker compose logs -f open_profit_worker
