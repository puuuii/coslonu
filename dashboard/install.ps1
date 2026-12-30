# Bruin DAC (dac) と Bruin CLI を Windows 用公式リリースから ~/.local/bin にインストールする。
# 公式 install.sh は sh 前提のため、Windows ではリリース zip を直接展開する。
# 使い方: powershell -ExecutionPolicy Bypass -File dashboard/install.ps1
$ErrorActionPreference = 'Stop'
$binDir = Join-Path $env:USERPROFILE '.local\bin'
New-Item -ItemType Directory -Force -Path $binDir | Out-Null

function Install-Zip {
    param([string]$Url, [string]$ZipName)
    $zip = Join-Path $binDir $ZipName
    Write-Host "Downloading $Url ..."
    Invoke-WebRequest -Uri $Url -OutFile $zip
    python -c "import zipfile,sys; zipfile.ZipFile(sys.argv[1]).extractall(sys.argv[2])" $zip $binDir
    Remove-Item $zip
}

# DAC: https://github.com/bruin-data/dac/releases (Windows x86_64 zip)
Install-Zip -Url 'https://github.com/bruin-data/dac/releases/download/v0.35.3/dac_Windows_x86_64.zip' -ZipName 'dac.zip'
# Bruin CLI: https://github.com/bruin-data/bruin/releases (Windows x86_64 zip)
# DAC はクエリ実行に `bruin query` を shell out するため必須。
Install-Zip -Url 'https://github.com/bruin-data/bruin/releases/download/v0.11.868/bruin_Windows_x86_64.zip' -ZipName 'bruin.zip'

& (Join-Path $binDir 'dac.exe') --version
& (Join-Path $binDir 'bruin.exe') --version
Write-Host "Installed to $binDir (PATH に含まれているか確認してください）"
