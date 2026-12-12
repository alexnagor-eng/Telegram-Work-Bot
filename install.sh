#!/usr/bin/env bash
# Local, single-user installation. For a public server, see docs/PRODUCTION_DEPLOYMENT.md.
set -euo pipefail
cd -- "$(dirname -- "$0")"
project=twb-public-local
config_dir="${XDG_CONFIG_HOME:-$HOME/.config}/telegram-work-bot-public"
config_file="$config_dir/app.env"
mode=${1:-install}
case "$mode" in install|start|stop|status|admin) ;; *) echo 'Usage: bash install.sh [install|start|stop|status|admin]' >&2; exit 2;; esac
command -v docker >/dev/null || { echo 'Install Docker and Docker Compose first.' >&2; exit 1; }
docker compose version >/dev/null
docker info --format '{{.ServerVersion}}' >/dev/null
# Prevent ambient shell settings from silently changing the installation's credentials or scope.
unset POSTGRES_DB POSTGRES_USER POSTGRES_PASSWORD BOT_ENABLED BOT_TOKEN ENVIRONMENT SESSION_COOKIE_SECURE BIND_HOST API_PORT WEB_PORT BOT_HEALTH_PORT COMPOSE_FILE COMPOSE_PROJECT_NAME COMPOSE_PROFILES
if [[ "$mode" == install && ! -e "$config_file" ]]; then
  command -v openssl >/dev/null || { echo 'Install OpenSSL first.' >&2; exit 1; }
  umask 077
  mkdir -p -- "$config_dir"
  chmod 700 "$config_dir"
  printf 'Telegram bot token (Enter to run without Telegram): ' >&2
  IFS= read -r -s token
  printf '\n' >&2
  if [[ -n "$token" && ! "$token" =~ ^[0-9]+:[A-Za-z0-9_-]+$ ]]; then echo 'Invalid token format.' >&2; exit 1; fi
  enabled=false
  [[ -z "$token" ]] || enabled=true
  password=$(openssl rand -hex 32)
  # noclobber: never replace an existing configuration.
  (set -C; printf '%s\n' 'ENVIRONMENT=development' 'BIND_HOST=127.0.0.1' 'SESSION_COOKIE_SECURE=false' 'POSTGRES_DB=telegram_work_bot' 'POSTGRES_USER=telegram_work_bot' "POSTGRES_PASSWORD=$password" "BOT_ENABLED=$enabled" "BOT_TOKEN=$token" 'API_PORT=18000' 'WEB_PORT=18001' 'BOT_HEALTH_PORT=18081' > "$config_file")
  unset password token
fi
[[ -f "$config_file" ]] || { echo 'Run bash install.sh first.' >&2; exit 1; }
dc() { docker compose --project-name "$project" --env-file "$config_file" -f docker-compose.yml "$@"; }
case "$mode" in
  install|start)
    dc config --quiet
    if grep -qx 'BOT_ENABLED=true' "$config_file"; then
      dc --profile notifications up -d --build --wait --wait-timeout 180
    else
      dc up -d --build --wait --wait-timeout 180
    fi
    dc ps
    echo 'Web Admin: http://127.0.0.1:18001/login'
    echo 'For a new installation, run: bash install.sh admin'
    ;;
  stop) dc --profile notifications stop ;;
  status) dc --profile notifications ps --all ;;
  admin)
    printf 'Administrator email: '; IFS= read -r email
    printf 'Administrator name: '; IFS= read -r name
    dc exec api python -m telegram_work_bot.security.bootstrap_admin --email "$email" --full-name "$name"
    ;;
esac
