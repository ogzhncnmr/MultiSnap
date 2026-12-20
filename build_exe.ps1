# MultiSnap tek dosya Windows .exe derleme betigi
# MultiSnap-Tile.ico gomulu, penceresiz, tum assets/icons icinde paketlenir.

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

# Calisan MultiSnap sureci varsa kapat
Get-CimInstance Win32_Process | Where-Object {
    ($_.Name -match 'pythonw' -and $_.CommandLine -match 'MultiSnap') -or $_.Name -eq 'MultiSnap.exe'
} | ForEach-Object {
    Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
}
Start-Sleep -Milliseconds 400

pyinstaller `
    --noconfirm `
    --clean `
    --onefile `
    --windowed `
    --name "MultiSnap" `
    --icon "assets\icons\MultiSnap-Tile.ico" `
    --add-data "assets\icons;assets\icons" `
    "MultiSnap.pyw"

Write-Host ""
Write-Host "Hazir: $PSScriptRoot\dist\MultiSnap.exe" -ForegroundColor Green
