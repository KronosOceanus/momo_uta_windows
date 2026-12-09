[CmdletBinding()]
param(
    [ValidateSet('thin','full')]
    [string] $Variant = 'thin',
    [switch] $Clean
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$Root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
Set-Location $Root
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
$FfmpegVersionPin = '9.1'
$FfmpegSourceUrl = 'https://ffmpeg.org/releases/ffmpeg-9.1.tar.xz'
$FfmpegSourceSha256 = '1a4d394ae63d190a526cd052eb4415c156b5c5e2df37efab41a7de0b8fde2433'
$FfmpegLocal = if ($env:MOMO_FFMPEG) { $env:MOMO_FFMPEG } else { Join-Path $Root 'build\ffmpeg-minimal\ffmpeg.exe' }
$TorchVersion = '2.7.1+cpu'
$OpenUnmixVersion = '1.3.0'
$NumpyVersion = '1.26.4'
$ModelUrl = 'https://zenodo.org/records/3370489/files/vocals-b62c91ce.pth'
$ModelSha256 = 'b62c91cedbc7a066f1778ead5b5cecb377aa3a46a31af1cce7c5c8769339d083'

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

if (-not (Test-Path -LiteralPath $FfmpegLocal)) {
    throw "Missing minimal FFmpeg build: $FfmpegLocal. Run packaging/ffmpeg/build-minimal.sh in MSYS2, or set MOMO_FFMPEG."
}
$Ffmpeg = Get-Item -LiteralPath $FfmpegLocal
$FfmpegVersionLine = (& $Ffmpeg.FullName -hide_banner -version | Select-Object -First 1)
if ($FfmpegVersionLine -notmatch "ffmpeg version $([regex]::Escape($FfmpegVersionPin))(?:[-\s]|$)") {
    throw "Unexpected FFmpeg build: $FfmpegVersionLine"
}
# A build that links third-party libraries would extend the GPLv3 corresponding-source
# obligation to every one of them, so only the self-built minimal binary is accepted.
$FfmpegConfigureLine = (& $Ffmpeg.FullName -hide_banner -version |
    Where-Object { $_ -match '^\s*configuration:' } | Select-Object -First 1)
foreach ($ForbiddenFlag in @('--enable-libx264', '--enable-libx265', '--enable-libxvid',
                             '--enable-gnutls', '--enable-libzimg', '--enable-libass',
                             '--enable-libvpx', '--enable-libaom', '--enable-libopus')) {
    if ($FfmpegConfigureLine -like "*$ForbiddenFlag*") {
        throw "Bundled FFmpeg links $ForbiddenFlag; rebuild it with packaging/ffmpeg/build-minimal.sh."
    }
}

if ($Variant -eq 'full') {
    $FullDependencyCheck = @'
from importlib.metadata import version
import numpy, openunmix, torch, torchaudio
assert numpy.__version__ == '1.26.4', numpy.__version__
assert torch.__version__ == '2.7.1+cpu', torch.__version__
assert torchaudio.__version__ == '2.7.1+cpu', torchaudio.__version__
assert version('openunmix') == '1.3.0', version('openunmix')
assert not torch.cuda.is_available()
print(f'numpy={numpy.__version__} torch={torch.__version__} torchaudio={torchaudio.__version__} openunmix={version("openunmix")}')
'@
    $FullDependencyCheck | & $Python -
    if ($LASTEXITCODE -ne 0) { throw 'Full build requires torch/torchaudio 2.7.1+cpu, openunmix 1.3.0, and numpy 1.26.4.' }
    $ModelArchive = Join-Path $Root 'build\vocals-b62c91ce.pth'
    if (-not (Test-Path -LiteralPath $ModelArchive)) {
        Invoke-WebRequest -Uri $ModelUrl -OutFile $ModelArchive
    }
    $ActualModelHash = (Get-FileHash -LiteralPath $ModelArchive -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($ActualModelHash -ne $ModelSha256) {
        throw "UMX-HQ checkpoint SHA-256 mismatch: expected $ModelSha256, got $ActualModelHash"
    }
    $ModelDir = Join-Path $Root 'build\models\umxhq'
    New-Item -ItemType Directory -Force $ModelDir | Out-Null
    Copy-Item -LiteralPath $ModelArchive -Destination (Join-Path $ModelDir 'vocals-b62c91ce.pth') -Force
}

$CMakeBuild = Join-Path $Root 'build\momo-audio-win-release'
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
        # CMake 4 removed compatibility with dependencies declaring cmake_minimum_required < 3.5.
        $CMakeConfigArgs += '-DCMAKE_POLICY_VERSION_MINIMUM=3.5'
    }
    cmake -S native/momo-audio-win -B $CMakeBuild -A x64 @CMakeConfigArgs
    if ($LASTEXITCODE -ne 0) { throw 'CMake configure failed.' }
}
cmake --build $CMakeBuild --config Release --parallel
if ($LASTEXITCODE -ne 0) { throw 'Native audio helper build failed.' }
$NativeHelper = Join-Path $Root 'dist\native\momo-audio.exe'
if (-not (Test-Path -LiteralPath $NativeHelper)) { throw "Missing native helper: $NativeHelper" }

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

