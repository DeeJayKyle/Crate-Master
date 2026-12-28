# The FFmpeg that goes into the downloads: BtbN's newest stable LGPL build for Windows.
# The file is compared with the checksum its publisher lists, and must have the MP3 encoder.
$ErrorActionPreference = "Stop"
$assets = gh api repos/BtbN/FFmpeg-Builds/releases/tags/latest --jq '.assets[].name'
# Prefer the newest stable release branch; fall back to master.
$pick = $assets | Where-Object { $_ -match '^ffmpeg-n(\d+(\.\d+)*)-latest-win64-lgpl-[\d.]+\.zip$' } |
        Sort-Object { [version]($_ -replace '^ffmpeg-n(\d+(\.\d+)*).*','$1' -replace '^(\d+)$','$1.0') } |
        Select-Object -Last 1
if (-not $pick) { $pick = 'ffmpeg-master-latest-win64-lgpl.zip' }
$dl = Join-Path $env:RUNNER_TEMP "ffmpeg-dl"
gh release download latest -R BtbN/FFmpeg-Builds -p $pick -p checksums.sha256 -D $dl
if ($LASTEXITCODE -ne 0) { throw "FFmpeg couldn't be downloaded" }
$is = (Get-FileHash (Join-Path $dl $pick) -Algorithm SHA256).Hash.ToLower()
$line = Get-Content (Join-Path $dl "checksums.sha256") | Where-Object { $_ -match ('\s\*?' + [regex]::Escape($pick) + '$') } | Select-Object -First 1
if (-not $line) { throw "no checksum is listed for $pick" }
if (($line -split '\s+')[0].ToLower() -ne $is) { throw "$pick doesn't match its checksum" }
Write-Host "Using $pick, sha256 $is"
Expand-Archive (Join-Path $dl $pick) -DestinationPath $dl
$dir = Get-ChildItem $dl -Directory | Select-Object -First 1
$ff = Join-Path $dir.FullName "bin\ffmpeg.exe"
& $ff -hide_banner -version | Select-Object -First 1
# CrateMate's MP3 conversion needs the LAME encoder.
$enc = & $ff -hide_banner -encoders
if (-not ($enc | Select-String 'libmp3lame')) { throw "this FFmpeg build lacks libmp3lame" }
"dir=$($dir.FullName)" >> $env:GITHUB_OUTPUT
