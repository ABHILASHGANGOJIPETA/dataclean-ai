[CmdletBinding()]
param(
    [ValidateRange(1024,65535)][int]$ApiPort = 8000,
    [ValidateRange(1024,65535)][int]$FrontendPort = 8501,
    [string]$DataDirectory = 'data/application',
    [ValidatePattern('^[A-Za-z0-9_-]{1,64}$')][string]$Workspace = 'local',
    [switch]$EnableLivePlanning,
    [switch]$Streamlit,
    [switch]$NoBrowser,
    [switch]$Stop
)

$ErrorActionPreference = 'Stop'
$Project = [System.IO.Path]::GetFullPath($PSScriptRoot)
$Python = Join-Path $Project '.venv\Scripts\python.exe'
$DataRoot = [System.IO.Path]::GetFullPath((Join-Path $Project 'data'))
if ([System.IO.Path]::IsPathRooted($DataDirectory)) {
    $Data = [System.IO.Path]::GetFullPath($DataDirectory)
} else {
    $Data = [System.IO.Path]::GetFullPath((Join-Path $Project $DataDirectory))
}
if (-not $Data.StartsWith($DataRoot + '\', [System.StringComparison]::OrdinalIgnoreCase)) {
    throw 'Choose an application directory under this project''s data folder.'
}
if ($ApiPort -eq $FrontendPort) { throw 'Use different ports for the API and dashboard.' }
if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) { throw 'The project virtual environment is missing.' }

