param([Parameter(Mandatory)][ValidateSet('Installation','Startup')][string]$Stage)
$ErrorActionPreference = 'Stop'
trap {
    Write-Host "::error::Verification line $($_.InvocationInfo.ScriptLineNumber) - $($_.Exception.Message)"
    exit 1
}
if ($env:GITHUB_ACTIONS -ne 'true' -or $env:TEST_ROOT -notmatch '^[CD]:\\Verify\d+\\SING2MV$') {
    throw 'Run on a disposable GitHub Windows runner only'
}
$root = $env:TEST_ROOT
Set-Location $root
if ($Stage -eq 'Installation') {
    $report = Get-Content runtime/install_report.json -Raw | ConvertFrom-Json
    if ($report.completed -ne $true) { throw 'Incomplete installation' }
    $checks = @($report.checks.PSObject.Properties)
    $failed = @($checks | Where-Object { $_.Value -ne $true })
    $required = 'torch','demucs','audio_separator','faster_whisper','soundfile','librosa','yt_dlp','PIL','pretty_midi','tinysoundfont','whisper','basic_pitch','ffmpeg_rubberband','models','applio','no_links'
    $missing = @($required | Where-Object { $_ -notin $checks.Name })
    if ($missing.Count -or $failed.Count) { throw "Installation checks failed or missing - $($failed.Name) $missing" }
    if (!$report.mediapipe_ok) { throw 'MediaPipe import failed' }
    Write-Host "::notice::$($checks.Count) checks passed - $($report.device), torch $($report.torch), hardware GL=$($report.gpu_mv_render)"
    foreach ($name in 'server','engine','applio') {
        $python = Join-Path $root "runtime\envs\$name\Scripts\python.exe"
        & $python -I -B -c "import sys,pathlib; p=pathlib.Path; rt=p('runtime').resolve(); assert p(sys.base_prefix).resolve().is_relative_to(rt/'python'); assert p(sys.prefix).resolve()==rt/'envs'/'$name'; assert all(p(x).resolve().is_relative_to(rt) for x in sys.path),sys.path; print(sys.executable, sys.base_prefix)"
        if ($LASTEXITCODE) { throw "External interpreter or import path - $name" }
    }
    Write-Host '::notice::All three isolated interpreters and import paths are under runtime'
    & .\runtime\ffmpeg\bin\ffmpeg.exe -v error -f lavfi -i anullsrc=r=44100:cl=stereo -t 1 -af rubberband=pitch=1.05 -c:a pcm_s16le runtime/tmp/silent.wav
    if ($LASTEXITCODE -or (Get-Item runtime/tmp/silent.wav).Length -lt 10000) { throw 'FFmpeg audio failed' }
    return
}

