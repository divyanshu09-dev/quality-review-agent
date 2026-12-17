# Lists Word developer add-in sideload entries and removes only the ones
# belonging to Quality Review (DEV) - the current test folder's own
# registrations plus the old Node.js/localhost manifest leftover - without
# touching any other add-in (FD Draft, Risk Score, eVault, etc).

$ErrorActionPreference = "Stop"
$regKey = "HKCU:\Software\Microsoft\Office\16.0\WEF\Developer"

Write-Host ""
Write-Host "Word developer add-in sideload entries under:" -ForegroundColor Cyan
Write-Host "  $regKey"
Write-Host "----------------------------------------------------------------"
Write-Host ""

if (-not (Test-Path $regKey)) {
    Write-Host "No entries exist under this key - nothing was ever sideloaded."
    Write-Host ""
    Read-Host "Press Enter to exit"
    exit 0
}

# Internal Office settings that live in the same key but are not add-in
# registrations - never touch these.
$ignoreNames = @("RefreshAddins", "OutlookSideloadManifestPath", "RuntimeLogging")

# Entries this project's own launcher/Word can create - safe to remove for a
# clean retest: the folder-based registration and this manifest's own <Id>.
$ourNames = @("QualityReviewAgentDev", "9b595cdf-89d7-483a-812a-229e875699f4")

# The <Id> from the original Node.js/localhost-era manifest
# (backend/word-addin/manifest.xml) - a known leftover, not a live add-in.
$legacyNodeId = "a1b2c3d4-e5f6-7890-abcd-ef1234567890"

$item = Get-Item $regKey
$toRemove = @()

foreach ($name in $item.Property) {
    if ($ignoreNames -contains $name) { continue }

    try {
        $data = (Get-ItemProperty -Path $regKey -Name $name -ErrorAction Stop).$name
    } catch {
        $data = "(could not read value)"
    }

    Write-Host "  Name: $name"
    Write-Host "  Path: $data"

    if ($ourNames -contains $name) {
        Write-Host "    -> current Quality Review (DEV) test entry, removing." -ForegroundColor Yellow
        $toRemove += $name
    } elseif ($name -eq $legacyNodeId) {
        Write-Host "    -> LEFTOVER from the old Node.js/localhost version, removing." -ForegroundColor Yellow
        $toRemove += $name
    } elseif ($data -match "QualityReview") {
        Write-Host "    -> Quality Review-related but not recognized, leaving untouched." -ForegroundColor DarkGray
    }
    Write-Host ""
}

Write-Host "----------------------------------------------------------------"

if ($toRemove.Count -eq 0) {
    Write-Host "Nothing to remove - no Quality Review (DEV) entries found."
} else {
    foreach ($name in $toRemove) {
        Remove-ItemProperty -Path $regKey -Name $name -ErrorAction SilentlyContinue
        Write-Host "Removed: $name"
    }
}

Write-Host ""
Write-Host "Restart Word for the change to take effect."
Write-Host ""
Read-Host "Press Enter to exit"
