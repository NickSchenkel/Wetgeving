# Wetgeving-app starten en via Tailscale bereikbaar maken op al je apparaten.
# Veilig om vaker te draaien: het werkt alles bij en slaat over wat al klaar is.
$ErrorActionPreference = "Continue"   # PS 5.1: native stderr mag het script niet afbreken
Set-Location $PSScriptRoot

function Step($t) { Write-Host ""; Write-Host "==> $t" -ForegroundColor Cyan }
function Fail($t) { Write-Host ""; Write-Host "MISLUKT: $t" -ForegroundColor Red; Read-Host "Druk op Enter om te sluiten"; exit 1 }

# 1. Docker Desktop
Step "Docker Desktop controleren"
docker info *> $null
if ($LASTEXITCODE -ne 0) {
    $dd = "$env:ProgramFiles\Docker\Docker\Docker Desktop.exe"
    if (-not (Test-Path $dd)) { Fail "Docker Desktop niet gevonden. Installeer het via https://www.docker.com/products/docker-desktop/" }
    Write-Host "Docker Desktop wordt gestart..."
    Start-Process $dd
    for ($i = 0; $i -lt 60; $i++) { Start-Sleep 3; docker info *> $null; if ($LASTEXITCODE -eq 0) { break } }
    if ($LASTEXITCODE -ne 0) { Fail "Docker Desktop start niet op. Open het zelf en draai dit script opnieuw." }
}

# 2. App bouwen en starten (start daarna automatisch mee met Docker Desktop)
Step "Wetgeving-app bouwen en starten (eerste keer duurt een paar minuten)"
docker compose up -d --build
if ($LASTEXITCODE -ne 0) { Fail "docker compose up gaf een fout (zie hierboven)." }
for ($i = 0; $i -lt 30; $i++) {
    try { Invoke-WebRequest -UseBasicParsing http://127.0.0.1:8000/api/status -TimeoutSec 3 | Out-Null; $ok = $true; break } catch { Start-Sleep 2 }
}
if (-not $ok) { Fail "De app reageert niet op http://127.0.0.1:8000. Bekijk de logs met: docker compose logs" }
Write-Host "App draait op http://127.0.0.1:8000" -ForegroundColor Green

# 3. Tailscale installeren (Windows vraagt om toestemming)
Step "Tailscale controleren"
$ts = "$env:ProgramFiles\Tailscale\tailscale.exe"
if (-not (Test-Path $ts)) {
    Write-Host "Tailscale wordt geinstalleerd. Keur de Windows-melding goed."
    winget install --id Tailscale.Tailscale -e --accept-package-agreements --accept-source-agreements
    if (-not (Test-Path $ts)) { Fail "Tailscale-installatie niet gelukt. Installeer het via https://tailscale.com/download/windows en draai dit script opnieuw." }
    Start-Sleep 5
}

# 4. Inloggen bij Tailscale (eenmalig) en altijd verbonden houden
function TsState { try { (& $ts status --json 2>$null | Out-String | ConvertFrom-Json).BackendState } catch { "" } }
$ipn = "$env:ProgramFiles\Tailscale\tailscale-ipn.exe"
if ((Test-Path $ipn) -and -not (Get-Process tailscale-ipn -ErrorAction SilentlyContinue)) {
    Start-Process $ipn
    Start-Sleep 5
}
if ((TsState) -ne "Running") {
    Write-Host "Log in bij Tailscale: open de link die hieronder verschijnt en log in." -ForegroundColor Yellow
    Write-Host "Klik daarna NIET in dit venster; het gaat vanzelf verder." -ForegroundColor Yellow
}
# --unattended: verbinding blijft staan, ook als het Tailscale-venster dicht is of je pc net is opgestart
& $ts up --unattended
for ($i = 0; $i -lt 30 -and (TsState) -ne "Running"; $i++) { Start-Sleep 2 }
if ((TsState) -ne "Running") { Fail "Tailscale is niet verbonden (status: $(TsState)). Klik op het Tailscale-icoon rechtsonder, kies Log in, en draai dit script opnieuw." }
Write-Host "Tailscale verbonden." -ForegroundColor Green
$self = (& $ts status --json | Out-String | ConvertFrom-Json).Self
$dns = $self.DNSName.TrimEnd(".")

# 5. Link maken: eerst https, anders http
Step "Link voor al je apparaten maken"
$cfg = (& $ts serve status 2>$null | Out-String)
if ($cfg -match "127.0.0.1:8000") {
    Write-Host "Link is al ingesteld (delen blijft zoals het was)."
    $global:LASTEXITCODE = 0
} else {
    Write-Host "Verschijnt hieronder een link om Serve/HTTPS aan te zetten? Open die, klik op Enable en wacht even." -ForegroundColor Yellow
    & $ts serve --bg 8000
}
if ($LASTEXITCODE -eq 0) {
    $url = "https://$dns"
} else {
    Write-Host "HTTPS staat nog niet aan in je Tailscale-netwerk; er wordt een http-link gemaakt."
    & $ts serve --bg --http 80 8000
    if ($LASTEXITCODE -ne 0) { Fail "tailscale serve gaf een fout (zie hierboven)." }
    $url = "http://$dns"
}

# 6. Snelkoppeling op het bureaublad en openen
$desktop = [Environment]::GetFolderPath("Desktop")
Set-Content -Path (Join-Path $desktop "Wetgeving.url") -Value "[InternetShortcut]`r`nURL=$url" -Encoding ASCII
Set-Content -Path (Join-Path $PSScriptRoot "mijn-link.txt") -Value $url -Encoding ASCII

Write-Host ""
Write-Host "Klaar! Jouw link:  $url" -ForegroundColor Green
Write-Host "- Op deze pc: snelkoppeling 'Wetgeving' op je bureaublad."
Write-Host "- Op iPhone/iPad: installeer de Tailscale-app, log in met hetzelfde account en open de link."
Write-Host "- De eerste synchronisatie van de wetten loopt nu op de achtergrond (15-45 minuten)."
Start-Process $url
Read-Host "Druk op Enter om dit venster te sluiten"