$base = 'http://127.0.0.1:9701'
$headers = @{ 'X-SING2MV' = '1' }
function Read-SingApi([string]$Path) {
    Invoke-RestMethod -NoProxy -TimeoutSec 10 -Uri ($base + $Path)
}
function Get-SingBrowser {
    Get-CimInstance Win32_Process -Filter "Name='msedge.exe'" |
        Where-Object { $_.CommandLine -like "*--app=$base/*" -and $_.CommandLine -like "*$root\runtime\browser*" }
}
$songId = $null
foreach ($pass in 'first','second') {
    if (Get-NetTCPConnection -LocalPort 9701 -State Listen -ErrorAction SilentlyContinue) { throw 'Port in use' }
    $process = Start-Process $env:ComSpec -ArgumentList '/d /c "call start.bat <nul"' -WorkingDirectory $root -PassThru -WindowStyle Hidden -RedirectStandardOutput "$root\$pass.out" -RedirectStandardError "$root\$pass.err"
    $status = $null
    for ($i = 0; $i -lt 90 -and !$process.HasExited; $i++) {
        try { $status = Read-SingApi /api/system/status } catch { Start-Sleep 1; continue }
        if ($status) { break }
    }
    if ($status.app -ne 'SING2MV' -or $status.root -ne $root) { throw "$pass server failed or wrong root" }
    try {
        if ((Read-SingApi /api/settings).library_dir -ne "$root\library") { throw 'External library' }
        if (!(Read-SingApi /sr/session).token) { throw 'Recording session failed' }
        if ((Invoke-WebRequest -NoProxy -TimeoutSec 15 "$base/").Content -notmatch 'SING2MV') { throw 'Home page failed' }
        $songs = (Read-SingApi /api/songs).songs
        if ($pass -eq 'first') {
            if ($songs.Count -ne 0) { throw 'Library not empty' }
            $songId = (Invoke-RestMethod -Uri "$base/api/songs" -NoProxy -Headers $headers -Method Post -ContentType application/json -Body '{"title":"CI smoke test"}').song_id
            if (!$songId) { throw 'Could not create test record' }
        } else {
            if ($songs.Count -ne 1 -or $songs[0].song_id -ne $songId) { throw 'Persistence failed' }
            Invoke-RestMethod -NoProxy -Headers $headers -Method Delete -Uri "$base/api/songs/$songId" | Out-Null
            if ((Read-SingApi /api/songs).songs.Count -ne 0) { throw 'Test record removal failed' }
        }
        Write-Host "::notice::$pass launch - home, API, session and library OK"
        Start-Sleep 5
        $edge = @(Get-SingBrowser)
        Start-Sleep 20
        if (!$edge.Count -or !(Get-SingBrowser | Where-Object { $_.ProcessId -in $edge.ProcessId })) {
            throw 'Private Edge app did not stay running'
        }
        if ((Read-SingApi /api/system/status).root -ne $root) { throw 'Server disappeared' }
        $title = (Get-Process -Id $edge[0].ProcessId).MainWindowTitle
        Write-Host "::notice::$pass Edge window title - $title"
        if ($title -notlike '*SING2MV*') { throw 'Missing or unexpected app title' }
        $prefs = Get-Content runtime/browser/Default/Preferences -Raw | ConvertFrom-Json -AsHashtable
        $folder = & .\runtime\envs\server\Scripts\python.exe -B -c "from app.browser import _windows_downloads; print(_windows_downloads() or '')"
        if (!$folder -or $prefs.download.default_directory -ne $folder) { throw 'Edge download target differs from Windows Downloads' }
        Write-Host "::notice::$pass Edge download preference matches Windows Downloads"
        Write-Host "::notice::$pass launch - same private Edge process and server still up after 20 seconds"
    } finally {
        Invoke-RestMethod -NoProxy -TimeoutSec 10 -Headers $headers -Uri "$base/api/system/shutdown" -Method Post -ContentType application/json -Body '{}' | Out-Null
        if (!$process.WaitForExit(30000) -or $process.ExitCode -ne 0) { throw 'Shutdown failed' }
        Start-Sleep 2
        if (Get-SingBrowser) { throw 'Edge remained open after shutdown' }
        Write-Host "::notice::$pass shutdown completed"
    }
    if ($pass -eq 'first') {
        $record = "library/songs/$songId/song.json"
        $before = (Get-FileHash -LiteralPath $record).Hash
        $skipped = @()
        & $env:ComSpec /d /c "call install.bat <nul" 2>&1 | ForEach-Object {
            if ("$_" -match '\[skip\] (\w+) \(already done\)') { $skipped += $Matches[1] }
        }
        if ($LASTEXITCODE) { throw 'Repeat installation failed' }
        foreach ($step in 'ffmpeg','deno','engine_env','engine_models','applio','applio_embedders','bytecode') {
            if ($step -notin $skipped) { throw "Repeat install did not reuse $step" }
        }
        if ((Get-FileHash -LiteralPath $record).Hash -ne $before) { throw 'Repeat installation changed the song record' }
        $again = Get-Content runtime/install_report.json -Raw | ConvertFrom-Json
        if (!$again.completed -or @($again.checks.PSObject.Properties).Count -lt 16 -or ($again.checks.PSObject.Properties | Where-Object { $_.Value -ne $true })) {
            throw 'Repeat installation self-check failed'
        }
        Write-Host '::notice::Repeat installation reused seven stages and preserved the test record byte for byte'
    }
}
