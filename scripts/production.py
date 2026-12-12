"""Offline-capable production operations; never reads or prints credential values."""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import re
import subprocess
import sys
import tarfile
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import IO, Any

ROOT = Path(__file__).resolve().parents[1]
WRITERS = ["api", "web", "bot", "notification-worker"]


def outside_checkout(path: Path) -> Path:
    path = path.resolve()
    if path == ROOT or ROOT in path.parents:
        raise ValueError("Environment and backups must be outside the checkout")
    return path


class Operations:
    def __init__(self, env_file: Path, project: str) -> None:
        self.env_file = outside_checkout(env_file)
        if self.env_file.stat().st_mode & 0o077:
            raise ValueError("Secret file must have mode 0600 or stricter")
        if not re.fullmatch(
            r"twb-production|twb-(?:restore|prod-proof|prod-restore|review)-[a-z0-9-]+",
            project,
        ):
            raise ValueError("Use reserved twb-production or an explicit twb restore/proof project")
        self.project = project
        self.argv = [
            "docker",
            "compose",
            "--project-name",
            project,
            "--env-file",
            str(self.env_file),
            "-f",
            str(ROOT / "docker-compose.yml"),
            "-f",
            str(ROOT / "docker-compose.production.yml"),
            "--profile",
            "notifications",
            "--profile",
            "maintenance",
        ]

    def run(
        self, *args: str, output: IO[bytes] | None = None, input_file: IO[bytes] | None = None
    ) -> bytes:
        result = subprocess.run(
            [*self.argv, *args],
            cwd=ROOT,
            stdin=input_file,
            stdout=output if output is not None else subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )
        if result.returncode:
            # Compose errors/config interpolation may contain secrets.
            raise RuntimeError(
                f"Compose operation failed (exit {result.returncode}); "
                "inspect locally with restricted log access"
            )
        return result.stdout if output is None else b""

    @contextmanager
    def locked(self) -> Iterator[None]:
        path = self.env_file.parent / f".{self.project}.operations.lock"
        fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            yield

    def config(self) -> dict[str, Any]:
        config: dict[str, Any] = json.loads(self.run("config", "--format", "json"))
        for name in ["migrate", *WRITERS]:
            service = config["services"][name]
            env = service["environment"]
            if env["ENVIRONMENT"] != "production" or env["SESSION_COOKIE_SECURE"] != "true":
                raise ValueError("Production environment/cookie policy violated")
            if service.get("ports"):
                raise ValueError("Application ports must remain internal")
        db = config["services"]["db"]
        if db.get("ports"):
            raise ValueError("PostgreSQL must remain internal")
        env = db["environment"]
        for key in ["POSTGRES_DB", "POSTGRES_USER"]:
            if not re.fullmatch(r"[a-z][a-z0-9_]*", env[key]):
                raise ValueError("Use simple lowercase database identifiers")
        if not re.fullmatch(r"[a-f0-9]{64}", env["POSTGRES_PASSWORD"]):
            raise ValueError("Use exactly 32 random bytes encoded as lowercase hex for DB password")
        image = config["services"]["api"]["image"]
        if not re.fullmatch(r"telegram-work-bot:[a-f0-9]{40}", image):
            raise ValueError("APP_IMAGE_TAG must be the full accepted commit SHA")
        token = config["services"]["bot"]["environment"]["BOT_TOKEN"]
        if "REPLACE" in token or not token:
            raise ValueError("BOT_TOKEN must be provisioned outside the repository")
        return config

    def sql(self, query: str) -> str:
        return (
            self.run(
                "exec",
                "-T",
                "db",
                "sh",
                "-c",
                'exec psql -X -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -At -c "$1"',
                "sh",
                query,
            )
            .decode()
            .strip()
        )

    def runtime(
        self, *args: str, output: IO[bytes] | None = None, input_file: IO[bytes] | None = None
    ) -> bytes:
        return self.run(
            "run",
            "--rm",
            "--no-deps",
            "-T",
            "--user",
            "root",
            "--cap-add",
            "CHOWN",
            "--cap-add",
            "FOWNER",
            "--cap-add",
            "DAC_OVERRIDE",
            "--entrypoint",
            args[0],
            "migrate",
            *args[1:],
            output=output,
            input_file=input_file,
        )

    @contextmanager
    def quiesced(self) -> Iterator[None]:
        running = set(self.run("ps", "--status", "running", "--services").decode().split())
        restarting = set(self.run("ps", "--status", "restarting", "--services").decode().split())
        paused = set(self.run("ps", "--status", "paused", "--services").decode().split())
        if paused.intersection(WRITERS):
            raise ValueError("Resolve paused application writers before backup")
        stopped = [name for name in WRITERS if name in running | restarting]
        try:
            if stopped:
                self.run("stop", "--timeout", "60", *stopped)
            for state in ["running", "restarting", "paused"]:
                active = set(self.run("ps", "--status", state, "--services").decode().split())
                if active.intersection(WRITERS):
                    raise ValueError("Application writers are not quiescent")
            yield
        finally:
            if stopped:
                self.run("start", *stopped)

    def backup(self, destination: Path) -> None:
        destination = outside_checkout(destination)
        destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        destination.mkdir(mode=0o700)  # Never overwrite a prior backup.
        partial = destination / "INCOMPLETE"
        partial.touch(mode=0o600)
        with self.quiesced():
            revision = self.sql("SELECT version_num FROM alembic_version")
            with (destination / "database.dump").open("xb") as handle:
                self.run(
                    "exec",
                    "-T",
                    "db",
                    "sh",
                    "-c",
                    'exec pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc',
                    output=handle,
                )
            with (destination / "runtime.tar.gz").open("xb") as handle:
                self.runtime(
                    "tar", "-C", "/var/lib/telegram-work-bot", "-czf", "-", ".", output=handle
                )
        manifest = {
            "format": 1,
            "created_utc": datetime.now(UTC).isoformat(),
            "project": self.project,
            "alembic_revision": revision,
            "image": self.config()["services"]["api"]["image"],
            "sha256": {
                name: digest(destination / name) for name in ["database.dump", "runtime.tar.gz"]
            },
        }
        (destination / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
        for path in destination.iterdir():
            path.chmod(0o600)
        partial.unlink()
        print("Backup complete; writers resumed. Store a separate protected copy.")

    def restore(self, source: Path, confirmed: bool) -> None:
        source = outside_checkout(source)
        if not confirmed or (source / "INCOMPLETE").exists():
            raise ValueError("Restore needs --confirm-empty-target and a complete backup")
        manifest = json.loads((source / "manifest.json").read_text())
        if manifest["format"] != 1:
            raise ValueError("Unsupported backup format")
        for name in ["database.dump", "runtime.tar.gz"]:
            if digest(source / name) != manifest["sha256"][name]:
                raise ValueError("Backup checksum mismatch")
        # Reject links/devices/traversal before touching either destination.
        with tarfile.open(source / "runtime.tar.gz") as archive:
            for member in archive:
                path = Path(member.name)
                if (
                    path.is_absolute()
                    or ".." in path.parts
                    or not (member.isfile() or member.isdir())
                ):
                    raise ValueError("Unsafe runtime archive member")
        for state in ["running", "restarting", "paused"]:
            active = set(self.run("ps", "--status", state, "--services").decode().split())
            if active.intersection(WRITERS):
                raise ValueError("Stop all application writers before restore")
        if (
            self.sql(
                "SELECT count(*) FROM pg_tables "
                "WHERE schemaname NOT IN ('pg_catalog', 'information_schema')"
            )
            != "0"
        ):
            raise ValueError("Restore target database is not empty; use fresh named volumes")
        nonempty = self.runtime(
            "sh",
            "-c",
            "find /var/lib/telegram-work-bot -mindepth 1 "
            '! -path "/var/lib/telegram-work-bot/logs" -print -quit',
        ).strip()
        if nonempty:
            raise ValueError("Restore target runtime is not empty; use a fresh named volume")
        with (source / "database.dump").open("rb") as handle:
            self.run(
                "exec",
                "-T",
                "db",
                "sh",
                "-c",
                'exec pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" '
                "--exit-on-error --single-transaction --no-owner --no-acl",
                input_file=handle,
            )
        with (source / "runtime.tar.gz").open("rb") as handle:
            self.runtime("tar", "-C", "/var/lib/telegram-work-bot", "-xzf", "-", input_file=handle)
        self.runtime(
            "sh",
            "-c",
            "chown -R app:app /var/lib/telegram-work-bot && chmod 700 /var/lib/telegram-work-bot",
        )
        if self.sql("SELECT version_num FROM alembic_version") != manifest["alembic_revision"]:
            raise ValueError("Restored migration revision mismatch")
        print("Restore complete. Writers remain stopped; verify before startup.")


def digest(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path, required=True)
    parser.add_argument("--project", required=True)
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("check")
    backup = sub.add_parser("backup")
    backup.add_argument("destination", type=Path)
    restore = sub.add_parser("restore")
    restore.add_argument("source", type=Path)
    restore.add_argument("--confirm-empty-target", action="store_true")
    args = parser.parse_args()
    os.umask(0o077)
    try:
        ops = Operations(args.env_file, args.project)
        with ops.locked():
            ops.config()
            if args.action == "backup":
                ops.backup(args.destination)
            elif args.action == "restore":
                ops.restore(args.source, args.confirm_empty_target)
            else:
                print("Production config validated; no credential values printed.")
    except (OSError, ValueError, RuntimeError, KeyError, tarfile.TarError):
        print(
            "Operation failed. Writers may need recovery; inspect restricted local evidence. "
            "Do not reuse a partially restored target or an INCOMPLETE backup.",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
