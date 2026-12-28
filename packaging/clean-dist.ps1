[CmdletBinding(SupportsShouldProcess=$true)]
param(
    [switch] $ArchivesOnly
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$Root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$DistRoot = Join-Path $Root 'dist\win64'
$Project = Get-Content -LiteralPath (Join-Path $Root 'pyproject.toml') -Raw
$VersionMatch = [regex]::Match($Project, '(?m)^version\s*=\s*"([^"]+)"')
if (-not $VersionMatch.Success) { throw 'Unable to read project version.' }
$Version = $VersionMatch.Groups[1].Value
$CurrentArchive = "momo_uta-$Version-win-x64-full.zip"
$CurrentChecksums = "momo_uta-$Version-checksums.txt"
if (-not (Test-Path -LiteralPath $DistRoot -PathType Container)) {
    Write-Host "Nothing to clean: $DistRoot"
    exit 0
}
$targets = [System.Collections.Generic.List[string]]::new()
$variantRoot = Join-Path $DistRoot 'full'
if (-not $ArchivesOnly) {
    $targets.Add((Join-Path $variantRoot 'momo-uta-full'))
}
$targets.Add((Join-Path $DistRoot $CurrentArchive))
$targets.Add((Join-Path $DistRoot $CurrentChecksums))
# Only current versioned outputs are targeted; native helpers, build/, model caches,
# and user state remain outside the target set.
# VERSIONS.txt is retained because it is unversioned and may describe a
# historical/manual package; the next build safely overwrites it.
$rootPrefix = $Root.TrimEnd('\') + '\'
foreach ($target in ($targets | Select-Object -Unique)) {
    $resolved = [System.IO.Path]::GetFullPath($target)
    if (-not $resolved.StartsWith($rootPrefix, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "Refusing to clean path outside checkout: $resolved"
    }
    if ($resolved -eq (Join-Path $Root 'dist\native')) {
        throw 'Refusing to clean native helper output.'
    }
    if (Test-Path -LiteralPath $resolved) {
        if ($PSCmdlet.ShouldProcess($resolved, 'Remove generated Windows distribution output')) {
            Remove-Item -LiteralPath $resolved -Recurse -Force
        } else {
            Write-Host "Would remove $resolved"
        }
    }
}
if (Test-Path -LiteralPath $variantRoot -PathType Container) {
    $children = @(Get-ChildItem -LiteralPath $variantRoot -Force)
    if ($children.Count -eq 0 -and $PSCmdlet.ShouldProcess($variantRoot, 'Remove empty variant directory')) {
        Remove-Item -LiteralPath $variantRoot -Force
    }
}
Write-Host "Windows distribution cleanup complete (archivesOnly=$ArchivesOnly)."
