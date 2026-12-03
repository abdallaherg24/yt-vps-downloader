$ErrorActionPreference = "Stop"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

function Refresh-SessionPath {
    $machine = [Environment]::GetEnvironmentVariable("Path", "Machine")
    $user = [Environment]::GetEnvironmentVariable("Path", "User")
    $extra = @(
        "$env:USERPROFILE\.deno\bin",
        "$env:LOCALAPPDATA\Microsoft\WinGet\Links",
        "$env:ProgramFiles\Cloudflare\Cloudflare WARP",
        "$env:LOCALAPPDATA\Programs\Python\Python311",
        "$env:LOCALAPPDATA\Programs\Python\Python311\Scripts",
        "$env:ProgramFiles\Python311",
        "$env:ProgramFiles\Python311\Scripts",
        "$env:LOCALAPPDATA\ffmpeg\bin"
    ) -join ";"
    $env:Path = "$machine;$user;$extra"
}

function Add-UserPath {
    param([string]$Dir)
    if (-not $Dir -or -not (Test-Path $Dir)) { return }
    $current = [Environment]::GetEnvironmentVariable("Path", "User")
    $parts = @()
    if ($current) { $parts = @($current -split ";" | Where-Object { $_ -ne "" }) }
    if ($parts -notcontains $Dir) {
        $newPath = (@($parts) + $Dir) -join ";"
        [Environment]::SetEnvironmentVariable("Path", $newPath, "User")
    }
}

function Test-TcpPort {
    param([string]$TargetHost, [int]$Port, [int]$TimeoutMs = 1500)
    $tcp = New-Object System.Net.Sockets.TcpClient
    try {
        $iar = $tcp.BeginConnect($TargetHost, $Port, $null, $null)
        if (-not $iar.AsyncWaitHandle.WaitOne($TimeoutMs, $false)) { return $false }
        $tcp.EndConnect($iar)
        return $true
    } catch {
        return $false
    } finally {
        $tcp.Close()
    }
}

function Invoke-CheckedNative {
    param([string]$FilePath, [string[]]$Arguments)
    $prev = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $output = & $FilePath @Arguments 2>&1
        $code = $LASTEXITCODE
        return @{ Output = $output; ExitCode = $code }
    } finally {
        $ErrorActionPreference = $prev
    }
}

function Install-WingetPkg {
    param([string]$Id)
    $check = Invoke-CheckedNative "winget" @("list", "--exact", "--id", $Id, "--accept-source-agreements")
    if ($check.ExitCode -ne 0) {
        $res = Invoke-CheckedNative "winget" @("install", "--exact", "--id", $Id, "--silent", "--accept-source-agreements", "--accept-package-agreements")
        if ($res.ExitCode -ne 0 -and $res.ExitCode -ne -1978335189) {
            throw "winget failed installing $Id (exit $($res.ExitCode))"
        }
    }
}

$hasWinget = [bool](Get-Command winget -ErrorAction SilentlyContinue)
Refresh-SessionPath

