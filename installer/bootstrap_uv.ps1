# Bootstrap uv before Python is installed. Only the verified uv.exe enters runtime.
param([Parameter(Mandatory=$true)][string]$Runtime)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$manifest = Get-Content -Raw -Encoding UTF8 -LiteralPath (Join-Path $PSScriptRoot 'manifest.json') | ConvertFrom-Json
$id = [Guid]::NewGuid().ToString('N')
$zip = Join-Path $Runtime "tmp\uv-$id.zip"
$staged = Join-Path $Runtime "uv\uv-$id.new.exe"
$dest = Join-Path $Runtime 'uv\uv.exe'
[void][IO.Directory]::CreateDirectory((Split-Path -Parent $zip))
[void][IO.Directory]::CreateDirectory((Split-Path -Parent $dest))
try {
    Invoke-WebRequest -UseBasicParsing -Uri $manifest.uv.url -OutFile $zip
    $sha = [System.Security.Cryptography.SHA256]::Create()
    try {
        $stream = [IO.File]::OpenRead($zip)
        try { $actual = [BitConverter]::ToString($sha.ComputeHash($stream)).Replace('-', '') }
        finally { $stream.Dispose() }
    } finally { $sha.Dispose() }
    if ($actual -ne $manifest.uv.sha256) { throw 'uv download failed SHA-256 verification' }
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $archive = [IO.Compression.ZipFile]::OpenRead($zip)
    try {
        $entry = $archive.GetEntry('uv.exe')
        if ($null -eq $entry) { throw 'The verified uv archive does not contain uv.exe' }
        [IO.Compression.ZipFileExtensions]::ExtractToFile($entry, $staged, $true)
    } finally { $archive.Dispose() }
    if ([IO.File]::Exists($dest)) {
        # Keep the installed executable intact if validation or replacement fails.
        [IO.File]::Replace($staged, $dest, [System.Management.Automation.Language.NullString]::Value)
    } else {
        [IO.File]::Move($staged, $dest)
    }
} finally {
    [IO.File]::Delete($zip)
    [IO.File]::Delete($staged)
}
