[CmdletBinding(SupportsShouldProcess=$true)]
param(
    [switch] $ArchivesOnly
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$Root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$DistRoot = Join-Path $Root 'dist\win64'
if (-not (Test-Path -LiteralPath $DistRoot -PathType Container)) {
    Write-Host "Nothing to clean: $DistRoot"
    exit 0
}
$targets = [System.Collections.Generic.List[string]]::new()
if (-not $ArchivesOnly) {
    foreach ($dir in Get-ChildItem -LiteralPath $DistRoot -Directory -Force) {
        $targets.Add($dir.FullName)
    }
}
foreach ($file in Get-ChildItem -LiteralPath $DistRoot -File -Force) {
    if ($file.Name -eq 'VERSIONS.txt' -or $file.Name -eq 'SHA256SUMS.txt' -or
        $file.Name -like '*-checksums.txt' -or $file.Name -like '*.zip') {
        $targets.Add($file.FullName)
    }
}
# All generated package outputs (every version and variant) are targeted;
# native helpers, build/, model caches, and user state remain outside dist\win64.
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
Write-Host "Windows distribution cleanup complete (archivesOnly=$ArchivesOnly)."
