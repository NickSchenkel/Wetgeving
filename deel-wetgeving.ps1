# Wetgeving-app openbaar delen via Tailscale Funnel (aan/uit).
# Aan: iedereen met de link kan de app openen (alleen als deze pc aan staat).
# Uit: alleen jouw eigen apparaten met Tailscale kunnen er nog bij.
param([switch]$Uit)
$ErrorActionPreference = "Continue"
Set-Location $PSScriptRoot
function Fail($t) { Write-Host ""; Write-Host "MISLUKT: $t" -ForegroundColor Red; Read-Host "Druk op Enter om te sluiten"; exit 1 }

$ts = "$env:ProgramFiles\Tailscale\tailscale.exe"
if (-not (Test-Path $ts)) { Fail "Tailscale is niet geinstalleerd. Draai eerst 'Start Wetgeving.bat'." }
function TsState { try { (& $ts status --json 2>$null | Out-String | ConvertFrom-Json).BackendState } catch { "" } }
if ((TsState) -ne "Running") { Fail "Tailscale is niet verbonden. Draai eerst 'Start Wetgeving.bat'." }
$dns = ((& $ts status --json | Out-String | ConvertFrom-Json).Self.DNSName).TrimEnd(".")
$url = "https://$dns"

if ($Uit) {
    & $ts funnel reset
    & $ts serve --bg 8000
    Write-Host ""
    Write-Host "Delen staat UIT. Alleen jouw eigen apparaten met Tailscale kunnen de app nog openen:" -ForegroundColor Green
    Write-Host "  $url"
    Read-Host "Druk op Enter om te sluiten"
    exit 0
}

Write-Host "==> App bijwerken" -ForegroundColor Cyan
docker compose up -d --build
if ($LASTEXITCODE -ne 0) { Fail "docker compose up gaf een fout (zie hierboven). Staat Docker Desktop aan?" }

Write-Host ""
Write-Host "==> Delen aanzetten" -ForegroundColor Cyan
Write-Host "Verschijnt hieronder een link om Funnel aan te zetten? Open die, klik op Enable en wacht even." -ForegroundColor Yellow
& $ts funnel --bg 8000
if ($LASTEXITCODE -ne 0) { Fail "tailscale funnel gaf een fout (zie hierboven)." }

Set-Content -Path (Join-Path $PSScriptRoot "mijn-link.txt") -Value $url -Encoding ASCII
try { Set-Clipboard -Value $url } catch {}
Write-Host ""
Write-Host "Delen staat AAN. Deze link werkt nu voor iedereen (zolang deze pc aan staat):" -ForegroundColor Green
Write-Host "  $url" -ForegroundColor Green
Write-Host "De link staat ook op je klembord. Delen uitzetten: dubbelklik 'Delen uit.bat'."
Write-Host "Tip: test de link op je telefoon met Tailscale uit en wifi uit."
Read-Host "Druk op Enter om te sluiten"
