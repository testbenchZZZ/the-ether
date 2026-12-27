[CmdletBinding()]
param(
    [string]$Repository = (Split-Path -Parent $PSScriptRoot)
)

$ErrorActionPreference = "Stop"

function Invoke-Git {
    param([Parameter(Mandatory = $true)][string[]]$Arguments)

    & git @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "git $($Arguments -join ' ') failed with exit code $LASTEXITCODE."
    }
}

$Repository = (Resolve-Path -LiteralPath $Repository).Path

Push-Location $Repository
try {
    Invoke-Git -Arguments @("-C", $Repository, "rev-parse", "--is-inside-work-tree") | Out-Null

    $branch = (& git -C $Repository rev-parse --abbrev-ref HEAD).Trim()
    if ($LASTEXITCODE -ne 0 -or -not $branch -or $branch -eq "HEAD") {
        throw "Cannot auto-commit from a detached HEAD."
    }

    $changes = & git -C $Repository status --porcelain --untracked-files=all
    if ($LASTEXITCODE -ne 0) {
        throw "Could not inspect repository changes."
    }
    if (-not $changes) {
        Write-Host "No changes to commit."
        exit 0
    }

    Invoke-Git -Arguments @("-C", $Repository, "add", "--all")
    $stagedChanges = & git -C $Repository diff --cached --quiet --exit-code
    $diffExitCode = $LASTEXITCODE
    if ($diffExitCode -eq 0) {
        Write-Host "No staged changes to commit."
        exit 0
    }
    if ($diffExitCode -ne 1) {
        throw "Could not inspect staged changes."
    }

    $timestamp = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
    Invoke-Git -Arguments @("-C", $Repository, "commit", "-m", "Auto-commit: $timestamp")

    Invoke-Git -Arguments @("-C", $Repository, "push", "-u", "origin", $branch)
    Write-Host "Committed and pushed changes on $branch."
}
finally {
    Pop-Location
}
