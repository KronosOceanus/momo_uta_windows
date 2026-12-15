[CmdletBinding(SupportsShouldProcess=$true)]
param(
    [ValidateSet('thin','full','all')]
    [string] $Variant = 'all',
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
$variants = if ($Variant -eq 'all') { @('thin','full') } else { @($Variant) }
$targets = [System.Collections.Generic.List[string]]::new()
foreach ($v in $variants) {
    $variantRoot = Join-Path $DistRoot $v
    if (-not $ArchivesOnly) {
        $targets.Add((Join-Path $variantRoot ("momo-uta-$v")))
    }
    if (Test-Path -LiteralPath $variantRoot -PathType Container) {
        Get-ChildItem -LiteralPath $variantRoot -File -Filter '*.zip' -ErrorAction SilentlyContinue |
            ForEach-Object { $targets.Add($_.FullName) }
    }
}
# Archives and release summaries are generated outputs; native helpers, build/,
# model caches, and user state are intentionally outside this target set.
Get-ChildItem -LiteralPath $DistRoot -File -Filter 'momo_uta-*-checksums.txt' -ErrorAction SilentlyContinue |
    ForEach-Object { $targets.Add($_.FullName) }
$targets.Add((Join-Path $DistRoot 'VERSIONS.txt'))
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
foreach ($v in $variants) {
    $variantRoot = Join-Path $DistRoot $v
    if (Test-Path -LiteralPath $variantRoot -PathType Container) {
        $children = @(Get-ChildItem -LiteralPath $variantRoot -Force)
        if ($children.Count -eq 0 -and $PSCmdlet.ShouldProcess($variantRoot, 'Remove empty variant directory')) {
            Remove-Item -LiteralPath $variantRoot -Force
        }
    }
}
Write-Host "Windows distribution cleanup complete (variant=$Variant, archivesOnly=$ArchivesOnly)."