if (-not (Get-Command warp-cli -ErrorAction SilentlyContinue) -and -not (Test-Path "$env:ProgramFiles\Cloudflare\Cloudflare WARP\warp-cli.exe")) {
    if ($hasWinget) {
        Install-WingetPkg "Cloudflare.Warp"
    } else {
        $warpMsi = Join-Path $env:TEMP "Cloudflare_WARP.msi"
        Invoke-WebRequest -Uri "https://1111-releases.cloudflareclient.com/win/latest" -OutFile $warpMsi
        Start-Process msiexec.exe -ArgumentList "/i `"$warpMsi`" /quiet /norestart" -Wait
        Remove-Item $warpMsi -Force -ErrorAction SilentlyContinue
    }
    Refresh-SessionPath
}

$warpCli = (Get-Command warp-cli -ErrorAction SilentlyContinue).Source
if (-not $warpCli) { $warpCli = "$env:ProgramFiles\Cloudflare\Cloudflare WARP\warp-cli.exe" }
if (-not (Test-Path $warpCli)) { throw "warp-cli.exe not found." }

$svc = Get-Service -Name "CloudflareWARP" -ErrorAction SilentlyContinue
if ($svc -and $svc.Status -ne "Running") { Start-Service -Name "CloudflareWARP" }

for ($i = 0; $i -lt 15; $i++) {
    $st = Invoke-CheckedNative $warpCli @("--accept-tos", "status")
    if ($st.ExitCode -eq 0) { break }
    Start-Sleep -Seconds 2
}

$reg = Invoke-CheckedNative $warpCli @("--accept-tos", "registration", "show")
if ($reg.ExitCode -ne 0) {
    $newReg = Invoke-CheckedNative $warpCli @("--accept-tos", "registration", "new")
    if ($newReg.ExitCode -ne 0) { throw "WARP registration failed." }
}

$modeRes = Invoke-CheckedNative $warpCli @("--accept-tos", "mode", "proxy")
if ($modeRes.ExitCode -ne 0) { throw "Failed to set WARP proxy mode; aborting connect to protect RDP." }
$portRes = Invoke-CheckedNative $warpCli @("--accept-tos", "proxy", "port", "40000")
if ($portRes.ExitCode -ne 0) { throw "Failed to set WARP proxy port 40000." }
$connRes = Invoke-CheckedNative $warpCli @("--accept-tos", "connect")
if ($connRes.ExitCode -ne 0) { throw "Failed to connect WARP in proxy mode." }

function Get-Python311 {
    $pyLauncher = Get-Command py -ErrorAction SilentlyContinue
    if ($pyLauncher) {
        $chk = Invoke-CheckedNative $pyLauncher.Source @("-3.11", "--version")
        if ($chk.ExitCode -eq 0) { return @{ Cmd = $pyLauncher.Source; Args = @("-3.11") } }
    }
    foreach ($cmd in (Get-Command python -All -ErrorAction SilentlyContinue)) {
        if ($cmd.Source -and $cmd.Source -notlike "*\WindowsApps\*") {
            $chk = Invoke-CheckedNative $cmd.Source @("--version")
            if ($chk.ExitCode -eq 0 -and ($chk.Output -join " ") -match "Python 3\.1[1-9]") {
                return @{ Cmd = $cmd.Source; Args = @() }
            }
        }
    }
    foreach ($candidate in @(
        "$env:LOCALAPPDATA\Programs\Python\Python311\python.exe",
        "$env:ProgramFiles\Python311\python.exe"
    )) {
        if (Test-Path $candidate) { return @{ Cmd = $candidate; Args = @() } }
    }
    return $null
}

$pyInfo = Get-Python311
if (-not $pyInfo) {
    if ($hasWinget) {
        Install-WingetPkg "Python.Python.3.11"
    } else {
        $pyExe = Join-Path $env:TEMP "python-3.11.9-amd64.exe"
        Invoke-WebRequest -Uri "https://www.python.org/ftp/python/3.11.9/python-3.11.9-amd64.exe" -OutFile $pyExe
        Start-Process $pyExe -ArgumentList "/quiet InstallAllUsers=1 PrependPath=1 Include_test=0" -Wait
        Remove-Item $pyExe -Force -ErrorAction SilentlyContinue
    }
    Refresh-SessionPath
    $pyInfo = Get-Python311
}
if (-not $pyInfo) { throw "Python 3.11+ executable not found after installation." }

if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue)) {
    if ($hasWinget) {
        Install-WingetPkg "Gyan.FFmpeg"
    } else {
        $ffZip = Join-Path $env:TEMP "ffmpeg.zip"
        $ffExtract = Join-Path $env:TEMP "ffmpeg_extract"
        $ffTarget = "$env:LOCALAPPDATA\ffmpeg\bin"
        Invoke-WebRequest -Uri "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip" -OutFile $ffZip
        if (Test-Path $ffExtract) { Remove-Item $ffExtract -Recurse -Force }
        Expand-Archive -Path $ffZip -DestinationPath $ffExtract -Force
        $binDir = Get-ChildItem -Path $ffExtract -Directory | ForEach-Object { Join-Path $_.FullName "bin" } | Where-Object { Test-Path $_ } | Select-Object -First 1
        if (-not $binDir) { throw "FFmpeg bin directory not found in archive." }
        New-Item -ItemType Directory -Path $ffTarget -Force | Out-Null
        Copy-Item -Path "$binDir\*" -Destination $ffTarget -Force
        Add-UserPath $ffTarget
        Remove-Item $ffZip, $ffExtract -Recurse -Force -ErrorAction SilentlyContinue
    }
    Refresh-SessionPath
}

$ffmpegCmd = Get-Command ffmpeg -ErrorAction SilentlyContinue
if ($ffmpegCmd -and $ffmpegCmd.Source) {
    Add-UserPath (Split-Path $ffmpegCmd.Source -Parent)
}

if (-not (Get-Command deno -ErrorAction SilentlyContinue)) {
    if ($hasWinget) {
        Install-WingetPkg "DenoLand.Deno"
    } else {
        Invoke-RestMethod "https://deno.land/install.ps1" | Invoke-Expression
    }
    Refresh-SessionPath
}

$denoExe = (Get-Command deno -ErrorAction SilentlyContinue).Source
if (-not $denoExe) { $denoExe = "$env:USERPROFILE\.deno\bin\deno.exe" }
if (-not (Test-Path $denoExe)) { throw "deno.exe not found." }
Add-UserPath (Split-Path $denoExe -Parent)
Refresh-SessionPath

$repoDir = if ($PSScriptRoot) { $PSScriptRoot } else { (Get-Location).Path }

$pyCmd = $pyInfo.Cmd
$pyPrefix = $pyInfo.Args

$pipUp = Invoke-CheckedNative $pyCmd (@($pyPrefix) + @("-m", "pip", "install", "--upgrade", "pip"))
if ($pipUp.ExitCode -ne 0) { throw "Failed to upgrade pip." }
$ytUp = Invoke-CheckedNative $pyCmd (@($pyPrefix) + @("-m", "pip", "install", "--upgrade", "--pre", "yt-dlp[default]", "bgutil-ytdlp-pot-provider"))
if ($ytUp.ExitCode -ne 0) { throw "Failed to install or update yt-dlp and bgutil-ytdlp-pot-provider." }
$ytVer = Invoke-CheckedNative $pyCmd (@($pyPrefix) + @("-m", "yt_dlp", "--version"))
if ($ytVer.ExitCode -ne 0) { throw "yt-dlp verification failed." }
$reqFile = Join-Path $repoDir "requirements.txt"
if (Test-Path $reqFile) {
    $reqRes = Invoke-CheckedNative $pyCmd (@($pyPrefix) + @("-m", "pip", "install", "-r", $reqFile))
    if ($reqRes.ExitCode -ne 0) { throw "Failed to install requirements.txt dependencies." }
}

$bgutilDir = Join-Path $env:LOCALAPPDATA "bgutil-ytdlp-pot-provider"
if (-not (Test-Path (Join-Path $bgutilDir "server\src\main.ts"))) {
    if (Get-Command git -ErrorAction SilentlyContinue) {
        if (Test-Path $bgutilDir) { Remove-Item $bgutilDir -Recurse -Force }
        git clone --depth 1 "https://github.com/Brainicism/bgutil-ytdlp-pot-provider.git" $bgutilDir
    } else {
        $bgZip = Join-Path $env:TEMP "bgutil.zip"
        $bgExtract = Join-Path $env:TEMP "bgutil_extract"
        Invoke-WebRequest -Uri "https://github.com/Brainicism/bgutil-ytdlp-pot-provider/archive/HEAD.zip" -OutFile $bgZip
        if (Test-Path $bgExtract) { Remove-Item $bgExtract -Recurse -Force }
        Expand-Archive -Path $bgZip -DestinationPath $bgExtract -Force
        $inner = Get-ChildItem -Path $bgExtract -Directory | Select-Object -First 1
        if (-not $inner) { throw "Extracted bgutil directory not found." }
        if (Test-Path $bgutilDir) { Remove-Item $bgutilDir -Recurse -Force }
        Move-Item -Path $inner.FullName -Destination $bgutilDir
        Remove-Item $bgZip, $bgExtract -Recurse -Force -ErrorAction SilentlyContinue
    }
}

$serverDir = Join-Path $bgutilDir "server"
Push-Location $serverDir
try {
    & $denoExe install --allow-scripts=npm:canvas --frozen
} finally {
    Pop-Location
}

$nodeModulesDir = Join-Path $serverDir "node_modules"
$workDir = if (Test-Path $nodeModulesDir) { $nodeModulesDir } else { $serverDir }
$entryScript = if (Test-Path $nodeModulesDir) { "../src/main.ts" } else { "src/main.ts" }
$denoArgs = "run --allow-env --allow-net --allow-ffi=. --allow-read=. $entryScript --port 4416"

try {
    $action = New-ScheduledTaskAction -Execute $denoExe -Argument $denoArgs -WorkingDirectory $workDir
    $trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
    Register-ScheduledTask -TaskName "bgutil-pot-server" -Action $action -Trigger $trigger -Force | Out-Null
} catch {}

$portOpen = Test-TcpPort -TargetHost "127.0.0.1" -Port 4416 -TimeoutMs 1000

if (-not $portOpen) {
    Start-Process -FilePath $denoExe -ArgumentList $denoArgs -WorkingDirectory $workDir -WindowStyle Hidden
}

$envFile = Join-Path $repoDir ".env"
$exampleFile = Join-Path $repoDir ".env.example"
if (-not (Test-Path $envFile)) {
    if (Test-Path $exampleFile) {
        Copy-Item $exampleFile $envFile
    } else {
        [System.IO.File]::WriteAllText($envFile, "", (New-Object System.Text.UTF8Encoding $false))
    }
}

$lines = @([System.IO.File]::ReadAllLines($envFile))
$updates = [ordered]@{
    "PROXY_URL" = "socks5://127.0.0.1:40000"
    "YT_MERGE_FORMAT" = "mp4"
}
foreach ($key in $updates.Keys) {
    $pattern = "^#?\s*$([regex]::Escape($key))\s*=.*$"
    $matched = $false
    for ($i = 0; $i -lt $lines.Count; $i++) {
        if ($lines[$i] -match $pattern) {
            $lines[$i] = "$key=$($updates[$key])"
            $matched = $true
        }
    }
    if (-not $matched) {
        $lines += "$key=$($updates[$key])"
    }
}
$content = (($lines | Where-Object { $_ -ne $null }) -join "`n") + "`n"
[System.IO.File]::WriteAllText($envFile, $content, (New-Object System.Text.UTF8Encoding $false))

$warpOk = Test-TcpPort -TargetHost "127.0.0.1" -Port 40000 -TimeoutMs 2000
if ($warpOk) {
    Write-Host "[OK] WARP SOCKS5 proxy responding on 127.0.0.1:40000"
} else {
    Write-Host "[WARN] WARP SOCKS5 proxy not responding on 127.0.0.1:40000"
}

$bgutilOk = $false
for ($i = 0; $i -lt 5; $i++) {
    try {
        $pingRes = Invoke-WebRequest -Uri "http://127.0.0.1:4416/ping" -UseBasicParsing -TimeoutSec 2
        if ($pingRes.StatusCode -eq 200) {
            $bgutilOk = $true
            break
        }
    } catch {}
    Start-Sleep -Seconds 1
}
if ($bgutilOk) {
    Write-Host "[OK] bgutil PO token server responding on http://127.0.0.1:4416/ping"
} else {
    Write-Host "[WARN] bgutil PO token server not responding on http://127.0.0.1:4416/ping"
}
