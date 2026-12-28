param([Parameter(Mandatory = $true)][ValidateNotNullOrEmpty()][string]$BuildDir)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$framework = Join-Path $env:SystemRoot 'Microsoft.NET\Framework64\v4.0.30319'
$ide = 'C:\Program Files (x86)\Microsoft Visual Studio\2022\BuildTools\Common7\IDE'
$files = @(
    (Join-Path $ide 'PrivateAssemblies\Microsoft.Web.WebView2.Core.dll')
    (Join-Path $ide 'PrivateAssemblies\Microsoft.Web.WebView2.Wpf.dll')
    # The adjacent loader in PrivateAssemblies is x86 on this installation.
    (Join-Path $ide 'CommonExtensions\Microsoft\Markdown\runtimes\win-x64\native\WebView2Loader.dll')
)
$version = $null
foreach ($file in $files) {
    $signature = Get-AuthenticodeSignature -LiteralPath $file
    if ($signature.Status -ne 'Valid' -or $signature.SignerCertificate.Subject -notmatch '^CN=Microsoft Corporation,') {
        throw "Untrusted WebView2 SDK file: $file"
    }
    $actual = (Get-Item -LiteralPath $file).VersionInfo.FileVersion
    if (!$actual -or ($version -and $actual -ne $version)) { throw "WebView2 version mismatch: $file" }
    $version = $actual
}
$loader = [IO.File]::ReadAllBytes($files[2])
$pe = [BitConverter]::ToInt32($loader, 60)
if ([BitConverter]::ToUInt32($loader, $pe) -ne 0x4550 -or [BitConverter]::ToUInt16($loader, $pe + 4) -ne 0x8664) {
    throw 'An AMD64 WebView2Loader is required.'
}
$dest = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($BuildDir)
if ($dest.StartsWith('\\') -or [IO.DriveInfo]::new([IO.Path]::GetPathRoot($dest)).DriveType -ne 'Fixed') {
    throw 'Use a local build directory.'
}
[void][IO.Directory]::CreateDirectory($dest)
if ((Get-Item -LiteralPath $dest).Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Use a direct build directory.' }
foreach ($file in $files) {
    $copy = Join-Path $dest ([IO.Path]::GetFileName($file))
    Copy-Item -LiteralPath $file -Destination $copy -Force
    if ((Get-FileHash -LiteralPath $copy).Hash -ne (Get-FileHash -LiteralPath $file).Hash) {
        throw "WebView2 copy mismatch: $copy"
    }
}
$output = Join-Path $dest 'VisualBench.exe'
$refs = @('System.dll','System.Core.dll','System.Drawing.dll','System.Web.Extensions.dll','System.Xaml.dll',
          'WPF\WindowsBase.dll','WPF\PresentationCore.dll','WPF\PresentationFramework.dll') |
    ForEach-Object { '/reference:' + (Join-Path $framework $_) }
& (Join-Path $framework 'csc.exe') /nologo /target:winexe /platform:x64 /optimize+ /utf8output "/out:$output" @refs "/reference:$($files[0])" "/reference:$($files[1])" (Join-Path $PSScriptRoot 'VisualBench.cs')
if ($LASTEXITCODE -ne 0) { throw "VisualBench compilation failed ($LASTEXITCODE)." }
Write-Output $output
