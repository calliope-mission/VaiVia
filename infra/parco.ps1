# Local Parco catalogue commands. No production compose file is used.
[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)]
    [ValidateSet('up','auth','fetch','network','resume-network','build','review','publish','check','serve-review','admin','feasibility','check-reviewed','eval','family-context','family-pilot')]
    [string]$Action,
    [string]$DecisionFile,
    [string]$CacheDir
)
$ErrorActionPreference = 'Stop'
$parcoRoot = Split-Path $PSScriptRoot -Parent
$parcoEnv = Join-Path $parcoRoot '.env.parco'
if (-not (Test-Path -LiteralPath $parcoEnv)) { throw 'Create .env.parco using infra/parco.env.example first.' }
foreach ($line in Get-Content -LiteralPath $parcoEnv -Encoding utf8) {
    if ($line -match '^([A-Z][A-Z0-9_]*)=(.*)$') {
        $key = $Matches[1]; $value = $Matches[2]
        if ($key.StartsWith('PARCO_')) { [Environment]::SetEnvironmentVariable($key,$value,'Process') }
    }
}
if ($Action -eq 'up') {
    & docker compose --env-file $parcoEnv -f (Join-Path $PSScriptRoot 'compose.parco.yml') up -d
 } elseif ($Action -eq 'auth') {
    $localApp = Join-Path $parcoRoot 'data/parco_dei_colli/generated/local-app'
    $localSupabase = Join-Path $localApp 'supabase'
    New-Item -ItemType Directory -Force -Path (Join-Path $localSupabase 'migrations') | Out-Null
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'parco-supabase.toml') -Destination (Join-Path $localSupabase 'config.toml')
    Get-ChildItem -LiteralPath (Join-Path $PSScriptRoot 'supabase/migrations') -Filter '*.sql' | Copy-Item -Destination (Join-Path $localSupabase 'migrations')
    & supabase start --workdir $localApp
} elseif ($Action -eq 'admin') {
    Push-Location (Join-Path $parcoRoot 'pipeline')
    try { & uv run --group integration python -m catalogue.admin --port 59336 } finally { Pop-Location }
} elseif ($Action -eq 'feasibility') {
    Push-Location (Join-Path $parcoRoot 'pipeline')
    try { & uv run --group integration python -m catalogue.build --territory parco_dei_colli --feasibility } finally { Pop-Location }
} elseif ($Action -eq 'check-reviewed') {
    Push-Location (Join-Path $parcoRoot 'pipeline')
    try {
        & uv run --group integration python (Join-Path $parcoRoot 'backend/scripts/check_catalogue_publication.py')
        if ($LASTEXITCODE -ne 0) { throw 'Publication integration check failed.' }
        & uv run --group integration python (Join-Path $parcoRoot 'backend/scripts/check_reviewed_catalogue.py')
    } finally { Pop-Location }
} elseif ($Action -eq 'serve-review') {
    Push-Location (Join-Path $parcoRoot 'pipeline')
    try { & uv run python -m catalogue.review } finally { Pop-Location }
} elseif ($Action -eq 'check') {
    & uv run --project (Join-Path $parcoRoot 'pipeline') --group integration python (Join-Path $parcoRoot 'backend/scripts/check_catalogue_local.py')
} elseif ($Action -eq 'eval') {
    Push-Location (Join-Path $parcoRoot 'backend')
    try { & uv run python -m scripts.eval_catalogue } finally { Pop-Location }
} else {
    if ($DecisionFile) { $DecisionFile = (Resolve-Path -LiteralPath $DecisionFile).Path }
    if ($CacheDir) { $CacheDir = (Resolve-Path -LiteralPath $CacheDir).Path }
    Push-Location (Join-Path $parcoRoot 'pipeline')
    try {
        if ($Action -eq 'fetch') {
            if (-not $CacheDir) { throw 'Pass -CacheDir with the pinned PBF/Trenord/GLO30 input cache. See the operating guide.' }
            & uv run python -m catalogue.fetch --cache-dir $CacheDir --regional-dtm
        } else {
            $argsList = @('-m','catalogue.build','--territory','parco_dei_colli')
            switch ($Action) {
                'family-context' { $argsList += '--prepare-family-context' }
                'family-pilot' { $argsList += '--family-pilot' }
                'network' { $argsList += '--prepare-network' }
                'resume-network' { $argsList += '--resume-network' }
                'review' { if (-not $DecisionFile) { throw '-DecisionFile is required.' }; $argsList += @('--review-network',$DecisionFile,'--review-only') }
                'publish' { if (-not $DecisionFile) { throw '-DecisionFile is required.' }; $argsList += @('--decisions',$DecisionFile,'--publish') }
            }
            if ($Action -in @('family-context','family-pilot')) { & uv run --group integration python @argsList }
            else { & uv run python @argsList }
        }
    } finally { Pop-Location }
}
if ($LASTEXITCODE -ne 0) { throw "Parco command failed (exit $LASTEXITCODE)." }