New-Item -ItemType Directory -Force (Join-Path $AppDir 'native'),
    (Join-Path $AppDir 'bin'), (Join-Path $AppDir 'licenses') | Out-Null
Copy-Item -LiteralPath $NativeHelper -Destination (Join-Path $AppDir 'native\momo-audio.exe') -Force
Copy-Item -LiteralPath $Ffmpeg.FullName -Destination (Join-Path $AppDir 'bin\ffmpeg.exe') -Force
Copy-Item -LiteralPath (Join-Path $Root 'packaging\licenses\ffmpeg-GPLv3.txt') `
    -Destination (Join-Path $AppDir 'licenses\ffmpeg-GPLv3.txt') -Force
$OldErrorActionPreference = $ErrorActionPreference
try {
    $ErrorActionPreference = 'Continue'
    $BuildConfOutput = & $Ffmpeg.FullName -buildconf 2>&1
    $BuildConfExitCode = $LASTEXITCODE
} finally {
    $ErrorActionPreference = $OldErrorActionPreference
}
if ($BuildConfExitCode -ne 0) { throw 'Unable to read FFmpeg build configuration.' }
$FfmpegBuildConfig = (@($BuildConfOutput | ForEach-Object {
    if ($_ -is [System.Management.Automation.ErrorRecord]) { $_.Exception.Message }
    else { $_.ToString() }
}) -join [Environment]::NewLine)
@(
    "momo uta minimal FFmpeg build (FFmpeg $FfmpegVersionPin)"
    "Source tarball: $FfmpegSourceUrl"
    "Source SHA-256: $FfmpegSourceSha256"
    "Build script: packaging/ffmpeg/build-minimal.sh"
    "Corresponding source: the unmodified upstream tarball above plus that build script."
    ''
    $FfmpegBuildConfig
) | Set-Content -LiteralPath (Join-Path $AppDir 'licenses\ffmpeg-buildconf.txt') -Encoding utf8
Copy-Item -LiteralPath (Join-Path $Root 'packaging\README-Windows.txt') -Destination $AppDir -Force
Copy-Item -LiteralPath (Join-Path $Root 'LICENSE') -Destination $AppDir -Force
Copy-Item -LiteralPath (Join-Path $Root 'THIRD_PARTY_NOTICES.md') -Destination $AppDir -Force
$Meta = [ordered]@{
    app = 'momo uta'
    version = $Version
    variant = $Variant
    architecture = 'x64'
    ffmpeg = $FfmpegVersionLine
    ffmpeg_source_url = $FfmpegSourceUrl
    ffmpeg_source_sha256 = $FfmpegSourceSha256
    ffmpeg_binary_sha256 = (Get-FileHash -LiteralPath $Ffmpeg.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
    torch = if ($Variant -eq 'full') { $TorchVersion } else { $null }
    torchaudio = if ($Variant -eq 'full') { $TorchVersion } else { $null }
    openunmix = if ($Variant -eq 'full') { $OpenUnmixVersion } else { $null }
    numpy = if ($Variant -eq 'full') { $NumpyVersion } else { $null }
    umxhq_sha256 = if ($Variant -eq 'full') { $ModelSha256 } else { $null }
    build_commit = (git rev-parse --short HEAD)
}
$Meta | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $AppDir 'BUILD-INFO.json') -Encoding utf8

$Archive = Join-Path $OutRoot "Taoge-$Version-win-x64-$Variant.zip"
New-Item -ItemType Directory -Force $OutRoot | Out-Null
if (Test-Path -LiteralPath $Archive) { Remove-Item -LiteralPath $Archive -Force }
$Tar = Get-Command tar.exe -ErrorAction SilentlyContinue
if (-not $Tar) { throw 'tar.exe is required to create a Zip64 archive.' }
& $Tar.Source -a -c -f $Archive -C $VariantRoot $Name
if ($LASTEXITCODE -ne 0) { throw 'Archive creation failed.' }
$ArchiveHash = (Get-FileHash -LiteralPath $Archive -Algorithm SHA256).Hash.ToLowerInvariant()
"$ArchiveHash  $(Split-Path $Archive -Leaf)" | Set-Content `
    -LiteralPath (Join-Path $OutRoot 'SHA256SUMS.txt') -Encoding ascii
$Versions = @(
    'Momo uta Windows x64 build'
    "version: $Version"
    "variant: $Variant"
    "commit: $(git rev-parse --short HEAD)"
    "date: $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss zzz')"
    "archive: $($ArchiveHash)  $(Split-Path $Archive -Leaf)"
) -join [Environment]::NewLine
$Versions | Set-Content -LiteralPath (Join-Path $OutRoot 'VERSIONS.txt') -Encoding utf8
Write-Host "Built $AppDir"
Write-Host "Built $Archive ($ArchiveHash)"
