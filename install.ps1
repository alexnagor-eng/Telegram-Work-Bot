# Local installation. For a public server, see docs/PRODUCTION_DEPLOYMENT.md.
param([ValidateSet('install','start','stop','status','admin')][string]$Mode = 'install')
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$Project = 'twb-public-local'
$ConfigDir = Join-Path ([Environment]::GetFolderPath('LocalApplicationData')) 'telegram-work-bot-public'
$ConfigFile = Join-Path $ConfigDir 'app.env'
function Invoke-Docker {
    & docker @args
    if ($LASTEXITCODE -ne 0) { throw "Docker command failed (exit $LASTEXITCODE)." }
}
Get-Command docker -ErrorAction Stop | Out-Null
Invoke-Docker compose version | Out-Null
Invoke-Docker info --format '{{.ServerVersion}}' | Out-Null
# Prevent ambient shell values from overriding the standalone configuration.
foreach ($key in @('POSTGRES_DB','POSTGRES_USER','POSTGRES_PASSWORD','BOT_ENABLED','BOT_TOKEN','ENVIRONMENT','SESSION_COOKIE_SECURE','BIND_HOST','API_PORT','WEB_PORT','BOT_HEALTH_PORT','COMPOSE_FILE','COMPOSE_PROJECT_NAME','COMPOSE_PROFILES')) {
    Remove-Item "Env:$key" -ErrorAction SilentlyContinue
}
if ($Mode -eq 'install' -and -not (Test-Path -LiteralPath $ConfigFile)) {
    [System.IO.Directory]::CreateDirectory($ConfigDir) | Out-Null
    $secure = Read-Host 'Telegram bot token (Enter to run without Telegram)' -AsSecureString
    $ptr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
    try { $token = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($ptr) }
    finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($ptr); $secure.Dispose() }
    if ($token -and $token -notmatch '^[0-9]+:[A-Za-z0-9_-]+$') { throw 'Invalid token format.' }
    $enabled = if ($token) { 'true' } else { 'false' }
    $random = New-Object byte[] 32
    $rng = [Security.Cryptography.RandomNumberGenerator]::Create()
    try { $rng.GetBytes($random) } finally { $rng.Dispose() }
    $password = -join ($random | ForEach-Object { $_.ToString('x2') })
    $lines = @('ENVIRONMENT=development','BIND_HOST=127.0.0.1','SESSION_COOKIE_SECURE=false','POSTGRES_DB=telegram_work_bot','POSTGRES_USER=telegram_work_bot',"POSTGRES_PASSWORD=$password","BOT_ENABLED=$enabled","BOT_TOKEN=$token",'API_PORT=18000','WEB_PORT=18001','BOT_HEALTH_PORT=18081')
    # CreateNew refuses to overwrite an existing configuration, even on concurrent starts.
    $file = [System.IO.File]::Open($ConfigFile, [System.IO.FileMode]::CreateNew)
    try {
        $writer = New-Object System.IO.StreamWriter($file, (New-Object System.Text.UTF8Encoding($false)))
        try { foreach ($line in $lines) { $writer.WriteLine($line) } } finally { $writer.Dispose() }
    } finally { $file.Dispose() }
    Remove-Variable token,password,lines,line -ErrorAction SilentlyContinue
}
if (-not (Test-Path -LiteralPath $ConfigFile -PathType Leaf)) { throw 'Run install.ps1 first.' }
function Invoke-Compose {
    Invoke-Docker compose --project-name $Project --env-file $ConfigFile -f docker-compose.yml @args
}
switch ($Mode) {
    { $_ -in 'install','start' } {
        Invoke-Compose config --quiet
        if ((Get-Content -LiteralPath $ConfigFile) -contains 'BOT_ENABLED=true') {
            Invoke-Compose --profile notifications up -d --build --wait --wait-timeout 180
        } else { Invoke-Compose up -d --build --wait --wait-timeout 180 }
        Invoke-Compose ps
        Write-Host 'Web Admin: http://127.0.0.1:18001/login'
        Write-Host 'For a new installation, run: .\install.ps1 admin'
    }
    'stop' { Invoke-Compose --profile notifications stop }
    'status' { Invoke-Compose --profile notifications ps --all }
    'admin' {
        $email = Read-Host 'Administrator email'
        $name = Read-Host 'Administrator name'
        Invoke-Compose exec api python -m telegram_work_bot.security.bootstrap_admin --email $email --full-name $name
    }
}
