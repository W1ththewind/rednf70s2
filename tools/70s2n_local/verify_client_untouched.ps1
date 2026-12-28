<#
.SYNOPSIS
  Read-only integrity guard for the original 70s2n client directory.
  Creates or verifies a cryptographic baseline manifest to guarantee ZERO
  modifications to the production 70s2n client directory.

.PARAMETER CreateBaseline
  Generate (or overwrite with -Force) client_baseline_manifest.json.

.PARAMETER Force
  Allow overwriting an existing baseline manifest when -CreateBaseline is set.
#>
[CmdletBinding()]
param(
    [switch]$CreateBaseline,
    [switch]$Force,
    [string]$ClientDir = (Join-Path (Split-Path -Parent (Split-Path -Parent $PSScriptRoot)) 'client'),
    [string]$ManifestPath = (Join-Path $PSScriptRoot 'client_baseline_manifest.json')
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

if (-not (Test-Path -LiteralPath $ClientDir -PathType Container)) {
    Write-Error "Client directory not found: $ClientDir"
    exit 2
}

function Get-StringSha256([string]$Text) {
    $sha = [System.Security.Cryptography.SHA256]::Create()
    try {
        $bytes = [System.Text.Encoding]::UTF8.GetBytes($Text)
        $hash = $sha.ComputeHash($bytes)
        return ([System.BitConverter]::ToString($hash)).Replace('-', '').ToLowerInvariant()
    } finally {
        $sha.Dispose()
    }
}

function Build-Snapshot([string]$Root) {
    $rootResolved = (Resolve-Path -LiteralPath $Root).Path.TrimEnd('\')

    # 1. All root-level files (full SHA-256)
    $rootFiles = @{}
    $items = Get-ChildItem -LiteralPath $rootResolved -File -Force | Sort-Object Name
    foreach ($f in $items) {
        $h = (Get-FileHash -LiteralPath $f.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
        $rootFiles[$f.Name] = [ordered]@{
            length   = [int64]$f.Length
            mtimeUtc = $f.LastWriteTimeUtc.ToString('o')
            sha256   = $h
        }
    }

    # 2. Small executable/plugin subdirectories (full per-file SHA-256)
    $deepHashDirs = @('plugins', 'start')
    $deepDirs = [ordered]@{}
    foreach ($d in $deepHashDirs) {
        $dp = Join-Path $rootResolved $d
        $map = [ordered]@{}
        if (Test-Path -LiteralPath $dp -PathType Container) {
            $files = Get-ChildItem -LiteralPath $dp -Recurse -File -Force | Sort-Object FullName
            foreach ($f in $files) {
                $rel = $f.FullName.Substring($rootResolved.Length + 1)
                $h = (Get-FileHash -LiteralPath $f.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
                $map[$rel] = [ordered]@{
                    length   = [int64]$f.Length
                    mtimeUtc = $f.LastWriteTimeUtc.ToString('o')
                    sha256   = $h
                }
            }
        }
        $deepDirs[$d] = $map
    }

    # 3. All top-level subdirectories (exact file inventory digest: relPath|length|mtimeUtc)
    $subDirs = [ordered]@{}
    $dirs = Get-ChildItem -LiteralPath $rootResolved -Directory -Force | Sort-Object Name
    foreach ($dir in $dirs) {
        $files = @(Get-ChildItem -LiteralPath $dir.FullName -Recurse -File -Force | Sort-Object FullName)
        $totalBytes = [int64]0
        $sb = New-Object System.Text.StringBuilder
        foreach ($f in $files) {
            $totalBytes += $f.Length
            $rel = $f.FullName.Substring($rootResolved.Length + 1)
            [void]$sb.Append($rel).Append('|').Append($f.Length).Append('|').Append($f.LastWriteTimeUtc.Ticks).Append("`n")
        }
        $subDirs[$dir.Name] = [ordered]@{
            fileCount      = $files.Count
            totalBytes     = $totalBytes
            inventoryHash  = Get-StringSha256 $sb.ToString()
        }
    }

    return [ordered]@{
        schemaVersion = 1
        capturedUtc   = [DateTime]::UtcNow.ToString('o')
        clientDir     = $rootResolved
        rootFileCount = $rootFiles.Count
        rootFiles     = $rootFiles
        deepDirs      = $deepDirs
        subDirs       = $subDirs
    }
}

if ($CreateBaseline) {
    if ((Test-Path -LiteralPath $ManifestPath) -and (-not $Force)) {
        Write-Host "[INFO] Baseline manifest already exists (use -Force to overwrite): $ManifestPath"
        exit 0
    }
    $parent = Split-Path -Path $ManifestPath -Parent
    if (-not (Test-Path -LiteralPath $parent)) {
        New-Item -ItemType Directory -Path $parent -Force | Out-Null
    }
    Write-Host "[INFO] Capturing read-only baseline snapshot of $ClientDir ..."
    $snap = Build-Snapshot $ClientDir
    $json = $snap | ConvertTo-Json -Depth 8
    [System.IO.File]::WriteAllText($ManifestPath, $json, [System.Text.UTF8Encoding]::new($false))
    Write-Host ("[OK] Baseline saved: {0} (rootFiles={1}, subDirs={2})" -f $ManifestPath, $snap.rootFileCount, $snap.subDirs.Count)
    exit 0
}

if (-not (Test-Path -LiteralPath $ManifestPath)) {
    Write-Error "Baseline manifest not found: $ManifestPath. Run with -CreateBaseline first."
    exit 2
}

$baseline = Get-Content -LiteralPath $ManifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
$current = Build-Snapshot $ClientDir

$diffs = New-Object System.Collections.Generic.List[string]

# Compare rootFiles
$baseRootNames = @($baseline.rootFiles.PSObject.Properties.Name)
$currRootNames = @($current.rootFiles.Keys)

foreach ($name in $baseRootNames) {
    if (-not $current.rootFiles.Contains($name)) {
        $diffs.Add("MISSING root file: $name")
        continue
    }
    $b = $baseline.rootFiles.$name
    $c = $current.rootFiles[$name]
    if ($b.length -ne $c.length -or $b.sha256 -ne $c.sha256) {
        $diffs.Add("MODIFIED root file: $name (len $($b.length)->$($c.length), sha256 $($b.sha256)->$($c.sha256))")
    } elseif ($b.mtimeUtc -ne $c.mtimeUtc) {
        $diffs.Add("MTIME_CHANGED root file: $name ($($b.mtimeUtc)->$($c.mtimeUtc))")
    }
}
foreach ($name in $currRootNames) {
    if ($baseRootNames -notcontains $name) {
        $diffs.Add("ADDED root file: $name")
    }
}

# Compare deepDirs
foreach ($dProp in $baseline.deepDirs.PSObject.Properties) {
    $dName = $dProp.Name
    $bMap = $dProp.Value
    $cMap = $current.deepDirs[$dName]
    $bKeys = @($bMap.PSObject.Properties.Name)
    $cKeys = @($cMap.Keys)
    foreach ($k in $bKeys) {
        if (-not $cMap.Contains($k)) {
            $diffs.Add("MISSING $dName file: $k")
            continue
        }
        $b = $bMap.$k
        $c = $cMap[$k]
        if ($b.length -ne $c.length -or $b.sha256 -ne $c.sha256) {
            $diffs.Add("MODIFIED $dName file: $k (sha256 $($b.sha256)->$($c.sha256))")
        } elseif ($b.mtimeUtc -ne $c.mtimeUtc) {
            $diffs.Add("MTIME_CHANGED $dName file: $k")
        }
    }
    foreach ($k in $cKeys) {
        if ($bKeys -notcontains $k) {
            $diffs.Add("ADDED $dName file: $k")
        }
    }
}

# Compare subDirs
$baseSubNames = @($baseline.subDirs.PSObject.Properties.Name)
$currSubNames = @($current.subDirs.Keys)
foreach ($dName in $baseSubNames) {
    if (-not $current.subDirs.Contains($dName)) {
        $diffs.Add("MISSING subdir: $dName")
        continue
    }
    $b = $baseline.subDirs.$dName
    $c = $current.subDirs[$dName]
    if ($b.fileCount -ne $c.fileCount -or $b.totalBytes -ne $c.totalBytes -or $b.inventoryHash -ne $c.inventoryHash) {
        $diffs.Add("CHANGED subdir: $dName (count $($b.fileCount)->$($c.fileCount), bytes $($b.totalBytes)->$($c.totalBytes), hash $($b.inventoryHash)->$($c.inventoryHash))")
    }
}
foreach ($dName in $currSubNames) {
    if ($baseSubNames -notcontains $dName) {
        $diffs.Add("ADDED subdir: $dName")
    }
}

if ($diffs.Count -eq 0) {
    Write-Host ("[PASS] verify_client_untouched: 0 changes in {0} (rootFiles={1}, subDirs={2})" -f $ClientDir, $current.rootFileCount, $current.subDirs.Count)
    exit 0
} else {
    Write-Host ("[FAIL] verify_client_untouched: {0} difference(s) detected in {1}:" -f $diffs.Count, $ClientDir) -ForegroundColor Red
    foreach ($d in $diffs) {
        Write-Host "  - $d" -ForegroundColor Red
    }
    exit 1
}
