<#
.SYNOPSIS
  Idempotently build the zero-modification local test client sandbox at
  .\test_client\ (Doc 03 Catch #4).

  - Creates mklink /J ONLY on 5 strictly read-only media dirs:
      ImagePacks2, Video, Music, SoundPacks, Fonts
  - Physically copies (NEVER hard-links!) root executable/DLL/INI/PVF files,
    plugins\, and start\.
  - Skips pvfUtility_BackUpPvf, DNF启动.exe, Conn_server.ini, username.ini,
    BugTrace.log, CrashDNF2.cra.
  - Rewrites test_client\0725.ini Server=<ServerIp> and test_client\mlpz.data.
  - Verifies .\client\ has 0 changes afterwards.
#>
[CmdletBinding()]
param(
    [string]$SourceClientDir = '.\client',
    [string]$TestClientDir   = '.\test_client',
    [string]$ServerIp        = '127.0.0.1',
    [string]$VerifyScript    = '.\tools\verify_client_untouched.ps1',
    [string]$ManifestPath    = '.\tools\client_baseline_manifest.json'
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

# Safety guard: TestClientDir must NEVER equal or reside inside SourceClientDir
$srcNorm = (Resolve-Path -LiteralPath $SourceClientDir).Path.TrimEnd('\')
if ($TestClientDir.TrimEnd('\').ToLowerInvariant().StartsWith($srcNorm.ToLowerInvariant())) {
    Write-Error "SAFETY ABORT: TestClientDir ($TestClientDir) cannot be inside SourceClientDir ($srcNorm)"
    exit 2
}

# 1. Capture baseline snapshot if not yet present
if (-not (Test-Path -LiteralPath $ManifestPath)) {
    & $VerifyScript -CreateBaseline -ClientDir $srcNorm -ManifestPath $ManifestPath
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

# 2. Ensure sandbox directory exists
if (-not (Test-Path -LiteralPath $TestClientDir)) {
    New-Item -ItemType Directory -Path $TestClientDir -Force | Out-Null
}

# 3. Create mklink /J ONLY for 5 strictly read-only media directories
$junctionDirs = @('ImagePacks2', 'Video', 'Music', 'SoundPacks', 'Fonts')
foreach ($dir in $junctionDirs) {
    $srcPath = Join-Path $srcNorm $dir
    $dstPath = Join-Path $TestClientDir $dir
    if (-not (Test-Path -LiteralPath $srcPath -PathType Container)) {
        Write-Warning "Source media directory missing, skipping junction: $srcPath"
        continue
    }
    if (Test-Path -LiteralPath $dstPath) {
        $item = Get-Item -LiteralPath $dstPath -Force
        if (($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) {
            # Safely unlink existing junction without touching target contents
            cmd /c "rmdir `"$dstPath`"" | Out-Null
        } else {
            Write-Error "Refusing to overwrite non-junction directory at $dstPath"
            exit 2
        }
    }
    $out = cmd /c "mklink /J `"$dstPath`" `"$srcPath`"" 2>&1
    if ($LASTEXITCODE -ne 0) {
        Write-Error "mklink /J failed for $dir : $out"
        exit 2
    }
    Write-Host "[JUNCTION] $dir -> $srcPath"
}

# 4. Physically copy small mutable/executable subdirectories (plugins, start)
$copyDirs = @('plugins', 'start')
foreach ($dir in $copyDirs) {
    $srcPath = Join-Path $srcNorm $dir
    $dstPath = Join-Path $TestClientDir $dir
    if (Test-Path -LiteralPath $dstPath) {
        $item = Get-Item -LiteralPath $dstPath -Force
        if (($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) {
            Write-Error "SAFETY ABORT: $dstPath is a reparse point! Refusing recursive delete."
            exit 2
        }
        Remove-Item -LiteralPath $dstPath -Recurse -Force
    }
    Copy-Item -LiteralPath $srcPath -Destination $dstPath -Recurse -Force
    Write-Host "[COPY DIR] $dir (physical isolated copy)"
}

# 5. Physically copy root files (skip production launcher/credentials/logs)
$skipFiles = @(
    'DNF启动.exe',
    'Conn_server.ini',
    'username.ini',
    'BugTrace.log',
    'CrashDNF2.cra'
)

$copiedCount = 0
$copiedBytes = [int64]0
Get-ChildItem -LiteralPath $srcNorm -File -Force | ForEach-Object {
    if ($skipFiles -contains $_.Name) {
        Write-Host "[SKIP] $($_.Name)"
        return
    }
    $dstFile = Join-Path $TestClientDir $_.Name
    Copy-Item -LiteralPath $_.FullName -Destination $dstFile -Force
    # Clear Hidden attribute on copied libeay32.dll etc. so tooling inspects cleanly if needed, keeping normal file
    $copiedCount++
    $copiedBytes += $_.Length
}
Write-Host ("[COPY ROOT] {0} files ({1:N2} MB) copied physically" -f $copiedCount, ($copiedBytes / 1MB))

# 6. Verify ZERO hard-links on critical files (Script.pvf, dnf.exe)
foreach ($fName in @('Script.pvf', 'dnf.exe', '0725.ini', 'fd.ini')) {
    $p = Join-Path $TestClientDir $fName
    if (Test-Path -LiteralPath $p) {
        $links = @(fsutil hardlink list "$p" 2>$null | Where-Object { $_.Trim() -ne '' })
        if ($links.Count -gt 1) {
            Write-Error "SAFETY ABORT: $p has hardlink count $($links.Count) > 1!"
            exit 2
        }
    }
}
Write-Host "[SAFE] Verified physical isolation (hardlink count == 1 on Script.pvf / dnf.exe / INIs)"

# 7. Rewrite test_client\0725.ini (GB18030) to point Server=<ServerIp>
$iniPath = Join-Path $TestClientDir '0725.ini'
$gbEnc = [System.Text.Encoding]::GetEncoding(54936) # GB18030
$iniText = [System.IO.File]::ReadAllText($iniPath, $gbEnc)
$iniNew = [System.Text.RegularExpressions.Regex]::Replace(
    $iniText,
    '(?m)^Server\s*=\s*[^\r\n]*',
    "Server=$ServerIp"
)
[System.IO.File]::WriteAllText($iniPath, $iniNew, $gbEnc)
Write-Host "[PATCH] test_client\0725.ini -> Server=$ServerIp"

# 8. Regenerate test_client\mlpz.data for ServerIp (header 0d 0f 3e 03 + u32 le len + zlib)
$mlpzPath = Join-Path $TestClientDir 'mlpz.data'
python -c "
import struct, zlib, sys
ip = sys.argv[1]
out_path = sys.argv[2]
import os
db_pass = os.environ.get('REDNF_DB_PASS', 'CHANGE_ME_DB_PASS')
payload = f'{ip}\r\ngame\r\n{db_pass}\r\n85\r\n'.encode('ascii')
blob = b'\x0d\x0f\x3e\x03' + struct.pack('<I', len(payload)) + zlib.compress(payload)
with open(out_path, 'wb') as f:
    f.write(blob)
print(f'[PATCH] test_client\\mlpz.data -> {ip} ({len(blob)} bytes)')
" $ServerIp $mlpzPath
if ($LASTEXITCODE -ne 0) {
    Write-Error "Failed to regenerate mlpz.data"
    exit 2
}

# 9. Assert zero references to BLOCKED_PROD_IP (if REDNF_BLOCKED_PROD_IP is set) in test_client\*.ini
$blockedIp = $env:REDNF_BLOCKED_PROD_IP
if ($blockedIp) {
    $prodHits = Select-String -Path (Join-Path $TestClientDir '*.ini') -SimpleMatch $blockedIp -ErrorAction SilentlyContinue
    if ($prodHits) {
        Write-Error "SAFETY ABORT: Blocked production IP still found in test_client\*.ini!"
        exit 2
    }
    Write-Host "[SAFE] Confirmed 0 occurrences of REDNF_BLOCKED_PROD_IP in test_client\*.ini"
}

# 10. Run read-only integrity guard on original production client\
& $VerifyScript -ClientDir $srcNorm -ManifestPath $ManifestPath
exit $LASTEXITCODE
