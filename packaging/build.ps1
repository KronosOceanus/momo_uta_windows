[CmdletBinding()]
param(
    [ValidateSet('full')]
    [string] $Variant = 'full',
    [switch] $Clean,
    [switch] $SkipNative,
    [switch] $AllowDirty
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$Root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
Set-Location $Root
$GitCommit = (& git rev-parse --verify HEAD).Trim()
if ($LASTEXITCODE -ne 0 -or $GitCommit -notmatch '^[0-9a-fA-F]{40}$') {
    throw 'Unable to resolve the full Git commit for this build.'
}
$GitStatusLines = @(& git status --porcelain=v1 --untracked-files=all)
if ($LASTEXITCODE -ne 0) { throw 'Unable to inspect Git worktree status.' }
$BuildTreeClean = $GitStatusLines.Count -eq 0
if (-not $BuildTreeClean -and -not $AllowDirty) {
    throw 'Refusing release build from a dirty worktree. Commit/stash changes or pass -AllowDirty for a local non-release build.'
}
$Python = Join-Path $Root '.venv\Scripts\python.exe'
if (Test-Path -LiteralPath $Python) {
    $Python = (Resolve-Path $Python).Path
} else {
    $PythonCommand = Get-Command python -ErrorAction Stop
    $Python = $PythonCommand.Source
}
$OutRoot = Join-Path $Root 'dist\win64'
$VariantRoot = Join-Path $OutRoot $Variant
$Name = "momo-uta-$Variant"
$AppDir = Join-Path $VariantRoot $Name
$TorchVersion = '2.7.1+cpu'
$DemucsVersion = '4.1.0'
$NumpyVersion = '1.26.4'

$Project = Get-Content -LiteralPath (Join-Path $Root 'pyproject.toml') -Raw
$VersionMatch = [regex]::Match($Project, '(?m)^version\s*=\s*"([^"]+)"')
if (-not $VersionMatch.Success) { throw 'Unable to read project version.' }
$Version = $VersionMatch.Groups[1].Value
$VersionParts = @($Version.Split('.') | ForEach-Object { [int]$_ })
if ($VersionParts.Count -gt 4) { throw "Windows version resource supports at most four numeric components: $Version" }
while ($VersionParts.Count -lt 4) { $VersionParts += 0 }
$Tuple = $VersionParts -join ', '
$VersionFile = Join-Path $Root 'build\windows-version.txt'
New-Item -ItemType Directory -Force (Split-Path $VersionFile) | Out-Null
$VersionResource = @"
VSVersionInfo(
  ffi=FixedFileInfo(filevers=($Tuple), prodvers=($Tuple), mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([
      StringTable('040904B0', [
        StringStruct('CompanyName', 'Momo Uta'),
        StringStruct('FileDescription', 'Momo uta audio player'),
        StringStruct('FileVersion', '$Version'),
        StringStruct('InternalName', '$Name'),
        StringStruct('OriginalFilename', '$Name.exe'),
        StringStruct('ProductName', 'Momo uta'),
        StringStruct('ProductVersion', '$Version'),
      ])
    ]),
    VarFileInfo([VarStruct('Translation', [0x0409, 1200])])
  ]
)
"@
Set-Content -LiteralPath $VersionFile -Value $VersionResource -Encoding utf8

$FullDependencyCheck = @'
from importlib.metadata import version
import numpy, torch, torchaudio
assert numpy.__version__ == '1.26.4', numpy.__version__
assert torch.__version__ == '2.7.1+cpu', torch.__version__
assert torchaudio.__version__ == '2.7.1+cpu', torchaudio.__version__
assert version('demucs') == '4.1.0', version('demucs')
assert not torch.cuda.is_available()
print(f'numpy={numpy.__version__} torch={torch.__version__} torchaudio={torchaudio.__version__} demucs={version("demucs")}')
'@
$FullDependencyCheck | & $Python -
if ($LASTEXITCODE -ne 0) { throw 'Full build requires torch/torchaudio 2.7.1+cpu and demucs 4.1.0.' }

$CMakeBuild = Join-Path $Root 'build\momo-audio-win-release'
if (-not $SkipNative) {
    if ($env:MOMO_CMAKE_BUILD) {
        $CMakeBuild = (Resolve-Path $env:MOMO_CMAKE_BUILD).Path
        if (-not (Test-Path -LiteralPath (Join-Path $CMakeBuild 'CMakeCache.txt'))) {
            throw "MOMO_CMAKE_BUILD is not a configured CMake directory: $CMakeBuild"
        }
    } else {
        $CMakeVersionOutput = & cmake --version
        if ($LASTEXITCODE -ne 0) { throw 'Unable to determine CMake version.' }
        $CMakeVersionLine = $CMakeVersionOutput | Select-Object -First 1
        $CMakeMajorMatch = [regex]::Match($CMakeVersionLine, '(?i)cmake version\s+(\d+)')
        $CMakeConfigArgs = @()
        if ($CMakeMajorMatch.Success -and [int]$CMakeMajorMatch.Groups[1].Value -ge 4) {
            $CMakeConfigArgs += '-DCMAKE_POLICY_VERSION_MINIMUM=3.5'
        }
        cmake -S native/momo-audio-win -B $CMakeBuild -A x64 @CMakeConfigArgs
        if ($LASTEXITCODE -ne 0) { throw 'CMake configure failed.' }
    }
    cmake --build $CMakeBuild --config Release --parallel
    if ($LASTEXITCODE -ne 0) { throw 'Native audio helper build failed.' }
} elseif (-not (Test-Path -LiteralPath (Join-Path $Root 'dist\native') -PathType Container)) {
    throw '-SkipNative requires prebuilt helpers under dist\native.'
}
$NativeHelper = Join-Path $Root 'dist\native\momo-audio.exe'
$MediaHelper = Join-Path $Root 'dist\native\momo-media.exe'
if (-not (Test-Path -LiteralPath $NativeHelper)) { throw "Missing native helper: $NativeHelper" }
if (-not (Test-Path -LiteralPath $MediaHelper)) { throw "Missing native media helper: $MediaHelper" }

$IconFile = Join-Path $Root 'build\momo-uta.ico'
$env:MOMO_WINDOWS_ICON = $IconFile
$env:MOMO_VARIANT = $Variant
$env:PYTHONPATH = (Join-Path $Root 'src')
$IconScript = @'
from PIL import Image
from pathlib import Path
src = Path('assets/momo-uta-logo.png')
Image.open(src).convert('RGBA').save(Path(__import__('os').environ['MOMO_WINDOWS_ICON']),
                                    format='ICO', sizes=[(16,16),(24,24),(32,32),(48,48),(64,64),(128,128),(256,256)])
'@
$IconScript | & $Python -
if ($LASTEXITCODE -ne 0) { throw 'Unable to generate Windows icon.' }
if ($Clean -and (Test-Path -LiteralPath $AppDir)) {
    Remove-Item -LiteralPath $AppDir -Recurse -Force
}
$PyInstallerArgs = @('--noconfirm', '--distpath', $VariantRoot,
    '--workpath', (Join-Path $Root "build\pyinstaller-$Variant"), 'packaging/windows.spec')
if ($Clean) { $PyInstallerArgs = @('--clean') + $PyInstallerArgs }
& $Python -m PyInstaller @PyInstallerArgs
if ($LASTEXITCODE -ne 0) { throw 'PyInstaller build failed.' }

# Incremental builds can retain payloads from the previous bundled-FFmpeg layout.
$AppRootPrefix = [System.IO.Path]::GetFullPath($AppDir).TrimEnd('\') + '\'
$LegacyFfmpegFiles = @(
    'bin\ffmpeg.exe', 'bin\ffprobe.exe', 'bin\ffplay.exe',
    'licenses\ffmpeg-GPLv3.txt', 'licenses\ffmpeg-buildconf.txt',
    '_internal\licenses\ffmpeg-GPLv3.txt', '_internal\licenses\ffmpeg-buildconf.txt'
)
foreach ($RelativeFile in $LegacyFfmpegFiles) {
    $LegacyFile = [System.IO.Path]::GetFullPath((Join-Path $AppDir $RelativeFile))
    if (-not $LegacyFile.StartsWith($AppRootPrefix, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "Refusing to clean path outside package root: $LegacyFile"
    }
    if (Test-Path -LiteralPath $LegacyFile -PathType Leaf) {
        Remove-Item -LiteralPath $LegacyFile -Force
    }
}

New-Item -ItemType Directory -Force (Join-Path $AppDir 'native') | Out-Null
Copy-Item -LiteralPath $NativeHelper -Destination (Join-Path $AppDir 'native\momo-audio.exe') -Force
Copy-Item -LiteralPath $MediaHelper -Destination (Join-Path $AppDir 'native\momo-media.exe') -Force
Copy-Item -LiteralPath (Join-Path $Root 'packaging\README-Windows.txt') -Destination $AppDir -Force
Copy-Item -LiteralPath (Join-Path $Root 'LICENSE') -Destination $AppDir -Force
Copy-Item -LiteralPath (Join-Path $Root 'THIRD_PARTY_NOTICES.md') -Destination $AppDir -Force
$Meta = [ordered]@{
    app = 'momo uta'
    version = $Version
    variant = $Variant
    architecture = 'x64'
    media_backend = 'Media Foundation'
    bundled_ffmpeg = $false
    torch = $TorchVersion
    torchaudio = $TorchVersion
    demucs = $DemucsVersion
    numpy = $NumpyVersion
    build_commit = $GitCommit
    build_tree_clean = $BuildTreeClean
    build_dirty = -not $BuildTreeClean
}
$Meta | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $AppDir 'BUILD-INFO.json') -Encoding utf8

$Archive = Join-Path $OutRoot "momo_uta-$Version-win-x64-$Variant.zip"
New-Item -ItemType Directory -Force $OutRoot | Out-Null
if (Test-Path -LiteralPath $Archive) { Remove-Item -LiteralPath $Archive -Force }
$Tar = Get-Command tar.exe -ErrorAction SilentlyContinue
if (-not $Tar) { throw 'tar.exe is required to create a Zip64 archive.' }
& $Tar.Source -a -c -f $Archive -C $VariantRoot $Name
if ($LASTEXITCODE -ne 0) { throw 'Archive creation failed.' }
$ArchiveHash = (Get-FileHash -LiteralPath $Archive -Algorithm SHA256).Hash.ToLowerInvariant()
"$ArchiveHash  $(Split-Path $Archive -Leaf)" | Set-Content `
    -LiteralPath (Join-Path $OutRoot "momo_uta-$Version-checksums.txt") -Encoding ascii
$Versions = @(
    'Momo uta Windows x64 build'
    "version: $Version"
    "variant: $Variant"
    "commit: $GitCommit"
    "tree: $(if ($BuildTreeClean) { 'clean' } else { 'dirty' })"
    "date: $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss zzz')"
    "archive: $($ArchiveHash)  $(Split-Path $Archive -Leaf)"
) -join [Environment]::NewLine
$Versions | Set-Content -LiteralPath (Join-Path $OutRoot 'VERSIONS.txt') -Encoding utf8

# Clean previous package outputs so dist\win64 only holds this build. Keep the
# freshly written archive, checksum file, VERSIONS.txt and current variant tree.
$KeepFiles = @(
    [System.IO.Path]::GetFullPath($Archive),
    [System.IO.Path]::GetFullPath((Join-Path $OutRoot "momo_uta-$Version-checksums.txt")),
    [System.IO.Path]::GetFullPath((Join-Path $OutRoot 'VERSIONS.txt'))
)
$OutRootPrefix = [System.IO.Path]::GetFullPath($OutRoot).TrimEnd('\') + '\'
foreach ($Item in @(Get-ChildItem -LiteralPath $OutRoot -Force)) {
    $ItemPath = [System.IO.Path]::GetFullPath($Item.FullName)
    if (-not $ItemPath.StartsWith($OutRootPrefix, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "Refusing to clean path outside dist\win64: $ItemPath"
    }
    if ($Item.PSIsContainer) {
        if ($Item.Name -eq $Variant) { continue }
        Remove-Item -LiteralPath $ItemPath -Recurse -Force
        continue
    }
    if ($KeepFiles -contains $ItemPath) { continue }
    if ($Item.Name -like '*.zip' -or $Item.Name -like '*-checksums.txt' -or $Item.Name -eq 'SHA256SUMS.txt') {
        Remove-Item -LiteralPath $ItemPath -Force
    }
}
Write-Host "Built $AppDir"
Write-Host "Built $Archive ($ArchiveHash)"
