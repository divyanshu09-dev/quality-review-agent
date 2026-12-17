[CmdletBinding()]
param([switch]$CheckOnly)

$ErrorActionPreference = 'Stop'
$Project = $PSScriptRoot
$App = Join-Path $Project 'AutomationServices\QualityReviewAgent'
$Python = Join-Path $Project '.venv\Scripts\python.exe'
$Origin = 'https://localhost:3003'
$Address = "$Origin/quality_review_agent/"
$ExpectedBuild = '2026-12-15.6'

if (-not (Test-Path $Python -PathType Leaf)) {
    throw 'The local Python environment is missing. Dependencies were not installed or changed.'
}

$Response = $null
try {
    $Response = Invoke-WebRequest -Uri "${Address}api/review-status" -UseBasicParsing -TimeoutSec 10
} catch {
    $Connection = New-Object System.Net.Sockets.TcpClient
    try {
        $Connection.Connect('127.0.0.1', 3003)
        $Occupied = $true
    } catch { $Occupied = $false }
    finally { $Connection.Dispose() }
    if ($Occupied) {
        throw "Port 3003 is occupied, but the review API could not be verified over trusted HTTPS. No process was stopped. Check $Address and its certificate."
    }
}

if ($Response) {
    $Ready = $Response.Content | ConvertFrom-Json
    if ($Response.Headers['X-QualityReview-Mode'] -ne 'local-development' -or
        $Ready.api_version -ne 2 -or $Ready.build -ne $ExpectedBuild -or
        $Ready.model -ne 'gpt-6-luna' -or $Ready.origin -ne $Origin) {
        throw "An older or different service owns port 3003. Stop only that known review server in its terminal, then run this launcher again. No additional worker was started."
    }
    if (-not $Ready.worker_available) {
        throw 'The review server is running but its worker is unavailable. Reopen its terminal to inspect the worker error; no duplicate worker was started.'
    }
    Write-Output "The matching review service is already running: $Address"
    Write-Output "LOCAL manifest: ${Address}manifest.xml"
    Write-Output "AI readiness: $($Ready.reason). Remaining reserved allowance: $($Ready.budget.remaining_credits) credits."
    return
}

$Bundle = Join-Path $App 'frontend\QR_form.js'
if (-not (Test-Path $Bundle -PathType Leaf) -or
    -not (Select-String -Path $Bundle -SimpleMatch $ExpectedBuild -Quiet)) {
    throw 'The task-pane build is missing or outdated. Build the active application with npm run build before starting it.'
}
$CertificatePath = Join-Path $App '.local\certs\localhost-cert.pem'
if (-not (Test-Path $CertificatePath -PathType Leaf)) {
    throw 'The approved localhost certificate is missing. No certificate or trust setting was changed.'
}
$Certificate = New-Object System.Security.Cryptography.X509Certificates.X509Certificate2($CertificatePath)
try {
    if ($Certificate.NotAfter -le (Get-Date)) {
        throw 'The localhost certificate has expired. Arrange approved renewal before starting the add-in.'
    }
    if ($Certificate.NotAfter -lt (Get-Date).AddDays(14)) {
        Write-Warning "The localhost certificate expires $($Certificate.NotAfter). Renewal requires the approved trust procedure."
    }
} finally { $Certificate.Dispose() }

& $Python "$App\local_dev.py" --check
if ($LASTEXITCODE -ne 0) { throw 'The local Django configuration check failed.' }
if (-not (Test-Path (Join-Path $App '.local\reviews\reviews.sqlite3') -PathType Leaf)) {
    throw 'The review database is missing. Initialize its migrations explicitly; this launcher never initializes or resets an allowance.'
}
& $Python -c "import sys; sys.path.insert(0, sys.argv[1]); from QualityReviewAgent import local_dev; local_dev.create_application(); from django.core.management import call_command; call_command('migrate', check_unapplied=True)" (Split-Path $App -Parent)
if ($LASTEXITCODE -ne 0) {
    throw 'The local review database has unapplied migrations. Apply them explicitly with local_dev.py --review-migrate; no allowance was changed.'
}
if ($CheckOnly) {
    Write-Output 'Startup files and configuration passed. No server, worker, or AI request was started.'
    return
}

Write-Output "Starting the review service: $Address"
Write-Output "LOCAL manifest: ${Address}manifest.xml"
Write-Output 'Keep this terminal open. AI requires authorization in Word; startup does not reset the allowance.'
& $Python "$App\local_dev.py" --port 3003 --enable-ai-review `
    --copilot-model gpt-6-luna --copilot-max-ai-credits 30 `
    --confirm-copilot-policy --confirm-token-rotated
if ($LASTEXITCODE -ne 0) { throw "The review server exited with code $LASTEXITCODE." }