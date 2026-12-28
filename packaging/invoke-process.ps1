[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string] $FilePath,
    [Parameter(Mandatory = $false, ValueFromRemainingArguments = $true)]
    [string[]] $ArgumentList = @()
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$Process = Start-Process -FilePath $FilePath -ArgumentList $ArgumentList -Wait -PassThru -ErrorAction Stop
if ($Process.ExitCode -ne 0) {
    exit $Process.ExitCode
}
