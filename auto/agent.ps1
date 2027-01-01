# Run this file in a local Codex tool call. No services, registry or scheduled tasks.
[CmdletBinding()]
param([ValidateSet("Install","Check","Preview","Weekly")][string]$Mode="Install")
$ErrorActionPreference = 'Stop'
if (!$env:CODEX_THREAD_ID -or !$env:CODEX_TOOL_CALL_ID) { throw 'Start this tool from the local Codex Agent.' }
if (![Environment]::Is64BitOperatingSystem) { throw 'Windows x64 is required.' }
$root = Split-Path -Parent $PSScriptRoot
$runtime = Join-Path $root 'portable-python'
$entry = Join-Path $runtime 'python.exe'
$native = Join-Path $env:USERPROFILE '.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe'
$system = (Get-Command python.exe -CommandType Application -ErrorAction SilentlyContinue |
    Where-Object Source -NotMatch '\\WindowsApps\\' | Select-Object -First 1).Source

function Find-TvboxPython {
    foreach ($candidate in @($native, $system, $entry)) {
        if ($candidate -and (Test-Path -LiteralPath $candidate -PathType Leaf)) {
            $result = & $candidate -B -I -c 'import sys,ssl,msvcrt; print(int(sys.version_info>=(3,11) and sys.maxsize>2**32))'
            if ($LASTEXITCODE -eq 0 -and $result -eq '1') { return $candidate }
        }
    }
}

$python = Find-TvboxPython
if (!$python -and $Mode -eq 'Install') {
    # This fallback lives in the deployment directory and never modifies system PATH.
    $package = Join-Path $root 'python-3.12.10-embed-amd64.zip'
    $digest = '4acbed6dd1c744b0376e3b1cf57ce906f9dc9e95e68824584c8099a63025a3c3'
    if (!(Test-Path -LiteralPath $package -PathType Leaf) -or (Get-FileHash -LiteralPath $package).Hash -ne $digest) {
        Invoke-WebRequest -UseBasicParsing -Uri 'https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip' -OutFile $package -TimeoutSec 180
    }
    if ((Get-FileHash -LiteralPath $package).Hash -ne $digest) {throw 'Python integrity check failed.'}
    if (Test-Path -LiteralPath $runtime) {throw 'Existing portable-python is incomplete. Check the folder before reinstalling.'}
    $stage = Join-Path $root ('python-stage-' + [Guid]::NewGuid().ToString('N'))
    Expand-Archive -LiteralPath $package -DestinationPath $stage
    [IO.File]::WriteAllLines((Join-Path $stage 'python312._pth'), @('python312.zip', '.', '..\auto'), [Text.Encoding]::ASCII)
    Move-Item -LiteralPath $stage -Destination $runtime
    $python = Find-TvboxPython
}
if (!$python) {throw 'No supported Python. Run Install before checking or publishing.'}

if ($Mode -eq 'Install') {
    & $python -B -X utf8 (Join-Path $PSScriptRoot 'windows_setup.py')
} else {
    $actions = @{Check='--check';Preview='--preview';Weekly='--agent-run'}
    & $python -B -X utf8 (Join-Path $PSScriptRoot 'windows_weekly.py') $actions[$Mode]
}
if ($LASTEXITCODE) {throw "TVBox $Mode failed. Check the output and weekly.log."}
if (Test-Path -LiteralPath (Join-Path $root 'weekly.log')) {
    Get-Content -LiteralPath (Join-Path $root 'weekly.log') -Encoding UTF8 -Tail 4
}
