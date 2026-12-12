"""Targeted production proof, exclusively in UUID-named disposable Docker projects."""

from __future__ import annotations

import argparse
import io
import json
import os
import secrets
import subprocess
import tarfile
import tempfile
import time
import uuid
from pathlib import Path
from typing import IO, TYPE_CHECKING

if TYPE_CHECKING or __package__:
    from .production import ROOT, Operations, digest
else:
    from production import ROOT, Operations, digest


def command(argv: list[str], log: Path) -> None:
    with log.open("ab") as handle:
        result = subprocess.run(argv, cwd=ROOT, stdout=handle, stderr=handle, check=False)
    if result.returncode:
        raise RuntimeError(f"Command failed ({result.returncode}); restricted log: {log}")


def wait_ready(ops: Operations, service: str, port: int) -> None:
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        try:
            ops.run(
                "exec",
                "-T",
                service,
                "python",
                "-c",
                "import urllib.request; "
                f"urllib.request.urlopen('http://127.0.0.1:{port}/health/ready', timeout=3)",
            )
            return
        except RuntimeError:
            time.sleep(1)
    raise RuntimeError(f"Readiness timed out: {service}")


def rejected(ops: Operations, path: Path, expected: str) -> None:
    try:
        ops.restore(path, True)
    except ValueError as exc:
        if expected not in str(exc):
            raise RuntimeError(f"Wrong restore guard fired; expected: {expected}") from exc
        return
    raise RuntimeError("Unsafe restore was accepted")


class FailingArchive(Operations):
    def runtime(
        self, *args: str, output: IO[bytes] | None = None, input_file: IO[bytes] | None = None
    ) -> bytes:
        raise RuntimeError("Deliberate archive failure after database dump")


