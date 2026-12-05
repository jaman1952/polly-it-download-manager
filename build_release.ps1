param(
    [switch]$SkipOneFile
)
$ErrorActionPreference = "Stop"
$localPy = Join-Path $env:LOCALAPPDATA "Programs\Python\Python312\python.exe"
$py = if (Test-Path $localPy) { $localPy } else { (Get-Command python).Source }
$csc = "C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe"

Stop-Process -Name "PollyITDownloadManager*" -Force -ErrorAction SilentlyContinue
Start-Sleep -Milliseconds 300

Write-Host "[1/4] Building slim --onedir bundle..."
& $py -m PyInstaller --noconfirm --clean PollyITDownloadManager_onedir.spec
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "[2/4] Compressing --onedir with solid LZMA2 (tar.xz)..."
$payload = "build\app_payload.tar.xz"
if (Test-Path $payload) { Remove-Item -Force $payload }
$env:XZ_OPT = "-9"
tar.exe -C "dist\PollyITDownloadManager_dir" -cJf $payload .
$env:XZ_OPT = $null
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "[3/4] Compiling native Setup Wizard (~61 KB stub + LZMA2 payload)..."
New-Item -ItemType Directory -Force -Path "release", "dist_final" | Out-Null
& $csc /nologo /target:winexe /optimize+ /platform:x64 /win32icon:app_icon.ico `
    /out:"dist\Polly_IT_Download_Manager_Setup.exe" `
    /resource:"$payload",app_payload.tar.xz `
    /r:System.dll /r:System.Drawing.dll /r:System.Windows.Forms.dll `
    setup_native.cs
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Copy-Item -Force "dist\Polly_IT_Download_Manager_Setup.exe" "release\Polly_IT_Download_Manager_Setup.exe"
Copy-Item -Force "dist\Polly_IT_Download_Manager_Setup.exe" "dist_final\Polly_IT_Download_Manager_Setup.exe"

if (-not $SkipOneFile) {
    Write-Host "[4/4] Building slimmed portable --onefile EXE..."
    & $py -m PyInstaller --noconfirm --clean PollyITDownloadManager.spec
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    Copy-Item -Force "dist\PollyITDownloadManager.exe" "release\PollyITDownloadManager.exe"
    Copy-Item -Force "dist\PollyITDownloadManager.exe" "dist_final\PollyITDownloadManager.exe"
}

Get-Item "dist\Polly_IT_Download_Manager_Setup.exe", "release\Polly_IT_Download_Manager_Setup.exe", "dist_final\Polly_IT_Download_Manager_Setup.exe" | Format-Table FullName, Length, LastWriteTime -AutoSize
