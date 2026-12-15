[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
$Root = (Resolve-Path $PSScriptRoot).Path
Set-Location -LiteralPath $Root

try {
    $Python = Join-Path $Root '.venv\Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) {
        throw "找不到项目虚拟环境：$Python"
    }

    # Always import the checkout source, not a stale installed package.
    $env:PYTHONPATH = Join-Path $Root 'src'
    $env:PYTHONDONTWRITEBYTECODE = '1'
    if (-not $env:MOMO_MEDIA_BACKEND) {
        $env:MOMO_MEDIA_BACKEND = 'native'
    }

    Write-Host "启动源码版 momo uta"
    Write-Host "项目：$Root"
    Write-Host "Python：$Python"
    Write-Host "状态目录：开发模式默认使用 %LOCALAPPDATA%\momo uta dev"
    Write-Host ""

    & $Python -m momo_uta_app
    if ($LASTEXITCODE -ne 0) {
        throw "源码版退出，代码：$LASTEXITCODE"
    }
}
catch {
    Write-Host ""
    Write-Host "启动失败：$($_.Exception.Message)" -ForegroundColor Red
    Write-Host ""
    Read-Host '按 Enter 关闭窗口'
    exit 1
}