def prove(work: Path, build: bool) -> None:
    sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    tag = f"twb-production-tools:{sha}"
    suffix = uuid.uuid4().hex[:12]
    env = work / "synthetic.env"
    env.write_text(
        f"APP_IMAGE_TAG={sha}\nPOSTGRES_DB=telegram_work_bot\n"
        f"POSTGRES_USER=telegram_work_bot\nPOSTGRES_PASSWORD={secrets.token_hex(32)}\n"
        f"BOT_ENABLED=false\nBOT_TOKEN=123456:{'A' * 35}\n"
        "PUBLIC_DOMAIN=admin.example.com\nACME_EMAIL=operator@example.com\n"
    )
    env.chmod(0o600)
    source = Operations(env, f"twb-prod-proof-{suffix}")
    target = Operations(env, f"twb-prod-restore-{suffix}")
    # Record cleanup ownership before allocating any Docker resource.
    (work / "projects.json").write_text(json.dumps([source.project, target.project]))
    checks: list[str] = []
    try:
        config = source.config()
        assert set(config["services"]) == {
            "db",
            "migrate",
            "api",
            "web",
            "bot",
            "notification-worker",
            "caddy",
        }
        for name in ["api", "web", "bot", "notification-worker"]:
            assert config["services"][name]["restart"] == "unless-stopped"
        assert not config["services"]["db"].get("ports")
        checks.append("production Compose/mandatory variables/internal ports")
        if build:
            command([*source.argv, "build", "api"], work / "build.log")
            command(
                ["docker", "build", "--target", "test", "-t", tag, "."], work / "tools-build.log"
            )
        checks.append(
            "runtime and pinned tooling Docker builds"
            if build
            else "unchanged successful runtime/tooling image builds reused"
        )
        command(
            [
                "docker",
                "run",
                "--rm",
                "--entrypoint",
                "sh",
                "-v",
                f"{ROOT}:/proof:ro",
                "-w",
                "/proof",
                tag,
                "-c",
                "ruff check --no-cache scripts/production.py scripts/verify_production.py && "
                "ruff format --check --no-cache "
                "scripts/production.py scripts/verify_production.py && "
                "mypy --cache-dir=/tmp/mypy-production --strict "
                "scripts/production.py scripts/verify_production.py",
            ],
            work / "quality.log",
        )
        checks.append("Ruff/format/strict mypy changed scripts")
        source.run(
            "run",
            "--rm",
            "--no-deps",
            "caddy",
            "caddy",
            "validate",
            "--config",
            "/etc/caddy/Caddyfile",
        )
        checks.append("production Caddy HTTPS configuration validation (no ACME issuance)")
        source.run("up", "-d", "--wait", "db")
        source.run("run", "--rm", "migrate")
        for args in [("current",), ("heads",), ("check",)]:
            result = source.run("run", "--rm", "migrate", "alembic", *args).decode()
            if args != ("check",):
                assert "0015_excel_fact_import" in result
        checks.append("clean migrations current/heads/check: 0015_excel_fact_import")
        source.sql(
            "CREATE TABLE public.production_restore_probe "
            "(id integer PRIMARY KEY, value text NOT NULL)"
        )
        source.sql(
            "INSERT INTO public.production_restore_probe VALUES (1, 'restore-proof-2026-10-05')"
        )
        source.runtime(
            "sh",
            "-c",
            "mkdir -p /var/lib/telegram-work-bot/photos; "
            "printf runtime-proof > /var/lib/telegram-work-bot/photos/proof.txt; "
            "chown -R app:app /var/lib/telegram-work-bot; chmod 700 /var/lib/telegram-work-bot",
        )
        source.run("up", "-d", "--wait", "api", "web", "bot")
        for name, port in [("api", 8000), ("web", 8001), ("bot", 8081)]:
            wait_ready(source, name, port)
        source.run(
            "exec",
            "-T",
            "web",
            "python",
            "-c",
            "import urllib.request; "
            "assert urllib.request.urlopen('http://127.0.0.1:8001/login').status == 200",
        )
        checks.append("API/Web/bot-disabled health and Web login page")
        source.run(
            "exec",
            "-T",
            "web",
            "python",
            "-c",
            "import http.client; c=http.client.HTTPConnection('web',8001); "
            "c.request('GET','/login/',headers={'Host':'admin.example.com',"
            "'X-Forwarded-Proto':'https'}); r=c.getresponse(); "
            "assert r.status==307; assert r.getheader('Location')=='https://admin.example.com/login'",
        )
        checks.append("private reverse proxy forwarding preserves HTTPS redirect scheme")
        source.run("restart", "db", "api", "web", "bot")
        for name, port in [("api", 8000), ("web", 8001), ("bot", 8081)]:
            wait_ready(source, name, port)
        assert (
            source.sql("SELECT value FROM production_restore_probe WHERE id=1")
            == "restore-proof-2026-10-05"
        )
        assert (
            source.runtime("cat", "/var/lib/telegram-work-bot/photos/proof.txt") == b"runtime-proof"
        )
        checks.append("PostgreSQL/runtime persistence after restart")
        source.run("stop", "db")
        try:
            source.run(
                "exec",
                "-T",
                "web",
                "python",
                "-c",
                "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8001/health/ready')",
            )
        except RuntimeError:
            pass
        else:
            raise RuntimeError("Web readiness failed to detect database outage")
        source.run("start", "db")
        wait_ready(source, "api", 8000)
        wait_ready(source, "web", 8001)
        checks.append("DB outage readiness failure and recovery without app replacement")
        failed_backup = work / "forced-failure"
        failing = FailingArchive(env, source.project)
        try:
            with failing.locked():
                failing.backup(failed_backup)
        except RuntimeError:
            pass
        else:
            raise RuntimeError("Forced backup error became false PASS")
        assert (failed_backup / "INCOMPLETE").exists()
        assert not (failed_backup / "manifest.json").exists()
        for name, port in [("api", 8000), ("web", 8001), ("bot", 8081)]:
            wait_ready(source, name, port)
        assert (
            "notification-worker"
            not in source.run("ps", "--status", "running", "--services").decode().split()
        )
        checks.append("forced backup failure retains INCOMPLETE and resumes only prior writers")
        backup = work / "backup"
        with source.locked():
            source.backup(backup)
        assert set(source.run("ps", "--status", "running", "--services").decode().split()) >= {
            "api",
            "web",
            "bot",
            "db",
        }
        command(
            [*source.argv, "exec", "-T", "db", "pg_restore", "--version"], work / "postgres.log"
        )
        checks.append("quiesced DB/runtime backup and restoration of running writers")
        target.run("up", "-d", "--wait", "db")
        with target.locked():
            target.restore(backup, True)
        assert (
            target.sql("SELECT value FROM production_restore_probe WHERE id=1")
            == "restore-proof-2026-10-05"
        )
        assert (
            target.runtime("cat", "/var/lib/telegram-work-bot/photos/proof.txt") == b"runtime-proof"
        )
        assert source.sql("SELECT version_num FROM alembic_version") == target.sql(
            "SELECT version_num FROM alembic_version"
        )
        checks.append("fresh disposable restore: DB row, runtime bytes and revision match")
        target.runtime(
            "sh",
            "-c",
            'test "$(stat -c %u /var/lib/telegram-work-bot/photos/proof.txt)" = "$(id -u app)" '
            '&& test "$(stat -c %g /var/lib/telegram-work-bot/photos/proof.txt)" = "$(id -g app)" '
            '&& test "$(stat -c %a /var/lib/telegram-work-bot)" = 700',
        )
        checks.append("restored runtime UID/GID match app and root permissions are 0700")
        rejected(target, backup, "Restore target database is not empty")
        # Corrupt manifest hash: reject before any destination mutation.
        manifest_path = backup / "manifest.json"
        original = manifest_path.read_text()
        manifest = json.loads(original)
        manifest["sha256"]["database.dump"] = "0" * 64
        manifest_path.write_text(json.dumps(manifest))
        rejected(target, backup, "Backup checksum mismatch")
        manifest_path.write_text(original)
        assert digest(backup / "database.dump") == json.loads(original)["sha256"]["database.dump"]
        checks.append("nonempty restore target and corrupted checksum rejected")
        unsafe = work / "unsafe-archive"
        unsafe.mkdir(mode=0o700)
        with tarfile.open(unsafe / "runtime.tar.gz", "w:gz") as archive:
            entry = tarfile.TarInfo("../escape")
            entry.size = 1
            archive.addfile(entry, io.BytesIO(b"x"))
        # No database is touched: archive validation precedes destination queries.
        (unsafe / "database.dump").write_bytes(b"not-a-database")
        (unsafe / "manifest.json").write_text(
            json.dumps(
                {
                    "format": 1,
                    "sha256": {
                        name: digest(unsafe / name) for name in ["database.dump", "runtime.tar.gz"]
                    },
                }
            )
        )
        rejected(target, unsafe, "Unsafe runtime archive member")
        checks.append("archive traversal rejected before database restore")
        # Proof-only table is removed in the disposable target before schema check.
        target.sql("DROP TABLE production_restore_probe")
        target.run("run", "--rm", "migrate", "alembic", "check")
        checks.append("restored Alembic schema check after removing disposable proof table")
        target.run("up", "-d", "--wait", "api", "web", "bot")
        for name, port in [("api", 8000), ("web", 8001), ("bot", 8081)]:
            wait_ready(target, name, port)
        checks.append("restored service health")
        report = {
            "status": "PASS",
            "source_sha": sha,
            "projects": [source.project, target.project],
            "checks": checks,
            "limits": [
                "No real token, Telegram/worker delivery, host reboot, "
                "public TLS/DNS or server deployment"
            ],
        }
        (work / "proof.json").write_text(json.dumps(report, indent=2) + "\n")
        print(json.dumps(report, indent=2))
    finally:
        # These projects were generated here; never clean a caller-supplied project.
        for ops in [target, source]:
            ops.run("down", "--volumes", "--remove-orphans")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence-dir", type=Path)
    parser.add_argument(
        "--skip-build", action="store_true", help="Reuse unchanged proof images only"
    )
    args = parser.parse_args()
    os.umask(0o077)
    work = args.evidence_dir or Path(tempfile.mkdtemp(prefix="twb-production-proof-"))
    work = work.resolve()
    if work == ROOT or ROOT in work.parents:
        parser.error("Evidence must be outside checkout")
    work.mkdir(parents=True, exist_ok=True, mode=0o700)
    prove(work, not args.skip_build)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