# Python validates the resolved path before any credential is written.
$env:PYTHONPATH = Join-Path $Project 'src'
$env:CLEANING_APP_DATA = $Data
$env:CLEANING_APP_LOCAL_SINGLE_USER = '1'
$env:CLEANING_API_URL = "http://127.0.0.1:$ApiPort"
$env:CLEANING_APP_ENABLE_LIVE = if ($EnableLivePlanning) { '1' } else { '0' }
$env:CLEANING_APP_ENABLE_CLOUD = '0'
$env:STREAMLIT_BROWSER_GATHER_USAGE_STATS = 'false'
Push-Location -LiteralPath $Project
try {
    if (-not $Stop) {
        & $Python -m data_cleaning_agent.application.local_access --workspace $Workspace --prepare-local
        if ($LASTEXITCODE -ne 0) { throw 'Cannot prepare the local workspace.' }
    }
    if (-not (Test-Path -LiteralPath $Data -PathType Container)) { return }
    # Do not follow junctions outside the intended workspace on the stop path.
    & $Python -c "from data_cleaning_agent.application.local_access import root_path; root_path()"
    if ($LASTEXITCODE -ne 0) { throw 'Cannot validate the application directory.' }
    $StatePath = Join-Path $Data 'local-services.json'
    $LockPath = Join-Path $Data 'local-services.lock'
    $Lock = [System.IO.File]::Open($LockPath, 'OpenOrCreate', 'ReadWrite', 'None')
    try {
        $State = if (Test-Path -LiteralPath $StatePath) { Get-Content -Raw -LiteralPath $StatePath | ConvertFrom-Json }

        function Get-ManagedProcess($Record) {
            if (-not $Record) { return }
            $proc = Get-Process -Id $Record.pid -ErrorAction SilentlyContinue
            if ($proc -and $proc.ProcessName -eq $Record.name -and $proc.StartTime.ToUniversalTime().Ticks -eq $Record.started) {
                return $proc
            }
        }

        function Stop-ManagedProcess($Record) {
            $proc = Get-ManagedProcess $Record
            if ($proc) {
                & taskkill.exe /PID $proc.Id /T /F | Out-Null
                if ($LASTEXITCODE -ne 0 -and (Get-ManagedProcess $Record)) {
                    throw 'Could not stop a managed local service.'
                }
            }
        }

        function Test-LocalHealth([string]$Url) {
            & curl.exe --noproxy '*' --silent --fail --output NUL --max-time 2 $Url
            return $LASTEXITCODE -eq 0
        }

        function Wait-LocalHealth([string]$Url, [string]$Name, $Record) {
            $until = [DateTime]::UtcNow.AddSeconds(45)
            while ([DateTime]::UtcNow -lt $until) {
                if (-not (Get-ManagedProcess $Record)) { throw "$Name exited. See its local log in $Data." }
                if (Test-LocalHealth $Url) { return }
                Start-Sleep -Milliseconds 350
            }
            throw "$Name did not become healthy. See its local log in $Data."
        }

        function Start-ManagedProcess([string]$Name, [string[]]$Command) {
            $proc = Start-Process -FilePath $Python -ArgumentList $Command -WorkingDirectory $Project -WindowStyle Hidden -PassThru `
                -RedirectStandardOutput (Join-Path $Data "$Name.stdout.log") -RedirectStandardError (Join-Path $Data "$Name.stderr.log")
            return @{ pid = $proc.Id; name = $proc.ProcessName; started = $proc.StartTime.ToUniversalTime().Ticks }
        }

        if ($Stop) {
            Stop-ManagedProcess $State.frontend
            Stop-ManagedProcess $State.api
            if (Test-Path -LiteralPath $StatePath) { Remove-Item -LiteralPath $StatePath }
            Write-Host 'Managed DataClean AI services stopped.'
            return
        }

        $UiKind = if ($Streamlit) { 'streamlit' } else { 'react' }
        $AppUrl = "http://127.0.0.1:$FrontendPort"
        $ApiHealth = "$env:CLEANING_API_URL/health"
        $UiHealth = if ($Streamlit) { "$AppUrl/_stcore/health" } else { "$AppUrl/ui-health" }
        $ApiRunning = Get-ManagedProcess $State.api
        $FrontRunning = Get-ManagedProcess $State.frontend
        $PreviousUi = if ($State.ui) { $State.ui } else { 'streamlit' }
        if (($ApiRunning -or $FrontRunning) -and (
            $State.apiPort -ne $ApiPort -or $State.frontendPort -ne $FrontendPort -or
            $State.workspace -ne $Workspace -or $State.live -ne [bool]$EnableLivePlanning -or
            ($FrontRunning -and $PreviousUi -ne $UiKind)
        )) {
            throw 'Managed services are using a different configuration. Stop them with Start-DataClean.ps1 -Stop first.'
        }

        if ($ApiRunning -and $FrontRunning) {
            Wait-LocalHealth $ApiHealth 'FastAPI' $State.api
            Wait-LocalHealth $UiHealth $UiKind $State.frontend
        } else {
            $listeners = [System.Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners()
            if ((-not $ApiRunning -and $listeners.Port -contains $ApiPort) -or
                (-not $FrontRunning -and $listeners.Port -contains $FrontendPort)) {
                throw 'A requested port is already in use by an unmanaged service. Stop that service or choose different ports.'
            }
            $FreshApi = $null
            $FreshUi = $null
            try {
                if (-not $Streamlit -and -not (Test-Path -LiteralPath (Join-Path $Project 'frontend/dist/index.html'))) {
                    $Npm = Get-Command npm.cmd -ErrorAction SilentlyContinue
                    if (-not $Npm) { throw 'Install Node.js LTS to build React, or launch with -Streamlit.' }
                    Push-Location -LiteralPath (Join-Path $Project 'frontend')
                    try {
                        & $Npm.Source ci --no-audit --no-fund
                        if ($LASTEXITCODE -ne 0) { throw 'Installing React dependencies failed.' }
                        & $Npm.Source run build
                        if ($LASTEXITCODE -ne 0) { throw 'Building React failed.' }
                    } finally { Pop-Location }
                }
                if (-not $ApiRunning) {
                    $FreshApi = Start-ManagedProcess 'fastapi' @('-m','uvicorn','apps.api:app','--host','127.0.0.1','--port',"$ApiPort",'--no-access-log')
                }
                $apiRecord = if ($FreshApi) { $FreshApi } else { $State.api }
                Wait-LocalHealth $ApiHealth 'FastAPI' $apiRecord
                & $Python -m data_cleaning_agent.application.local_access --workspace $Workspace --check-local-api
                if ($LASTEXITCODE -ne 0) { throw 'Backend and dashboard configuration do not match.' }
                if (-not $FrontRunning) {
                    if ($Streamlit) {
                        $FreshUi = Start-ManagedProcess 'streamlit' @('-m','streamlit','run','apps/dashboard.py',
                            '--server.address','127.0.0.1','--server.port',"$FrontendPort",'--server.headless','true','--browser.gatherUsageStats','false')
                    } else {
                        $FreshUi = Start-ManagedProcess 'react-gateway' @('-m','uvicorn','apps.frontend:app',
                            '--host','127.0.0.1','--port',"$FrontendPort",'--no-access-log','--no-proxy-headers')
                    }
                }
                $uiRecord = if ($FreshUi) { $FreshUi } else { $State.frontend }
                Wait-LocalHealth $UiHealth $UiKind $uiRecord
                @{ api = $apiRecord; frontend = $uiRecord; apiPort = $ApiPort; frontendPort = $FrontendPort;
                   workspace = $Workspace; live = [bool]$EnableLivePlanning; ui = $UiKind } |
                    ConvertTo-Json | Set-Content -LiteralPath $StatePath -Encoding UTF8
            } catch {
                Stop-ManagedProcess $FreshUi
                Stop-ManagedProcess $FreshApi
                throw
            }
        }
        & $Python -m data_cleaning_agent.application.local_access --workspace $Workspace --check-local-api
        if ($LASTEXITCODE -ne 0) { throw 'Backend and dashboard configuration do not match.' }
        Write-Host "DataClean AI is ready at $AppUrl"
        if (-not $NoBrowser) { Start-Process $AppUrl }
    } finally {
        $Lock.Dispose()
    }
} finally {
    Pop-Location
}
