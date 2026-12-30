# Telegram Work Bot · v0.1.2

## Инструкции на русском языке

| Руководство | Читать на GitHub | Сохранить со всеми иллюстрациями |
| --- | --- | --- |
| Установка и администрирование · Windows, macOS и Linux | [Открыть](docs/guides/Telegram_Work_Bot_Start.md) | [Скачать HTML](https://github.com/alexnagor-eng/Telegram-Work-Bot/raw/refs/heads/main/docs/guides/Telegram_Work_Bot_Start.html) |
| Работа в Telegram · исполнитель и согласующий | [Открыть](docs/guides/Telegram_Work_Bot_User.md) | [Скачать HTML](https://github.com/alexnagor-eng/Telegram-Work-Bot/raw/refs/heads/main/docs/guides/Telegram_Work_Bot_User.html) |

[Скачать только обе инструкции в ZIP](https://github.com/alexnagor-eng/Telegram-Work-Bot/raw/refs/heads/main/docs/guides/Telegram_Work_Bot_Guides.zip) · [Скачать программу и обе инструкции в ZIP](https://github.com/alexnagor-eng/Telegram-Work-Bot/archive/refs/heads/main.zip). Для чтения без интернета откройте скачанный HTML в браузере. В архиве обе инструкции находятся в папке `docs/guides`.

Integrated construction work tracking product: FastAPI, aiogram Telegram Bot, Web Admin,
PostgreSQL and shared services for scoped catalogs, VOR/estimate XLSX source imports,
production planning, manual and Excel facts, approvals/corrections, notifications,
reporting and XLSX exports. Materials planning, logistics, physical receipt, inspection, warehouse, custody and optional local OCR are included.

Self-hosted distribution for independent installations. Each installation uses its own Telegram bot token, database, and administrator. Live Telegram delivery and production commissioning must be verified on the target environment.

## Что нового в v0.1.2

- Подача заявок через веб-форму и подтверждение личности через Telegram; согласование администратором с назначением роли и проекта. Установка пароля по одноразовой ссылке, без SMTP.
- Адаптивная веб-панель: меню на телефоне скрыто и выдвигается по кнопке ☰; на ПК его можно свернуть, состояние запоминается.
- Публичное развёртывание по HTTPS на собственном сервере: Caddy, защищённые сессии, закрытые внутренние порты. Это существующая схема с новым сценарием подключения.
- Миграция `0026_access_requests` сохраняет ранее созданные учётные записи и данные.

[Руководство v0.1.2: обновление, настройка заявок и мобильный интерфейс](docs/RELEASE_V0.1.2.md) · [Сценарий заявок и испытания](docs/ACCESS_REQUESTS_PILOT.md).

Предыдущие иллюстрированные руководства описывают материалы и развёртывание v0.1.1. При установке v0.1.2 используйте актуальные команды и head в новом руководстве.

## Обновление и материалы

Руководства выше описывают обновление с 0015 до 0025 с сохранением внешней конфигурации и именованных томов, резервное копирование, работу с материалами и подключение необязательного OCR. Перед обновлением сделайте согласованную резервную копию БД и файлов. Результат OCR требует ручной проверки и отдельной физической приёмки. Для выгрузки материалов требуется одновременно materials.view и materials.export, а также применимые специальные права. Точность OCR на реальных документах и ввод в эксплуатацию на Ryzen остаются отдельными этапами.

## Documentation

- [Production deployment and recovery](docs/PRODUCTION_DEPLOYMENT.md)
- [User guide (Russian)](docs/manual/user_guide/TELEGRAM_WORK_BOT_Краткое_руководство_пользователя.md)
- [Excel fact import](docs/EXCEL_FACT_IMPORT.md)
- [Data model](docs/DATA_MODEL.md), [RBAC](docs/RBAC.md), [catalog API](docs/CATALOG_API.md), [import API](docs/IMPORT_API.md)

Web role/scope administration and audit pages are placeholders; role/scope operations use the Admin API. Excel fact upload is Telegram-only; Web «ВОР-сметы» imports planning sources.

This distribution contains the application, operational tools and focused access-request regression tests. The internal development tools and full historical QA suite are not included; the development-only Compose `test` profile is not supported here. The software is distributed under the [MIT License](LICENSE). Third-party dependencies retain their own licenses.

## Quick install — Windows, Linux and macOS

1. Install and start Docker Desktop (Windows/macOS) or Docker Engine with the Compose plugin (Linux).
2. Extract the distribution to a local folder. Open a terminal in that folder.
3. Windows PowerShell: `powershell -NoProfile -ExecutionPolicy RemoteSigned -File .\install.ps1` (if Windows marks the downloaded script as blocked, inspect it and use `Unblock-File -LiteralPath .\install.ps1` first). Linux/macOS: `bash install.sh`.
4. Enter your own Telegram token privately when prompted, or press Enter for local Web-only operation. A random database password is generated on first setup. The configuration remains outside the repository and is not overwritten on subsequent starts.
5. Create the first administrator: `powershell -NoProfile -ExecutionPolicy RemoteSigned -File .\install.ps1 admin` (Windows) or `bash install.sh admin` (Linux/macOS). Enter a password of at least 12 characters when prompted.
6. Open <http://127.0.0.1:18001/login> and sign in. Configure Telegram user IDs, roles, catalogs and approval policies before using `/fact` and `/review`.

The scripts also accept `start`, `stop`, `status` and `admin`. They use the separate Compose project `twb-public-local`, ports 18000/18001/18081, and local named volumes. They never delete those volumes. Store the generated configuration safely; it includes secrets. Do not run two copies of the quick installer on the same host expecting separate databases. For an Internet-facing server or stable production deployment, follow [the production deployment guide](docs/PRODUCTION_DEPLOYMENT.md) instead.

## Prerequisites

- Docker Desktop or another Docker Engine with Docker Compose v2.
- Optional local tooling: Python 3.12 or newer.
- Free ports `8000` (API), `8001` (Web), and `8081` (bot health).

The source tree may be synchronized through OneDrive. PostgreSQL data, application logs,
runtime storage, secrets, virtual environments, caches, and temporary files must not be
created in this directory. Docker Compose uses local named volumes for PostgreSQL and
runtime logs on each computer.

## Manual installation — environment configuration

Development defaults allow a local stack to start with a development database password
and Telegram polling disabled.
For custom settings, copy `.env.example` to a location outside the OneDrive project tree
and keep its path in `TWB_ENV_FILE` (or any shell variable of your choice).

macOS/Linux:

```bash
mkdir -p "${XDG_CONFIG_HOME:-$HOME/.config}/telegram-work-bot"
cp .env.example "${XDG_CONFIG_HOME:-$HOME/.config}/telegram-work-bot/app.env"
export TWB_ENV_FILE="${XDG_CONFIG_HOME:-$HOME/.config}/telegram-work-bot/app.env"
docker compose --env-file "$TWB_ENV_FILE" up -d --build
```

Windows PowerShell:

```powershell
$configDir = Join-Path $env:LOCALAPPDATA "telegram-work-bot"
New-Item -ItemType Directory -Force $configDir | Out-Null
$env:TWB_ENV_FILE = Join-Path $configDir "app.env"
Copy-Item .env.example $env:TWB_ENV_FILE
docker compose --env-file $env:TWB_ENV_FILE up -d --build
```

Set `BOT_ENABLED=true` and a real `BOT_TOKEN` only when Telegram polling is required. The
default is disabled; the bot container still exposes a healthy service. Notification delivery
and its scheduler run together in the optional `notification-worker` service. Enable the
`notifications` Compose profile with a valid external token for delivery acceptance; see
[deployment instructions](docs/PRODUCTION_DEPLOYMENT.md).
Use a strong non-default PostgreSQL password outside local-only development.

Set `SESSION_COOKIE_SECURE=true` whenever HTTPS is used and always in `production`.
Production configuration is rejected when secure session cookies are disabled.
Compose binds published ports to `127.0.0.1` by default. A production deployment must use an
explicit TLS reverse proxy and keep `ENVIRONMENT=production` with secure cookies enabled.

## Docker Compose workflow

Start all services:

```bash
docker compose up -d --build
docker compose ps
```

Endpoints:

- API service endpoint: <http://localhost:8000/>
- Web Admin login: <http://localhost:8001/login>
- Bot liveness: <http://localhost:8081/health/live>

Stop containers while preserving local Docker volumes:

```bash
docker compose down
```

Remove local development data only when explicitly intended:

```bash
docker compose down --volumes
```

View logs:

```bash
docker compose logs -f api web bot migrate db
```

No bind mount targets the OneDrive tree. The named volumes `telegram-work-bot_postgres_data`
and `telegram-work-bot_app_runtime` are maintained by the local Docker Engine.

## Database migrations

Compose applies migrations through the one-shot `migrate` service before application
services start.

```bash
docker compose run --rm migrate alembic upgrade head
docker compose run --rm migrate alembic current
docker compose run --rm migrate alembic heads
```

`0001_m00_baseline` is the empty infrastructure baseline; `0002_m01_core` creates the 31
core tables and integrity triggers; `0003_m02_security` adds server-side Web sessions,
immutable security audit protection, indexes, and idempotent RBAC seed data.
`0004_m03_catalog` adds catalog validation constraints, reference version tokens, an
organization parent index, and concurrent location-cycle protection. Later revisions add
production WorkItems (0005), WorkReports (0006), approval integrity
(0007–0011), reporting (0012), notifications (0013–0014), and Excel import/provenance (0015).
Revisions 0016–0025 add materials and logistics, inspection, warehouse, OCR, Telegram and Web workflows. Revision 0026 adds access requests and one-time activation. The single current head is `0026_access_requests`. Install through the existing Alembic
chain. Back up persistent data before future production migration; downgrade across 0015
refuses any stored Excel import batch, including failed/cancelled history.
Catalog API fields, filters, permissions and lifecycle are documented in
[docs/CATALOG_API.md](docs/CATALOG_API.md).

## First administrator

Create the first `SYSTEM_ADMIN` interactively after migrations have completed. The password
is read twice from the terminal and is never accepted through argv or environment variables:

```bash
docker compose exec api python -m telegram_work_bot.security.bootstrap_admin \
  --email admin@example.com --full-name "System Administrator"
```

The command is protected by a PostgreSQL advisory lock and refuses to run after an active
`SYSTEM_ADMIN` exists. Further user, role, scope, permission, and delegation changes use the
authenticated Admin API and are written to the append-only audit log.

Web/API sessions are opaque, server-side, revocable, absolute-expiry sessions. Only hashes of
session and CSRF secrets are stored. Login attempts are rate-limited by normalized login
identity and source IP. Unknown, inactive, blocked, or archived Telegram users are denied by
middleware before handlers run.

## Health checks

```bash
curl --fail http://localhost:8000/health/live
curl --fail http://localhost:8000/health/ready
curl --fail http://localhost:8001/health/ready
curl --fail http://localhost:8081/health/ready
```

API and Web readiness depend on PostgreSQL. Bot readiness reports healthy when polling is
deliberately disabled; when enabled, it requires an active aiogram polling task.

## Troubleshooting

- `port is already allocated`: set `API_PORT`, `WEB_PORT`, or `BOT_HEALTH_PORT` in the
  external env file.
- remote development access: explicitly set `BIND_HOST` in the external env file and protect
  the endpoint with an appropriate network boundary; never expose password login over HTTP.
- database readiness is `503`: inspect `docker compose ps` and `docker compose logs db
  migrate`, then retry `docker compose run --rm migrate alembic upgrade head`.
- bot readiness is `503`: verify `BOT_ENABLED`, `BOT_TOKEN`, and bot container logs.
- permission errors for runtime files: recreate only the local runtime volume with Docker;
  never redirect it into the OneDrive source tree.
- stale images: run `docker compose build --no-cache` and then `docker compose up -d`.

Do not use `docker compose down --volumes` on an environment whose local database must be
preserved.
